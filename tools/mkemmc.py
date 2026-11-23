#!/usr/bin/env python3
"""Build the raw eMMC image for the psp2 QEMU machine from a decrypted 3.650.011 firmware tree.

    .venv/bin/python tools/mkemmc.py --firmware "$FW_ROOT" [--out build/emmc.img]

Layout follows the Sony master block (master_block_t in Ensō's installer)
and what NSKBL's init_part (0x5101ff20) actually reads:
  - sector 0: magic "Sony Computer Entertainment Inc.", 0xAA55 at 0x1fe,
    partition table at 0x50, 16 entries of 0x11 bytes {off, sz, code, type, active, flags, unk}
  - os0 = first entry with code 3 and active bit set; its PBR is parsed as FAT12/16/32.

The file sets of os0, vs0 and sa0 are the decrypted update package's FAT16 image of each
(PUP_dec/os0.bin, vs0.bin, sa0.bin), which is what the updater writes. Their authenticated SELFs
remain encrypted and are copied byte for byte. Sony's kprx_auth_sm running on the emulated secure core verifies their signatures,
constructs their original credentials and decrypts their segments. The firmware itself is never
modified.

os0:kd/bootimage.skprx stays the boot image container, as on the console; its modules are not also
laid out as loose files. vs0_tarpatch, which the updater applies over vs0, is overlaid from fs/.
vs0_chmod is not applied, since FAT16 has no permissions.

The SLB2 partitions stay empty. The eMMC copies hold per-console .enp_ files that are in no dump,
and the kernel does not use them: NSKBL comes in through -bios and the secure kernel through
cmep=. The eMMC model wants a power-of-2 image up to 2 GB and any multiple of 512 bytes above
it, where it switches to sector addressing as the console's own 4 GB part does: --size-mb 8192
--ux0-mb 6144 boots and mounts a 6 GB ux0:.
"""
import argparse
import os
import shutil
import struct
import subprocess
import sys

SECTOR = 0x200
MAGIC = b'Sony Computer Entertainment Inc.'

# partition codes / types from enso_ex
P_IDSTOR, P_SLB2, P_OS0, P_VS0, P_VD0, P_UR0, P_UX0, P_SA0, P_PD0 = 1, 2, 3, 4, 5, 7, 8, 0xC, 0xE
T_FAT16, T_EXFAT, T_RAW = 6, 7, 0xDA


def place(data, rel, stage, stats):
    """Copy one firmware file into a generated partition staging tree."""
    dst = os.path.join(stage, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'wb') as f:
        f.write(data)
    stats['copied'] += 1
    if data[:4] == b'SCE\0':
        stats['certified'] += 1


def fat_tree(img):
    """Every directory and file of a FAT image, as (relative path, contents or None for a directory)."""
    from pyfatfs.PyFatFS import PyFatFS
    fs = PyFatFS(img, read_only=True)
    try:
        for path, dirs, files in fs.walk('/'):
            base = path.strip('/')
            for d in dirs:
                yield os.path.join(base, d.name), None
            for f in files:
                rel = os.path.join(base, f.name)
                yield rel, fs.readbytes('/' + rel)
    finally:
        fs.close()


def build_stage(firmware, part, stage, overlay=None):
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    stats = {'copied': 0, 'certified': 0}
    for rel, data in fat_tree(os.path.join(firmware, 'PUP_dec', part + '.bin')):
        if data is None:
            os.makedirs(os.path.join(stage, rel), exist_ok=True)
        else:
            place(data, rel, stage, stats)
    if overlay:
        src = os.path.join(firmware, 'fs', overlay)
        for base, _, files in os.walk(src):
            for f in files:
                rel = os.path.relpath(os.path.join(base, f), src)
                with open(os.path.join(base, f), 'rb') as fh:
                    place(fh.read(), rel, stage, stats)
    return stats


def make_fat16(img, size_bytes, stage, label):
    if os.path.exists(img):
        os.unlink(img)
    subprocess.run(['mkfs.fat', '-F', '16', '-S', str(SECTOR), '-n', label, '-C', img,
                    str(size_bytes // 1024)], check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    from pyfatfs.PyFatFS import PyFatFS
    fs = PyFatFS(img, read_only=False)
    for root, dirs, files in os.walk(stage):
        rel = os.path.relpath(root, stage)
        base = '/' if rel == '.' else '/' + rel
        for d in sorted(dirs):
            fs.makedir(os.path.join(base, d))
        for f in sorted(files):
            with open(os.path.join(root, f), 'rb') as fh:
                fs.writebytes(os.path.join(base, f), fh.read())
    # NSKBL can match a truncated 8.3 alias before a later exact LFN. Avoid
    # aliases such as DECI4P_S.SKP shadowing deci4p_sdfmgr.skprx.
    from fat_aliases import repair_aliases
    repair_aliases(fs, apply=True)
    fs.close()


def fat_volume_bytes(img):
    with open(img, 'rb') as f:
        bs = f.read(0x24)
    total = struct.unpack_from('<H', bs, 0x13)[0] or struct.unpack_from('<I', bs, 0x20)[0]
    return struct.unpack_from('<H', bs, 0x0b)[0] * total


def exfat_checksum(data, skip=(), csum=0):
    """exFAT's rotate-right-and-add checksum, used for the boot region and the upcase table."""
    for i, byte in enumerate(data):
        if i in skip:
            continue
        csum = (((csum >> 1) | ((csum & 1) << 31)) + byte) & 0xffffffff
    return csum


def upcase_table():
    """An identity upcase table with the Latin letters folded, as 0x10000 little-endian entries.

    The table is volume data, not a fixed constant: the driver uses whatever the volume carries,
    and only the checksum in the directory entry has to match. Folding ASCII and Latin-1 is enough
    for the paths the shell creates (ur0:shell/db/app.db)."""
    table = bytearray()
    for code in range(0x10000):
        upper = code
        if 0x61 <= code <= 0x7a or 0xe0 <= code <= 0xfe and code != 0xf7:
            upper = code - 0x20
        table += struct.pack('<H', upper)
    return bytes(table)


def exfat_entry_set(name, attributes, first_cluster, length, upcase):
    """The directory entries of one file or directory: File, Stream Extension, File Name."""
    units = name.encode('utf-16-le')
    names = [units[i:i + 30] for i in range(0, len(units), 30)]
    name_hash = 0
    for i in range(0, len(units), 2):
        upper = struct.unpack_from('<H', upcase, struct.unpack_from('<H', units, i)[0] * 2)[0]
        for byte in struct.pack('<H', upper):
            name_hash = (((name_hash >> 1) | ((name_hash & 1) << 15)) + byte) & 0xffff
    entries = bytearray(32 * (2 + len(names)))
    stamp = (2016 - 1980) << 25 | 1 << 21 | 1 << 16          # 2016-01-01 00:00:00
    struct.pack_into('<BBHH2xIII', entries, 0, 0x85, 1 + len(names), 0, attributes,
                     stamp, stamp, stamp)
    # Allocation possible, set on every stream extension, and a FAT chain: an empty file
    # has first cluster 0 and length 0.
    struct.pack_into('<BBxBH2xQ4xIQ', entries, 32, 0xc0, 0x01, len(units) // 2, name_hash,
                     length, first_cluster, length)
    for i, part in enumerate(names):
        entries[64 + i * 32] = 0xc1
        entries[64 + i * 32 + 2:64 + i * 32 + 2 + len(part)] = part
    checksum = 0
    for i, byte in enumerate(entries):
        if i not in (2, 3):
            checksum = (((checksum >> 1) | ((checksum & 1) << 15)) + byte) & 0xffff
    struct.pack_into('<H', entries, 2, checksum)
    return bytes(entries)


def make_exfat(img, sectors, label, tree=None):
    """An exFAT volume for ur0, ux0 or pd0, empty or holding the host directory `tree`.

    A retail console leaves the factory with ur0 already formatted, and nothing in the firmware
    dump can create a volume: no module carries the "EXFAT   " signature, and exfatfs only mounts.
    So the image has to ship the filesystem, or SceLsdb cannot open ur0:shell/db/app.db and the
    shell faults applying a theme with no livespace database behind it.

    SceExfatfs checks what it reads at mount: bytes 0x0b and 0x0c zero, a
    bytes-per-sector shift of 9 to 12 giving at most 2048 bytes, the two shifts summing to at most
    0x19, and the boot region checksum in sector 11."""
    bps_shift, spc_shift = 9, 6                 # 512 byte sectors, 32 KiB clusters
    spc = 1 << spc_shift
    cluster_size = SECTOR << spc_shift
    fat_off = 128                               # after the 24 boot sectors, cluster aligned

    fat_len = 1
    for _ in range(8):                          # heap start and FAT size define each other
        heap_off = -(-(fat_off + fat_len) // spc) * spc
        cluster_count = (sectors - heap_off) // spc
        want = -(-(cluster_count + 2) * 4 // SECTOR)
        if want == fat_len:
            break
        fat_len = want
    if cluster_count < 16:
        sys.exit(f'{label} partition too small for an exFAT volume')

    upcase = upcase_table()
    bitmap_bytes = -(-cluster_count // 8)
    runs = [('bitmap', 2, -(-bitmap_bytes // cluster_size))]
    runs.append(('upcase', runs[-1][1] + runs[-1][2], -(-len(upcase) // cluster_size)))
    # The tree goes in after the system runs, one contiguous run per directory and file,
    # walked depth first. A directory's run holds its entry sets; the root's starts with the
    # label, bitmap and upcase entries, three entries ahead of its children.
    nodes, next_cluster = [], None

    def plan(path, extra):
        children = sorted(os.listdir(path)) if path else []
        size = 32 * extra + sum(32 * (2 + -(-len(name) // 15)) for name in children)
        node = dict(path=path, children=[], dir=True, size=-(-max(size, 1) // cluster_size) * cluster_size)
        nodes.append(node)
        for name in children:
            full = os.path.join(path, name)
            if os.path.isdir(full):
                child = plan(full, 0)
            else:
                child = dict(path=full, dir=False, size=os.path.getsize(full))
                nodes.append(child)
            child['name'] = name
            node['children'].append(child)
        return node

    root_node = plan(tree, 3)
    runs.append(('root', runs[-1][1] + runs[-1][2], root_node['size'] // cluster_size))
    next_cluster = runs[-1][1] + runs[-1][2]
    root_node['cluster'] = runs[-1][1]
    for node in nodes[1:]:
        count = -(-node['size'] // cluster_size)
        node['cluster'] = next_cluster if count else 0
        next_cluster += count
        if count:
            runs.append((node['path'], node['cluster'], count))
    first = dict((name, start) for name, start, _ in runs)
    used = next_cluster - 2                     # clusters taken, counted from cluster 2
    if used > cluster_count:
        sys.exit(f'{label} partition too small for {tree}')

    fat = bytearray(struct.pack('<II', 0xfffffff8, 0xffffffff))
    for _, start, count in runs:
        for n in range(count):
            fat += struct.pack('<I', 0xffffffff if n == count - 1 else start + n + 1)
    fat += b'\0' * ((cluster_count + 2) * 4 - len(fat))

    bitmap = bytearray(bitmap_bytes)
    for cluster in range(used):
        bitmap[cluster // 8] |= 1 << (cluster % 8)

    name = label.upper()[:11]
    root = bytearray()
    entry = bytearray(32)                       # volume label: type, length, 11 UTF-16 characters
    entry[0], entry[1] = 0x83, len(name)
    entry[2:2 + len(name) * 2] = name.encode('utf-16-le')
    root += entry
    root += struct.pack('<BB18xIQ', 0x81, 0, first['bitmap'], bitmap_bytes)
    root += struct.pack('<B3xI12xIQ', 0x82, exfat_checksum(upcase), first['upcase'], len(upcase))

    def listing(node):
        data = bytearray()
        for child in node['children']:
            data += exfat_entry_set(child['name'], 0x10 if child['dir'] else 0x20,
                                    child['cluster'], child['size'], upcase)
        return data

    root += listing(root_node)
    root += b'\0' * (root_node['size'] - len(root))

    vbr = bytearray(SECTOR)
    vbr[0:11] = b'\xeb\x76\x90' + b'EXFAT   '
    struct.pack_into('<QQIIIIIIHHBBBBB', vbr, 0x40,
                     0,                         # partition offset, unused by the driver
                     sectors, fat_off, fat_len, heap_off, cluster_count, first['root'],
                     0x50325055,                # volume serial
                     0x0100, 0,                 # revision 1.00, no flags
                     bps_shift, spc_shift, 1, 0x80, 0)
    vbr[0x1fe:0x200] = b'\x55\xaa'
    ext = bytearray(SECTOR)
    ext[0x1fc:0x200] = b'\x00\x00\x55\xaa'
    boot = bytes(vbr) + bytes(ext) * 8 + bytes(SECTOR) * 2
    checksum = exfat_checksum(boot, skip=(0x6a, 0x6b, 0x70))
    boot += struct.pack('<I', checksum) * (SECTOR // 4)

    with open(img, 'wb') as f:
        f.truncate(sectors * SECTOR)
        f.write(boot)                           # main boot region
        f.write(boot)                           # backup, sectors 12 to 23
        f.seek(fat_off * SECTOR)
        f.write(fat)
        f.seek((heap_off + (first['bitmap'] - 2) * spc) * SECTOR)
        f.write(bitmap)
        f.seek((heap_off + (first['upcase'] - 2) * spc) * SECTOR)
        f.write(upcase)
        f.seek((heap_off + (first['root'] - 2) * spc) * SECTOR)
        f.write(root)
        for node in nodes[1:]:
            if not node['cluster']:
                continue
            f.seek((heap_off + (node['cluster'] - 2) * spc) * SECTOR)
            if node['dir']:
                data = listing(node)
                f.write(bytes(data) + b'\0' * (node['size'] - len(data)))
            else:
                with open(node['path'], 'rb') as source:
                    shutil.copyfileobj(source, f)
    return cluster_count * cluster_size


def idstorage(sectors):
    """A formatted but empty IdStorage partition: a one-sector mapping table of 16-bit leaf ids
    (0xFFF5 marks the sectors the table itself occupies, 0xFFFF an unallocated leaf), followed by
    the leaves. Per-console leaves (the signed SMI leaf, MAC addresses, serial) are not in the
    dump and cannot be forged, so no leaf is allocated."""
    table = bytearray(b'\xff\xff' * (SECTOR // 2))
    struct.pack_into('<H', table, 0, 0xfff5)
    return bytes(table) + bytes(SECTOR * (sectors - 1))


def part_entry(off, sz, code, ptype, active, flags=0x0f0f):
    return struct.pack('<IIBBBIH', off, sz, code, ptype, active, flags, 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--firmware', default=os.environ.get('FW_ROOT'),
                    required='FW_ROOT' not in os.environ,
                    help='decrypted firmware root (default: FW_ROOT)')
    ap.add_argument('--out', default='build/emmc.img')
    ap.add_argument('--build', default='build/emmc')
    ap.add_argument('--sa0-image', help='explicit factory sa0 FAT image when the PUP omits it')
    ap.add_argument('--size-mb', type=int, default=1024,
                    help='QEMU wants a power of two up to 2048')
    ap.add_argument('--os0-mb', type=int, default=32)
    ap.add_argument('--vs0-mb', type=int, default=256)
    ap.add_argument('--vd0-mb', type=int, default=32)
    ap.add_argument('--ux0-mb', type=int, default=256,
                    help='the internal ux0 (exFAT, partition code 8) consoles with built-in storage '
                         'have; 0 leaves it out. The firmware mounts it only when the Syscon NVS '
                         'has the memory card emulation flag set (tools/mkqaf.py '
                         '--internal-storage, which the launchers pass)')
    ap.add_argument('--pd0', metavar='DIR',
                    help='a pd0 (exFAT, partition code 0xE) holding DIR, laid out as pd0:. Retail '
                         'consoles ship it from the factory and the preinst update package, which is '
                         'not part of the main one. SceShell plays pd0:data/systembgm/home.at9 as the '
                         'home screen music')
    a = ap.parse_args()

    stages = {}
    for part, overlay in (('os0', None), ('vs0', 'vs0_tarpatch')):
        stage = os.path.join(a.build, part)
        stats = build_stage(a.firmware, part, stage, overlay)
        stages[part] = stage
        print(f'{part}: {stats["copied"]} files copied byte-for-byte '
              f'({stats["certified"]} SCE certified files)')

    images = {}
    for part, size_mb in (('os0', a.os0_mb), ('vs0', a.vs0_mb)):
        images[part] = os.path.join(a.build, part + '.fat16')
        make_fat16(images[part], size_mb << 20, stages[part], part)
    # vd0 is the writable registry/error-history volume. It is not part of the
    # update package: RegistryMgr creates /registry and seeds it from
    # os0:kd/registry.db0 on first boot.
    vd0_stage = os.path.join(a.build, 'vd0')
    shutil.rmtree(vd0_stage, ignore_errors=True)
    os.makedirs(vd0_stage)
    images['vd0'] = os.path.join(a.build, 'vd0.fat16')
    make_fat16(images['vd0'], a.vd0_mb << 20, vd0_stage, 'vd0')
    images['sa0'] = a.sa0_image or os.path.join(a.firmware, 'PUP_dec', 'sa0.bin')
    if not os.path.isfile(images['sa0']):
        sys.exit('sa0 is factory data not supplied by this PUP; provide --sa0-image')

    total_sectors = (a.size_mb << 20) // SECTOR
    # Offsets follow enso_ex/psdevwiki: idstorage @0x200, SLB2 @0x4000 (two 0x2000-sector copies),
    # then os0 (FAT16, active), sa0 (FAT16), vs0 (FAT16), vd0 (FAT16), and the
    # rest as ur0 (exFAT, unpopulated). The real eMMC also gives vd0 partition
    # code 5; storage and filesystem drivers select it by code rather than by a
    # hard-coded packed-image offset.
    idstor_off, idstor_sz = 0x200, 0x2000
    slb2_off, slb2_sz = 0x4000, 0x8000
    os0_off, os0_sz = slb2_off + slb2_sz, (a.os0_mb << 20) // SECTOR
    sa0_off = os0_off + os0_sz
    sa0_sz = -(-max(fat_volume_bytes(images['sa0']), os.path.getsize(images['sa0'])) // SECTOR)
    vs0_off, vs0_sz = sa0_off + sa0_sz, (a.vs0_mb << 20) // SECTOR
    vd0_off, vd0_sz = vs0_off + vs0_sz, (a.vd0_mb << 20) // SECTOR
    pd0_off, pd0_sz = vd0_off + vd0_sz, 0
    if a.pd0:
        content = sum(-(-os.path.getsize(os.path.join(d, n)) // (32 << 10)) * (32 << 10)
                      for d, _, names in os.walk(a.pd0) for n in names)
        pd0_sz = (((content + (8 << 20)) >> 20) << 20) // SECTOR
    ur0_off = pd0_off + pd0_sz
    ux0_sz = (a.ux0_mb << 20) // SECTOR
    ur0_sz = total_sectors - ur0_off - ux0_sz
    ux0_off = ur0_off + ur0_sz
    if ur0_sz <= 0:
        sys.exit('image too small: raise --size-mb')
    images['ur0'] = os.path.join(a.build, 'ur0.exfat')
    make_exfat(images['ur0'], ur0_sz, 'ur0')
    if pd0_sz:
        images['pd0'] = os.path.join(a.build, 'pd0.exfat')
        make_exfat(images['pd0'], pd0_sz, 'pd0', a.pd0)
    if ux0_sz:
        images['ux0'] = os.path.join(a.build, 'ux0.exfat')
        make_exfat(images['ux0'], ux0_sz, 'ux0')

    mbr = bytearray(SECTOR)
    mbr[0:0x20] = MAGIC
    struct.pack_into('<II', mbr, 0x20, 3, total_sectors)        # version, device_size
    struct.pack_into('<II', mbr, 0x30, 0, 0)                     # loader_start/size (F00D)
    struct.pack_into('<III', mbr, 0x38, slb2_off, slb2_off, slb2_off + slb2_sz // 2)  # act_sbls, sbls[2]
    struct.pack_into('<I', mbr, 0x44, os0_off)                   # act_os_off
    parts = [
        part_entry(idstor_off, idstor_sz, P_IDSTOR, T_RAW, 0),
        part_entry(slb2_off, slb2_sz, P_SLB2, T_RAW, 0),
        part_entry(os0_off, os0_sz, P_OS0, T_FAT16, 1),
        part_entry(sa0_off, sa0_sz, P_SA0, T_FAT16, 0),
        part_entry(vs0_off, vs0_sz, P_VS0, T_FAT16, 0),
        part_entry(vd0_off, vd0_sz, P_VD0, T_FAT16, 0),
        part_entry(ur0_off, ur0_sz, P_UR0, T_EXFAT, 0),
    ]
    if pd0_sz:
        parts.append(part_entry(pd0_off, pd0_sz, P_PD0, T_EXFAT, 0))
    if ux0_sz:
        parts.append(part_entry(ux0_off, ux0_sz, P_UX0, T_EXFAT, 0))
    for i, p in enumerate(parts):
        mbr[0x50 + i * 0x11:0x50 + (i + 1) * 0x11] = p
    mbr[0x1fe:0x200] = b'\x55\xaa'

    with open(a.out, 'wb') as f:
        f.truncate(total_sectors * SECTOR)
        f.write(mbr)
        f.seek(idstor_off * SECTOR)
        f.write(idstorage(idstor_sz))
        for part, off in (('os0', os0_off), ('sa0', sa0_off), ('vs0', vs0_off),
                          ('vd0', vd0_off), ('pd0', pd0_off), ('ur0', ur0_off), ('ux0', ux0_off)):
            if part not in images:
                continue
            f.seek(off * SECTOR)
            with open(images[part], 'rb') as o:
                shutil.copyfileobj(o, f)
    print('wrote %s: %d sectors; os0 @ 0x%x (%d MB), sa0 @ 0x%x (%d sectors), vs0 @ 0x%x (%d MB), '
          'vd0 @ 0x%x (%d MB), ur0 @ 0x%x' %
          (a.out, total_sectors, os0_off, a.os0_mb, sa0_off, sa0_sz, vs0_off,
           a.vs0_mb, vd0_off, a.vd0_mb, ur0_off))


if __name__ == '__main__':
    main()
