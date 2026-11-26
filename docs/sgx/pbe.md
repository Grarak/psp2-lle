# The pixel back end (PBE) and the end of tile

When a tile is shaded its colour leaves the on-chip output registers through the PBE. Nothing is
written to memory before that, and only what the end-of-tile program asks for is written.

## The end of tile

The pixel data master runs the **pixel event program** (EVENT_PIXEL_PDS_EXEC/DATA/INFO,
0x0A5C-0x0A64; Sony's INFO 0x4000) at the end of each tile; it starts the end-of-tile USSE
program [fw trace: ta-overlap; dk: first-render].

What the task sees [dk: eot-task]:
- **One task per 16x16 block, four per 32x32 tile.**
- **IR0** (moved into pa0 by the event program's DOUTA): the tile's origin in 16-pixel units, X in
  bits 7:0 and Y in bits 15:8, the same in all four tasks; bit 17 always set and bit 16 on the
  last tile (the PDS's PBE-enable and end-of-render flags). **IR1** is 2 (end of tile), 6 on the
  last tile.
- **Special registers** tell the four tasks apart:

  | Register | Value |
  |---|---|
  | PIPENUMBER (17) | the block in its tile: (bx & 1) \| (by & 1) << 1 |
  | QUADRANTX (23) | the block's x offset in the tile: 0 or 16 |
  | TILEY (24) | the block's y offset: 0 or 16 |
  | CORENUMBER (45) | the tile's core: (tx & 1) \| (ty & 1) << 1 on a 2x2-tile target |
  | TILEXY (43) | 0 |
  | OUTPUTBASE (18) | 0x0A |
  | TASKID (21) | 0x0F |

- **The program sees all 128 o registers of its partition**: a 16x8 block of pixels, in the
  Morton order x0 y0 x1 x2 y1 x3 y2 [dk: pbe-emits].

**Rules** [dk: eot-task]:
- **The PBE takes one set of emit words per tile and emit**, the first task's: the words must
  be the same in all four tasks.
- **Read pa0 (the tile's position) before any load and wait**: a program that read a register
  with `ldr` and waited first lost IR0.
- **A shift with a special-bank source reads 0**: copy the special register into a temporary
  first.
- **An emit reads its o registers late**, after the program has moved on: writes to them after
  an emit showed in what it stored. Nothing may write them between an emit and the program's end.
- **The tile's last emit must advance the PBE's tile queue.** Every emit but the last carries
  NOADVANCE (word 5 bit 31); a last emit with it leaves the PBE waiting for another, and the
  render never ends.
- **An emit clipped to nothing still advances it**: XMIN and YMIN 4095 over XMAX and YMAX 0
  stored nothing, and the render ended, while the pixel program wrote the target itself
  [dk: android-mrt].
- An end of tile that stored with `sta32` and a store fence hung once (not bisected) [open].

Sony's end-of-tile programs are `phas`, six `limm` of the PBE words, `emitpix.freep`, then
`phas.end` [fw trace: eot2x].

## An emit

`emitpix` sends six PBE words from r0-r5, with a sideband; the last emit of the tile carries
`.freep` [dk: pbe-emits; fw]. The sizes, layout and clip are measured
[dk: pbe-tiles]:

| Word | Fields |
|---|---|
| 0 | pack mode (31:28), MEMLAYOUT (27:26), SRCFORM_F16 (25), EXTMODE1 (23), SWIZ (21:20), COUNT (bit 16: 256, a block's pixels) |
| 1 | the base address (31:2, any 4-byte address); ROTATE (1:0) |
| 2 | (stride in pixels − 1) >> 1 |
| 4 | YSIZE (31:28), XSIZE (27:24): log2 of the surface's sides in 16-pixel units, for TWIDDLED; XMIN and YMIN in the low bits |
| 5 | XMAX (11:0) and YMAX (23:12); NOADVANCE (31) |

Sideband bits: SCALE_AA (bit 0), TILERELATIVE (bit 2), DITHER (bit 3), the gamma modes 0x1000
and 0x3000 [dk: pbe-emits, pbe-tiles, gxm-surveys].

- **The clip is inclusive, per pixel, in absolute pixel coordinates.**
- **Without TILERELATIVE** an emit addresses its own 16x16 block with coordinates 0-15 from the
  base alone, and its clip compares those.
- **MEMLAYOUT**: 0 LINEAR; 1 TILED (32x32 tiles, row-major, linear inside); 2 **TWIDDLED**
  (Morton, y first; over a non-square surface Morton over the shorter side with the longer
  side's higher bits above, the texture unit's SWIZZLED order); 3 stores exactly as LINEAR.
  LINEAR ignores the sizes.
- **The channel order (SWIZ) says how the channels lie in memory, not which register lanes
  they come from** [fw: libgxm; dk: pbe-emits].

### Pack modes

From a U8888 source 0xAABBGGRR [dk: pbe-emits, pack5551]:

| Word 0 | Mode | Stored |
|---|---|---|
| 0x00x10000 | U8888, SWIZ 0-3 | 0 as the source; 1 ARGB; 2 0xRRGGBBAA; 3 0xBBGGRRAA |
| 0x10010000 | U888 | 3 bytes, R first |
| 0x30010000, 0x30110000 | R5G6B5 SWIZ 0, 1 | R in the low bits; SWIZ 1 conventional (red 0xF800) |
| 0x40010000 | A1R5G5B5 | from bit 15 down: SWIZ 0 A B G R, 1 A R G B, 2 R G B A, 3 B G R A |
| 0x50010000 | A4R4G4B4 | A in the top nibble, R in the low one |
| 0x60010000 | A8R3G3B2 | A the high byte, R in the low byte's top 3 bits |
| 0x70010000, 0x80010000 | MONO16, MONO8 | the upper half-word (B, A); the A byte |
| 0x90010000, 0xA0010000 | PBYTE, PWORD | raw bytes, half-words: a quarter, a half of the pixels |
| 0xB0010000-0xE0010000 | PT1, PT2, PT4, PT8 | pass-through, below |
| 0xF0010000 | F16 | the low 16 bits raw |
| 0x00810000, 0x10810000 | EXTMODE1 F16F16, F32 | the raw word |
| 0x60810000, 0xD0810000, 0xE0810000 | EXTMODE1 U2101010, X8U8S8S8, S8888 | the raw word |
| 0xB0810000, 0x80810000 | EXTMODE1 U88, U8 | R, G; R (SWIZ 1-3: A, R, R) |

- **Conversions truncate**, with no rounding.
- **A LINEAR store in a two- or three-byte mode reads back exact**: R5G6B5 SWIZ 1, A1R5G5B5
  SWIZ 2, A4R4G4B4 SWIZ 2 and U888 SWIZ 1, the stride in pixels as for U8888, read as LINEAR
  textures of the same layout ([tsp.md](tsp.md)) and stored again, gave the bytes a buffer of
  that format holds, also after a 1.5x picture's bilinear downscale (flat areas)
  [dk: linear-stores].
- **Dither** (sideband bit 3, on 565, 4444, 1555 and 8332) is exact over all 256 levels at all 16
  positions [dk: gxm-surveys]: with m = 2^bits − 1 and s = 8 − bits, a channel v stores
  floor((m·(v + c) + 2^s − 1) / 256) clamped to m, c = (T[y′][x′] >> (4 − s)) + 1 (for s > 4,
  (T << (s − 4)) + 1), T = [[5,13,7,15], [9,1,11,3], [6,14,4,12], [10,2,8,0]], (x′, y′) the
  position mod 4 with green flipping x′, blue y′ and alpha both. One-bit alpha is not dithered.
  On 8332 the low byte's layout changes with dither (B2 G3 R3 from the high bits).
- **Gamma** from an F16 source (SRCFORM_F16) is an sRGB encode rounded to nearest (grey 0, 17, ...
  255 stores 00 49 66 7C 8D 9C AA B6 C1 CB D5 DE E7 EF F7 FF), then truncated to the channel's
  width; alpha is truncated as it is. On a U8888 source it leaves RGB as is and stores alpha 0;
  on U8 and U88 the PBE reads the source as halves [dk: gxm-surveys, pbe-emits].
- **OOFF** starts at o(n + OOFF) mod 128: even values work, **odd values hang the 3D** (the PBE
  takes the o registers in pairs). **INCP** 1 reads the next partition of 32x8 pixels. SRCSEL 1-3
  showed nothing [dk: pbe-emits].

### Pass-through modes

PT1 stores the U8888 layout, a word a pixel. PT2, PT4 and PT8 give a pixel 2, 4 or 8 words in
rows of 64 such pixels, writing only its first word; PT2 has only two block origins a row
[dk: pbe-emits].

## Two-word pixels

**DOUBLE_PIXEL_PARTITIONS (0x0148) = 1** gives each pixel two output words, one 64-bit o register,
and a tile twice the partitions [dk: pbe-emits]:
- In the end of tile one 64-bit o register is one pixel: `limm o(2n)` writes pixel n's word 0,
  odd `limm` registers write nothing.
- A pixel program writes both words with one vector move (`vmov.f32 o0.xy, pa0.xy`); a `limm` to o1
  does not reach word 1.
- **F16 × 4** (`0x01010000`) and **F32F32** (`0x11010000`) store (word 0, word 1) per pixel, exact;
  F32F32 with SWIZ 1 stores (word 1, word 0). One-word formats read the buffer word by word, the
  image doubled in x. No mode stores one word of a two-word pixel.
- The shell renders a 64x64 F16 × 4 target this way, and so does libgxm [fw trace: pbe-emits].
- **A TWIDDLED render's base off a multiple of 128 bytes fails**: ETC1 blocks stored TWIDDLED
  (64-bit pixels) at a base 184 bytes into a block read back wrong, and 8-bit pixels at 344 bytes
  in never finished the 3D (the microkernel got no event); bases 128, 256 and 2048 bytes in stored
  right [dk: compressed-cubes]. Alignments between 8 and 128 bytes are not measured.
- **TWIDDLED stores 64-bit pixels in the texture unit's order**: compressed ETC1 blocks, one
  64-bit pixel each, landed at their SWIZZLED places [dk: raw64-pds].

## Averaging emits (SCALE_AA)

SCALE_AA (sideband bit 0) averages each 2x2 block into a surface of half the size, truncating;
its clip, sizes and stride are in that surface's pixels. libgxm resolves 2x and 4x MSAA and its
1x downscale with it (one SCALE_AA emit a tile) [dk: pbe-emits, gxm-surveys,
pbe-downscale; fw trace: eot2x].

Mixed with plain emits [dk: pbe-downscale, scaleaa-hang, upscale-2x]:
- **A SCALE_AA emit issued while plain emits are still in the PBE hangs the 3D.** Inside one tile
  that is a plain emit before a SCALE_AA one. Across tiles it is one tile's last plain emits and
  the same core's next tile's first SCALE_AA emit, so it shows only once a core has several tiles
  (4x4 tiles and up; never with one tile a core). **A PBE data fence right before each tile's
  first SCALE_AA emit removes it**: `idf drc0, pixelbe` (`f820400000000000`) then `wdf drc0`
  (`f920000000000000`). A 26x16-tile render then stored both pictures, 3D 1078 µs against 1065 µs
  unfenced. The fence as the end of tile's first instructions is not enough (16 tiles hung), nor
  is PIXELBE's AA_EDGEOPT_OFF (0x0400 bit 10); a fence before every emit works (1490 µs).
- **A SCALE_AA emit with an empty clip (XMIN past XMAX) followed by plain emits in the same tile
  breaks the PBE**: that render or a later one hangs, or the next TA never drains. No fence helps.
  Empty SCALE_AA emits alone, and empty plain emits, are harmless.
- **The emit right after a SCALE_AA emit loses two pixels a tile if its MEMLAYOUT differs**; the
  same layout, or a one-pixel emit between, avoids it.

## Rotation

**ROTATE, the address word's two low bits, turns the stored tile by quarter turns**, the stride and
base unchanged. Against a picture drawn transposed (as the test driver draws x-first tiles, below): 0 stores the
transpose, 1 (90°) the upright picture mirrored left to right, 3 (270°) the upright picture
itself in rows of its width, 2 (180°) the transpose turned half round [dk: pbe-rotate].

## Storing x-first 8x8 tiles

The PBE writes LINEAR, TILED or TWIDDLED, never 8x8 tiles with x first in their Morton order
(the transpose of TWIDDLED's). It stores them anyway [dk: pbe-tiles, eot-task]:
- **Draw the picture transposed**: TWIDDLED's order inside each 8x8 block is then x-first.
- **Emit each 32x32 tile as eight 8x16 TWIDDLED strips**, each clipped to itself, with its base
  moved by the strip's x-first offset less its TWIDDLED index: each strip is two x-first tiles
  side by side.
- The strips' bases and clips are linear in IR0's X and Y, so one end-of-tile program serves every
  tile. Exact in RGBA8, RGB565, RGB5A1, RGBA4 and RGB8, over 64x64 and 256x256.

## What emits cost

- **About one emit per 1.1 µs a core**, clipped or not: 8 strips from each of the 4 tasks is 32
  emits a tile, about 37 µs, against 4 emits for a plain store. It overlaps the next tile's
  shading, so a heavy pass hides it [dk: eot-task].
- **In a light pass the store is the pass**: one quad over a 256x128 buffer took 157 µs of 3D
  stored as x-first tiles and 43 µs as one LINEAR emit a tile (about 1.3 ns a pixel); a frame's 3D
  went from 11.2 to 9.7 ms [dk: frame-costs, texperf-scenes]. Loading the picture first
  adds about a tenth to such a pass [dk: stage-2d].

## The PBE fence

`idf drc0, pixelbe` + `wdf drc0` waits until the PBE has drained the emits before it
([sync.md](sync.md)) [dk: scaleaa-hang].

## Registers

PIXELBE (0x0400; 0x80 in the recipe and Sony's renders) [fw trace: ta-overlap];
PBE_PIXEL_CHECKSUM (0x0924), which moves while the PBE works and which Sony's watchdog reads
([microkernel.md](microkernel.md)).
