import copy
from pathlib import Path
import tempfile
import unittest

from runtime.config import environment_service, model_summary, profile_summary, read
from runtime.system import atomic_json
from tests import machine


ROOT = Path(__file__).resolve().parents[1]
VISION = 'GPU-465a9a1e-fcb9-27f2-8f6a-cca1c30de981'


class InEngineVisionTests(unittest.TestCase):
    def case(self, mode='dynamic', gpu='0,1'):
        shared = read(ROOT / 'config/shared.json')
        host = copy.deepcopy(machine.HOST)
        host.update(vision_gpu_id=VISION, vision_gpu_name='RTX 3080')
        text = host['gpu_ids']['nighttime']
        engine = copy.deepcopy(shared['engines']['strata-vision-296b59d2f73c'])
        engine.update(tag='local/basalt-test:vision', image_id='sha256:' + '1' * 64,
            revision='test', vision_mode='dynamic')
        engine.pop('model_directory', None)
        engine.pop('provisioning', None)
        engine['environment'] = {
            '--model': 'MODEL', '--alias': 'ALIAS', '--host': 'HOST', '--port': 'PORT',
            '--gpu': 'GPU', '--gpu-mode': 'GPU_MODE', '--max-context': 'CONTEXT',
            '--spec': 'SPEC', '--allowed-host': 'ALLOWED_HOST', '--vision': 'VISION',
        }
        engine['container_defaults'] = {
            'entrypoint': ['/opt/basalt/basalt-runtime-entrypoint.sh'], 'read_only': False,
        }
        shared['engines']['basalt-test'] = copy.deepcopy(engine)
        arguments = {
            '--model': '/models/model-00001-of-00001.gguf', '--alias': 'basalt',
            '--host': '0.0.0.0', '--port': '8080', '--gpu': gpu, '--gpu-mode': 'tensor',
            '--max-context': '1048576', '--spec': '3', '--allowed-host': 'basalt',
            '--vision': mode,
        }
        definition = {
            'id': 'synthetic-basalt', 'hosts': ['rosalina'], 'engine': 'basalt-test',
            'arguments': arguments, 'argument_order': list(arguments),
            'artifacts': [{'path': 'model.gguf', 'target': arguments['--model'],
                'bytes': 1, 'sha256': '0' * 64}],
            'container': {'read_only': False, 'environment': {'CUDA_VISIBLE_DEVICES': '0,1'}},
            'container_name': 'basalt', 'host_port': 18088, 'display_name': 'Basalt',
            'catalog': {
                'backend_url': 'http://basalt:8080', 'backend_kind': 'strata',
                'revision': 'test', 'quantization': 'test', 'input_modalities': ['text'],
                'capability_profile': {'nsfw': False, 'vision': False},
                'aliases': ['basalt'], 'display_name': 'Basalt',
            },
            'context_tokens': 1048576, 'parallel_slots': 1, 'gpu_group': 'assigned',
            'text_gpu_uuids': text, 'exclusive': False,
        }
        return shared, host, definition, engine, text

    def render(self, mode='dynamic', gpu='0,1'):
        shared, host, definition, engine, text = self.case(mode, gpu)
        cfg, entry, _, _, reserved, devices = environment_service(
            definition['id'], definition, engine, shared, host, Path(host['model_root']),
            1048576, 1, False)
        return shared, host, definition, engine, text, cfg, entry, reserved, devices

    def test_registered_basalt_pins_keep_rollback_and_dynamic_mapping_consistent(self):
        engines = read(ROOT / 'config/shared.json')['engines']
        old = engines['basalt-ada-0.12.0-ada.2']
        new = engines['basalt-ada-0.12.0-ada.2-dynamic-vision']
        self.assertEqual(old['image_id'], 'sha256:407a356837a1e82abd40ee398475f421075aabc24b9eec39f1b3f620eed07871')
        self.assertEqual(new['image_id'], 'sha256:98168431cbbd1150f65e19f535cfd302cfeb59c9f218e638b8efc7efc52c1f31')
        self.assertEqual(new['tag'], 'local/basalt-ada:0.12.0-ada.2-dynamic-vision')
        self.assertEqual(new['revision'], '0.12.0-ada.2-dynamic-vision')
        self.assertEqual(new['environment']['--vision'], 'VISION')
        self.assertNotIn('--vision-device', new['environment'])
        self.assertEqual(new['vision_mode'], 'dynamic')
        self.assertEqual(new['cuda_architectures'], ['89'])

    def test_dynamic_vision_uses_main_text_gpu_without_lending_shared_card(self):
        shared, host, definition, engine, text, cfg, entry, reserved, devices = self.render()
        self.assertEqual(reserved, text)
        self.assertEqual(devices, text)
        self.assertEqual(cfg['deploy']['resources']['reservations']['devices'][0]['device_ids'], text)
        self.assertEqual(cfg['environment']['VISION'], 'dynamic')
        self.assertEqual(cfg['environment']['GPU'], '0,1')
        self.assertEqual(cfg['environment']['GPU_MODE'], 'tensor')
        self.assertEqual(cfg['environment']['CONTEXT'], '1048576')
        self.assertEqual(cfg['environment']['SPEC'], '3')
        self.assertNotIn('VISION_DEVICE', cfg['environment'])
        self.assertEqual(entry['input_modalities'], ['text', 'image'])
        self.assertIs(entry['capability_profile']['vision'], True)
        self.assertEqual(entry['vision_mode'], 'dynamic')
        self.assertEqual(entry['gpu_uuids'], text)
        self.assertEqual(entry['text_gpu_uuids'], text)
        self.assertEqual(entry['vision_gpu_uuid'], text[0])
        self.assertEqual(entry['vision_device'], 'CUDA0')
        self.assertEqual(entry['vision_gpu_name'], 'RTX 4080')
        self.assertIs(entry['vision_gpu_shared'], True)
        self.assertNotIn(VISION, entry['gpu_uuids'])

        summary = model_summary(ROOT / 'config', definition, shared, host)
        self.assertEqual(summary['vision_gpu_uuid'], text[0])
        self.assertEqual(summary['vision_device'], 'CUDA0')
        self.assertIs(summary['vision_gpu'], True)
        self.assertIs(summary['vision_gpu_shared'], True)

    def test_dynamic_vision_can_name_a_different_main_card(self):
        _, _, _, _, text, _, entry, _, _ = self.render(gpu='1,0')
        self.assertEqual(entry['vision_gpu_uuid'], text[1])
        self.assertEqual(entry['vision_device'], 'CUDA1')

    def test_dynamic_adapter_text_only_render_stays_text_only(self):
        _, _, _, _, text, cfg, entry, reserved, _ = self.render(mode='off')
        self.assertEqual(reserved, text)
        self.assertEqual(cfg['environment']['VISION'], 'off')
        self.assertEqual(entry['input_modalities'], ['text'])
        self.assertIs(entry['capability_profile']['vision'], False)
        self.assertNotIn('vision_gpu_uuid', entry)

    def test_dynamic_adapter_refuses_a_sidecar_device_mapping(self):
        shared, host, definition, engine, _ = self.case()
        host.pop('vision_gpu_id')
        engine['environment']['--vision-device'] = 'VISION_DEVICE'
        with self.assertRaisesRegex(RuntimeError, 'must not declare a sidecar'):
            environment_service(definition['id'], definition, engine, shared, host,
                Path(host['model_root']), 1048576, 1, False)

    def test_profile_summary_also_names_main_text_gpu(self):
        shared, host, definition, _, text = self.case()
        definition['models'] = [definition['id']]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'config'
            home = root / 'profiles'
            config.mkdir(); home.mkdir()
            atomic_json(config / 'shared.json', shared)
            atomic_json(home / (definition['id'] + '.json'), definition)
            atomic_json(home / 'registry.json', {
                'schema_version': 1, 'profiles': [definition['id']],
                'renamed': {}, 'retired': {}, 'default_profile': definition['id'],
            })
            asked = machine.stating(host, home)
            summary = profile_summary(config, definition['id'], shared, asked)
        self.assertEqual(summary['vision_gpu_uuid'], text[0])
        self.assertEqual(summary['vision_device'], 'CUDA0')
        self.assertIs(summary['vision_gpu'], True)
        self.assertEqual(summary['models'][0]['vision_gpu_uuid'], text[0])


if __name__ == '__main__':
    unittest.main()
