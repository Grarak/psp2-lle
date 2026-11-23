#!/usr/bin/env python3
"""Put a Qaf token signed under our own root key into a Syscon NVS image.

Second Loader derives a console's QA flags from a token in the Syscon's NVS, which it verifies
against an RSA key of Sony's. Nobody has the private half, so the psp2 machine's qaf-root
property names another modulus, and this tool holds its private half: it generates the pair
once, then writes the token, its signature and the matching SNVS version sector exactly where
Second Loader reads them (qemu/hw/arm/psp2-qaf.c has the format and the firmware addresses).

    tools/mkqaf.py --firmware $FW_ROOT --flags allow-magicgate,kernel-debug
    tools/boot_capture.py ... --qaf build/qaf

writes build/qaf/root.pem (private, never leaves this machine), build/qaf/root.bin (the 0x100
byte modulus the machine is given) and build/qaf/nvs.bin. The token's AES key and IV are read
from the firmware dump's own second_loader.bin and are not stored anywhere else.
"""
import argparse
import os
import struct
import sys
from pathlib import Path

from cryptography.hazmat.primitives import cmac, hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

NVS_SIZE = 0xb60
TOKEN, SIGNATURE, VERSION_SECTOR = 0x400, 0x5a0, 0x15 * 0x20
MC_EMULATION = 0x486                   # boot flag 5: bit 0 clear means ux0: is on the eMMC
KEY_OFFSET, IV_OFFSET = 0xbed4, 0xbef4

# (byte, mask) in the 0x10 QA flag bytes; psdevwiki KBL Param, "QA flags".
FLAGS = {
    'allow-magicgate': (0xb, 0x10),     # secure_kernel loads attribute-128 SELFs on a Tool
    'kernel-debug': (0xd, 0x01),        # deci4p_sdbgp, deci4p_sdrfp, deci4p_sdeci2p may start
    'system-debug': (0xd, 0x02),        # secure_kernel loads user SELFs from host0: (media type 7)
}


def aes_cmac(key, data):
    mac = cmac.CMAC(algorithms.AES(key))
    mac.update(data)
    return mac.finalize()


def encrypt_secure_nvs(nvs, keys):
    records = bytearray(b"\xff" * 0x400)
    for offset in range(0, 0x20, 4):
        struct.pack_into("<I", records, 0x20 + offset, 0xdeadbeef)
    struct.pack_into("<I", records, 0x60 + 8, 0x01000010)
    for record in range(0x20):
        tweak = (record * 2).to_bytes(16, "little")
        encryptor = Cipher(algorithms.AES(keys), modes.XTS(tweak)).encryptor()
        start = record * 0x20
        nvs[start:start + 0x20] = (encryptor.update(records[start:start + 0x20]) +
                                  encryptor.finalize())


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--firmware', type=Path,
                        default=os.environ.get('FW_ROOT'), required='FW_ROOT' not in os.environ,
                        help='decrypted firmware root (default: FW_ROOT)')
    parser.add_argument('--out', type=Path, default=Path('build/qaf'))
    parser.add_argument('--nvs', type=Path, help='start from this NVS image instead of an erased one')
    parser.add_argument('--flags', default='', help='comma separated: ' + ', '.join(FLAGS) +
                        ', or BYTE:MASK in hex')
    parser.add_argument('--device-type', type=lambda v: int(v, 0), default=0x0101,
                        help='the console ID halfword the machine puts in key slot 0x509')
    parser.add_argument('--version', type=lambda v: int(v, 0), default=1, help='Qaf version byte')
    parser.add_argument('--internal-storage', action='store_true',
                        help='development fallback: set memory-card emulation byte 0x486 so ux0: '
                             'uses eMMC; do not use this for a physical --msif card')
    args = parser.parse_args()

    loader = (args.firmware / 'SLB2_dec' / 'second_loader.bin').read_bytes()
    key, iv = loader[KEY_OFFSET:KEY_OFFSET + 32], loader[IV_OFFSET:IV_OFFSET + 16]

    args.out.mkdir(parents=True, exist_ok=True)
    pem = args.out / 'root.pem'
    if pem.exists():
        private = serialization.load_pem_private_key(pem.read_bytes(), None)
    else:
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem.touch(mode=0o600)
        pem.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                                              serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
    (args.out / 'root.bin').write_bytes(private.public_key().public_numbers().n.to_bytes(0x100, 'big'))
    secure_nvs_keys_path = args.out / "secure_nvs_keys.bin"
    if secure_nvs_keys_path.exists():
        secure_nvs_keys = secure_nvs_keys_path.read_bytes()
        if len(secure_nvs_keys) != 32:
            sys.exit(f"{secure_nvs_keys_path}: expected 32 bytes")
    else:
        secure_nvs_keys = os.urandom(32)
        secure_nvs_keys_path.write_bytes(secure_nvs_keys)

    flags = bytearray(0x10)
    for name in filter(None, args.flags.split(',')):
        byte, mask = FLAGS[name] if name in FLAGS else (int(part, 16) for part in name.split(':'))
        flags[byte] |= mask

    plain = bytearray(0x80)
    plain[5] = args.version             # byte 0 bit 0 clear: a token is present
    plain[0x24:0x26] = args.device_type.to_bytes(2, 'big')     # console ID, as slot 0x509 holds it
    plain[0x30:0x40] = flags
    plain[0x70:0x80] = aes_cmac(key, bytes(plain))
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    token = bytes(plain[:0x20]) + encryptor.update(bytes(plain[0x20:])) + encryptor.finalize()

    nvs = bytearray(args.nvs.read_bytes() if args.nvs else b'\xff' * NVS_SIZE)
    if len(nvs) != NVS_SIZE:
        sys.exit(f'{args.nvs}: expected a complete 0x{NVS_SIZE:x}-byte NVS image')
    encrypt_secure_nvs(nvs, secure_nvs_keys)
    nvs[TOKEN:TOKEN + 0x80] = token
    nvs[SIGNATURE:SIGNATURE + 0x100] = private.sign(token, padding.PKCS1v15(), hashes.SHA256())
    version = bytes([0, 0, 0, 0, args.version]) + bytes(11)
    nvs[VERSION_SECTOR:VERSION_SECTOR + 0x20] = version + aes_cmac(key, version)
    if args.internal_storage:
        nvs[MC_EMULATION] = 0x00
    (args.out / 'nvs.bin').write_bytes(nvs)
    print(f'{args.out}: flags {flags.hex()}, version {args.version}, '
          f'device type 0x{args.device_type:04x}')


if __name__ == '__main__':
    main()
