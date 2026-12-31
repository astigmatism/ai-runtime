import copy
import hashlib
import json
import re
from pathlib import Path
import shutil
import tempfile
import unittest

import machine
from models import CODING, CODING_Q6K, EVERYDAY, STRATA_DAISY, STRATA_PAIR, STRATA_SOLO
from runtime.system import atomic_json
from runtime.config import (ALIAS_MAX, CONTAINER_CONTRACT, NAME_MAX, PROFILES_VERSION, REGISTRY_FILE,
    ALIASES_VERSION, ROUTER_CONTEXT_LIMIT, available_profiles, belongs_to_host, card_model,
    catalog_names, clean_alias, configurations_for, host_display_name, host_name, is_exclusive,
    machine_registry, model_id, models_of, nameable_models, default_name, default_profile, digest,
    display_name, engine_interface, merge_settings, profile_body, profiles_home, read,
    power_plan, power_plan_for_name, power_plans, power_request, power_rung, read_aliases,
    power_set_cards, power_set_entry, power_set_name, power_set_request,
    read_power_sets, read_power_registry, render, resolve_profile, service_engine, service_key,
    text_gpus, unknown_profile)

ROOT = Path(__file__).resolve().parents[1]
BASELINE = read(ROOT / 'tests/fixtures/legacy-fingerprints.json')
# The fixture host states the directory it keeps its own configurations in, which is what a deployed
# host.json states and what separates asking a machine from asking a checkout. The bodies these tests
# render live in that directory; the checkout's `config/` holds the engines they name and no
# configuration of its own, because a configuration is a measurement of one machine and a checkout is
# not a machine.
BASELINE['host'] = machine.HOST
VISION = 'GPU-465a9a1e-fcb9-27f2-8f6a-cca1c30de981'


def profile_file(name):
    """What one profile file says, since half of these tests ask what a file states."""
    return read(machine.HOME / (name + '.json'))


def config_with(name, **changes):
    """A machine with one of its profile files edited.

    A refusal worth reaching through a real file: the same edit applied to a dict in memory skips the
    part of the rule that lives in how a profile is found and read on disk. The whole machine is copied
    -- the source's config directory, and this machine's own home beside it -- and the host returned
    with it states that home, because the edit was made on a machine and a render has to be told which
    one it is asking.
    """
    config, home, host = machine.tree(Path(tempfile.mkdtemp()))
    path = home / (name + '.json')
    definition = read(path)
    definition.update(changes)
    path.write_text(json.dumps(definition))
    return config, home, host


def one_pair_host(machine_id):
    """A machine with one text pair, for a configuration that loads one model on it.

    The alternative is four cards and one model, which render refuses -- correctly: a declared card
    with nothing placed on it is a card the operator believes is serving.
    """
    host = copy.deepcopy(BASELINE['host'])
    return {'model_root': host['model_root'], 'router_state_dir': host['router_state_dir'],
        'router_admin_url': host['router_admin_url'], 'router_admin_header': host['router_admin_header'],
        'uid': host['uid'], 'gid': host['gid'], 'host_id': machine_id,
        'profiles_dir': host['profiles_dir'],
        'gpu_ids': {'daytime': host['gpu_ids']['daytime']},
        'gpu_names': {'daytime': host['gpu_names']['daytime']}}


def exclusive(name):
    """Whether the model a configuration is named after owns every text GPU of this host."""
    return is_exclusive(profile_file(name))


# What the fixture machine offers is in its own record, and the shapes its configurations are in are in
# their `models` lists: one model across every card, or several with the cards divided. Nothing here may
# assume the answer the way a `role` used to. `SELECTED` is the machine saying which configurations it
# offers, in the order it says them; `selectable_at()` below is the bodies that answer to those names,
# and RegistryTests is where the two are compared.
SELECTED = tuple(machine.record()['selectable'])
# A retired name is never selectable and never silently resolves -- it refuses and says what to use
# instead -- because its backends are described nowhere any more. A *renamed* one does resolve, for the
# opposite reason: the same backends are still there. Both are the machine's own history.
RETIRED = dict(machine.record()['retired'])
RENAMED = dict(machine.record()['renamed'])
# Started when no release has been recorded yet (a new or rebuilt host without an initial_profile), which
# is this machine's first configuration: it states no default of its own, so its own order is the answer.
STARTS_ON = default_profile(ROOT / 'config', BASELINE['host'])
NAMED = {name: [model_id(model) for model in models_of(ROOT / 'config', profile_file(name), BASELINE['host'])]
    for name in SELECTED}
ALONE = tuple(n for n in SELECTED if len(NAMED[n]) == 1)
# Which configurations load a model, read off the lists rather than from a role every file used to
# carry: a test that says "every configuration that loads this model" says which model it means.
LOADS = {model: tuple(n for n in SELECTED if model in NAMED[n])
    for model in {model for models in NAMED.values() for model in models}}
# The file the Everyday model is defined in. It is a profile file like any other, and what makes it a
# model rather than a configuration is that it names no `models` list of its own -- which is also why
# no configuration may load it as one.
EVERYDAY_FILE = 'everyday'
# The one experiment this machine runs: the arm of the Q8 pair, published under a service ID of its own so
# it can be selected and measured without moving the row that is serving. It is why this machine declares
# anything offline at all -- an ID some configuration of this machine answers and the running one does not
# -- and it is what a retirement of an experiment leaves behind: an ID nobody here offers, so a client
# holding it is refused by name instead of being told a row is temporarily down.
ARM = 'qwen27b-q8-pair-arm'
ARM_SERVICE = 'arm'
# A configuration is filed under the model it is named after, and a model is filed under the id a
# client routes on, so `service_key(model) is model_id(model)` is the whole identity rule; the tests
# read it once here instead of trusting a key that used to be spelled `coding`.
OWN = {name: service_key(profile_file(name)) for name in SELECTED}
# Every profile file this machine keeps: the configurations its record offers, and the models their
# lists name.
DEFINITIONS = tuple(sorted(path.stem for path in machine.HOME.glob('*.json') if path.name != REGISTRY_FILE))
# Daisy's own configuration, named by its file rather than by the model id it loads.
DAISY_PROFILE = 'flash-next-strata-iq3-xxs-daisy'


ENGINES = read(ROOT / 'config/shared.json')['engines']
# The one configuration that is not llama.cpp, and the only one that owns every card. Its engine is
# configured by the environment, so the catalog fields that describe a flag the engine was handed (KV
# types, --fit, the host-RAM prompt cache budget) are not published for it.
SOLO = 'flash-next-strata-solo-thinking-recovery'
RECOVERY = SOLO
# The Qwen4-35B-A3B engine line, both ends of it. `strata-q4-e654c31512de` (Strata 0.2.28,
# strata-q4-lite 0.1.75.1) is the line in service since 2026-12-07. `strata-q4-117c554a849e`
# (Strata 0.2.27, strata-q4-lite 0.1.74, registered 2026-12-04) is the rollback target of that
# move and stays registered until the retention window closes -- one full switch cycle including
# a rehearsed rollback, done 2026-12-07, and no later than 2026-12-21
# (ops/reports/20261207-strata-0.2.28-upgrade/RECEIPT.md, section 7) -- so retiring either one is
# a decision and not an oversight. Both carry the --vision-device mapping the two 0.2.24 vision
# entries carry, so a host that names a shared vision GPU can place its encoder card for Qwen4
# profiles instead of leaving the card unclaimed. No configuration of this fixture machine runs
# either yet -- the profiles that do are staged on the machine that measured it -- so these tests
# reach them the way a machine moves to them: a body whose `engine` line names it.
QWEN4 = 'strata-q4-e654c31512de'
QWEN4_ROLLBACK = 'strata-q4-117c554a849e'
# The deployment adapter the entry's reasoning_close_retry receipt vouches for. It is not a claim
# about the engine inside the image; it is a claim about this file, so it is checked against it.
QWEN4_ADAPTER_SHA256 = '86484b4a07ed39ca2e6df460eaa601d65218193b82c452f8342275cc8d60b6e2'
# The alias the household's default model carries for the legacy Ollama surface. It is the
# compatibility ID, not the one a contract client sends, so it is never the only alias an entry has.
COMPATIBILITY_ALIAS = 'local-active'
# The service IDs a client of this machine sends. Every configuration of Rosalina publishes all three:
# the configuration that loads one model answers `nighttime` from that model, which is what keeps a
# client that only ever sends one of them working whichever configuration is selected.
CLIENT_SERVICES = ('daytime', COMPATIBILITY_ALIAS, 'nighttime')
# The machine the shipped private settings name, and the machine every fixture host that does not name
# itself stands for: absent `host_id` says nothing, which is the whole registry with no guard.
ROSALINA = 'rosalina'
# The second machine, now that it has a configuration of its own: its id is the one its private
# settings state and the one its definitions name.
DAISY = 'daisy'
def a_rope_ring(home):
    """A configuration written into a machine's own home that asks for a stretched position ring.

    The rope rules are rules about an image's entry point and about the router's context ceiling, and
    both of those live in source. Whether a machine keeps a stretched rung beside its resident -- and
    what it calls it -- is that machine's business, so these tests write the arguments they need onto
    the machine's own cache rung instead of borrowing them from a name they assume is shipped. Returns
    the name, the definition as written, and the file it was written to.
    """
    from runtime.config import ROUTER_CONTEXT_LIMIT
    for name in sorted(name for name in selectable_at(home) if interface_of(name) == 'environment'):
        definition = read(Path(home) / (name + '.json'))
        arguments = definition.get('arguments', {})
        refinements = ('--conversation-cache-slots', '--conversation-cache-min-tokens')
        if not is_exclusive(definition) or arguments.get('--conversation-cache-mib') == 'off':
            continue
        if not all(flag in arguments for flag in refinements):
            continue
        arguments.update({'--rope-scaling': 'yarn', '--rope-scale': '2.0',
            '--yarn-orig-ctx': str(ROUTER_CONTEXT_LIMIT // 2)})
        for flag in ('--rope-scaling', '--rope-scale', '--yarn-orig-ctx'):
            if flag not in definition['argument_order']:
                definition['argument_order'].append(flag)
        definition['context_tokens'] = ROUTER_CONTEXT_LIMIT
        path = Path(home) / (name + '.json')
        path.write_text(json.dumps(definition))
        return name, definition, path
    raise AssertionError('no configuration of an environment-configured engine in this home owns every '
        'card and states a conversation cache, which is the rung a rope is written onto')


# The configurations this machine keeps, read off its files: a profile file is selectable when it names
# the models it loads, and that is the whole of what makes one. `SELECTED` is what the machine's own
# record claims about the same home, and RegistryTests is the one place in these tests where a list of
# configuration names is spelled out -- spelled out in order to be compared with the bodies, and not
# copied out to be compared with itself. Everything else asks what the home holds, so that a
# configuration can be retired on the machine that keeps it without a test here noticing.
def selectable_at(home=machine.HOME):
    """Every configuration in a machine's home, in the order its profile files sort."""
    names = tuple(sorted(path.stem for path in Path(home).glob('*.json')))
    return tuple(name for name in names if read(Path(home) / (name + '.json')).get('models'))


SELECTABLE = selectable_at()
# What the cards of each machine in this house are, as a fixture. An engine states the SASS its image
# carries, and that promise only means something against a machine that has cards; a definition naming
# a machine this table does not know fails the check instead of being skipped by it.
CARDS = {ROSALINA: ['86', '89'], DAISY: ['75']}


def interface_of(profile):
    return engine_interface(ENGINES[profile_file(profile)['engine']])


def vision_host(host=None):
    host = copy.deepcopy(host or BASELINE['host'])
    host.update(vision_gpu_id=VISION, vision_gpu_name='RTX 3080', vision_cuda_device=4,
        cuda_order={'daytime': host['gpu_ids']['daytime'][::-1], 'nighttime': host['gpu_ids']['nighttime'][:]})
    return host


def deployed(host, machine_id):
    """A host that states which machine it is, which is what a deployed `host.json` does.

    A host that states nothing is shown every machine's configurations, and then a service ID another
    machine publishes really is one nothing loaded here answers -- which is what `offline_services`
    reports, and what a pin recorded on the machine its own definition names does not contain.
    """
    return {**host, 'host_id': machine_id}


def fixture_host(profile):
    """The host a pinned digest was recorded on, which for the second machine's configuration is not
    the four-card host the rest of these pins were."""
    hosts = profile_file(profile).get('hosts')
    if hosts and ROSALINA not in hosts:
        return second_machine(gpu_architectures=['75'])
    return deployed(vision_host(), ROSALINA)


def host_for(profile):
    """The machine a definition was written for, because it cannot be rendered on any other.

    Before a second machine existed this chose between four cards and four cards-minus-a-pair; with
    `hosts` on every definition it has to keep choosing that, and additionally give a configuration of
    another machine the host it was measured on, since `--gpus 0,1` on four cards is a refusal and not
    a rendering.
    """
    hosts = profile_file(profile).get('hosts')
    if hosts and ROSALINA not in hosts:
        return second_machine(gpu_architectures=['75'])
    # A model that owns every text GPU places its projector and MTP draft on the vision GPU.
    return deployed(vision_host() if exclusive(profile) else BASELINE['host'], ROSALINA)


def second_machine(**changes):
    """A second machine reading the same source: two cards, one pair, no card to lend for vision.

    Written out rather than derived from Rosalina's settings, because the point of the host is that it
    is not a Rosalina with a key removed: different cards, one text pair, nothing to lend for vision,
    and a name of its own -- which is what turns host scoping on. The architectures default to the
    ones the shipped engines carry, so a test that means to exercise the architecture guard says so.
    """
    host = {'model_root': '/models', 'router_state_dir': '/router',
        'router_admin_url': 'http://ai-router:11435', 'router_admin_header': 'X-Admin-Token',
        'uid': 1000, 'gid': 1000, 'host_id': 'daisy', 'gpu_architectures': ['86', '89'],
        'profiles_dir': str(machine.HOME),
        'gpu_ids': {'daytime': ['GPU-daisy-1', 'GPU-daisy-2']},
        'gpu_names': {'daytime': ['RTX 2080 Ti', 'RTX 2080 Ti']}}
    host.update(changes)
    return host


# Both fixture files under tests/fixtures/ are published artifacts of the revision that keyed a Compose
# service by its role, and a fixture is never re-cut to let a test pass: `renamed-profiles.json` holds
# the digests a rename must keep reproducing and `active-bundles.json` the whole-bundle digests that
# notice an unintended launch change. A service is now filed under the model it loads, and the container
# it starts no longer carries a `local-ai.role` label: nothing read that label -- not the controller,
# not the portal, not the router -- so it described a concept this runtime no longer has, and a label
# nobody reads is not worth a container's metadata. The pins therefore want two things back and only
# those two: the old spelling of the service key, and the label that spelled it. Putting exactly that
# back is what keeps these pins the check they were cut to be: an argv, a mount, an environment
# variable, a catalog field or a GPU moved by accident still breaks the digest.
def role(service):
    """The key the pinned revision filed this model's launch under."""
    return 'everyday' if service == EVERYDAY else 'coding'


def stamped(service, cfg):
    """The container as the pinned revision rendered it, label and all."""
    return {**cfg, 'labels': {**cfg.get('labels', {}), 'local-ai.role': role(service)}}


def filed_by_role(bundle):
    bundle = copy.deepcopy(bundle)
    bundle.pop('config_sha256', None)
    services = bundle['compose']['services']
    bundle['compose']['services'] = {role(service): stamped(service, cfg)
        for service, cfg in services.items()}
    for entry in bundle['manifest']['services']:
        entry['role'] = role(entry.pop('service'))
    return bundle


class ConfigurationTests(unittest.TestCase):
    def test_renamed_profiles_launch_exactly_the_backends_of_their_previous_names(self):
        # The 2026-10-07 consolidation renamed the kept configurations. Their backends and model aliases
        # (benchmark history) are unchanged, so switching from an old name to its new one recreates nothing.
        # compose_sha256 is the whole backend set at the rename; Nighttime has since gained MTP3 (2026-10-07),
        # so the configuration's own service is what stays pinned for the configurations that load another
        # model beside it.
        #
        # Every selectable configuration is pinned here, renamed or not -- an entry whose previous_id is
        # null says so in its note -- because the digest is the cheapest thing that notices a profile edit
        # moved a launch flag, a mount or a variable along with it. The per-service digest is the one that
        # says a launch did not move, and it survives the day a service is filed under a different name:
        # what is digested is the container, not the key it sits under.
        recorded = read(ROOT / 'tests/fixtures/renamed-profiles.json')
        # The pins follow the configurations and not the other way round. Every configuration this
        # revision offers has a pin, and a pin whose configuration this revision no longer offers
        # describes a launch there is nothing left to render against -- its backends are described
        # nowhere -- so retiring a configuration takes its pins in the same action that takes the
        # configuration out of service, and takes nothing here.
        self.assertFalse(set(SELECTED) - set(recorded), 'These configurations are offered with no pin, '
            'which is a launch nobody is checking: ' + ', '.join(sorted(set(SELECTED) - set(recorded))))
        self.assertFalse(set(recorded) - set(SELECTED), 'These pins name a configuration this revision '
            'does not offer: ' + ', '.join(sorted(set(recorded) - set(SELECTED))))
        for name in sorted(SELECTED):
            expected = recorded[name]
            with self.subTest(profile=name, previous=expected['previous_id']):
                bundle = render(ROOT / 'config', fixture_host(name), name)
                self.assertEqual(digest(stamped(OWN[name], bundle['compose']['services'][OWN[name]])),
                    expected['coding_service_sha256'])
                if name in ALONE:
                    self.assertEqual(digest(filed_by_role(bundle)['compose']), expected['compose_sha256'])

    def test_nothing_in_service_is_relaunched_by_a_revision_that_did_not_mean_to(self):
        # A revision that changes the launch of what is serving is a deliberate act, not a side effect
        # of adding a neighbour. config_sha256 is what the controller compares against the live
        # container, so a change here does not refuse -- it recreates a running model. Two of these
        # bundles also carry the Everyday model's launch inside them, so the night-side model's
        # projector and MTP draft are pinned here too: they ride on the index the shared vision GPU is
        # assigned, which is exactly the thing a change to the vision placement moves without any new
        # profile mentioning it.
        pinned = read(ROOT / 'tests/fixtures/active-bundles.json')
        # Same direction as the pins above: a whole-bundle digest is recorded for every configuration
        # this revision offers, and a configuration it no longer offers has no bundle to record.
        self.assertFalse(set(SELECTED) - set(pinned['bundles']), 'These configurations have no '
            'whole-bundle digest, which is the cheapest thing that notices a launch moved with an edit: ' +
            ', '.join(sorted(set(SELECTED) - set(pinned['bundles']))))
        self.assertFalse(set(pinned['bundles']) - set(SELECTED), 'A bundle is pinned for ' +
            ', '.join(sorted(set(pinned['bundles']) - set(SELECTED))) + ', which this revision offers '
            'to nobody')
        for name in sorted(SELECTED):
            with self.subTest(profile=name):
                self.assertEqual(digest(filed_by_role(
                    render(ROOT / 'config', fixture_host(name), name))), pinned['bundles'][name])

    def test_context_edit_updates_both_launch_flags_manifest_and_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / 'qwen27b-q8-pair.json'
            definition = read(path); definition['context_tokens'] = 98304
            path.write_text(json.dumps(definition))
            result = render(config, host, 'qwen27b-q8-pair')
            argv = result['compose']['services'][CODING]['command']
            for flag in ['--ctx-size', '--kv-unified-per-slot']:
                self.assertEqual(argv[argv.index(flag) + 1], '98304')
            self.assertEqual(result['catalog']['context_length'], 98304)
            self.assertEqual(result['catalog']['models'][0]['total_context_length'], 98304)
            self.assertEqual(result['manifest']['services'][0]['context_tokens'], 98304)
            # An edit to one model's window is an edit to that model: the other model this
            # configuration loads keeps the window its own file states, which 98304 alone cannot show
            # (the Everyday model is served at that width) and the source of it can.
            self.assertEqual([m['context_length'] for m in result['catalog']['models']],
                [98304, read(machine.HOME / 'everyday.json')['context_tokens']])
            self.assertEqual(result['catalog']['display_name'], 'Qwen3.8 27B Q8 (96K)')

    def test_gpu_groups_cannot_overlap(self):
        host = copy.deepcopy(BASELINE['host']); host['gpu_ids']['nighttime'][0] = host['gpu_ids']['daytime'][0]
        with self.assertRaisesRegex(RuntimeError, 'reserves a card twice'):
            render(ROOT / 'config', host, 'qwen27b-q8-pair')

    def test_unknown_retired_profile_and_output_cap_are_rejected(self):
        for retired in ('daytime', 'daytime-27b', 'daytime-flash-solo', 'daytime-swift'):
            with self.subTest(profile=retired), self.assertRaisesRegex(RuntimeError, 'retired'):
                render(machine.CONFIG, BASELINE['host'], retired)
        with self.assertRaisesRegex(RuntimeError, 'Unknown'):
            render(machine.CONFIG, BASELINE['host'], '../../secret')
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = config / 'shared.json'; value = read(path); value['arguments']['--n-predict'] = '100'
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(RuntimeError, 'unsupported policy'):
                render(config, host, 'qwen27b-q8-pair')

    def test_no_qualification_is_synthesized(self):
        result = render(ROOT / 'config', BASELINE['host'], 'qwen27b-q8-pair')
        def check_keys(value):
            if isinstance(value, dict):
                self.assertTrue({'qualified', 'qualification', 'qualification_receipt'}.isdisjoint(value))
                for child in value.values(): check_keys(child)
            elif isinstance(value, list):
                for child in value: check_keys(child)
        check_keys(result)
        # The imported capability name is historical metadata, not a generated receipt.
        self.assertEqual(result['catalog']['capability_profile'],
            read(machine.HOME / 'qwen27b-q8-pair.json')['catalog']['capability_profile'])
        self.assertEqual(len(result['artifacts']), 5)  # 27B weights, MTP draft, projector; Nighttime weights, projector
        self.assertEqual(result['catalog']['aliases'], ['local-active', 'daytime'])

    def test_27b_profiles_run_tensor_parallel_on_the_daytime_pair_beside_nighttime(self):
        engine = read(ROOT / 'config/shared.json')['engines']['qwen38-dual-836d571']
        q8 = render(ROOT / 'config', BASELINE['host'], 'qwen27b-q8-pair')
        q6k = render(ROOT / 'config', BASELINE['host'], 'qwen27b-q6k-pair')
        for bundle, alias, quant, display in ((q8, CODING, 'Q8_0', 'Qwen3.8 27B Q8 (160K)'),
                (q6k, CODING_Q6K, 'UD-Q6_K_XL', 'Qwen3.8 27B Q6_K (160K)')):
            with self.subTest(alias=alias):
                # Two models named, two services, each filed under the model it loads.
                self.assertEqual(list(bundle['compose']['services']), [alias, EVERYDAY])
                argv = bundle['compose']['services'][alias]['command']
                # Tensor mode divides every weight between the RTX 3090 and RTX 4080 SUPER, balanced by bandwidth.
                for flag, value in {'--alias': alias, '--split-mode': 'tensor', '--tensor-split': '55,45', '--fit': 'off',
                        '--ctx-size': '163840', '--spec-draft-n-max': '3', '--spec-draft-device': 'CUDA1'}.items():
                    self.assertEqual(argv[argv.index(flag) + 1], value)
                self.assertEqual(service_engine(bundle, alias), engine)
                catalog = bundle['catalog']
                self.assertEqual((catalog['model'], catalog['quantization'], catalog['display_name']), (alias, quant, display))
                self.assertEqual((catalog['context_length'], catalog['mtp']['max_draft_tokens'], catalog['mtp']['device']), (163840, 3, 'CUDA1'))
                self.assertEqual(catalog['models'][1]['display_name'], 'Qwen3.8 27B Abliterated Q6_K (96K)')
        # Q6_K differs from Q8 only in its main weights, alias, and catalog identity.
        q8_cfg, q6k_cfg = q8['compose']['services'][CODING], copy.deepcopy(q6k['compose']['services'][CODING_Q6K])
        argv = q6k_cfg['command']; argv[argv.index('--alias') + 1] = CODING
        for mount in q6k_cfg['volumes']:
            if mount['target'] == '/weights/main.gguf':
                self.assertTrue(mount['source'].endswith('Qwen3.8-27B-UD-Q6_K_XL.gguf'))
                mount['source'] = next(m['source'] for m in q8_cfg['volumes'] if m['target'] == '/weights/main.gguf')
        self.assertEqual(q6k_cfg, q8_cfg)
        # The model both configurations load beside themselves is one launch, not two renderings of it.
        self.assertEqual(q6k['compose']['services'][EVERYDAY], q8['compose']['services'][EVERYDAY])

    def test_the_everyday_model_runs_the_base_mtp3_head_on_the_shared_vision_gpu(self):
        night = profile_file(EVERYDAY_FILE)
        spec = {'--spec-type': 'draft-mtp', '--spec-draft-model': '/weights/mtp.gguf', '--spec-draft-n-max': '3',
            '--spec-draft-ngl': 'all', '--spec-draft-device': 'CUDA2', '--spec-draft-type-k': 'q8_0', '--spec-draft-type-v': 'q8_0'}
        self.assertEqual({k: night['arguments'][k] for k in spec}, spec)
        self.assertEqual((night['display_name'], night['arguments']['--alias'], night['draft_on_vision_gpu']),
            ('Qwen3.8 27B Abliterated Q6_K', EVERYDAY, True))
        # At 128K, speculative decoding needed another 564 MiB on the RTX 4080 than the pair had free.
        self.assertEqual(night['context_tokens'], 98304)
        head = next(a for a in profile_file('qwen27b-q6k-pair')['artifacts'] if a['target'] == '/weights/mtp.gguf')
        self.assertIn(head, night['artifacts'])  # the same self-contained 27B MTP head Daytime uses
        host = vision_host()
        for name in LOADS[EVERYDAY]:
            with self.subTest(profile=name):
                bundle = render(ROOT / 'config', host, name)
                # The bundle says what it loads by loading it. A top-level key pointing at whatever
                # runs beside the selected configuration -- in either spelling this house has used,
                # `nighttime_profile` or `everyday_profile` -- would be a second source for what the
                # `models` list already states, and the two would eventually disagree.
                self.assertEqual(set(bundle), {'schema_version', 'profile', 'compose', 'catalog',
                    'manifest', 'artifacts', 'config_sha256'})
                everyday = bundle['compose']['services'][EVERYDAY]
                argv = everyday['command']
                for flag, value in {**spec, '--split-mode': 'tensor', '--device': 'CUDA0,CUDA1', '--mmproj-device': 'CUDA2'}.items():
                    self.assertEqual(argv[argv.index(flag) + 1], value)
                self.assertEqual(everyday['deploy']['resources']['reservations']['devices'][0]['device_ids'], [*host['gpu_ids']['nighttime'], VISION])
                model = next(m for m in bundle['catalog']['models'] if m['model'] == EVERYDAY)
                self.assertEqual((model['model'], model['mtp']['device'], model['mtp']['max_draft_tokens'], model['display_name']),
                    (EVERYDAY, 'CUDA2', 3, 'Qwen3.8 27B Abliterated Q6_K (96K)'))
        # Without a vision GPU there is nowhere to put the draft: the Everyday model runs without
        # it rather than failing.
        cpu = render(ROOT / 'config', BASELINE['host'], 'qwen27b-q8-pair')
        argv = cpu['compose']['services'][EVERYDAY]['command']
        self.assertFalse([x for x in argv if x.startswith('--spec-')])
        self.assertNotIn('/weights/mtp.gguf', [m['target'] for m in cpu['compose']['services'][EVERYDAY]['volumes']])
        self.assertEqual(cpu['catalog']['models'][1]['mtp'], {'enabled': False})
        with tempfile.TemporaryDirectory() as tmp:
            config_dir, home, _ = machine.tree(Path(tmp))
            for name, change, message, target in [
                    (EVERYDAY_FILE, {'draft_on_vision_gpu': False}, 'Draft model must remain on a text GPU', 'qwen27b-q8-pair'),
                    # A model that owns every text GPU cannot be named beside another one: the
                    # configuration would be promising two launches that each need the whole machine.
                    (SOLO, {'models': [SOLO, EVERYDAY_FILE]},
                        'is exclusive, so no other model can be loaded beside it', SOLO),
                    # And the things a configuration names have to be models: a configuration in that
                    # list is a decision, not something to load.
                    ('qwen27b-q8-pair', {'models': ['qwen27b-q8-pair', SOLO]},
                        'is a configuration and cannot be loaded as a model', 'qwen27b-q8-pair')]:
                path = home / (name + '.json'); original = path.read_text()
                definition = read(path); definition.update(change); path.write_text(json.dumps(definition))
                with self.subTest(profile=name), self.assertRaisesRegex(RuntimeError, message):
                    render(config_dir, machine.stating(host, home), target)
                path.write_text(original)

    def test_exclusive_configurations_keep_the_model_on_text_gpus(self):
        # The solo configuration in the house is Strata: it is handed an environment, not an argument
        # vector, and it puts nothing on the vision card. The llama.cpp placement rules below still
        # guard the next four-card model, so the exemplar that exercises them is built here from the
        # 27B pair rather than the coverage retiring along with a profile.
        text = [*BASELINE['host']['gpu_ids']['daytime'], *BASELINE['host']['gpu_ids']['nighttime']]
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config'

            def solo_llama(lend_vision=True, **change):
                config, home, tree_host = machine.tree(Path(tmp))
                host = machine.stating(vision_host(tree_host) if lend_vision else tree_host, home)
                path = home / 'qwen27b-q8-pair.json'
                definition = read(path)
                definition.update(exclusive=True, gpu_group='all')
                # A model that owns every text GPU of this host owns it alone, so this exemplar loads
                # nothing beside it -- which is the rule, not an inconvenience of the fixture.
                definition['models'] = ['qwen27b-q8-pair']
                definition['arguments'].update({'--device': 'CUDA0,CUDA1,CUDA2,CUDA3',
                    '--tensor-split': '1,1,1,1', '--spec-draft-device': 'CUDA4'})
                definition['arguments'].update(change)
                path.write_text(json.dumps(definition))
                return render(config, host, 'qwen27b-q8-pair')

            reserved = solo_llama()['compose']['services'][CODING]['deploy']['resources']['reservations']['devices'][0]
            self.assertEqual(reserved['device_ids'], [*text, VISION])
            # Nothing else is loaded to share the vision card, so it is reserved last and the
            # language model never lands on it.
            argv = solo_llama()['compose']['services'][CODING]['command']
            self.assertEqual(argv[argv.index('--device') + 1], 'CUDA0,CUDA1,CUDA2,CUDA3')
            for change, message in [({'--device': 'CUDA0,CUDA1,CUDA2'}, 'exactly once'),
                    ({'--device': 'CUDA0,CUDA1,CUDA2,CUDA4'}, 'exactly once'),
                    ({'--device': 'CUDA0,CUDA1,CUDA2,CUDA2'}, 'exactly once'),
                    ({'--tensor-split': '30,30,40'}, 'one value per text GPU'),
                    ({'--spec-draft-device': 'CUDA5'}, 'reserved GPU')]:
                with self.subTest(arguments=change), self.assertRaisesRegex(RuntimeError, message):
                    solo_llama(**change)
            # The projector and the draft live on the one card no text model uses, so a host that was
            # never given one cannot run a llama.cpp model that owns the machine at all.
            with self.assertRaisesRegex(RuntimeError, 'configured vision GPU'):
                solo_llama(lend_vision=False)
            # A card that is named but not a whole GPU is not a card a projector can be put on.
            thin = vision_host(); thin['vision_gpu_id'] = 'GPU-night-2'
            with self.assertRaisesRegex(RuntimeError, 'full GPU UUID'):
                config, home, tree_host = machine.tree(Path(tmp))
                path = home / 'qwen27b-q8-pair.json'
                definition = read(path)
                definition.update(exclusive=True, gpu_group='all', models=['qwen27b-q8-pair'])
                definition['arguments'].update({'--device': 'CUDA0,CUDA1,CUDA2,CUDA3',
                    '--tensor-split': '1,1,1,1', '--spec-draft-device': 'CUDA4'})
                path.write_text(json.dumps(definition))
                render(config, machine.stating(thin, home), 'qwen27b-q8-pair')
            for name, change, message in [
                    (SOLO, {'exclusive': 'yes'}, 'true or false'),
                    (SOLO, {'gpu_group': 'daytime'}, '"all" GPU group'),
                    ('qwen27b-q8-pair', {'gpu_group': 'all'}, 'unknown GPU group'),
                    # Exclusivity is a fact about one model and its memory: the Everyday model naming
                    # it without naming every card is refused through the list that loads it.
                    (EVERYDAY_FILE, {'exclusive': True}, '"all" GPU group')]:
                config, home, host = machine.tree(Path(tmp))
                target = home / (name + '.json')
                definition = read(target); definition.update(change); target.write_text(json.dumps(definition))
                with self.subTest(profile=name, change=change), self.assertRaisesRegex(RuntimeError, message):
                    render(config, vision_host(host), name if name == SOLO else 'qwen27b-q8-pair')

    def test_a_solo_configuration_needs_every_text_card_named(self):
        # Every text card is reserved, so a host that cannot name four distinct cards is refused
        # before a drain is taken rather than after a backend has been half-built on three of them.
        host = vision_host(); host['gpu_ids']['nighttime'][0] = host['gpu_ids']['daytime'][0]
        with self.assertRaisesRegex(RuntimeError, 'reserves a card twice'):
            render(ROOT / 'config', host, SOLO)
        # A group holds one or two cards, so a three-card declaration is a host this renderer
        # serves: the solo configuration is refused only when its --gpus names the four cards it
        # was written for, naming the cards the host can place is what it has to do instead.
        host = vision_host(); host['gpu_ids']['nighttime'] = host['gpu_ids']['nighttime'][:1]
        with self.assertRaisesRegex(RuntimeError, '--gpus must name the text cards'):
            render(ROOT / 'config', host, SOLO)
        # And a solo configuration that names the three placed cards renders on that host, with
        # the vision card placed by the bus order as it is everywhere else: the shared card sits
        # on the lowest bus and the text cards at the ordinals beside it. This is Daisy's
        # three-card declaration (2026-12-11), and the four-card fixture as shipped is refused
        # under it, naming the ordinals the bus order gives the text cards.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, _ = machine.tree(Path(tmp))
            three = vision_host()
            three['gpu_ids']['nighttime'] = three['gpu_ids']['nighttime'][:1]
            three['vision_cuda_device'] = None
            three['bus_order'] = [VISION, *three['gpu_ids']['daytime'], *three['gpu_ids']['nighttime']]
            with self.assertRaisesRegex(RuntimeError, r'as 1,2,3'):
                render(config, machine.stating(three, home), SOLO)
            path = home / (SOLO + '.json'); definition = read(path)
            definition['arguments']['--gpus'] = '1,2,3'
            definition['container']['environment']['CUDA_VISIBLE_DEVICES'] = '1,2,3'
            path.write_text(json.dumps(definition))
            bundle = render(config, machine.stating(three, home), SOLO)
            service = bundle['compose']['services'][STRATA_SOLO]
            environment = service['environment']
            self.assertEqual((environment['GPUS'], environment['CUDA_VISIBLE_DEVICES'],
                environment['VISION'], environment['VISION_DEVICE']),
                ('1,2,3', '0,1,2,3', 'yes', '0'))
            self.assertEqual(service['deploy']['resources']['reservations']['devices'][0]['device_ids'],
                [*three['gpu_ids']['daytime'], *three['gpu_ids']['nighttime'], VISION])
            model = bundle['catalog']['models'][0]
            self.assertEqual((model['exclusive'], model['vision_device'], model['text_gpu_uuids']),
                (True, 'CUDA0', [*three['gpu_ids']['daytime'], *three['gpu_ids']['nighttime']]))

    def test_three_text_cards_and_a_low_bus_vision_card_share_the_four_card_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, _ = machine.tree(Path(tmp))
            host = machine.stating(vision_host(), home)
            day = host['gpu_ids']['daytime']
            night = host['gpu_ids']['nighttime']
            host['bus_order'] = [VISION, *day, night[1], night[0]]
            selected = [*day, night[0]]
            original = read(home / (SOLO + '.json'))
            def save(body, ordinals):
                body['arguments']['--gpus'] = ordinals
                body['container']['environment']['CUDA_VISIBLE_DEVICES'] = ordinals
                atomic_json(home / (body['id'] + '.json'), body)
            save(original, '1,2,3,4')
            before = render(config, host, SOLO)['compose']
            variant = SOLO + '-3gpu'
            body = copy.deepcopy(original)
            body.update(id=variant, models=[variant], text_gpu_uuids=selected)
            save(body, '1,2,3')
            registry = read(home / 'registry.json')
            registry['profiles'].append(variant)
            atomic_json(home / 'registry.json', registry)

            bundle = render(config, host, variant)
            cfg = bundle['compose']['services'][STRATA_SOLO]
            model = bundle['catalog']['models'][0]
            self.assertEqual(cfg['deploy']['resources']['reservations']['devices'][0]['device_ids'],
                [*selected, VISION])
            self.assertEqual((cfg['environment']['GPUS'], cfg['environment']['VISION_DEVICE'],
                cfg['environment']['CUDA_VISIBLE_DEVICES']), ('1,2,3', '0', '0,1,2,3'))
            self.assertEqual(model['text_gpu_uuids'], selected)
            self.assertEqual(model['gpu_names'], [*host['gpu_names']['daytime'], host['gpu_names']['nighttime'][0]])
            summary = next(e for e in available_profiles(config, host)['selectable'] if e['profile'] == variant)
            self.assertEqual(summary['models'][0]['text_gpu_uuids'], selected)
            self.assertEqual(summary['models'][0]['gpu_names'], model['gpu_names'])
            self.assertEqual(render(config, host, SOLO)['compose'], before)
            for invalid in ([], None, 'CUDA1', [day[0], day[0]], [VISION], ['unknown'], [{}]):
                with self.subTest(selection=invalid):
                    body['text_gpu_uuids'] = invalid
                    save(body, '1,2,3')
                    with self.assertRaisesRegex(RuntimeError, 'text_gpu_uuids'):
                        render(config, host, variant)
                    self.assertEqual(render(config, host, SOLO)['compose'], before)

    def test_assigned_gpu_group_reserves_the_selection_it_states(self):
        # `assigned` is the spelling a recipe gives a non-solo placement, and an
        # environment-configured engine profile may state it too: the selection is
        # the placement, no pair group anchors it, and a host that states its bus
        # order may place a card the pair groups do not declare -- Daisy's idle
        # 2080 Tis, which a five-card launch takes beside the pairs.
        host = vision_host()
        host['bus_order'] = [VISION, 'GPU-bus-only', *host['gpu_ids']['daytime'],
            *host['gpu_ids']['nighttime']]
        selected = ['GPU-bus-only', host['gpu_ids']['daytime'][0], host['gpu_ids']['nighttime'][0]]
        definition = {'id': 'assigned-trial', 'exclusive': False, 'gpu_group': 'assigned',
            'text_gpu_uuids': selected}
        self.assertFalse(is_exclusive(definition))
        self.assertEqual(text_gpus(host, definition), selected)
        # A selection is refused when it states nothing, repeats a card, names a
        # card the host does not state, or takes the shared vision card.
        for invalid in (None, [], [selected[0], selected[0]], [VISION], ['GPU-not-stated'], 'CUDA1'):
            with self.subTest(selection=invalid):
                with self.assertRaisesRegex(RuntimeError, 'text_gpu_uuids'):
                    text_gpus(host, {**definition, 'text_gpu_uuids': invalid})
        with self.assertRaisesRegex(RuntimeError, 'needs a text_gpu_uuids selection'):
            is_exclusive({'id': 'assigned-trial', 'exclusive': False, 'gpu_group': 'assigned'})
        # Without a bus order the pool is the declared text GPUs, as before.
        self.assertEqual(text_gpus(vision_host(), {**definition,
            'text_gpu_uuids': host['gpu_ids']['daytime']}), host['gpu_ids']['daytime'])

    def test_assigned_gpu_group_renders_a_selection_spanning_the_pairs(self):
        # The trio shape with the placement stated as `assigned` instead of a solo
        # configuration: three cards across the two pairs, the encoder by the bus
        # order, and nothing about the launch says which pair it came from.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, _ = machine.tree(Path(tmp))
            host = machine.stating(vision_host(), home)
            day = host['gpu_ids']['daytime']
            night = host['gpu_ids']['nighttime']
            host['bus_order'] = [VISION, *day, night[1], night[0]]
            selected = [*day, night[0]]
            body = read(home / (SOLO + '.json'))
            body.update(id=SOLO + '-assigned', models=[SOLO + '-assigned'], exclusive=False,
                gpu_group='assigned', text_gpu_uuids=selected)
            body['arguments']['--gpus'] = '1,2,3'
            body['container']['environment']['CUDA_VISIBLE_DEVICES'] = '1,2,3'
            atomic_json(home / (body['id'] + '.json'), body)
            registry = read(home / 'registry.json')
            registry['profiles'].append(body['id'])
            atomic_json(home / 'registry.json', registry)
            bundle = render(config, host, body['id'])
            cfg = bundle['compose']['services'][STRATA_SOLO]
            self.assertEqual(cfg['deploy']['resources']['reservations']['devices'][0]['device_ids'],
                [*selected, VISION])
            self.assertEqual((cfg['environment']['GPUS'], cfg['environment']['VISION_DEVICE'],
                cfg['environment']['CUDA_VISIBLE_DEVICES']), ('1,2,3', '0', '0,1,2,3'))
            self.assertEqual(bundle['catalog']['models'][0]['text_gpu_uuids'], selected)
            summary = next(e for e in available_profiles(config, host)['selectable']
                if e['profile'] == body['id'])
            self.assertEqual(summary['models'][0]['text_gpu_uuids'], selected)

    def test_explicit_single_card_in_a_paired_argv_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / 'qwen27b-q8-pair.json'
            body = read(path)
            card = host['gpu_ids']['daytime'][1]
            body['text_gpu_uuids'] = [card]
            body['arguments'].update({'--device': 'CUDA0', '--tensor-split': '1',
                '--spec-draft-device': 'CUDA0'})
            atomic_json(path, body)
            for inventory, devices in [(host, [card]), (vision_host(host), [card, VISION])]:
                bundle = render(config, inventory, body['id'])
                first = bundle['compose']['services'][CODING]
                self.assertEqual(first['deploy']['resources']['reservations']['devices'][0]['device_ids'], devices)
                self.assertEqual(first['environment']['CUDA_VISIBLE_DEVICES'], ','.join(devices))
                if len(devices) == 2:
                    self.assertEqual(bundle['catalog']['models'][0]['vision_device'], 'CUDA1')
            # A stated selection may now name any text GPU the host declares, including one
            # from the other group; here it is still refused, but by the reservation check
            # rather than the group check: the sibling model of the pair reserves that pair,
            # so the card would be reserved twice.
            body['text_gpu_uuids'] = [host['gpu_ids']['nighttime'][0]]
            atomic_json(path, body)
            with self.assertRaisesRegex(RuntimeError, 'reserves a card twice'):
                render(config, host, body['id'])

    def test_ram_prompt_cache_is_shared_for_daytime_and_lowered_only_for_nighttime(self):
        shared = read(ROOT / 'config/shared.json')
        self.assertEqual(shared['arguments']['--cache-ram'], '49152')
        # Every configuration's own model inherits the shared 48 GiB lazy LRU cap. The abliterated
        # model alone overrides it to 24 GiB: on the 123 GiB host its cache had grown to ~50 GB with
        # ~8 GB swapped and swap exhausted, so the worst-case combined pair is bounded at 72 GiB
        # instead of 96 GiB.
        for name in SELECTED:
            with self.subTest(profile=name):
                definition = profile_file(name)
                self.assertNotIn('--cache-ram', definition['arguments'])
        night = profile_file(EVERYDAY_FILE)
        self.assertEqual(night['arguments']['--cache-ram'], '24576')
        self.assertIn('--cache-ram', night['argument_order'])
        # Only the flag-configured engines are given a cache budget at all, so only they publish one.
        for name in [n for n in SELECTED if interface_of(n) == 'argv']:
            with self.subTest(profile=name):
                rendered = render(ROOT / 'config', host_for(name), name)
                self.assertEqual(rendered['catalog']['global_ram_prompt_cache_mib'], 49152)
                # A model is published with the budget its own file states, whichever configuration is
                # asking for it: the lowered one travels with the abliterated model and not with the
                # configuration that happens to load it.
                self.assertEqual({m['model']: m['global_ram_prompt_cache_mib']
                    for m in rendered['catalog']['models']},
                    {model: (24576 if model == EVERYDAY else 49152) for model in NAMED[name]})
                for model, cfg in rendered['compose']['services'].items():
                    argv = cfg['command']
                    self.assertEqual(argv.count('--cache-ram'), 1)
                    self.assertEqual(argv[argv.index('--cache-ram') + 1],
                        '24576' if model == EVERYDAY else '49152')

    def test_every_backend_uses_one_of_the_pinned_engines(self):
        engines = read(ROOT / 'config/shared.json')['engines']
        # The Flash-Next branch engine retired with the llama.cpp Flash-Next configurations; the 27B
        # pair and the abliterated model use 836d571, and the Strata engine is the only non-llama.cpp
        # one in the house.
        #
        # Two Strata engines are registered on purpose, and only for as long as the 0.1.44.1 candidate
        # is under evaluation (since 2026-10-15): 7695859aa13a is the one that was serving when the
        # candidate was built, and the agreed rollback for a candidate that fails its gates is to
        # repoint the profile, not to re-add an entry and pay a second drain to reconstruct it. When
        # the candidate is decided either way, this set goes back to three keys and the losing entry
        # is removed reference-aware (ops/reports/20261015-strata-engine-0.1.44.1-build/README.md).
        #
        # A fourth, dated 2026-10-16: the same revision with the image encoder compiled in, which is a
        # build-time decision (BUILD_VISION) and not a runtime switch, so giving a launch its
        # picture encoder means a second image. The text-only entry stays registered for exactly the
        # same reason the 0.1.43 one does -- undoing the vision step is a repoint, not a rebuild.
        #
        # A fifth, dated 2026-10-20: the same revision compiled for sm_75, built on the machine that has
        # the cards for it. A separate entry rather than a widened `cuda_architectures` on the one in
        # service, because an engine pins one image id -- and because that image carries no SASS a
        # Turing card can execute: it starts, passes its own health check, and dies at its first kernel
        # launch, which is what require_engine_architecture refuses at render now.
        # A seventh and eighth, dated 2026-12-04: the Strata 0.2.24 (engine 0.1.72) cuda13 line,
        # staged the way the 0.2.8 entries were -- the entries ship before the machines' private
        # profiles move to them, and the 0.2.8 entries stay the rollback target while referenced.
        # 0.2.25 has no cuda13 image, so this is the newest line the house can pin.
        # A ninth, same day: strata-q4-117c554a849e, the 0.2.27 cuda13 line, registered for one model
        # -- Qwen4-35B-A3B -- and for nothing else. It is not a new engine in the sense the seventh and
        # eighth were: the image carries the generic 0.1.73 engine plus a shape component, strata-q4-lite
        # 0.1.74 (the same engine program compiled with -DSTRATA_GEOMETRY=q4_lite), and the terminal picks
        # the shape by the model's family, so `components/engine/` still holds one directory. Qwen4
        # support landed upstream in 0.2.26, which was never published for cuda13 -- the same gap this
        # host recorded for 0.2.25 -- and 0.2.27 is what latest-cuda13 points at. The addition is inert
        # for what is running: the two 0.2.24 entries keep serving Qwen3.8 Flash-Next and stay the
        # rollback, and a configuration this host has live renders identically with and without it.
        # A tenth, 2026-12-07: strata-q4-e654c31512de, the Strata 0.2.28 cuda13 line -- the Qwen4
        # shape component strata-q4-lite moves 0.1.74 -> 0.1.75.1 on the same generic 0.1.73 engine
        # and the same deployment adapter bytes (entry point sha256 86484b4a..., unchanged from the
        # 0.2.27 line), measured on the host that runs the model before the row was written here.
        # The ninth is not replaced: it stays registered as the rollback target of the move until
        # the retention window closes, which is the same staging the 0.2.8 entries carry.
        # An eleventh, 2026-12-22: betelgeuse-v0.10.1, the local inference engine that serves
        # Muse Glimmer 1.5 30B on Daisy's RTX 3080 Ti (SM86). It is registered the way the
        # strata-q4 lines were staged: the entry ships before the machine's private profiles
        # move to it, measured on the host that runs the model before the row was written here.
        # A twelfth, 2026-12-30: llama-cpp-nemochonk-e922afc6eaaf, the multi-arch rebuild of
        # the glimmer-turbo llama.cpp tree that serves NemoChonk-Nano-95B-A7B on Daisy's
        # five-card pool (4080 SUPER, 4080, 3080 Ti, 2x 2080 Ti) beside the shared 3060 Ti
        # vision card. Promoted from the host's stopgap bridge the way betelgeuse-v0.10.1 was
        # staged: the entry ships before the machine's private profile moves to it, measured
        # on the host that runs the model before the row was written here.
        # A thirteenth and fourteenth, 2026-12-31: the original Basalt-Ada text-only pin retained
        # for rollback and its dynamic-vision launcher successor, both registered together so the
        # active legacy profile and its embedded copies can move without losing the old render.
        self.assertEqual(set(engines), {'qwen38-dual-836d571',
                                        'strata-7695859aa13a', 'strata-296b59d2f73c',
                                        'strata-vision-296b59d2f73c', 'strata-sm75-296b59d2f73c',
                                        'strata-vision-870aedd9e1eb', 'strata-sm75-870aedd9e1eb',
                                        'strata-vision-70ac2f24647c', 'strata-sm75-70ac2f24647c',
                                        QWEN4, QWEN4_ROLLBACK, 'betelgeuse-v0.10.1',
                                        'llama-cpp-nemochonk-e922afc6eaaf',
                                        'basalt-ada-0.12.0-ada.2',
                                        'basalt-ada-0.12.0-ada.2-dynamic-vision'})
        engine = engines['qwen38-dual-836d571']
        self.assertEqual(engine['revision'], '836d57176dc699a726c55418e4f96b8ca628e1bf')
        self.assertEqual(engine['tag'], 'local/llama.cpp:qwen38-dual-836d57176dc6')
        self.assertEqual(engine['image_id'], 'sha256:9f7179f568e4aa1004c8af9b613b65417e6f0e451f8cfbc774d6b0d0f50a0ecd')

        # Every profile file in the tree is accounted for: a configuration, or a model one names. A
        # file that is neither is a launch no configuration renders and no test renders either.
        shipped = selectable_at()
        named = {model for name in shipped for model in profile_file(name)['models']}
        self.assertEqual(set(DEFINITIONS), set(shipped) | named,
            'a profile file that is neither selectable nor named as a model by a selectable '
            'configuration is a launch no configuration renders')
        # The engine a profile pins is held to the cards of the machine its own definition names, and
        # not to a table of which engine pins which name: an engine states the SASS its image carries,
        # a machine states the cards it has, and a definition states which machine it was written for.
        # Those three statements are the whole rule, which is why it says nothing about how many
        # configurations a machine keeps or what they are called.
        self.assertEqual(set(CARDS), {machine_id for name in DEFINITIONS for machine_id in profile_file(name)['hosts']},
            'the tree names a machine these tests have no cards for, or states cards for a machine no '
            'definition is written for')
        for name in DEFINITIONS:
            definition = profile_file(name)
            with self.subTest(profile=name):
                engine = engines[definition['engine']]
                architectures = engine['cuda_architectures']
                self.assertTrue(architectures, name + ' pins ' + definition['engine'] +
                    ', which states no SASS its image runs on')
                for machine_id in definition['hosts']:
                    self.assertTrue(set(architectures) & set(CARDS[machine_id]),
                        name + ' pins ' + engine['tag'] + ', whose SASS is built for ' +
                        ', '.join(architectures) + ', on ' + machine_id + ', which has ' +
                        ', '.join(CARDS[machine_id]))
        for name in SELECTED:
            bundle = render(ROOT / 'config', host_for(name), name)
            for model in models_of(machine.CONFIG, profile_file(name), host_for(name)):
                service = service_key(model)
                with self.subTest(profile=name, service=service):
                    # Loading two models is not the same as being one kind of engine: the two-card
                    # Strata probe loads the abliterated model on the other pair exactly as the 27B
                    # pair does, and runs a different image as itself. Each model is held to its own
                    # engine, which is the stronger reading and the one that stays true as the house
                    # grows -- and it is only readable because the service is filed under the model.
                    want = engines[model['engine']]
                    self.assertEqual(bundle['compose']['services'][service]['image'], want['tag'])
                    self.assertEqual(service_engine(bundle, service), want)

    def test_nighttime_uses_tensor_parallel_placement_across_its_pair(self):
        night = profile_file(EVERYDAY_FILE)
        self.assertEqual(night['arguments']['--split-mode'], 'tensor')
        self.assertIn('--split-mode', night['argument_order'])
        for flag, value in {'--tensor-split': '60,40', '--device': 'CUDA0,CUDA1', '--n-gpu-layers': 'all',
                '--cache-ram': '24576'}.items():
            with self.subTest(argument=flag):
                self.assertEqual(night['arguments'][flag], value)
        self.assertEqual(night['arguments']['--spec-type'], 'draft-mtp')  # MTP3 since 2026-10-07, on the vision GPU
        for name in LOADS[EVERYDAY]:
            with self.subTest(profile=name):
                argv = render(ROOT / 'config', host_for(name), name)['compose'][
                    'services'][EVERYDAY]['command']
                self.assertEqual(argv.count('--split-mode'), 1)
                self.assertEqual(argv[argv.index('--split-mode') + 1], 'tensor')
                self.assertEqual(argv[argv.index('--flash-attn') + 1], 'on')  # required by tensor mode
                self.assertEqual(argv[argv.index('--fit') + 1], 'off')  # fitting is not implemented for tensor mode

    def test_context_ceiling_is_the_router_contract(self):
        # The ceiling is the coordinated number it shares with LLM Router's RESIDENT_CONTEXT_LIMIT:
        # widening it is a two-repo release, and the router half ships first (llm-router 0d9dc83 on
        # 2026-10-18, and the same order for 1,048,576) because publishing a catalog above a router's
        # ceiling 503s every model route. The native window of the Qwen3.8 pack is 262,144 and
        # everything above it is rope scaling a profile has to state a ring for; the Qwen4-35B-A3B
        # pack is natively 1,048,576 with no scaling of its own, so this ceiling is a trained window
        # and not a stretched one -- engine_rope_scaling still refuses a stretched window that states
        # no ring, and never fires for this one.
        self.assertEqual(ROUTER_CONTEXT_LIMIT, 1048576)
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / 'qwen27b-q6k-pair.json'
            definition = read(path)
            for tokens in (ROUTER_CONTEXT_LIMIT + 1, 0, str(ROUTER_CONTEXT_LIMIT)):
                with self.subTest(tokens=tokens):
                    definition['context_tokens'] = tokens
                    path.write_text(json.dumps(definition))
                    with self.assertRaisesRegex(
                            RuntimeError, f'router contract: 1–{ROUTER_CONTEXT_LIMIT} tokens'):
                        render(config, host, 'qwen27b-q6k-pair')
                    with self.assertRaisesRegex(RuntimeError, 'router contract'):
                        available_profiles(config, host)
            definition['context_tokens'] = ROUTER_CONTEXT_LIMIT
            path.write_text(json.dumps(definition))
            self.assertEqual(render(config, host, 'qwen27b-q6k-pair')['catalog']['context_length'],
                ROUTER_CONTEXT_LIMIT)

    def test_invalid_repeated_arguments_or_missing_model_mount_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / 'qwen27b-q8-pair.json'; original = read(path)
            for key, value, message in [('--temp', ['1', '2'], 'Only --override-tensor'),
                    ('--cache-type-k', [], 'nonempty'), ('--model', '/weights/missing.gguf', 'declared artifact')]:
                with self.subTest(key=key):
                    definition = copy.deepcopy(original); definition['arguments'][key] = value
                    path.write_text(json.dumps(definition))
                    with self.assertRaisesRegex(RuntimeError, message): render(config, vision_host(host), 'qwen27b-q8-pair')
            # A sharded model is the one case where an undeclared file is not simply an argument that
            # points nowhere: the engine reads the folder, so a shard nobody declared still loads.
            path = home / (SOLO + '.json'); original = read(path)
            definition = copy.deepcopy(original); definition['artifacts'].pop(1)
            path.write_text(json.dumps(definition))
            with self.assertRaisesRegex(RuntimeError, 'missing a declared shard'):
                render(config, vision_host(host), SOLO)


class AConfigurationNamesItsModels(unittest.TestCase):
    """How many models a configuration loads is written in its own file, and it has to be written well.

    Every one of these refusals is a configuration that would otherwise render something other than
    what its author read: a list that does not include the file it is written in, a model named twice
    onto two cards, a configuration loaded as if it were a model. None of them can serve, and a
    machine that started one would be running a decision nobody selected.
    """

    def test_the_models_a_configuration_names_are_loaded_in_that_order(self):
        # The switch brings a configuration's models up one at a time in the order the file names
        # them, so the list is load-bearing for the drain: a renderer that sorted the models, or that
        # always put the configuration's own model first, would change what comes up when without
        # changing a byte of any profile.
        config, _, host = config_with('qwen27b-q8-pair', models=[EVERYDAY_FILE, 'qwen27b-q8-pair'])
        bundle = render(config, host, 'qwen27b-q8-pair')
        self.assertEqual(list(bundle['compose']['services']), [EVERYDAY, CODING])
        self.assertEqual([s['service'] for s in bundle['manifest']['services']], [EVERYDAY, CODING])
        self.assertEqual([m['model'] for m in bundle['catalog']['models']], [EVERYDAY, CODING])

    def test_a_configuration_that_names_two_models_loads_two_services(self):
        # One file, as many launches as it names: the number of Compose services is the number of
        # entries in the list, which is the whole content of the change and what every old assertion
        # about "the coding half and the everyday half" used to stand in for.
        for name in SELECTED:
            with self.subTest(profile=name):
                bundle = render(ROOT / 'config', host_for(name), name)
                self.assertEqual(sorted(bundle['compose']['services']), sorted(NAMED[name]),
                    name + ' does not load one service per model it names')
        # And the count comes out of the list rather than out of a rule about configurations: the 27B
        # pair, told to load only its own model, loads one service. It needs a machine with the one
        # pair it keeps, because a declared card with nothing placed on it is refused -- as it should
        # be, and that refusal is the other half of what the list means.
        config, home, _ = config_with('qwen27b-q8-pair', models=['qwen27b-q8-pair'])
        only = render(config, machine.stating(one_pair_host(ROSALINA), home), 'qwen27b-q8-pair')
        self.assertEqual(list(only['compose']['services']), [CODING])

    def test_a_configuration_must_name_the_models_it_loads(self):
        for models, message in [
                ([], 'must be a non-empty list'),
                ('everyday', 'must be a non-empty list'),
                (['qwen27b-q6k-pair'], 'must name itself'),
                (['qwen27b-q8-pair', 'qwen27b-q8-pair'], 'twice'),
                (['qwen27b-q8-pair', SOLO], 'is a configuration and cannot be loaded as a model')]:
            with self.subTest(models=models):
                config, _, host = config_with('qwen27b-q8-pair', models=models)
                with self.assertRaisesRegex(RuntimeError, message):
                    render(config, host, 'qwen27b-q8-pair')
        # A configuration file with the list taken out is not "one model, implicitly". A file that
        # states no decision is refused, because the answer used to be that it was stated twice.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / 'qwen27b-q8-pair.json'
            definition = read(path); definition.pop('models')
            path.write_text(json.dumps(definition))
            with self.assertRaisesRegex(RuntimeError, 'a configuration must name the models it loads'):
                render(config, host, 'qwen27b-q8-pair')

    def test_a_model_that_names_a_list_of_its_own_is_a_configuration(self):
        # The list is what makes a file a configuration, so naming one is not a detail about who loads
        # it: `everyday` carrying its own list would be a decision somebody can select, filed under
        # the name another configuration is loading as a model.
        config, _, host = config_with(EVERYDAY_FILE, models=[EVERYDAY_FILE])
        with self.assertRaisesRegex(RuntimeError, 'is a configuration and cannot be loaded as a model'):
            render(config, host, 'qwen27b-q8-pair')


class RegistryTests(unittest.TestCase):
    def test_every_selectable_configuration_agrees_with_its_rendered_catalog(self):
        registry = available_profiles(machine.CONFIG, BASELINE['host'])

        # The only list of configuration names spelled out in these tests, and it is spelled out to be
        # checked: SELECTED is the revision's claim about which profile files are selectable, and
        # the tree is what it is a claim about. The day the registry moves to the machine that carries
        # it, this guard is the test that says so, and it goes with the constant.
        self.assertEqual(set(SELECTED), set(selectable_at()),
            'runtime/config.py and config/profiles/ disagree about which profile files of this '
            'revision are selectable')
        # Loading more than one model is a statement about cards -- one model on one text pair and
        # another on the other -- and not about which engine the first of them runs, which is why a
        # Strata configuration joined this set on 2026-10-20 without either 27B pair changing.
        multi = [name for name in SELECTED if len(NAMED[name]) > 1]
        self.assertEqual([x['profile'] for x in registry['selectable'] if len(x['models']) > 1], multi)
        self.assertEqual([x['profile'] for x in registry['selectable']], list(SELECTED))
        # The models a configuration loads are listed with it, in the order it names them. A model an
        # operator cannot see they are about to load is a model they did not choose.
        self.assertEqual([[m['model'] for m in x['models']] for x in registry['selectable']],
            [NAMED[name] for name in SELECTED])
        for name in SELECTED:
            with self.subTest(profile=name):
                # One machine on both sides of the comparison, because a name now says which machine
                # it is talking about: a registry read on an unscoped host and a render on the machine
                # the definition names are two statements, and this test is only worth anything when
                # both are made about the same box.
                host = host_for(name)
                entry = next(x for x in available_profiles(ROOT / 'config', host)['selectable']
                    if x['profile'] == name)
                rendered = render(ROOT / 'config', host, name)
                model = next(m for m in rendered['catalog']['models'] if m['model'] == entry['model'])
                # And both say where the model runs: the machine the host settings name it by, on the
                # front of the name, on the page's registry row and in the published catalog alike.
                self.assertTrue(entry['display_name'].startswith(entry['default_name']))
                self.assertTrue(entry['default_name'].startswith(host_name(host) + ': '),
                    entry['default_name'])
                engine = service_engine(rendered, OWN[name])
                self.assertEqual(entry['display_name'], model['display_name'])
                self.assertEqual(entry['context_tokens'], model['context_length'])
                self.assertEqual(entry['engine_tag'], engine['tag'])
                self.assertEqual(entry['backend_revision'], engine['revision'])
                self.assertEqual(entry['exclusive'], exclusive(name))
                self.assertEqual(rendered['catalog']['configuration'],
                    {'id': name, 'exclusive': exclusive(name)})
                # Nothing a client sends is left unanswered and unsaid. Every configuration of this
                # machine answers `local-active`, `daytime` and -- from the model it loads beside its own,
                # or declared offline when it does not -- `nighttime`; and every configuration but the arm
                # declares `arm` offline, because the arm is the one configuration here that publishes a
                # service ID no other configuration publishes. That row is the machine saying "someone
                # offers that name, this launch is not the one", which is what stops a client holding it
                # from failing forever with nothing to show; the arm itself answers it, so it declares
                # nothing. A configuration built for the second machine declares none of this machine's
                # names either: an ID another box offers is not one this box ever promised.
                declares = [] if name == ARM or ROSALINA not in read(machine.HOME / (name + '.json'))['hosts'] \
                    else [{'model': OWN[ARM], 'aliases': [ARM_SERVICE],
                        'reason': 'not_loaded_by_this_configuration'}]
                self.assertEqual([{'model': service['model'], 'aliases': service['aliases'],
                    'reason': service['reason']} for service in rendered['catalog']['offline_services']],
                    declares,
                    'Configuration ' + name + ' does not publish the offline list this machine owes a router')
                # One service per model the file names, in the order it names them, each filed under
                # the model it loads -- which is the claim this whole change rests on.
                self.assertEqual(list(rendered['compose']['services']), NAMED[name])
                self.assertEqual([m['model'] for m in rendered['catalog']['models']], NAMED[name])
                for listed in entry['models']:
                    published = next(m for m in rendered['catalog']['models']
                        if m['model'] == listed['model'])
                    with self.subTest(model=listed['model']):
                        self.assertEqual(listed['display_name'], published['display_name'])
                        self.assertEqual(listed['context_tokens'], published['context_length'])
                        self.assertEqual(listed['service_ids'], sorted(published['aliases']))
                        self.assertEqual(listed['exclusive'], published.get('exclusive', False))
                # What a client can ask for is the union over the models loaded; what the
                # configuration is named after is a separate fact, because "what would answer" and
                # "what is loaded" are different questions and neither answers the other.
                self.assertEqual(entry['service_ids'],
                    sorted({sid for m in entry['models'] for sid in m['service_ids']}))
                self.assertEqual(entry['model_service_ids'], sorted(model['aliases']))
        # The model several configurations share is one launch, not one rendering per configuration
        # that names it: identical image, identical argv, identical GPU reservation.
        launches = {json.dumps(render(ROOT / 'config', vision_host(), name)['compose']['services'][EVERYDAY],
                   sort_keys=True) for name in LOADS[EVERYDAY]}
        self.assertEqual(len(launches), 1, 'the Everyday model is a different launch depending on '
            'which configuration asks for it')

    def test_catalog_names_each_backends_text_gpus_and_vision_gpu(self):
        host = vision_host()
        names = host['gpu_names']
        paired = render(ROOT / 'config', host, 'qwen27b-q8-pair')['catalog']
        coding, everyday = paired['models']
        self.assertEqual((coding['model'], everyday['model']), (CODING, EVERYDAY))
        self.assertEqual(coding['gpu_names'], names['daytime'])
        self.assertEqual(everyday['gpu_names'], names['nighttime'])
        self.assertEqual(len(coding['gpu_names']), len(coding['text_gpu_uuids']))
        self.assertEqual((coding['vision_gpu_name'], coding['vision_gpu_shared']), ('RTX 3080', True))
        self.assertEqual(paired['configuration'], {'id': 'qwen27b-q8-pair', 'exclusive': False})
        # The root projection is the first model's entry, names and all.
        self.assertEqual(paired['gpu_names'], coding['gpu_names'])
        [solo] = render(ROOT / 'config', host, SOLO)['catalog']['models']
        self.assertEqual(solo['gpu_names'], [*names['daytime'], *names['nighttime']])
        # A model that owns every text GPU holds the shared card to itself: nothing else is loaded to
        # share it with, so `vision_gpu_shared` says so rather than repeating what the configurations
        # that divide the machine say.
        self.assertEqual((solo['vision_gpu_name'], solo['vision_gpu_shared']), ('RTX 3080', False))
        self.assertEqual(solo['vision_device'], 'CUDA4')
        self.assertTrue(solo['capability_profile']['vision'])
        self.assertEqual(solo['input_modalities'], ['text', 'image'])
        # Without GPU vision the projector stays on the CPU and no vision card is named.
        cpu = render(ROOT / 'config', BASELINE['host'], 'qwen27b-q8-pair')['catalog']['models'][0]
        self.assertNotIn('vision_gpu_name', cpu)
        self.assertEqual(cpu['gpu_names'], BASELINE['host']['gpu_names']['daytime'])
        # The same profile on a host with no vision GPU publishes text, which is what it was until
        # the shared card was lent to it: the promise and the fact are never allowed to disagree.
        [text_only] = render(ROOT / 'config', BASELINE['host'], SOLO)['catalog']['models']
        self.assertNotIn('vision_gpu_uuid', text_only)
        self.assertFalse(text_only['capability_profile']['vision'])
        self.assertEqual(text_only['input_modalities'], ['text'])

    def test_every_model_declares_whether_it_is_nsfw(self):
        # Router clients pick "the most capable NSFW model" from this flag. It is a fact about one
        # model and its pack -- only the abliterated one is -- stated the same way whichever
        # configuration loads it, and a configuration that answers `nighttime` from a model that is
        # not abliterated says so rather than letting the service ID imply it.
        for name in SELECTED:
            with self.subTest(profile=name):
                catalog = render(ROOT / 'config', host_for(name), name)['catalog']
                flags = {m['model']: m['capability_profile']['nsfw'] for m in catalog['models']}
                self.assertEqual(flags, {model: model == EVERYDAY for model in NAMED[name]})
                # The document root is the first model published, and it is never the abliterated one.
                self.assertIs(catalog['models'][0]['capability_profile']['nsfw'], False)
                self.assertIs(catalog['capability_profile']['nsfw'], False)
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / (EVERYDAY_FILE + '.json')
            definition = read(path)
            for value in (None, 'yes'):
                if value is None:
                    definition['catalog']['capability_profile'].pop('nsfw', None)
                else:
                    definition['catalog']['capability_profile']['nsfw'] = value
                path.write_text(json.dumps(definition))
                with self.subTest(nsfw=value), self.assertRaisesRegex(RuntimeError, 'capability_profile.nsfw must be declared'):
                    render(config, host, 'qwen27b-q8-pair')

    def test_registry_offers_only_registered_profiles_and_names_configured_gpus(self):
        definitions = {path.stem: read(path) for path in machine.HOME.glob('*.json') if path.name != REGISTRY_FILE}
        # A profile that names the models it loads is a configuration, and every one has to be
        # registered; everything else in the directory is a model, and it is reachable only because
        # some configuration names it. A file that is neither is a launch nothing renders.
        configurations = {name for name, value in definitions.items() if 'models' in value}
        self.assertEqual(sorted(configurations), sorted(SELECTED))
        named = {model for name in SELECTED for model in profile_file(name)['models']}
        self.assertEqual(configurations | named, set(definitions),
            'a profile file no configuration names or loads is dead configuration')
        asked = available_profiles(machine.CONFIG, BASELINE['host'])
        selectable = [x['profile'] for x in asked['selectable']]
        for retired in ('daytime-swift', 'daytime-256', 'nighttime-256', 'nighttime', 'primary'):
            self.assertNotIn(retired, selectable)
        # The cards a registry names are the cards of the machine it was asked of. Nothing in this
        # revision can fill them in for a machine that has not been asked, and a page that showed cards
        # it had not been told about would be describing a machine it is not looking at.
        cards = {name for group in BASELINE['host']['gpu_names'].values() for name in group}
        self.assertTrue(asked['selectable'][0]['gpu_names'], 'a registry asked of a machine named no card it has')
        for entry in asked['selectable']:
            with self.subTest(profile=entry['profile']):
                self.assertTrue(set(entry['gpu_names']) <= cards,
                    entry['profile'] + ': the registry names a card this machine does not have')
                for model in entry['models']:
                    self.assertTrue(set(model['gpu_names']) <= cards,
                        model['model'] + ': the registry names a card this machine does not have')
        listed = available_profiles(ROOT / 'config', BASELINE['host'])
        # Each model of a configuration is drawn with the cards it runs on, in the order the file
        # names them: the page reads the cards off this and not out of its own head.
        self.assertEqual([m['gpu_names'] for m in listed['selectable'][0]['models']],
            [BASELINE['host']['gpu_names']['daytime'], BASELINE['host']['gpu_names']['nighttime']])

    def test_registry_publishes_no_host_paths_artifacts_or_checksums(self):
        registry = available_profiles(machine.CONFIG, BASELINE['host'])
        def check(value):
            if isinstance(value, dict):
                self.assertTrue({'model_path', 'mmproj_path', 'source', 'sources', 'artifacts',
                    'mounts', 'sha256', 'bytes', 'arguments'}.isdisjoint(value))
                for child in value.values(): check(child)
            elif isinstance(value, list):
                for child in value: check(child)
            elif isinstance(value, str):
                self.assertFalse(value.startswith('/'), value)
        check(registry)
        self.assertNotIn(BASELINE['host']['model_root'], json.dumps(registry))

    def test_cli_list_is_generated_from_the_same_registry(self):
        from runtime.__main__ import listed
        registry = available_profiles(machine.CONFIG, BASELINE['host'])
        lines = listed(machine.CONFIG, BASELINE['host']).splitlines()
        # One row per configuration, and under it one indented row per model it loads: `list` is the
        # command that answers "what could this machine be doing", and the answer is models -- one,
        # two, or as many as its cards hold -- rather than a configuration with a footnote.
        at = 0
        for entry in registry['selectable']:
            row = lines[at]; at += 1
            with self.subTest(profile=entry['profile']):
                self.assertTrue(row.startswith(entry['profile'] + ':'), row)
                self.assertIn(entry['display_name'], row)
                self.assertIn(entry['model'], row)
            for model in entry['models']:
                row = lines[at]; at += 1
                with self.subTest(model=model['model']):
                    self.assertTrue(row.startswith('    '), row)
                    self.assertIn(model['display_name'], row)
                    self.assertIn('every text GPU of this host' if model['exclusive']
                        else ' + '.join(model['gpu_names']) or 'cards unknown', row)
                    self.assertIn(', '.join(model['service_ids']) or 'no service ID', row)
        self.assertEqual(at, len(lines), 'the listing says something the registry does not know')

    def registry_with(self, name, mutate):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / (name + '.json')
            definition = read(path)
            if mutate is None:
                path.write_text('{')
            else:
                mutate(definition); path.write_text(json.dumps(definition))
            return available_profiles(config, host)

    def test_registry_reports_an_unreadable_or_invalid_profile_instead_of_guessing(self):
        with self.subTest(case='unreadable file'):
            # The record names the bodies it offers, so a body the machine cannot read is not a row the
            # registry may skip: it is a machine that cannot say what it offers.
            with self.assertRaisesRegex(RuntimeError, 'is not JSON this revision can read'):
                self.registry_with('qwen27b-q6k-pair', None)
        for name, mutate, expected in [
                ('qwen27b-q8-pair', lambda definition: definition.update(engine='no-such-engine'), 'unknown engine'),
                (EVERYDAY_FILE, lambda definition: definition.update(id='renamed'), 'differs from its filename'),
                # A model that owns every text GPU of this host cannot be named beside another one, and
                # a configuration that does so anyway is a configuration that lies about what it will
                # launch -- it would drain onto two launches that each need the whole machine.
                (SOLO, lambda definition: definition.update(models=[SOLO, EVERYDAY_FILE]),
                    'no other model can be loaded beside it'),
                ('qwen27b-q8-pair',
                    lambda definition: definition.update(context_tokens=ROUTER_CONTEXT_LIMIT + 1),
                    'router contract')]:
            with self.subTest(profile=name):
                with self.assertRaisesRegex(RuntimeError, expected):
                    self.registry_with(name, mutate)


class EnvironmentEngineTests(unittest.TestCase):
    """The solo engine is configured by the environment instead of an argument vector."""

    def bundle(self):
        return render(ROOT / 'config', host_for(SOLO), SOLO)

    def test_every_argument_is_either_an_environment_variable_or_house_metadata(self):
        definition = read(machine.HOME / (SOLO + '.json'))
        engine = ENGINES[definition['engine']]
        self.assertEqual(engine_interface(engine), 'environment')
        for key in definition['argument_order']:
            with self.subTest(argument=key):
                if key in ('--alias', '--model'):
                    self.assertNotIn(key, engine['environment'])
                else:
                    self.assertIn(key, engine['environment'])

    def test_the_service_is_rendered_from_its_own_arguments_and_mounts(self):
        definition = read(machine.HOME / (SOLO + '.json'))
        service = self.bundle()['compose']['services'][STRATA_SOLO]
        self.assertEqual(service['command'], [])
        self.assertEqual(service['entrypoint'], ['./docker-entrypoint.sh'])
        self.assertIs(service['read_only'], False)
        environment = service['environment']
        # Two of the mapped variables are the renderer's answer to the host, not the profile's: the
        # shared vision GPU turns the profile's text-only default on, and names the one card its
        # encoder runs on. The profile keeps the cheaper default; host.json decides (docs/shared-vision).
        for key, variable in ENGINES[definition['engine']]['environment'].items():
            if key in ('--vision', '--vision-device'):
                continue
            with self.subTest(argument=key):
                if key not in definition['arguments']:
                    # An argument a profile may leave unstated -- the two refinements of a
                    # conversation cache this configuration has not switched on -- is one the renderer
                    # invents no variable for, because an invented variable is the engine being told
                    # something no configuration stated.
                    self.assertNotIn(variable, environment)
                else:
                    self.assertEqual(environment[variable], str(definition['arguments'][key]))
        self.assertEqual(definition['arguments']['--vision'], 'no')
        self.assertEqual((environment['VISION'], environment['VISION_DEVICE']), ('yes', '4'))
        # The folder the engine reads is the folder the shards are mounted in, and the window is the
        # profile's context: neither is a value a profile could quietly disagree with.
        self.assertEqual(environment['GGUF_DIR'], str(Path(definition['arguments']['--model']).parent))
        self.assertEqual(environment['CONTEXT'], str(definition['context_tokens']))
        # Five cards are in the container and four are the language model's: --gpus is the engine's
        # own card list and stops where the text cards stop, so the encoder cannot spill onto one.
        self.assertEqual(environment['CUDA_VISIBLE_DEVICES'], '0,1,2,3,4')
        self.assertEqual(environment['GPUS'], '0,1,2,3')
        self.assertEqual(service['ulimits']['memlock'], -1)
        # Only the engine's own workspace is writable; every model file stays a read-only bind.
        writable = [x['target'] for x in service['volumes'] if not x['read_only']]
        self.assertEqual(writable, ['/data'])
        self.assertEqual([x['target'] for x in service['volumes'] if x['read_only']],
            [x['target'] for x in definition['artifacts']])

    def test_the_shared_vision_gpu_is_a_fifth_card_the_language_model_never_sees(self):
        """The card the encoder runs on joins the container; the text placement does not move.

        This is the whole point of putting the encoder on the shared GPU: the four cards the language
        model is laid out across keep every byte they have today, and the encoder gets a card of its
        own instead of a reservation taken out of each of those four.
        """
        bundle = self.bundle()
        service = bundle['compose']['services'][STRATA_SOLO]
        host = host_for(SOLO)
        text = text_gpus(host, read(machine.HOME / (SOLO + '.json')))
        self.assertEqual(service['deploy']['resources']['reservations']['devices'][0]['device_ids'],
            [*text, VISION])
        self.assertNotIn(VISION, service['environment']['GPUS'].split(','))
        entry = bundle['catalog']['models'][0]
        self.assertEqual((entry['text_gpu_uuids'], entry['vision_gpu_uuid'], entry['vision_device']),
            (text, VISION, 'CUDA4'))
        # CUDA_VISIBLE_DEVICES is this container's own numbering and the encoder is placed by a number
        # in it, so the catalog states what the container was told, not a UUID list it was never given.
        self.assertEqual(entry['cuda_visible_devices'], '0,1,2,3,4')
        self.assertEqual(int(service['environment']['VISION_DEVICE']), len(text))

    def test_a_host_with_no_shared_vision_gpu_renders_the_text_only_model_it_was(self):
        """host.json is the switch, and the profile is the same file whichever way it is set.

        Since 2026-12-06 this has to hold for the Qwen4 entry too, and the extension is the point:
        that entry now maps --vision-device, and a mapping is the engine's declaration, not a
        request. A host that names no vision GPU lends no card on that entry exactly as on the
        others -- the mapping is what makes the card placeable, not what places it.
        """
        definition = read(machine.HOME / (SOLO + '.json'))
        service = render(ROOT / 'config', BASELINE['host'], SOLO)['compose']['services'][STRATA_SOLO]
        self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2,3')
        self.assertEqual(service['environment']['VISION'], 'no')
        self.assertNotIn('VISION_DEVICE', service['environment'])
        self.assertEqual(service['deploy']['resources']['reservations']['devices'][0]['device_ids'],
            text_gpus(BASELINE['host'], definition))
        entry = render(ROOT / 'config', BASELINE['host'], SOLO)['catalog']['models'][0]
        self.assertEqual(entry['mmproj_offload'], 'none')
        self.assertNotIn('vision_gpu_uuid', entry)
        # And the same on the entry that now carries the device mapping: no card is lent by the
        # mapping alone, and the catalog publishes the text-only render it was. The tree's host is
        # the baseline host -- it names no vision GPU, which is the whole of the switch.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            self.assertIsNone(host.get('vision_gpu_id'))
            path = home / (SOLO + '.json')
            body = read(path)
            body['engine'] = QWEN4
            path.write_text(json.dumps(body))
            bundle = render(config, host, SOLO)
            service = bundle['compose']['services'][STRATA_SOLO]
            entry = bundle['catalog']['models'][0]
            self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2,3')
            self.assertEqual(service['environment']['VISION'], 'no')
            self.assertNotIn('VISION_DEVICE', service['environment'])
            self.assertEqual(service['deploy']['resources']['reservations']['devices'][0]['device_ids'],
                text_gpus(host, body))
            self.assertEqual(entry['mmproj_offload'], 'none')
            self.assertNotIn('vision_gpu_uuid', entry)

    def test_the_sampling_preset_the_profile_states_is_the_variable_the_image_reads(self):
        # The engine's own default is greedy and its setup never writes the sampling block, so the
        # only thing that decides what a routed request that sends no sampling gets is this variable
        # and the entry point that writes it into the run config. Every configuration still selectable
        # states the preset the card asks for; a profile that states nothing renders nothing, which
        # leaves whatever the last-selected configuration wrote sitting in the workspace.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            service = render(config, host, SOLO)['compose']['services'][STRATA_SOLO]
            self.assertEqual(service['environment']['SAMPLING'], 'thinking')
            self.assertNotIn('VISION_DEVICE', service['environment'])
            path = home / (SOLO + '.json')
            definition = read(path)
            definition['arguments'].pop('--sampling')
            definition['argument_order'].remove('--sampling')
            path.write_text(json.dumps(definition))
            service = render(config, host, SOLO)['compose']['services'][STRATA_SOLO]
            self.assertNotIn('SAMPLING', service['environment'])

    def test_a_sampling_preset_the_entry_point_cannot_write_is_refused_before_any_drain(self):
        # A preset is a name from a table that lives in the image, because the engine refuses to
        # start on a sampling value it does not understand and this model is exclusive: a config
        # it refuses is nothing serving. So a value outside the table is a render error, not a boot
        # that dies after the drain, and numbers are refused for the same reason.
        for preset in ('temperature=1.0', '1.0', 'Thinking', 'greedy', '', True):
            with self.subTest(sampling=preset):
                with tempfile.TemporaryDirectory() as tmp:
                    config, home, host = machine.tree(Path(tmp))
                    path = home / (SOLO + '.json')
                    definition = read(path)
                    definition['arguments']['--sampling'] = preset
                    path.write_text(json.dumps(definition))
                    with self.assertRaisesRegex(RuntimeError, '--sampling states'):
                        render(config, host, SOLO)
        # And stating nothing at all is the engine's own default, which is what every profile that
        # has never heard of this key gets.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / (SOLO + '.json')
            definition = read(path)
            definition['arguments'].pop('--sampling')
            definition['argument_order'].remove('--sampling')
            path.write_text(json.dumps(definition))
            service = render(config, host, SOLO)['compose']['services'][STRATA_SOLO]
            self.assertNotIn('SAMPLING', service['environment'])

    def test_the_encoder_is_placed_at_the_end_of_whatever_cards_the_container_is_given(self):
        # The encoder takes its card from a number in the container's own CUDA_VISIBLE_DEVICES, and the
        # number is derived from how many text cards this configuration reserves -- not from a host
        # integer. One host states one host.json, and it now serves a solo configuration whose text
        # model takes four cards and a paired one whose text model takes two, so the same physical
        # card is CUDA4 in one container and CUDA2 in the other. What keeps the encoder off a text
        # card is that the shared card is refused as a text-pair member and appended last: a host
        # stating any other number is ignored, and only a value that cannot be an index at all is a
        # typo worth refusing over.
        for stated in (0, 3, 4, 9):
            host = vision_host()
            host['vision_cuda_device'] = stated
            with self.subTest(vision_cuda_device=stated):
                bundle = render(ROOT / 'config', host, SOLO)
                service = bundle['compose']['services'][STRATA_SOLO]
                visible = [int(x) for x in service['environment']['CUDA_VISIBLE_DEVICES'].split(',')]
                # The number is derived, so every int the host states is ignored. What places the
                # encoder is that the shared card is the last card this container is given, and the
                # index names it: the reserved list ends on the vision GPU, and the container numbers
                # what it is given from 0.
                self.assertEqual(visible, list(range(len(visible))))
                self.assertEqual(bundle['manifest']['services'][0]['gpu_device_ids'][-1], VISION)
                self.assertEqual(service['environment']['VISION_DEVICE'], str(len(visible) - 1))
        with self.subTest(vision_cuda_device='4'), self.assertRaisesRegex(RuntimeError, 'is an int'):
            host = vision_host(); host['vision_cuda_device'] = '4'
            render(ROOT / 'config', host, SOLO)

    def test_a_two_card_strata_layout_places_its_encoder_beside_two_text_cards(self):
        # The rendering this whole change exists for: the same host.json, the same image, and a Strata
        # configuration whose text model takes half the cards. Before 2026-10-20 the two layouts were
        # mutually exclusive in one host file, because the solo layout's number was the only one the
        # host could state.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / (SOLO + '.json')
            definition = read(path)
            definition.pop('exclusive'); definition['gpu_group'] = 'daytime'
            # Half the cards for this model means the other half is somebody's: a configuration that
            # left a declared card unplugged leaves a card the operator believes is serving with
            # nothing that can be placed on it.
            definition['models'] = [SOLO, EVERYDAY_FILE]
            definition['arguments']['--gpus'] = '0,1'
            definition['container']['environment']['CUDA_VISIBLE_DEVICES'] = '0,1'
            path.write_text(json.dumps(definition))
            service = render(config, vision_host(host), SOLO)['compose']['services'][STRATA_SOLO]
            self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2')
            self.assertEqual(service['environment']['VISION_DEVICE'], '2')
            self.assertEqual(service['environment']['GPUS'], '0,1')
            self.assertEqual(service['environment']['VISION'], 'yes')
            # And the solo layout still renders on that same host, at its own number.
            # The configuration as its machine keeps it, unedited, on the same host: the two layouts
            # differ only in what a body says, and a body a machine keeps is the only place either one
            # is decided.
            solo = render(machine.CONFIG, vision_host(), SOLO)['compose']['services'][STRATA_SOLO]
            self.assertEqual(solo['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2,3,4')
            self.assertEqual(solo['environment']['VISION_DEVICE'], '4')

    def test_an_engine_that_cannot_name_the_encoder_card_is_lent_no_card(self):
        # Rolling this profile back to the text-only image of the same revision is a profile change, and
        # it has to render the way it did before the encoder: four cards, no VISION_DEVICE, text in the
        # catalog. An image with no way to place an encoder is never handed a fifth GPU to wander onto.
        # The statements this house's entry point writes -- the encoder's card, the sampling preset,
        # the tool-call switch, the conversation cache and the PLE table -- are the image's, so the
        # rollback drops those lines with it rather than rendering variables nothing in that image reads.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / (SOLO + '.json')
            definition = read(path)
            definition['engine'] = 'strata-296b59d2f73c'
            path.write_text(json.dumps(definition))
            # Each of the statements this entry point writes refuses on its own, and only after the one
            # before it has been taken out: the refusal is raised at the first argument the image cannot
            # be told, so a profile that states several names only the first.
            for flag in ('--sampling', '--tool-call-recovery', '--conversation-cache-mib',
                         '--conversation-cache-min-free-mib', '--ple-gguf'):
                with self.subTest(argument=flag):
                    with self.assertRaisesRegex(RuntimeError, flag + ' has no environment variable'):
                        render(config, vision_host(host), SOLO)
                    definition['arguments'].pop(flag, None)
                    if flag in definition['argument_order']:
                        definition['argument_order'].remove(flag)
                    path.write_text(json.dumps(definition))
            for key in ('--sampling', '--tool-call-recovery', '--vision-device'):
                definition['arguments'].pop(key, None)
                if key in definition['argument_order']:
                    definition['argument_order'].remove(key)
            path.write_text(json.dumps(definition))
            bundle = render(config, vision_host(host), SOLO)
            service = bundle['compose']['services'][STRATA_SOLO]
            self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2,3')
            self.assertEqual(service['environment']['VISION'], 'no')
            self.assertNotIn('VISION_DEVICE', service['environment'])
            self.assertNotIn('SAMPLING', service['environment'])
            self.assertEqual(
                len(service['deploy']['resources']['reservations']['devices'][0]['device_ids']), 4)
            self.assertEqual(bundle['catalog']['models'][0]['input_modalities'], ['text'])

    def test_the_qwen4_entry_maps_the_encoder_device_and_is_lent_the_shared_card(self):
        """The 2026-12-06 edit, rendered: the mapping is the whole difference, and it points this way.

        `strata-q4-117c554a849e` (Strata 0.2.27, registered 2026-12-04) was registered without a
        `--vision-device` mapping because upstream records that the Qwen4 UD GGUF builds stop at
        load with the picture reader enabled. The operator's intent is one shared vision GPU serving
        both models and host.json already declares the card, so the entry gained the line its two
        sibling entries carry on 2026-12-06, and the 0.2.28 entry `strata-q4-e654c31512de` carries
        the same line. What that line buys is the renderer's contract, and the contract is what
        this test pins: the mapping is the engine's declaration, and once it exists the renderer
        places the encoder whatever the profile states -- the body here states the text-only
        default `--vision no` and the rendering says yes (engine_vision_gpu, docs/shared-vision.md).
        The upstream stop-at-load record is superseded on the shape this entry serves: on
        2026-12-07 both live profiles booted with the reader on against strata-q4-lite 0.1.75.1
        and answered image prompts on the direct and the router path alike (RECEIPT.md, section 4).
        The entry point's old refusal -- a container handed a card for an encoder it is told not to
        run -- cannot happen while the mapping is the thing that hands it, because the same
        renderer that hands the card is the one that says yes.
        """
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / (SOLO + '.json')
            definition = read(path)
            definition['engine'] = QWEN4
            path.write_text(json.dumps(definition))
            host = vision_host(host)
            text = text_gpus(host, definition)
            self.assertEqual(len(text), 4)
            bundle = render(config, host, SOLO)
            service = bundle['compose']['services'][STRATA_SOLO]
            entry = bundle['catalog']['models'][0]
            # Five cards in the container, four of them the language model's, and the encoder placed
            # on the fifth: the profile states --vision no and the renderer overrides it, and the
            # device is the container's own index after the text cards, not a host integer.
            self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2,3,4')
            self.assertEqual((service['environment']['VISION'],
                service['environment']['VISION_DEVICE']), ('yes', '4'))
            self.assertEqual(service['environment']['GPUS'], '0,1,2,3')
            self.assertEqual(service['deploy']['resources']['reservations']['devices'][0]['device_ids'],
                [*text, VISION])
            # And the catalog publishes the encoder the container was given, not the body's promise:
            # the image modalities, the card by UUID and by the index it was placed at, and the GPU
            # mmproj offload. An exclusive configuration shares the card with nothing.
            self.assertEqual(entry['input_modalities'], ['text', 'image'])
            self.assertIs(entry['capability_profile']['vision'], True)
            self.assertEqual(entry['mmproj_offload'], 'gpu')
            self.assertEqual(entry['vision_gpu_uuid'], VISION)
            self.assertEqual(entry['vision_device'], 'CUDA4')
            self.assertFalse(entry['vision_gpu_shared'])
            self.assertEqual(entry['cuda_visible_devices'], '0,1,2,3,4')
            # One line of one engine's map is still the whole difference. The same body on the same
            # host, on the text-only entry that still maps no device, is the text-only render: four
            # cards, the picture reader off, and the catalog without the encoder. The statements the
            # entry point writes refuse on that entry, so they come out of the body with it.
            definition['engine'] = 'strata-296b59d2f73c'
            for flag in ('--sampling', '--tool-call-recovery', '--conversation-cache-mib',
                         '--conversation-cache-min-free-mib', '--ple-gguf'):
                definition['arguments'].pop(flag)
                definition['argument_order'].remove(flag)
            path.write_text(json.dumps(definition))
            bundle = render(config, host, SOLO)
            service = bundle['compose']['services'][STRATA_SOLO]
            entry = bundle['catalog']['models'][0]
            self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2,3')
            self.assertEqual(service['environment']['VISION'], 'no')
            self.assertNotIn('VISION_DEVICE', service['environment'])
            self.assertEqual(entry['input_modalities'], ['text'])
            self.assertIs(entry['capability_profile']['vision'], False)
            self.assertEqual(entry['mmproj_offload'], 'none')
            self.assertNotIn('vision_gpu_uuid', entry)

    def test_an_entry_that_maps_the_device_without_vision_is_refused_at_render(self):
        # The require behind the mapping's other half (engine_vision_gpu): an engine that can be told
        # which card its encoder runs on but never told to start one is a card with no question to
        # answer. No entry in this table is in that state -- every entry maps both or neither -- so
        # the state is reached by editing the table, which is where a future entry lands if it copies
        # half of the line.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = config / 'shared.json'
            shared = read(path)
            shared['engines'][QWEN4]['environment'].pop('--vision')
            path.write_text(json.dumps(shared))
            path = home / (SOLO + '.json')
            body = read(path)
            body['engine'] = QWEN4
            body['arguments'].pop('--vision')
            body['argument_order'].remove('--vision')
            path.write_text(json.dumps(body))
            with self.assertRaisesRegex(RuntimeError, 'maps --vision-device but not --vision'):
                render(config, vision_host(host), SOLO)

    def test_the_rope_statements_refuse_on_the_image_without_the_entry_point(self):

        # The rollback story for the ring is the story for every entry-point fact: the text-only tag
        # runs upstream's entry point, there is nothing in that image to write a rope into the run
        # config, and the refusal names what a profile can do instead (drop the line, which rolls a
        # stretched-window promise back to a trained-window one -- and the ceiling refuses the window by
        # itself). The rung this is built on is written into a copied tree: which rung a machine keeps
        # beside its resident is that machine's business, and what is under test here is what an image
        # can read and what the contract permits.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            name, definition, path = a_rope_ring(home)
            definition['engine'] = 'strata-296b59d2f73c'
            path.write_text(json.dumps(definition))
            for flag in ('--sampling', '--tool-call-recovery', '--conversation-cache-mib',
                         '--conversation-cache-min-free-mib', '--conversation-cache-slots',
                         '--conversation-cache-min-tokens', '--ple-gguf',
                         '--rope-scaling', '--rope-scale', '--yarn-orig-ctx'):
                with self.subTest(argument=flag):
                    with self.assertRaisesRegex(RuntimeError, flag + ' has no environment variable'):
                        render(config, vision_host(host), name)
                    definition['arguments'].pop(flag, None)
                    definition['argument_order'].remove(flag)
                    path.write_text(json.dumps(definition))
            # With every entry-point statement gone the image renders -- the window is what is left
            # of the stretched-window claim, and it is the contract that answers: 262,144 or nothing.
            bundle = render(config, vision_host(host), name)
            environment = bundle['compose']['services'][STRATA_SOLO]['environment']
            for variable in ('ROPE_SCALING', 'ROPE_SCALE', 'YARN_ORIG_CTX', 'SAMPLING'):
                self.assertNotIn(variable, environment)
            definition['context_tokens'] = 262144
            path.write_text(json.dumps(definition))
            self.assertEqual(render(config, vision_host(host), name)['catalog']['context_length'], 262144)

    def test_an_exclusive_model_is_published_without_llama_cpp_only_claims(self):
        bundle = self.bundle()
        entry = bundle['catalog']['models'][0]
        definition = read(machine.HOME / (SOLO + '.json'))
        self.assertEqual(entry['model'], definition['arguments']['--alias'])
        # A model of this machine, so it answers the service IDs a client of this machine sends --
        # including `nighttime`, which it answers itself rather than leaving a client with nothing.
        self.assertEqual(set(entry['aliases']), set(CLIENT_SERVICES))
        # The router takes the first alias that is not the compatibility ID as the service a client
        # sends, so the order is load-bearing, not cosmetic.
        self.assertEqual(next(a for a in entry['aliases'] if a != COMPATIBILITY_ALIAS), 'daytime')
        self.assertEqual(entry['context_length'], definition['context_tokens'])
        self.assertEqual(entry['total_context_length'], definition['context_tokens'])
        self.assertEqual(entry['input_modalities'], ['text', 'image'])
        self.assertIs(entry['capability_profile']['vision'], True)
        self.assertIs(entry['capability_profile']['nsfw'], False)
        # The house contract still holds: no server-side output ceiling, and the full window.
        self.assertEqual(entry['output_policy'], 'unrestricted')
        # Nothing is claimed about caches and projectors this engine was never given. `mmproj_path` is
        # the llama.cpp projector file the server was handed on its command line; this engine is told
        # to build an encoder and finds its own weights, so the catalog says which card runs it
        # instead of which path was passed.
        for field in ('kv_cache', 'fit_target', 'global_ram_prompt_cache_mib', 'mmproj_path'):
            with self.subTest(field=field):
                self.assertNotIn(field, entry)
        # Four text cards plus the shared one, and the entry says which is which.
        self.assertEqual(len(entry['text_gpu_uuids']), 4)
        self.assertEqual(entry['gpu_uuids'], [*entry['text_gpu_uuids'], VISION])
        self.assertEqual(len(entry['gpu_uuids']), 5)
        self.assertTrue(any('not been attested' in warning for warning in entry['deployment_warnings']))


    def test_the_solo_service_keeps_the_house_container_settings(self):
        """Attempt one of this switch died on KeyError: 'restart'.

        The engine entry declares its own container_defaults and they replaced the shared ones, so the
        solo service arrived with no restart policy, no init, no logging and no pull policy. The merge
        is the fix; this is the test that would have caught it, stating both halves: what the house
        provides and what the engine is allowed to narrow.
        """
        shared = read(ROOT / 'config/shared.json')['container_defaults']
        cfg = self.bundle()['compose']['services'][STRATA_SOLO]
        for key in CONTAINER_CONTRACT:
            with self.subTest(setting=key):
                self.assertIsNotNone(cfg.get(key))
        self.assertEqual(cfg['pull_policy'], shared['pull_policy'])
        self.assertEqual(cfg['restart'], shared['restart'])
        self.assertIs(cfg['init'], shared['init'])
        self.assertEqual(cfg['logging'], shared['logging'])
        # What the engine narrowed still survives the merge.
        self.assertEqual(cfg['entrypoint'], ['./docker-entrypoint.sh'])
        self.assertIs(cfg['read_only'], False)
        self.assertEqual(cfg['healthcheck']['start_period'], '3600s')
        self.assertEqual(cfg['healthcheck']['retries'], 8)
        self.assertEqual(cfg['ulimits'], {'core': 0, 'memlock': -1})
        self.assertEqual(cfg['stop_grace_period'], '180s')
    def test_the_engine_identity_is_pinned(self):
        engine = ENGINES[read(machine.HOME / (SOLO + '.json'))['engine']]
        self.assertEqual(engine['revision'], '296b59d2f73c8f04a805df29c2fa97655adace78')
        self.assertEqual(engine['tag'], 'local/strata:296b59d2f73c-vision')
        self.assertEqual(engine['release'], 'v0.1.44.1')
        # Built on this host from the pinned revision with the image encoder compiled in
        # (BUILD_VISION=1), not downloaded: the upstream releases ship Windows zips only. Receipt and
        # image digest in ops/reports/20261017-strata-sampling/README.md. The text-only image of the
        # same revision is a different image with a different digest, because the encoder is compiled
        # in at build time and is not a runtime switch.
        #
        # Rebuilt on 2026-10-17 for one layer and nothing else: the same upstream base
        # (strata-upstream:296b59d2f73c-vision, both base digests unchanged) with this house's entry
        # point, whose sha256 (8b8a5ef3862ce0ac42fd0e4338b933bd303a68ae9005178ff36b605dbe5745a3) is
        # verified equal to the file in runtime/overlay/ inside the built image, and whose upstream
        # half (e85f40f57d036d1247804321a1164be707873712851e093998df97a2398b76b2) is the file it execs.
        # The first rebuild of that day lost the identity labels and this line caught it: the id was
        # pinned to an image whose inspect output carried no org.opencontainers.image.revision, the
        # candidate built, and the deploy was refused as `pinned inference engine identity changed`
        # with the box still serving the revision before it. The recipe in runtime/overlay/Dockerfile
        # takes the labels as required build arguments and refuses a build that omits them, and
        # test_the_overlay_layer_declares_the_identity_the_runtime_reads_back keeps it that way.
        # The pin below is the id that recipe builds today, entry point included: the id covers the
        # text of the Dockerfile as well as its layers, so editing the recipe above -- even a comment
        # -- means rebuilding and re-pinning this line, never remembering an old build.
        # The image this line pointed at before the rebuild is kept on the box as
        # local/strata:296b59d2f73c-vision-pre-cache, so this line is the rollback: one re-pin, one
        # deploy, and the box is running the entry point that knows nothing about a conversation cache.
        #
        # Rebuilt again on 2026-10-18, again for one layer: the entry point, now
        # 7adc6bae12393a6298a560fda0e6ff5af7606407fa69ad02bc0ba9abd5c0dcb5, which writes the session
        # window the profile states into the args list the engine reads it from. The upstream half is
        # byte for byte the file above (e85f40f57d036d1247804321a1164be707873712851e093998df97a2398b76b2),
        # the base and both base digests are the same, and 22 layers come back identical at every
        # index but the one that carries the entry point. Proven by running the entry point in the
        # built image against a copy of this box's real run config, at the production environment with
        # CONTEXT raised: the args list came back with two entries different, `163840` out and
        # `196608` in, every other key of the file byte for byte what it was, and the line "already"
        # for the encoder's card, the sampling preset, the recovery switch and the cache budget. Built
        # from the canonical build dir on the box (~/ops/strata-build/overlay, the recipe in
        # runtime/overlay/), log build-0.1.44.1-vision-context-20261018.log beside it. Receipt
        # ops/reports/20261018-strata-vision-context/README.md. The image before it is kept as
        # local/strata:296b59d2f73c-vision-pre-context.
        #
        # And again on 2026-10-18 for the fact-8 layer: the entry point, now
        # ee4cf6b909700eb58ce27ddf98f00c650cbb3c5698e76d98baee6939c81a0495, writes the position ring
        # a rope-scaled window is read through (ROPE_SCALING/ROPE_SCALE/YARN_ORIG_CTX -> --rope-scaling
        #/--rope-scale/--yarn-orig-ctx) and strips any ring the profile does not state, because a
        # 262K sibling must never boot through the 512K configuration's factor in silence. Same base,
        # same upstream half, built from /tmp/overlay-rope with the canonical recipe; the image before
        # it is kept as local/strata:296b59d2f73c-vision-pre-rope, which is also what a rollback of
        # this pin boots.
        # And again on 2026-10-20 for facts 9-11: the entry point, now
        # 8dfd5dd2680b53c7526987c9d5536c2cca637310862a988404d7b58cc1846124, writes the per-card VRAM
        # reserve, the control vector with its layer range, and the engine's durable log path -- the
        # three settings this box had been carrying as hand edits inside the workspace. Built from
        # ~/tmp/overlay-build-20261020 on the same base and the same upstream half (receipt
        # ops/reports/20261020-strata-vision/); the image before it is kept as
        # local/strata:296b59d2f73c-vision-pre-cvec, which is also what a rollback of this pin boots.
        # Note what a pin change is: image_id is inside the bundle, so this moved the config_sha256 of
        # the three configurations that run this image and of none that does not -- tests/fixtures/
        # active-bundles.json is where that shows up, and the container in service keeps running the
        # image it was made from until a switch moves it. BuildKit attaches a per-build attestation,
        # so this id is this box's build of that entry point and not a reproducible digest: the entry
        # point's own sha256, verified inside the image, is what identifies the content.
        #
        # And again on 2026-12-12, rebuilt on Daisy for the restored Flash-Next configuration, and
        # the first re-pin of this line made on a machine that never held the image before it: the
        # pinned id named Rosalina's build of the tag
        # (sha256:79fc1949f635359f4428b174b4fbc4ed5f5ea0077591a1e7067a8dc1cdcefc62), which was never
        # exported -- the private recovery kits since 2026-10-15 carry qwen38-dual-836d571 and two
        # Strata tags and not this one (docs/rebuild.md) -- so the restored configuration,
        # Rosalina's flash-next-strata-solo-thinking-recovery-cache brought back as a Daisy
        # resident, had no image to boot with pull_policy never. The tag was rebuilt on Daisy from
        # the pinned source revision (296b59d2f73c, v0.1.44.1, their own Dockerfile unmodified,
        # CUDA_ARCHITECTURES=86,89 BUILD_VISION=1 on nvidia/cuda:13.0.0-devel-ubuntu24.04 pulled by
        # the digest this entry already records), with this repository's runtime/overlay/ as the
        # house layer and the identity labels the runtime reads back carried; the entry point inside
        # the image is this repository's, sha256
        # 86484b4a07ed39ca2e6df460eaa601d65218193b82c452f8342275cc8d60b6e2, and it is twelve facts
        # now: fact 12 rides in the image and nowhere else here, because this entry states no
        # --reasoning-close-retry mapping and carries no receipt, and no configuration of it states
        # one. The image's BUILD.json reports vision gpu. There is no previous copy of the tag on
        # the machine that holds this pin, so there is no pre-* tag to keep: the image this line
        # pointed at before stays where it was built, on Rosalina, and a rollback of this line
        # re-pins to it rather than retagging anything. Build log ~/tmp/strata-build/build-*.log on
        # Daisy. Note what a pin change is here: the five bundles that run this image moved and of
        # none that does not -- tests/fixtures/active-bundles.json is where that shows up, as a
        # recreate and not a refusal.
        self.assertEqual(engine['image_id'],
                         'sha256:d2efe7f2add63d9fdc75307957bf18822a1be7186f63b6036c3fe29a06df4c8f')
        self.assertEqual(engine['repository'], 'https://github.com/Niko1221/Strata')
        self.assertEqual(engine['cuda_architectures'], ['86', '89'])
        self.assertEqual(engine['interface'], 'environment')
        self.assertGreater(engine['readiness_wait_seconds'], 450)
        # Being told which card its encoder runs on is the whole difference between an engine the
        # renderer may lend the shared vision GPU to and one it has to leave the card out of.
        self.assertEqual(engine['environment']['--vision-device'], 'VISION_DEVICE')

    def test_the_qwen4_engine_is_pinned_to_the_image_this_host_built(self):
        """The identity of the 0.2.28 entry, and the fields about it that are not boilerplate.

        Everything below was read off the candidate on the host that built it on 2026-12-07
        (ops/reports/20261207-strata-0.2.28-upgrade/RECEIPT.md). The revision is the commit the
        `v0.2.28` tag object points at; the base is the immutable `0.2.28-cuda13` release image,
        which is what `latest-cuda13` names, so 0.2.28 is the current CUDA line. The 0.2.27 entry
        it moves from is not replaced by the move: it stays registered as the rollback target
        until the retention window closes, and the last block below states that it is still pinned
        to its own image -- retiring either entry is a decision, and this is what makes it one.
        """
        engine = ENGINES[QWEN4]
        self.assertEqual(engine['tag'], 'local/strata:0.2.28-cuda13-runtime')
        self.assertEqual(engine['revision'], 'e654c31512de7dce66cd767c210ffb28d8e26fb9')
        self.assertEqual(engine['release'], 'v0.2.28')
        self.assertEqual(engine['repository'], 'https://github.com/Niko1221/Strata')
        # The id is this box's build of the deployment adapter over that base, and BuildKit attaches a
        # per-build attestation, so it is a receipt for one build rather than a reproducible digest of
        # the source: a rebuild that lands a different id is re-pinned here and reconciled on the host
        # before the first start, never remembered from an older build. What identifies the content is
        # the adapter's own sha256, verified inside the image and asserted below against this checkout.
        self.assertEqual(engine['image_id'],
            'sha256:14b7d7068134559477c301a8af37d621faa2c1b768e2d086dacb13c13a5800b1')
        # The manifest/repo digest of the upstream base, the same semantics the 0.2.27 entry's base
        # digest carries -- not the OCI config digest.
        self.assertEqual(engine['build_base_digest'], engine['runtime_base_digest'])
        self.assertEqual(engine['build_base_digest'],
            'sha256:f39099f531b2ee7be4f441a8db774a31dad02d5ab84b71de331f82128d402951')
        # sm_86 and sm_89 are this box; sm_75 and sm_120 are the other machines' cards, the same set
        # the 0.2.27 entry carries and the set the 0.1.75.1 shape manifest states.
        self.assertEqual(engine['cuda_architectures'], ['75', '86', '89', '120'])
        self.assertEqual(engine['interface'], 'environment')
        self.assertTrue(engine['runs_as_image_user'])
        # The first start reads 31 GB of shards and installs the model's own derived state -- trunk
        # view, expert pack, MTP drafter -- before it answers, so the window is the one the host
        # measured and not the default 450 s.
        self.assertGreater(engine['readiness_wait_seconds'], 450)
        # What the adapter image is told to run, and what it would run if this block were left out:
        # the house defaults are a llama.cpp container, so an engine entry that names no entry point
        # arrives asking for /app/llama-server with a 180 s health-check grace, which is a container
        # that never starts and a first boot marked unhealthy while it is still reading its shards.
        defaults = engine['container_defaults']
        self.assertEqual(defaults['entrypoint'], ['./docker-entrypoint.sh'])
        self.assertIs(defaults['read_only'], False)
        self.assertEqual(defaults['healthcheck']['start_period'], '3600s')
        self.assertEqual(defaults['healthcheck']['retries'], 8)
        # The first-start contract, present and shaped. `controller.provisioning()` is the only reader
        # of this key, and it is what lets the switch tell the build from the load: without it there is
        # no preparation, and the readiness window has to cover writing ~20 GB of derived state *and*
        # loading it after the drain. That is the shape of the switch this house measured failing on
        # 2026-10-12 -- container up, the whole window spent inside the engine's first-boot work, never
        # reaching /health, abandoned with the router drained (docs/deployment.md, "The switch prepares
        # the trial itself") -- and the measurement beside it is why the split goes this way and not
        # the other: the build runs beside a loaded model in under ten minutes with that model at
        # 0.003 s against its own 0.002 s baseline and never unhealthy, while the warm phase refuses
        # outright while anything is serving. Checked as shape rather than re-rendered, because the
        # switch half is exercised by the provisioning and restoration suites.
        provision = engine['provisioning']
        self.assertEqual(provision['workspace_target'], '/data')
        self.assertEqual(provision['ready_files'], ['config/strata-*.json'])
        # And the marker has to be the file this model actually finishes with. setup.py names it after
        # the family (`qwen4_family.FAMILY`), so a literal for another family's workspace is the older
        # lesson in runtime/provision.ready_files: a marker that quietly stops matching waits forever
        # for a build that already happened.
        from runtime.provision import matching, ready_files
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            written = workspace / 'config' / 'strata-qwen4-35b-a3b-ud_iq4_xs.json'
            written.parent.mkdir()
            self.assertEqual(matching(ready_files(workspace, provision)), [],
                'an empty Qwen4 workspace must not read as built')
            written.write_text('{}')
            self.assertEqual([Path(found).name for found in matching(ready_files(workspace, provision))],
                ['strata-qwen4-35b-a3b-ud_iq4_xs.json'])
        # The two statements that decide this entry and not its neighbour: the encoder device mapping
        # it carries, and a receipt tied to its own image id.
        self.assertEqual(engine['environment']['--vision'], 'VISION')
        self.assertEqual(engine['environment']['--vision-device'], 'VISION_DEVICE',
            QWEN4 + ' lost its encoder device: the mapping is what lets a host that states a '
            'vision_gpu_id place the shared card for a Qwen4 profile, and once it exists the '
            'renderer turns the picture reader on regardless of the profile -- see '
            'test_the_qwen4_entry_maps_the_encoder_device_and_is_lent_the_shared_card')
        # The reasoning-stop receipt, which config.engine_reasoning_close_retry demands in order to
        # let a profile state the switch at all: it is tied to the image id, and what it vouches for is
        # the deployment adapter. So the hash it names is checked against the file the adapter is
        # built from, and a future edit of that file without a re-earned receipt fails here.
        self.assertEqual(engine['reasoning_close_retry']['image_id'], engine['image_id'])
        adapter = (ROOT / 'runtime' / 'overlay' / 'strata-vision-entrypoint.sh').read_bytes()
        self.assertEqual(hashlib.sha256(adapter).hexdigest(), QWEN4_ADAPTER_SHA256,
            'the deployment adapter changed; the reasoning_close_retry receipt of ' + QWEN4 +
            ' (and of the 0.2.27 entry and the two 0.2.24 entries) vouches for these bytes')
        self.assertIn(QWEN4_ADAPTER_SHA256, engine['reasoning_close_retry']['why'])
        # And the rollback, still pinned to its own image. The move keeps both ends registered
        # until the retention window closes, so the 0.2.27 entry is asserted here too: same
        # adapter bytes, different base, and deleting either entry has to pass through a test.
        rollback = ENGINES[QWEN4_ROLLBACK]
        self.assertEqual(rollback['tag'], 'local/strata:0.2.27-cuda13-runtime')
        self.assertEqual(rollback['revision'], '117c554a849ee34b46be7055de552d32fb1aa2b1')
        self.assertEqual(rollback['release'], 'v0.2.27')
        self.assertEqual(rollback['image_id'],
            'sha256:9173e4028e1bd7b0f20d1aebb990f1b3beefff87f7396d1b7e3e69bc999da62c')
        self.assertEqual(rollback['build_base_digest'],
            'sha256:4a887b3c4c39554aa92cea5318de58a15acd87a6743bdb59e5d4733d072ccf34')

    def test_a_new_lever_ships_with_its_measurement_and_its_instrument(self):
        # A configuration that states a hypothesis is a question the portal shows as an answer, and
        # the two levers this one added were exactly the kind that get selected on the prose. So each
        # carries the run that decided it, in the warning the portal renders, and the scripts that
        # produced it are in the repo: the route-skip verdict is unreadable without the comparator
        # that prints confidence intervals, and the conversation cache is invisible to the benchmark
        # altogether, because a benchmark never lets its own conversations go cold.
        for profile in sorted(n for n in SELECTED if interface_of(n) == 'environment'):
            # Derived from the engine interface rather than a list of names: a configuration added
            # tomorrow cannot opt out of carrying the measurement it was built on by not being in a
            # tuple somebody remembered to edit. The date and the percentage are looked for anywhere in
            # a warning, because this house writes a verdict as prose ("STRATA_HC_Q8=1 was measured on
            # 2026-10-14 and reverted: ...") and not as a header format.
            warnings = read(machine.HOME / (profile + '.json'))['catalog']['deployment_warnings']
            measured = [w for w in warnings
                        if re.search(r'(?:Measured|measured|tried) on 2026-\d\d-\d\d', w)
                        and re.search(r'[-+]?\d[\d.]*\s*%', w)]
            self.assertTrue(measured, profile + ' ships a lever with no dated measurement in its '
                'warnings: the portal renders this prose as the reason to select it')
        # The instruments themselves live in scripts/, which the runtime image does not copy -- the
        # candidate image this test also runs inside ships runtime, config and tests -- so their
        # presence is asserted where they are read, from a checkout, while the verdict above is
        # asserted everywhere because the catalog the portal renders is in the image.
        if (ROOT / 'scripts').is_dir():
            for script, evidence in (('strata_bench_compare.py', 'invisible'), ('strata_park_probe.py', 'restored')):
                path = ROOT / 'scripts' / script
                compile(path.read_text(), str(path), 'exec')
                self.assertIn(evidence, path.read_text())
    def test_the_overlay_layer_declares_the_identity_the_runtime_reads_back(self):
        # Strata's own Dockerfile labels only the NVIDIA base, so the image this house ships is the
        # only place the identity labels exist, and a rebuild of the house layer that forgets them
        # produces an image that runs perfectly and deploys not at all: the switch guard, the update
        # cutover, the migration check and the recovery path each read org.opencontainers.image.
        # revision out of `docker image inspect` and refuse it against the manifest. So the recipe is
        # pinned here, against the engine it has to produce, and not only in prose.
        overlay = (ROOT / 'runtime' / 'overlay' / 'Dockerfile').read_text()
        stage = overlay.split('FROM ${UPSTREAM}', 1)[1]
        for label in ('org.opencontainers.image.revision=${REVISION}',
                      'org.opencontainers.image.source=${REPOSITORY}',
                      'io.service-portal.trial=${TRIAL}'):
            self.assertIn('LABEL ' + label, overlay)
        # An ARG above FROM reaches only the FROM line, and BuildKit expands one the stage never
        # declared to the empty string -- labels that build, ship and read back blank.
        for name in ('REVISION', 'REPOSITORY', 'TRIAL'):
            self.assertIn('ARG ' + name, stage)
        self.assertIn('test -n "$REVISION"', stage)
        engine = ENGINES[read(machine.HOME / (SOLO + '.json'))['engine']]
        self.assertIn('--build-arg REVISION=' + engine['revision'], overlay)
        self.assertIn('--build-arg REPOSITORY=' + engine['repository'], overlay)

    # Closed 2026-10-17. flash-next-strata-solo used to answer to its host names through a hand edit
    # inside its own workspace's engine config (strata-unsloth-ud-iq4_xs.json) rather than through
    # source, and was exempt here only because declaring them would recreate the container that was
    # serving. The sampling change recreates that container anyway, so the names are declared now --
    # in both the configuration and its sampling variant, which is the same backend -- and the
    # exemption is gone. Nothing in the workspace has to survive for a backend to answer the names
    # the controller probes it by.

    def test_an_environment_engine_names_the_hosts_its_server_will_answer(self):
        """A Strata server refuses a request whose Host name it was never told to answer.

        DNS rebinding protection (serve/server.py: allowed_hosts_of, applied where the service is
        built) checks the Host header against the config's allowed_hosts plus $STRATA_ALLOWED_HOSTS,
        and the controller probes a backend by its container name on the router network. A workspace
        built from scratch has no config to put those names in, so the profile has to carry them.

        Selecting flash-next-strata-xl-160k on 2026-10-15 loaded 71.73 GiB of experts into RAM, came
        ready on :8080, and then failed the controller's readiness verification with

            refused a request for Host 'qwen38-daytime:8080' from 172.18.0.4: not a name this server
            answers to (add it to "allowed_hosts" in the config or STRATA_ALLOWED_HOSTS, ...)

        The transition recovered by itself. The model was never the problem: the profile could not
        have passed, and nothing in source said which names it needed. They are the container name and
        every alias the profile claims on the router, because those are exactly the names the
        controller and clients can reach it by. Equality, not containment, so an alias rename that
        leaves a stale name behind fails too.

        A profile whose names were carried by its workspace instead of by source is held to the same
        equality; that deviation was closed on 2026-10-17, and the check is what keeps it closed.
        """

        # Which configurations those are is a fact about the machine's own registry, and no longer a
        # number to keep in step with it: the environment-interface configurations are whatever this
        # tree's configurations run on an engine that takes its settings from the environment, which is
        # how the call-recovery, conversation-cache and rope rungs, the two-card arms, and the
        # configurations of the second machine all came to be in it. The greedy preset and the
        # route-tail skip left with their configurations on 2026-10-18, and their measurements are in
        # docs/deployment.md.
        environment = [name for name in SELECTABLE if interface_of(name) == 'environment']
        self.assertTrue(environment, 'no configuration in this tree runs on an engine configured by '
            'the environment, which is what this test is about')
        for name in environment:
            definition = read(machine.HOME / (name + '.json'))
            container = definition['container']
            reached = {definition['container_name'], *container['networks']['router']['aliases']}
            with self.subTest(profile=name):
                declared = {h.strip().lower() for h in container['environment']['STRATA_ALLOWED_HOSTS'].split(',')}
                self.assertEqual(declared, reached)


class ProvisioningWorkspaceTests(unittest.TestCase):
    """Two profiles may share an engine. They may not share a provisioning workspace.

    provisioning() reads the contract off the engine, so the ready marker must not name a quant: on
    2026-10-15 one Strata engine served two profiles with two quants, and listing one marker per
    quant is no fix either, because workspace_ready() requires every declared pattern to match, which
    would leave the first profile watching for a file the second one will never write. What makes a
    workspace-relative marker say what the literal one said is that no two provisioning profiles look
    at the same directory. If they ever do, whichever finishes first declares the other's half-built
    workspace ready, and the switch spends its readiness window on a machine that has not packed its
    model yet. The second quant that exposed this was retired the same day; the invariant and the
    broadened marker stay, because the next quant trial is exactly what they were written for -- and it
    arrived on 2026-10-20 as flash-next-strata-two-card-iq4-xs, which is why the declared set below has
    a workspace of its own in it rather than a fourth name on the resident's line: a trial that shares
    a workspace with the configuration it is being compared against cannot be re-provisioned without
    touching what is serving, which is the one thing a trial may not do.
    """


    def test_every_provisioning_profile_has_a_workspace_of_its_own(self):
        """One workspace may be watched by more than one profile, and only while they are provisioning
        the same pack.

        The invariant is about a pack: whichever of two profiles watching one directory finishes first
        writes the ready marker the other reads as its own. The two Strata configurations have shared a
        workspace since 2026-10-17 because they mount the same shards on the same engine and differ only
        in cache variables, so they build the same pack -- and giving the variant its own directory
        would buy a second copy of a tens-of-gigabytes pack, and an hour of nothing serving on the
        first switch, for a workspace that comes out identical. Sharing is therefore not a favour
        granted to names in a list: it is allowed exactly where the packs are the same, and every pair
        it produces is held to the one-variable rule in AVariantIsOneLineApartFromItsOriginal, which is
        what refuses the chain the moment two neighbours differ in anything but the variable between
        them -- a different quant or window in either one fails that check. A variant that stops
        sharing, because its pack moved or because it stopped existing, needs a directory of its own,
        and this check is what says so when it fails.
        """
        engines = read(ROOT / 'config/shared.json')['engines']
        seen = {}
        for name in DEFINITIONS:
            definition = profile_file(name)
            if not engines[definition['engine']].get('provisioning'):
                continue
            # The message is built with the same default as the check: a workspace of its own is the
            # normal case, and a guard that raises KeyError on it instead of passing would have hidden
            # this class of failure until the first profile that owned a directory (2026-10-20).
            seen.setdefault(definition['workspace']['path'], []).append(name)
        self.assertTrue(seen, 'no configuration in this tree provisions into a workspace')
        def pack(definition):
            return (definition['engine'], definition['workspace']['target'],
                [(artifact['path'], artifact['sha256']) for artifact in definition['artifacts']])
        for workspace, names in sorted(seen.items()):
            for name in names[1:]:
                with self.subTest(profile=name, workspace=workspace):
                    self.assertEqual(pack(profile_file(name)), pack(profile_file(names[0])),
                        '%s provisions into %s, which %s is provisioning a different pack in: a ready '
                        'marker read off the engine would let either one answer for the other'
                        % (name, workspace, names[0]))


class AVariantIsOneLineApartFromItsOriginal(unittest.TestCase):
    """A configuration that differs from another in one switch must differ in nothing else.

    `flash-next-strata-solo-thinking-recovery-cache` is offered so the operator can take the parked
    conversations -- and put them back -- at the portal, without an edit and a deploy, starting from
    `flash-next-strata-solo-thinking-recovery`. That is only honest while both launch the same backend:
    same image, same shards, same mounts, same GPUs, same window, same service IDs, same workspace --
    one variable apart. The moment they diverge, the shared provisioning workspace above
    stops being safe and this test stops the pair.

    The chain was four steps deep until 2026-10-18, and this check is a second reason retiring three of
    those steps released nothing they mounted: it is what proves a variant differs from its neighbour
    in the named variable and nowhere else, so a name going takes a switch with it and leaves the
    image, the shards and the workspace exactly where the sibling can still see them.

    The comparison is on the rendered bundle rather than on the two files, because the files also carry
    prose that is *supposed* to differ: what each configuration warns about is exactly the difference.
    """

    @classmethod
    def steps(cls):
        """Each configuration paired with the one its id extends, among those sharing its workspace.

        Two configurations provisioning into one directory are loading the pack that directory holds,
        so the only honest reason for both to exist is that they ask that pack to do something
        different -- which makes the pair a fact about a machine's own profiles and not a list in a
        test file. An operator moving along a chain changes one thing at a time, so every configuration
        is paired with the one whose id is its longest strict prefix and checked against it, rather
        than against the first one: the day a lever is measured and earns its own configuration, it is
        compared with what sits next to it and not with a description of it. A step may be carried by
        more than one variable where one of them is meaningless without another -- a parked
        conversation's slot count and minimum size say nothing about a cache that is off -- and then all
        of them come out together, because the question is unchanged: does anything else move? A rung
        that retires takes its pair with it and leaves nothing in this file pointing at its name.
        """
        engines = read(ROOT / 'config/shared.json')['engines']
        workspaces = {}
        for name in DEFINITIONS:
            definition = profile_file(name)
            workspace = definition.get('workspace')
            if not workspace or not engines[definition['engine']].get('provisioning'):
                continue
            workspaces.setdefault(workspace['path'], []).append(name)
        return sorted((name, max(other for other in names if name.startswith(other + '-')))
            for names in workspaces.values() for name in names
            if any(name.startswith(other + '-') for other in names))

    def rendered(self, name, variables):
        # host_for, not the baseline host: a configuration of the second machine cannot be rendered on
        # four cards, and this class asks what a configuration differs *in*, which presupposes it renders.
        bundle = render(ROOT / 'config', host_for(name), name)
        variables = (variables,) if isinstance(variables, str) else variables
        for variable in variables:
            bundle['compose']['services'][service_key(profile_file(name))]['environment'].pop(variable, None)
            bundle['manifest']['services'][0]['recommended_environment'].pop(variable, None)
        if 'CONTEXT' in variables:
            # A window step carries one number, and CONTEXT is where the launch receives it; the
            # same number then goes out through the published contract (catalog and manifest) and
            # into the display name and capability name that name it. A step that changes the
            # window must set that number aside wherever it lands, or the test measures the echo
            # and not the change -- and the echo is exactly what the step is allowed to move.
            for contract in [bundle['catalog'], *bundle['catalog']['models'],
                    *bundle['manifest']['services']]:
                for key in ('context_length', 'total_context_length', 'context_tokens', 'display_name'):
                    contract.pop(key, None)
                capability = contract.get('capability_profile')
                if capability is not None:
                    capability.pop('name', None)
        bundle.pop('config_sha256')
        # The identity, and the prose that names the difference, are the only other things allowed to
        # differ; both are set aside so a launch change cannot hide behind them.
        bundle['profile'] = bundle['catalog']['configuration']['id'] = 'variant'
        bundle['catalog'].pop('deployment_warnings')
        for model in bundle['catalog']['models']:
            model.pop('deployment_warnings')
        return bundle

    @staticmethod
    def launch(bundle, name):
        """The variables of the one service a rendered bundle starts."""
        return bundle['compose']['services'][service_key(profile_file(name))]['environment']

    def test_each_step_differs_in_one_variable_and_nowhere_else(self):
        engines = read(ROOT / 'config/shared.json')['engines']
        for name, previous in self.steps():
            with self.subTest(step=name):
                # The variables a rung is allowed to move are the levers the engine it boots has a flag
                # for, plus CONTEXT, which is how the window the launch runs with reaches that engine.
                # That is what "one variable" means when nobody writes the list down.
                engine = engines[profile_file(name)['engine']]
                levers = set(engine['environment'].values()) | {engine['context_environment']}
                own, before = self.rendered(name, ()), self.rendered(previous, ())
                variables, neighbour = self.launch(own, name), self.launch(before, previous)
                moved = sorted(key for key in set(variables) | set(neighbour)
                    if variables.get(key) != neighbour.get(key))
                self.assertTrue(moved, name + ' renders exactly the launch ' + previous + ' renders: two '
                    'configurations that load the same pack and say the same things about it are one '
                    'configuration written twice')
                self.assertFalse(set(moved) - levers, name + ' differs from ' + previous + ' in ' +
                    ', '.join(sorted(set(moved) - levers)) + ', which is nothing the engine it boots '
                    'offers a flag for')
                self.assertEqual(self.rendered(name, moved), self.rendered(previous, moved),
                    name + ' must render identically to ' + previous + ' once ' + ', '.join(moved) +
                    ' are taken back out; only those variables, the profile id and the warning that '
                    'names the difference may differ')

    def test_every_configuration_states_both_switches_rather_than_leaving_one_out(self):
        """`off` and not an omitted line: the workspace outlives the profile, and switching back has
        to take out of the run config a block another configuration wrote. Every configuration of
        this engine therefore states both switches, whichever way it wants them."""

        # Held to the shape of the question instead of to a row per name: every configuration of an
        # environment-configured engine states both switches, whichever way it wants them, and which
        # configurations those are is a fact about the machine's own registry. The two-card probe is a
        # different topology, and a topology is not an exemption from stating a switch the run config
        # will otherwise inherit from whoever booted into this workspace last -- nor is being a
        # different machine, whose workspace is a different disk.
        environment = [name for name in SELECTABLE if interface_of(name) == 'environment']
        self.assertTrue(environment, 'no configuration in this tree runs on an engine configured by '
            'the environment, which is what this test is about')
        for name in environment:
            with self.subTest(profile=name):
                arguments = profile_file(name)['arguments']
                rendered = self.launch(self.rendered(name, '-'), name)
                for flag, variable in (('--sampling', 'SAMPLING'),
                        ('--tool-call-recovery', 'TOOL_CALL_RECOVERY')):
                    self.assertIn(flag, arguments, name + ' leaves ' + flag + ' unsaid, which is leaving '
                        'the answer to whatever the last configuration to boot into this workspace wrote '
                        'into its run config')
                    self.assertNotIn(rendered.get(variable), (None, ''),
                        name + ' states ' + flag + ' and the launch it renders does not carry it')

    def test_every_configuration_states_the_cache_and_the_table_it_wants(self):
        """The same rule one switch on: a parked conversation and a PLE table are written into the run
        config the engine reads from its own workspace, so a configuration that leaves them unsaid
        inherits whatever the last one that started left behind. The budget and the table are stated by
        every configuration of an engine that reads them from its run config, and the two refinements
        appear only where a budget makes them mean something.

        `off` means different things at three shards and at two, and this row is where that is held
        apart. At three shards (this machine's UD-IQ4_XS pack) upstream's setup names no table and
        the engine reads shard 2's table by itself, so `off` is that boot restated. Every pack on the
        second machine is two shards, where setup.py names the table itself — its own `len(shards) <= 2`
        branch, whose comment calls the explicit flag the measured setup — so `off` there is not a no-op:
        it takes out a table every boot of that machine has run with. The second machine therefore names
        its shard, and has since 2026-10-27, which is the day its tag was found to be running upstream's
        entry point and nothing this file stated about a table had ever been read."""
        def pack_table(model):
            """The expert table a pack carries: its own last shard, named out of its own --model line."""
            stem, shards = re.match(r'^(.*)-\d{5}-of-(\d{5})\.gguf$', model).groups()
            return stem + '-' + shards + '-of-' + shards + '.gguf'

        # Which table a configuration names is not a row kept per name. A pack states its own expert
        # table by its last shard, so a profile's `--ple-gguf` line is either `off` or that file, and a
        # table taken from another quant is a mistake read off the file rather than one compared with a
        # table of names. What the choice may not do is vary between configurations that boot on one
        # engine: the entry point writes one run config per workspace, and `off` beside a pack of two
        # shards is not a no-op there -- setup.py's own `len(shards) <= 2` branch names the table for
        # that pack, so a configuration stating `off` takes out a table the other boots of that engine
        # run with.
        environment = [name for name in SELECTABLE if interface_of(name) == 'environment']
        self.assertTrue(environment, 'no configuration in this tree runs on an engine configured by '
            'the environment, which is what this test is about')
        for name in environment:
            with self.subTest(profile=name):
                definition = profile_file(name)
                arguments = definition['arguments']
                model, table = arguments['--model'], arguments['--ple-gguf']
                budget = arguments['--conversation-cache-mib']
                self.assertTrue(budget == 'off' or (budget.isdigit() and int(budget) > 0),
                    name + ' states a conversation cache that is neither off nor a number of MiB')
                self.assertTrue(table == 'off' or table == pack_table(model), name + ' names ' + table +
                    ' as its expert table, which is neither off nor the last shard of the pack its own '
                    '--model line mounts')
        for engine in sorted({profile_file(name)['engine'] for name in environment}):
            same = sorted(name for name in environment if profile_file(name)['engine'] == engine)
            named = sorted(name for name in same if profile_file(name)['arguments']['--ple-gguf'] != 'off')
            with self.subTest(engine=engine):
                self.assertTrue(len(named) in (0, len(same)), ', '.join(sorted(set(same) - set(named))) +
                    ' of the configurations that boot on ' + engine + ' states no expert table while ' +
                    ', '.join(named) + ' names one: one engine writes one run config per workspace, and '
                    'switching a table off takes it out of the boots its siblings run with')
                # A floor is not optional next to a budget: it is the ceiling that stops a park
                # displacing the page-locked expert complement this box measures at 32.93 GiB. Beside
                # `off` it is nothing to bound, and it is still stated: what the entry point writes
                # sits in the workspace until a configuration says otherwise, so a configuration that
                # switched the cache back on has to find a floor here that means something on *its*
                # machine -- on the second one, 12,288 MiB of the 14.7 GiB it leaves free is what
                # stops a parked conversation bidding against the page-locked arena.
                self.assertIn('--conversation-cache-min-free-mib', definition['argument_order'])
                positive = str(arguments['--conversation-cache-min-free-mib'])
                self.assertTrue(positive.isdigit() and int(positive) > 0)
                for refinement in ('--conversation-cache-slots', '--conversation-cache-min-tokens'):
                    if budget == 'off':
                        self.assertNotIn(refinement, arguments,
                            name + ' refines a conversation cache it has switched off')
                    else:
                        self.assertIn(refinement, arguments)

    def test_the_two_card_probe_carries_the_resident_tuning_and_moves_only_its_cards(self):
        """What "all the fine tuning is carried over" means as a check and not as a sentence.

        The two-card probe answers one question -- what do two of the four cards cost -- and the answer
        is readable only if every other decision the configuration in service makes is the same
        decision in this one: the greediness the sampling preset sets, the parked conversations and
        their floor, the recovery switch, the speculation, the KV placement, the window, the pack, the
        fitted direction. So the two launches are compared with the card difference taken out, on the
        host that has the shared encoder, and anything else that moves is refused.

        It is the mirror image of the STEPS check above. That one allows one variable between two
        configurations of one topology; this one allows a topology and nothing else, which is also why
        the variables it takes out are named as a set rather than discovered from the diff: a tuning
        flag that drifted into the card column would otherwise stop being a difference by being
        reclassified.
        """
        # The comparison is against the configuration in service, not against its sibling one step
        # up the chain: a trial is measured against what is running, and what is running is the
        # conversation cache.
        probe, resident = ('flash-next-strata-two-card-iq4-xs',
            'flash-next-strata-solo-thinking-recovery-cache')
        host = vision_host()
        p, r = render(ROOT / 'config', host, probe), render(ROOT / 'config', host, resident)
        pc, rc = p['compose']['services'][STRATA_SOLO], r['compose']['services'][STRATA_SOLO]
        # The card column, and the five settings the probe declares in source that the configuration
        # in service still carries as hand edits inside its workspace (overlay facts 9-11, and the
        # budget the pair shares with the abliterated model).
        cards = ('CUDA_VISIBLE_DEVICES', 'GPUS', 'VISION_DEVICE')
        declared = ('RESIDENT_BUDGET_GIB', 'VRAM_RESERVE_MIB', 'CONTROL_VECTOR',
                    'CONTROL_VECTOR_LAYERS', 'STRATA_LOG')
        # And the two memory numbers are the tuned ones rather than a fresh guess, because they were
        # re-invented once already: 512 MiB reserved and a 32 GiB resident budget, both derived from the
        # cards' VRAM, and the pair then reported '172 MiB of VRAM free with everything loaded' and
        # 'CUDA1: 69 MiB of VRAM free', asked for --vram-reserve-mib 852 and --vram-reserve-later-mib
        # 1211, streamed 26.6 GB of experts from storage across 41,262 major faults, and died in
        # 'ggml-cuda (strata mmq): out of memory: cudaMalloc' on its first real request. A reserve is
        # what prefill staging and window capture live in, and the resident budget is a ceiling on *RAM*
        # that a smaller card set needs more of, not less: neither is a fraction of a card's VRAM.
        self.assertEqual(pc['environment']['VRAM_RESERVE_MIB'], '2048')
        self.assertEqual(pc['environment']['RESIDENT_BUDGET_GIB'], '55')
        self.assertEqual({k: v for k, v in pc['environment'].items() if k not in cards + declared},
            {k: v for k, v in rc['environment'].items() if k not in cards},
            probe + ' differs from the configuration in service in its cards and in the five settings '
            'it brings out of the workspace; a sixth difference is a tuning decision nobody agreed to '
            'change')
        # What the probe adds to the container is one read-only weight: the control vector, staged
        # outside the workspace so the controller verifies it before a switch drains anything.
        vector = [v for v in pc['volumes'] if str(v['target']).endswith('refusal-direction-r.gguf')]
        self.assertEqual(len(vector), 1)
        self.assertTrue(vector[0]['read_only'])
        # Everything else it mounts is the resident's own pack, and its /data is the one directory it
        # owns alone: a trial that shares a provisioning workspace with the configuration it is being
        # measured against cannot be re-provisioned without touching what is serving.
        weights = lambda volumes: [v for v in volumes if v['target'] != '/data']
        self.assertEqual(weights([v for v in pc['volumes'] if v is not vector[0]]), weights(rc['volumes']))
        home = lambda service: [v for v in service['volumes'] if v['target'] == '/data'][0]
        self.assertFalse(home(pc)['read_only'])
        self.assertTrue(home(pc)['source'].endswith('strata-pair-iq4xs/data'))
        self.assertNotEqual(home(pc)['source'], home(rc)['source'])
        # The published contract moves only where the cards are named. quantization, revision, the
        # capability profile and the window are the resident's own words, reused verbatim: two
        # configurations of one model that disagree about what the model is would make the portal
        # describe a different model every time the cards were moved.
        stated = ('aliases', 'configuration', 'cuda_visible_devices', 'deployment_warnings',
            'display_name', 'exclusive', 'gpu_names', 'gpu_uuids', 'models', 'text_gpu_uuids',
            'vision_device', 'vision_gpu_shared')
        self.assertEqual({k: v for k, v in p['catalog'].items() if k not in stated},
            {k: v for k, v in r['catalog'].items() if k not in stated})
        self.assertEqual(p['catalog']['models'][0]['quantization'],
            r['catalog']['models'][0]['quantization'])
        # The two session lengths the trial runs at, read off the published contract and not from a
        # launch flag: 262,144 for the model `daytime` answers with, and the abliterated model's own
        # 98,304 for `nighttime`. A configuration that names both publishes both entries, which is
        # what makes the second number visible here at all -- a configuration that names one model
        # cannot show it, because there the same backend answers `nighttime` at its own width.
        self.assertEqual(p['catalog']['models'][0]['context_length'], 262144)
        self.assertEqual(r['catalog']['models'][0]['context_length'], 262144)
        self.assertEqual([m['context_length'] for m in p['catalog']['models']
                          if 'nighttime' in m['aliases']], [98304])
        # And the four cards are still exactly two + two + the encoder, shared with nothing: the
        # night-side model this configuration names beside its own is the launch the 27B pair loads,
        # byte for byte, which is the claim the shared-vision placement was built to allow.
        night = render(ROOT / 'config', host, 'qwen27b-q8-pair')['compose']['services'][EVERYDAY]
        self.assertEqual(p['compose']['services'][EVERYDAY], night)
        self.assertEqual(p['catalog']['text_gpu_uuids'], host['gpu_ids']['daytime'])
        self.assertEqual(p['manifest']['services'][0]['parallel_slots'], 1)
        self.assertNotIn('exclusive', read(machine.HOME / (probe + '.json')))

    def test_the_two_card_quant_arm_is_the_probe_with_its_pack_swapped(self):
        """The 3-bit arm of the trial is one artifact set deep from the two-card probe.

        `flash-next-strata-two-card-iq3-s` exists to answer a question about a quantization, so the only
        thing allowed to differ between it and `flash-next-strata-two-card-iq4-xs` is the pack: two
        GSQ-RCO shards for the three UD-IQ4_XS ones, the quant and family the engine is told, and the
        model id and workspace that follow from a different pack. Everything the first arm was built to
        hold still -- the cards, the reserve, the resident budget, the window, the sampling preset, the
        parked conversations, the recovery switch, the speculation, the control vector, the night-side
        resident -- has to be held by this one too, or the two arms measure different things and neither
        answers the question. This is what makes "we only changed the quant" a fact and not an intention.
        """
        host = vision_host()
        iq4 = render(ROOT / 'config', host, 'flash-next-strata-two-card-iq4-xs')
        iq3 = render(ROOT / 'config', host, 'flash-next-strata-two-card-iq3-s')
        a, b = iq4['compose']['services'][STRATA_SOLO], iq3['compose']['services'][STRATA_PAIR]
        # What a pack is, as far as the launch is concerned: which quantization and family the engine is
        # told -- and note that the profile's own --model path never reaches the engine at all, because
        # the environment interface carries the quant name and GGUF_DIR and the engine assembles the
        # filenames from its family table.
        self.assertEqual((b['environment']['MODEL'], b['environment']['FAMILY']), ('IQ3_S', 'qwen'))
        self.assertEqual((a['environment']['MODEL'], a['environment']['FAMILY']), ('UD-IQ4_XS', 'unsloth'))
        pack = ('MODEL', 'FAMILY')
        self.assertEqual({k: v for k, v in b['environment'].items() if k not in pack},
            {k: v for k, v in a['environment'].items() if k not in pack},
            'the 3-bit arm differs from the 4-bit arm in the pack it names; anything else in the '
            'environment is a tuning decision the two arms no longer share')
        weights = lambda service: sorted(v['target'] for v in service['volumes'] if v['target'] != '/data')
        self.assertEqual([v for v in weights(b) if 'IQ3_S' not in v],
            [v for v in weights(a) if 'UD-IQ4_XS' not in v],
            'the encoder projector and the control vector are mounted by both arms: the shards are the swap')
        self.assertEqual([v['read_only'] for v in b['volumes'] if v['target'] != '/data'],
            [True] * (len(b['volumes']) - 1))
        home = lambda service: [v for v in service['volumes'] if v['target'] == '/data'][0]
        self.assertTrue(home(b)['source'].endswith('strata-pair-iq3s/data'))
        self.assertNotEqual(home(b)['source'], home(a)['source'])
        # The published contract: what the model *is* moves with the pack, and what it *can do* does not.
        named = ('configuration', 'default_model', 'deployment_warnings', 'display_name', 'model',
            'model_path', 'models', 'quantization', 'revision', 'capability_profile')
        # The last of those is worth naming twice over: model_path is the primary shard's host path, so
        # a pack change moves it, and it is also the one place the profile's own --model value surfaces
        # in the contract at all.
        self.assertEqual({k: v for k, v in iq3['catalog'].items() if k not in named},
            {k: v for k, v in iq4['catalog'].items() if k not in named})
        m4, m3 = iq4['catalog']['models'][0], iq3['catalog']['models'][0]
        self.assertNotEqual(m4['quantization'], m3['quantization'])
        self.assertEqual(m3['model'], 'qwen3.8-flash-next-iq3_s')
        for key in ('context_length', 'total_context_length', 'input_modalities', 'mtp'):
            self.assertEqual(m3[key], m4[key], key)
        self.assertEqual(m3['capability_profile']['name'], 'qwen3.8-flash-next-iq3-s-strata-256k')
        self.assertEqual(m3['capability_profile']['speculative'], m4['capability_profile']['speculative'])
        # And the night side is the same launch in both arms, so the two configurations differ to an
        # operator by the pack they run and to the router by nothing else.
        self.assertEqual(iq3['compose']['services'][EVERYDAY], iq4['compose']['services'][EVERYDAY])
        self.assertEqual([m['context_length'] for m in iq3['catalog']['models']
                          if 'nighttime' in m['aliases']], [98304])
        self.assertEqual(iq3['catalog']['text_gpu_uuids'], host['gpu_ids']['daytime'])

    def test_a_value_outside_the_two_words_refuses_before_anything_renders(self):
        # The entry point writes a JSON boolean and the engine starts on nothing else, so the words
        # are closed in source: a profile that invents a third one is refused here, with no drain.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            path = home / 'flash-next-strata-solo-thinking-recovery.json'
            definition = read(path)
            for stated in ('maybe', 'true', '1'):
                with self.subTest(value=stated):
                    definition['arguments']['--tool-call-recovery'] = stated
                    path.write_text(json.dumps(definition))
                    with self.assertRaisesRegex(RuntimeError,
                            '--tool-call-recovery states ' + stated):
                        render(config, host, 'flash-next-strata-solo-thinking-recovery')

    def test_a_cache_or_table_that_cannot_be_honoured_refuses_before_anything_renders(self):
        """Values on this switch are refused for the shape of the thing they buy, not for spelling.

        A budget of `8GiB` is a value the entry point could not write and the engine could not read; a
        budget with no floor is a cache that will outbid the page-locked expert complement for RAM on
        the same machine that serves; a slot count beside an off cache is a statement about nothing; a
        table nothing mounts is a boot that either does not happen or happens with one layer's n-gram
        table quietly absent. All four are refused here, before a drain is spent, because this engine's
        exclusive model is the only thing serving and a refused boot is nothing serving.
        """
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            name = 'flash-next-strata-solo-thinking-recovery-cache'
            path = home / (name + '.json')
            original = read(path)
            for argument, stated, refuses in (
                    ('--conversation-cache-mib', '8GiB', '--conversation-cache-mib states 8GiB'),
                    ('--conversation-cache-mib', '0', '--conversation-cache-mib states 0'),
                    ('--conversation-cache-mib', '-1', '--conversation-cache-mib states -1'),
                    ('--conversation-cache-slots', '0', '--conversation-cache-slots states 0'),
                    ('--conversation-cache-min-tokens', 'half', 'min-tokens states half'),
                    ('--ple-gguf', '/weights/never-arrived.gguf',
                     '--ple-gguf states /weights/never-arrived.gguf')):
                with self.subTest(argument=argument, value=stated):
                    definition = json.loads(json.dumps(original))
                    definition['arguments'][argument] = stated
                    path.write_text(json.dumps(definition))
                    with self.assertRaisesRegex(RuntimeError, refuses.replace('-', r'[-]')):
                        render(config, host, name)
            # The floor is required by a number and forbidden by nothing: take it out of the
            # configuration that turns the cache on and the budget is an unbounded one.
            definition = json.loads(json.dumps(original))
            del definition['arguments']['--conversation-cache-min-free-mib']
            definition['argument_order'].remove('--conversation-cache-min-free-mib')
            path.write_text(json.dumps(definition))
            with self.assertRaisesRegex(RuntimeError,
                    'states a budget and no [-][-]conversation-cache-min-free-mib'):
                render(config, host, name)
            # And a refinement is refused on a configuration that has switched the whole thing off,
            # which is where an inherited number would otherwise go unnoticed.
            off = home / (RECOVERY + '.json')
            definition = read(off)
            definition['arguments']['--conversation-cache-slots'] = '4'
            definition['argument_order'].insert(
                definition['argument_order'].index('--conversation-cache-mib') + 1,
                '--conversation-cache-slots')
            off.write_text(json.dumps(definition))
            with self.assertRaisesRegex(RuntimeError,
                    r'refines a conversation cache this configuration has switched off'):
                render(config, host, 'flash-next-strata-solo-thinking-recovery')

    def test_a_ring_the_engine_cannot_read_refuses_before_anything_renders(self):
        """The rope statements are refused the way every entry-point fact is: at render, because an
        exclusive model started on a ring the engine refuses is nothing serving on a drain already
        spent. A ring word the engine has never heard; a ring with no scale; a scale that is not a
        positive number; yarn with no trained window named; a yarn window that does not exceed the
        trained one it stretches (the engine refuses the pair); and numbers stated beside `off`,
        where every rope line is being taken back out."""

        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            name, original, path = a_rope_ring(home)
            for argument, stated, refuses in (
                    ('--rope-scaling', 'ntk', 'rope-scaling states ntk'),
                    ('--rope-scaling', '2.0', 'rope-scaling states 2.0'),
                    ('--rope-scale', 'two', 'no positive [-][-]rope-scale'),
                    ('--rope-scale', '0', 'no positive [-][-]rope-scale'),
                    ('--rope-scale', '2.0.1', 'no positive [-][-]rope-scale'),
                    ('--yarn-orig-ctx', 'half', 'no positive [-][-]yarn-orig-ctx'),
                    # The ring this configuration was written onto is half the ceiling, so the value
                    # that stops stretching is the ceiling itself -- stated from the constant so the
                    # next widening moves this case with it instead of quietly becoming admissible.
                    ('--yarn-orig-ctx', str(ROUTER_CONTEXT_LIMIT), 'does not stretch')):
                with self.subTest(argument=argument, value=stated):
                    definition = json.loads(json.dumps(original))
                    definition['arguments'][argument] = stated
                    path.write_text(json.dumps(definition))
                    with self.assertRaisesRegex(RuntimeError, refuses):
                        render(config, host, name)
            for gone in ('--rope-scale', '--yarn-orig-ctx'):
                definition = json.loads(json.dumps(original))
                del definition['arguments'][gone]
                definition['argument_order'].remove(gone)
                path.write_text(json.dumps(definition))
                with self.subTest(missing=gone):
                    with self.assertRaisesRegex(RuntimeError, '[-][-]' + gone[2:]):
                        render(config, host, name)
            # A number beside `off` is a statement about a ring that is being taken back out.
            definition = json.loads(json.dumps(original))
            definition['arguments']['--rope-scaling'] = 'off'
            path.write_text(json.dumps(definition))
            with self.assertRaisesRegex(RuntimeError,
                    'refines a rope scaling this configuration has switched to off'):
                render(config, host, name)


class ServiceIdentityTests(unittest.TestCase):
    """What a client has to send to reach a backend, and what may never answer it."""

    def test_every_profile_publishes_a_service_id_a_contract_client_can_send(self):
        # LLM Router derives the client-facing ID from these aliases and falls back to the canonical
        # model id when it finds none (llm-router `src/capabilities.js`: `service: aliases.find(...)
        # ?? entry.id`), and its client contract forbids a client from sending, configuring or
        # comparing canonical ids. An entry with no service alias is therefore running, selected, and
        # impossible to ask for — a host whose only lever moves nothing, which is the failure AGENTS.md
        # forbids in a drain, reached here through model identity instead. It is not theoretical: the
        # trial published `aliases: []` from 2026-10-11 until it was given its own alias on 2026-10-13,
        # and the primary client on this machine had no model at all to use while it was selected.
        for name in SELECTED:
            catalog = render(ROOT / 'config', host_for(name), name)['catalog']
            with self.subTest(profile=name):
                # Publication merges the default's entry over the document root, so a client that reads
                # the root has to be told the same service ID as the entry it describes.
                self.assertEqual(catalog['aliases'], catalog['models'][0]['aliases'])
            for entry in catalog['models']:
                with self.subTest(profile=name, model=entry['model']):
                    service = [alias for alias in entry['aliases']
                        if isinstance(alias, str) and alias.strip() and alias != COMPATIBILITY_ALIAS]
                    # The compatibility alias is the legacy Ollama surface. An entry carrying only it
                    # still has nothing a contract client may send.
                    self.assertTrue(service, 'Profile ' + name +
                        ' publishes a catalog no client following the router contract can address')
                    # No two models answer to the same service ID, whichever configuration is
                    # selected: `daytime` is only ever one model's, `nighttime` only ever one thing,
                    # in exactly one direction.
                    for other in catalog['models']:
                        if other is entry:
                            continue
                        self.assertTrue(set(service).isdisjoint(
                            [alias for alias in other['aliases'] if alias != COMPATIBILITY_ALIAS]),
                            'Service ID shared between ' + entry['model'] + ' and ' + other['model'])

    def test_every_service_id_is_answered_or_declared_offline(self):
        """A service ID is answered here or says so; it is never quietly missing.

        A client that has `nighttime` configured cannot discover that this configuration stopped
        loading the model that used to answer it — its request just fails, forever, with nothing
        telling it why. So for every configuration each ID a client may send is asserted to be either
        published by a model that is loaded or listed in `offline_services` with a reason a status
        page can show. Nothing was offline in any configuration for a long time: the configuration that
        loads one model answers `nighttime` from that model, which is the whole reason it is a
        configuration and not an experiment. The arm of the Q8 pair is the experiment — an ID only it
        publishes, so offline for every other row of this machine while it is offered, and offered by
        nobody after it is retired — which makes the rule worth stating now that the fixture has a case
        for it.
        """
        for name in SELECTED:
            definition = read(machine.HOME / (name + '.json'))
            catalog = render(ROOT / 'config', host_for(name), name)['catalog']
            published = {alias for model in catalog['models'] for alias in model['aliases']}
            offline = {alias for service in catalog['offline_services'] for alias in service['aliases']}
            with self.subTest(profile=name):
                # These IDs are one machine's namespace. A configuration built for a second
                # machine answers its own name -- which is what lets two machines reach one router
                # without either relaunching -- so it is held to publishing something a client can
                # send, which ServiceIdentityTests does, and not to publishing `daytime`, a name this
                # house has given the first machine until the federation decides who owns what.
                if ROSALINA not in definition['hosts']:
                    self.assertTrue(published - {COMPATIBILITY_ALIAS},
                        'Configuration ' + name + ' publishes no service ID of its own')
                    continue
                for service_id in CLIENT_SERVICES:
                    self.assertIn(service_id, published | offline,
                        'Configuration ' + name + ' neither answers ' + service_id +
                        ' nor declares it offline: a client holding that name fails with no reason')
                self.assertEqual(published & offline, set(),
                    'Configuration ' + name + ' answers ' + str(published & offline) + ' and also '
                    'declares it offline')
                # An ID this machine declares offline is one some other configuration of this machine
                # answers, and here that is exactly one ID: the arm's. Anything else in this set is a name
                # this machine offers from nowhere, which is the quietly-missing failure this test exists
                # for -- and the household used to be able to assert `offline == set()` precisely because
                # it ran no experiments, every configuration loading the night resident rather than leaving
                # its ID to another row.
                self.assertEqual(offline - published, set() if name == ARM else {ARM_SERVICE},
                    'Configuration ' + name + ' declares ' + str(offline - published) + ' offline; this '
                    'machine offers ' + ARM_SERVICE + ' from ' + ARM + ' alone, and answers everything '
                    'else from the configuration it is running')

    def test_a_retired_service_id_is_answered_by_nothing(self):
        """`trial` addressed the Strata engine while it was an experiment and nobody's default.

        Promoting that engine to a resident gave it the resident IDs and took `trial` away, so a
        client still sending it is refused. Refusing is right — the alternative is some other model
        answering a name that meant something specific — but it is only honest because no *other*
        model picked the name up either, which is what this pins for every configuration.
        """
        for name in SELECTED:
            with self.subTest(profile=name):
                catalog = render(ROOT / 'config', host_for(name), name)['catalog']
                self.assertNotIn('trial', {alias for model in catalog['models'] for alias in model['aliases']})


class ContainerContractTests(unittest.TestCase):
    """How a backend runs here is set by the house, so a merge must not be able to lose it."""

    def test_partial_blocks_merge_instead_of_replacing_them(self):
        base = {'restart': 'unless-stopped', 'ulimits': {'core': 0},
            'healthcheck': {'interval': '15s', 'retries': 4}, 'tmpfs': ['/tmp'],
            'logging': {'driver': 'json-file', 'options': {'max-size': '25m'}}}
        merged = merge_settings(base, {'ulimits': {'memlock': -1},
            'healthcheck': {'start_period': '3600s'}, 'tmpfs': ['/run']})
        self.assertEqual(merged['ulimits'], {'core': 0, 'memlock': -1})
        self.assertEqual(merged['healthcheck'], {'interval': '15s', 'retries': 4, 'start_period': '3600s'})
        # A list is the override's own statement, never appended to what it inherits.
        self.assertEqual(merged['tmpfs'], ['/run'])
        self.assertEqual(merged['restart'], 'unless-stopped')
        self.assertEqual(base['ulimits'], {'core': 0}, 'merge must not mutate what it inherited from')

    def test_every_service_carries_the_house_container_settings(self):
        for name in SELECTED:
            for service, cfg in render(ROOT / 'config', host_for(name), name)['compose']['services'].items():
                for key in CONTAINER_CONTRACT:
                    with self.subTest(profile=name, service=service, setting=key):
                        self.assertIsNotNone(cfg.get(key))


class ConfigurationNamingTests(unittest.TestCase):
    """What a configuration is called, and what happens to a name that stops meaning one."""

    def test_a_renamed_configuration_renders_its_new_name_exactly(self):
        # A rename is a naming change, not a redeploy: a Compose service is keyed by the model it
        # loads and the canonical model id is that model's alias, so the old name has to produce
        # byte-identical backends. If this ever differs, a host that renames while running would be
        # drained for a backend that is not the one it already has.
        self.assertEqual(set(RENAMED.values()) & set(RENAMED), set(),
            'a rename must land on a current id, never on another alias')
        for old, new in RENAMED.items():
            with self.subTest(profile=old):
                self.assertIn(new, SELECTED)
                self.assertEqual(resolve_profile(old, machine.CONFIG, BASELINE['host']), new)
                self.assertEqual(render(ROOT / 'config', host_for(new), old),
                    render(ROOT / 'config', host_for(new), new))

    def test_a_retired_configuration_refuses_and_names_the_current_ones(self):
        # A retired id is not an alias: its backends are described nowhere, so launching one from
        # memory is the drift this house refuses. It says what to use instead, because the operator
        # reading the refusal is the only lever left.
        for old, replacement in RETIRED.items():
            with self.subTest(profile=old):
                self.assertNotIn(old, SELECTED)
                self.assertNotIn(old, RENAMED)
                self.assertIn(replacement, SELECTED)
                message = unknown_profile(old, machine.CONFIG, BASELINE['host'])
                self.assertIn(old, message)
                self.assertIn(replacement, message)
                for name in SELECTED:
                    self.assertIn(name, message)
        # The default is what a fresh host starts on, so it has to be a configuration and not a name
        # that only resolves by the grace of a transitional table.
        self.assertIn(STARTS_ON, SELECTED)
        self.assertNotIn(STARTS_ON, RENAMED)
        self.assertIn('never-existed', unknown_profile('never-existed', machine.CONFIG, BASELINE['host']))

    def test_every_retired_and_renamed_name_says_what_to_use_instead(self):
        # A retired configuration has no backends left to launch, so it refuses -- and the refusal is
        # the whole service it still performs, because the operator holding it needs the name of the
        # thing to select instead. A renamed one resolves quietly, for the opposite reason: the same
        # backends are still there. Both tables therefore have to point at something selectable, and
        # a name cannot be in both, which is how the 2026-10-18 consolidation of the Strata chain from
        # five configurations to two is kept honest: three retired ids and their old pre-rename id all
        # say `flash-next-strata-solo-thinking-recovery`, and none of them resolves by accident.
        for table in (RETIRED, RENAMED):
            for retired, replacement in table.items():
                with self.subTest(name=retired):
                    self.assertIn(replacement, SELECTED,
                        retired + ' points at ' + replacement + ', which is not selectable')
                    self.assertEqual(resolve_profile(retired, machine.CONFIG, BASELINE['host'])
                        if table is RENAMED else retired,
                        retired if table is RETIRED else replacement)
        self.assertFalse(set(RETIRED) & set(RENAMED),
            'a name cannot both refuse and resolve')
        self.assertEqual(STARTS_ON, SELECTED[0] if STARTS_ON in RENAMED
            else STARTS_ON)

    def test_every_engine_is_used_and_nothing_is_configured_by_an_absent_one(self):
        # A profile naming an engine that is not registered fails at render, and an engine nothing
        # references is an image kept alive by a config file. The one exception is the engine held for
        # a live rollback, named here so that retiring it is a decision and not an oversight.
        engines = read(ROOT / 'config/shared.json')['engines']
        # The 0.1.43 image, until the 0.1.44.1 candidate is decided; and the text-only image of
        # 0.1.44.1, until the encoder that joined the image on 2026-10-16 has earned its place.
        # Release candidates are staged before private machine profiles move; the
        # controller-only publication must preserve the existing inference launch.
        # The 0.2.24 entries (2026-12-04) are staged the same way: the fixtures keep the 0.2.8
        # engines until a machine's own record moves to the new line, and the 0.2.8 entries are
        # the rollback target of that move, so all four stay registered and unreferenced here.
        # strata-q4-e654c31512de is unreferenced for the same reason its predecessor was, and the
        # reasons stay apart: nothing here can reference it, because no model in this tree is a
        # Qwen4 GGUF. Its profiles are staged on the machine that measured it, and it renders
        # against this table the moment that machine's record carries the body. Until then the
        # entry is an offer and not a launch, which is what this test is for -- so it is named.
        # And strata-q4-117c554a849e is named for the reason the 0.1.43 entry is named: it is the
        # rollback target of the 2026-12-07 move to 0.2.28, retained until the retention window
        # closes, so retiring either one is a decision rather than an oversight.
        # betelgeuse-v0.10.1 is named for the reason strata-q4-e654c31512de is named: nothing in
        # this tree can reference it, because no model in this tree is a Muse Glimmer GGUF and no
        # fixture machine owns the RTX 3080 Ti that serves it. Its profile is staged on the machine
        # that measured it, and it renders against this table the moment that machine's record
        # carries the body. Until then the entry is an offer and not a launch.
        # llama-cpp-nemochonk-e922afc6eaaf is named for the reason betelgeuse-v0.10.1 is named:
        # nothing in this tree can reference it, because no model in this tree is a NemoChonk
        # GGUF and no fixture configuration names the engine. Its profile is staged on the
        # machine that measured it -- the five-card pool plus the shared 3060 Ti vision card --
        # and it renders against this table the moment that machine's record carries the body.
        # Until then the entry is an offer and not a launch.
        # The two Basalt-Ada pins are likewise staged on Daisy: the old text-only image is the
        # rollback pin, and the dynamic-vision image is the candidate its private profile will use.
        # No fixture body owns the Basalt .basalt pack, so both are named offers rather than launches.
        rollback = {'strata-7695859aa13a', 'strata-296b59d2f73c',
                    'strata-vision-870aedd9e1eb', 'strata-sm75-870aedd9e1eb',
                    'strata-vision-70ac2f24647c', 'strata-sm75-70ac2f24647c',
                    QWEN4, QWEN4_ROLLBACK, 'betelgeuse-v0.10.1',
                    'llama-cpp-nemochonk-e922afc6eaaf',
                    'basalt-ada-0.12.0-ada.2', 'basalt-ada-0.12.0-ada.2-dynamic-vision'}
        used = set()
        for name in DEFINITIONS:
            definition = read(machine.HOME / (name + '.json'))
            self.assertIn(definition['engine'], engines, name + ' names an engine that is not registered')
            used.add(definition['engine'])
        self.assertEqual(set(engines) - used, rollback,
            'unreferenced engine: ' + str(set(engines) - used - rollback))


    def test_a_model_is_called_by_its_model_and_its_session_length(self):
        # One naming rule for every surface, because a person meets the name in the page, in a
        # router's model list and in a terminal, and asks the same question each time: which window.
        for name in DEFINITIONS:
            with self.subTest(profile=name):
                definition = read(machine.HOME / (name + '.json'))
                self.assertEqual(default_name(definition),
                    definition['display_name'] + ' (' + str(definition['context_tokens'] // 1024) + 'K)')
                self.assertEqual(display_name(definition, {}), default_name(definition))
                # And a name hangs on the id a client routes on, never on the file that launches it:
                # the same model in two configurations is one thing to name.
                self.assertEqual(model_id(definition), definition['arguments']['--alias'])

    def test_the_default_name_names_the_machine_the_model_and_the_session_size(self):
        # A household with more than one machine needs the name to say which machine, because two boxes
        # can launch the same weights and a picker that cannot tell a row from where it answers is a
        # picker a person has to remember. The machine is named by its own settings: the operator's word
        # for it when they chose one, the slug it states otherwise, and nothing at all when it has said
        # neither -- which is the name it had before there was a second machine, and what an unstated
        # fact has always meant here.
        definition = profile_file(DAISY_PROFILE)
        plain = definition['display_name'] + ' (' + str(definition['context_tokens'] // 1024) + 'K)'
        self.assertEqual(default_name(definition, {'host_id': DAISY, 'display_name': 'Daisy'}),
            'Daisy: ' + plain)
        self.assertEqual(default_name(definition, {'host_id': DAISY}), 'daisy: ' + plain)
        self.assertEqual(default_name(definition, {}), plain)
        self.assertEqual(default_name(definition), plain)
        # Every definition this revision ships is named by that one rule, on a machine that has said
        # what it is called, with the machine in front and nothing between it and the model.
        for name in DEFINITIONS:
            with self.subTest(profile=name):
                definition = read(machine.HOME / (name + '.json'))
                produced = default_name(definition, {'host_id': ROSALINA, 'display_name': 'Rosalina'})
                self.assertTrue(produced.startswith('Rosalina: ' + definition['display_name'] + ' ('),
                    produced)
                self.assertTrue(produced.endswith(str(definition['context_tokens'] // 1024) + 'K)'),
                    produced)

    def test_a_rename_replaces_the_machine_along_with_the_rest_of_the_name(self):
        # A rename is the operator saying what to call this model, not a prefix handed to the default.
        # It wins whole -- machine included -- and it is only a name: what a client routes on, and what
        # the machine launches, are untouched by it either way.
        definition = profile_file(DAISY_PROFILE)
        named_by = {'host_id': DAISY, 'display_name': 'Daisy'}
        self.assertEqual(display_name(definition, {model_id(definition): 'Night shift'}, named_by),
            'Night shift')
        self.assertEqual(display_name(definition, {}, named_by), default_name(definition, named_by))
        host = {'host_id': DAISY, 'display_name': 'Daisy', 'gpu_architectures': ['75']}
        plain = render(ROOT / 'config', {**fixture_host(DAISY_PROFILE), **host},
            DAISY_PROFILE)['catalog']['models'][0]
        named = render(ROOT / 'config', {**fixture_host(DAISY_PROFILE), **host},
            DAISY_PROFILE, {STRATA_DAISY: 'Night shift'})['catalog']['models'][0]
        self.assertEqual(named['display_name'], 'Night shift')
        self.assertEqual({k: plain[k] for k in ('model', 'aliases', 'context_length')},
            {k: named[k] for k in ('model', 'aliases', 'context_length')})

    def test_a_machine_label_that_is_not_a_usable_name_falls_back_to_the_slug(self):
        # `host.json` is edited by hand and read again by the page every few seconds, so a label that
        # is not a printable single line is not used rather than being a machine that will not report.
        # The slug it also states is still the truth a client can act on.
        for value in ('', '   ', 'two\nlines', 'tab\there', 'x' * (NAME_MAX + 1), 42, None, ['list']):
            with self.subTest(value=repr(value)):
                self.assertIsNone(host_display_name({'host_id': DAISY, 'display_name': value}))
                self.assertEqual(host_name({'host_id': DAISY, 'display_name': value}), DAISY)
        # A label with room around it is the operator's own word, and it reaches the router trimmed: a
        # `host` block whose display name is padded is a refused publication, and the machine would
        # lose its whole catalog to a space bar.
        self.assertEqual(host_display_name({'host_id': ROSALINA, 'display_name': '  Rosalina  '}),
            'Rosalina')
        self.assertEqual(host_display_name({'host_id': ROSALINA}), None)
        self.assertEqual(host_name({'host_id': ROSALINA}), ROSALINA)
        self.assertIsNone(host_name({}))

    def test_a_model_of_several_launches_is_published_the_name_of_the_launch_running(self):
        # One model id, several launches: the same pack runs at the trained window, at a wider one
        # through a rope ring, and on two cards instead of four, and each of those launches says in its
        # own name what it does differently. What a switch publishes is the launch it brought up, so the
        # name it stamps is the one that launch gives it -- and a name taken from whichever registry row
        # mentioned the id first would publish a wide model as a narrow one and lose the words that
        # separate the arms.
        host = deployed(vision_host(), ROSALINA)
        for profile in SELECTABLE:
            measured_on = host_for(profile)
            with self.subTest(profile=profile):
                published = catalog_names(machine.CONFIG, measured_on, {}, profile)
                rendered = render(machine.CONFIG, measured_on, profile)['catalog']
                self.assertEqual(published, {model['model']: model['display_name']
                    for model in rendered['models']})
        # The arms are what this names, and not the names. Two configurations of one model id are the
        # case a registry list read in order gets wrong, and what makes them two arms is published about
        # the launch itself: the pack it mounts, the window it runs with, the cards it runs on, and what
        # it takes in. Where those agree the two rows are one launch and one name is right; where they
        # differ, a shared name is a page showing two rows that read the same and answer differently --
        # a coin flip handed to the operator. Configurations of different machines are held to their own
        # launches, the name of the machine being on every row either way.
        launch_of = ('model_path', 'quantization', 'context_length', 'total_context_length', 'gpu_names',
            'backend_kind', 'input_modalities')
        arms = {}
        for profile in SELECTABLE:
            for model in render(machine.CONFIG, host_for(profile), profile)['catalog']['models']:
                arms.setdefault(model['model'], []).append(
                    (profile, {key: model[key] for key in launch_of}, model['display_name']))
        for model, launches in sorted(arms.items()):
            for position, (first, own, own_name) in enumerate(launches):
                for second, neighbour, neighbour_name in launches[position + 1:]:
                    if own == neighbour:
                        continue
                    with self.subTest(model=model, profiles=(first, second)):
                        self.assertNotEqual(own_name, neighbour_name, first + ' and ' + second +
                            ' load ' + model + ' on a different pack, window, set of cards or modality '
                            'and publish the same name for it: the words that separate the arms are the '
                            'reason to select one configuration over the other')
        # An operator alias still outranks the launch, because a retired name must not come back with a
        # restoration of a bundle rendered before it was retired.
        for profile in SELECTABLE:
            model = NAMED[profile][0]
            with self.subTest(profile=profile):
                self.assertEqual(catalog_names(machine.CONFIG, host_for(profile),
                    {model: 'Workhorse'}, profile)[model], 'Workhorse')
        # A bundle whose configuration has since left the registry is published with the registry's
        # answer rather than a refusal: coming back is not the moment to argue about a name.
        self.assertIn('qwen3.8-flash-next-ud-iq4_xs', catalog_names(machine.CONFIG, host, {}, 'retired-yesterday'))
        # An operator alias still outranks the launch, because a retired name must not come back with a
        # restoration of a bundle rendered before it was retired.
        for profile in SELECTABLE:
            model = NAMED[profile][0]
            with self.subTest(profile=profile):
                self.assertEqual(catalog_names(machine.CONFIG, host_for(profile),
                    {model: 'Workhorse'}, profile)[model], 'Workhorse')
        # A bundle whose configuration has since left the registry is published with the registry's
        # answer rather than a refusal: coming back is not the moment to argue about a name.
        self.assertIn('qwen3.8-flash-next-ud-iq4_xs', catalog_names(ROOT / 'config', host, {}, 'retired-yesterday'))

    def test_an_alias_replaces_a_name_and_nothing_else_about_the_launch(self):
        # The refusal this test protects: a rename that changed a launch would mean a machine had to
        # be drained to be renamed, and an operator would stop renaming rather than drain for it.
        plain = render(ROOT / 'config', host_for('qwen27b-q8-pair'), 'qwen27b-q8-pair')
        named = render(ROOT / 'config', host_for('qwen27b-q8-pair'), 'qwen27b-q8-pair',
            {'qwen3.8-27b-q8_0-tensor-next': 'Workhorse',
                'qwen3.8-27b-abliterated-q6_k': 'Night owl'})
        self.assertEqual(named['compose'], plain['compose'])
        self.assertEqual([x['recommended_argv'] for x in named['manifest']['services']],
            [x['recommended_argv'] for x in plain['manifest']['services']])
        self.assertEqual([(x['model'], x['aliases']) for x in named['catalog']['models']],
            [(x['model'], x['aliases']) for x in plain['catalog']['models']])
        self.assertEqual([(x['display_name'], x['model']) for x in named['catalog']['models']],
            [('Workhorse', plain['catalog']['models'][0]['model']),
             ('Night owl', plain['catalog']['models'][1]['model'])])
        # The document as a whole does change, and that is right: a machine that says something
        # different about itself has a different catalog, and it is the publish that carries it.
        self.assertNotEqual(named['config_sha256'], plain['config_sha256'])

    def test_an_alias_is_refused_with_the_rule_it_broke(self):
        nameable = nameable_models(machine.CONFIG, BASELINE['host'])
        coding = 'qwen3.8-27b-q8_0-tensor-next'
        self.assertEqual(clean_alias(coding, '  Workhorse  ', nameable), 'Workhorse')
        self.assertIsNone(clean_alias(coding, '   ', nameable))
        self.assertIsNone(clean_alias(coding, None, nameable))
        for value, reason in [(42, 'must be text'), ('x' * (ALIAS_MAX + 1), 'at most ' + str(ALIAS_MAX)),
                ('two\nlines', 'one printable line'), ('tab\there', 'one printable line')]:
            with self.subTest(value=repr(value)), self.assertRaisesRegex(RuntimeError, reason):
                clean_alias(coding, value, nameable)
        # Every model any configuration of this revision loads can be named, and nothing else: the
        # list is the registry's, so a model retired in a release cannot keep a name nobody can serve.
        self.assertGreaterEqual(set(nameable), {coding, 'qwen3.8-27b-abliterated-q6_k'})
        for model in nameable:
            self.assertEqual(clean_alias(model, 'Any name', nameable), 'Any name')
        self.assertIn('qwen27b-q8-pair', {c for where in nameable.values() for c in where})
        with self.assertRaisesRegex(RuntimeError, 'Unknown model'):
            clean_alias('daytime-27b', 'Old habit', nameable)
        # A configuration is not nameable, because it is a placement decision and not a thing a client
        # asks for by name.
        with self.assertRaisesRegex(RuntimeError, 'Unknown model'):
            clean_alias('qwen27b-q8-pair', 'The pair', nameable)

    def test_the_alias_file_is_read_tolerantly_and_says_what_it_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'aliases.json'
            self.assertEqual(read_aliases(path), ({}, None))  # Absent is the ordinary state.
            path.write_text('{not json')
            aliases, note = read_aliases(path)
            self.assertEqual(aliases, {}); self.assertIn('could not be read', note)
            path.write_text('{"aliases": ["not", "a", "map"]}')
            aliases, note = read_aliases(path)
            self.assertEqual(aliases, {}); self.assertIn('malformed', note)
            nameable = nameable_models(machine.CONFIG, BASELINE['host'])
            atomic_json(path, {'version': ALIASES_VERSION, 'aliases': {
                'qwen3.8-27b-q8_0-tensor-next': '  Workhorse  ', 'gone-today': 'Ghost',
                'qwen3.8-27b-abliterated-q6_k': '   '}})
            aliases, note = read_aliases(path, nameable)
            self.assertEqual(aliases, {'qwen3.8-27b-q8_0-tensor-next': 'Workhorse'})
            self.assertIn('gone-today', note)
            # A file from the release that keyed names by configuration is a file of names for models
            # this machine does not serve, which is what it is told.
            atomic_json(path, {'version': 1, 'aliases': {'qwen27b-q8-pair': 'The pair'}})
            ignored, note = read_aliases(path, nameable)
            self.assertEqual(ignored, {})
            self.assertIn('qwen27b-q8-pair', note)

    def test_the_registry_shows_the_chosen_name_and_the_default_behind_it(self):
        # The page needs both: the default is what clearing the name would bring back, and it is what
        # the editor offers as its placeholder, so a person can see what they are covering over.
        registry = available_profiles(ROOT / 'config', host_for('qwen27b-q8-pair'),
            {'qwen3.8-27b-q8_0-tensor-next': 'Workhorse'})
        entry = next(x for x in registry['selectable'] if x['profile'] == 'qwen27b-q8-pair')
        self.assertEqual((entry['display_name'], entry['default_name'], entry['alias']),
            ('Workhorse', 'rosalina: Qwen3.8 27B Q8 (160K)', 'Workhorse'))
        other = next(x for x in registry['selectable'] if x['profile'] == 'qwen27b-q6k-pair')
        self.assertEqual((other['display_name'], other['default_name']),
            ('rosalina: Qwen3.8 27B Q6_K (160K)', 'rosalina: Qwen3.8 27B Q6_K (160K)'))
        self.assertNotIn('alias', other)
        self.assertEqual(catalog_names(ROOT / 'config', host_for('qwen27b-q8-pair'),
            {'qwen3.8-27b-abliterated-q6_k': 'Night owl'})['qwen3.8-27b-abliterated-q6_k'], 'Night owl')
        # And the CLI says it too: `~/local-ai-config.sh list` and the page are two places a person
        # reads the same name, and a rename that reached only one of them is a rename half done.
        from runtime.__main__ import listed
        named = listed(ROOT / 'config', host_for('qwen27b-q8-pair'),
            {'qwen3.8-27b-q8_0-tensor-next': 'Workhorse'})
        self.assertIn('Workhorse', named)
        self.assertNotIn('Qwen3.8 27B Q8 (160K)', named)
        self.assertIn('Qwen3.8 27B Q8 (160K)', listed(ROOT / 'config', host_for('qwen27b-q8-pair')))

class MoreThanOneMachineTests(unittest.TestCase):
    """A second machine reading this source, and what a configuration of another machine is.

    The host says which machine it is and what its cards can execute; every definition says which
    machines it was built for. These tests are the boundary: a row the operator could select is a
    configuration this machine can run, and a card this machine does not have cannot be reserved by a
    launch that was measured where the card did exist.
    """

    DAISY_CONFIGURATION = 'flash-next-strata-iq3-xxs-daisy'
    TWO_CARD_SOLO = 'flash-next-strata-two-card-iq3-s'

    def config_with(self, name, **changes):
        """The shipped configuration with one definition changed, in a tree of its own."""
        tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, tmp)
        config, home, host = machine.tree(Path(tmp))
        path = home / (name + '.json')
        definition = read(path)
        for key, value in changes.items():
            if value is None:
                definition.pop(key, None)
            else:
                definition[key] = value
        path.write_text(json.dumps(definition))
        return config, home, host

    def test_every_shipped_definition_names_the_machine_it_runs_on(self):
        # Nothing ships unscoped, and the split is now a real one: this is where the shipped set says
        # which machine each launch was measured on, so a definition that grows a second host has to
        # be changed here as well as there.
        for name in DEFINITIONS:
            definition = read(machine.HOME / (name + '.json'))
            with self.subTest(profile=name):
                self.assertTrue(definition['hosts'], name + ' names no machine at all')
                self.assertEqual(belongs_to_host(definition, second_machine(host_id=ROSALINA)),
                    ROSALINA in definition['hosts'])
                self.assertEqual(belongs_to_host(definition, second_machine(host_id=DAISY)),
                    DAISY in definition['hosts'],
                    name + ' belongs to the machine it was measured on and to no other')
        self.assertEqual([name for name in SELECTED if DAISY in
                read(machine.HOME / (name + '.json'))['hosts']],
            ['flash-next-strata-iq3-xxs-daisy', 'flash-next-strata-iq3-xxs-daisy-tc', 'flash-next-strata-iq3-xxs-daisy-128k', 'flash-next-strata-iq3-s-daisy'],
            'The second machine has the four configurations it has been measured for, the last three '
            'measured there on 2026-10-25; a launch nobody has run there is not something it is offered')

    def test_a_definition_that_names_no_machine_is_refused(self):
        # A default of "every machine" is how a configuration ends up rendered on hardware it was
        # never measured on, which is the failure this whole boundary exists to make impossible.
        for change in ({'hosts': None}, {'hosts': 'rosalina'}, {'hosts': []}, {'hosts': ['Rosalina']}):
            config, _, host = self.config_with('qwen27b-q8-pair', **change)
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, 'hosts must state'):
                render(config, host, 'qwen27b-q8-pair')

    def test_a_host_that_names_no_machine_sees_the_whole_registry(self):
        # The private settings of a host that is already serving are edited by an operator, not by a
        # release: until they name the machine, the release does not filter anything away from them.
        self.assertEqual([x['profile'] for x in available_profiles(machine.CONFIG, BASELINE['host'])['selectable']],
            list(SELECTED))
        self.assertEqual([x['profile'] for x in
            available_profiles(machine.CONFIG, BASELINE['host'])['selectable']], list(SELECTED))
        self.assertEqual(default_profile(machine.CONFIG, BASELINE['host']), STARTS_ON)

    def test_a_named_host_sees_only_the_configurations_that_name_it_back(self):
        registry = available_profiles(machine.CONFIG, second_machine())
        self.assertEqual([x['profile'] for x in registry['selectable']],
            ['flash-next-strata-iq3-xxs-daisy', 'flash-next-strata-iq3-xxs-daisy-tc',
                'flash-next-strata-iq3-xxs-daisy-128k', 'flash-next-strata-iq3-s-daisy'],
            'a machine is offered the launches it was measured on, which is now four and not none')
        self.assertEqual(sorted({m['model'] for c in registry['selectable'] for m in c['models']}),
            ['qwen3.8-flash-next-iq3_s', STRATA_DAISY],
            'a machine is shown the models of the configurations it names, and no others')
        # Scoping one of Rosalina's launches to this machine *adds* it: the machine's own configuration
        # does not make way for it, and the order is the registry's, which is the order the page shows.
        config, home, _ = self.config_with(self.TWO_CARD_SOLO, hosts=['daisy'])
        self.assertEqual(configurations_for(config, machine.stating(second_machine(), home)),
            (self.TWO_CARD_SOLO, 'flash-next-strata-iq3-xxs-daisy', 'flash-next-strata-iq3-xxs-daisy-tc', 'flash-next-strata-iq3-xxs-daisy-128k', 'flash-next-strata-iq3-s-daisy'))

    def test_a_host_whose_registry_is_empty_says_so(self):
        with self.assertRaisesRegex(RuntimeError, 'No configuration of this machine offers this host'):
            default_profile(machine.CONFIG, second_machine(host_id='no-machine-claims-this-one'))

    def test_another_machines_configuration_refuses_to_render_and_names_both(self):
        with self.assertRaisesRegex(RuntimeError,
                r"qwen27b-q8-pair is a configuration of 'rosalina', and this host is 'daisy'"):
            render(machine.CONFIG, second_machine(), 'qwen27b-q8-pair')

    def test_a_one_pair_host_runs_a_solo_configuration_across_its_two_cards(self):
        # The whole point of the boundary: not a degraded Rosalina, a configuration of this machine.
        config, home, _ = self.config_with(self.TWO_CARD_SOLO, hosts=['daisy'], exclusive=True,
            gpu_group='all', models=[self.TWO_CARD_SOLO])
        daisy = machine.stating(second_machine(), home)
        bundle = render(config, daisy, self.TWO_CARD_SOLO)
        self.assertEqual(list(bundle['compose']['services']), [STRATA_PAIR])
        self.assertEqual([s['service'] for s in bundle['manifest']['services']], [STRATA_PAIR])
        service = bundle['compose']['services'][STRATA_PAIR]
        pair = second_machine()['gpu_ids']['daytime']
        self.assertEqual(service['deploy']['resources']['reservations']['devices'][0]['device_ids'], pair)
        self.assertEqual(service['environment']['CUDA_VISIBLE_DEVICES'], '0,1')
        self.assertEqual(service['environment']['GPUS'], '0,1')
        model = bundle['catalog']['models'][0]
        self.assertEqual(model['gpu_uuids'], pair)
        self.assertEqual(model['gpu_names'], ['RTX 2080 Ti', 'RTX 2080 Ti'])
        self.assertEqual(model['exclusive'], True)
        # The profile promises pictures and this machine has no card for the encoder, so the contract
        # publishes what the host delivers -- the same rule the shared-vision host works by, read the
        # other way round.
        self.assertEqual(model['input_modalities'], ['text'])
        self.assertEqual(model['capability_profile']['vision'], False)
        self.assertNotIn('vision_gpu_uuid', model)
        # `nighttime` is not offline here: it is a service this machine never offered, and 503-ing a
        # service ID nobody publishes is a different claim from silence. What *is* offline is the name
        # the other configuration of this machine answers -- scoping a Rosalina launch to this host
        # puts two configurations on it, and between them the second machine's name goes unanswered.
        self.assertEqual([service['model'] for service in bundle['catalog']['offline_services']],
            ['qwen3.8-flash-next-iq3_s', STRATA_DAISY],
            'the services the other configurations of this host publish, with the reason')
        self.assertEqual(bundle['catalog']['offline_services'][0]['reason'],
            'not_loaded_by_this_configuration')

    def test_a_configuration_that_wants_the_other_pair_refuses_a_one_pair_host(self):
        # Same definition, `exclusive` left off: it names two models again, and two models need two
        # text pairs, which this machine does not have. It refuses twice over, and the first refusal
        # is the one that names the machine: the other model it names is a launch of the other host.
        config, home, _ = self.config_with(self.TWO_CARD_SOLO, hosts=['daisy'])
        with self.assertRaisesRegex(RuntimeError, 'cannot bring another machine'):
            render(config, machine.stating(second_machine(), home), self.TWO_CARD_SOLO)
        # And with the other model scoped to this machine as well, so neither is foreign, the card
        # shortage still refuses: a host states the GPU groups it has, and this one has one.
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            for name in (self.TWO_CARD_SOLO, EVERYDAY_FILE):
                path = home / (name + '.json')
                definition = read(path); definition['hosts'] = ['daisy']
                path.write_text(json.dumps(definition))
            with self.assertRaisesRegex(RuntimeError, 'declares no "nighttime" GPU group'):
                render(config, machine.stating(second_machine(), home), self.TWO_CARD_SOLO)

    def test_a_four_card_launch_refuses_a_host_with_two_cards(self):
        # The guard the two-card trial was the argument for: the container would have booted, been
        # healthy on its own health check, and asked the engine for cards it cannot see.
        config, home, _ = self.config_with(SOLO, hosts=['daisy'])
        with self.assertRaisesRegex(RuntimeError, r'--gpus must name the text cards in the order'):
            render(config, machine.stating(second_machine(), home), SOLO)

    def test_an_image_without_sass_for_these_cards_is_refused_where_it_is_rendered(self):
        config, home, _ = self.config_with(self.TWO_CARD_SOLO, hosts=['daisy'], exclusive=True,
            gpu_group='all', models=[self.TWO_CARD_SOLO])
        def asked(**changes):
            return machine.stating(second_machine(**changes), home)
        with self.assertRaisesRegex(RuntimeError, 'carries SASS for CUDA 86/89'):
            render(config, asked(gpu_architectures=['75']), self.TWO_CARD_SOLO)
        # A host that does not state its cards gets no check it cannot answer -- and states them in
        # the form an engine states them when it does.
        self.assertEqual(len(render(config, asked(gpu_architectures=None),
            self.TWO_CARD_SOLO)['compose']['services']), 1)
        for bad in ('75', [], ['Turing']):
            with self.subTest(architectures=bad), self.assertRaisesRegex(RuntimeError, 'gpu_architectures'):
                render(config, asked(gpu_architectures=bad), self.TWO_CARD_SOLO)

    def test_the_second_machine_runs_the_shape_that_was_measured_on_it(self):
        # Each of these is a measurement and not a preference, and the suite above would stay green if
        # somebody widened one after reading its sibling on the other machine. The window is the abort
        # reproduced twice; the absent reserve is the cost that was declined in favour of that window;
        # the cache budget is off because the pack pins 40 GiB of this machine's 60.7; the projector is
        # not mounted because this image was built with no encoder in it; and the service ID is this
        # machine's own name because two machines cannot both answer `daytime` to one router.
        bundle = render(machine.CONFIG, second_machine(gpu_architectures=['75']),
            self.DAISY_CONFIGURATION)
        service = bundle['compose']['services'][STRATA_DAISY]
        environment = service['environment']
        self.assertEqual([x['service'] for x in bundle['manifest']['services']], [STRATA_DAISY])
        self.assertEqual((environment['CONTEXT'], environment['GPUS'],
            environment['CUDA_VISIBLE_DEVICES']), ('65536', '0,1', '0,1'))
        self.assertNotIn('VRAM_RESERVE_MIB', environment,
            'the window is what was chosen to keep these cards clear, not the reserve')
        self.assertEqual(environment['CONVERSATION_CACHE_MIB'], 'off')
        self.assertEqual(service['ulimits']['memlock'], -1,
            'the arena the engine pins is page-locked, and dockerd holds CAP_SYS_RESOURCE')
        self.assertNotIn('VISION_DEVICE', environment)
        self.assertNotIn('/weights/mmproj-Qwen3.8-Flash-Next-BF16.gguf',
            [volume['target'] for volume in service['volumes']])
        self.assertFalse(bundle['catalog']['capability_profile']['vision'])
        # One name, and it is not the household's default name. `local-active` is what a router
        # answers an unnamed request with, and it answers that from one host; a second catalog
        # claiming it is either refused by the router's collision rule or, without the rule, two
        # machines saying they are the model the house is using. The name moves with the router's
        # default host, and moving it is a switch like any other.
        self.assertEqual([entry['aliases'] for entry in bundle['catalog']['models']], [['daisy']])
        # And the image it runs is the one with SASS this machine can execute: the tag in service on the
        # four-GPU host is refused here by name, which is the guard a second machine needs and the one
        # nothing in the launch itself would ever have noticed.
        config, home, _ = self.config_with(self.DAISY_CONFIGURATION, engine='strata-vision-296b59d2f73c')
        with self.assertRaisesRegex(RuntimeError, 'carries SASS for'):
            render(config, machine.stating(second_machine(gpu_architectures=['75']), home),
                self.DAISY_CONFIGURATION)

    def test_a_model_no_configuration_loads_is_not_offered_to_this_host(self):
        # A model is offered to a host because a configuration of that host names it, and for no other
        # reason. Scoping the abliterated model to this machine does not put it in the listing: nothing
        # this machine can select loads it, and a page that drew it anyway would be drawing a launch
        # an operator could never start.
        from runtime.__main__ import listed
        machine_id = 'a-machine-of-its-own'
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            for name, changes in ((self.TWO_CARD_SOLO, {'hosts': [machine_id], 'exclusive': True,
                    'gpu_group': 'all', 'models': [self.TWO_CARD_SOLO]}),
                    (EVERYDAY_FILE, {'hosts': [machine_id]})):
                path = home / (name + '.json')
                definition = read(path); definition.update(changes)
                path.write_text(json.dumps(definition))
            registry = available_profiles(config, machine.stating(second_machine(host_id=machine_id), home))
            self.assertEqual([x['profile'] for x in registry['selectable']], [self.TWO_CARD_SOLO])
            self.assertEqual([[m['model'] for m in x['models']] for x in registry['selectable']],
                [[STRATA_PAIR]])
            rows = listed(config, machine.stating(second_machine(host_id=machine_id), home)).splitlines()
            self.assertEqual(len(rows), 2,
                'a model no configuration of this host names is listed as if it ran: ' + repr(rows))
            row = rows[1]
            self.assertTrue(row.startswith('    '), row)
            self.assertIn(registry['selectable'][0]['models'][0]['display_name'], row)
            self.assertNotIn(read(home / 'everyday.json')['display_name'], '\n'.join(rows),
                'the abliterated model is scoped to this machine and loads on nothing it can select')

    def test_the_cli_listing_is_the_host_s_own(self):
        from runtime.__main__ import listed

        def blocks(host=None):
            # A listing is a row per configuration with one indented row per model under it.
            rows, current = [], None
            for line in listed(machine.CONFIG, host if host is not None else BASELINE['host']).splitlines():
                if line.startswith(' '):
                    current.append(line)
                else:
                    current = [line]
                    rows.append(current)
            return rows

        listed_rows = blocks(second_machine())
        self.assertEqual([block[0].split(':')[0] for block in listed_rows],
            ['flash-next-strata-iq3-xxs-daisy', 'flash-next-strata-iq3-xxs-daisy-tc', 'flash-next-strata-iq3-xxs-daisy-128k', 'flash-next-strata-iq3-s-daisy'])
        self.assertEqual(len(listed_rows[0]), 2, 'a configuration is listed with the models it loads')
        self.assertIn('every text GPU of this host', listed_rows[0][1])
        self.assertIn('daisy', listed_rows[0][1], 'the service ID a client of this machine sends')
        self.assertEqual(blocks(second_machine(host_id='no-machine-claims-this-one')), [])
        for block in blocks():
            name = block[0].split(':')[0]
            self.assertEqual(len(block) - 1, len(NAMED[name]),
                name + ' is listed with ' + str(len(block) - 1) + ' models and loads '
                + str(len(NAMED[name])))
        self.assertEqual([block[0].split(':')[0] for block in blocks()], list(SELECTED))


class AConfigurationLivesOnTheMachineThatKeepsIt(unittest.TestCase):
    """A machine's record of its own configurations, and what the source no longer has to say about them.

    `.state/host.json` states `profiles_dir`, and that directory -- which rides along with the state
    directory, is Git-excluded like every other fact about the box, and is mounted at the same path inside
    the container as outside it -- holds the body of every configuration the machine offers, plus
    `registry.json`: which ones it offers, in the order it offers them, what it renamed, what it retired,
    and what it starts on when no release has been recorded. This revision ships no bodies of its own, so a
    record is not an override of a list shipped in source -- it is the only list there is. That is why a
    home with no record of its own refuses instead of guessing, and why a name a machine retires is a name
    nobody can render here any more.

    The refusals here are the design. A record is allowed to be wrong about its own machine, and a wrong
    record about which configurations exist is not something a runtime can render around.
    """

    YARN = 'flash-next-strata-solo-thinking-recovery-cache-yarn'
    YARN_REPLACEMENT = 'flash-next-strata-solo-thinking-recovery-cache'
    TWO_CARD_SOLO = 'flash-next-strata-two-card-iq3-s'

    @staticmethod
    def bodies_of(names):
        """Every body a machine needs beside the configurations it offers: those, and the bodies of the
        models they name. A configuration is a decision about models, and the models it names are part of
        the decision, so they live where the decision lives.
        """
        kept = set(names)
        for name in names:
            kept.update(profile_file(name).get('models') or [])
        return sorted(kept)

    def home_of(self, names=SELECTABLE, record=True):
        """A machine whose configurations live in its own home, byte for byte the same launches.

        The bodies are copied out of the fixture machine's home -- nothing about a launch changes -- and the
        source half of the tree keeps only what source keeps: the engines. A record is written beside the
        bodies unless a test means to leave it unwritten.
        """
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp)
        config, home = tmp / 'config', tmp / 'machine' / 'profiles'
        shutil.copytree(machine.CONFIG, config)
        home.mkdir(parents=True)
        for name in self.bodies_of(names):
            shutil.copyfile(machine.HOME / (name + '.json'), home / (name + '.json'))
        if record is not None:
            stated = {'schema_version': PROFILES_VERSION, 'profiles': list(names)} if record is True else record
            (home / REGISTRY_FILE).write_text(json.dumps(stated))
        return config, home

    def machine_host(self, profile, home, **changes):
        """The settings of the machine a configuration was measured on, now naming where it keeps them."""
        host = dict(host_for(profile), profiles_dir=str(home))
        host.update(changes)
        return host

    def test_a_machine_keeping_its_own_configurations_renders_what_it_rendered_before(self):
        config, home = self.home_of()
        for name in SELECTABLE:
            with self.subTest(profile=name):
                before = render(machine.CONFIG, host_for(name), name)
                after = render(config, self.machine_host(name, home), name)
                # The same bundle, byte for byte: the same argv, the same mounts, the same catalog. A
                # bundle that differs is a bundle that drains the workload reading it, and moving a
                # configuration to the machine that owns it is not a change to any launch.
                self.assertEqual(after, before, name + ' renders differently once its machine owns it')
                self.assertEqual(digest(after), digest(before), name + ' would spend a drain on the move')

    def test_the_order_a_machine_states_is_the_order_it_offers_them_in(self):
        order = list(reversed(SELECTABLE))
        self.assertNotEqual(order, sorted(order), 'the record here is deliberately not the order files sort in')
        config, home = self.home_of(names=order)
        for machine_id, profile in ((ROSALINA, 'qwen27b-q8-pair'), (DAISY, DAISY_PROFILE)):
            with self.subTest(host=machine_id):
                host = self.machine_host(profile, home, host_id=machine_id)
                self.assertEqual([row['profile'] for row in available_profiles(config, host)['selectable']],
                    [name for name in order if machine_id in profile_file(name)['hosts']],
                    'the picker and the listing read the machine\'s order, not an accident of how '
                    'files sort')
        self.assertEqual(default_profile(config, self.machine_host('qwen27b-q8-pair', home, host_id=ROSALINA)),
            order[0], 'a machine that states no default starts on the first configuration of its own order')
        # Stating an order is not the same as changing a launch. Every configuration renders the identical
        # bundle whichever order its machine lists it in, because the sequence a digest reads is the body's
        # own `models` list and the record sits outside the bundle. A machine may reorder its own picker
        # without draining anybody's workload.
        for name in SELECTABLE:
            with self.subTest(profile=name):
                self.assertEqual(digest(render(config, self.machine_host(name, home), name)),
                    digest(render(machine.CONFIG, host_for(name), name)),
                    name + ': this machine stated its own order, and a launch paid for it')

    def test_a_home_that_kept_bodies_but_wrote_nothing_down_refuses(self):
        # The other half of a move is the part that used to be optional. Bodies with no record are a home
        # that knows what it has and not what it offers, and a runtime that guessed -- from a list this
        # revision no longer carries -- would be choosing which configurations a machine serves out of the
        # order the files happened to be copied in.
        config, home = self.home_of(record=None)
        host = dict(BASELINE['host'], profiles_dir=str(home))
        for act in (configurations_for, available_profiles):
            with self.subTest(act=act.__name__), self.assertRaisesRegex(RuntimeError,
                    REGISTRY_FILE + ' is not there at ' + str(home)):
                act(config, host)
        with self.assertRaisesRegex(RuntimeError, REGISTRY_FILE):
            # The refusal says what to write, because this is a machine that has already done the half it
            # can see and has to be told the half it cannot.
            render(config, host, 'qwen27b-q8-pair')
        self.assertTrue((home / (DAISY_PROFILE + '.json')).exists(),
            'the bodies are there; it is the record of what they are for that is missing')

    def test_a_record_that_offers_a_name_with_no_body_beside_it_refuses(self):
        config, home = self.home_of(record={'schema_version': PROFILES_VERSION,
            'profiles': [*SELECTABLE, 'a-configuration-nobody-wrote']})
        with self.assertRaisesRegex(RuntimeError, 'a-configuration-nobody-wrote.*is not there'):
            configurations_for(config, self.machine_host('qwen27b-q8-pair', home))

    def test_a_body_that_nothing_in_the_record_explains_refuses(self):
        # The other direction, and the one a machine reaches on its own: a body a machine keeps is either a
        # configuration it offers or a model one of them loads. Anything else is a launch that was written
        # and never decided, and the record is what says which of the three it was.
        config, home = self.home_of()
        # The record is a file in the directory it records, and it is not itself a configuration: the home
        # answers with the configurations its record offers, and with no others.
        rosalina = [name for name in SELECTABLE if ROSALINA in profile_file(name)['hosts']]
        self.assertEqual(configurations_for(config, self.machine_host('qwen27b-q8-pair', home)), tuple(rosalina),
            'a machine named in the host is offered its own configurations, in the order it wrote them down')
        orphan = json.loads((home / (self.YARN_REPLACEMENT + '.json')).read_text())
        orphan['id'] = 'a-launch-nobody-offers'
        (home / 'a-launch-nobody-offers.json').write_text(json.dumps(orphan))
        with self.assertRaisesRegex(RuntimeError, 'a-launch-nobody-offers.*nothing there says what it is for'):
            configurations_for(config, self.machine_host('qwen27b-q8-pair', home))

    def test_every_way_a_machines_own_record_can_be_wrong_refuses(self):
        full = {'schema_version': PROFILES_VERSION, 'profiles': list(SELECTABLE)}
        cases = [
            ({**full, 'profles': []}, 'nothing this revision understands'),
            ({**full, 'schema_version': 2}, 'this revision reads version ' + str(PROFILES_VERSION)),
            ({**full, 'schema_version': None}, 'states schema_version null'),
            ({**full, 'profiles': []}, 'non-empty list'),
            ({**full, 'profiles': [SELECTED[0], '   ']}, 'non-empty list'),
            ({**full, 'profiles': [SELECTED[0], SELECTED[0]]}, 'more than once'),
            ({**full, 'renamed': {'an-old-name': 'not-a-configuration-here'}}, 'does not offer'),
            ({**full, 'retired': {'an-old-name': 'not-a-configuration-here'}}, 'does not offer'),
            ({**full, 'renamed': {SELECTED[0]: SELECTED[1]}}, 'while also offering it'),
            ({**full, 'retired': {SELECTED[2]: SELECTED[3]}}, None),
            ({**full, 'renamed': {'an-old-name': 5}}, 'mapping from an old configuration id'),
            ({**full, 'default_profile': 'not-a-configuration-here'}, 'which it does not offer'),
            ({**full, 'default_profile': '   '}, 'is not a configuration id'),
        ]
        for record, phrase in cases:
            config, home = self.home_of(record=record)
            with self.subTest(record=record):
                if phrase is None:
                    # Both halves of this record are legal on their own: it offers this configuration and
                    # records it as retired, which is one configuration that is and is not.
                    with self.assertRaisesRegex(RuntimeError, 'is and is not'):
                        configurations_for(config, self.machine_host('qwen27b-q8-pair', home))
                    continue
                with self.assertRaisesRegex(RuntimeError, phrase):
                    configurations_for(config, self.machine_host('qwen27b-q8-pair', home))

    def test_a_directory_that_is_not_a_directory_a_machine_can_mount_refuses(self):
        home = Path(tempfile.mkdtemp())
        for stated in ('profiles', '../profiles', str(home) + '/../elsewhere', '', 5, ['profiles']):
            config, _ = self.home_of()
            with self.subTest(profiles_dir=stated), self.assertRaisesRegex(RuntimeError,
                    'the absolute directory this machine keeps its configurations in'):
                profiles_home(config, dict(BASELINE['host'], profiles_dir=stated))
            self.assertEqual(configurations_for(config, dict(BASELINE['host'])), SELECTED,
                'the refusal is about the directory a machine named, not about the machine losing its '
                'configurations')

    def test_a_body_that_is_not_its_own_configuration_refuses(self):
        config, home = self.home_of()
        body = json.loads((home / (self.YARN_REPLACEMENT + '.json')).read_text())
        body['id'] = self.YARN
        (home / (self.YARN_REPLACEMENT + '.json')).write_text(json.dumps(body))
        host = self.machine_host(self.YARN_REPLACEMENT, home)
        with self.assertRaisesRegex(RuntimeError, 'profile file id differs from its filename'):
            profile_body(config, host, self.YARN_REPLACEMENT)

    def test_a_machine_retires_a_configuration_of_its_own_and_costs_nobody_else_a_drain(self):
        # The record side of the worked example: what a machine says once a configuration is out of service.
        # The act of writing that sentence down -- and the refusals that guard it -- is
        # tests/test_profiles.py; here it is only what a runtime owes a name that is gone.
        names = [name for name in SELECTABLE if name != self.YARN]
        config, home = self.home_of(names=names, record={'schema_version': PROFILES_VERSION,
            'profiles': names, 'renamed': dict(RENAMED),
            'retired': {self.YARN: self.YARN_REPLACEMENT}})
        host = self.machine_host(self.YARN_REPLACEMENT, home)
        record = machine_registry(config, host)
        self.assertNotIn(self.YARN, record['selectable'])
        self.assertEqual(record['retired'], {self.YARN: self.YARN_REPLACEMENT})
        with self.assertRaisesRegex(RuntimeError, self.YARN + ' was retired; select ' + self.YARN_REPLACEMENT):
            render(config, host, self.YARN)
        # A retirement is not a rename: the retired id keeps refusing rather than quietly becoming the
        # configuration that replaced it, which is what keeps a name out of service out of service.
        self.assertEqual(resolve_profile(self.YARN, config, host), self.YARN)
        # And retiring it here is retiring it here. Another machine that kept the same launch, on the same
        # engine, measured on its own cards, still offers it -- which is the whole reason the list moved.
        self.assertIn(self.YARN, configurations_for(machine.CONFIG, machine.HOST))
        for name in names:
            with self.subTest(profile=name):
                self.assertEqual(digest(render(config, self.machine_host(name, home), name)),
                    digest(render(machine.CONFIG, host_for(name), name)),
                    name + ' is the same launch it was; a machine retiring its own configuration does not '
                    'touch another machine\'s or another configuration of its own')

    def test_a_machine_that_has_not_written_down_a_rename_does_not_resolve_it(self):
        # The record replaces what a revision used to state rather than adding to it. That is the point of a
        # record and not a merge: a machine that writes its own answers owns them, and a rename nobody
        # wrote down is a rename this machine does not have.
        config, home = self.home_of()
        host = self.machine_host('qwen27b-q8-pair', home)
        self.assertEqual(machine_registry(config, host)['renamed'], {})
        self.assertEqual(resolve_profile('qwen27b-q8-with-nighttime', config, host), 'qwen27b-q8-with-nighttime')
        with self.assertRaisesRegex(RuntimeError, 'Unknown or retired configuration'):
            render(config, host, 'qwen27b-q8-with-nighttime')
        config, home = self.home_of(record={'schema_version': PROFILES_VERSION, 'profiles': list(SELECTED),
            'renamed': dict(RENAMED)})
        self.assertEqual(render(config, self.machine_host('qwen27b-q8-pair', home), 'qwen27b-q8-with-nighttime'),
            render(machine.CONFIG, host_for('qwen27b-q8-pair'), 'qwen27b-q8-with-nighttime'),
            'written down by the machine, the rename is the rename it was')

    def test_a_machine_states_the_configuration_it_starts_on(self):
        config, home = self.home_of(record={'schema_version': PROFILES_VERSION, 'profiles': list(SELECTED),
            'default_profile': self.TWO_CARD_SOLO})
        self.assertEqual(default_profile(config, self.machine_host(self.TWO_CARD_SOLO, home)),
            self.TWO_CARD_SOLO)
        own = next(name for name in SELECTED if DAISY in profile_file(name)['hosts'])
        self.assertEqual(default_profile(config, self.machine_host(DAISY_PROFILE, home)), own,
            'a default is only a default where its hardware exists: the machine that does not run it '
            'starts on the first configuration of its own')

    def test_two_machines_reading_the_same_source_keep_their_own_homes_and_their_own_answers(self):
        def own(machine_id):
            return [name for name in SELECTED if machine_id in profile_file(name)['hosts']]
        rosalina_config, rosalina_home = self.home_of(names=own(ROSALINA))
        daisy_config, daisy_home = self.home_of(names=own(DAISY))
        rosalina, daisy = self.machine_host('qwen27b-q8-pair', rosalina_home), self.machine_host(DAISY_PROFILE, daisy_home)
        self.assertEqual(configurations_for(rosalina_config, rosalina), tuple(own(ROSALINA)))
        self.assertEqual(configurations_for(daisy_config, daisy), tuple(own(DAISY)))
        self.assertFalse((rosalina_home / (DAISY_PROFILE + '.json')).exists(),
            'a machine keeps the bodies of the configurations it offers, and no others')
        for name, host, config in ((DAISY_PROFILE, rosalina, rosalina_config), ('qwen27b-q8-pair', daisy, daisy_config)):
            with self.subTest(profile=name):
                with self.assertRaisesRegex(RuntimeError, 'Unknown or retired configuration'):
                    render(config, host, name)

    def test_the_source_ships_the_engines_and_no_body_of_a_configuration(self):
        # A configuration is a measurement of one machine -- which cards, which weights, how much of each
        # fit -- so the only thing this checkout may ship is what is the same on every machine: the engines
        # a body may boot, and an example of what a machine has to say about itself. A body that crept back
        # here would be a configuration whose machine is nobody, and a review of one machine's
        # configurations would be a diff of the household's.
        self.assertEqual(sorted(path.name for path in machine.CONFIG.glob('*.json')),
            ['host.example.json', 'host.second-machine.example.json', 'host.shared-vision.example.json',
             'shared.json', 'undervolt.json'],
            'the engines a body may boot, the rung table a launch is measured against, and examples of '
            'what a machine states about itself are the source\'s; everything else in this directory is '
            'somebody\'s measurement')
        # The name list is the shape of the claim; this is the claim. A file that states the models a
        # launch loads, the window it runs with, or which machines it is for, is a body -- and every one
        # of those facts is one machine's answer about its own cards and weights.
        for path in sorted(machine.CONFIG.glob('*.json')):
            with self.subTest(file=path.name):
                stated = read(path)
                for fact in ('models', 'context_tokens', 'hosts', 'artifacts', 'engine'):
                    self.assertNotIn(fact, stated, path.name + ' is shipped with the source and states '
                        + fact + ', which only the machine a configuration runs on can say')
        with self.assertRaisesRegex(RuntimeError, 'keeps no list of configurations'):
            # Asking the checkout -- a host that names no home of its own -- is the question this revision
            # refuses, and the refusal is the recipe.
            configurations_for(machine.CONFIG, {name: setting for name, setting in BASELINE['host'].items()
                if name != 'profiles_dir'})
        for name in SELECTED:
            with self.subTest(profile=name):
                self.assertTrue((machine.HOME / (name + '.json')).is_file(),
                    name + ' is offered by no machine in these tests')


def table_with(**changes):
    """The shipped rung table with its top-level keys edited, in a real directory on disk.

    These numbers get written to a live GPU, so the validator is reached through a file: the part of
    the rule that lives in how the table is found and read is the part worth testing.
    """
    directory = Path(tempfile.mkdtemp()) / 'config'
    shutil.copytree(ROOT / 'config', directory)
    path = directory / 'undervolt.json'
    table = read(path)
    table.update(changes)
    path.write_text(json.dumps(table))
    return directory


class PowerSetFileTests(unittest.TestCase):
    """The set file's own rules, with no controller and no driver in the room.

    A power set is one line per card saying `this card, this rung`, and every rule here exists because
    the line ends up moving hardware: the name is how it is asked for again, and the plan beside a rung
    is the only thing that says *which* card's measurement `sensible` is.
    """
    CARD = 'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c'

    def line(self, **changes):
        entry = {'kind': 'rung', 'rung': 'sensible', 'plan': 'rtx3090',
            'name': 'NVIDIA GeForce RTX 3090', 'witness': {'power': 330, 'offset': 75}}
        entry.update(changes)
        return entry

    def test_a_name_is_one_printable_line_because_it_is_an_id(self):
        self.assertEqual(power_set_name('  night-quiet  '), 'night-quiet')
        self.assertEqual(power_set_name('a' * 40)[:1], 'a')
        for bad in ('', '   ', None, 7, 'two\nlines', 'a\tb', 'x' * 41, 'tab\u0007bell'):
            with self.subTest(name=bad), self.assertRaises(RuntimeError):
                power_set_name(bad)

    def test_stock_is_spelled_the_same_whichever_way_it_is_asked_for(self):
        self.assertEqual(power_set_name('STOCK', purpose='apply'), 'STOCK')
        for purpose in ('save', 'delete'):
            with self.subTest(purpose=purpose), self.assertRaises(RuntimeError) as refused:
                power_set_name('stock', purpose=purpose)
            self.assertIn('every machine', str(refused.exception))
        # A name that differs only in casing is the same name twice, and a save may not do it quietly.
        self.assertRaises(RuntimeError, power_set_name, 'Night', taken={'night': {}})
        self.assertEqual(power_set_name('Night', taken={'night': {}}, overwrite=True), 'Night')

    def test_a_line_is_a_rung_pointer_or_the_word_stock(self):
        entry = power_set_entry(self.CARD, self.line(invented='dropped'))
        self.assertEqual(entry, {'kind': 'rung', 'rung': 'sensible', 'plan': 'rtx3090',
            'name': 'NVIDIA GeForce RTX 3090', 'witness': {'power': 330, 'offset': 75}})
        self.assertNotIn('invented', entry, 'a line keeps keys this release does not know about')
        self.assertEqual(power_set_entry(self.CARD, {'kind': 'stock'}), {'kind': 'stock'})
        self.assertNotIn('rung', power_set_entry(self.CARD, {'kind': 'stock', 'rung': 'safe'}),
            'a stock line carries no rung to be contradicted by')

    def test_a_rung_without_its_plan_is_a_number_looking_for_a_card(self):
        """`sensible` is 330 W on a GA102 and 255 W on an Ada: the plan is the whole meaning."""
        for bad in ({'plan': None}, {'plan': ''}, {'rung': 'extreme'}, {'rung': 'SENSIBLE'},
                {'kind': 'maybe'}, {'kind': None}, self.line(name=7),
                self.line(witness={'power': 'thirty-three ten'})):
            entry = self.line()
            entry.update(bad)
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                power_set_entry(self.CARD, entry)
        no_rung = {key: value for key, value in self.line().items() if key != 'rung'}
        with self.assertRaises(RuntimeError):
            power_set_entry(self.CARD, no_rung)
        for gpu in ('3090', 'GPU-358353dd', '', None):
            with self.subTest(gpu=gpu), self.assertRaises(RuntimeError):
                power_set_entry(gpu, self.line())
        # A witness of nulls is an unread knob, which is honest; a witness of prose is not.
        self.assertEqual(power_set_entry(self.CARD, self.line(witness={'power': None}))['witness'],
            {'power': None, 'offset': None})

    def test_a_set_of_nothing_is_a_name_with_nothing_behind_it(self):
        self.assertEqual(power_set_cards({self.CARD: self.line()})[self.CARD]['rung'], 'sensible')
        for cards in ({}, None, [], {self.CARD: None}):
            with self.subTest(cards=cards), self.assertRaises(RuntimeError):
                power_set_cards(cards)

    def test_the_set_file_is_read_the_way_the_alias_file_is_read(self):
        """Tolerant to read: the page shows these names every five seconds and a comma is not a reason
        to stop drawing the machine. What it says instead is one line naming what it ignored."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sets.json'
            self.assertEqual(read_power_sets(path), ({}, None))  # Absent is the ordinary state.
            path.write_text('{not json')
            sets, note = read_power_sets(path)
            self.assertEqual(sets, {}); self.assertIn('could not be read', note)
            path.write_text('{"sets": "not a map"}')
            sets, note = read_power_sets(path)
            self.assertEqual(sets, {}); self.assertIn('malformed', note)
            atomic_json(path, {'version': 1, 'sets': {
                'quiet-night': {'saved_at': 'today', 'cards': {self.CARD: self.line()}},
                'also-broken': {'cards': {}},
                'half-broken': {'cards': {self.CARD: {'kind': 'sideways'}}}}})
            sets, note = read_power_sets(path)
            # A line that is not a line is dropped; a set left with no usable line is dropped too, so
            # nothing an operator could apply is drawn from a part of the file nobody can read.
            self.assertEqual(sorted(sets), ['quiet-night'])
            self.assertIn('also-broken', note)
            self.assertIn('half-broken', note)

    def test_a_request_is_one_of_three_verbs_and_says_which_card_it_leaves_out(self):
        taken = {'quiet-night': {'cards': {self.CARD: self.line()}}}
        save = power_set_request({'action': 'save', 'name': ' night-quiet ', 'omit': ['3090']},
            taken=taken)
        self.assertEqual((save['action'], save['name'], save['omit']), ('save', 'night-quiet', ['3090']))
        self.assertFalse(save['overwrite'])
        self.assertEqual(power_set_request({'action': 'apply', 'name': 'stock'}, taken=taken)['name'],
            'stock')
        self.assertEqual(power_set_request({'action': 'apply', 'name': 'quiet-night',
            'override': True}, taken=taken)['override'], True)
        self.assertEqual(power_set_request({'action': 'delete', 'name': 'quiet-night'},
            taken=taken)['action'], 'delete')
        for body in ({}, {'action': 'sideways', 'name': 'x'}, {'action': 'save'},
                {'action': 'apply', 'name': 'x', 'gpu': self.CARD},
                {'action': 'apply', 'name': 'x', 'omit': [self.CARD]},
                {'action': 'delete', 'name': 'x', 'omit': 'y'},
                {'action': 'save', 'name': 'x', 'override': 'yes'},
                {'action': 'save', 'name': 'x', 'overwrite': 1},
                {'action': 'save', 'name': 'x', 'omit': self.CARD},
                {'action': 'save', 'name': 'x', 'cards': {self.CARD: self.line()}},
                {'action': 'save', 'name': 'stock'},
                {'action': 'delete', 'name': 'quiet-night', 'taken': 'x'}):
            with self.subTest(body=body), self.assertRaises(RuntimeError):
                power_set_request(body, taken=taken)


class RungTableTests(unittest.TestCase):
    """The undervolt table: what it has to contain, and what it refuses to say."""

    def setUp(self):
        self.table = read_power_registry(ROOT / 'config')
        self.envelope = self.table['envelope']

    def request(self, **body):
        return power_request(body, self.envelope, (100, 350))


    def test_a_rung_may_ask_for_no_clock_lock_at_all(self):
        """`clock_max: null` is a measured state, not a missing number.

        The Turing pair of the 2080 Ti campaign is served by rungs whose whole design is that the
        offset does the work and the clocks stay where the driver put them, because a floor written
        below the top bin costs a multiple of decode on that board. gpucard already writes `-rgc` for
        a want with no clock_max and power.py already omits the flag, so the table has to be able to
        hold the intention for the sake of the next reader who trusts it.
        """
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3080-ti']['rungs']['safe']['clock_max'] = None
        self.assertIs(read_power_registry(table_with(plans=plans))['plans']['rtx3080-ti']['rungs']
            ['safe']['clock_max'], None)

    def test_a_clock_lock_is_still_a_number_or_nothing(self):
        """Zero, `false` and a string are not "no lock": each is somebody meaning something else."""
        for bad in (0, -1, 'none', True):
            plans = copy.deepcopy(self.table['plans'])
            plans['rtx3080-ti']['rungs']['safe']['clock_max'] = bad
            self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        # A real number still has to clear the floor, or the lock pins the card to it.
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3080-ti']['rungs']['safe']['clock_max'] = 210
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
    def test_the_shipped_table_is_the_numbers_the_campaigns_measured(self):
        """A guard on the evidence, not on the shape. These three defaults are the state of the art on
        this hardware as of the campaigns that produced them, and one of them was moved *off* the
        ladder winner on purpose; a silent edit to any of them is a change of policy."""
        plans = self.table['plans']
        self.assertEqual(sorted(plans),
            ['rtx2080-ti', 'rtx3080-ti', 'rtx3090', 'rtx4080-super'])
        self.assertEqual({plan['default'] for plan in plans.values()},
            {'assertive', 'sensible', 'safe'})
        self.assertEqual(plans['rtx3090']['default'], 'sensible')
        self.assertEqual(plans['rtx3090']['rungs']['sensible'],
            {'power': 330, 'clock_max': 1905, 'offset': 75})
        self.assertEqual(plans['rtx3080-ti']['default'], 'assertive')
        # The 4080 SUPER is the one whose recommended rung is not its best-measured rung, and the note
        # that says so is part of the table: without it, the next reader "fixes" the default.
        self.assertEqual(plans['rtx4080-super']['default'], 'safe')
        # Daisy's pair went through the same ladder on 2026-10-26; the Turing rung set is
        # its own measurement, not an Ampere or Ada number translated.
        self.assertEqual(plans['rtx2080-ti']['default'], 'sensible')
        self.assertEqual(plans['rtx2080-ti']['rungs']['sensible'],
            {'power': 220, 'clock_max': None, 'offset': 60})
        self.assertEqual(plans['rtx2080-ti']['rungs']['safe'], {'power': 260, 'clock_max': None, 'offset': 45})
        self.assertEqual(plans['rtx2080-ti']['rungs']['assertive'], {'power': 220, 'clock_max': None, 'offset': 75})
        self.assertIn('stopped', plans['rtx4080-super']['note'])
        self.assertEqual(self.envelope['offset_step'], 15)
        self.assertEqual(self.envelope['offset_max'], 150)
        self.assertEqual(self.envelope['clock_min'], 210)

    def test_a_table_that_cannot_be_trusted_refuses_to_load(self):
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090']['rungs']['sensible']['offset'] = 80
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090']['rungs']['sensible']['offset'] = 300
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090']['default'] = 'aggressive'
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090']['rungs']['aggressive'] = {'power': 300, 'clock_max': 1800, 'offset': 90}
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        plans = copy.deepcopy(self.table['plans'])
        # A rung that undervolts more and asks for more watts is not a rung of this ladder.
        plans['rtx3090']['rungs']['assertive']['power'] = 360
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090']['rungs']['sensible']['clock_max'] = 200
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090']['rungs'].pop('sensible')
        self.assertRaises(RuntimeError, read_power_registry, table_with(plans=plans))
        # An empty table is a state, not a fault: it is what the file looked like before any card had
        # been through the ladder. An envelope that does not say what the driver accepts is not.
        self.assertEqual(read_power_registry(table_with(plans={})), {'version': 1, '_what': read(
            ROOT / 'config' / 'undervolt.json')['_what'], 'envelope': self.envelope, 'plans': {}})
        self.assertRaises(RuntimeError, read_power_registry, table_with(envelope={}))

    def test_an_unmeasured_card_is_refused_by_name_and_told_what_exists(self):
        with self.assertRaises(RuntimeError) as refused:
            power_plan(self.table, 'rtx9090')
        self.assertIn('rtx9090', str(refused.exception))
        self.assertIn('rtx3090', str(refused.exception), 'a refusal for a name that does not exist '
            'names the names that do, which is the only useful thing it can say')
        # A card with no plan at all is the common case on a second machine, and its refusal is a
        # different sentence: nothing was typed wrongly.
        with self.assertRaises(RuntimeError) as refused:
            power_plan(self.table, None)
        self.assertIn('has no undervolt plan', str(refused.exception))
        self.assertIn('reverted to stock', str(refused.exception))
        with self.assertRaises(RuntimeError) as refused:
            power_rung(power_plan(self.table, 'rtx3090'), 'extreme')
        self.assertIn('safe, sensible, assertive', str(refused.exception))

    def test_which_card_runs_which_plan_is_operational_state_and_is_checked_as_such(self):
        self.assertEqual(power_plans({'power_plans': {'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c':
            'rtx3090'}}), {'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c': 'rtx3090'})
        self.assertEqual(power_plans({}), {})
        # `null` is a decision and not a typo: this card is offered no rung even though its model has
        # been through the ladder, which is what one board with a fault on it wants.
        self.assertEqual(power_plans({'power_plans': {
            'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c': None}}),
            {'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c': None})
        # A moniker is how the host script named a card; a deployment settings file is where a full
        # UUID is written, because the whole point is that it names one physical card.
        self.assertRaises(RuntimeError, power_plans, {'power_plans': {'3090': 'rtx3090'}})
        for empty in ('', 0, False, ['rtx3090']):
            with self.subTest(plan=empty):
                self.assertRaises(RuntimeError, power_plans, {'power_plans': {
                    'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c': empty}})

    def test_a_card_is_matched_to_the_plan_measured_for_its_own_model(self):
        """A ladder measures a model of card, and the driver says which model is in the slot.

        This is the rule that lets a machine with no `power_plans` at all — every machine in the house
        until now — show the rungs its cards are already sitting at instead of calling them `custom`.
        It is a match on the model and nothing else, so `RTX 4080` is not a short way of spelling the
        board that has been measured.
        """
        table = self.table
        self.assertEqual(power_plan_for_name(table, 'NVIDIA GeForce RTX 3090'), 'rtx3090')
        self.assertEqual(power_plan_for_name(table, 'NVIDIA GeForce RTX 3080 Ti'), 'rtx3080-ti')
        self.assertEqual(power_plan_for_name(table, 'NVIDIA GeForce RTX 4080 SUPER'), 'rtx4080-super')
        # What an operator typed in `gpu_names` and what the plan calls the silicon both work.
        self.assertEqual(power_plan_for_name(table, 'RTX 4080 SUPER'), 'rtx4080-super')
        self.assertEqual(power_plan_for_name(table, 'NVIDIA GeForce RTX 2080 Ti'), 'rtx2080-ti')
        self.assertEqual(power_plan_for_name(table, 'RTX 3080 Ti (GA102)'), 'rtx3080-ti')
        # A model no ladder has run has no plan, and a nearer model is not an answer.
        self.assertIsNone(power_plan_for_name(table, 'NVIDIA GeForce RTX 4080'))
        self.assertIsNone(power_plan_for_name(table, 'NVIDIA GeForce RTX 3080'))
        self.assertIsNone(power_plan_for_name(table, 'vision'))
        self.assertIsNone(power_plan_for_name(table, None))
        self.assertIsNone(power_plan_for_name(table, ''))
        self.assertEqual(card_model('NVIDIA GeForce RTX 4080 SUPER'), card_model('RTX 4080 SUPER'))
        self.assertNotEqual(card_model('RTX 4080'), card_model('RTX 4080 SUPER'))

    def test_two_plans_cannot_claim_one_model_of_card(self):
        """A card is matched to a plan by its model string, so two plans saying one model is a card
        whose rungs depend on the order a table happens to iterate in."""
        plans = copy.deepcopy(self.table['plans'])
        plans['rtx3090-second'] = {'name': 'RTX 3090 (GA102)', 'arch': 'ampere', 'default': 'safe',
            'rungs': {'safe': {'power': 350, 'clock_max': 1920, 'offset': 45}}}
        with self.assertRaises(RuntimeError) as refused:
            read_power_registry(table_with(plans=plans))
        self.assertIn('rtx3090', str(refused.exception))
        self.assertIn('both the plan', str(refused.exception))
        # A second plan for another model still loads, which is the case this rule has to leave alone.
        plans.pop('rtx3090-second')
        plans['rtx4000'] = {'name': 'RTX 4000 SFF Ada (AD104)', 'arch': 'ada', 'default': 'safe',
            'rungs': {'safe': {'power': 70, 'clock_max': 1560, 'offset': 45}}}
        self.assertEqual(sorted(read_power_registry(table_with(plans=plans))['plans']),
            ['rtx2080-ti', 'rtx3080-ti', 'rtx3090', 'rtx4000', 'rtx4080-super'])

    def test_a_write_names_a_card_and_one_kind_of_asking_and_nothing_else(self):
        card = 'GPU-358353dd-5933-1dc6-ac0d-e1189b063e4c'
        self.assertEqual(self.request(gpu=card, action='apply', rung='safe')['rung'], 'safe')
        self.assertEqual(self.request(gpu=card, action='revert')['action'], 'revert')
        custom = self.request(gpu=card, action='custom', power=300, clock_max=1800, offset=80)
        self.assertEqual((custom['power'], custom['offset'], custom['offset_rounded']),
            (300, 75, True))
        for body in [{'gpu': card}, {'gpu': card, 'action': 'apply'},
                {'gpu': card, 'action': 'apply', 'rung': 'safe', 'power': 300},
                {'gpu': card, 'action': 'custom', 'power': 300},
                {'gpu': card, 'action': 'custom', 'power': 300, 'clock_max': 200, 'offset': 75},
                {'gpu': card, 'action': 'custom', 'power': 300, 'clock_max': 1800, 'offset': 75,
                    'clock_min': 210},
                {'gpu': '3090', 'action': 'revert'},
                {'gpu': card, 'action': 'revert', 'override': 'yes'},
                {'gpu': card, 'action': 'read', 'rung': 'safe'}]:
            with self.subTest(body=body):
                self.assertRaises(RuntimeError, self.request, **body)
