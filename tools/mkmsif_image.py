#!/usr/bin/env python3
"""Build a formatted raw PS Vita removable memory-card image."""
import argparse
import os
import shutil
import struct
import tempfile

from mkemmc import MAGIC, SECTOR, T_EXFAT, T_RAW, make_exfat, part_entry


def build_image(out, size_mb):
    total_sectors = (size_mb << 20) // SECTOR
    mediaid_off = 0x400000 // SECTOR
    mediaid_size = 0x400000 // SECTOR
    ux0_off = 0x800000 // SECTOR
    ux0_size = total_sectors - ux0_off

    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mkmsif-') as temporary:
        ux0 = os.path.join(temporary, 'ux0.exfat')
        make_exfat(ux0, ux0_size, 'ux0')

        master = bytearray(SECTOR)
        master[:len(MAGIC)] = MAGIC
        struct.pack_into('<II', master, 0x20, 3, total_sectors)
        # mediaid is active: SceSdstor writes the sleep session ID there before a suspend
        # through "mcd-lp-act-mediaid" and checks it after the wake from the master block; an
        # inactive one is never written, and the wake takes the card for a swapped one.
        parts = [
            part_entry(mediaid_off, mediaid_size, 0x0d, T_RAW, 1),
            part_entry(ux0_off, ux0_size, 0x08, T_EXFAT, 0),
        ]
        for index, entry in enumerate(parts):
            start = 0x50 + index * 0x11
            master[start:start + len(entry)] = entry
        master[0x1fe:0x200] = b'\x55\xaa'

        with open(out, 'wb') as image:
            image.truncate(total_sectors * SECTOR)
            image.write(master)
            image.seek(ux0_off * SECTOR)
            with open(ux0, 'rb') as volume:
                shutil.copyfileobj(volume, image)
    return out, ux0_off


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default='build/msif.img')
    parser.add_argument('--size-mb', type=int, default=64)
    args = parser.parse_args()
    if args.size_mb < 16 or args.size_mb & (args.size_mb - 1):
        parser.error('--size-mb must be a power of two of at least 16')
    out, ux0_off = build_image(args.out, args.size_mb)
    print(f'wrote {out}: {args.size_mb} MiB, ux0 @ 0x{ux0_off * SECTOR:x}')


if __name__ == '__main__':
    main()
