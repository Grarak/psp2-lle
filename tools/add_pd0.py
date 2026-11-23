#!/usr/bin/env python3
"""Append a pd0 partition to an existing Vita eMMC image, leaving every other partition as it is.

pd0 (exFAT, partition code 0xE) holds what a retail console ships from the factory and the
preinst update package: Welcome Park, the welcome video and the home screen music, which SceShell
plays from pd0:data/systembgm/home.at9. The main update package has none of it, so images built
from it (tools/mkemmc.py) have no pd0, and a booted image keeps state (registry, ur0) that a
rebuild would lose. This copies IMAGE to OUT (sparse), doubles its size, since QEMU wants a power
of two, puts a pd0 sized to DIR at the old end and adds the partition table entry.

    tools/add_pd0.py build/retail-emmc.img PD0_DIR build/retail-emmc-pd0.img
"""
import argparse
import os
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkemmc import MAGIC, P_PD0, SECTOR, T_EXFAT, make_exfat, part_entry  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('image')
    ap.add_argument('pd0', metavar='DIR', help='the pd0 tree, e.g. holding data/systembgm/home.at9')
    ap.add_argument('out')
    a = ap.parse_args()
    if os.path.exists(a.out):
        sys.exit(f'{a.out} exists')

    with open(a.image, 'rb') as f:
        mbr = bytearray(f.read(SECTOR))
    if not mbr.startswith(MAGIC):
        sys.exit('not a Vita eMMC image')
    entries = [struct.unpack_from('<IIB', mbr, 0x50 + i * 0x11) for i in range(16)]
    if any(code == P_PD0 for _, _, code in entries):
        sys.exit('the image already has a pd0')
    free = next(i for i, (_, _, code) in enumerate(entries) if not code)

    old_size = os.path.getsize(a.image)
    content = sum(-(-os.path.getsize(os.path.join(d, n)) // (32 << 10)) * (32 << 10)
                  for d, _, names in os.walk(a.pd0) for n in names)
    pd0_off, pd0_sz = old_size // SECTOR, (((content + (8 << 20)) >> 20) << 20) // SECTOR
    if pd0_sz * SECTOR > old_size:
        sys.exit('pd0 tree larger than the image')
    volume = a.out + '.pd0'
    make_exfat(volume, pd0_sz, 'pd0', a.pd0)

    mbr[0x50 + free * 0x11:0x50 + (free + 1) * 0x11] = part_entry(pd0_off, pd0_sz, P_PD0,
                                                                   T_EXFAT, 0)
    struct.pack_into('<I', mbr, 0x24, 2 * old_size // SECTOR)          # device_size
    subprocess.run(['cp', '--sparse=always', a.image, a.out], check=True)
    with open(a.out, 'r+b') as f:
        f.write(mbr)
        f.seek(pd0_off * SECTOR)
        with open(volume, 'rb') as source:
            shutil.copyfileobj(source, f)
        f.truncate(2 * old_size)
    os.unlink(volume)
    print(f'wrote {a.out}: pd0 @ 0x{pd0_off:x} ({pd0_sz * SECTOR >> 20} MB) holding {a.pd0}')


if __name__ == '__main__':
    main()
