"""Local operator CLI. Stage a versioned registry, preview it and activate it under both locks."""

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from .config import (
    configurations_for,
    digest,
    machine_registry,
    models_of,
    profile_body,
    profiles_home,
    read,
    render,
    require,
    resolve_profile,
    unknown_profile,
)
from .recipe import CACHE, VERSION, named
from .system import atomic_json, atomic_text, lock


def checksum(stream):
    sha = hashlib.sha256()
    for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b''):
        sha.update(chunk)
    return sha.hexdigest()


def pin_missing(host, directory):
    """Hash only explicitly declared, unpinned local files. Never replace an existing checksum."""
    path = directory / 'library' / 'index.json'
    lib = read(path)
    root = Path(host['model_root']).resolve()
    items = []
    for model in lib['models'].values():
        for variant in model['variants'].values():
            items.extend(variant['prepared'] + variant['artifacts'])
    for section in ('projectors', 'tables'):
        items.extend(entry['file'] for entry in lib.get(section, {}).values())
    for draft in lib.get('drafts', {}).values():
        items.extend(draft['artifacts'])
    for item in items:
        if 'sha256' in item and 'bytes' in item:
            continue
        file = (root / item['path']).resolve()
        require(file.is_relative_to(root) and file.is_file(), 'Invalid model path')
        before = file.stat()
        with file.open('rb') as stream:
            value = checksum(stream)
        require(
            before == file.stat()
            or (before.st_ino, before.st_size, before.st_ctime_ns)
            == (file.stat().st_ino, file.stat().st_size, file.stat().st_ctime_ns),
            'File changed while reading',
        )
        require(
            item.get('sha256', value) == value and item.get('bytes', before.st_size) == before.st_size,
            'Pinned artifact differs from local file',
        )
        item.update(sha256=value, bytes=before.st_size)
    atomic_json(path, lib)


def prepared_files(root, workspace, files, artifacts, cache):
    """Pin derived files too. These are verified by Controller.validate on every activation."""
    mounted = {a['path'] for a in artifacts}
    results = {}
    for target in files:
        if not target.startswith('/data/'):
            continue
        source = root / workspace / target[6:]
        require(source.exists() and source.resolve().is_relative_to(root.resolve()), 'Missing ' + target)
        for path in sorted(source.rglob('*')) if source.is_dir() else [source]:
            if not path.is_file():
                continue
            require(path.resolve().is_relative_to(root.resolve()), 'Invalid prepared path')
            rel = str(path.relative_to(root))
            if rel in results or rel in mounted:
                continue
            stat = path.stat()
            known = cache.get(str(path), {})
            if (known.get('ino'), known.get('mtime_ns'), known.get('bytes')) == (
                stat.st_ino,
                stat.st_mtime_ns,
                stat.st_size,
            ):
                sha = known['sha256']
            else:
                with path.open('rb') as f:
                    sha = checksum(f)
            results[rel] = dict(path=rel, sha256=sha, bytes=stat.st_size)
    return list(results.values())


def import_service(old, lib, host, cache, paths):
    """Read a Strata installation once. Never consult this workspace's settings again."""
    source = old['arguments']
    family, quant = source['--family'], source['--quant']
    name = old['id']
    root, workspace = Path(host['model_root']), old['workspace']['path']
    require(old['workspace']['target'] == '/data', 'Expected /data workspace')
    filename = 'strata-' + ('' if family == 'qwen' else family + '-') + quant.lower() + '.json'
    path = root / workspace / 'config' / filename
    require(path.resolve().is_relative_to(root.resolve()), 'Unexpected config path')
    run = read(path)
    args = run['args']

    def value(key, default=None):
        return args[args.index(key) + 1] if key in args else default

    ids = host['gpu_ids']
    groups = [g for g in ('daytime', 'nighttime') if g in ids] if old.get('exclusive') else [old['gpu_group']]
    text = old.get('text_gpu_uuids') or [gpu for g in groups for gpu in ids[g]]
    card = {v['uuid']: k for k, v in lib['inventory'].items()}
    placement = dict(text=[card[u] for u in host['bus_order'] if u in text], stage_order='auto')
    vision = run.get('vision')
    if vision and host.get('vision_gpu_id'):
        placement['vision'] = card[host['vision_gpu_id']]
    container = old['container']
    env = container['environment']
    env.pop('CUDA_VISIBLE_DEVICES', None)
    reserve = int(env.pop('VRAM_RESERVE_MIB', value('--vram-reserve-mib', 512)))
    q4 = 'qwen4_mtp' in run or 'qwen4' in family
    server = {
        k: run[k]
        for k in (
            'exe',
            'cwd',
            'tokenizer',
            'model_name',
            'arch',
            'lib_dirs',
            'log',
            'port',
            'host',
            'drafting',
            'env',
            'own_gguf_dir',
            'shape_title',
        )
        if k in run
    }
    if env.get('STRATA_LOG'):
        server['log'] = env['STRATA_LOG']
    # Resolve component references and stale absolute paths against the actual pinned image.
    binaries = paths[old['engine']]
    server['exe'] = binaries['engine']
    if vision:
        vision['exe'] = binaries['vision']
        vision.pop('cuda_device', None)
    server['drafting'] = run.get('drafting', 'off')
    artifacts = old['artifacts']
    prepared = prepared_files(root, workspace, args, artifacts, cache)

    def numeric(x):
        return int(x) if str(x).isdigit() else x

    layers = sum(
        1
        for line in (root / workspace / value('--pack')[6:] / 'native_experts.txt').read_text().splitlines()
        if re.match(r'^\d+\s', line)
    )
    require(layers > 0, 'Cannot determine layer count')
    split = source.get('--layer-split', 'auto')
    if split != 'auto':
        cuts = [0, *map(int, split.split(',')), layers]
        placement.update(stage_order='as_given', layer_counts=[y - x for x, y in zip(cuts, cuts[1:])])
    variant = dict(
        quantization=quant,
        engine=old['engine'],
        family=family,
        source=source['--model'],
        workspace=workspace,
        prepared=prepared,
        server=server,
        vision=vision,
        pack=value('--pack'),
        native=value('--native'),
        native_dense=value('--native-dense-gguf'),
        expert_profile=value('--expert-profile'),
        layers=layers,
        catalog=old['catalog'],
        container=container,
        retention=old.get('retention', ''),
        flags={
            'kv_formats': ['int8', 'fp16', 'k8v4', 'q4_0'] + (['fp8'] if q4 else []),
            'draft_style': 'qwen4' if q4 else 'native',
        },
        options={k: source[k] for k in ('--kv-streaming', '--low-ram', '--host', '--port') if k in source},
    )
    svc = dict(
        id=source['--alias'],
        container_name=old['container_name'],
        host_port=old['host_port'],
        aliases=old['catalog'].get('aliases', []),
        display_name=old['display_name'],
        model=name,
        quantization=quant,
        placement=placement,
        context=dict(
            tokens=old['context_tokens'],
            slots=old.get('parallel_slots', 1),
            rope_scaling=source.get('--rope-scaling', 'none'),
        ),
        kv=dict(format=source['--kv'], resident_tokens=int(value('--kv-resident', 0))),
        prefill_tokens=numeric(value('--prefill', 'auto')),
        expert_cache=numeric(value('--expert-cache', 'auto')),
        vram_reserve_mib=reserve,
        sampling=source.get('--sampling', 'off'),
    )
    for key in ('effort', 'thinking'):
        if key in run:
            svc[key] = run[key]
    for key in ('reasoning_close_retry', 'tool_call_recovery'):
        flag = '--' + key.replace('_', '-')
        if flag in source:
            svc[key] = source[flag] == 'on'
    for k, opt in [('scale', '--rope-scale'), ('original_tokens', '--yarn-orig-ctx')]:
        if opt in source:
            svc['context'][k] = numeric(source[opt])
    for k in CACHE:
        opt = '--conversation-cache-' + k.replace('_', '-')
        if opt in source:
            svc.setdefault('conversation_cache', {})[k] = 0 if source[opt] == 'off' else int(source[opt])
    ple = source.get('--ple-gguf', 'off')
    if ple != 'off':
        table = next(a for a in artifacts if a['target'] == ple)
        artifacts.remove(table)
        tid = 'ple-' + table['sha256'][:16]
        lib['tables'][tid] = dict(file=table, family=family, target=ple)
        variant.update(engram=tid, table_target=ple)
        svc['engram'] = dict(
            artifact=tid,
            placement='locked_ram' if old.get('require_ple_ram') else 'auto',
            stage_in_tmpfs=old.get('ple_tmpfs', False),
        )
    rt = run.get('qwen4_mtp') or value('--mtp')
    if rt:
        pieces = [a for a in artifacts if a['target'].startswith(rt + '/')]
        artifacts = [a for a in artifacts if a not in pieces]
        key = 'mtp-' + digest(pieces or [workspace, rt])[:16]
        lib['drafts'][key] = dict(family=family, artifacts=pieces, target=rt)
        variant['draft'] = key
        svc['draft'] = dict(
            runtime=key,
            depth=int(run.get('qwen4_mtp_spec', value('--spec', 3))),
            min_p=float(value('--spec-min-p', 0.5)),
        )
    variant['artifacts'] = artifacts
    # Capture additional prepared flags and per-install overrides (including the control vector).
    from .recipe import MANAGED

    extra = {}
    for seq in (args, run.get('user_args', [])):
        i = 0
        while i < len(seq):
            flag = seq[i]
            require(flag.startswith('--'), 'Unexpected prepared argument')
            i += 1
            start = i
            while i < len(seq) and not seq[i].startswith('--'):
                i += 1
            if flag not in MANAGED and flag != '--ple-io':
                extra[flag] = seq[start:i]
    variant['static_args'] = extra
    lib['models'].setdefault(name, {'variants': {}})['variants'][quant] = variant
    return svc


def convert(config_dir, host, dest, inventory, paths, cache=None):
    src = profiles_home(config_dir, host)
    reg = read(src / 'registry.json')
    lib = dict(schema_version=VERSION, inventory=inventory, models={}, drafts={}, tables={}, extensions={})
    for pid in reg['profiles']:
        old = profile_body(config_dir, host, pid)
        require('_services' not in old, 'Already migrated')
        recipe = dict(
            schema_version=VERSION,
            id=pid,
            hosts=old['hosts'],
            services=[
                import_service(m, lib, host, cache or {}, paths) for m in models_of(config_dir, old, host)
            ],
        )
        if old.get('variant_label'):
            recipe['variant_label'] = old['variant_label']
        atomic_json(dest / (pid + '.json'), recipe)
    atomic_json(dest / 'library/index.json', lib)
    atomic_json(dest / 'registry.json', reg)


def preview(config_dir, host, path):
    scoped = dict(host, profiles_dir=str(path.resolve()))
    registry = machine_registry(config_dir, scoped)
    return {name: render(config_dir, scoped, name) for name in registry['selectable']}


def summary(bundles):
    return {
        name: {
            'digest': bundle['config_sha256'],
            'artifacts': bundle['artifacts'],
            'services': [
                {'id': m['service'], 'placement': m['gpu_device_ids'], 'recipe': m.get('recipe')}
                for m in bundle['manifest']['services']
            ],
        }
        for name, bundle in bundles.items()
    }


def exchange(first, second):
    """Same-filesystem atomic exchange. Unavailable primitives fail before any name changes."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(first), -100, os.fsencode(second), 2):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def install_locked(controller, directory, expected, operation_id=None, progress=lambda phase: None):
    """The exchange and the transaction, for a caller that already holds both maintenance locks.

    Split from `install` for the same reason `Controller._transition_locked` is split from
    `transition`. A browser operation holds these two locks for the whole life of its worker, and
    `flock` refuses a second descriptor on the same file inside one process, so an install reached
    from the page would deadlock against itself if it tried to take them again. The CLI keeps calling
    `install`, which takes the locks and delegates; nothing about what it validates has changed.
    """
    state = controller.state
    active = controller.load('active.json')
    require(active and active['revision'] == controller.revision, 'Controller revision changed')
    home = profiles_home(controller.config_dir, controller.host)
    require(
        home.is_dir()
        and not home.is_symlink()
        and home.parent == state
        and directory.parent == state
        and directory.name.startswith('recipe-candidate-')
        and not directory.is_symlink()
        and directory != home,
        'Unsafe candidate directory',
    )
    bundles = preview(controller.config_dir, controller.host, directory)
    name = active['bundle']['profile']
    require(name in bundles, 'Active recipe must be retained')
    require(expected == fingerprint(controller, directory, bundles), 'Preview changed. Preview again.')
    for bundle in bundles.values():
        controller.switchable(bundle)
        controller.prepare(bundle)
    require(
        expected
        == fingerprint(controller, directory, preview(controller.config_dir, controller.host, directory)),
        'Candidate changed during validation',
    )
    exchange(directory, home)
    try:
        result = controller._transition_locked(name, operation_id=operation_id, progress=progress)
    except BaseException:
        exchange(directory, home)
        raise
    return result


def install(controller, directory, expected):
    """Re-render, validate all services, exchange registries, then use the ordinary transaction."""
    state = controller.state
    with lock(state / 'update.lock'), lock(state / 'runtime.lock'):
        return install_locked(controller, directory, expected)


def stage(controller):
    """A private copy of this machine's home: an edit that has not landed yet.

    The candidate is a whole home and not one file because the exchange that lands it is an exchange
    of directories -- `install_locked` swaps the two names atomically, so a machine is never left
    holding half of an edit. Copying the home is also what makes the preview honest: every
    configuration this machine offers is rendered out of the same directory that will be installed,
    so a body that only works beside the others it was measured against says so here, before
    anything is drained, rather than at the next boot.
    """
    home = profiles_home(controller.config_dir, controller.host)
    directory = Path(tempfile.mkdtemp(prefix='recipe-candidate-', dir=controller.state))
    shutil.copytree(home, directory, dirs_exist_ok=True)
    return directory


class NotOffered(RuntimeError):
    """A configuration this host does not offer: unknown, retired, or built for another machine.

    Its own type because the surface that reads a body has to tell "there is no such configuration
    here" -- which is the caller's question to answer and a 404 -- apart from "this machine could
    not read the one you asked for", which is a fault of the machine and not of the question.
    Matching on the words of a refusal is how those two come to be confused.
    """


def read_body(controller, profile):
    """One configuration as this machine stores it: the id it resolves to, and the exact text of its body.

    The text and not a re-rendering, because the point of showing it is to edit it. What a body
    carries is this machine's own data -- container-internal mount targets, engine identities, the
    operator's own notes about what was measured -- and no host path and no credential, which is
    what lets a page show a whole configuration rather than a summary of one.
    """
    name = resolve_profile(profile, controller.config_dir, controller.host)
    if name not in configurations_for(controller.config_dir, controller.host):
        raise NotOffered(unknown_profile(profile, controller.config_dir, controller.host))
    path = profiles_home(controller.config_dir, controller.host) / (name + '.json')
    require(path.is_file(), name + ': no configuration body at ' + str(path))
    return name, path.read_text()


def check_edit(profile, text):
    """What is wrong with an edited body, in words a person can act on, or None.

    Only the things a person gets wrong by hand are checked here: is it JSON, is it a configuration,
    does it still call itself what the file it is filed in is named. Everything that needs the asset
    library, the cards, the engine or the router is left to the install, which checks it under both
    locks against the whole registry -- and a refusal there costs a drain, where a refusal here
    costs nothing but a keystroke. The messages are about the operator's own document and name no
    path, which is what makes them safe to show verbatim.
    """
    try:
        body = json.loads(text)
    except ValueError as error:
        return 'This is not JSON this revision can read: ' + str(error)
    if not isinstance(body, dict):
        return 'A configuration is a JSON object, and what was saved is ' + type(body).__name__ + '.'
    identifier = body.get('id')
    if not isinstance(identifier, str) or not identifier:
        return ('This body states no id. It must call itself ' + profile +
            ', the name of the file it is filed in, and an edit keeps the configuration it edits.')
    if identifier != profile:
        return ('This body calls itself ' + identifier + ' and is filed as ' + profile +
            '. Giving a configuration another name is a rename, and a rename is a row in this '
            'machine\'s record and not a line in a body.')
    if 'schema_version' in body:
        if body['schema_version'] != VERSION:
            return ('Unknown recipe version ' + json.dumps(body['schema_version'])
                + '; this revision reads version ' + str(VERSION) + ' of a configuration.')
        if not (isinstance(body.get('services'), list) and body['services']):
            return 'A version ' + str(VERSION) + ' recipe needs at least one service.'
    return None


def edit(controller, profile, text, record=lambda fields: None, progress=lambda phase: None,
         operation_id=None):
    """Land one hand-edited configuration body, and redeploy it when it is the one serving.

    This is the runbook's stage -- edit -- preview -- install reached from a browser instead of a
    terminal, and it is the same act: a private copy of the machine's home, the edited body written
    into it, every configuration this machine offers rendered out of that copy, and the two directory
    names exchanged atomically before the ordinary transaction runs. An edit to the configuration
    that is serving therefore redeploys it, because the transaction is the one a switch runs; an edit
    to any other changes what the machine offers and republishes the catalog if that moved.

    `record` is handed the facts that have to survive a crash before the exchange happens -- above
    all the body as it was, which is the way back.
    """
    name, before = read_body(controller, profile)
    refusal = check_edit(name, text)
    require(refusal is None, refusal)
    directory = stage(controller)
    try:
        # The runbook's own convention -- `ensure_ascii=False` -- and the reason a save that changes
        # nothing is byte-identical to what was there. `atomic_json` escapes non-ASCII by default,
        # which would turn every `·` in a display name or a variant label into an escape sequence on
        # the first save: the same string once decoded, and a different file on disk.
        atomic_text(directory / (name + '.json'),
            json.dumps(json.loads(text), indent=2, ensure_ascii=False) + '\n')
        expected = fingerprint(controller, directory, preview(controller.config_dir, controller.host, directory))
        record({'candidate': str(directory), 'profile': name, 'expected': expected,
            # The way back, recorded before anything is exchanged: if this process stops between the
            # swap and the end of the transaction there is no later pass that remembers it.
            'before': before})
        return install_locked(controller, directory, expected, operation_id=operation_id,
            progress=progress)
    finally:
        # The candidate is a copy and the home is the record, and the receipt above carries the body
        # as it was. So nothing in it is worth keeping: not after a verified save, not after a
        # reversal, and not after a reversal that itself failed, because `revert_recipe` restores
        # from the receipt rather than from this directory. Leaving it behind would also leave a
        # machine accumulating a directory per edit, which is how a state directory starts to
        # describe itself less honestly than it does.
        discard(directory)


def discard(directory):
    """Forget a candidate directory. It is a copy, and the home is the record."""
    shutil.rmtree(Path(directory), ignore_errors=True)


def restore_body(controller, profile, text):
    """Put one configuration body back to the text it had before an edit that did not finish.

    A failed edit is already undone by the exchange `install_locked` reverses, so this is for the
    case that reversal cannot cover: the process stopped between swapping the directories and
    finishing the transaction. The machine then holds a body nobody verified while the release on
    record is the one that served, and the next boot would render the unverified body and find out
    the hard way. Writing the pre-edit text back is idempotent, asks nothing of the candidate
    directory, and leaves the home agreeing with the release that is actually serving. Returns
    whether anything changed.
    """
    name = resolve_profile(profile, controller.config_dir, controller.host)
    path = profiles_home(controller.config_dir, controller.host) / (name + '.json')
    require(path.is_file(), name + ': no configuration body at ' + str(path))
    if path.read_text() == text:
        return False
    # The text and not a re-parse of it: putting a document back means putting back the document this
    # machine had, and re-serialising would leave it meaning the same thing while no longer being the
    # thing that was there -- which is how a rollback starts to disagree with its own receipt.
    atomic_text(path, text)
    return True


def snapshot(directory):
    files = {}
    for path in sorted(directory.rglob('*')):
        require(not path.is_symlink(), 'Symlinks are not allowed in a registry')
        if path.is_file():
            files[str(path.relative_to(directory))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest(files)


def fingerprint(controller, directory, bundles):
    return digest(
        [
            controller.revision,
            controller.load('active.json')['bundle']['config_sha256'],
            snapshot(profiles_home(controller.config_dir, controller.host)),
            snapshot(directory),
            directory.name,
            {k: b['config_sha256'] for k, b in bundles.items()},
        ]
    )


def main():
    from .controller import Controller

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['stage', 'pin', 'preview', 'install', 'show', 'migrate'])
    parser.add_argument('--candidate')
    parser.add_argument('--inventory')
    parser.add_argument('--binaries')
    parser.add_argument('--expected')
    args = parser.parse_args()
    c = Controller()
    home = profiles_home(c.config_dir, c.host)
    if args.action == 'show':
        print(json.dumps(summary(preview(c.config_dir, c.host, home)), indent=2))
        return
    if args.action in ('stage', 'migrate'):
        candidate = Path(tempfile.mkdtemp(prefix='recipe-candidate-', dir=c.state))
        print(candidate, flush=True)
        if args.action == 'stage':
            shutil.copytree(home, candidate, dirs_exist_ok=True)
        else:
            convert(c.config_dir, c.host, candidate, read(args.inventory), read(args.binaries))
    else:
        candidate = c.state / named(args.candidate, 'candidate')
        require(
            candidate.name.startswith('recipe-candidate-')
            and candidate.is_dir()
            and not candidate.is_symlink()
            and candidate != home,
            'Unsafe candidate directory',
        )
        snapshot(candidate)
        if args.action == 'pin':
            pin_missing(c.host, candidate)
    if args.action == 'install':
        print(json.dumps(install(c, candidate, args.expected)))
    else:
        bundles = preview(c.config_dir, c.host, candidate)
        active = c.load('active.json')['bundle']
        changed = {name: b['compose'] != active['compose'] for name, b in bundles.items()}
        print(
            json.dumps(
                dict(
                    expected=fingerprint(c, candidate, bundles),
                    active=active['profile'],
                    changes_launch=changed,
                    preview=summary(bundles),
                ),
                indent=2,
            )
        )


if __name__ == '__main__':
    main()
