#!/usr/bin/env python3
import unittest

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import mkrif


class RifSignature(unittest.TestCase):
    def test_signature_covers_single_sha256_of_header(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rif = bytes(range(256)) + bytes(256)

        signature = mkrif.sign_rif(private_key, rif)

        private_key.public_key().verify(
            signature, rif[:mkrif.RSA_SIZE], padding.PKCS1v15(), hashes.SHA256())

    def test_firmware_modulus_uses_little_endian_limbs(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        modulus = private_key.public_key().public_numbers().n

        encoded = mkrif.encode_rsa_modulus(private_key)

        self.assertEqual(int.from_bytes(encoded, 'little'), modulus)
        self.assertEqual(encoded[0] & 1, 1)
        self.assertNotEqual(encoded[-1] & 0x80, 0)


if __name__ == "__main__":
    unittest.main()
