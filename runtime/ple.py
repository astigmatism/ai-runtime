"""Run inside the Strata container before publishing a RAM-only PLE model."""
import ctypes
import mmap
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
            for detail in lines:
                if detail.startswith('VmFlags:'):
                    flags = detail.split()[1:]
                    if 'lo' in flags and 'lf' not in flags:
                        return True
                    break
    return False


def resident(file, table):
    """Check every file page without faulting it in or reading any weights.

    Linux can report fewer present process PTEs than resident file pages. mincore
    answers the latter question. For non-owners without CAP_FOWNER Linux may mask
    the result on a read-only mount, so fail closed before calling it.
    """
    if table.st_uid != os.geteuid():
        status = Path('/proc/self/status').read_text().splitlines()
        caps = next(int(line.split()[1], 16) for line in status if line.startswith('CapEff:'))
        if not caps & (1 << 3):  # CAP_FOWNER
            return False
    size = table.st_size
    count = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
    vector = ctypes.create_string_buffer(count)
    # A private mapping supplies a pointer to ctypes without write access to the file.
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_COPY) as view:
        address = ctypes.addressof(ctypes.c_char.from_buffer(view))
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.mincore(ctypes.c_void_p(address), ctypes.c_size_t(size), vector):
            raise OSError(ctypes.get_errno(), 'mincore failed for the PLE table')
    return all(value & 1 for value in vector.raw)


def on_tmpfs(path, proc=Path('/proc')):
    """Whether the file lives on a tmpfs mount, whose pages cannot be evicted to swap.

    The DeepSeek-V4.1 family (`strata-dsv41 --engram`) streams the table's rows and keeps no mlock
    contract, so a RAM-only table staged there is guaranteed by the tmpfs it sits on with the
    container's swap disabled -- the render contract requires matching memory and swap limits for
    exactly this. This asks the kernel's own mount table, not the mount list a profile states.
    """
    target = str(path)
    kind, longest = None, -1
    for line in (proc / 'mounts').read_text().splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        mount = fields[1]
        if (target == mount or target.startswith(mount.rstrip('/') + '/')) and len(mount) > longest:
            kind, longest = fields[2], len(mount)
    return kind == 'tmpfs'


def serves(path, proc, flag):
    """Whether a serving engine names this exact file under the family's flag."""
    for pid in proc.glob('[0-9]*'):
        try:
            args = (pid / 'cmdline').read_bytes().split(b'\0')
            if b'--serve' in args and flag in args:
                at = args.index(flag)
                if at + 1 < len(args) and args[at + 1] == os.fsencode(path):
                    return True
        except (FileNotFoundError, ProcessLookupError):
            continue  # An unrelated process may exit while enumerating /proc.
    return False


def check(path, proc=Path('/proc')):
    with Path(path).open('rb') as file:
        table = os.fstat(file.fileno())
        if serves(path, proc, b'--engram'):
            # The dsv41 family: no mlock to verify. The guarantee is the tmpfs the table was
            # staged on and every page of it in memory, which mincore answers.
            return on_tmpfs(path, proc) and resident(file, table)
        return serving_lock(path, proc, table) and resident(file, table)


def serving_lock(path, proc, table):
    for pid in proc.glob('[0-9]*'):
        try:
            args = (pid / 'cmdline').read_bytes().split(b'\0')
            if b'--serve' not in args or b'--ple-gguf' not in args:
                continue
            if args[args.index(b'--ple-gguf') + 1] != os.fsencode(path):
                continue
            with (pid / 'smaps').open(encoding='utf-8', errors='replace') as mappings:
                if locked_table(mappings, table):
                    status = (pid / 'status').read_text().splitlines()
                    return any(line.startswith('VmLck:') and int(line.split()[1]) * 1024 >= table.st_size
                               for line in status)
        except (FileNotFoundError, ProcessLookupError):
            continue  # An unrelated process may exit while enumerating /proc.
    return False


if __name__ == '__main__':
    if not check(sys.argv[1]):
        sys.exit('Strata PLE table is missing, partially resident, or not held in RAM')
    print('PLE locked')
