#!/usr/bin/env python3
"""Generate an owned PS Vita memory-card ECDSA root and card certificate.

SceMsif decrypts a 224-byte table containing its ECDSA-224 public root and curve parameters.
Sony's private root is unavailable, so this tool preserves the genuine curve and replaces only
the public point. Pass the emitted root_table.bin to boot_capture.py --msif-ecdsa-root; QEMU
substitutes the encrypted table as SceMsif loads, and the genuine verifier then accepts the
certificate in card_certificate.bin for media_key.bin.
"""
import argparse
import hashlib
import hmac
import os
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

SCALAR_SIZE = 28
TABLE_SIZE = 8 * SCALAR_SIZE
WRAP_KEY_OFFSET = 0x1A20
WRAPPED_KEY_OFFSET = 0x8410
CURVE_CIPHER_OFFSET = 0x8458
IV_OFFSET = 0x8538
RMAUTH_KEYS_OFFSET = 0x1BA8


def aes_cbc(key, iv, data, decrypt=False):
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    operation = cipher.decryptor() if decrypt else cipher.encryptor()
    return operation.update(data) + operation.finalize()


def point_add(first, second, prime, coefficient):
    if first is None:
        return second
    if second is None:
        return first
    x1, y1 = first
    x2, y2 = second
    if x1 == x2 and (y1 + y2) % prime == 0:
        return None
    if first == second:
        if y1 == 0:
            return None
        slope = (3 * x1 * x1 + coefficient) * pow(2 * y1, -1, prime)
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, prime)
    slope %= prime
    x3 = (slope * slope - x1 - x2) % prime
    return x3, (slope * (x1 - x3) - y1) % prime


def point_multiply(scalar, point, prime, coefficient):
    result = None
    while scalar:
        if scalar & 1:
            result = point_add(result, point, prime, coefficient)
        point = point_add(point, point, prime, coefficient)
        scalar >>= 1
    return result


def point_valid(point, prime, coefficient, constant):
    if point is None:
        return False
    x, y = point
    return (x < prime and y < prime and
            (y * y - x * x * x - coefficient * x - constant) % prime == 0)


def deterministic_nonce(private, digest, order):
    width = (order.bit_length() + 7) // 8
    private_bytes = private.to_bytes(width, 'big')
    digest_bytes = (int.from_bytes(digest, 'big') % order).to_bytes(width, 'big')
    key = bytes(32)
    value = bytes([1]) * 32
    key = hmac.new(key, value + b'\0' + private_bytes + digest_bytes, hashlib.sha256).digest()
    value = hmac.new(key, value, hashlib.sha256).digest()
    key = hmac.new(key, value + b'\1' + private_bytes + digest_bytes, hashlib.sha256).digest()
    value = hmac.new(key, value, hashlib.sha256).digest()
    while True:
        candidate = bytearray()
        while len(candidate) < width:
            value = hmac.new(key, value, hashlib.sha256).digest()
            candidate.extend(value)
        nonce = int.from_bytes(candidate[:width], 'big')
        if 0 < nonce < order:
            return nonce
        key = hmac.new(key, value + b'\0', hashlib.sha256).digest()
        value = hmac.new(key, value, hashlib.sha256).digest()


def sign_digest(private, digest, curve):
    prime, coefficient, _, order, generator_x, generator_y = curve
    nonce = deterministic_nonce(private, digest, order)
    while True:
        point = point_multiply(nonce, (generator_x, generator_y), prime, coefficient)
        signature_r = point[0] % order
        signature_s = (pow(nonce, -1, order) *
                       (int.from_bytes(digest, 'big') + signature_r * private)) % order
        if signature_r and signature_s:
            return signature_r, signature_s
        nonce = nonce % (order - 1) + 1


def verify_digest(public, digest, signature, curve):
    prime, coefficient, _, order, generator_x, generator_y = curve
    signature_r, signature_s = signature
    if not 0 < signature_r < order or not 0 < signature_s < order:
        return False
    inverse = pow(signature_s, -1, order)
    left = point_multiply((int.from_bytes(digest, 'big') * inverse) % order,
                          (generator_x, generator_y), prime, coefficient)
    right = point_multiply((signature_r * inverse) % order, public, prime, coefficient)
    point = point_add(left, right, prime, coefficient)
    return point is not None and point[0] % order == signature_r


def load_material(firmware):
    msif_path = firmware / 'fs_dec' / 'os0' / 'kd' / 'msif.elf'
    portability_path = firmware / 'fs_dec' / 'os0' / 'sm' / 'encdec_w_portability_sm.elf'
    rmauth_path = firmware / 'fs_dec' / 'os0' / 'sm' / 'rmauth_sm.elf'
    msif = msif_path.read_bytes()
    portability = portability_path.read_bytes()
    rmauth = rmauth_path.read_bytes()
    if len(msif) < IV_OFFSET + 16 or len(portability) < WRAP_KEY_OFFSET + 32:
        sys.exit('firmware ELFs are too short for the 3.65 SceMsif portability tables')
    if len(rmauth) < RMAUTH_KEYS_OFFSET + 32:
        sys.exit('rmauth_sm.elf is too short for the 3.65 media-key transforms')
    wrap_key = portability[WRAP_KEY_OFFSET:WRAP_KEY_OFFSET + 32]
    iv = msif[IV_OFFSET:IV_OFFSET + 16]
    if int.from_bytes(msif[WRAPPED_KEY_OFFSET:WRAPPED_KEY_OFFSET + 4], 'little') != 0x20:
        sys.exit('SceMsif wrapped-key record is not the expected 0x20-byte form')
    wrapped = msif[WRAPPED_KEY_OFFSET + 4:WRAPPED_KEY_OFFSET + 0x24]
    unwrapped = aes_cbc(wrap_key, iv, wrapped, decrypt=True)
    if unwrapped[:16] != bytes(16):
        sys.exit('SceMsif class-4 portability key did not unwrap as expected')
    table_key = unwrapped[16:]
    encrypted = msif[CURVE_CIPHER_OFFSET:CURVE_CIPHER_OFFSET + TABLE_SIZE]
    plain = aes_cbc(table_key, iv, encrypted, decrypt=True)
    values = tuple(int.from_bytes(plain[offset:offset + SCALAR_SIZE], 'big')
                   for offset in range(0, TABLE_SIZE, SCALAR_SIZE))
    root_point = values[:2]
    curve = values[2:]
    prime, coefficient, constant, order, generator_x, generator_y = curve
    generator = (generator_x, generator_y)
    if coefficient != prime - 3 or not point_valid(root_point, prime, coefficient, constant):
        sys.exit('SceMsif root/curve table did not decode as expected')
    if not point_valid(generator, prime, coefficient, constant):
        sys.exit('SceMsif generator is not on its decoded curve')
    if point_multiply(order, generator, prime, coefficient) is not None:
        sys.exit('SceMsif generator does not have the decoded subgroup order')
    return table_key, iv, plain, curve, rmauth[RMAUTH_KEYS_OFFSET:RMAUTH_KEYS_OFFSET + 32]


def load_or_make_secret(path, size, maximum=None):
    if path.exists():
        value = path.read_bytes()
        if len(value) != size:
            sys.exit(f'{path}: expected {size} bytes, got {len(value)}')
        return value
    if maximum is None:
        value = os.urandom(size)
    else:
        value = (secrets.randbelow(maximum - 1) + 1).to_bytes(size, 'big')
    path.touch(mode=0o600)
    path.write_bytes(value)
    path.chmod(0o600)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--firmware', type=Path,
                        default=os.environ.get('FW_ROOT'), required='FW_ROOT' not in os.environ,
                        help='decrypted firmware root (default: FW_ROOT)')
    parser.add_argument('--out', type=Path, default=Path('build/msif-root'))
    args = parser.parse_args()

    table_key, iv, plain, curve, rmauth_keys = load_material(args.firmware)
    args.out.mkdir(parents=True, exist_ok=True)
    order = curve[3]
    private_bytes = load_or_make_secret(args.out / 'root_private.bin', SCALAR_SIZE, order)
    private = int.from_bytes(private_bytes, 'big')
    public = point_multiply(private, (curve[4], curve[5]), curve[0], curve[1])
    if not point_valid(public, curve[0], curve[1], curve[2]):
        sys.exit('generated MSIF public root is invalid')

    public_bytes = (public[0].to_bytes(SCALAR_SIZE, 'big') +
                    public[1].to_bytes(SCALAR_SIZE, 'big'))
    owned_plain = public_bytes + plain[2 * SCALAR_SIZE:]
    root_table = aes_cbc(table_key, iv, owned_plain)
    media_key = load_or_make_secret(args.out / 'media_key.bin', 16)
    auth_key = b''.join(
        Cipher(algorithms.AES(rmauth_keys[offset:offset + 16]),
               modes.ECB()).encryptor().update(media_key)
        for offset in (0, 16)
    )
    digest = hashlib.sha224(media_key).digest()
    signature = sign_digest(private, digest, curve)
    if not verify_digest(public, digest, signature, curve):
        sys.exit('generated MSIF card certificate does not verify')
    certificate = (bytes.fromhex('00000001') + signature[0].to_bytes(SCALAR_SIZE, 'big') +
                   signature[1].to_bytes(SCALAR_SIZE, 'big'))

    (args.out / 'root_public.bin').write_bytes(public_bytes)
    (args.out / 'root_table.bin').write_bytes(root_table)
    auth_key = auth_key[:24]
    (args.out / 'card_auth_key.bin').write_bytes(auth_key)
    (args.out / 'card_certificate.bin').write_bytes(certificate)
    print(f'private root    : {args.out / "root_private.bin"} ({SCALAR_SIZE} bytes)')
    print(f'public root     : {args.out / "root_public.bin"} ({len(public_bytes)} bytes)')
    print(f'root table      : {args.out / "root_table.bin"} ({len(root_table)} bytes)')
    print(f'media key       : {args.out / "media_key.bin"} ({len(media_key)} bytes)')
    print(f'card auth key   : {args.out / "card_auth_key.bin"} ({len(auth_key)} bytes)')
    print(f'card certificate: {args.out / "card_certificate.bin"} ({len(certificate)} bytes)')


if __name__ == '__main__':
    main()
