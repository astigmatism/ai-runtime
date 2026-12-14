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
    digest,
    machine_registry,
    models_of,
    profile_body,
    profiles_home,
    read,
    render,
    require,
)
from .recipe import CACHE, VERSION, named
from .system import atomic_json, lock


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


def install(controller, directory, expected):
    """Re-render, validate all services, exchange registries, then use the ordinary transaction."""
    state = controller.state
    with lock(state / 'update.lock'), lock(state / 'runtime.lock'):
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
            result = controller._transition_locked(name)
        except BaseException:
            exchange(directory, home)
            raise
        return result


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
