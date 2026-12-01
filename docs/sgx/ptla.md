# The 2D unit (PTLA)

A unit on the master, beside the four cores: fills, copies and blits between surfaces in
memory, with format conversion, a colour key and a 2x2 downscale. libgxm's `sceGxmTransfer*`
calls run on it. Measured by writing command streams to it directly from the CPU, with no
microkernel, and checking every destination word [dk: ptla]; Sony's use traced
[fw trace: ptla].

## Driving it

**Sony's kick** [fw trace: ptla]:

| Register | Value | |
|---|---|---|
| BIF_CTRL_INVAL (twice) | 8 | |
| BIF_DIR_LIST_BASE1 (0x0C38) | the transfer's page directory | |
| BIF_BANK0 (0x0C78) | 0x00010007 | the PTLA's directory index (bits 19:16) is 1 |
| MASTER_CLKGATECTL2 (0x4020) | 0x1A9 | the PTLA's clock on (bits 9:8 = 1); 0x2A9 (automatic) otherwise |
| MASTER_PTLA_SLAVE_CMD_0 (0x4180) | the command words, one at a time | ending with FLUSH |

- **Completion** latches TWOD_COMPLETE (bit 27) in MASTER_EVENT_STATUS; with the master's
  EVENT_PDS_ENABLE bit 27 it starts core 0's event program with IR0 PTLACOMPLETE, or with the
  master's host enable it raises IRQ 52 ([events.md](events.md)). TWOD_COMPLETE was set at the
  first read after FLUSH in every test.
- **It runs under automatic clock gating too** [dk: ptla]. Sony turns the clock on for
  each operation, and its completion task sets it back [fw: program A].
- **It needs no microkernel and no directory of its own**: with BIF_BANK0's PTLA index left at
  the probe's directory, every stream ran [dk: ptla].
- **One stream can hold many blits**: 64 blits under one FLUSH did not stall it
  [dk: frame-costs].
- MASTER_PTLA_STATUS (0x4178) read 0 before every FLUSH and after completion;
  MASTER_PTLA_REQUEST (0x417C) counts up per transfer (what it counts was not decoded)
  [dk: ptla]. Sony's watchdog samples it ([microkernel.md](microkernel.md)).
- **A stream the unit cannot run leaves it busy for good**, with its completion raised all the
  same: after a copy of part of a twiddled surface (below), TWOD_COMPLETE was set,
  MASTER_PTLA_STATUS read 1 for as long as it was polled (200 ms and 2 s), MASTER_PTLA_REQUEST
  read the rectangle's width (7 and 12), and a USSE program's stores of the next stream's words to
  MASTER_PTLA_SLAVE_CMD_0 never returned [dk: android-ptla]. A driver that polls
  MASTER_PTLA_STATUS for 0 after the completion sees it at once.
- **With TWOD_COMPLETE among the events that start core 0's event program, a program that polls
  for it leaves that start pending**: core 0's CLKGATESTATUS read 0x880 (the PDS busy) for a
  whole 200 ms poll by the same program afterwards [dk: android-ptla]. Either the completion's
  work runs from the event, as Sony's, or the event is left out of MASTER_EVENT_PDS_ENABLE.

## The command stream

Blocks of words, as Sony's fill [fw trace: ptla]:

```
40060100 70130000   SRC_SURF: STRIDED, format 6 (8888 ARGB), stride 0x100 bytes; address
50060100 70130000   DST_SURF: the same surface
60000010 80402010   BLIT with FILL; the fill colour
00010004 00020008   destination x 8, y 4; size 16 x 8
80000000            FLUSH (a fence with an interrupt)
```

The stride is in bytes. Other blocks measured: SRCOFF (a source offset), CTRL with the colour key
and its mask, and the BLIT flags below [dk: ptla].

## What it does

[dk: ptla, gxm-surveys]

| Feature | Measured |
|---|---|
| **Layouts** (surface word bits 23:22) | 0 strided; 1 32x32 tiles, row-major inside; 2 Morton with y in the low bit. Both round-trip to linear exactly, **whole surfaces only**: a twiddled surface's rectangle starts at (0, 0) with a power-of-two width and height (every side from 1 to 64 measured), a tiled one's at (0, 0) in multiples of 32. The PowerVR driver's 2D transfers refuse anything else, tiled to twiddled and back too, and copy twiddled to twiddled as strided (PVR_PSP2 `sgxtransfer_2d.c`; of these only the twiddled part below was run). Part of a twiddled surface (7x2 at x 1 of an 8x8, 12x5 at (1, 1) of a 16x16) leaves the unit busy for good [dk: android-ptla] |
| **Formats** | 8888 (6), 565 (3), 4444 (1), 1555 (2), 2101010 (13), RAW32 (17), RAW64 (18), RAW128 (19), U8 (0), S8 (14), U88 (4), 888 (5). RAW32, RAW64 and RAW128 twiddle exactly: 4-, 8- and 16-byte texels in Morton order, so BC1 and BC2/BC3 blocks too [dk: android-ptla-raw] |
| **Conversions** | narrowing truncates; 2101010's 10-bit channels are c << 2 \| c >> 6 and its alpha the top two bits; U8, S8, U88 and 888 store the low 1, 1, 2 and 3 bytes of the 8888 word (S8 equals U8 byte for byte) |
| **Byte copies** | a U8 to U8 copy moves bytes exactly, from and to any byte: from surface addresses a word apart, SRCOFF's x and the destination's x count the bytes past them. Nine copies of 1 to 9000 bytes (source and destination offsets 0 to 3, CDRAM and main memory, one reading what the one queued before it wrote) matched byte for byte with the bytes around them untouched [dk: byte-copies] |
| **Fills** | the fill colour is an 8888 word converted to the destination's format, **except into 2101010, where the word is written raw** |
| **Colour key** | CTRL with the key word and a mask word, BLIT SRCCK (bit 5): with SRCCK_PASS (bit 8) only the source pixels that match under the mask are written, without it only the others; mask 0x00FFFFFF ignores alpha. These are libgxm's PASS and REJECT |
| **Downscale** | BLIT bit 7, with a source rectangle twice the destination's in both directions: each destination texel from its four. Per channel, widened to 8 bits (the top bits repeated): each row's pair as (a + b) >> 1, the two results the same way, then cut to the channel's width (108, 19, 228, 17 give 92, where the mean of four is 93). Runs in 8888, 565, 4444, 1555, U88 and U8 [dk: android-ptla]. The PowerVR driver scales by exactly one half in both directions or not at all, and for a destination over 8 wide, under 8 high and 5 to 7 past a multiple of 8 wide sends those last columns as a blit of their own (its HW BRN 34939: the filter goes wrong there; not reproduced here) |
| **Copy order** | BLIT COPYORDER (bits 1:0) names the corner the start coordinates give, for source and destination alike: 0 top-left, 1 bottom-right, 2 top-right, 3 bottom-left. **A blit reads its whole source before it writes**: an overlapping copy is exact in every order. Two blits are not ordered that way |
| **Edges** | a right-to-left rectangle's left edge, x − (width − 1), wraps at 13 bits and the row runs right from it without wrapping again; y wraps at 13 bits |
| **Narrow columns** | a copy 2 texels (8888) wide and 64 high, source stride 16 at an address 8 past a 16-byte boundary, destination stride 8, left the unit busy: the next job's wait for it ran out (a GPU stop). Copies of the same shape had finished in the case before; the cause (the strides, the width, the address) is not isolated [dk: android-vk12] |
| ROT (bits 3:2), UPSCALE (bit 6 with CTRL's factors) | ran to completion; not decoded |
| Not run | the YUV formats (7-12), 888 with swizzle (16), FENCE |

- **With an 8-pixel stride its Morton layout is a row of x-first 8x8 tiles** ([pbe.md](pbe.md)),
  so it can decode buffers in that layout into a linear (transposed) picture and encode them
  back, exactly
  [dk: pbe-tiles]. It does that no faster than the PBE's strips ([pbe.md](pbe.md)):
  behind the 3D about 60 µs a pass and 3.5-5 ns a pixel [dk: frame-costs].
- **Through the system-level cache** like the units whose output it copies. Program A's 2D kick
  (A 0x1E81-0x1E97) skips the cache block the TA and 3D kicks run, and its completion makes no
  SLC request [fw: program A]; the traced fill had an SLC flush and invalidate (0x11) among the
  microkernel's writes before it [fw trace: ptla], which the code puts down to other
  work in the same run [inferred].

## Ordering with the 3D

**A 2D operation on memory that queued 3D work still uses waits for that 3D, and the next render's
TA behind it waits for the operation**: the 3D runs dry meanwhile. A game's clears done as fills
(three operations a clear, ~1000 a second) left the 3D waiting for the 2D unit in 9-15% of samples,
about 80 µs an operation; one operation a clear brought it back to 5-9%
[dk: stage-2d]. A clear that later draws join costs less as the render's first draw.

A copy out of x-first tiles with scaling and format conversion is not one 2D operation; it is a
small render ([pbe.md](pbe.md)).
