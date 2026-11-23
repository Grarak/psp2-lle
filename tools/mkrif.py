#!/usr/bin/env python3
"""Craft a licence (rif) accepted by genuine SceNpDrm and DecBindData.

The RIF signature is rooted in a locally owned RSA-2048 key because Sony's private signing
key is unavailable. The title-key wrapping itself is not emulated: this tool extracts the
firmware's GetEKc revision-0 AES key and DecBindData HMAC key from the user's decrypted
kprx_auth_sm, decrypts SceNpDrm's EKc blob, builds the exact 0x90-byte seed, and AES-CBC wraps
the requested klicensee. Sony's kprx_auth_sm then performs the genuine HMAC and decrypt path.

    tools/mkrif.py --firmware "$FW_ROOT" --title TITLEID --content-id CONTENT_ID \
        --work-bin build/npdrm-root/inspect/work.bin

writes build/npdrm-root/rif_rsa_root.pem + .bin, klicensee.bin, the fixed-name RIF, and a
license/app/<title>/ tree ready to copy into ux0.
"""
import argparse
import hashlib
import hmac
import os
import struct
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

RIF_SIZE = 0x200
RSA_SIZE = 0x100
KPRX_GET_EKC_KEY0_VA = 0x8126dc
KPRX_DECBIND_HMAC_KEY0_VA = 0x8127dc
NPDRM_EKC_BLOB_VA = 0x810111d0
NPDRM_EKC_BLOB_SIZE = 0xc0
NPDRM_RIF_NAME_KEY_VA = 0x81011290


def aes_ecb(key, data, decrypt=False):
    c = Cipher(algorithms.AES(key), modes.ECB())
    ctx = c.decryptor() if decrypt else c.encryptor()
    return ctx.update(data) + ctx.finalize()


def aes_cbc(key, iv, data):
    ctx = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return ctx.update(data) + ctx.finalize()


def read_elf_va(path, address, size, description):
    data = path.read_bytes()
    if data[:6] != b'\x7fELF\x01\x01':
        raise SystemExit(f'{path}: expected a little-endian ELF32 file')
    program_offset = struct.unpack_from('<I', data, 0x1c)[0]
    entry_size, entry_count = struct.unpack_from('<HH', data, 0x2a)
    for index in range(entry_count):
        offset = program_offset + index * entry_size
        segment_type, file_offset, virtual_address = struct.unpack_from('<III', data, offset)
        file_size = struct.unpack_from('<I', data, offset + 0x10)[0]
        relative = address - virtual_address
        if segment_type == 1 and 0 <= relative and relative + size <= file_size:
            return data[file_offset + relative:file_offset + relative + size]
    raise SystemExit(f'{path}: no load segment contains {description} at 0x{address:x}')


def decbind_material(kprx_auth, npdrm_elf):
    get_ekc_key = read_elf_va(kprx_auth, KPRX_GET_EKC_KEY0_VA, 16,
                             'GetEKc revision-0 key')
    hmac_key = read_elf_va(kprx_auth, KPRX_DECBIND_HMAC_KEY0_VA, 16,
                          'DecBindData revision-0 HMAC key')
    encrypted_ekc = read_elf_va(npdrm_elf, NPDRM_EKC_BLOB_VA,
                                NPDRM_EKC_BLOB_SIZE, 'SceNpDrm EKc blob')
    ekc = aes_ecb(get_ekc_key, encrypted_ekc, decrypt=True)
    return ekc[0x20:0x40], hmac_key


def fixed_rif_name(npdrm_elf):
    """GetFixedRifName: hex of AES-ECB-enc(SceNpDrm's rif name key, LE words [1, 0, 0, 0])."""
    key = read_elf_va(npdrm_elf, NPDRM_RIF_NAME_KEY_VA, 16, 'SceNpDrm rif name key')
    block = struct.pack('<IIII', 1, 0, 0, 0)
    enc = aes_ecb(key, block)
    e = struct.unpack('<IIII', enc)

    def bswap32(v):
        return struct.unpack('>I', struct.pack('<I', v))[0]

    return '%016x%016x' % ((bswap32(e[0]) << 32) | bswap32(e[1]),
                           (bswap32(e[2]) << 32) | bswap32(e[3])) + '.rif'


def load_or_make_key(path, kind):
    if path.exists():
        if kind == 'rsa':
            return serialization.load_pem_private_key(path.read_bytes(), password=None)
        return path.read_bytes()
    if kind == 'rsa':
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption()))
        return key
    key = os.urandom(16)
    path.write_bytes(key)
    return key


def encode_rsa_modulus(rsa_key):
    return rsa_key.public_key().public_numbers().n.to_bytes(RSA_SIZE, 'little')


def sign_rif(rsa_key, rif):
    return rsa_key.sign(bytes(rif[:RSA_SIZE]), padding.PKCS1v15(), hashes.SHA256())


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--out', type=Path, default=Path('build/npdrm-root'))
    p.add_argument('--firmware', type=Path,
                   default=os.environ.get('FW_ROOT'), required='FW_ROOT' not in os.environ,
                   help='decrypted firmware root containing SLB2_dec and fs_dec (default: FW_ROOT)')
    p.add_argument('--kprx-auth', type=Path,
                   help='decrypted kprx_auth_sm.elf (default: FIRMWARE/SLB2_dec)')
    p.add_argument('--npdrm-elf', type=Path,
                   help='decrypted npdrm.skprx.elf (default: FIRMWARE/fs_dec/os0/kd/bootimage)')
    p.add_argument('--title', required=True, help="the title's ID, as in its param.sfo")
    p.add_argument('--content-id', required=True,
                   help="the title's content ID (param.sfo CONTENT_ID)")
    p.add_argument('--work-bin', type=Path,
                   default=Path('build/npdrm-root/inspect/work.bin'),
                   help='NoNpDRM sce_sys/package/work.bin to take the raw klicensee from')
    p.add_argument('--klicensee', help='16 raw bytes, hex (default: work.bin+0x50)')
    args = p.parse_args()

    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    rsa_key = load_or_make_key(out / 'rif_rsa_root.pem', 'rsa')
    kprx_auth = args.kprx_auth or args.firmware / 'SLB2_dec/kprx_auth_sm.elf'
    npdrm_elf = args.npdrm_elf or args.firmware / 'fs_dec/os0/kd/bootimage/npdrm.skprx.elf'
    seed_prefix, hmac_key = decbind_material(kprx_auth, npdrm_elf)

    modulus = encode_rsa_modulus(rsa_key)
    (out / 'rif_rsa_root.bin').write_bytes(modulus)

    if args.klicensee:
        klicensee = bytes.fromhex(args.klicensee)
    else:
        work = args.work_bin.read_bytes()
        if len(work) < 0x60:
            sys.exit(f'{args.work_bin}: too short for a rif')
        klicensee = work[0x50:0x60]
    if len(klicensee) != 16:
        sys.exit(f'klicensee must be 16 bytes, got {len(klicensee)}')
    (out / 'klicensee.bin').write_bytes(klicensee)

    rif = bytearray(RIF_SIZE)
    struct.pack_into('>H', rif, 0x00, 1)          # version
    struct.pack_into('>H', rif, 0x02, 1)          # minor (must be <= 1)
    struct.pack_into('>H', rif, 0x04, 1)          # licence type: non-zero -> RSA verify path
    struct.pack_into('>H', rif, 0x06, 0x000d)     # flags: byte7 '\r' -> DecBindData branch
    struct.pack_into('>Q', rif, 0x08, 0)          # account id
    rif[0x10:0x10 + len(args.content_id)] = args.content_id.encode()
    # 0x60/0x68 start/end time stay 0 (no window); 0x9c flags2 stays 0; 0xfc stays 0
    seed = seed_prefix + bytes(rif[:0x70])
    digest = hmac.new(hmac_key, seed, hashlib.sha256).digest()
    rif[0xa0:0xb0] = aes_cbc(digest[:16], digest[16:], klicensee)

    signature = sign_rif(rsa_key, rif)
    rif[RSA_SIZE:RSA_SIZE + len(signature)] = signature

    name = fixed_rif_name(npdrm_elf)
    rif_path = out / name
    rif_path.write_bytes(bytes(rif))

    lic = out / 'license' / 'app' / args.title
    lic.mkdir(parents=True, exist_ok=True)
    (lic / name).write_bytes(bytes(rif))

    print(f'rif name      : {name}')
    print(f'rif           : {rif_path} ({len(rif)} bytes)')
    print(f'klicensee     : {klicensee.hex()}')
    print(f'decbind seed  : {seed_prefix.hex()} + rif[0:0x70]')
    print(f'wrapped key   : {rif[0xa0:0xb0].hex()}')
    print(f'rsa modulus   : {(out / "rif_rsa_root.bin").resolve()}')
    print(f'install tree  : {(out / "license").resolve()} -> ux0:license/app/{args.title}/')


if __name__ == '__main__':
    main()
