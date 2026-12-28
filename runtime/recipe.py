"""Compile a host's version 2 recipe into ordinary model definitions and private Strata settings.

No Docker, network or weight reads here. Only the controller can open a transition.
"""

import base64
import copy
import json
import math
import re
from pathlib import Path

from .config import GPU_UUID, require, require_router_context

VERSION = 2
NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,127}')
FLAG = re.compile(r'--[a-z][a-z0-9-]*')
PRESETS = {
    'thinking': {'temperature': 1.0, 'top_p': 0.95, 'top_k': 20, 'min_p': 0.0},
    'instruct': {'temperature': 0.7, 'top_p': 0.8, 'top_k': 20, 'min_p': 0.0, 'presence_penalty': 1.5},
}
# Only these deployment properties may be inherited from a trusted prepared model.
CONTAINER = (
    'read_only stop_grace_period ulimits tmpfs environment networks labels mem_limit '
    'memswap_limit shm_size ipc'
).split()
CACHE = ('mib', 'min_free_mib', 'slots', 'min_tokens')
MANAGED = set(
    """--model --pack --native --native-dense-gguf --expert-profile --expert-cache
--vision --vision-device --kv --kv-resident --max-context --spec --spec-min-p --mtp --prefill
--ple-gguf --ple-io --layer-split --vram-reserve-mib --rope-scaling --rope-scale --yarn-orig-ctx
--parallel --gpu --gpus --context --serve --port --host --alias --config --output --device
--engram --dspark --dspark-gguf --dspark-block --prefill-chunk --reserve-mib --no-expert-cache""".split()
)
MANAGED.update('--conversation-cache-' + key.replace('_', '-') for key in CACHE)

#: The DeepSeek-V4.1-Flash-1214 family. Its engine (`strata-dsv41`) is a strict-argparse program
#: that loads the GGUF shards directly -- a zero-pack-step family -- so it takes a different argv
#: vocabulary from the packed q4 engines and renders from its own flags.
DSV41_FAMILY = 'deepseek41'


def is_dsv41(family, server):
    """Whether this service is a DeepSeek-V4.1-Flash-1214 one. The variant family says so, and so do
    the server template's arch or the engine's program name -- a pinned engine or a hand-written
    template can state the family in any of the three, and all three name the same engine."""
    server = server or {}
    if family == DSV41_FAMILY or str(server.get('arch') or '') == DSV41_FAMILY:
        return True
    return str(server.get('exe') or '').rsplit('/', 1)[-1].startswith('strata-dsv41')


def fields(value, allowed, where):
    require(isinstance(value, dict), where + ' must be an object')
    extra = set(value) - set(allowed.split() if isinstance(allowed, str) else allowed)
    require(not extra, where + ' unknown setting(s) ' + ', '.join(sorted(extra)))
    return value


def integer(value, key, low=1, high=2**31 - 1):
    require(type(value) is int and low <= value <= high, f'{key} must be an integer in {low}..{high}')
    return value


def boolean(value, key):
    require(type(value) is bool, key + ' must be boolean')
    return value


def named(name, where):
    require(isinstance(name, str) and NAME.fullmatch(name), where + ' must be a simple name')
    return name


def lookup(mapping, name, where):
    require(isinstance(name, str) and name in mapping, 'Unknown ' + where + ' ' + str(name))
    return copy.deepcopy(mapping[name])


def encode(obj):
    return base64.b64encode(
        json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    ).decode()


def decode(text):
    return json.loads(base64.b64decode(text))


def split(counts, n, layers):
    if counts == 'auto':
        return 'auto'
    require(isinstance(counts, list) and len(counts) == n, 'One layer count per selected text GPU')
    for count in counts:
        integer(count, 'layer count')
    require(sum(counts) == layers, f'Layer counts must total {layers}')
    return ','.join(str(sum(counts[:i])) for i in range(1, n)) or 'auto'


def placement(host, inventory, spec, layers, engine):
    fields(spec, 'text vision stage_order layer_counts', 'placement')
    selected = spec['text']
    require(isinstance(selected, list) and selected, 'Select at least one text card')
    cards = {entry['uuid']: entry for entry in inventory.values()}
    require(
        len(cards) == len(inventory) and all(re.fullmatch(GPU_UUID, uid) for uid in cards),
        'Inventory requires unique GPU UUIDs',
    )
    bus = host.get('bus_order') or list(cards)
    require(
        len(bus) == len(set(bus)) and set(bus) == set(cards),
        'Inventory and bus_order must name the same cards once',
    )

    def card(ref):
        entry = lookup(inventory, ref, 'GPU') if ref not in cards else cards[ref]
        if engine.get('cuda_architectures'):
            require(
                str(entry['arch']) in {str(a) for a in engine['cuda_architectures']},
                'Engine lacks CUDA architecture for ' + ref,
            )
        return entry['uuid']

    text = [card(i) for i in selected]
    require(len(text) == len(set(text)), 'Text placement repeats a GPU')
    vision = spec.get('vision')
    if isinstance(vision, dict):
        fields(vision, 'device projector', 'vision')
        vision = vision['device']
        require(vision is not None, 'Select a vision GPU')
    vision = card(vision) if vision is not None else None
    reserved = [g for g in bus if g in text or g == vision]
    order = spec.get('stage_order', 'as_given')
    require(order in ('as_given', 'auto'), 'stage_order must be as_given or auto')
    boundary = split(spec.get('layer_counts', 'auto'), len(text), layers)
    require(order == 'as_given' or boundary == 'auto', 'Manual layer counts require as_given order')
    return dict(
        text=text,
        names=[cards[g]['name'] for g in text],
        reserved=reserved,
        indices=[reserved.index(g) for g in text],
        stage_order=order,
        split=boundary,
        vision=vision,
        vision_index=reserved.index(vision) if vision else None,
        vision_name=cards[vision]['name'] if vision else None,
    )


def extensions(rules, values, used):
    """Capability declarations are per pinned engine, never executable shell fragments."""
    fields(values, rules.keys(), 'extensions')
    args = []
    for name, value in sorted(values.items()):
        rule = fields(rules[name], 'flag type choices min max', 'extension ' + name)
        key = rule['flag']
        require(
            FLAG.fullmatch(key) and key not in MANAGED and key not in used and key not in args,
            'Conflicting extension ' + name,
        )
        kind = rule['type']
        if kind == 'switch':
            if boolean(value, name):
                args.append(key)
            continue
        if kind in ('int', 'number'):
            require(
                (type(value) is int or (kind == 'number' and type(value) is float))
                and math.isfinite(value)
                and rule.get('min', -math.inf) <= value <= rule.get('max', math.inf),
                'Invalid value for ' + name,
            )
        else:
            require(kind == 'enum' and isinstance(value, str) and value in rule['choices'], 'Invalid ' + name)
        args.extend([key, str(value)])
    return args


def compile_recipe(recipe, library, host, shared):
    fields(recipe, 'schema_version id hosts services variant_label', 'recipe')
    require(
        recipe['schema_version'] == VERSION and library['schema_version'] == VERSION, 'Unknown recipe version'
    )
    fields(library, 'schema_version inventory models tables drafts extensions projectors engines', 'library')
    name = named(recipe['id'], 'recipe id')
    services = recipe['services']
    require(isinstance(services, list) and services, 'Recipe needs at least one service')
    models = [
        compile_service(name, recipe['hosts'], service, library, host, shared, len(services) == 1)
        for service in services
    ]
    for label, keys in (
        ('service', [m['arguments']['--alias'] for m in models]),
        ('container', [m['container_name'] for m in models]),
        ('workspace', [str(Path(m['workspace']['path'])) for m in models]),
        ('port', [m['host_port'] for m in models]),
        ('router alias', [a for m in models for a in m['catalog'].get('aliases', [])]),
        ('text GPU', [u for m in models for u in m['text_gpu_uuids']]),
    ):
        require(len(keys) == len(set(keys)), 'Duplicate ' + label + ' in recipe')
    for model in models:
        v = model['_plan']['vision']
        require(
            not any(v in other['text_gpu_uuids'] for other in models if model is not other),
            'A vision GPU cannot occupy another service’s text card',
        )
        model['_plan']['shared'] = bool(v and sum(m['_plan']['vision'] == v for m in models) > 1)
    return {
        **models[0],
        '_services': models,
        'models': [name],
        'variant_label': recipe.get('variant_label', ''),
    }


def compile_service(name, hosts, s, library, host, shared, solo):
    fields(
        s,
        """id container_name host_port aliases display_name engine model quantization placement
        context kv engram draft prefill_tokens expert_cache vram_reserve_mib conversation_cache
        sampling tool_call_recovery reasoning_close_retry extensions thinking effort""",
        'service',
    )
    alias = named(s['id'], 'service id')
    model = lookup(library['models'], s['model'], 'model')
    fields(model, 'variants', 'model')
    quant = named(s['quantization'], 'quantization')
    v = lookup(model['variants'], quant, 'quantization for ' + s['model'])
    fields(
        v,
        """engine family source workspace artifacts prepared server vision pack native native_dense quantization
        expert_profile layers catalog container retention options draft engram flags table_target static_args""",
        'model variant',
    )
    require(quant == v['quantization'], 'Quantization differs from prepared variant')
    dsv41 = is_dsv41(v['family'], v.get('server'))
    eid = s.get('engine', v['engine'])
    require(eid == v['engine'], 'Prepared variant was built for a different engine')
    pins = library.get('engines', {})
    require(not set(pins).intersection(shared['engines']), 'Local pins must have unique names')
    if eid in pins:
        pin = fields(
            pins[eid], 'adapter tag image_id revision cuda_architectures reasoning_close_retry', 'engine pin'
        )
        engine = lookup(shared['engines'], pin['adapter'], 'adapter')
        for key in ('tag', 'image_id', 'revision', 'cuda_architectures'):
            require(pin[key], 'Missing engine pin ' + key)
            engine[key] = pin[key]
        require(re.fullmatch(r'sha256:[0-9a-f]{64}', engine['image_id']), 'Invalid image digest')
        # The adapter's reasoning_close_retry receipt names the image the receipt was recorded
        # against. A pin re-points an adapter at a different image -- an overlay rebuilt from the
        # same entry point -- so the adapter's receipt no longer describes it and would refuse the
        # render. A pin may therefore carry its own receipt for the image it names; the receipt is
        # a statement about that image's entry point bytes, recorded when the image was built.
        receipt = pin.get('reasoning_close_retry')
        if receipt is not None:
            fields(receipt, 'image_id why entrypoint_sha256', 'engine pin receipt')
            require(
                re.fullmatch(r'sha256:[0-9a-f]{64}', str(receipt.get('image_id') or '')),
                'Invalid engine pin receipt image digest',
            )
            require(bool(str(receipt.get('why') or '').strip()), 'Engine pin receipt needs a why')
            stated = receipt.get('entrypoint_sha256')
            require(
                stated is None or re.fullmatch(r'[0-9a-f]{64}', str(stated)),
                'Invalid engine pin receipt entrypoint digest',
            )
            engine['reasoning_close_retry'] = receipt
    else:
        engine = lookup(shared['engines'], eid, 'engine')
    require(engine.get('interface') == 'environment', 'Version 2 requires a Strata adapter')
    place = placement(host, library['inventory'], s['placement'], integer(v['layers'], 'layers'), engine)
    ctx = fields(s.get('context', {}), 'tokens slots rope_scaling scale original_tokens', 'context')
    window = ctx.get('tokens', 131072)
    require_router_context(window)
    slots = integer(ctx.get('slots', 1), 'slots', 1, 2 if solo else 1)
    require(slots == 1 or v.get('flags', {}).get('parallel'), 'This adapter supports one slot')
    require_router_context(window * slots)
    kv = fields(s.get('kv', {}), 'format resident_tokens', 'kv')
    fmt = kv.get('format', 'int8')
    flags = fields(v.get('flags', {}), 'kv_formats parallel draft_style', 'adapter flags')
    require(fmt in flags.get('kv_formats', ['int8', 'fp16']), 'Unsupported KV format')
    resident = integer(kv.get('resident_tokens', min(window, 32768)), 'resident_tokens', 0, window * slots)
    prefill = s.get('prefill_tokens', 'auto')
    expert = s.get('expert_cache', 'auto')
    for key, value in [('prefill_tokens', prefill), ('expert_cache', expert)]:
        if value != 'auto':
            integer(value, key, 1 if key == 'prefill_tokens' else 0)
    if dsv41:
        # The dsv41 engine keeps its expert cache on by default and takes only the inverse switch;
        # a slot count is a q4 vocabulary with no dsv41 flag behind it.
        require(
            expert == 'auto' or expert == 0,
            'This engine maps the expert cache to on or off only; state "auto" or 0, or use an '
            'extension for --vram-experts or --ssd-cache',
        )
    reserve = integer(s.get('vram_reserve_mib', 512), 'vram_reserve_mib', 0)
    memory = {card['uuid']: card.get('memory_mib') for card in library['inventory'].values()}
    for uid in place['text']:
        require(not memory[uid] or reserve < memory[uid], 'VRAM reserve exceeds card capacity')
    container = fields(v['container'], CONTAINER, 'container')
    env = container.setdefault('environment', {})
    reserved_env = set(engine['environment'].values()) | {
        'CUDA_VISIBLE_DEVICES',
        'AI_RUNTIME_PLAN',
        'STRATA_PLE_AUTO_RAM',
        'NVIDIA_VISIBLE_DEVICES',
        'VRAM_RESERVE_MIB',
    }
    require(not reserved_env.intersection(env), 'Container repeats managed settings')
    env.update(CUDA_VISIBLE_DEVICES=','.join(map(str, place['indices'])), VRAM_RESERVE_MIB=str(reserve))
    container_name = named(s.get('container_name', alias), 'container name')
    if 'container_name' not in s or not env.get('STRATA_ALLOWED_HOSTS'):
        container['networks'] = {'router': {'aliases': [container_name]}}
        env['STRATA_ALLOWED_HOSTS'] = container_name
    options = fields(v.get('options', {}), '--kv-streaming --low-ram --host --port', 'setup options')
    options.update(
        {
            '--alias': alias,
            '--family': v['family'],
            '--quant': quant,
            '--model': v['source'],
            '--gpus': env['CUDA_VISIBLE_DEVICES'],
            '--kv': fmt,
            '--layer-split': place['split'],
            '--vision': 'gpu' if place['vision'] else 'no',
        }
    )
    sampling = s.get('sampling', 'thinking')
    require(sampling in (*PRESETS, 'off'), 'Unknown sampling preset')
    options['--sampling'] = sampling
    server = fields(
        v['server'],
        """exe cwd tokenizer model_name arch lib_dirs log port host drafting
        env own_gguf_dir shape_title""",
        'server template',
    )

    def binary(exe):
        path = Path(exe)
        require(
            path.is_relative_to('/opt/strata') and '..' not in path.parts,
            'Adapter executable must be in the pinned image',
        )

    binary(server['exe'])
    if v.get('vision'):
        binary(v['vision']['exe'])
    # The dsv41 engine reads pictures through its own tower, which the engine places on its first
    # device. The vision card is therefore part of the engine's visible set and first in it, in a
    # stated order: the engine places its own lanes by free VRAM and the serve layer's speed
    # reordering (a q4 stage heuristic) has nothing to stage here.
    server.update(
        gpu=([place['vision_index'], *place['indices']] if dsv41 and place['vision'] else place['indices']),
        gpus_asked=True,
        layer_split=place['split'],
        gpu_order='as_given' if dsv41 else place['stage_order'],
        answer_room=False,
        user_args=[],
        parallel=slots,
    )
    if sampling != 'off':
        server['sampling'] = PRESETS[sampling]
    for key in ('tool_call_recovery', 'reasoning_close_retry'):
        option = '--' + key.replace('_', '-')
        if option in engine['environment']:
            server[key] = boolean(s.get(key, False), key)
            options[option] = 'on' if server[key] else 'off'
        else:
            require(key not in s, 'Unsupported ' + key)
    for key in ('thinking', 'effort'):
        if key in s:
            require(
                s[key] in (('on', 'off') if key == 'thinking' else ('none', 'low', 'medium', 'high', 'max')),
                'Invalid ' + key,
            )
            server[key] = s[key]
    args = []

    def arg(flag, value):
        args.extend([flag, str(value)])

    if dsv41:
        # The zero-pack-step family: the engine discovers the shard set from shard one. Its kind
        # adapter reads --model first, and the engram/DSpark/projector sidecars anchor on it.
        arg('--model', v['source'])
    else:
        arg('--pack', v['pack'])
        arg('--native', v['native'])
        if v.get('native_dense'):
            arg('--native-dense-gguf', v['native_dense'])
    mounts = v['artifacts']
    table = fields(s.get('engram', {}), 'artifact placement stage_in_tmpfs', 'engram')
    tname = table.get('artifact', v.get('engram'))
    ram = table.get('placement', 'auto')
    require(ram in ('auto', 'locked_ram', 'direct'), 'Invalid engram placement')
    tmpfs = boolean(table.get('stage_in_tmpfs', False), 'stage_in_tmpfs')
    require(tname or (ram == 'auto' and not tmpfs), 'No standalone engram')
    require(not tmpfs or ram == 'locked_ram', 'Staging requires locked_ram')
    if tname:
        require(v.get('engram'), 'This variant has no standalone table slot')
        ref = lookup(library['tables'], tname, 'engram')
        require(v['family'] == ref['family'], 'Engram family mismatch')
        target = v['table_target']
        mounts.append({**ref['file'], 'target': target})
        # --ple-gguf stays a declared setting on every family: it is what the tmpfs staging and the
        # residency check anchor on. On the engine's argv it becomes --engram for dsv41, whose
        # sidecar auto-wire only recognises the family's own engram filenames beside the model and
        # would miss a table mounted under its original shard name.
        options['--ple-gguf'] = target
        arg('--engram' if dsv41 else '--ple-gguf', target)
        if ram == 'direct' and not dsv41:
            arg('--ple-io', 'direct')
        if ram == 'locked_ram':
            container.setdefault('ulimits', {})['memlock'] = -1
    else:
        require(not v.get('engram'), 'This variant requires a standalone table')
        options['--ple-gguf'] = 'off'
    if v.get('expert_profile'):
        arg('--expert-profile', v['expert_profile'])
    if dsv41:
        # The dsv41 engine's own vocabulary. Its KV is internal (CSA2 + FP4 rows sized by the
        # engine), so --kv and --kv-resident have no flag here and stay declared settings only;
        # --prefill is --prefill-chunk and the VRAM reserve is --reserve-mib. The layer split is
        # stated for the record and for the live check; this engine balances its own split and
        # accepts the flag to say so.
        arg('--reserve-mib', reserve)
        arg('--max-context', window * slots)
        if prefill != 'auto':
            arg('--prefill-chunk', prefill)
        if expert == 0:
            args.append('--no-expert-cache')
        arg('--layer-split', place['split'])
    else:
        for key, val in (
            ('--expert-cache', expert),
            ('--prefill', prefill),
            ('--vram-reserve-mib', reserve),
            ('--kv', fmt),
            ('--max-context', window * slots),
        ):
            arg(key, val)
        if resident:
            arg('--kv-resident', resident)
    if place['vision']:
        require(v.get('vision') and '--vision-device' in engine['environment'], 'No vision adapter')
        mmproj = v['vision']['mmproj']
        vision_spec = s['placement']['vision']
        if isinstance(vision_spec, dict) and 'projector' in vision_spec:
            replacement = lookup(library['projectors'], vision_spec['projector'], 'projector')
            require(replacement['family'] == v['family'], 'Projector family mismatch')
            mounts[:] = [item for item in mounts if item['target'] != mmproj]
            mounts.append({**replacement['file'], 'target': mmproj})
            v['catalog']['mmproj_revision'] = replacement['revision']
        if dsv41:
            # The engine reads pictures through its own tower. Its kind adapter wires --mmproj and
            # --vision-mode from these run-config keys; a separate reader section would start a
            # reader process this engine does not speak to. The mode is stated: the engine's own
            # rule is a CPU tower below ~22 GiB of discrete VRAM, and a dedicated vision card is
            # chosen to encode on a GPU.
            server['dsv41_mmproj'] = mmproj
            server['dsv41_vision_device'] = 'gpu'
        else:
            server['vision'] = {**v['vision'], 'gpu': True, 'cuda_device': place['vision_index']}
            args.append('--vision')
    cache = fields(s.get('conversation_cache', {}), CACHE, 'conversation_cache')
    if '--conversation-cache-mib' in engine['environment']:
        cache = {'mib': 0, **cache}
        require(cache['mib'] or len(cache) == 1, 'Disabled cache cannot have settings')
    if cache.get('mib', 0) and '--conversation-cache-min-tokens' in engine['environment']:
        cache = {'min_tokens': 1024, **cache}
    for field in CACHE:
        if field in cache:
            k = '--conversation-cache-' + field.replace('_', '-')
            options[k] = str(integer(cache[field], k, 0 if field in ('mib', 'min_tokens') else 1))
            if options[k] == '0' and field == 'mib':
                options[k] = 'off'
            if not dsv41:
                # The dsv41 engine has no conversation-cache flags of its own; the serve layer's
                # cache machinery probes the engine program for them and leaves the engine alone
                # where it has none. A stated setting remains a declared setting; it just does not
                # reach an argv the engine would refuse.
                arg(k, cache[field])
    method = ctx.get('rope_scaling', 'none')
    if dsv41:
        # The engine carries its own RoPE scaling in the GGUF; there is no rope flag in its argv.
        require(method == 'none', 'This engine carries its own RoPE scaling; state none')
    if '--rope-scaling' in engine['environment']:
        options['--rope-scaling'] = method
    else:
        require(method == 'none', 'Engine does not expose RoPE scaling')
    if method != 'none':
        arg('--rope-scaling', method)
    for field, k in [('scale', '--rope-scale'), ('original_tokens', '--yarn-orig-ctx')]:
        if field in ctx:
            require(
                method != 'none' and (field != 'original_tokens' or method == 'yarn'), 'Unexpected ' + field
            )
            options[k] = str(ctx[field])
            arg(k, ctx[field])

    draft = fields(s.get('draft', {}), 'runtime depth min_p', 'draft')
    rt = draft.get('runtime', v.get('draft'))
    style = flags.get('draft_style', 'native')
    require(style in ('qwen4', 'native'), 'Unknown draft_style')
    draft_target = None
    if rt:
        ref = lookup(library['drafts'], rt, 'draft runtime')
        require(ref['family'] == v['family'], 'Draft family mismatch')
        depth = integer(draft.get('depth', 3), 'draft depth', 1, 16)
        prob = draft.get('min_p', 0.5)
        require(type(prob) in (int, float) and 0 <= prob <= 1, 'Invalid draft min_p')
        mounts.extend(ref['artifacts'])
        draft_target = ref['target']
        if dsv41:
            # The DSpark-3 drafter is a single GGUF, not the packed MTP runtime's four files, and
            # its depth is the engine's --dspark-block. The engine's confidence floor is its own;
            # a stated minimum probability has no flag behind it here.
            require(
                len(ref['artifacts']) == 1 and ref['artifacts'][0]['target'].endswith('.gguf'),
                'A DSpark drafter is a single GGUF',
            )
            require(
                'min_p' not in draft,
                'This engine fixes its drafter confidence floor itself; remove min_p, or use an '
                'extension or a fixed option for --dspark-conf',
            )
            draft_target = ref['artifacts'][0]['target']
            arg('--dspark-gguf', draft_target)
            arg('--dspark-block', depth)
        else:
            if style == 'qwen4':
                require(prob == 0.5, 'This Qwen4 server fixes --spec-min-p at 0.5')
                server.update(qwen4_mtp=ref['target'], qwen4_mtp_mode='on', qwen4_mtp_spec=depth)
            else:
                arg('--mtp', ref['target'])
            arg('--spec', depth)
            arg('--spec-min-p', prob)
    else:
        require(not set(draft).intersection({'depth', 'min_p'}), 'Draft settings require a runtime')
        server.update(mtp=False, drafting='off')
        if style == 'qwen4':
            server['qwen4_mtp_mode'] = 'off'
            arg('--spec', 2)
    extra_start = len(args)
    for flag, value in v.get('static_args', {}).items():
        require(FLAG.fullmatch(flag) and flag not in MANAGED and flag not in args, 'Reserved option ' + flag)
        require(
            isinstance(value, list) and all(isinstance(x, str) and not x.startswith('--') for x in value),
            'Invalid fixed option values',
        )
        args.extend([flag, *value])
    args.extend(extensions(library.get('extensions', {}).get(eid, {}), s.get('extensions', {}), args))
    server['args'] = args
    require(all(type(a.get('bytes')) is int and a['bytes'] > 0 for a in mounts), 'Missing artifact size')
    require(isinstance(v['workspace'], str) and v['workspace'].strip('/'), 'Missing workspace')
    targets = {a['target'] for a in mounts}
    require(
        all(
            Path(t).parent != Path('/')
            and t.startswith('/weights/')
            and '..' not in Path(t).parts
            and '$' not in t
            for t in targets
        ),
        'Unsafe weight target',
    )
    require(v['source'] in targets, 'Main artifact missing')
    # Check every input to every service, including assets stored under the prepared workspace.
    prepared = v['prepared']
    paths = targets | {
        '/data/' + str(Path(a['path']).relative_to(v['workspace']))
        for a in prepared + mounts
        if Path(a['path']).is_relative_to(v['workspace'])
    }
    if dsv41:
        # A zero-pack-step family: the engine loads the shard set directly, so there is no packed
        # index or dense file to find. The serve layer still needs the tokenizer.
        require(
            any(t.startswith(server['tokenizer'] + '/') for t in paths),
            'Missing tokenizer',
        )
    else:
        require(
            v['pack'] + '/index.txt' in paths
            and v['pack'] + '/dense.bin' in paths
            and any(t.startswith(server['tokenizer'] + '/') for t in paths),
            'Incomplete pack or tokenizer',
        )
    for path in (
        v['native'],
        v.get('native_dense'),
        v.get('expert_profile'),
        server.get('vision', {}).get('model'),
        server.get('vision', {}).get('mmproj'),
        server.get('dsv41_mmproj'),
    ):
        if path:
            require(path in paths or path.startswith('/opt/strata/'), 'Missing model input ' + path)
    if rt:
        if dsv41:
            require(draft_target in paths, 'Incomplete DSpark assets')
        else:
            parts = ['dense.bin', 'dense.txt', 'experts.bin'] + (
                ['experts.txt'] if style == 'qwen4' else ['draft_vocab.bin']
            )
            require(all(ref['target'] + '/' + f in paths for f in parts), 'Incomplete MTP assets')
    for item in prepared:
        require(
            Path(item['path']).is_relative_to(v['workspace'])
            and '..' not in Path(item['path']).parts
            and re.fullmatch('[0-9a-f]{64}', item['sha256'])
            and item['bytes'] >= 0,
            'Invalid prepared artifact',
        )
    catalog = v['catalog']
    if 'container_name' not in s or 'backend_url' not in catalog:
        catalog['backend_url'] = 'http://' + container_name + ':8080'
    aliases = s.get('aliases', [])
    require(isinstance(aliases, list) and all(named(a, 'alias') for a in aliases), 'Invalid aliases')
    catalog.update(
        aliases=aliases,
        input_modalities=['text', 'image'] if place['vision'] else ['text'],
        mtp={
            'enabled': bool(rt),
            **({
                'type': 'dspark-3' if dsv41 else 'strata-mtp-rt',
                'detail': f'{rt}, depth {depth}',
            } if rt else {}),
        },
    )
    catalog['capability_profile'].update(vision=bool(place['vision']), speculative=bool(rt))
    catalog.pop('deployment_warnings', None)
    plan = {
        **place,
        'server': server,
        'quantization': quant,
        'model': s['model'],
        'adapter_version': VERSION,
        'prepared': prepared,
        'extra_args': args[extra_start:],
        'draft_target': draft_target,
        'engram': tname,
        'draft': rt,
    }
    return dict(
        id=name,
        hosts=hosts,
        engine=eid,
        _engine=engine,
        arguments=options,
        argument_order=list(options),
        gpu_group='all' if solo else 'assigned',
        text_gpu_uuids=place['text'],
        exclusive=solo,
        container=container,
        container_name=container_name,
        host_port=integer(s['host_port'], 'port', 1, 65535),
        display_name=s.get('display_name', s['model'] + ' ' + quant),
        catalog=catalog,
        context_tokens=window,
        parallel_slots=slots,
        workspace={'path': v['workspace'], 'target': '/data'},
        artifacts=mounts,
        require_ple_ram=ram == 'locked_ram',
        ple_tmpfs=tmpfs,
        _plan=plan,
    )


# Embedded in the immutable Compose document so that restoring a release restores the exact adapter.
# Only the container's private tmpfs is written. No persisted config edits or setup pass on a warm start.
START = """import base64, json, os, tempfile
plan = json.loads(base64.b64decode(os.environ['AI_RUNTIME_PLAN']))
with tempfile.NamedTemporaryFile(mode='w', dir='/tmp', prefix='recipe-', suffix='.json', delete=False) as f:
    json.dump(plan, f)
python = '/opt/strata/.venv/bin/python'
os.execv(python, [python, 'serve/server.py', '--engine', 'strata', '--config', f.name, '--port', '8080'])
"""


def attach(definition, cfg):
    plan = definition['_plan']
    data = encode(plan['server'])
    require(len(data) < 100000, 'Launch plan too large')
    cfg['environment']['AI_RUNTIME_PLAN'] = data
    cfg['entrypoint'] = ['python3', '-I', '-c', START]


def verify_process(plan, argv, cuda, vision=None):
    """Run after health and before publication. Require the inference child to honor the recipe."""
    want = plan['server']
    dsv41 = is_dsv41(None, want)
    # On the packed families the engine runs on the text cards and the picture encoder is a
    # separate process with a card of its own. On dsv41 the engine reads pictures through its own
    # tower on its first device, so the engine's visible set is the text cards plus the vision
    # card, and there is no encoder process to check.
    expected = [str(i) for i in (want.get('gpu') if dsv41 else plan['indices'])]
    actual = cuda.split(',')
    require(
        actual == expected if plan['stage_order'] == 'as_given' else sorted(actual) == sorted(expected),
        'Strata text GPU placement differs from recipe',
    )
    args = want['args']

    def value(a, flag):
        if flag not in a:
            return None
        require(a.count(flag) == 1 and a.index(flag) + 1 < len(a), 'Malformed ' + flag)
        return a[a.index(flag) + 1]

    if dsv41:
        flags = (
            '--model',
            '--engram',
            '--dspark-gguf',
            '--dspark-block',
            '--expert-profile',
            '--prefill-chunk',
            '--reserve-mib',
            '--max-context',
            '--layer-split',
            '--rope-scaling',
            '--rope-scale',
            '--yarn-orig-ctx',
            '--conversation-cache-mib',
            '--conversation-cache-min-free-mib',
            '--conversation-cache-slots',
            '--conversation-cache-min-tokens',
        )
    else:
        flags = (
            '--pack',
            '--native',
            '--native-dense-gguf',
            '--expert-profile',
            '--ple-gguf',
            '--ple-io',
            '--kv',
            '--kv-resident',
            '--max-context',
            '--prefill',
            '--expert-cache',
            '--vram-reserve-mib',
            '--rope-scaling',
            '--rope-scale',
            '--yarn-orig-ctx',
            '--spec',
            '--spec-min-p',
            '--conversation-cache-mib',
            '--conversation-cache-min-free-mib',
            '--conversation-cache-slots',
            '--conversation-cache-min-tokens',
        )
    for flag in flags:
        require(value(argv, flag) == value(args, flag), 'Strata differs from recipe for ' + flag)
    extra = plan.get('extra_args', [])
    for index, key in enumerate(extra):
        if key.startswith('--'):
            end = next((i for i in range(index + 1, len(extra)) if extra[i].startswith('--')), len(extra))
            require(
                argv.count(key) == 1
                and argv[argv.index(key) : argv.index(key) + end - index] == extra[index:end],
                'Strata differs from recipe for ' + key,
            )
    if want.get('parallel', 1) > 1:
        require(value(argv, '--parallel') == str(want['parallel']), 'Unexpected slot count')
    if dsv41:
        require(value(argv, '--dspark-gguf') == plan['draft_target'], 'Unexpected DSpark runtime')
        # A bare switch: its presence is the setting, and it takes no value to compare.
        require(
            ('--no-expert-cache' in argv) == ('--no-expert-cache' in args),
            'Strata differs from recipe for --no-expert-cache',
        )
        if plan['vision'] is not None:
            require('--mmproj' in argv and '--vision-mode' in argv, 'Unexpected vision mode')
            require(
                value(argv, '--vision-mode') == want.get('dsv41_vision_device'),
                'Unexpected vision mode',
            )
    else:
        require(value(argv, '--mtp') == plan['draft_target'], 'Unexpected MTP runtime')
        if len(expected) > 1:
            require(value(argv, '--layer-split') == plan['split'], 'Unexpected layer split')
        require(('--vision' in argv) == (plan['vision'] is not None), 'Unexpected vision mode')
        if plan['vision'] is not None:
            require(vision == str(plan['vision_index']), 'Unexpected vision GPU')


PROBE = """import json, os, pathlib
out = {}
root = pathlib.Path(os.environ.get('STRATA_PROBE_PROC', '/proc'))
for comm in root.glob('[0-9]*/comm'):
    try:
        if comm.read_text().strip() not in ('strata-host', 'strata', 'strata-vision', 'strata-dsv41'):
            continue
        argv=(comm.parent/'cmdline').read_bytes().decode().strip('\\0').split('\\0')
        cuda=next((s.split(b'=',1)[1].decode() for s in (comm.parent/'environ').read_bytes().split(b'\\0')
                   if s.startswith(b'CUDA_VISIBLE_DEVICES=')), '')
        if '--serve' in argv and ('--pack' in argv or '--model' in argv):
            out.update(argv=argv, cuda=cuda)
        elif 'strata-vision' in argv[0]:
            out.update(vision=cuda)
    except (FileNotFoundError, ProcessLookupError):
        pass
print(json.dumps(out))
"""


# The image's own argument builder may remove unsupported switches. Run it without
# controllers, network, writable mounts, or GPU access before any workload drain.
BUILD_ARGS = """import base64, json, os, sys
sys.path.insert(0,'serve')
import server
c=json.loads(base64.b64decode(sys.argv[1]))
for section in (c,c.get('vision')):
    if section and not os.access(section['exe'],os.X_OK):
        raise RuntimeError('Pinned image is missing a required executable')
print(json.dumps(server.engine_args(c)))
"""


def check_adapter(system, entry, cfg):
    plan = entry['recipe']
    binds = []
    for mount in entry['mounts']:
        source = mount['source']
        target = mount['target']
        if target == '/run/ai-runtime-ple.gguf':
            target = cfg['environment']['PLE_GGUF']
        require(',' not in source and ',' not in target, 'Invalid adapter bind path')
        binds.extend(['--mount', 'type=bind,source=' + source + ',target=' + target + ',readonly'])
    raw = system.docker(
        'run',
        '--rm',
        '--network',
        'none',
        '--read-only',
        '--tmpfs',
        '/tmp',
        *binds,
        '--entrypoint',
        '/opt/strata/.venv/bin/python',
        entry['engine']['image_id'],
        '-B',
        '-c',
        BUILD_ARGS,
        cfg['environment']['AI_RUNTIME_PLAN'],
        timeout=90,
    )
    argv = json.loads(raw.splitlines()[-1])
    verify_process(
        plan,
        argv,
        ','.join(map(str, plan['server'].get('gpu', plan['indices']))),
        str(plan['vision_index']),
    )
