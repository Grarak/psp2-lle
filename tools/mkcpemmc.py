#!/usr/bin/env python3
"""Build the eMMC image of the DevKit communication processor (CP, GROVER board) from the CpUp
payload of the decrypted DevKit 3.650.011 firmware, and check an image the way the CP boot code
reads it.

    .venv/bin/python tools/mkcpemmc.py [--cpup .../UpdaterES2.CpUp.tar.gz] [--out build/cp-emmc.img]
                                       [--sectors N] [--active Linux-normal0|Linux-normal1]
    .venv/bin/python tools/mkcpemmc.py --check [build/cp-emmc.img] [--cpup ...]

Every firmware byte comes from the CpUp tarball at build time; none is embedded here. The script
generates only the metadata the CP firmware itself generates, and marks everything else. Tags:

  [update]  produced as the update path produces it: /confidential/sony/bin/cpupdate running
            `nblupdate -n`, `bootprof load -u`, `bootprof bootname`, and `cp -f` onto a vfat bank
            mounted with shortname=winnt
  [format]  a firmware format rule (record layout, checksum, wear-levelling rotation, NBL fdisk
            default) applied to firmware data
  [layout]  geometry of the dumped board (Grover wiki eMMC layout); no code in the dump creates it
  [choice]  not produced by any firmware: chosen here where a factory-made board holds data that
            is not in the dump
"""
import argparse
import hashlib
import os
import struct
import sys
import tarfile
import time
import zlib

SECTOR = 0x200
CPUP = 'PUP_dec/UpdaterES2/UpdaterES2.CpUp.tar.gz'     # in the DevKit firmware tree

# [layout] MBR of the dumped board. p2 is the extended partition; every logical partition has its
# EBR 16 sectors before it, right after the previous one.
P1_LBA, P1_SECTORS = 64, 2560
EXT_LBA, EXT_SECTORS = 2624, 3798464
LOGICAL = [  # (number, first LBA, sectors, bank)
    (5, 2640, 500080, 'normal0'),
    (6, 502736, 500080, 'normal1'),
    (7, 1002832, 125040, 'recovery'),
    (8, 1127888, 250032, 'settings'),
]
EBR_GAP = 16
MIN_SECTORS = EXT_LBA + EXT_SECTORS     # [layout] smallest card holding the extended partition
# [choice] 2 GiB: QEMU hw/sd/sd.c accepts cards of at most 2 GiB only at power-of-2 sizes, and
# SEC_COUNT 0x400000 keeps the kernel and NBL on byte addressing (section 10.4).
DISK_SECTORS = 0x400000

# [format] p1: NBL `fdisk` default (get_default_partitions 0xc1f35450): active, type 0x83,
# 0xA00 sectors. [choice] Types of p2 and p5-p8: NBL accepts 0x05/0x0F/0x85 as extended and never
# checks the others.
T_P1, T_EXTENDED, T_FAT16 = 0x83, 0x05, 0x06
NBL_MAX_PARTITIONS = 8                  # 0xc1f0dfe0(first 1, count 8): emmca1..emmca8

# [format] SDM regions inside p1: NBL's allocator (0xc1f2a78c) places the stage 2 template list
# (0xC1F54DF8) first-fit from offset 0 in 0x8000 blocks; sdmdrv.ko reads the table NBL passes.
P1_NBL1, P1_NBL = 0x000000, 0x080000   # nbl1 (recovery, GPIO74 high), nbl (normal, GPIO74 low)
P1_NBLCONFIG, P1_BOOTPROF, P1_SDMREG, P1_SDMLOG = 0x100000, 0x110000, 0x120000, 0x130000
REGION = 0x10000
NBL_REGION = 0x80000
SDM_DISK_SIZE = 0x140000                # "emmca1::" disk size in the template (0xA00 sectors)

NUI_MAGIC = 0xE624C469
TRF_MAGIC = 0x23642745
MINIBOOT = 0x1000
NBL_VERSION_STRING = b'5.0-GROVER_20100930'


# ---------------------------------------------------------------------------------------------
# CpUp payload
# ---------------------------------------------------------------------------------------------

def read_cpup(path):
    """All members of the CpUp tar.gz, plus the parsed spec (the shell file cpupdate sources)."""
    files, mtimes = {}, {}
    with tarfile.open(os.path.expanduser(path), 'r:gz') as tar:
        for m in tar.getmembers():
            if m.isfile():
                name = os.path.basename(m.name)
                files[name] = tar.extractfile(m).read()
                mtimes[name] = m.mtime
    spec = {}
    for line in files['spec'].decode().splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            spec[k] = v.strip('"')
    return files, mtimes, spec


def nui_entries(nui):
    """nblupdate chk_hdr/chk_crc and the entry walk (0x00008cd0): magic, zlib CRC-32 over
    u32[+0x14] bytes with +0x0C zeroed, then 16-byte entries from u32[+0x18] until a type byte
    (+3) of 0xFF. Each entry is {+4 offset, +8 length, +0xC parameter}."""
    magic, _, _, crc, _, size, table = struct.unpack_from('<7I', nui, 0)
    if magic != NUI_MAGIC:
        raise ValueError('nbl.nui: bad magic %#x' % magic)
    tmp = bytearray(nui[:size])
    struct.pack_into('<I', tmp, 0x0C, 0)
    if zlib.crc32(tmp) != crc:
        raise ValueError('nbl.nui: bad CRC32')
    out, p = [], table
    while nui[p + 3] != 0xFF:
        _, off, length, param = struct.unpack_from('<4I', nui, p)
        out.append({'type': nui[p + 3], 'param': param, 'data': nui[off:off + length]})
        p += 0x10
    return out


def nblupdate_write(entry):
    """sdmdrv.ko update_sdm@0x15098: type 0 goes to region "nbl" (device 0) from offset 0, one
    sector at a time with the tail of the last sector zeroed; no erase, no verify."""
    if entry['type'] != 0:
        raise ValueError('nblupdate: no sdm region for type %d' % entry['type'])
    data = entry['data']
    return data + bytes(-len(data) % SECTOR)


# ---------------------------------------------------------------------------------------------
# NBL image: miniboot decryption and the stage 2 load (section 10.1)
# ---------------------------------------------------------------------------------------------

def lcrng(x):
    return (x * 1103515245 + 12345) & 0xFFFFFFFF


def xor_cbc(buf, off, length, iv, key):
    """Miniboot's cipher (@a00009ec), in place: P[i] = C[i] ^ key ^ C[i-1], C[-1] = iv, 32-bit
    little-endian words, length rounded down to a multiple of 4."""
    prev = iv
    for i in range(off, off + (length & ~3), 4):
        c = struct.unpack_from('<I', buf, i)[0]
        struct.pack_into('<I', buf, i, c ^ key ^ prev)
        prev = c


def open_nbl(image, seed=0x5A):
    """Decrypt miniboot's 0x20-byte blob (@a0000c48) and load stage 2 from the bytes that follow
    miniboot (@a00007c8 + @a0000810), exactly as miniboot does. Returns a dict or raises."""
    mb = bytearray(image[:MINIBOOT])
    riv = lcrng(seed)
    erk = lcrng(riv)
    xor_cbc(mb, 0xFE0, 0x20, riv, erk)
    _, mb_crc, s2_len, s2_crc, s2_riv, s2_erk, enc_off, enc_len = struct.unpack_from('<8I', mb, 0xFE0)
    struct.pack_into('<I', mb, 0xFE4, 0)
    if zlib.crc32(mb) != mb_crc:
        raise ValueError('miniboot CRC32 mismatch (wrong seed or not a miniboot): "#C:h"')
    s2 = bytearray(image[MINIBOOT:MINIBOOT + s2_len])
    if len(s2) != s2_len or zlib.crc32(s2) != s2_crc:
        raise ValueError('stage 2 CRC32 mismatch: "#C:i"')
    xor_cbc(s2, enc_off, enc_len, s2_riv, s2_erk)
    return {'stage2': bytes(s2), 'len': s2_len, 'crc': s2_crc}


def looks_like_arm_reset(s2):
    """Stage 2 entry: a branch-with-link to its reset code, then ARM (cond AL) instructions."""
    words = struct.unpack_from('<4I', s2, 0)
    return words[0] >> 24 == 0xEB and all(w >> 28 == 0xE for w in words)


def nbl_profile_key(s2):
    """Boot profile RSA modulus: the last 0x1000 bytes of stage 2 (copied to 0xA001F000 by
    0xc1f38b88) hold one bit per byte, bit b of key byte i = page[i*8+b] & 1; bytes 0x20..0x11F
    of the result are the big-endian modulus."""
    page = s2[-0x1000:]
    blob = bytes(sum((page[i * 8 + b] & 1) << b for b in range(8)) for i in range(0x200))
    return int.from_bytes(blob[0x20:0x120], 'big')


# ---------------------------------------------------------------------------------------------
# Wear-levelled SDM regions
# ---------------------------------------------------------------------------------------------

class Sdmwl:
    """Chunk rotation shared by sdmdrv.ko (sdmwl_open@0x13d5c, sdmwl_write_chunk@0x13ab8) and NBL
    (open 0xc1f2f73c, write 0xc1f2f498) on a disk without erase blocks.

    Scan: invalid chunks are skipped; a valid chunk must have colour 0x00FF or 0xFF00; the first
    valid chunk fixes the reference colour; the scan stops at the first valid chunk of the other
    colour; latest = the last valid chunk before that. Write: chunk 0 with colour 0xFF00 when
    nothing is valid, else (latest + 1) % n, with the reference colour inverted when the write
    wraps to chunk 0; the colour is stored before the region's checksum is computed."""

    def __init__(self, region, chunk, colour_off, isvalid, setcrc):
        self.buf = bytearray(region)
        self.chunk, self.coff = chunk, colour_off
        self.isvalid, self.setcrc = isvalid, setcrc
        self.n = len(region) // chunk
        self.scan()

    def get(self, i):
        return bytes(self.buf[i * self.chunk:(i + 1) * self.chunk])

    def colour(self, i):
        return struct.unpack_from('<H', self.buf, i * self.chunk + self.coff)[0]

    def valid(self, i):
        return self.isvalid(self.get(i)) and self.colour(i) in (0x00FF, 0xFF00)

    def scan(self):
        self.latest, self.ref = -1, None
        for i in range(self.n):
            if not self.valid(i):
                continue
            if self.ref is None:
                self.ref = self.colour(i)
            elif self.colour(i) != self.ref:
                break
            self.latest = i

    def read(self):
        return None if self.latest < 0 else self.get(self.latest)

    def write(self, data):
        chunk = bytearray(data)
        if self.latest < 0:
            nxt, colour = 0, 0xFF00
        else:
            nxt = (self.latest + 1) % self.n
            colour = self.ref ^ 0xFFFF if nxt == 0 else self.ref
        struct.pack_into('<H', chunk, self.coff, colour)
        self.setcrc(chunk)
        self.buf[nxt * self.chunk:(nxt + 1) * self.chunk] = chunk
        self.scan()


# nblconfig: sdmdrv.ko nblcfg_isvalid@0x15384 / nblcfg_setcksum@0x153c8; NBL uses the same record.
NC_CHUNK, NC_COLOUR = 0x1000, 0x7C
NC_MAGIC = 0x434E                          # "NC"


def nblcfg_isvalid(c):
    return (struct.unpack_from('<H', c, 0)[0] == NC_MAGIC
            and struct.unpack_from('<H', c, 0x7E)[0] == sum(c[:0x7E]) & 0xFFFF)


def nblcfg_setcksum(c):
    struct.pack_into('<H', c, 0x7E, sum(c[:0x7E]) & 0xFFFF)


# bootprof: bootprof tool (pack 0x00009108/0x00008e54, parser 0x000099f8, save 0x0000b464)
# and the chunk format both sdmdrv.ko and NBL (0xc1f269a8, 0xc1f26b9c) use.
BP_CHUNK, BP_COLOUR, BP_MAGIC = 0x8000, 0x7FFA, 0x4250
BP_TOOL_LEN = 0x1E28                       # 0x00008994: (0x100 + 0x674) * 4 + 0x58, every save
FPTB = 0x42745066
BP_STRING_KEYS = {'kernel': (0x11, 0x100), 'cmdline': (0x12, 0x100), 'initrd': (0x13, 0x100),
                  'preboot': (0x15, 0x100), 'sign': (0x18, 0x201), 'fsimage': (0x19, 0x100)}
BP_INT_KEYS = {'timeout': 0x16, 'retry': 0x17}
BP_IDS = {v[0]: k for k, v in BP_STRING_KEYS.items()} | {v: k for k, v in BP_INT_KEYS.items()}
BP_MAX_PROFILES = 4


def strtoul(s):
    """C strtoul(s, NULL, 0): leading blanks, optional sign, 0x/0 prefixes, stops at junk."""
    s = s.lstrip(' \t\n\v\f\r')
    neg = s[:1] == '-'
    if s[:1] in ('+', '-'):
        s = s[1:]
    base, digits = 10, '0123456789'
    if s[:2].lower() == '0x' and s[2:3] and s[2:3].lower() in '0123456789abcdef':
        base, s, digits = 16, s[2:], '0123456789abcdef'
    elif s[:1] == '0':
        base, digits = 8, '01234567'
    n = 0
    for ch in s.lower():
        if ch not in digits:
            break
        n = n * base + digits.index(ch)
    n = min(n, 0xFFFFFFFF)
    return -n & 0xFFFFFFFF if neg else n


def bootprof_isvalid(c):
    crc = bytearray(c)
    struct.pack_into('<I', crc, 0x7FFC, 0)
    return (struct.unpack_from('<H', c, 0x7FF8)[0] == BP_MAGIC
            and struct.unpack_from('<I', c, 0x7FFC)[0] == zlib.crc32(crc))


def bootprof_setcrc(c):
    struct.pack_into('<I', c, 0x7FFC, 0)
    struct.pack_into('<I', c, 0x7FFC, zlib.crc32(c))


def tlv(cls, rid, data):
    """0x00008da8: {u16 class, u16 id, u16 0, u16 length}, data, zero padding to 4 bytes."""
    return struct.pack('<HHHH', cls, rid, 0, len(data)) + data + bytes(-len(data) % 4)


class BootProfiles:
    """The bootprof tool's in-memory state: two global names and up to four profiles."""

    def __init__(self):
        self.normal, self.recovery = '', ''
        self.profiles = []                  # [{'name':..., key: value}] in list order

    def load_text(self, text):
        """Text parser (0x000099f8): lines end at \\n or \\r (at most 0x220 bytes); leading
        blanks skipped; '#' and empty lines skipped. "[name]" (up to ']', at most 31 characters)
        selects [global], or deletes the profile of that name and appends a new one (0x00008cc0,
        0x00009658; at most 4). "key : value": key up to the colon (at most 31 bytes), cut at
        the first blank; value from the first non-blank after the colon to the end of the line;
        empty values are skipped. Strings are truncated by snprintf (names 0x20, sign 0x201,
        others 0x100); timeout and retry use strtoul(value, NULL, 0)."""
        section, prof = 0, None
        for raw in text.replace('\r', '\n').split('\n'):
            if len(raw) > 0x220:
                raise ValueError('bootprof: line too long')
            line = raw.lstrip(' \t')
            if not line or line[0] == '#':
                continue
            if line[0] == '[':
                if ']' not in line:
                    raise ValueError('bootprof: unterminated section')
                name = line[1:line.find(']')][:31]
                if name == 'global':
                    section = 1
                    continue
                section = 2
                self.profiles = [p for p in self.profiles if p['name'] != name]
                if len(self.profiles) == BP_MAX_PROFILES:
                    raise ValueError('bootprof: too many profiles')
                prof = {'name': name, 'timeout': 0, 'retry': 0}
                self.profiles.append(prof)
                continue
            if ':' not in line:
                continue
            key, value = line.split(':', 1)
            if len(key) > 31:
                raise ValueError('bootprof: key too long')
            key = key.split(' ')[0].split('\t')[0]
            value = value.lstrip(' \t')
            if not value:
                continue
            if section == 1 and key in ('normal', 'recovery'):
                setattr(self, key, value[:31])
            elif section == 2 and key in BP_STRING_KEYS:
                prof[key] = value[:BP_STRING_KEYS[key][1] - 1]
            elif section == 2 and key in BP_INT_KEYS:
                prof[key] = strtoul(value)

    @staticmethod
    def profile_records(p):
        """0x00008e54: name, kernel/cmdline/initrd/preboot when non-empty, timeout, retry, then
        the extension parameter (fsimage) when non-empty. This is also the signed message head."""
        out = tlv(2, 0x10, p['name'].encode() + b'\0')
        for key in ('kernel', 'cmdline', 'initrd', 'preboot'):
            if p.get(key):
                out += tlv(2, BP_STRING_KEYS[key][0], p[key].encode() + b'\0')
        out += tlv(2, 0x16, struct.pack('<I', p['timeout'])) + tlv(2, 0x17, struct.pack('<I', p['retry']))
        if p.get('fsimage'):
            out += tlv(2, 0x19, p['fsimage'].encode() + b'\0')
        return out

    def pack(self):
        """0x00009108: "fPtB", u32 total length, normal and recovery names (always), then each
        profile's records followed by its sign record when non-empty."""
        out = bytearray(b'fPtB\0\0\0\0')
        out += tlv(1, 1, self.normal.encode() + b'\0') + tlv(1, 2, self.recovery.encode() + b'\0')
        for p in self.profiles:
            out += self.profile_records(p)
            if p.get('sign'):
                out += tlv(2, 0x18, p['sign'].encode() + b'\0')
        struct.pack_into('<I', out, 4, len(out))
        return bytes(out)

    @classmethod
    def unpack(cls, blob):
        magic, total = struct.unpack_from('<II', blob, 0)
        if magic != FPTB or not 8 <= total <= len(blob):
            raise ValueError('bootprof: no fPtB blob')
        self, prof, off = cls(), None, 8
        while off + 8 <= total:
            rcls, rid, _, ln = struct.unpack_from('<HHHH', blob, off)
            data = blob[off + 8:off + 8 + ln]
            text = data.split(b'\0')[0].decode(errors='replace')
            if rcls == 1:
                setattr(self, 'normal' if rid == 1 else 'recovery', text)
            elif rid == 0x10:
                prof = {'name': text, 'timeout': 0, 'retry': 0}
                self.profiles.append(prof)
            elif rid in (0x16, 0x17):
                prof[BP_IDS[rid]] = struct.unpack_from('<I', data)[0]
            else:
                prof[BP_IDS.get(rid, 'id%#x' % rid)] = text
            off += 8 + ln + (-ln % 4)
        return self


def bootprof_save(region, state):
    """bootprof_ioctl_save (0x0000b464) passes a 0x1E28-byte buffer holding the packed blob; the
    driver copies it, fills 0xFF up to 0x7FF8 and adds "PB" (as NBL's 0xc1f26b9c does)."""
    blob = state.pack()
    if len(blob) > BP_TOOL_LEN:
        raise ValueError('bootprof: profile set too large')
    chunk = bytearray(b'\xff' * BP_CHUNK)
    # [choice] bytes [len(blob), 0x1E28) are the tool's uninitialised malloc buffer on a real board
    chunk[:BP_TOOL_LEN] = blob + bytes(BP_TOOL_LEN - len(blob))
    struct.pack_into('<H', chunk, 0x7FF8, BP_MAGIC)
    region.write(chunk)


def bootprof_device_state(region):
    """bootprof main (0x0000b18c -> 0x000092c0): every command starts from the device's latest
    profile set, or from an empty one ("warning: cannot load boot profile")."""
    chunk = region.read()
    return BootProfiles.unpack(chunk) if chunk else BootProfiles()


def bootprof_region(files, spec, active):
    """[update] `bootprof load -u` of each bank's profile, as cpupdate does after installing that
    bank's kernel, then `bootprof bootname <active>` (cpupdate set_active_bank). [choice] Running
    both loads and the bootname once each, in this order, on an empty region: the CpUp profiles
    leave both global names empty, and NBL boots the profile named by the normal name."""
    region = Sdmwl(bytes(REGION), BP_CHUNK, BP_COLOUR, bootprof_isvalid, bootprof_setcrc)
    for key in ('BOOTPROF_NORMAL0', 'BOOTPROF_NORMAL1'):
        state = bootprof_device_state(region)
        state.load_text(files[spec[key]].decode())
        bootprof_save(region, state)
    state = bootprof_device_state(region)
    state.normal = active
    bootprof_save(region, state)
    return bytes(region.buf)


def trf_header(d):
    """load_trf (0xc1f0da1c) header: u32 magic, u16 +4 (<= 0x100), u16 +6 flags (bit 0 required,
    bit 1 encrypted), u32 total, u32 header size, u32 payload size."""
    magic, v4, flags, total, hsize, psize = struct.unpack_from('<IHHIII', d.ljust(20, b'\0'))
    ok = (magic == TRF_MAGIC and v4 <= 0x100 and flags & 1 and hsize < total
          and psize <= total - hsize and total == len(d))
    return ok, flags, hsize, psize


def verify_profile_sign(p, n, kernel_trf):
    """bootprof_auth: RSA-2048, e = 0x10001, PKCS#1 v1.5 block type 1 around a bare SHA-1 digest
    of the profile records (without sign) followed by the 256 bytes that follow the kernel .trf
    payload (payload size aligned to 16 when encrypted)."""
    ok, flags, hsize, psize = trf_header(kernel_trf)
    off = hsize + ((psize + 15) & ~15 if flags & 2 else psize)
    trailer = kernel_trf[off:off + 256]
    sig = bytes.fromhex(p.get('sign', ''))
    if not ok or len(trailer) != 256 or len(sig) != 256:
        return False
    digest = hashlib.sha1(BootProfiles.profile_records(p) + trailer).digest()
    em = pow(int.from_bytes(sig, 'big'), 0x10001, n).to_bytes(256, 'big')
    return em == b'\x00\x01' + b'\xff' * 233 + b'\x00' + digest


# ---------------------------------------------------------------------------------------------
# MBR and EBR chain
# ---------------------------------------------------------------------------------------------

def chs(lba):
    """[choice] CHS triple for a 255-head, 63-sector geometry, saturated at cylinder 1023."""
    c, rem = divmod(lba, 255 * 63)
    h, s = divmod(rem, 63)
    if c > 1023:
        c, h, s = 1023, 254, 62
    return bytes((h, (s + 1) | (c >> 8) << 6, c & 0xFF))


def part_entry(active, ptype, lba, sectors, base=0):
    """One 16-byte MBR/EBR entry; lba is absolute, stored relative to base."""
    return (bytes((0x80 if active else 0,)) + chs(lba) + bytes((ptype,)) + chs(lba + sectors - 1)
            + struct.pack('<II', lba - base, sectors))


def partition_sector(entries):
    sect = bytearray(SECTOR)
    for i, e in enumerate(entries):
        sect[0x1BE + i * 16:0x1BE + (i + 1) * 16] = e
    sect[0x1FE:0x200] = b'\x55\xaa'
    return bytes(sect)


def build_mbr():
    """MBR plus one EBR per logical partition (LBA -> sector). EBR entry 1 is relative to its
    EBR, entry 2 (next EBR) relative to the extended partition, as NBL's 0xc1f0dfe0 reads."""
    out = {0: partition_sector([
        part_entry(True, T_P1, P1_LBA, P1_SECTORS),
        part_entry(False, T_EXTENDED, EXT_LBA, EXT_SECTORS),
    ])}
    for i, (_, lba, sectors, _) in enumerate(LOGICAL):
        ebr = lba - EBR_GAP
        entries = [part_entry(False, T_FAT16, lba, sectors, base=ebr)]
        if i + 1 < len(LOGICAL):
            nlba, nsectors = LOGICAL[i + 1][1], LOGICAL[i + 1][2]
            nebr = nlba - EBR_GAP
            entries.append(part_entry(False, T_EXTENDED, nebr, nlba + nsectors - nebr, base=EXT_LBA))
        out[ebr] = partition_sector(entries)
    return out


def parse_partitions(img):
    """NBL's parser (0xc1f0dc80/0xc1f0dfe0): 0xAA55 at LBA 0; slots 1-4 by position; the first
    primary of type 0x05/0x0F/0x85 is the extended base X; EBR chain from X, entry 1 (type != 0)
    numbered from 5 at EBR + start, entry 2 of an extended type links to X + start."""
    mbr = img.read_at(0, SECTOR)
    if mbr[0x1FE:0x200] != b'\x55\xaa':
        raise ValueError('MBR: no 0x55AA signature')
    parts, ext = {}, None
    for i in range(4):
        st, ptype, lba, n = struct.unpack_from('<B3xB3xII', mbr, 0x1BE + i * 16)
        if not ptype:
            continue
        parts[i + 1] = {'active': st == 0x80, 'type': ptype, 'lba': lba, 'sectors': n}
        if ptype in (0x05, 0x0F, 0x85) and ext is None:
            ext = lba
    num, ebr = 5, ext
    while ebr is not None:
        sect = img.read_at(ebr * SECTOR, SECTOR)
        if sect[0x1FE:0x200] != b'\x55\xaa':
            break
        st, ptype, rel, n = struct.unpack_from('<B3xB3xII', sect, 0x1BE)
        if ptype:
            parts[num] = {'active': st == 0x80, 'type': ptype, 'lba': ebr + rel, 'sectors': n}
            num += 1
        _, ntype, nrel, _ = struct.unpack_from('<B3xB3xII', sect, 0x1CE)
        ebr = ext + nrel if ntype in (0x05, 0x0F, 0x85) else None
    return parts


# ---------------------------------------------------------------------------------------------
# FAT16 banks
# ---------------------------------------------------------------------------------------------

def sectors_per_cluster(sectors):
    """[choice] Microsoft's FAT16 cluster-size table (fatgen103)."""
    for limit, spc in ((32680, 2), (262144, 4), (524288, 8), (1048576, 16)):
        if sectors <= limit:
            return spc
    return 32


def short_name(name):
    """[update] Linux vfat with shortname=winnt (cpupdate MNT_OPTS) stores an 8.3 name whose base
    and extension are each lower case as one upper-case short entry with NT case flags
    0x08 (base) | 0x10 (extension), and no long-name entry."""
    base, _, ext = name.partition('.')
    if not (0 < len(base) <= 8 and len(ext) <= 3) or base.upper() == base or ext.upper() == ext:
        raise ValueError('%s: not a lower-case 8.3 name' % name)
    return base.upper().ljust(8).encode() + ext.upper().ljust(3).encode(), 0x18


def fat_datetime(ts):
    t = time.gmtime(ts)
    return (((t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday),
            (t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2))


def fat16_volume(lba, sectors, files):
    """[choice] A FAT16 volume (the factory formats the banks; no code in the dump does) holding
    `files` [(name, data, mtime)] in the root directory, contiguous, in the given order.
    Returns {offset within the volume: bytes}."""
    spc = sectors_per_cluster(sectors)
    rsvd, nfats, root_ents = 1, 2, 512
    root_secs = (root_ents * 32 + SECTOR - 1) // SECTOR
    tmp1 = sectors - (rsvd + root_secs)
    tmp2 = 256 * spc + nfats
    fatsz = (tmp1 + tmp2 - 1) // tmp2
    data_sec = rsvd + nfats * fatsz + root_secs
    clusters = (sectors - data_sec) // spc
    if not 4085 <= clusters < 65525:
        raise ValueError('FAT16 cluster count %d out of range' % clusters)

    bs = bytearray(SECTOR)
    bs[0:3] = b'\xeb\x3c\x90'
    bs[3:11] = b'MSWIN4.1'
    struct.pack_into('<HBHBHHBHHHII', bs, 0x0B, SECTOR, spc, rsvd, nfats, root_ents,
                     sectors if sectors < 0x10000 else 0, 0xF8, fatsz, 63, 255, lba,
                     sectors if sectors >= 0x10000 else 0)
    struct.pack_into('<BBBI11s8s', bs, 0x24, 0x80, 0, 0x29, 0, b'NO NAME    ', b'FAT16   ')
    bs[0x1FE:0x200] = b'\x55\xaa'

    fat = bytearray(fatsz * SECTOR)
    struct.pack_into('<HH', fat, 0, 0xFFF8, 0xFFFF)
    root = bytearray(root_secs * SECTOR)
    out = {0: bytes(bs)}
    cluster = 2
    csize = spc * SECTOR
    for i, (name, data, mtime) in enumerate(files):
        n = max(1, (len(data) + csize - 1) // csize)
        if cluster + n > clusters + 2:
            raise ValueError('%s does not fit' % name)
        for c in range(cluster, cluster + n):
            struct.pack_into('<H', fat, c * 2, c + 1 if c + 1 < cluster + n else 0xFFFF)
        sfn, ntres = short_name(name)
        date, tm = fat_datetime(mtime)                      # [choice] tar mtime
        struct.pack_into('<11sBBBHHHHHHHI', root, i * 32, sfn, 0x20, ntres, 0, tm, date, date,
                         0, tm, date, cluster if data else 0, len(data))
        if data:
            out[(data_sec + (cluster - 2) * spc) * SECTOR] = data
        cluster += n
    for k in range(nfats):
        out[(rsvd + k * fatsz) * SECTOR] = bytes(fat)
    out[(rsvd + nfats * fatsz) * SECTOR] = bytes(root)
    return out


def fat_bpb(img, lba):
    bs = img.read_at(lba * SECTOR, SECTOR)
    bps, spc, rsvd, nfats, root_ents, tot16, _, fatsz = struct.unpack_from('<HBHBHHBH', bs, 0x0B)
    tot32 = struct.unpack_from('<I', bs, 0x20)[0]
    return {'bps': bps, 'spc': spc, 'rsvd': rsvd, 'nfats': nfats, 'root_ents': root_ents,
            'fatsz': fatsz, 'total': tot16 or tot32}


def uvfat_rules(img, part):
    """NBL uvfat boot sector use (0xc1f18060): BytsPerSec 512; RootEntCnt != 0 (else FAT32);
    clusters = (MBR partition size - Rsvd - NumFATs*FATSz16 - root sectors) / SecPerClus, with
    clusters + 2 <= 0x7FFF4 and > 0xFF6 for FAT16. Returns (ok, clusters)."""
    b = fat_bpb(img, part['lba'])
    if not b['spc'] or b['bps'] != SECTOR or not b['root_ents']:
        return False, 0
    root = (b['root_ents'] * 32 + 511) >> 9
    clusters = (part['sectors'] - b['rsvd'] - b['nfats'] * b['fatsz'] - root) // b['spc']
    ok = 0xFF6 < clusters + 2 <= 0x7FFF4 and b['total'] == part['sectors']
    return ok, clusters


def fat16_files(img, lba):
    """Read the root directory of a FAT16 volume; returns {8.3 name with NT case: bytes}."""
    b = fat_bpb(img, lba)
    bs = img.read_at(lba * SECTOR, SECTOR)
    if b['bps'] != SECTOR or not b['spc'] or not b['root_ents'] or bs[0x36:0x3B] != b'FAT16':
        raise ValueError('LBA %d: not a FAT16 volume' % lba)
    spc, rsvd, nfats, fatsz = b['spc'], b['rsvd'], b['nfats'], b['fatsz']
    root_secs = (b['root_ents'] * 32 + SECTOR - 1) // SECTOR
    fat = img.read_at((lba + rsvd) * SECTOR, fatsz * SECTOR)
    root = img.read_at((lba + rsvd + nfats * fatsz) * SECTOR, root_secs * SECTOR)
    data_sec = rsvd + nfats * fatsz + root_secs
    out = {}
    for i in range(b['root_ents']):
        ent = root[i * 32:(i + 1) * 32]
        if ent[0] == 0:
            break
        if ent[0] == 0xE5 or ent[11] & 0x08 or ent[11] == 0x0F:
            continue
        base, ext = ent[:8].decode().rstrip(), ent[8:11].decode().rstrip()
        if ent[12] & 0x08:
            base = base.lower()
        if ent[12] & 0x10:
            ext = ext.lower()
        cl, size = struct.unpack_from('<HI', ent, 26)
        data = bytearray()
        while 2 <= cl < 0xFFF8 and len(data) < size:
            data += img.read_at((lba + data_sec + (cl - 2) * spc) * SECTOR, spc * SECTOR)
            cl = struct.unpack_from('<H', fat, cl * 2)[0]
        out[base + ('.' + ext if ext else '')] = bytes(data[:size])
    return out


# ---------------------------------------------------------------------------------------------
# Build and check
# ---------------------------------------------------------------------------------------------

class Image:
    def __init__(self, path, mode='rb'):
        self.f = open(path, mode)

    def read_at(self, off, n):
        self.f.seek(off)
        data = self.f.read(n)
        return data + bytes(n - len(data))

    def write_at(self, off, data):
        self.f.seek(off)
        self.f.write(data)

    def close(self):
        self.f.close()


def build(a):
    files, mtimes, spec = read_cpup(a.cpup)
    entries = nui_entries(files[spec['NBL_IMAGE']])
    if [e['type'] for e in entries] != [0]:
        sys.exit('nbl.nui: expected exactly one entry of type 0')
    nbl = nblupdate_write(entries[0])

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    img = Image(a.out, 'wb')
    img.f.truncate(a.sectors * SECTOR)                      # sparse; unwritten sectors read 0
    for lba, sect in build_mbr().items():
        img.write_at(lba * SECTOR, sect)

    p1 = P1_LBA * SECTOR
    img.write_at(p1 + P1_NBL, nbl)                         # [update] nblupdate -n nbl.nui
    # [choice] nbl1 holds the same payload: miniboot always starts from p1+0, and the recovery
    # NBL a factory board keeps there is not in the dump.
    img.write_at(p1 + P1_NBL1, nbl)
    # nblconfig stays empty: NBL writes its default record (kern_sel normal) on the first boot.
    img.write_at(p1 + P1_BOOTPROF, bootprof_region(files, spec, a.active))
    # sdmreg and sdmlog stay empty: NBL and sdmdrv.ko create an empty registry and log.

    bank_files = [spec['KERNEL_IMAGE']] + spec['USERLAND_IMAGES'].split()   # [update] copy order
    for num, lba, sectors, bank in LOGICAL:
        if bank in ('normal0', 'normal1'):
            vol = fat16_volume(lba, sectors, [(n, files[n], mtimes[n]) for n in bank_files])
        elif bank == 'settings':
            vol = fat16_volume(lba, sectors, [])            # [choice] empty /work
        else:
            continue                                        # recovery bank is not in the dump
        for off, data in vol.items():
            img.write_at(lba * SECTOR + off, data)
    img.close()
    print('wrote %s: %d sectors (%.1f MiB), normal profile %s'
          % (a.out, a.sectors, a.sectors * SECTOR / 2**20, a.active))


def check(a):
    img = Image(a.image)
    ok = True

    def result(good, msg):
        nonlocal ok
        ok &= bool(good)
        print('  [%s] %s' % ('ok' if good else 'FAIL', msg))

    def info(msg):
        print('  [--] %s' % msg)

    size = os.path.getsize(a.image) // SECTOR
    print('%s: %d sectors' % (a.image, size))
    try:
        files, _, spec = read_cpup(a.cpup)
        bank_files = [spec['KERNEL_IMAGE']] + spec['USERLAND_IMAGES'].split()
    except (OSError, KeyError):
        files, bank_files = None, None
        info('CpUp not readable: file contents are not compared')

    print('MBR and EBR chain (NBL parser):')
    parts = parse_partitions(img)
    for n, p in sorted(parts.items()):
        print('  p%d emmca%d: LBA %8d-%8d (%7d sectors) type %#04x%s' % (
            n, n, p['lba'], p['lba'] + p['sectors'] - 1, p['sectors'], p['type'],
            ' active' if p['active'] else ''))
    result(size <= 0x400000, 'card of %d sectors is byte-addressed (SEC_COUNT <= 0x400000)' % size)
    p1 = parts.get(1)
    result(p1 and p1['active'] and p1['lba'] == P1_LBA and p1['sectors'] * SECTOR >= SDM_DISK_SIZE,
           'p1 active at LBA %d with at least %#x sectors' % (P1_LBA, SDM_DISK_SIZE // SECTOR))
    result(max(parts) <= NBL_MAX_PARTITIONS, 'at most %d partitions' % NBL_MAX_PARTITIONS)
    for num, lba, sectors, _ in LOGICAL:
        p = parts.get(num)
        result(p and p['lba'] == lba and p['sectors'] == sectors,
               'p%d at LBA %d, %d sectors' % (num, lba, sectors))

    print('Partition 1, NBL copies (seed 0x5A):')
    p1data = img.read_at(P1_LBA * SECTOR, P1_SECTORS * SECTOR)
    normal_s2 = None
    for name, off in (('nbl1 (miniboot, recovery NBL)', P1_NBL1), ('nbl (normal NBL)', P1_NBL)):
        try:
            n = open_nbl(p1data[off:off + NBL_REGION])
        except ValueError as e:
            result(False, '%s: %s' % (name, e))
            continue
        s2 = n['stage2']
        good = looks_like_arm_reset(s2) and NBL_VERSION_STRING in s2
        result(good, '%s at p1+%#x: stage 2 %#x bytes from p1+%#x, CRC32 %08x, first word %08x, '
               '"%s" at +%#x' % (name, off, n['len'], off + MINIBOOT, n['crc'],
                                 struct.unpack_from('<I', s2)[0], NBL_VERSION_STRING.decode(),
                                 s2.find(NBL_VERSION_STRING)))
        if good and off == P1_NBL:
            normal_s2 = s2

    print('Partition 1, SDM regions:')
    cfg = Sdmwl(p1data[P1_NBLCONFIG:P1_NBLCONFIG + REGION], NC_CHUNK, NC_COLOUR, nblcfg_isvalid,
                nblcfg_setcksum)
    rec = cfg.read()
    if rec is None:
        info('nblconfig: no record; NBL writes its default (kern_sel 2 normal) at first boot')
    else:
        result(True, 'nblconfig: chunk %d, colour %#06x, boot_stat %d, kern_sel %d, +6 %d'
               % (cfg.latest, cfg.ref, rec[4], rec[5], rec[6]))
    prof = Sdmwl(p1data[P1_BOOTPROF:P1_BOOTPROF + REGION], BP_CHUNK, BP_COLOUR, bootprof_isvalid,
                 bootprof_setcrc)
    chunk = prof.read()
    state = None
    if chunk is None:
        result(False, 'bootprof: no valid chunk')
    else:
        state = BootProfiles.unpack(chunk)
        valid = [(i, '%#06x' % prof.colour(i)) for i in range(prof.n) if prof.valid(i)]
        result(True, 'bootprof: valid chunks %s, latest %d (CRC32 %08x), fPtB %#x bytes' % (
            valid, prof.latest, struct.unpack_from('<I', chunk, 0x7FFC)[0],
            struct.unpack_from('<I', chunk, 4)[0]))
        names = [p['name'] for p in state.profiles]
        result(state.normal in names, 'bootprof: normal "%s" is one of %s' % (state.normal, names))
        info('bootprof: recovery name "%s" (empty: a GPIO74-high boot halts)' % state.recovery)
    for name, off in (('sdmreg', P1_SDMREG), ('sdmlog', P1_SDMLOG)):
        region = p1data[off:off + REGION]
        empty = region.count(0) == REGION or region.count(0xFF) == REGION
        info('%s: %s' % (name, 'empty (created at first use)' if empty else 'has data'))

    print('Linux banks (uvfat rules, TRF headers):')
    vols = {}
    for num, _, _, bank in LOGICAL:
        p = parts.get(num)
        if p is None:
            continue
        try:
            vols[num] = fat16_files(img, p['lba'])
        except ValueError:
            info('p%d: no FAT volume (%s bank; NBL fsck skips it)' % (num, bank))
            continue
        good, clusters = uvfat_rules(img, p)
        names = ', '.join('%s (%d)' % (k, len(v)) for k, v in vols[num].items()) or 'empty'
        if bank in ('normal0', 'normal1'):
            want = bank_files or list(vols[num])
            for f in want:
                d = vols[num].get(f, b'')
                good &= trf_header(d)[0] and (files is None or d == files[f])
        result(good, 'p%d FAT16, %d clusters: %s' % (num, clusters, names))

    if state is not None:
        print('Boot profiles (paths and RSA signatures):')
        key = nbl_profile_key(normal_s2) if normal_s2 else None
        for p in state.profiles:
            paths = [p.get('kernel', '')] + [r for r in p.get('fsimage', '').replace(',', ' ').split()
                                             if ':' in r]
            kernel = None
            for ref in paths:
                dev, fs, path = (ref.split(':', 2) + ['', ''])[:3]
                num = int(dev[5:]) if dev.startswith('emmca') and dev[5:].isdigit() else None
                data = vols.get(num, {}).get(path.lstrip('/'))
                result(fs == 'uvfat' and data is not None, '%s: %s' % (p['name'], ref))
                if ref == p.get('kernel'):
                    kernel = data
            if key is None or kernel is None:
                result(False, '%s: signature not checked (no NBL key or kernel)' % p['name'])
            else:
                result(verify_profile_sign(p, key, kernel),
                       '%s: sign verifies (RSA-2048, SHA-1 of %d profile bytes + kernel .trf '
                       'trailer)' % (p['name'], len(BootProfiles.profile_records(p))))
    img.close()
    print('check %s' % ('passed' if ok else 'FAILED'))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    fw_root = os.environ.get('FW_ROOT')
    ap.add_argument('--cpup', default=fw_root and os.path.join(fw_root, CPUP), required=not fw_root,
                    help=f'the CpUp payload (default: FW_ROOT/{CPUP})')
    ap.add_argument('--out', default='build/cp-emmc.img')
    ap.add_argument('--sectors', type=int, default=DISK_SECTORS,
                    help='card size in sectors (default 2 GiB; at least %d)' % MIN_SECTORS)
    ap.add_argument('--active', default='Linux-normal0', choices=('Linux-normal0', 'Linux-normal1'),
                    help='profile named as the normal profile (bootprof bootname)')
    ap.add_argument('--check', nargs='?', const='build/cp-emmc.img', metavar='IMAGE', dest='image',
                    help='re-parse an image instead of building one')
    a = ap.parse_args()
    if a.image:
        sys.exit(check(a))
    if a.sectors < MIN_SECTORS:
        sys.exit('--sectors must be at least %d' % MIN_SECTORS)
    build(a)


if __name__ == '__main__':
    main()
