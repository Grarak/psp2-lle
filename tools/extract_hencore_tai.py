#!/usr/bin/env python3
"""Extract unchanged taiHEN/HENkaku resources from h-encore v2.0 system.dat."""

import argparse
import hashlib
from pathlib import Path
import struct
import zlib


SYSTEM_DAT_SHA256 = '60369cbdb91202e027b3c114b5c823a6384370785ace51165afc4eb43408bcd3'


def segments(image):
    if image[:4] != b'SCE\0':
        raise ValueError('not a SELF')
    elf_offset = struct.unpack_from('<Q', image, 0x40)[0]
    info_offset = struct.unpack_from('<Q', image, 0x58)[0]
    count = struct.unpack_from('<H', image, elf_offset + 44)[0]
    result = []
    for index in range(count):
        offset, size, compression, encryption = struct.unpack_from('<QQQQ', image, info_offset + index * 32)
        if encryption != 2 or compression not in (1, 2) or offset + size > len(image):
            raise ValueError('invalid plaintext SELF segment')
        data = image[offset:offset + size]
        result.append(zlib.decompress(data) if compression == 2 else data)
    return result


def extract(data):
    if hashlib.sha256(data).hexdigest() != SYSTEM_DAT_SHA256:
        raise ValueError('requires the official h-encore v2.0 system.dat release')
    marker = b'Hi Sony! Hire me :)\0'
    if data.count(marker) != 1:
        raise ValueError('not the expected h-encore payload')
    payload = zlib.decompress(data[data.index(marker) + len(marker):], -15)
    bootstrap = payload[payload.index(b'SCE\0'):]
    resources = segments(bootstrap)[1]
    result = {}
    for offset, name, module_name in (
            (0x86c, 'henkaku.skprx', b'HENkaku'),
            (0x150a, 'henkaku.suprx', b'HENkakuUser'),
            (0x5713, 'taihen.skprx', b'taihen')):
        size = struct.unpack_from('<Q', resources, offset + 32)[0]
        if offset + size > len(resources):
            raise ValueError('embedded SELF outside bootstrap resources')
        image = resources[offset:offset + size]
        elf_offset = struct.unpack_from('<Q', image, 0x40)[0]
        entry = struct.unpack_from('<I', image, elf_offset + 24)[0]
        decoded = segments(image)[entry >> 30]
        actual_name = decoded[(entry & 0x3fffffff) + 4:][:27].split(b'\0', 1)[0]
        if actual_name != module_name:
            raise ValueError(f'unexpected embedded module for {name}')
        result[name] = image
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('system_dat', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    data = args.system_dat.read_bytes()
    modules = extract(data)
    args.out.mkdir(parents=True, exist_ok=False)
    for name, image in modules.items():
        (args.out / name).write_bytes(image)
        print(f'{name}: {len(image)} bytes, SHA-256 {hashlib.sha256(image).hexdigest()}')


if __name__ == '__main__':
    main()
