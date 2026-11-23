#!/usr/bin/env python3
import hashlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mkmsif
import mkmsif_image


# NIST P-224, a 224-bit curve of the same form as the one in the firmware's table.
CURVE = tuple(int(value, 16) for value in (
    'ffffffffffffffffffffffffffffffff000000000000000000000001',
    'fffffffffffffffffffffffffffffffefffffffffffffffffffffffe',
    'b4050a850c04b3abf54132565044b0b7d7bfd8ba270b39432355ffb4',
    'ffffffffffffffffffffffffffff16a2e0b8f03e13dd29455c5c2a3d',
    'b70e0cbd6bb4bf7f321390b94a03c1d356c21122343280d6115c1d21',
    'bd376388b5f723fb4c22dfe6cd4375a05a07476444d5819985007e34',
))


class MsifRoot(unittest.TestCase):
    def test_curve_and_owned_signature(self):
        prime, coefficient, constant, order, generator_x, generator_y = CURVE
        generator = (generator_x, generator_y)
        self.assertTrue(mkmsif.point_valid(generator, prime, coefficient, constant))
        self.assertIsNone(mkmsif.point_multiply(order, generator, prime, coefficient))

        private = 0x123456789ABCDEF
        public = mkmsif.point_multiply(private, generator, prime, coefficient)
        digest = hashlib.sha224(b'owned memory-card media key').digest()
        signature = mkmsif.sign_digest(private, digest, CURVE)

        self.assertTrue(mkmsif.verify_digest(public, digest, signature, CURVE))
        self.assertFalse(mkmsif.verify_digest(public, hashlib.sha224(b'other').digest(),
                                              signature, CURVE))

    def test_physical_card_image_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / 'card.img'
            mkmsif_image.build_image(image, 64)
            data = image.read_bytes()

        self.assertEqual(len(data), 64 << 20)
        self.assertEqual(data[:len(mkmsif_image.MAGIC)], mkmsif_image.MAGIC)
        self.assertEqual(data[0x1fe:0x200], b'\x55\xaa')
        mediaid = struct.unpack_from('<IIBBBIH', data, 0x50)
        ux0 = struct.unpack_from('<IIBBBIH', data, 0x61)
        self.assertEqual(mediaid[:5], (0x2000, 0x2000, 0x0d, mkmsif_image.T_RAW, 1))
        self.assertEqual(ux0[:4], (0x4000, (64 << 11) - 0x4000,
                                  0x08, mkmsif_image.T_EXFAT))
        self.assertEqual(data[0x800000:0x80000b], b'\xeb\x76\x90EXFAT   ')


if __name__ == '__main__':
    unittest.main()
