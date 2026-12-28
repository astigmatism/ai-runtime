"""Synthetic cards, model files and IDs. No Docker or machine state needed."""

import copy
import itertools
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from runtime import config, recipe, recipes

CONFIG = Path(__file__).resolve().parents[1] / 'config'
ENGINE = 'strata-q4-e654c31512de'


def artifact(path, target=None):
    item = dict(path=path, sha256='0' * 64, bytes=10)
    if target:
        item['target'] = target
    return item


class RecipeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.home = self.state / 'profiles'
        (self.home / 'library').mkdir(parents=True)
        self.inventory = {
            key: dict(uuid=f'GPU-{i:08x}-1234-1234-1234-123456789012', name='GPU ' + key, arch='86')
            for i, key in enumerate('abcde')
        }
        bus = [card['uuid'] for card in self.inventory.values()]
        self.host = dict(
            host_id='test',
            model_root=str(self.state / 'models'),
            profiles_dir=str(self.home),
            bus_order=bus,
            uid=1000,
            gid=1000,
            gpu_ids={'daytime': bus[:2], 'nighttime': bus[2:4]},
            vision_gpu_id=bus[4],
        )
        self.shared = config.read(CONFIG / 'shared.json')
        source = '/weights/test-00001-of-00002.gguf'
        variant = dict(
            engine=ENGINE,
            quantization='Q5',
            family='qwen4',
            source=source,
            layers=40,
            workspace='demo/data',
            artifacts=[
                artifact('model/first.gguf', source),
                artifact('model/second.gguf', '/weights/test-00002-of-00002.gguf'),
                artifact('model/vision.gguf', '/weights/vision.gguf'),
            ],
            prepared=[
                artifact('demo/data/' + p)
                for p in ('pack/index.txt', 'pack/dense.bin', 'pack/tokenizer/config.json')
            ],
            server=dict(exe='/opt/strata/engine/strata', tokenizer='/data/pack/tokenizer'),
            vision=dict(exe='/opt/strata/engine/strata-vision', mmproj='/weights/vision.gguf', model=source),
            pack='/data/pack',
            native=source,
            catalog=dict(
                backend_url='http://demo:8080', backend_kind='strata', capability_profile={'nsfw': False}
            ),
            container=dict(read_only=False, environment={}),
        )
        self.variant = variant
        self.lib = dict(
            schema_version=2,
            inventory=self.inventory,
            tables={},
            drafts={},
            extensions={},
            models={'demo': {'variants': {'Q5': variant}}},
        )
        self.service = dict(
            id='engine-a',
            model='demo',
            quantization='Q5',
            host_port=18001,
            placement=dict(text=['a', 'c'], vision='e'),
        )
        self.data = dict(schema_version=2, id='trial', hosts=['test'], services=[self.service])
        self.registry = dict(schema_version=1, profiles=['trial'], default_profile='trial')
        self.save()

    def save(self):
        for path, data in [
            ('trial.json', self.data),
            ('library/index.json', self.lib),
            ('registry.json', self.registry),
        ]:
            (self.home / path).write_text(json.dumps(data))

    def compile(self):
        return recipe.compile_recipe(self.data, self.lib, self.host, self.shared)

    def render(self):
        self.save()
        return config.render(CONFIG, self.host, 'trial')

    def test_all_physical_subsets_and_vision(self):
        for n in range(1, 6):
            for subset in itertools.combinations('edcba', n):
                for vision in (None, 'a', 'e'):
                    with self.subTest(subset=subset, vision=vision):
                        self.service['placement'] = dict(text=list(subset), vision=vision)
                        plan = self.compile()['_plan']
                        self.assertEqual(
                            [plan['reserved'][i] for i in plan['indices']],
                            [self.inventory[c]['uuid'] for c in subset],
                        )
                        self.assertEqual(
                            len(plan['reserved']), len(set(subset) | ({vision} if vision else set()))
                        )
                        if vision:
                            self.assertEqual(
                                plan['reserved'][plan['vision_index']], self.inventory[vision]['uuid']
                            )

    def test_render_order_defaults_and_reversibility(self):
        a = self.render()
        cfg = a['compose']['services']['engine-a']
        self.assertEqual(recipe.decode(cfg['environment']['AI_RUNTIME_PLAN'])['gpu'], [0, 1])
        self.assertEqual(a['catalog']['context_length'], 131072)
        self.assertEqual(len(a['artifacts']), 6)
        self.service.update(
            placement=dict(text=['e', 'a', 'b'], layer_counts=[10, 12, 18]),
            kv=dict(format='fp16', resident_tokens=4096),
        )
        b = self.render()
        plan = b['manifest']['services'][0]['recipe']
        self.assertEqual(plan['indices'], [2, 0, 1])
        self.assertEqual(plan['split'], '10,22')
        self.assertEqual(b['catalog']['input_modalities'], ['text'])
        self.assertNotEqual(a['config_sha256'], b['config_sha256'])
        self.service.update(placement=dict(text=['a', 'c'], vision='e'))
        del self.service['kv']
        self.assertEqual(a, self.render())

    def test_multi_service_and_shared_vision(self):
        second = copy.deepcopy(self.variant)
        second['quantization'] = 'Q6'
        second['workspace'] = 'second'
        for item in second['prepared']:
            item['path'] = item['path'].replace('demo/data/', 'second/')
        self.lib['models']['second'] = {'variants': {'Q6': second}}
        self.service['placement']['text'] = ['a', 'b', 'c']
        other = dict(
            id='engine-b',
            model='second',
            quantization='Q6',
            host_port=18002,
            placement=dict(text=['d'], vision='e'),
        )
        self.data['services'].append(other)
        bundle = self.render()
        self.assertEqual(len(bundle['compose']['services']), 2)
        self.assertTrue(all(m['vision_gpu_shared'] for m in bundle['catalog']['models']))
        other['placement']['text'] = ['c']
        with self.assertRaisesRegex(RuntimeError, 'Duplicate text GPU'):
            self.compile()

    def test_unsupported_and_conflicting_inputs(self):
        for edits in [
            dict(placement=dict(text=['a', 'a'])),
            dict(placement=dict(text=['f'])),
            dict(placement=dict(text=['a', 'b'], layer_counts=[1, 2])),
            dict(context=dict(tokens=0)),
            dict(context=dict(tokes=1)),
            dict(quantization='missing'),
            dict(extensions={'new': True}),
            dict(draft=dict(depth=4)),
            dict(engram=dict(placement='locked_ram')),
            dict(kv=dict(format='unknown')),
            dict(prefill_tokens=True),
            dict(mystery=1),
        ]:
            with self.subTest(edits=edits), patch.dict(self.service, edits), self.assertRaises(RuntimeError):
                self.compile()
        self.variant['prepared'].pop(0)
        with self.assertRaisesRegex(RuntimeError, 'Incomplete pack'):
            self.compile()

    def test_typed_extensions_and_live_validation(self):
        rule = dict(flag='--future', type='int', min=0, max=5)
        self.lib['extensions'][ENGINE] = {'future': rule}
        self.service['extensions'] = {'future': 5}
        plan = self.compile()['_plan']
        args = plan['server']['args'] + ['--layer-split', 'auto']
        self.assertIn('--future', args)
        recipe.verify_process(plan, args, '0,1', '2')
        for argv, cuda, vision in [
            (args, '1,0', '2'),
            (args, '0,1', '1'),
            (['fp16' if x == 'int8' else x for x in args], '0,1', '2'),
            (['4' if x == '5' else x for x in args], '0,1', '2'),
        ]:
            with self.assertRaises(RuntimeError):
                recipe.verify_process(plan, argv, cuda, vision)
        self.service['extensions']['future'] = 6
        with self.assertRaises(RuntimeError):
            self.compile()
        rule['flag'] = '--kv'
        with self.assertRaisesRegex(RuntimeError, 'Conflicting'):
            self.compile()

    def test_activation_is_bound_to_preview_and_rolled_back_on_failure(self):
        directory = self.state / 'recipe-candidate-test'
        directory.mkdir()
        c = Mock(state=self.state, host=self.host, config_dir=CONFIG, revision='revision')
        c.load.return_value = dict(
            revision='revision', bundle=dict(profile='trial', config_sha256='previous')
        )
        c._transition_locked.side_effect = RuntimeError('backend rejected')
        bundles = {'trial': self.render()}
        expected = recipes.fingerprint(c, directory, bundles)
        with (
            patch.object(recipes, 'preview', return_value=bundles),
            patch.object(recipes, 'exchange') as swap,
        ):
            with self.assertRaisesRegex(RuntimeError, 'Preview changed'):
                recipes.install(c, directory, 'old')
            swap.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'backend rejected'):
                recipes.install(c, directory, expected)
            self.assertEqual(swap.call_count, 2)
            c.prepare.assert_called_once_with(bundles['trial'])
            # The transition is bound to an operation receipt and reports its phases, so the CLI's
            # inert defaults now travel with it. What this test is about is that the configuration
            # that was active is the one asked for, and that it was asked for exactly once.
            self.assertEqual(c._transition_locked.call_args.args, ('trial',))
            self.assertIsNone(c._transition_locked.call_args.kwargs['operation_id'])

    def test_a_configuration_is_read_as_the_text_this_machine_stores(self):
        # The point of reading a body is to edit it, so what comes back is the stored text and not a
        # re-rendering: re-serialising would silently normalise a machine's own document and show the
        # operator something this revision wrote rather than what the machine keeps.
        c = Mock(config_dir=CONFIG, host=self.host)
        name, text = recipes.read_body(c, 'trial')
        self.assertEqual(name, 'trial')
        self.assertEqual(json.loads(text), self.data)
        self.assertEqual(text, (self.home / 'trial.json').read_text())
        # A renamed configuration is still the configuration the page offered a moment ago, so the old
        # id resolves rather than refusing -- and resolves to the body it names.
        self.registry['renamed'] = {'old-trial': 'trial'}
        self.save()
        self.assertEqual(recipes.read_body(c, 'old-trial'), (name, text))

    def test_a_configuration_this_host_does_not_offer_is_refused_as_such_and_not_as_broken(self):
        # The surface that reads a body has to tell "there is no such configuration here" apart from
        # "this machine could not read the one you asked for", because one is the caller's question to
        # answer and the other is a fault of the machine. Matching on the words of a refusal is how
        # those two come to be confused, so it is a type and not a sentence.
        c = Mock(config_dir=CONFIG, host=self.host)
        with self.assertRaises(recipes.NotOffered) as raised:
            recipes.read_body(c, 'no-such-configuration')
        self.assertIn('no-such-configuration', str(raised.exception))
        # Another machine's configuration is not offered here either, however much it resembles one.
        self.data['hosts'] = ['somewhere-else']
        self.save()
        with self.assertRaises(recipes.NotOffered):
            recipes.read_body(c, 'trial')

    def test_a_hand_edit_is_refused_for_the_rule_it_broke(self):
        for text, expected in [
                ('{oops', 'not JSON'),
                ('[1, 2]', 'JSON object'),
                (json.dumps({**self.data, 'id': 'other'}), 'calls itself other'),
                (json.dumps({k: v for k, v in self.data.items() if k != 'id'}), 'states no id'),
                (json.dumps({**self.data, 'schema_version': 3}), 'Unknown recipe version'),
                (json.dumps({**self.data, 'services': []}), 'at least one service')]:
            with self.subTest(text=text[:40]):
                self.assertIn(expected, recipes.check_edit('trial', text))
        # An edit that changes nothing at all is not a refusal, and neither is one that changes a
        # field only the install can judge: those are the install's to accept or refuse.
        self.assertIsNone(recipes.check_edit('trial', json.dumps(self.data)))
        self.assertIsNone(recipes.check_edit('trial', json.dumps({**self.data, 'variant_label': 'x'})))

    def test_a_refusal_of_a_hand_edit_names_no_path_because_it_is_shown_verbatim(self):
        # The page puts this sentence beside the text that broke it, so it has to be safe to show. A
        # refusal carrying the state directory tells a browser where this machine keeps its decisions,
        # which is the one thing the status API is careful never to do.
        for text in ('{oops', '[1, 2]', 'null', json.dumps({**self.data, 'id': 'other'}),
                json.dumps({**self.data, 'schema_version': 3})):
            with self.subTest(text=text[:40]):
                refusal = recipes.check_edit('trial', text)
                self.assertNotIn(str(self.state), refusal)
                self.assertNotIn(str(CONFIG), refusal)
                self.assertNotIn(str(self.host['model_root']), refusal)

    def controller_for_edit(self, transition=None):
        c = Mock(state=self.state, host=self.host, config_dir=CONFIG, revision='revision')
        c.load.return_value = dict(
            revision='revision', bundle=dict(profile='trial', config_sha256='previous'))
        if transition is None:
            c._transition_locked.return_value = {'profile': 'trial'}
        else:
            c._transition_locked.side_effect = transition
        return c

    def test_a_hand_edit_lands_and_leaves_no_candidate_behind(self):
        c = self.controller_for_edit()
        before = recipes.read_body(c, 'trial')[1]
        edited = json.dumps({**self.data, 'variant_label': 'hand edited'}, indent=2)
        recorded = []
        self.assertEqual(recipes.edit(c, 'trial', edited, record=recorded.append), {'profile': 'trial'})
        # The machine now keeps what was saved, and the transaction ran for the configuration that
        # was active -- which is what makes saving a serving configuration a redeploy.
        self.assertEqual(json.loads(recipes.read_body(c, 'trial')[1])['variant_label'], 'hand edited')
        self.assertEqual(c._transition_locked.call_args.args, ('trial',))
        # The way back was recorded before anything was exchanged, so a crash between the swap and the
        # end of the transaction still has it.
        self.assertEqual(recorded[0]['before'], before)
        self.assertEqual(recorded[0]['profile'], 'trial')
        # And nothing is left standing: a state directory that accumulates a directory per edit stops
        # describing itself as honestly as it does.
        self.assertEqual(sorted(path.name for path in self.state.glob('recipe-candidate-*')), [])

    def test_a_hand_edit_that_fails_puts_the_body_back_and_leaves_nothing_behind(self):
        # The rollback the page promises: a save that does not come back leaves the machine holding
        # the body it had, and not a verified launch described by a document nobody checked.
        c = self.controller_for_edit(RuntimeError('backend rejected'))
        before = recipes.read_body(c, 'trial')[1]
        edited = json.dumps({**self.data, 'variant_label': 'hand edited'}, indent=2)
        recorded = []
        with self.assertRaisesRegex(RuntimeError, 'backend rejected'):
            recipes.edit(c, 'trial', edited, record=recorded.append)
        self.assertEqual(recipes.read_body(c, 'trial')[1], before)
        self.assertEqual(sorted(path.name for path in self.state.glob('recipe-candidate-*')), [])

    def test_a_hand_edit_refused_before_the_exchange_never_touches_the_machine(self):
        # A body that parses, calls itself what its file is named, and still does not render is
        # refused by the preview, which runs before anything is exchanged. Nothing is drained, nothing
        # is swapped, and no candidate is left behind -- the machine is exactly as it was.
        c = self.controller_for_edit()
        before = recipes.read_body(c, 'trial')[1]
        # The defect is in what the operator submitted, not in what the machine keeps: a port the
        # renderer cannot use, which `check_edit` has no reason to catch and the install does.
        broken = json.loads(before)
        broken['services'][0]['host_port'] = 'not-a-number'
        recorded = []
        with self.assertRaises(RuntimeError):
            recipes.edit(c, 'trial', json.dumps(broken, indent=2), record=recorded.append)
        self.assertEqual(recipes.read_body(c, 'trial')[1], before)
        self.assertEqual(sorted(path.name for path in self.state.glob('recipe-candidate-*')), [])
        # And the transaction never ran, because the exchange never happened.
        c._transition_locked.assert_not_called()

    def test_migrate_and_replay_without_saved_server_settings(self):
        legacy = self.compile()
        del legacy['_plan'], legacy['_services'], legacy['_engine']
        legacy['container']['environment']['STRATA_ALLOWED_HOSTS'] = 'engine-a'
        legacy['models'] = ['trial']
        root = Path(self.host['model_root']) / 'demo/data'
        (root / 'pack/tokenizer').mkdir(parents=True)
        (root / 'config').mkdir()
        (root / 'pack/tokenizer/tokenizer.json').write_text('{}')
        (root / 'pack/dense.bin').write_bytes(b'dense')
        (root / 'pack/index.txt').write_bytes(b'index')
        (root / 'pack/native_experts.txt').write_text(''.join(f'{i} row\n' for i in range(40)))
        config = root / 'config/strata-qwen4-q5.json'
        config.write_text(
            json.dumps(
                dict(
                    exe='stale',
                    tokenizer='/data/pack/tokenizer',
                    gpu=[8, 9],
                    layer_split='23',
                    args=[
                        '--pack',
                        '/data/pack',
                        '--native',
                        self.variant['source'],
                        '--kv',
                        'fp16',
                        '--max-context',
                        '4096',
                        '--prefill',
                        '1024',
                        '--host-core',
                        'last',
                    ],
                )
            )
        )
        (self.home / 'trial.json').write_text(json.dumps(legacy))
        dest = self.state / 'recipe-candidate-migration'
        recipes.convert(
            CONFIG, self.host, dest, self.inventory, {ENGINE: dict(engine='/opt/strata/engine/strata')}
        )
        config.unlink()
        plan = recipes.preview(CONFIG, self.host, dest)['trial']['manifest']['services'][0]['recipe']
        self.assertEqual(plan['indices'], [0, 1])
        self.assertEqual(plan['split'], 'auto')
        self.assertIn('int8', plan['server']['args'])
        self.assertIn('--host-core', plan['server']['args'])
        self.assertIn('1024', plan['server']['args'])
        self.assertIn('131072', plan['server']['args'])

    def test_quantization_and_stage_order_survive_a_b_a(self):
        self.lib['models']['demo']['variants']['Q6'] = copy.deepcopy(self.variant)
        b = self.lib['models']['demo']['variants']['Q6']
        self.service['quantization'] = 'Q6'
        with self.assertRaisesRegex(RuntimeError, 'Quantization differs'):
            self.compile()
        b['quantization'] = 'Q6'
        b['artifacts'][0].update(path='model/other.gguf', sha256='1' * 64)
        alternate = self.render()
        self.service['quantization'] = 'Q5'
        original = self.render()
        self.assertNotEqual(alternate['config_sha256'], original['config_sha256'])
        self.service['quantization'] = 'Q6'
        self.assertEqual(alternate, self.render())
        self.host['bus_order'].reverse()
        self.assertEqual(self.compile()['_plan']['indices'], [2, 1])

    def test_pin_and_detect_stale_candidate(self):
        root = Path(self.host['model_root'])
        (root / 'model').mkdir(parents=True)
        (root / 'model/first.gguf').write_bytes(b'hello')
        self.variant['artifacts'][0].pop('sha256')
        self.variant['artifacts'][0].pop('bytes')
        self.save()
        before = recipes.snapshot(self.home)
        recipes.pin_missing(self.host, self.home)
        self.assertNotEqual(before, recipes.snapshot(self.home))
        self.assertEqual(recipes.preview(CONFIG, self.host, self.home)['trial']['artifacts'][0]['bytes'], 5)


DSV41_IMAGE = 'sha256:' + 'd' * 64
DSV41_EXE = '/opt/strata/components/shapes/dsv41/engine/0.1.94-linux-x86_64-cuda-cuda13/strata-dsv41'


class Dsv41RecipeTests(unittest.TestCase):
    """The DeepSeek-V4.1-Flash-1214 family renders its own argv: a strict-argparse engine that
    loads the GGUF shards directly, reads pictures through its own tower, and drafts with a single
    DSpark GGUF. None of the packed-engine vocabulary (--pack, --native, --ple-gguf, --mtp, --spec,
    --kv-resident) reaches its command line."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.home = self.state / 'profiles'
        (self.home / 'library').mkdir(parents=True)
        self.inventory = {
            key: dict(uuid=f'GPU-{i:08x}-1234-1234-1234-123456789012', name='GPU ' + key, arch='86')
            for i, key in enumerate('abcde')
        }
        bus = [card['uuid'] for card in self.inventory.values()]
        self.host = dict(
            host_id='test',
            model_root=str(self.state / 'models'),
            profiles_dir=str(self.home),
            bus_order=bus,
            uid=1000,
            gid=1000,
            gpu_ids={'daytime': bus[:2], 'nighttime': bus[2:4]},
            vision_gpu_id=bus[4],
        )
        self.shared = config.read(CONFIG / 'shared.json')
        source = '/weights/test-00001-of-00002.gguf'
        variant = dict(
            engine='strata-dsv41-pin',
            quantization='IQ2_XS',
            family='deepseek41',
            source=source,
            layers=40,
            workspace='demo/data',
            table_target='/weights/table.gguf',
            engram='table-demo',
            draft='dspark-demo',
            artifacts=[
                artifact('model/first.gguf', source),
                artifact('model/second.gguf', '/weights/test-00002-of-00002.gguf'),
                artifact('model/vision.gguf', '/weights/vision.gguf'),
                artifact('model/tokenizer.json', '/weights/tokenizer/tokenizer.json'),
            ],
            prepared=[],
            server=dict(
                exe=DSV41_EXE,
                cwd='/opt/strata/terminal',
                tokenizer='/weights/tokenizer',
                model_name='deepseek-v4.1-flash-demo',
                arch='deepseek41',
                lib_dirs=[],
                log='/data/strata-engine.log',
                port=8080,
                host='0.0.0.0',
                drafting='on',
                own_gguf_dir='/weights',
            ),
            vision=dict(exe=DSV41_EXE, mmproj='/weights/vision.gguf', model=source),
            pack='/weights',
            native=source,
            flags=dict(kv_formats=['int8', 'fp16'], draft_style='native'),
            options={'--kv-streaming': 'auto', '--host': '0.0.0.0', '--port': '8080'},
            catalog=dict(
                backend_url='http://demo:8080', backend_kind='strata', capability_profile={'nsfw': False}
            ),
            container=dict(
                read_only=False,
                environment={},
                mem_limit='120g',
                memswap_limit='120g',
            ),
        )
        self.variant = variant
        self.lib = dict(
            schema_version=2,
            inventory=self.inventory,
            tables={'table-demo': dict(file=artifact('model/table.gguf', '/weights/table.gguf'),
                                       family='deepseek41', target='/weights/table.gguf')},
            drafts={'dspark-demo': dict(family='deepseek41', target='/weights',
                                        artifacts=[artifact('model/dspark.gguf', '/weights/dspark.gguf')])},
            extensions={},
            engines={'strata-dsv41-pin': dict(
                adapter='strata-q4-e654c31512de',
                tag='local/strata:0.2.42-dsv41-cuda13-runtime',
                image_id=DSV41_IMAGE,
                revision='64056e7d70b1a39ab2a69bb5bb33896e881a7bfd',
                cuda_architectures=['75', '86', '89'],
                reasoning_close_retry=dict(
                    image_id=DSV41_IMAGE,
                    why='Overlay rebuilt from the same entry point; the receipt is about the '
                        'entry point bytes, verified at image build.',
                ),
            )},
            models={'demo': {'variants': {'IQ2_XS': variant}}},
        )
        self.service = dict(
            id='engine-a',
            model='demo',
            quantization='IQ2_XS',
            host_port=18001,
            placement=dict(text=['a', 'c'], vision='e'),
            context=dict(tokens=131072, slots=1, rope_scaling='none'),
            kv=dict(format='int8', resident_tokens=32768),
            prefill_tokens=2048,
            vram_reserve_mib=3072,
            sampling='thinking',
            engram=dict(artifact='table-demo', placement='locked_ram', stage_in_tmpfs=True),
            draft=dict(runtime='dspark-demo', depth=3),
        )
        self.data = dict(schema_version=2, id='trial', hosts=['test'], services=[self.service])
        self.registry = dict(schema_version=1, profiles=['trial'], default_profile='trial')
        self.save()

    def save(self):
        for path, data in [
            ('trial.json', self.data),
            ('library/index.json', self.lib),
            ('registry.json', self.registry),
        ]:
            (self.home / path).write_text(json.dumps(data))

    def compile(self):
        return recipe.compile_recipe(self.data, self.lib, self.host, self.shared)

    def render(self):
        self.save()
        return config.render(CONFIG, self.host, 'trial')

    def engine_argv(self, plan):
        """What the pinned image's argument builder returns for this plan: the plan's args with
        the kind adapter's engram/dspark/vision wiring appended, as serve/dsv41_kind.py builds it."""
        args = list(plan['server']['args'])
        if plan['vision'] is not None:
            args += ['--mmproj', plan['server']['dsv41_mmproj'], '--vision-mode', 'gpu', '--vision-resident']
        return args

    def test_the_family_renders_its_own_argv(self):
        compiled = self.compile()
        plan = compiled['_plan']
        args = plan['server']['args']
        self.assertEqual(args[:2], ['--model', self.variant['source']])
        for flag in ('--pack', '--native', '--native-dense-gguf', '--ple-gguf', '--ple-io',
                     '--mtp', '--spec', '--spec-min-p', '--kv-resident', '--expert-cache',
                     '--prefill', '--vram-reserve-mib', '--kv', '--vision',
                     '--conversation-cache-mib', '--conversation-cache-min-tokens'):
            self.assertNotIn(flag, args, flag + ' reached the dsv41 engine argv')
        for flag, value in (
            ('--engram', '/weights/table.gguf'),
            ('--dspark-gguf', '/weights/dspark.gguf'),
            ('--dspark-block', '3'),
            ('--prefill-chunk', '2048'),
            ('--reserve-mib', '3072'),
            ('--max-context', '131072'),
            ('--layer-split', 'auto'),
        ):
            self.assertIn(flag, args)
            self.assertEqual(args[args.index(flag) + 1], value, flag)
        # The vision card joins the engine's visible set and leads it: the engine places its own
        # picture tower on its first device, in a stated order the serve layer must not reorder.
        self.assertEqual(plan['server']['gpu'], [plan['vision_index'], *plan['indices']])
        self.assertEqual(plan['server']['gpu_order'], 'as_given')
        self.assertEqual(plan['server']['dsv41_mmproj'], '/weights/vision.gguf')
        self.assertEqual(plan['server']['dsv41_vision_device'], 'gpu')
        self.assertNotIn('vision', plan['server'])
        # The table stays a declared --ple-gguf setting: tmpfs staging and the residency check
        # anchor on it, and the render contract requires it for locked RAM.
        self.assertEqual(compiled['arguments']['--ple-gguf'], '/weights/table.gguf')
        # A stated cache setting remains a declared setting on dsv41 too; it just never reaches
        # an argv this engine would refuse.
        self.assertEqual(compiled['arguments']['--conversation-cache-mib'], 'off')
        self.assertEqual(compiled['require_ple_ram'], True)
        self.assertEqual(compiled['ple_tmpfs'], True)
        self.assertEqual(plan['draft_target'], '/weights/dspark.gguf')
        self.assertEqual(plan['engram'], 'table-demo')

    def test_the_catalog_names_the_dspark_drafter(self):
        bundle = self.render()
        entry, = bundle['catalog']['models']
        self.assertEqual(entry['mtp']['type'], 'dspark-3')
        self.assertTrue(entry['mtp']['enabled'])
        self.assertEqual(entry['input_modalities'], ['text', 'image'])
        self.assertTrue(entry['capability_profile']['speculative'])
        self.assertTrue(entry['capability_profile']['vision'])

    def test_the_rendered_launch_carries_the_dsv41_settings(self):
        bundle = self.render()
        cfg = bundle['compose']['services']['engine-a']
        decoded = recipe.decode(cfg['environment']['AI_RUNTIME_PLAN'])
        self.assertEqual(decoded['arch'], 'deepseek41')
        self.assertEqual(decoded['dsv41_vision_device'], 'gpu')
        # The pinned image replaces the adapter's own, and the pin's receipt answers for it.
        self.assertEqual(cfg['image'], 'local/strata:0.2.42-dsv41-cuda13-runtime')
        self.assertEqual(cfg['environment']['REASONING_CLOSE_RETRY'], 'off')
        self.assertEqual(cfg['environment']['PLE_GGUF'], '/weights/table.gguf')
        self.assertTrue(cfg['tmpfs'][-1].startswith('/weights:rw,'))
        # The whole reserved set is visible to the container; the engine's own child placement
        # narrows it, which is the plan's job and not this one.
        self.assertEqual(cfg['environment']['CUDA_VISIBLE_DEVICES'], '0,1,2')

    def test_a_pin_without_a_receipt_still_answers_for_its_own_image(self):
        # The receipt is a render-time contract, so each of these renders the whole machine.
        del self.lib['engines']['strata-dsv41-pin']['reasoning_close_retry']
        with self.assertRaisesRegex(RuntimeError, 'matching.*receipt'):
            self.render()
        # A receipt naming another image is not a statement about this one.
        self.lib['engines']['strata-dsv41-pin']['reasoning_close_retry'] = dict(
            image_id='sha256:' + 'e' * 64, why='Rebuilt from the same overlay.')
        with self.assertRaisesRegex(RuntimeError, 'matching.*receipt'):
            self.render()
        # A receipt without a stated reason is not a receipt.
        self.lib['engines']['strata-dsv41-pin']['reasoning_close_retry'] = dict(image_id=DSV41_IMAGE)
        with self.assertRaisesRegex(RuntimeError, 'needs a why'):
            self.render()
        # And the recorded receipt for the pinned image renders, on or off.
        self.lib['engines']['strata-dsv41-pin']['reasoning_close_retry'] = dict(
            image_id=DSV41_IMAGE, why='Overlay rebuilt from the same entry point.',
            entrypoint_sha256='8' * 64)
        self.service['reasoning_close_retry'] = True
        bundle = self.render()
        self.assertEqual(bundle['compose']['services']['engine-a']['environment']['REASONING_CLOSE_RETRY'], 'on')

    def test_live_verification_holds_the_dsv41_argv(self):
        plan = self.compile()['_plan']
        argv = self.engine_argv(plan)
        cuda = ','.join(str(i) for i in plan['server']['gpu'])
        recipe.verify_process(plan, argv, cuda)
        tampered = list(argv)
        tampered[tampered.index('--dspark-block') + 1] = '4'
        with self.assertRaises(RuntimeError):
            recipe.verify_process(plan, tampered, cuda)
        tampered = list(argv)
        tampered[tampered.index('--vision-mode') + 1] = 'cpu'
        with self.assertRaises(RuntimeError):
            recipe.verify_process(plan, tampered, cuda)
        tampered = [a for a in argv if a != '--mmproj' and a != '/weights/vision.gguf']
        with self.assertRaises(RuntimeError):
            recipe.verify_process(plan, tampered, cuda)
        tampered = list(argv)
        tampered[tampered.index('--engram') + 1] = '/weights/other.gguf'
        with self.assertRaises(RuntimeError):
            recipe.verify_process(plan, tampered, cuda)
        # The visible set must be the reserved cards, not a subset of them.
        with self.assertRaises(RuntimeError):
            recipe.verify_process(plan, argv, ','.join(str(i) for i in plan['indices']))

    def test_the_probe_finds_the_dsv41_engine(self):
        import contextlib
        import io
        import os

        def probe(root):
            buffer = io.StringIO()
            with patch.dict(os.environ, {'STRATA_PROBE_PROC': str(root)}), contextlib.redirect_stdout(buffer):
                exec(compile(recipe.PROBE, '<probe>', 'exec'), {})
            return json.loads(buffer.getvalue())

        root = self.state / 'proc'
        engine = root / '42'
        engine.mkdir(parents=True)
        (engine / 'comm').write_text('strata-dsv41\n')
        (engine / 'cmdline').write_bytes(
            b'/opt/strata/components/shapes/dsv41/engine/0.1.94-linux-x86_64-cuda-cuda13/strata-dsv41'
            b'\0--serve\0--model\0/weights/test-00001-of-00002.gguf\0'
        )
        (engine / 'environ').write_bytes(b'CUDA_VISIBLE_DEVICES=4,0,2\0OTHER=1\0')
        found = probe(root)
        self.assertIn('--serve', found['argv'])
        self.assertIn('--model', found['argv'])
        self.assertEqual(found['cuda'], '4,0,2')
        # An engine that is not serving (a one-shot picture encode) is not the child to verify.
        (engine / 'cmdline').write_bytes(b'/opt/strata/strata-dsv41\0--encode-image\0x.rgb\0')
        self.assertEqual(probe(root), {})
        # The packed engine is still found the way it always was.
        packed = root / '43'
        packed.mkdir()
        (packed / 'comm').write_text('strata\n')
        (packed / 'cmdline').write_bytes(b'strata\0--serve\0--pack\0/weights\0')
        (packed / 'environ').write_bytes(b'CUDA_VISIBLE_DEVICES=0,1\0')
        found = probe(root)
        self.assertIn('--pack', found['argv'])
        self.assertEqual(found['cuda'], '0,1')

    def test_the_expert_cache_off_switch_is_a_bare_flag(self):
        self.service['expert_cache'] = 0
        compiled = self.compile()
        plan = compiled['_plan']
        args = plan['server']['args']
        at = args.index('--no-expert-cache')
        # The engine's switch takes no value: the next flag follows it, never a number.
        self.assertTrue(args[at + 1].startswith('--'), args[at + 1])
        argv = self.engine_argv(plan)
        cuda = ','.join(str(i) for i in plan['server']['gpu'])
        recipe.verify_process(plan, argv, cuda)
        # The switch's presence is the setting, checked as such.
        without = [a for a in argv if a != '--no-expert-cache']
        with self.assertRaises(RuntimeError):
            recipe.verify_process(plan, without, cuda)

    def test_dsv41_refusals_name_the_rule(self):
        for edits, expected in (
            (dict(draft=dict(runtime='dspark-demo', depth=3, min_p=0.5)), 'confidence floor'),
            (dict(expert_cache=5), 'on or off only'),
            (dict(context=dict(tokens=131072, slots=1, rope_scaling='yarn', scale=2.0,
                               original_tokens=65536)), 'own RoPE scaling'),
        ):
            with self.subTest(edits=edits):
                service = {**self.service, **edits}
                data = dict(self.data, services=[service])
                with self.assertRaisesRegex(RuntimeError, expected):
                    recipe.compile_recipe(data, self.lib, self.host, self.shared)
