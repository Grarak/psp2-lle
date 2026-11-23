#!/usr/bin/env python3
"""Repair truncated long-name aliases that shadow NSKBL FAT lookups.

Without --apply, report only. Changes affect names/checksums, not file data.
"""
import argparse
import os
import struct


def repair_aliases(fs, apply=False):
    changes = []

    def visit(directory, path):
        dirs, files, _ = directory.get_entries()
        used = {e.get_short_name() for e in dirs + files}
        dirty = False
        for entry in dirs + files:
            if entry.lfn_entry is None:
                continue
            name = entry.get_long_name()
            stem, ext = os.path.splitext(name)
            old = entry.get_short_name()
            if (len(stem) <= 8 and len(ext.lstrip('.')) <= 3) or '~' in old:
                continue
            base, short_ext = os.path.splitext(old)
            for number in range(1, 1000000):
                suffix = '~' + str(number)
                new = base[:8-len(suffix)] + suffix + short_ext
                if new not in used:
                    break
            else:
                raise ValueError('Exhausted aliases in ' + path)
            used.add(new)
            changes.append((path + name, old, new))
            if apply:
                entry.name.set_str_name(new)
                checksum = entry.get_checksum()
                for lfn in entry.lfn_entry.lfn_entries.values():
                    lfn['LDIR_Chksum'] = checksum
                dirty = True
        if dirty:
            fs.fs.update_directory_entry(directory)
        for entry in dirs:
            visit(entry, path + str(entry) + '/')

    visit(fs.fs.root_dir, '/')
    return changes


if __name__ == '__main__':
    from pyfatfs.PyFatFS import PyFatFS
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('image')
    p.add_argument('--apply', action='store_true')
    args = p.parse_args()
    with open(args.image, 'rb') as f:
        header = f.read(512)
    if (len(header) != 512 or
            not header.startswith(b'Sony Computer Entertainment Inc.') or
            header[510:512] != b'\x55\xaa'):
        p.error('Expected a Vita eMMC image with a Sony master block')
    offset = struct.unpack_from('<I', header, 0x44)[0] * 512
    if offset < 512 or offset >= os.path.getsize(args.image):
        p.error('Invalid active os0 partition offset')
    with PyFatFS(args.image, offset=offset, read_only=not args.apply) as fs:
        for path, old, new in repair_aliases(fs, args.apply):
            print(f'{path}: {old} -> {new}')
