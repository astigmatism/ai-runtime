import os
from pathlib import Path
import tempfile
import unittest

import machine
from runtime.config import read, render
from runtime.ple import check
from runtime.system import atomic_json


class PleTests(unittest.TestCase):
    def test_only_opted_in_profiles_require_a_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            name = 'flash-next-strata-solo-thinking-recovery'
            path = home / (name + '.json')
            profile = read(path)
            original = render(config, host, name)
            profile['require_ple_ram'] = False
            atomic_json(path, profile)
            self.assertEqual(original, render(config, host, name))
            profile['require_ple_ram'] = True
            atomic_json(path, profile)
            with self.assertRaisesRegex(RuntimeError, 'explicit --ple-gguf'):
                render(config, host, name)
            profile['arguments']['--ple-gguf'] = profile['artifacts'][1]['target']
            atomic_json(path, profile)
            entry, = render(config, host, name)['manifest']['services']
            self.assertTrue(entry['require_ple_ram'])
            self.assertEqual(entry['recommended_environment']['STRATA_PLE_AUTO_RAM'], '1')
            profile['container']['ulimits']['memlock'] = 0
            atomic_json(path, profile)
            with self.assertRaisesRegex(RuntimeError, 'unlimited memlock'):
                render(config, host, name)

    def test_only_a_fully_resident_locked_mapping_of_the_selected_table_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            table = root / 'table'
            table.write_bytes(bytes(8000))
            pid = root / '123'
            pid.mkdir()
            cmd = b'strata\0--serve\0--ple-gguf\0' + os.fsencode(table) + b'\0'
            (pid / 'cmdline').write_bytes(cmd)
            st = table.stat()
            device = f'{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}'
            mapping = (f'1000-3000 r--p 00000000 {device} {st.st_ino} /mounted/table\n'
                       'Rss: 8 kB\nVmFlags: rd mr lo\n')
            for bad in ('', mapping.replace(' lo', ''), mapping.replace('8 kB', '4 kB'),
                        mapping.replace('3000', '2000'), mapping.replace('00000000', '00001000'),
                        mapping.replace(f' {st.st_ino} ', ' 0 ')):
                with self.subTest(mapping=bad):
                    (pid / 'smaps').write_text(bad)
                    self.assertFalse(check(table, root))
            (pid / 'smaps').write_text(mapping)
            self.assertTrue(check(table, root))
            (pid / 'cmdline').write_bytes(cmd.replace(b'/table', b'/other'))
            self.assertFalse(check(table, root))
