#!/usr/bin/env python3
"""Extract one file from a raw exFAT volume without mounting or modifying it.

For a stopped emulator's memory card, first convert its qcow2 overlay to a
sparse raw copy, then use --offset 0x800000. Output creation is exclusive.
This reader supports FAT chains, contiguous streams and ASCII case folding;
it is not a filesystem repair tool or a complete Unicode filename mapper.
"""

import argparse
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
import struct


class ExfatError(ValueError):
    pass


def entry_checksum(entries):
    checksum = 0
    for index, value in enumerate(b''.join(entries)):
        if index not in (2, 3):
            checksum = (((checksum >> 1) | ((checksum & 1) << 15)) + value) & 0xffff
    return checksum


@dataclass(frozen=True)
class Stream:
    cluster: int
    length: int
    valid: int
    contiguous: bool = False
    directory: bool = False


class ExfatReader:
    def __init__(self, source, offset=0):
        self.source = source
        self.offset = offset
        self.source.seek(0, 2)
        self.limit = self.source.tell() - offset
        if offset < 0 or self.limit < 512:
            raise ExfatError('volume offset outside image')
        boot = self._read(0, 512)
        if boot[3:11] != b'EXFAT   ' or boot[510:512] != b'\x55\xaa':
            raise ExfatError('not an exFAT boot sector')
        sector_shift, cluster_shift, fats = boot[108:111]
        if not 9 <= sector_shift <= 12 or sector_shift + cluster_shift > 25 or fats not in (1, 2):
            raise ExfatError('invalid exFAT geometry')
        self.sector_size = 1 << sector_shift
        self.cluster_size = self.sector_size << cluster_shift
        sectors = struct.unpack_from('<Q', boot, 72)[0]
        fat_sector, fat_sectors, heap_sector, self.clusters, root = struct.unpack_from('<5I', boot, 80)
        flags = struct.unpack_from('<H', boot, 106)[0]
        active = flags & 1
        if active >= fats:
            raise ExfatError('invalid active FAT')
        volume_size = sectors * self.sector_size
        self.heap = heap_sector * self.sector_size
        self.fat = (fat_sector + active * fat_sectors) * self.sector_size
        if (not self.clusters or volume_size > self.limit or
                fat_sector < 24 or fat_sector + fats * fat_sectors > heap_sector or
                fat_sectors * self.sector_size < (self.clusters + 2) * 4 or
                self.heap + self.clusters * self.cluster_size > volume_size):
            raise ExfatError('exFAT regions outside volume')
        self.limit = volume_size
        self._cluster_offset(root)
        self.root = Stream(root, -1, -1, directory=True)

    def _read(self, position, length):
        if position < 0 or length < 0 or position + length > self.limit:
            raise ExfatError('read outside volume')
        self.source.seek(self.offset + position)
        data = self.source.read(length)
        if len(data) != length:
            raise ExfatError('truncated image')
        return data

    def _cluster_offset(self, cluster):
        if not 2 <= cluster < self.clusters + 2:
            raise ExfatError('invalid cluster')
        return self.heap + (cluster - 2) * self.cluster_size

    def blocks(self, stream):
        if stream.length < -1 or stream.length > self.clusters * self.cluster_size:
            raise ExfatError('invalid stream length')
        if stream.length >= 0 and not 0 <= stream.valid <= stream.length:
            raise ExfatError('invalid valid-data length')
        if stream.directory and stream.length >= 0 and stream.length % 32:
            raise ExfatError('invalid directory length')
        if stream.length == 0:
            return
        if stream.directory and stream.length > 64 * 1024 * 1024:
            raise ExfatError('directory exceeds extraction limit')
        remaining = stream.length
        cluster = stream.cluster
        visited = set()
        total = 0
        while remaining:
            position = self._cluster_offset(cluster)
            if cluster in visited:
                raise ExfatError('cyclic FAT chain')
            visited.add(cluster)
            length = self.cluster_size if remaining < 0 else min(remaining, self.cluster_size)
            if stream.directory and total + length > 64 * 1024 * 1024:
                raise ExfatError('directory exceeds extraction limit')
            for begin in range(0, length, 1024 * 1024):
                count = min(length - begin, 1024 * 1024)
                valid = count if stream.valid < 0 else min(count, max(0, stream.valid - total))
                yield self._read(position + begin, valid) + bytes(count - valid)
                total += count
            if remaining > 0:
                remaining -= length
                if not remaining:
                    return
            if stream.contiguous:
                cluster += 1
            else:
                cluster = struct.unpack('<I', self._read(self.fat + cluster * 4, 4))[0]
                if cluster >= 0xfffffff8:
                    if remaining > 0:
                        raise ExfatError('premature end of FAT chain')
                    return

    def entries(self, stream):
        if not stream.directory:
            raise ExfatError('not a directory')
        records = (block[begin:begin + 32] for block in self.blocks(stream)
                   for begin in range(0, len(block), 32))
        for primary in records:
            if len(primary) != 32:
                raise ExfatError('truncated directory entry')
            if primary[0] == 0:
                return
            if primary[0] != 0x85:
                continue
            secondaries = list(islice(records, primary[1]))
            if (len(secondaries) != primary[1] or not secondaries or
                    any(len(record) != 32 for record in secondaries) or
                    secondaries[0][0] != 0xc0 or
                    entry_checksum([primary, *secondaries]) != struct.unpack_from('<H', primary, 2)[0]):
                raise ExfatError('invalid file entry set')
            extension = secondaries[0]
            encoded = b''.join(record[2:32] for record in secondaries[1:] if record[0] == 0xc1)
            name_length = extension[3] * 2
            if not name_length or name_length > len(encoded):
                raise ExfatError('invalid filename length')
            try:
                name = encoded[:name_length].decode('utf-16-le')
            except UnicodeDecodeError as error:
                raise ExfatError('invalid filename encoding') from error
            valid = struct.unpack_from('<Q', extension, 8)[0]
            cluster, length = struct.unpack_from('<IQ', extension, 20)
            directory = bool(struct.unpack_from('<H', primary, 4)[0] & 0x10)
            if extension[1] & 1 == 0:
                raise ExfatError('unallocated stream')
            yield name, Stream(cluster, length, valid, bool(extension[1] & 2), directory)

    def find(self, path):
        parts = path.split('/')
        if any(part in ('', '.', '..') for part in parts):
            raise ExfatError('expected a relative file path without dot components')
        stream = self.root
        for part in parts:
            matches = [entry for name, entry in self.entries(stream)
                       if name == part or name.isascii() and part.isascii() and name.lower() == part.lower()]
            if len(matches) != 1:
                raise ExfatError(f'path component missing or ambiguous: {part}')
            stream = matches[0]
        if stream.directory:
            raise ExfatError('requested path is a directory')
        return stream

    def extract(self, path, destination):
        stream = self.find(path)
        destination = Path(destination)
        with destination.open('xb') as output:
            try:
                for block in self.blocks(stream):
                    output.write(block)
            except BaseException:
                destination.unlink()
                raise
        return stream.length


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('path', help='relative file path inside the exFAT volume')
    parser.add_argument('output', type=Path)
    parser.add_argument('--offset', type=lambda value: int(value, 0), default=0)
    args = parser.parse_args()
    try:
        with args.image.open('rb') as source:
            length = ExfatReader(source, args.offset).extract(args.path, args.output)
        print(f'{args.output}: {length} bytes')
    except (OSError, ExfatError) as error:
        parser.exit(1, f'extraction failed: {error}\n')


if __name__ == '__main__':
    main()
