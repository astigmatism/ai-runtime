import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import machine
from runtime.config import read, render
from runtime.ple import check, resident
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

    def test_stage_only_the_selected_table_without_changing_the_engine_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, home, host = machine.tree(Path(tmp))
            name = 'flash-next-strata-solo-thinking-recovery'
            path = home / (name + '.json')
            profile = read(path)
            table = profile['artifacts'][1]
            profile['arguments']['--ple-gguf'] = table['target']
            profile.update(require_ple_ram=True, ple_tmpfs=True)
            atomic_json(path, profile)
            with self.assertRaisesRegex(RuntimeError, 'memswap_limit'):
                render(config, host, name)
            profile['container'].update(mem_limit='120g', memswap_limit='120g')
            atomic_json(path, profile)
            bundle = render(config, host, name)
            cfg, = bundle['compose']['services'].values()
            self.assertEqual(cfg['environment']['PLE_GGUF'], table['target'])
            self.assertTrue(cfg['tmpfs'][-1].startswith('/weights:rw,'))
            self.assertEqual(cfg['entrypoint'][:3], ['python3', '-I', '-c'])
            compile(cfg['entrypoint'][3], '<stage>', 'exec')
            self.assertIn('docker-entrypoint', cfg['entrypoint'][4])
            for artifact in profile['artifacts']:
                volume, = [v for v in cfg['volumes'] if v['source'].endswith(artifact['path'])]
                self.assertTrue(volume['read_only'])
                self.assertEqual(volume['target'], '/run/ai-runtime-ple.gguf' if artifact == table
                                 else artifact['target'])

    @patch('runtime.ple.resident', return_value=True)
    def test_only_a_fully_resident_locked_mapping_of_the_selected_table_passes(self, pages):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            table = root / 'table'
            table.write_bytes(bytes(8000))
            pid = root / '123'
            pid.mkdir()
            cmd = b'strata\0--serve\0--ple-gguf\0' + os.fsencode(table) + b'\0'
            (pid / 'cmdline').write_bytes(cmd)
            (pid / 'status').write_text('VmLck: 8 kB')
            st = table.stat()
            device = f'{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}'
            mapping = (f'1000-3000 r--p 00000000 {device} {st.st_ino} /mounted/table\n'
                       'Rss: 8 kB\nVmFlags: rd mr lo\n')
            for bad in ('', mapping.replace(' lo', ''), mapping.replace(' lo', ' lo lf'),
                        mapping.replace('3000', '2000'), mapping.replace('00000000', '00001000'),
                        mapping.replace(f' {st.st_ino} ', ' 0 ')):
                with self.subTest(mapping=bad):
                    (pid / 'smaps').write_text(bad)
                    self.assertFalse(check(table, root))
            (pid / 'smaps').write_text(mapping)
            self.assertTrue(check(table, root))
            # RSS can drop after load even when all file pages remain in memory.
            (pid / 'smaps').write_text(mapping.replace('8 kB', '4 kB'))
            self.assertTrue(check(table, root))
            pages.return_value = False
            self.assertFalse(check(table, root))
            pages.return_value = True
            (pid / 'status').write_text('VmLck: 4 kB')
            self.assertFalse(check(table, root))
            (pid / 'status').write_text('VmLck: 8 kB')
            (pid / 'cmdline').write_bytes(cmd.replace(b'/table', b'/other'))
            self.assertFalse(check(table, root))

    def test_mincore_requires_every_page_including_the_tail(self):
        import mmap
        with tempfile.TemporaryFile() as f, patch('runtime.ple.ctypes.CDLL') as library:
            f.write(bytes(mmap.PAGESIZE + 1))
            f.flush()
            def mincore(address, size, vector):
                vector.raw = self.bits
                return 0
            library.return_value.mincore.side_effect = mincore
            for self.bits, ok in [(bytes([1, 1]), True), (bytes([1, 0]), False), (bytes([0, 1]), False)]:
                self.assertEqual(resident(f, os.fstat(f.fileno())), ok)


class Dsv41EngramTests(unittest.TestCase):
    """The dsv41 engine streams the engram table's rows and keeps no mlock contract. The guarantee
    for a RAM-only table there is the tmpfs it was staged on with the container's swap disabled,
    and every page of it in memory -- not a locked mapping of a --ple-gguf file."""

    @patch('runtime.ple.resident', return_value=True)
    def test_a_tmpfs_staged_table_served_by_the_engine_passes(self, pages):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            weights = root / 'weights'
            weights.mkdir()
            table = weights / 'table.gguf'
            table.write_bytes(bytes(8000))
            pid = root / '123'
            pid.mkdir()
            cmd = (
                b'strata-dsv41\0--serve\0--model\0' + os.fsencode(weights / 'model-00001.gguf')
                + b'\0--engram\0' + os.fsencode(table) + b'\0'
            )
            (pid / 'cmdline').write_bytes(cmd)
            (root / 'mounts').write_text(
                f'tmpfs / tmpfs rw,relatime 0 0\ntmpfs {weights} tmpfs rw,nosuid,nodev,noexec,size=1048576k 0 0\n'
            )
            self.assertTrue(check(table, root))
            # Not on a tmpfs: the rows could be evicted, so the table is not RAM-resident.
            (root / 'mounts').write_text('overlay / overlay rw,relatime 0 0\n')
            self.assertFalse(check(table, root))
            (root / 'mounts').write_text(
                f'tmpfs / tmpfs rw,relatime 0 0\ntmpfs {weights} tmpfs rw,nosuid,nodev,noexec,size=1048576k 0 0\n'
            )
            # Not fully resident: mincore says so even though the file is on the tmpfs.
            pages.return_value = False
            self.assertFalse(check(table, root))
            pages.return_value = True
            # An engine that serves a different file is not this table's engine.
            (pid / 'cmdline').write_bytes(cmd.replace(b'/table.gguf', b'/other.gguf'))
            self.assertFalse(check(table, root))
            # Nor is an engine that is not serving.
            (pid / 'cmdline').write_bytes(cmd.replace(b'--serve', b'--pack-info'))
            self.assertFalse(check(table, root))

    def test_a_packed_engine_still_answers_for_its_mlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            table = root / 'table'
            table.write_bytes(bytes(8000))
            pid = root / '123'
            pid.mkdir()
            (pid / 'cmdline').write_bytes(b'strata\0--serve\0--ple-gguf\0' + os.fsencode(table) + b'\0')
            (root / 'mounts').write_text(f'overlay / overlay rw,relatime 0 0\n')
            st = table.stat()
            device = f'{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}'
            (pid / 'smaps').write_text(
                f'1000-3000 r--p 00000000 {device} {st.st_ino} /mounted/table\nRss: 8 kB\nVmFlags: rd mr lo\n'
            )
            (pid / 'status').write_text('VmLck: 8 kB')
            with patch('runtime.ple.resident', return_value=True):
                self.assertTrue(check(table, root))
            # The tmpfs the table happens to sit on does not replace the mlock contract.
            (pid / 'smaps').write_text(
                f'1000-3000 r--p 00000000 {device} {st.st_ino} /mounted/table\nRss: 8 kB\nVmFlags: rd mr\n'
            )
            with patch('runtime.ple.resident', return_value=True):
                self.assertFalse(check(table, root))
