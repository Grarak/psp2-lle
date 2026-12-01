#!/usr/bin/env python3
"""Prepare a disposable emulator eMMC with real Enso boot payloads.

Copies the installation's disk layout, not its runtime behavior. Requires the
official release VPK, an existing firmware image, and hardware taiHEN files.
3.65 firmware takes Enso ex v5.0; retail 3.60 takes the original Enso v1.1, whose
boot payload is built for 3.60's NSBL. Both write the same boot area and
ur0:tai/boot_config.txt; only enso_ex also installs its os0 loader files.
Never use this on a physical device or an image currently open in QEMU.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import zipfile


VPK_SHA256 = 'd5e71dc4dfea9212c44c879a4cc321259b02b34bd2231eadfee97228f061008c'
CONFIG_SHA256 = '6710d7c221d699dd5f5a963062a9b6505a808f17803544b1ddd2d5c01ec2b635'
ENSO_REVISION = '0145b1c0f66eca827df3719b1ca222f931db506e'
NSBL_SHA256 = 'a9aa49b9f52fe47335bf5331300016312613647b4c22003a53303fb7f0279de3'
NSBL_360_SHA256 = 'c91e02a8323f064c503e5f67e670a61f5b898fb0ec4f4775697c9809074d57a1'
CONFIG_PROFILES = {
    CONFIG_SHA256: ('devkit-3.650.011',
                   '9f2ea1bf9a0bb3497aa48457c98e7c6d914b8413ce1efa22c7fa7a674d92446e'),
    '97ca9993f72d0fe6a1edcefacf0f88470fca12363341f784ae790b34a21deaeb':
        ('retail-3.65', 'f6ebd7b2cf4136814d3db27ca539b1d751ea555ee0a4d5570e6f91c5c73e006f'),
    'cd410eb86daf5fb61f96c8c11a2c8ec050ac95261a40ea7426b8d354b3d82b1a':
        ('retail-3.60', '3bcc0338a5464ce057f71bb62e0df7eba0838f03cdd4d5915b1f3855aaa7750c'),
    # psp2config_dolce, the PS TV's script
    'cdd831a400a38bfe10200944b5c175f148246d57c89402f8ba897e5d281778ef':
        ('retail-3.60', '39394d2f181b4bb3482b35b151953861a7be13361073eb766dc637fc1ce87f0b'),
}
# The release each profile boots with: the VPK, its tag commit, the NSBL its boot payload's
# addresses come from, whether it installs os0 loader files, and the firmware's version (the
# default HENkaku config spoofs the version the firmware already has).
ENSO_EX = dict(release='v5.0', vpk=VPK_SHA256, revision=ENSO_REVISION, nsbl=NSBL_SHA256,
               os0_files=True, version=0x03650000)
ENSO_V1 = dict(release='v1.1', vpk='3accac392ed3c2ed120f2f49a79664d3b538ddb761ffcc2bea247eb489d144c3',
               revision='40dd4706ced9dd676efa105f41c939ee1eae5fb3', nsbl=NSBL_360_SHA256,
               os0_files=False, version=0x03600000)
PROFILE_ENSO = {'devkit-3.650.011': ENSO_EX, 'retail-3.65': ENSO_EX, 'retail-3.60': ENSO_V1}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def config_segment_from_elf(raw):
    if (len(raw) < 52 or raw[:7] != b'\x7fELF\x01\x01\x01' or
            struct.unpack_from('<HH', raw, 16) != (0xfe04, 40)):
        raise ValueError('expected a little-endian SCE ARM RELEXEC ELF')
    offset = struct.unpack_from('<I', raw, 28)[0]
    size, count = struct.unpack_from('<HH', raw, 42)
    if size != 32 or not 1 <= count <= 64 or offset < 52 or offset + size * count > len(raw):
        raise ValueError('invalid boot-config program headers')
    kind, start, _, _, length, memory, _, _ = struct.unpack_from('<8I', raw, offset)
    if kind != 1 or not length or length > memory or start + length > len(raw):
        raise ValueError('invalid first boot-config LOAD segment')
    return raw[start:start + length]


def firmware_profile(segment_hash, self_hash, bootloader_hash):
    profile = CONFIG_PROFILES.get(segment_hash)
    if profile is None or profile[1] != self_hash:
        raise ValueError('boot config must match a pinned retail or DevKit SELF/segment pair')
    if bootloader_hash != PROFILE_ENSO[profile[0]]['nsbl']:
        raise ValueError('bootloader does not match the inspected Enso address layout')
    return profile[0]


def unsafe_homebrew_config(data=None, version=0x03650000):
    if data is None:
        data = struct.pack('<6I', 0x4c434c4d, 8, 1, 0, 1, version)
    if len(data) != 24:
        raise ValueError('henkaku_config.bin must contain six 32-bit fields')
    magic, version = struct.unpack_from('<2I', data)
    if magic != 0x4c434c4d or version < 8:
        raise ValueError('unsupported henkaku_config.bin magic or version')
    updated = bytearray(data)
    struct.pack_into('<I', updated, 12, 1)
    return bytes(updated)


def partitions(header, image_size):
    if len(header) != 512 or not header.startswith(b'Sony Computer Entertainment Inc.'):
        raise ValueError('not a Sony eMMC image')
    if header[510:] != b'\x55\xaa':
        raise ValueError('invalid eMMC signature')
    result = []
    for index in range(16):
        offset, size, code, kind, active = struct.unpack_from('<IIBBB', header, 0x50 + index * 17)
        if not code:
            continue
        if not offset or not size or (offset + size) * 512 > image_size:
            raise ValueError('partition outside image')
        if offset < 0x30:
            raise ValueError('boot area is occupied or Enso is already installed')
        result.append(dict(index=index, offset=offset * 512, size=size * 512,
                           code=code, kind=kind, active=active))
    return result


def select_partition(table, code, kind, active=None):
    matches = [part for part in table if part['code'] == code
               and (active is None or part['active'] == active)]
    if len(matches) != 1 or matches[0]['kind'] != kind:
        raise ValueError(f'expected one partition code={code}, type={kind}, active={active}')
    return matches[0]


def boot_config(segment, spawnwait_app=None):
    marker = b'#\n# PSP2 System Configuration for Release'
    if segment.count(marker) != 1:
        raise ValueError('expected one Vita release boot configuration')
    config = segment[segment.index(marker):].split(b'\0', 1)[0]
    config.decode('ascii')
    matches = list(re.finditer(rb'^- appspawn vs0:vsh/shell/shell\.self[^\r\n]*$', config, re.MULTILINE))
    if len(matches) != 1 or b'taihen.skprx' in config:
        raise ValueError('ambiguous or already modified boot configuration')
    offset = matches[0].start()
    launch = b''
    if spawnwait_app:
        launch = b'- spawnwait\t' + spawnwait_app.encode('ascii') + b'\n'
    return (config[:offset] + b'- load\tur0:tai/taihen.skprx\n'
            b'- load\tur0:tai/henkaku.skprx\n' + launch + config[offset:])


def install_boot_area(image, header, os0, payload):
    if len(payload) != 0x6000:
        raise ValueError('invalid Enso boot payload size')
    modified = bytearray(header)
    struct.pack_into('<I', modified, 0x50 + os0['index'] * 17, 2)
    with image.open('r+b') as stream:
        stream.seek(512)
        if any(value not in (0, 0xaa, 0xff) for value in stream.read(0x6000 - 512)):
            raise ValueError('reserved eMMC boot area contains data; refusing to overwrite')
        stream.seek(1024)
        stream.write(payload[1024:])
        stream.seek(512)
        stream.write(header)
        stream.seek(0)
        stream.write(modified)


def install_ur0(image, partition, stage, data):
    subprocess.run([
        'docker', 'run', '--rm', '--network=none', '--privileged',
        '-v', f'{image}:/emmc.img', '-v', f'{stage}:/stage:ro', '-v', f'{data}:/data:ro',
        'debian:bookworm-slim', 'sh', '-eu', '-c',
        'mkdir /mnt/ur0; '
        'mount -t exfat -o "loop,offset=$1,sizelimit=$2" /emmc.img /mnt/ur0; '
        "trap 'umount /mnt/ur0' EXIT; "
        'test ! -e /mnt/ur0/tai; '
        'mkdir /mnt/ur0/tai; cp -r /stage/. /mnt/ur0/tai/; '
        'mkdir -p /mnt/ur0/data; cp -r /data/. /mnt/ur0/data/; sync',
        'install-enso', str(partition['offset']), str(partition['size'])], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware', type=Path, required=True)
    parser.add_argument('--model', choices=('vita', 'dolce'), default='vita',
                        help="the console's boot script, as Enso's installer picks it: "
                             'psp2config_dolce for a PS TV')
    parser.add_argument('--boot-config-elf', type=Path,
                        help="existing decrypted psp2config ELF of --model; its segment and "
                             'original firmware SELF must match the pinned profile')
    parser.add_argument('--emmc', type=Path, required=True, help='base image, read only')
    parser.add_argument('--enso-vpk', type=Path, required=True, help='official Enso release VPK: ex v5.0 for 3.65, v1.1 for retail 3.60')
    parser.add_argument('--tai-dir', type=Path, required=True,
                        help='taihen.skprx, henkaku.skprx, optional config.txt and plugins; copied unchanged')
    parser.add_argument('--unsafe-homebrew', action='store_true',
                        help='enable HENkaku unsafe homebrew in the disposable image; '
                             'preserve other existing HENkaku settings')
    parser.add_argument('--spawnwait-app', metavar='VITA_PATH',
                        help='testing only: run one app after taiHEN/HENkaku and wait before shell; '
                             'for example ux0:app/PSP2TEST0/eboot.bin')
    parser.add_argument('--ur0-data', type=Path, action='append', default=[], metavar='FILE',
                        help='copy a file into ur0:data/ (repeatable), such as the DevKit '
                             'libraries a retail port loads from there (Razor)')
    parser.add_argument('--out', type=Path, required=True, help='new directory; refuses overwrites')
    args = parser.parse_args()
    firmware = args.firmware.expanduser().resolve()
    original = args.emmc.expanduser().resolve(strict=True)
    if not original.is_file():
        parser.error('--emmc must be a regular file, never a device')
    output = args.out.expanduser().resolve()
    try:
        segment = (config_segment_from_elf(args.boot_config_elf.read_bytes())
                   if args.boot_config_elf else
                   (firmware / f'fs_dec/os0/psp2config_{args.model}.skprx.seg00').read_bytes())
        profile = firmware_profile(sha256(segment),
            sha256((firmware / f'fs/os0/psp2config_{args.model}.skprx').read_bytes()),
            sha256((firmware / 'SLB2_dec/nsbl.bin').read_bytes()))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    enso = PROFILE_ENSO[profile]
    package = args.enso_vpk.read_bytes()
    if sha256(package) != enso['vpk']:
        parser.error(f'Enso VPK does not match the pinned upstream {enso["release"]} release '
                     f'this firmware boots with')
    source = args.tai_dir.expanduser().resolve(strict=True)
    if source == output or source in output.parents:
        parser.error('--out must not be inside --tai-dir')
    if not source.is_dir() or any(path.is_symlink() for path in source.rglob('*')):
        parser.error('--tai-dir must be a directory without symbolic links')
    for name in ('taihen.skprx', 'henkaku.skprx'):
        if not (source / name).is_file() or not (source / name).read_bytes().startswith(b'SCE\0'):
            parser.error(f'--tai-dir needs a valid {name}')
    if any(path.is_dir() or path.suffix not in ('.skprx', '.suprx', '.txt', '.bin')
           for path in source.iterdir()):
        parser.error('--tai-dir must contain only tai plugin/config files, not an entire home or firmware tree')
    with original.open('rb') as stream:
        header = stream.read(512)
    table = partitions(header, original.stat().st_size)
    os0 = select_partition(table, 3, 6, 1)
    ur0 = select_partition(table, 7, 7)
    if args.spawnwait_app:
        try:
            args.spawnwait_app.encode('ascii')
        except UnicodeEncodeError:
            parser.error('--spawnwait-app must be ASCII')
        if (not re.fullmatch(r'(?:ux0|ur0|vs0):[A-Za-z0-9_.\-/]+', args.spawnwait_app)
                or '..' in args.spawnwait_app.split(':', 1)[1].split('/')):
            parser.error('--spawnwait-app must be an absolute Vita path without parent traversal')
    config = boot_config(segment, args.spawnwait_app)
    if (source / 'boot_config.txt').exists() and (source / 'boot_config.txt').read_bytes() != config:
        parser.error('supply tai plugin files without boot_config.txt; boot config must match emulated firmware')
    for path in args.ur0_data:
        if not path.is_file() or path.is_symlink() or path.suffix not in ('.suprx', '.skprx', '.txt', '.ini', '.bin'):
            parser.error(f'--ur0-data {path}: needs a regular module, text or binary file')
    henkaku_config = None
    if args.unsafe_homebrew:
        config_path = source / 'henkaku_config.bin'
        try:
            henkaku_config = unsafe_homebrew_config(
                config_path.read_bytes() if config_path.exists() else None, enso['version'])
        except ValueError as error:
            parser.error(str(error))
    output.mkdir(parents=True, exist_ok=False)
    stage = output / 'tai'
    shutil.copytree(source, stage)
    (stage / 'boot_config.txt').write_bytes(config)
    if henkaku_config is not None:
        (stage / 'henkaku_config.bin').write_bytes(henkaku_config)
    if not (stage / 'config.txt').exists():
        (stage / 'config.txt').write_bytes(b'*KERNEL\n')
    image = output / 'emmc.img'
    subprocess.run(['cp', '--reflink=auto', '--sparse=always', '--', str(original), str(image)], check=True)
    from pyfatfs.PyFatFS import PyFatFS
    from fat_aliases import repair_aliases
    with zipfile.ZipFile(args.enso_vpk) as archive:
        payload = archive.read('fat.bin')
        with PyFatFS(str(image), offset=os0['offset'], preserve_case=True) as filesystem:
            saved = filesystem.readbytes(f'/psp2config_{args.model}.skprx')
            if saved != (firmware / f'fs/os0/psp2config_{args.model}.skprx').read_bytes():
                raise ValueError('base image boot config does not match original firmware')
            if filesystem.exists('/ex') or filesystem.exists('/e2x_ckldr.skprx'):
                raise ValueError('base image already contains Enso files')
            if enso['os0_files']:
                filesystem.makedir('/ex')
                for name in ('e2xhencfg.skprx', 'e2xculogo.skprx', 'boot_list.txt', 'bootlogo.raw'):
                    filesystem.writebytes('/ex/' + name, archive.read(name))
                filesystem.writebytes('/e2x_ckldr.skprx', archive.read('e2x_ckldr.skprx'))
                repair_aliases(filesystem, apply=True)
    data = output / 'ur0-data'
    data.mkdir()
    for path in args.ur0_data:
        shutil.copyfile(path, data / path.name)
    install_ur0(image, ur0, stage, data)
    install_boot_area(image, header, os0, payload)
    manifest = {
        'version': 1, 'mode': 'enso-ex' if enso['os0_files'] else 'enso', 'firmware': str(firmware), 'base_emmc': str(original),
        'firmware_profile': profile, 'model': args.model, 'config_segment_sha256': sha256(segment),
        'boot_config_elf': str(args.boot_config_elf.resolve()) if args.boot_config_elf else None,
        'enso_release': enso['release'], 'enso_revision': enso['revision'], 'vpk_sha256': enso['vpk'],
        'original_config_sha256': sha256(saved), 'boot_config_sha256': sha256(config),
        'spawnwait_app': args.spawnwait_app,
        'tai_files': {str(path.relative_to(stage)): sha256(path.read_bytes())
                      for path in sorted(stage.rglob('*')) if path.is_file()},
        'scope': 'real Enso boot core and default base plugins; no recovery installation',
    }
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Prepared {output}; boot with tools/boot_capture.py --taihen {output}')


if __name__ == '__main__':
    main()
