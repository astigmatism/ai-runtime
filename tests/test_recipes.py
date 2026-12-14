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
