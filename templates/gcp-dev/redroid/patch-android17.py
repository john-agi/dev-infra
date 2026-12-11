#!/usr/bin/env python3
"""Apply reviewed container-only init compatibility changes to copied rc files."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent


def netd_capabilities(text):
    service = None
    count = 0
    lines = []
    for line in text.splitlines(keepends=True):
        match = re.match(r'^service\s+(\S+)\s', line)
        if match:
            service = match[1]
        elif line and not line[0].isspace() and not line.startswith('#'):
            service = None
        if service in ('netd', 'netd1shot') and line.strip().startswith('capabilities '):
            count += 1
            if 'BPF' not in line.split():
                line = line.rstrip('\n') + ' BPF\n'
        lines.append(line)
    if count != 2:
        raise RuntimeError('Expected exactly netd and netd1shot capability declarations')
    return ''.join(lines)


def main():
    directory = Path(sys.argv[1])
    init = directory / 'init.rc'
    prefix = (ROOT / 'android17-guard.rc').read_text()
    original = init.read_text()
    if 'service redroid-host-guard-check ' in original:
        if not original.startswith(prefix):
            raise RuntimeError('Existing init guard differs; use original pinned rc file')
    else:
        init.write_text(prefix + '\n' + original)
    netd = directory / 'netd.rc'
    netd.write_text(netd_capabilities(netd.read_text()))
    allocator = directory / 'allocator.rc'
    text = allocator.read_text()
    declaration = 'service vendor.graphics.allocator /vendor/bin/hw/android.hardware.graphics.allocator-service.minigbm'
    if not text.startswith(declaration + '\n'):
        raise RuntimeError('Unexpected GPU allocator definition; review this image before patching')
    if '\n    disabled\n' not in text:
        allocator.write_text(text.replace(declaration + '\n', declaration + '\n    disabled\n', 1))
    # Remove conflicting GPU-only declarations. The separate libui patch
    # enables Redroid's older HIDL mapper on Android 17 (API 37).
    for name, expected in [('allocator.xml', 'android.hardware.graphics.allocator'),
                           ('mapper.minigbm.xml', '<fqname>@5.0/minigbm</fqname>')]:
        path = directory / name
        text = path.read_text()
        empty = '<manifest version="1.0" type="device"/>\n'
        if expected not in text and text != empty:
            raise RuntimeError(f'Unexpected {name}; review this image before patching')
        path.write_text(empty)
    # Android init refuses group/world-writable rc files. Do not inherit the
    # operator's umask when producing runtime configuration.
    for name in ('init.rc', 'netd.rc', 'allocator.rc', 'allocator.xml', 'mapper.minigbm.xml'):
        (directory / name).chmod(0o644)


if __name__ == '__main__':
    main()
