# DRFP: the host0: file system

DRFP is the DECI4p protocol behind `host0:`, the device through which a DevKit reads and writes
files on the PC. `SceDeci4pDrfp` turns VFS operations into synchronous requests to a file server
on the host (Target Manager), which answers each one. This page describes the protocol as the
3.65 DevKit firmware speaks it, in enough detail to serve `host0:` to an unmodified Vita. The
packet header, DCMP and the manager are in [DECI4p](README.md).

## Summary

- One protocol, **0x00011100**, named "DRFP", with alias 0x11000. It registers once, at
  `module_start`, and only with DIP switch 0xC2 set.
- It mounts one device, **`host0:`**, at `/host`.
- Requests flow only after the host has connected (DCMP 0/0) and opened protocol 0x11100 (DCMP
  0/4). DRFP registers without flag 0x1, so the host must always open it. There is no DRFP-level
  hello or version exchange.
- With DIP switch 0xC3 clear and `SceDbgUsb` loaded, DRFP is on the USB unit (node 0xA100); with
  0xC3 set it is on the SDIO unit (node 0xA000).
- Requests are synchronous RPCs, matched by a 16-bit tag. At most four are in flight, one per
  buffer class.
- Reads stream in chunks of up to 0x10000 bytes, 4 MiB per request. Writes stream in chunks of up
  to 0x10000 bytes, and only the last chunk is answered.
- Host errors are 0x11000 | errno in Linux numbering; the Vita maps them to 0x800100xx.
- File metadata travels as a fixed 0x30-byte stat record with times in microseconds since
  0001-01-01.

## Registration and mount

At `module_start`, DRFP:

1. Returns 1 without staying resident unless `ksceKernelCheckDipsw(0xC2)` is non-zero.
2. Unmounts a stale `/host` and deletes a stale VFS "deci4p_drfp_dev_fs".
3. Creates the heap and the request semaphore (count 10), both "SceDeci4pDrfp", ten 0x38-byte
   request slots each with an event flag, and four buffer classes.
4. Registers with `SceDeci4pDfMgrForDebugger_529979FB`:

   | Offset | Value | Meaning |
   |---|---|---|
   | +0x00 | 0x38 | structure size |
   | +0x04 | 0x00011100 | protocol |
   | +0x08 | 0x00011000 | alias, sent as DCMP 2/2 |
   | +0x0C | 0x01000000 | version, sent in 2/1 |
   | +0x10 | 0x00020001 | limit, sent in 2/1 |
   | +0x14 | u16 0 | destination node: DRFP packets leave with destination 0 |
   | +0x16 | u16 0x0002, or 0x0202 when DIP switch 0xC3 is clear | flags: 0x2 sends 2/2, 0x200 selects the USB unit |
   | +0x18 | "DRFP" | name |

5. Registers a system-event handler, "SceDeci4pDrfp", which notes any suspend-phase event; after
   one, the not-connected retries (below) run 15 times instead of 5.
6. Adds the VFS and mounts it. If mounting fails, it unregisters the protocol and returns 2.

| Structure | Contents |
|---|---|
| VFS info | name "deci4p_drfp_dev_fs", type 0x10 (DEVFS) |
| mount parameters | root path "/host", no block device, file-system type 4 (HOSTFS), mount flags 0x8006 (HOSTFS \| REMOTE) |
| mount data | assign name "host0:", file-system and block-device name "deci4p_drfp_dev_fs" |

No other device name is registered, and there is no lazy registration on the first `host0:`
access.

The announcements DRFP produces:

| Message | Body |
|---|---|
| 2/1 | protocol 0x11100, version 0x01000000, limit 0x00020001, node 0xA100 (flag 0x200) or 0xA000, status 5 (registered, alias) or 7 (open) |
| 2/2 | protocol 0x11100, alias 0x11000 |

## Presence, retries and timeouts

DRFP tracks two states from its manager events: host connected and protocol opened. The
protocol being open is what tells DRFP a file server is present. A disconnect (DCMP 0/1) or a
close (0/5) aborts every queued and waiting request with **0x80010013** (ENODEV).

Sending needs the unit's transport, link and host-connected flags and DRFP's open flag; otherwise
the manager returns 0x8008000A (NO_CONNECT). After queueing a request DRFP asks the manager to
send:

- **NO_CONNECT.** If retrying is enabled, DRFP sleeps 0.5 s and retries, up to 5 times (15 after a
  suspend). When the retries run out it disables retrying and fails with 0x80010013. From then on
  every `host0:` request fails at once, until a host disconnect event enables retrying again.
  Retrying starts enabled. 0x80080007 (already queued) counts as success.
- **Timeout.** DRFP waits 60 s for the reply. On a timeout, if the host is connected and the
  protocol open, it prints "DRFP: no response from file server (0x<tag>, 0x<opcode>)" and waits
  again with no timeout; otherwise it fails with 0x80010013. There is no resend.

### Minimum host bring-up

1. Send DCMP 0/0.
2. Receive 2/1 for 0x11100 and its 2/2.
3. Send DCMP 0/4 {0x00011100}.
4. Serve requests.

## Framing

### Request, Vita to host

| Offset | Type | Field |
|---|---|---|
| +0x00 | 16 bytes | DECI4p header: protocol 0x11100, source 0xA000 or 0xA100, destination 0 |
| +0x10 | u32 | opcode |
| +0x14 | u16 | tag: a counter that starts at 1 and wraps at 16 bits |
| +0x16 | u16 | 0 |
| +0x18 | | body |

### Response, host to Vita

| Offset | Type | Field |
|---|---|---|
| +0x00 | 16 bytes | DECI4p header: protocol 0x11100, exact size |
| +0x10 | u32 | opcode echo; 0xFFFFFFFF means "unsupported" |
| +0x14 | u32 | tag in the low 16 bits |
| +0x18 | u32 | result: 0 or a host error |
| +0x1C | | body |

- The tag is matched against the waiting requests. An unknown tag makes DRFP return 0x80010002 to
  the manager, which drains the packet. Responses may come in any order.
- The Vita never compares the opcode echo with the request. Only CREATE (0x26), FCHSTAT_TIMES
  (0x28) and CHSTAT_TIMES (0x2A) check it for 0xFFFFFFFF. A server should echo the request's
  opcode, and answer an unknown opcode with 0xFFFFFFFF and result 0x110C0, which satisfies both
  checks.
- For every opcode except READ, the Vita copies the whole response over its 0x11000-byte request
  buffer and parses it there. A short response leaves stale request bytes in place, so a server
  must always send the full response sizes listed below.
- Source and destination of a response are not checked.

### Strings

A string is a u32 length, strnlen(s, 0x400) + 1 (the NUL included), followed by the bytes,
zero-padded to a multiple of 4: (strnlen + 4) & ~3 bytes. A path of 0x400 bytes or more is
truncated and its last byte may not be NUL. "P(s)" below is such a string.

The mount root is sent as the empty string "". LOOKUP sends the lookup path, every other operation
the vnode's name. Both appear to be the text after `host0:` as the application wrote it, such as
`C:\dir\file` or `data/file`.

### Path resolution and the name cache

For every path under `host0:`, the path-decoding operation sends **GETSTAT(path)** and claims the
whole remaining path as one element. The name-cache key is the path itself when stat.node is 0,
and "dev0x%08x/node0x%016llx" from stat.dev and stat.node otherwise, so the cache merges different
spellings of the same host file into one vnode. A server that returns node 0 keeps every key as
plain path text. A GETSTAT error fails the resolution: iofilemgr accepts only 0x80010030 (EUNSUP)
from this step.

### Stat record

0x30 bytes:

| Offset | Type | Field | Use on the Vita |
|---|---|---|---|
| +0x00 | u32 | mode, POSIX bits | 0x4000 directory, 0x8000 regular, 0x100 owner read, 0x080 owner write |
| +0x04 | u32 | dev | name-cache key |
| +0x08 | u64 | node (file id) | vnode file id; 0 means the vnode pointer is used |
| +0x10 | u64 | size | `st_size` and the vnode size used by SEEK_END |
| +0x18 | u64 | access time | `st_atime` |
| +0x20 | u64 | modification time | `st_mtime` |
| +0x28 | u64 | change time | `st_ctime` |

Mode to `SceIoStat`:

| Host mode | `st_mode` |
|---|---|
| 0x8000 only | 0x2000 (`SCE_STM_FREG`) |
| 0x4000 only | 0x1000 (`SCE_STM_FDIR`) |
| both | 0x3000 |
| neither | 0 |
| 0x100 | adds 0x104 |
| 0x080 | adds 0x186 |

Every other bit is dropped; `st_attr` and `st_private` are not written. On lookup, create and
rename the vnode is a regular file if mode has 0x8000 or lacks 0x4000, otherwise a directory.

**Times** are u64 microseconds since 0001-01-01 00:00:00 in the proleptic Gregorian calendar,
converted to and from `SceDateTime` (with microseconds). From Unix time:
ticks = (unix seconds + 62,135,596,800) × 1,000,000 + microseconds. The Vita applies no time-zone
adjustment.

### Result codes

| Host result | Vita error | Name |
|---|---|---|
| 0 | success | |
| 0x11002 | 0x80010002 | ENOENT |
| 0x11005 | 0x80010005 | EIO |
| 0x11009 | 0x80010013 | ENODEV (not EBADF) |
| 0x1100C | 0x8001000C | ENOMEM |
| 0x1100D | 0x8001000D | EACCES |
| 0x11010 | 0x80010010 | EBUSY |
| 0x11011 | 0x80010011 | EEXIST |
| 0x11014 | 0x80010014 | ENOTDIR |
| 0x11015 | 0x80010015 | EISDIR |
| 0x11016 | 0x80010016 | EINVAL |
| 0x11018 | 0x80010018 | EMFILE |
| 0x1101C | 0x8001001C | ENOSPC |
| 0x1101E | 0x8001001E | EROFS |
| 0x11024 | 0x8001005B | ENAMETOOLONG (Linux errno 36) |
| 0x11027 | 0x8001005A | ENOTEMPTY (Linux errno 39) |
| 0x110C0 | 0x80010086 | ENOTSUP, "unsupported by host" |
| anything else | 0x80010086 | prints "DRFP: unknown error code %d" |

A transport failure returns its own code, usually 0x80010013. READ and WRITE turn any non-zero
transport result into 0x80010005.

## Opcodes

Sizes are total packet sizes; "pad" is the size of a padded string. Opcode names are descriptive.

| Op | Name | Request body from +0x18 | Request size | Response body from +0x18 | Response size |
|---|---|---|---|---|---|
| 0x04 | OPEN | u32 flags, u32 mode, P(path) | pad + 0x24 | result, +0x1C u32 fd (must be ≥ 0), +0x20 stat | 0x50 |
| 0x06 | CLOSE | u32 fd | 0x1C | result | 0x1C |
| 0x08 | READ | u32 fd, u32 0, u64 offset, u32 length (≤ 0x400000) | 0x2C | streamed (below) | 0x28 + n per chunk |
| 0x0A | WRITE | u32 fd, u8 flags, u8 0, u16 0, u64 offset, u32 n (≤ 0x10000), data | 0x2C + n | result, only when flags = 0 | 0x1C |
| 0x0C | FGETSTAT | u32 fd | 0x1C | result, +0x1C stat | 0x4C |
| 0x0E | GETSTAT | P(path) | pad + 0x1C | result, +0x1C stat | 0x4C |
| 0x10 | MKDIR | u32 mode, always 0x1C0; P(path) | pad + 0x20 | result, +0x1C u32 unused, +0x20 stat of the new directory | 0x50; with 0x1C the Vita sends GETSTAT instead |
| 0x12 | RMDIR | P(path) | pad + 0x1C | result | 0x1C |
| 0x14 | DOPEN | P(path), "" for the root | pad + 0x1C | result, +0x1C u32 handle (must be ≥ 0) | 0x20 |
| 0x16 | DCLOSE | u32 handle | 0x1C | result; 0x11009 is ignored | 0x1C |
| 0x18 | DREAD | u32 handle, u32 1 (entries wanted), u32 0x435 (largest entry) | 0x24 | result, +0x1C–+0x4F unused, +0x50 u32 count (0 = end), +0x54 u32 entry length, +0x58 entry | 0x58 + entry |
| 0x1A | FTRUNCATE | u32 fd, u32 0, u64 size | 0x28 | result | 0x1C |
| 0x1C | TRUNCATE | u64 size, P(path) | pad + 0x24 | result | 0x1C |
| 0x1E | RENAME | P(old), P(new) | both pads + 0x20 | result, +0x20 stat of the new name | 0x50; with 0x1C the Vita sends GETSTAT(new) |
| 0x20 | REMOVE | P(path) | pad + 0x1C | result | 0x1C |
| 0x26 | CREATE | u32 0, u32 mode, always 0x180; P(path) | pad + 0x24 | result, +0x1C unused, +0x20 stat | 0x50 |
| 0x28 | FCHSTAT_TIMES | u32 fd, u32 SCE change bits, stat (only the times filled) | 0x50 | result | 0x1C |
| 0x2A | CHSTAT_TIMES | u32 SCE change bits, u32 0, stat, P(path) | pad + 0x54 | result | 0x1C |
| 0x2C | RESOLVE | P(string 1), P(string 2) | both pads + 0x20 | result, +0x1C u32 length (1 to 0x400, NUL included; the last byte must be 0, else the Vita returns −1), +0x20 string | 0x20 + length |

Opcodes 0x00, 0x02, 0x22 and 0x24 are not used by this firmware. CREATE carries no O_EXCL or
O_TRUNC; the natural reading is "create if missing, without truncating".

### READ streaming

A READ is answered with one or more chunks:

| Offset | Field |
|---|---|
| +0x18 | u32 result |
| +0x1C | u32, ignored |
| +0x20 | u16 count, the total number of chunks |
| +0x22 | u16 index, from 1 |
| +0x24 | u32 n |
| +0x28 | n data bytes |

- Chunk i lands at buffer + (i − 1) × 0x10000. Every chunk but the last must carry exactly
  0x10000 bytes, n may not exceed 0x10000, and no chunk may run past the requested length;
  otherwise the request fails with EINVAL.
- count must match the first chunk's.
- The request completes when index ≥ count or on any chunk with n < 0x10000. One chunk with
  count 1, index 1 and n = 0 signals end of file.
- A non-zero result completes the request with that error; such a packet is exactly 0x28 bytes.
- The packet size must be exactly 0x28 + n.
- Chunks of one READ may interleave with replies to requests of other classes.

The caller loops over 4 MiB requests at increasing offsets until one returns fewer bytes than
asked or the total is reached. `read` uses and advances the file position; `pread` uses the
given offset.

### WRITE streaming

A write is split into chunks of at most 0x10000 bytes, each with its own absolute offset. The
flags byte at +0x1C:

| Flags | Meaning |
|---|---|
| 0 | last chunk: the host must reply |
| 2 | more chunks follow; no reply |
| 6 | more chunks follow, no reply, and this chunk starts a 4 MiB segment (bytes done is a multiple of 0x400000) |

A write of 0x10000 bytes or less is one chunk with flags 0; the first chunk of a longer write
has flags 6. Each chunk is one packet, though its header and data leave in two send calls. For
chunks with flags 2 or 6 the writer continues when the send completes, not on a reply. The call
returns the full requested length: the host cannot report a short write, and only the final reply
carries an error, so a server should report the first failure of a sequence in the flags-0 reply.

After a write the Vita advances the position and raises the cached vnode size to the end of the
data. O_APPEND is passed to OPEN as host flag 0x100, but the Vita still sends position-based
offsets; a host should append and ignore the offset for such a file.

### DREAD entry

| Offset | Field |
|---|---|
| +0x00 | stat (0x30), converted into `SceIoDirent.d_stat` as above |
| +0x30 | u32 name length, including the NUL |
| +0x34 | name |

At most 0x100 name bytes are copied into `d_name`, whose last byte is forced to 0. The largest
entry is 0x435 bytes. `sceIoDread` returns the count: a server sends 1 per entry and 0 at the end,
one entry per request. The Vita does not expect "." or "..".

## VFS operations

| Operation | Wire traffic |
|---|---|
| mount | none; the mount gets a maximum of 0x80 open entries and an I/O cache of 0x10000 |
| umount, set root, sync, init | none |
| devctl | only command 0x5400 with argument length 0x10 and buffer length 8; anything else returns EUNSUP (0x80010030) or EINVAL. Sends RESOLVE(arg[0], arg[2]) into buf[0] (capacity 0x400) and stores strlen in buf[1]. On ENOTSUP it copies arg[2] to buf[0] unchanged |
| decode path element | GETSTAT(path) |
| open | OPEN(name, flags, mode 0). Host flags: 0x1, \| 0x2 for SCE_O_WRONLY, \| 0x100 for SCE_O_APPEND, \| 0x400 for SCE_O_TRUNC. CREAT and EXCL are not sent. The vnode's file id and size come from the returned stat |
| create | CREATE(name). On 0x80010086 (opcode echo −1 or result 0x110C0) it falls back to OPEN(name, (SCE flags & 0xD03) \| 0x200, mode) and CLOSE, with mode = 0x100 if the SCE mode has 0x104 and 0x80 if it has 0x186 |
| close | CLOSE(fd); 0x80010013 becomes 0 |
| lookup | GETSTAT(lookup path), making a file or directory vnode |
| read, pread | READ |
| write, pwrite | WRITE |
| lseek | local only: SET, CUR (position + offset), END (cached size + offset); any other whence returns the position unchanged; no bounds check, 64-bit offsets |
| ioctl, link, unlink, whiteout, cleanup, zerofill | not supported |
| remove | REMOVE(name) |
| mkdir | MKDIR(name); the requested mode is ignored |
| rmdir | RMDIR(name) |
| dopen | DOPEN(name, or "" for the root) |
| dclose | DCLOSE(handle); 0x80010013 becomes 0 |
| dread | DREAD |
| getstat | GETSTAT(name, or "") |
| chstat | below |
| fchstat | as chstat, with FTRUNCATE and FCHSTAT_TIMES on the fd |
| fgetstat | FGETSTAT(fd) |
| rename | RENAME(old name, new name) |
| inactive, sync | none: sync never reaches the host |

**chstat and fchstat.**

1. If the change bits include any of 0x38 (CT, AT, MT), all three `SceDateTime` values must be
   valid (year ≠ 0, month 1–12, day 1–31, hour < 24, minute < 60, second < 60, microsecond
   < 1,000,000), else EINVAL.
2. Bit 0x4 (SIZE) first sends TRUNCATE or FTRUNCATE with `st_size`.
3. Bits 0x38 then send CHSTAT_TIMES or FCHSTAT_TIMES. The stat has mode, dev, node and size 0 and
   carries the requested times; unrequested times are 0. The full change bits are passed along.
4. An ENOTSUP reply prints "please update host tools".

`SCE_CST_MODE` (0x1) never changes the mode; the host sees only the bit. A host should apply only
AT, MT and CT from the times request.

## Concurrency

There are four buffer classes, each with one 0x11000-byte buffer and a semaphore of count 1:

| Class | Used by |
|---|---|
| 0 | every path and handle operation |
| 1 | DREAD |
| 2 | READ |
| 3 | WRITE |

Ten request slots sit under a semaphore of count 10. So at most four requests are in flight at
once, one per class; the host may answer them in any order. A request moves to the wait queue
before it is sent, and the reply wakes its caller when the packet has been read. There is no
cancel, no abort message and no asynchronous operation: iofilemgr's asynchronous calls run these
blocking requests on its own threads.
