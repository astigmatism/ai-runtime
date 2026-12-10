"""The bounded telemetry sampler: what it writes, how the controller keeps it alive, and what refuses.

These tests hold the promises the feature is judged on. The history is a ring of at most five
minutes, so nothing here can outgrow the state directory; the sampler container is one per machine,
so nothing accumulates containers either; and a machine whose driver or sampler is absent says so
instead of showing a stale number beside a fresh one.
"""
import copy
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

import test_controller as base
from runtime.controller import Controller
from runtime.hwstats import CONTAINER, REVISION_LABEL, SAMPLE_LIMIT, sample
from runtime.system import atomic_json, now

ROOT = Path(__file__).resolve().parents[1]
# The listing query is the only one that names the cards without a UUID; the per-card query carries
# the telemetry fields, and the fakes below tell the two apart on exactly this argument.
LISTING = '--query-gpu=uuid,name'


class SamplerSystem(base.FakeSystem):
    """The controller's Docker fake, plus the one detached container the sampler owns."""

    def __init__(self, bundle):
        super().__init__(bundle)
        self.samplers = {}

    def inspect(self, name):
        # The base fake's inspect reads its compose-installed containers; the sampler is not one of
        # them, so it is answered from this fake's own registry of detached containers.
        if name == CONTAINER:
            document = self.samplers.get(CONTAINER)
            return copy.deepcopy(document) if document is not None else None
        return super().inspect(name)

    def docker(self, *args, **kwargs):
        # The real System.docker refuses every mutation in inspection mode; the fakes below are the
        # machine, so they keep that promise rather than silently starting a sampler nobody allowed.
        if self.readonly and args[0] not in ('inspect', 'info'):
            raise RuntimeError('Docker mutation is forbidden in inspection mode')
        if args[:2] == ('inspect', CONTAINER):
            document = self.samplers.get(CONTAINER)
            return json.dumps([document]) if document is not None else '[]'
        if args[0] == 'rm' and args[-1] == CONTAINER:
            self.events.append(('docker', args))
            self.samplers.pop(CONTAINER, None)
            return ''
        if args[0] == 'run' and '-d' in args and CONTAINER in args:
            self.events.append(('docker', args))
            labels = [args[i + 1] for i, item in enumerate(args) if item == '--label']
            self.samplers[CONTAINER] = {'Config': {'Labels': dict(
                    (item.split('=', 1) + [item])[:2] for item in labels)},
                'State': {'Running': True}}
            return CONTAINER
        return super().docker(*args, **kwargs)

    def sampler_runs(self):
        return [args for kind, args in self.events if kind == 'docker' and args[0] == 'run'
            and CONTAINER in args]


class HwstatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        host = copy.deepcopy(base.HOST)
        host['router_state_dir'] = str(self.state / 'router')
        atomic_json(self.state / 'host.json', host)
        self.bundle = base.render(ROOT / 'config', host, 'qwen27b-q8-pair')
        self.system = SamplerSystem(self.bundle)
        self.c = Controller(ROOT / 'config', self.state, 'a' * 40, self.system)

    def test_the_sampler_is_started_once_and_left_alone(self):
        self.assertTrue(self.c.hwstats.refresh_if_due())
        self.assertEqual(len(self.system.sampler_runs()), 1)
        argv = self.system.sampler_runs()[0]
        self.assertIn('--volume', argv)
        self.assertTrue(argv[argv.index('--volume') + 1].endswith('/hwstats:/state'))
        self.assertIn(REVISION_LABEL + '=' + 'a' * 40, argv)
        # Within the cadence the supervisor does not look again, and a running sampler of this
        # revision is left exactly where it is when it does.
        self.assertFalse(self.c.hwstats.refresh_if_due())
        self.c.hwstats.checked_at = None
        self.assertFalse(self.c.hwstats.refresh_if_due())
        self.assertEqual(len(self.system.sampler_runs()), 1)

    def test_a_sampler_of_another_revision_is_replaced(self):
        self.c.hwstats.refresh_if_due()
        self.c.revision = 'b' * 40
        self.c.hwstats.checked_at = None
        self.assertTrue(self.c.hwstats.refresh_if_due())
        removals = [args for kind, args in self.system.events if kind == 'docker' and args[0] == 'rm']
        self.assertEqual(len(removals), 1)
        self.assertEqual(self.system.samplers[CONTAINER]['Config']['Labels'][REVISION_LABEL],
            'b' * 40)

    def test_inspection_mode_starts_no_sampler(self):
        self.c.system = SamplerSystem(self.bundle)
        self.c.system.readonly = True
        self.assertFalse(self.c.hwstats.refresh_if_due())
        self.assertEqual(self.system.sampler_runs(), [])
        self.assertIsNone(self.c.hwstats.read())

    def test_reading_without_a_payload_says_unavailable(self):
        self.assertIsNone(self.c.hwstats.read())
        atomic_json(self.c.hwstats.path, {'version': 1, 'cards': {}, 'updated_at': now()})
        payload, age = self.c.hwstats.read()
        self.assertEqual(payload['cards'], {})
        self.assertIsNotNone(age)
        self.assertGreaterEqual(age, 0)
        # A file that is not a payload, or not readable at all, is the same answer: unavailable.
        atomic_json(self.c.hwstats.path, {'version': 1, 'updated_at': now()})
        self.assertIsNone(self.c.hwstats.read())
        self.c.hwstats.path.write_text('{not json')
        self.assertIsNone(self.c.hwstats.read())

    def test_the_ring_is_bounded_and_a_card_that_left_leaves_it(self):
        rings = {}

        def fake_run(command, **kwargs):
            if command[1] == LISTING:
                return types.SimpleNamespace(returncode=0, stdout='GPU-1, RTX 3090\n')
            return types.SimpleNamespace(returncode=0,
                stdout='GPU-1, RTX 3090, 42, 10, 61, 1200, 24576, 180.5, 350, 2610, P2, 55')

        with patch('runtime.hwstats.subprocess.run', side_effect=fake_run):
            for _ in range(SAMPLE_LIMIT + 100):
                sample(rings)
            self.assertEqual(len(rings['GPU-1']), SAMPLE_LIMIT)
            self.assertEqual(len(sample(rings)['cards']['GPU-1']['samples']), SAMPLE_LIMIT)

        def gone(command, **kwargs):
            if command[1] == LISTING:
                return types.SimpleNamespace(returncode=0, stdout='')
            return types.SimpleNamespace(returncode=1, stdout='')

        with patch('runtime.hwstats.subprocess.run', side_effect=gone):
            payload = sample(rings)
        self.assertEqual(payload['cards'], {})
        self.assertEqual(rings, {})

    def test_a_card_that_will_not_answer_keeps_its_ring_and_says_so(self):
        rings = {}

        def fake_run(command, **kwargs):
            if command[1] == LISTING:
                return types.SimpleNamespace(returncode=0, stdout='GPU-1, RTX 3090\n')
            return types.SimpleNamespace(returncode=0,
                stdout='GPU-1, RTX 3090, 42, 10, 61, 1200, 24576, 180.5, 350, 2610, P2, 55')

        with patch('runtime.hwstats.subprocess.run', side_effect=fake_run):
            sample(rings)

        def silent(command, **kwargs):
            if command[1] == LISTING:
                return types.SimpleNamespace(returncode=0, stdout='GPU-1, RTX 3090\n')
            return types.SimpleNamespace(returncode=1, stdout='')

        with patch('runtime.hwstats.subprocess.run', side_effect=silent):
            payload = sample(rings)
        card = payload['cards']['GPU-1']
        self.assertIsNotNone(card['error'])
        self.assertEqual(len(card['samples']), 1)
        self.assertEqual(card['live'], card['samples'][-1])