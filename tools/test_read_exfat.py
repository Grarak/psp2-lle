import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from mkemmc import make_exfat
from read_exfat import ExfatError, ExfatReader, Stream, entry_checksum


class ReadExfat(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.image = Path(self.temporary.name) / 'volume.img'
        self.output = Path(self.temporary.name) / 'dump.bin'
        make_exfat(self.image, 4096, 'capture')
        with self.image.open('rb') as source:
            reader = ExfatReader(source)
            self.cluster_size = reader.cluster_size
            self.fat = reader.fat
            self.root = reader._cluster_offset(reader.root.cluster)
            self.data = reader._cluster_offset(20)

    def entry(self, name, cluster, length, contiguous=True, directory=False, valid=None):
        encoded = name.encode('utf-16-le')
        primary, extension = bytearray(32), bytearray(32)
        names = []
        for begin in range(0, len(encoded), 30):
            record = bytearray(32)
            record[0] = 0xc1
            record[2:2 + min(30, len(encoded) - begin)] = encoded[begin:begin + 30]
            names.append(record)
        primary[0:2] = bytes((0x85, 1 + len(names)))
        struct.pack_into('<H', primary, 4, 0x10 if directory else 0x20)
        extension[0:2] = bytes((0xc0, 3 if contiguous else 1))
        extension[3] = len(encoded) // 2
        struct.pack_into('<Q', extension, 8, length if valid is None else valid)
        struct.pack_into('<IQ', extension, 20, cluster, length)
        records = [primary, extension, *names]
        struct.pack_into('<H', primary, 2, entry_checksum(records))
        return b''.join(records)

    def write(self, position, data):
        with self.image.open('r+b') as source:
            source.seek(position)
            source.write(data)

    def extract(self, path='psp2core-GPUCRASH.spsp2dmp'):
        before = hashlib.sha256(self.image.read_bytes()).hexdigest()
        with self.image.open('rb') as source:
            length = ExfatReader(source).extract(path, self.output)
        self.assertEqual(hashlib.sha256(self.image.read_bytes()).hexdigest(), before)
        return length

    def test_contiguous_long_name_and_ascii_case(self):
        payload = b'gpu dump' * 5000
        self.write(self.root, self.entry('psp2core-GPUCRASH.spsp2dmp', 20, len(payload)))
        self.write(self.data, payload)
        self.assertEqual(self.extract('PSP2CORE-gpucrash.SPSP2DMP'), len(payload))
        self.assertEqual(self.output.read_bytes(), payload)

    def test_fragmented_file_in_subdirectory(self):
        self.write(self.root, self.entry('data', 18, self.cluster_size, directory=True))
        self.write(self.data - 2 * self.cluster_size,
                   self.entry('psp2core-GPUCRASH.spsp2dmp', 20, self.cluster_size + 3, False))
        self.write(self.fat + 20 * 4, struct.pack('<I', 25))
        self.write(self.data, b'A' * self.cluster_size)
        self.write(self.data + 5 * self.cluster_size, b'END')
        self.extract('data/psp2core-GPUCRASH.spsp2dmp')
        self.assertEqual(self.output.read_bytes(), b'A' * self.cluster_size + b'END')

    def test_uninitialized_tail_is_zero(self):
        self.write(self.root, self.entry('psp2core-GPUCRASH.spsp2dmp', 20, 9, valid=3))
        self.write(self.data, b'ABCsecret')
        self.extract()
        self.assertEqual(self.output.read_bytes(), b'ABC' + bytes(6))

    def test_volume_offset(self):
        original = self.image.read_bytes()
        self.image.write_bytes(bytes(4096) + original)
        with self.image.open('rb') as source:
            reader = ExfatReader(source, 4096)
            self.assertEqual(list(reader.entries(reader.root)), [])
        with self.image.open('rb') as source, self.assertRaises(ExfatError):
            ExfatReader(source, -1)

    def test_existing_output_is_not_overwritten(self):
        self.write(self.root, self.entry('psp2core-GPUCRASH.spsp2dmp', 20, 0))
        self.output.write_bytes(b'preserve')
        with self.assertRaises(FileExistsError):
            self.extract()
        self.assertEqual(self.output.read_bytes(), b'preserve')

    def test_bad_checksum_is_rejected(self):
        records = bytearray(self.entry('psp2core-GPUCRASH.spsp2dmp', 20, 1))
        records[2] ^= 1
        self.write(self.root, records)
        with self.assertRaisesRegex(ExfatError, 'entry set'):
            self.extract()
        self.assertFalse(self.output.exists())

    def test_short_and_cyclic_chains_remove_partial_output(self):
        for next_cluster, reason in ((0xffffffff, 'premature'), (20, 'cyclic'), (1, 'invalid cluster')):
            with self.subTest(next_cluster=next_cluster):
                self.write(self.root, self.entry('psp2core-GPUCRASH.spsp2dmp', 20,
                                                 self.cluster_size + 1, False))
                self.write(self.fat + 20 * 4, struct.pack('<I', next_cluster))
                with self.assertRaisesRegex(ExfatError, reason):
                    self.extract()
                self.assertFalse(self.output.exists())

    def test_geometry_and_stream_bounds(self):
        with self.image.open('rb') as source:
            reader = ExfatReader(source)
            for path in ('/data', '../data', 'data/../file', ''):
                with self.subTest(path=path), self.assertRaises(ExfatError):
                    reader.find(path)
            for stream in (Stream(20, 0, 1), Stream(20, 33, 33, directory=True),
                           Stream(20, 5, 6), Stream(20, -2, -2)):
                with self.subTest(stream=stream), self.assertRaises(ExfatError):
                    list(reader.blocks(stream))
        self.write(self.root, self.entry('psp2core-GPUCRASH.spsp2dmp', 0xffff, 1))
        with self.assertRaisesRegex(ExfatError, 'invalid cluster'):
            self.extract()
        self.assertFalse(self.output.exists())
        self.write(72, struct.pack('<Q', 0xffffffffffffffff))
        with self.image.open('rb') as source, self.assertRaisesRegex(ExfatError, 'regions'):
            ExfatReader(source)

    def test_make_exfat_writes_a_tree_the_reader_extracts(self):
        tree = Path(self.temporary.name) / 'tree'
        files = {'data/systembgm/home.at9': bytes(range(256)) * 600,
                 'data/a_name_longer_than_fifteen_units.bin': b'long name',
                 'empty': b''}
        for name, content in files.items():
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_bytes(content)
        image = Path(self.temporary.name) / 'tree.img'
        make_exfat(image, 8192, 'pd0', str(tree))
        with image.open('rb') as source:
            reader = ExfatReader(source)
            for name, content in files.items():
                output = Path(self.temporary.name) / name.replace('/', '_')
                reader.extract(name, output)
                self.assertEqual(output.read_bytes(), content)

if __name__ == '__main__':
    unittest.main()
