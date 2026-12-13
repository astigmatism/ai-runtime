"""Run inside the Strata container before publishing a RAM-only PLE model."""
import os
from pathlib import Path
import sys


def locked_table(lines, table):
    """Match the mounted inode, including mappings whose path differs across namespaces.

    Strata maps a standalone GGUF from offset zero. Linux rounds the last page up.
    A warm mapping can have full RSS without being locked.
    """
    lines = iter(lines)
    size = table.st_size
    device = (os.major(table.st_dev), os.minor(table.st_dev))
    for line in lines:
        fields = line.split()
        if len(fields) >= 5 and '-' in fields[0]:
            if int(fields[4]) != table.st_ino or int(fields[2], 16) != 0:
                continue
            if tuple(int(v, 16) for v in fields[3].split(':')) != device:
                continue
            start, end = (int(v, 16) for v in fields[0].split('-'))
            if end - start < size:
                continue
            resident = 0
            for detail in lines:
                if detail.startswith('Rss:'):
                    resident = int(detail.split()[1]) * 1024
                if detail.startswith('VmFlags:'):
                    if resident >= size and 'lo' in detail.split()[1:]:
                        return True
                    break
    return False


def check(path, proc=Path('/proc')):
    table = Path(path).stat()
    for pid in proc.glob('[0-9]*'):
        try:
            args = (pid / 'cmdline').read_bytes().split(b'\0')
            if b'--serve' not in args or b'--ple-gguf' not in args:
                continue
            if args[args.index(b'--ple-gguf') + 1] != os.fsencode(path):
                continue
            with (pid / 'smaps').open(encoding='utf-8', errors='replace') as mappings:
                if locked_table(mappings, table):
                    return True
        except (FileNotFoundError, ProcessLookupError):
            continue  # An unrelated process may exit while enumerating /proc.
    return False


if __name__ == '__main__':
    if not check(sys.argv[1]):
        sys.exit('Strata PLE table is missing, partially resident or unlocked')
    print('PLE locked')
