# Image synthesis (ISP): visibility, depth, stencil, the mask and multisampling

The first unit of the shading run. For each tile it takes the tile's primitives from parameter
memory and decides, per sample and on chip, which of them is seen, before any pixel program
runs.

## What it keeps on chip

Per tile and per sample: a 32-bit float depth, an 8-bit stencil and a one-bit mask
[sdk: GPU User's Guide]. The tests run in fixed function and no program reads these values: the
only way out is to store the tile's depth to memory (ZLS, below) and read that back as a
texture in a later render.

## The ISP state words

Each draw's state carries ISP words A, B and C for front and back faces ([ta.md](ta.md)); the TA
copies A and B into every block ([parameter-format.md](parameter-format.md)).

**ISP A:**

| Bits | Field | |
|---|---|---|
| 27:25 | PASSTYPE | 0 opaque, 1 translucent, 2 punch-through, 3 mask update, 5 depth feedback: libgxm's SceGxmPassType values are this field [sdk; dk: draws-5] |
| 24:22 | DCMP: the depth compare | libgxm's SceGxmDepthFunc values are this field: 0x01C00000 is ALWAYS [sdk; dk: zls-stencil] |
| 20 | DWRITEDIS: no depth write | [dk: renders-h] |
| 11 | 2SIDED: back faces take the back words (4-6) | without it every primitive takes the front words, whatever its winding [hdr; dk: android-stencil] |
| | the object type | a line block's word is a triangle's with 0x8000 added; points are sprites [dk: ta-rules] |
| 9 | BPRES: ISP B present | |
| 8 | CPRES: ISP C present | without it the ISP ignores ISP C [dk: stencil] |
| 7:0 | SREF: the stencil reference | [dk: stencil] |

Sony's draws: `0x01D00200` (opaque, ALWAYS, no depth write, B present) and `0x00D00200` for back
faces; the shell's full-screen draws `0x03C00200` [fw trace: ta-overlap].

**ISP C** (the stencil) [dk: stencil]:

| Bits | Field |
|---|---|
| 27:25 | SCMP, with the depth compare's codes |
| 24:22 | SOP1: on stencil fail |
| 21:19 | SOP2: on depth fail |
| 18:16 | SOP3: on pass |
| 15:8 | compare mask |
| 7:0 | write mask |

The operations, 3 bits each, are KEEP, ZERO, REPLACE, INCR, DECR, INVERT, INCR_WRAP, DECR_WRAP.
Every compare, operation, mask and fail path, and the back-face words with 2SIDED, hold up in
dEQP's GLES2 stencil cases: 211 of 222 pass, the rest unsupported or a stencil kept across
renders [dk: android-stencil]. The PowerVR driver sets 2SIDED only when the faces' stencil states
differ and nothing is culled; with culling it puts the drawn face's state in the front words
[sdk: DDK opengles2/validate.c].

ISP B's contents were not decoded [open].

## Pass types

- **Opaque: hidden surface removal.** Of the opaque primitives over a sample only the front one
  is shaded, whatever the draw order. The background object is hidden too: an opaque draw's
  program finds nothing written in its tile in the output registers
  ([usse.md](usse.md)) [dk: draws-5].
- **Translucent:** shaded in draw order over what is under it; its program reads the pixel's
  current colour on chip [dk: draws-5].
- **Punch-through:** the program decides whether a pixel survives (a kill, [usse-instructions.md](usse-instructions.md));
  the ISP waits for its answer before it rejects anything behind. **A program that kills must be
  drawn punch-through**: its first phase waits for the ISP's feedback, which the opaque and
  translucent types never give [dk: console-runs].
- **Depth feedback:** the program writes the depth (`depthf`); nothing is rejected before the
  program has run, and every layer of overdraw is shaded. A W-buffered pass whose programs wrote
  their depth took 36-42 ms of 3D; with the depth from the TA's WBUFFEN and no feedback, 13 ms
  [dk: wbuffen-game]. **A fed-back depth is clamped below 0, not above 1**: depths under 0
  compared equal as 0, depths over 1 compared and were stored above 1 in 16-bit, 24-bit and
  F32 buffers, so the program clamps it to 1 itself [dk: android-fragdepth].
- **Mask update:** the draw changes the per-sample mask instead of the colour (below).

Avoiding the kill helps less than avoiding the feedback: full-screen alpha-tested overlays
cost 10.8 ms of a pass killing and 10.2 ms giving the failures alpha 0 instead (no change in a
pixel, since their blend left the target unchanged under alpha 0) [dk: kill-cost].

### What the ISP holds back, and when it lets go

The hidden surface removal stage holds one pending pixel a position, with its pass type, and
sends pixels on to be shaded only when it must [sdk: GPU User's Guide, "ISP Flushes Based on
Shader Pass Type"]:

- **An opaque pixel over a pending opaque or translucent one replaces it** unshaded: this is
  the hidden surface removal.
- **Any other overlap flushes the tile** ("flush from overlap"): a translucent or
  punch-through pixel over a pending one, or an opaque pixel over a pending punch-through one,
  sends every pending pixel of the tile on. The ISP does not wait, but the batches it sends
  can be small and fall on few of a tile's four quadrants.
- **A triangle that is opaque or translucent after one that was punch-through or depth
  feedback flushes the tile and stalls** ("flush all"): the ISP waits, before its depth test,
  until the USSE has returned the kill or depth of every flushed pixel. The rule is by
  triangle, not by pixel.
- **A tile's triangle count has a hardware limit**; reaching it flushes too [sdk: Hidden
  Surface Removal tutorial].
- Sony's order for a scene: the opaque draws, then those that kill or write depth, then the
  blended ones.

Measured on two games' scene passes (240x400; 17,000 and 32,000 triangle pieces in the tiles;
every fragment program replaced by one load of 128 dependent instructions, 3D ms)
[dk: pipe-use]:

| | as drawn | punch-through draws typed opaque | translucent draws typed opaque | every draw opaque |
|---|---|---|---|---|
| a scene that alternates opaque and punch-through draws twelve times | 15.6 | 8.9 | 15.3 | 9.3 |
| a scene that draws opaque first, then punch-through, then blended | 13.3 | | | 8.9 |

- In the alternating scene the punch-through draws (an eighth of the fragments that pass the
  depth test) cost 44% of the load's time; its few blended draws nothing. Moving each
  punch-through run behind the opaque run after it took a quarter off (11.5 ms); the rest
  goes only with the type.
- **With the game's real programs the move gained nothing** (16.5 against 18.3 ms, and 21.0
  against 19.9 in a second pass). Their kills sit in a first phase of 10-12 instructions, so
  the stall is short; and an early punch-through draw's depth may reject the opaque pixels
  behind it before they are ever pending, which the move gives up (a reading, not measured).
- **A punch-through fragment's instructions cost more than an opaque one's, after the kill
  too**: 32 instructions more in the punch-through programs alone cost 1.34 ms a pass before
  the kill's phase boundary and 0.91 ms after it, 25,000 fragments: about 4 pipeline slots a
  fragment-instruction against under 1.6 for the opaque draws.

## The background object

**There is no hardware clear.** Each tile starts with a background object: a program that
writes the tile's starting colour, with its depth and stencil from the render's background
values or from a load [sdk: GPU User's Guide; dk: first-render].

| Register | |
|---|---|
| ISP_BGOBJ (0x04BC) | STENCIL bits 7:0 (the starting stencil), MASK bit 8 (the starting mask), ENABLEBGTAG bit 9; Sony and the recipe write 0x300 |
| ISP_BGOBJDEPTH (0x04B8) | the starting depth, a float (1.0) |
| ISP_BGOBJTAG (0x04C4) | the background record: (address − base) >> 4 \| 2 << 24 |

[dk: zls-stencil, first-render; fw: SceGpuEs4 `0x8100C008`]

- **The background record** holds the background's PDS words (secondary, DMS, primary) and three
  corner positions in the TA's (pixel + 1024) × 16 form [dk: first-render].
- **Its colour must come from SA or the program itself.** A colour DOUTA'd by its primary PDS
  program reached one task per tile and drew stale values elsewhere; the same colour DMA'd into
  SA by its secondary program (SECATTRSIZE at least 1) drew exactly ([pds.md](pds.md))
  [dk: first-render].
- **Loading the colour**: a background program that reads the target itself as a point-sampled
  texture loads the old picture exactly [dk: renders-h].
- **A tile no primitive reached is skipped whole**: no background, no load, no store, its memory
  keeps its old bytes [dk: renders-h, full-screen]. To fill a whole target, put every
  tile in the scene: a full-target quad with depth compare NEVER, drawn first, does so without
  drawing a pixel [dk: full-screen].

## Clipping to part of the target

- **Region clip** (state words 10 and 11): a window in whole 32-pixel tiles, inside or outside of
  which a draw is not drawn. 2000 draws, half with a moving clip window: every pixel exact in 600
  frames [dk: draws-6].
- **The render box (ISP_RENDBOX1/2, 0x040C, 0x0410) has no effect on a normal render**: boxes
  covering one column or row of tiles still gave every pixel [dk: renders-h].
- **The mask** (below) keeps a viewport that is off the tile grid without killing.

## The mask

[dk: zls-stencil, lit-registers, upscale-passes]

- **A sample whose mask is 0 rejects every later fragment**, whatever the depth compare; the
  background object still draws. Masked samples are rejected before the depth test, so neither
  colour nor depth lands there.
- **The starting mask** is ISP_BGOBJ's MASK, or bit 31 of each loaded F32 depth word when the
  depth format loads it (DF32M, below).
- **Drawing does not change it**; a mask-update pass does (libgxm's SCE_GXM_PASS_TYPE_MASK_UPDATE)
  [sdk: libgxm].
- **Use**: clearing the mask outside a viewport that is off the store grid, once a render is
  open, keeps its draws outside unwritten while they stay opaque; a kill at the viewport's edge
  would make them punch-through. A game's scene pass went from 96% to 100% speed with its lit
  programs 4 primary attributes smaller [dk: lit-registers]. A viewport on the
  store grid but smaller than the target gains from the same mask: what its triangles draw
  between the viewport and the guard band ([ta.md](ta.md)) is otherwise shaded and thrown
  away (a scene pass 20.9 -> 16.9 ms, the pictures unchanged; a second game whose triangles
  do not reach the margin gained nothing) [dk: pipe-use].
- **A mask-update object makes its tile a rendered one**: a tile with nothing but the mask's
  rectangle in it is loaded, shaded for its background and stored like any other. A mask over
  the whole margin of a 512x256 target added 0.12 ms to a five-draw pass that had touched only
  its 400x240 part's tiles; kept to the margin inside those tiles, with the draws' region clip
  on the same tiles, it added nothing, and the scene pass above took 15.8 ms
  [dk: mask-margin].
- **In an upscaled render the mask hangs the 3D within minutes**: a 3D never ended, core 0 with a
  task slot held (0xAAAAAAAB), at 2x and at 1.25x; the same mask at 1x ran for long sessions. Why
  is open [open].

## Depth and stencil in memory (ZLS)

The ISP loads and stores depth, stencil and mask per tile, for the tiles a render touches
[dk: renders-h, zls-stencil, zls-offset].

### Registers

| Register | |
|---|---|
| ISP_ZLSCTL (0x0480) | the controls below |
| ISP_ZLOAD_BASE (0x0484), ISP_ZSTORE_BASE (0x0488) | depth load and store bases |
| ISP_STENCIL_LOAD_BASE (0x048C), _STORE_BASE (0x0490) | the separate stencil's bases; ENABLE is bit 0 |
| ISP_ZLS_EXTZ_RGN_BASE (0x050C, each core) | Sony points it at a region-header block other than the one rendered, in all four cores [fw trace: ta-overlap] |

ISP_ZLSCTL [hdr; dk]:

| Bits | Field |
|---|---|
| 1 | FORCEZLOAD |
| 2 | FORCEZSTORE |
| 10:3 | ZLSEXTENT: tiles a row − 1 |
| 12 | the load is tiled |
| 13 | SLOADEN: load the stencil |
| 14 | ZLOADEN: load the depth |
| 15 | MLOADEN: load the mask |
| 16 | STORETILED |
| 17 | SSTOREEN |
| 18 | ZSTOREEN |
| 19 | MSTOREEN |
| 20 | EXTERNALZBUFFER |
| 23:21 | the load format |
| 26:24 | the store format |

- **The bases are offsets from BIF_ZLS_REQ_BASE (0x0CB0).** Sony writes 0 there; a driver that
  sets it to its scene window's base keeps its depth buffers inside that window.
- **Depth and stencil kept from one render to the next**: I24ZI8S load and store (formats 1, the
  stencil in the word: SLOADEN and SSTOREEN, the separate stencil's bases off), linear rows,
  EXTERNALZBUFFER, FORCEZLOAD and FORCEZSTORE. Every dEQP GLES2 stencil case and a draw over a
  glFlush came out right [dk: android-zsplit].
- **A tile no primitive reaches is skipped whole**: its colour keeps what memory held (a
  launcher's earlier frames showed in the tiles a frame did not draw in) [dk: android-ui], so its
  depth and stencil are most likely not stored either: a clear that draws nothing would leave
  them to the next render's load. That driver's depth and stencil clears reach every tile with a
  quad [inferred].
- **A tile loads or stores only with FORCEZLOAD/FORCEZSTORE or its region header's
  ZLOADENABLE/ZSTOREENABLE**; ZSTOREEN with EXTERNALZBUFFER and no force stores nothing.
- **Layout**: (ZLSEXTENT + 1) tiles a row: rows of samples linear, or with the tiled bits 32x32-
  sample tiles one after another. The load and the store may differ: a tiled load and a linear
  store move every sample, depth and stencil alike.
- **A load base is a plain address with 16-byte granularity**, independent of the store base:
  one tile, one tile row, one row or 16 bytes below the buffer shifts every loaded sample by
  exactly that (4096 of 4096 samples in six runs). The offset applies to the whole render.
- **Loaded depth drives the depth test**: with depth loaded at 0.7 and DCMP LESS, exactly the 90
  nearer pixels drew, and the store kept the nearer depth.
- Sony's TE_PSG has EXTERNALZBUFFER-related bit 25 set with a depth buffer (0x03400000) and clear
  without (0x01400000) [fw trace: ta-overlap].

### Formats

| Code | Format | Store | Load |
|---|---|---|---|
| 0 | F32Z | the float | **without the sign bit**: −0.25 comes back 0.25 |
| 1 | I24ZI8S | min(trunc(z × 2^24), 0xFFFFFF), the stencil byte above | v / 2^24, 0xFFFFFF as 1.0 |
| 2 | I16ZI16Z | 16-bit min(trunc(z × 2^16), 0xFFFF), two samples a word: stored linear, rows of two bytes a sample [dk: byte-copies] | v / 2^16 |
| 3 | F32ZI8S | **hangs the render**: MMU faults (requestor 12 storing, 13 loading), with or without both stencil bases | hangs |

**libgxm's depth-stencil formats are ZLSCTL fields**, and none selects format 3
[sdk: libgxm; dk: zls-stencil]:

| Format | Value |
|---|---|
| DF32 | 0x00044000 |
| S8 | 0x00022000 |
| DF32_S8 | 0x00066000 |
| DF32M | 0x000CC000 |
| DF32M_S8 | 0x000EE000 |
| S8D24 | 0x01266000 |
| D16 | 0x02444000 |

Sony's shell depth (0x025440E8) is D16 with EXTERNALZBUFFER and 30 tiles a row.

- **The separate stencil** (DF32_S8, S8, DF32M_S8) is one byte a sample in the depth's layout. It
  moves only with ENABLE in its base register and SLOADEN or SSTOREEN; a store without a load
  writes 0, or ISP_BGOBJ's stencil.
- **DF32M**: MLOADEN loads bit 31 of each F32 word as the sample's mask and MSTOREEN stores it
  back; a store with no mask loaded stores ISP_BGOBJ's MASK (a clear depth of 1.0 stored as
  0xBF800000).

## Multisampling

[dk: gxm-surveys, msaa-partial, pbe-emits]

- **4x sample positions**: (0.375, 0.125), (0.875, 0.375), (0.125, 0.625), (0.625, 0.875), the
  rotated grid of ISP_MULTISAMPLECTL 0xEAA26E26. A sample exactly on a primitive's right or
  bottom edge is outside.
- **2x**: (0.25, 0.25) and (0.75, 0.75). A 2x depth surface is w × h × 2 samples, 2x doubling only
  y: a stride of twice the width faulted the depth store. Stored linear, a pixel row's two samples
  are two adjacent rows: a point read at the line between each pixel row's two sample rows gave
  every pixel the depth a quarter pixel up and left of its 1x centre along two gradients, the
  (0.25, 0.25) sample [dk: byte-copies].
- **Sony's 2x render** [fw trace: msaa2x-trace]: TE_AA (0x0204) 0x40000000, 3D_AA_MODE
  (0x042C) 1, MTE_MULTISAMPLECTL (0x0250) and ISP_MULTISAMPLECTL (0x04C8) both 0xCC44,
  MULTISAMPLECTL2 (0x04CC) 0x188 as at 1x, PIXELBE (0x0400) 0x80 as at 1x. The macrotiles count
  pixel tiles, rounded to four along an axis of one sample and to two along y (a 32x32 target: 4 x
  2, MTILE stride 8); TE_SCREEN counts pixel tiles (0 for that target); the region array holds the
  sample tiles (ISP_RGN size 0x300 = 2 × 2 macrotiles × 4 × 4 tiles × 12). The depth is I24ZI8S,
  tiled, one 32x32-sample tile a row.
- **A multisampled depth buffer holds whole pixel tiles of samples**: the ZLS loads and stores
  every sample tile of a pixel tile (4x: 64x64 samples for 32x32 pixels), so a row is
  align(w, 32) × sx samples and there are align(h, 32) × sy rows. Padded in samples instead
  (align(h × sy, 32) rows), a 32x16 4x I24ZI8S target of 8 KiB got 32 rows, and the store wrote
  the tile's other 32 rows one page past its end (a BIF fault, requestor 9) [dk: android-pgo].
- **The 2x resolve is the plain averaging emit**: libgxm's store of a 32x32 2x target is one emit a
  tile, LINEAR U8888, sideband 5 (SCALE_AA and TILERELATIVE), sizes and clip 32x32 in pixels, as
  for 4x: the emit carries no sample count, and of the 3D's registers only 3D_AA_MODE, the
  multisample controls and the layout differ from a 1x render's [fw trace: msaa2x-trace].
  The test driver's 2x passes with those registers and that emit draw games' frames correctly on the DevKit
  [dk: msaa-games].
- **Resolve** (the PBE's downscale, [pbe.md](pbe.md)) averages and truncates.
- **A partial render in a multisampled scene resolves early**: the reload gives every sample of a
  pixel the stored average (rows where one of four samples was white come back all 0x3F), and
  later geometry blends with that.
- **A per-sample run** (PHAS rate sample, [usse-instructions.md](usse-instructions.md)) **is not
  shown to run per sample.** Its 4x target's memory, read raw, holds one value for all four
  samples of each pixel, and INSTNRINSLOT (25) in that value is the pixel's place in its 2x2
  quad ((x & 1) + 2 (y & 1)), not a sample [dk: android-msdump]. The earlier reading that
  INSTNRINSLOT is the sample read the samples back through a texture whose coordinates ran at
  twice the texels over that layout, which gives exactly that [dk: android-sample-rate]. The
  iterators give the pixel's centre and gradients run across pixels. INSTNRINTASK (40) is the
  instance's slot in its task, MOEITERATIONNR (26) reads 0.
- **The run is per sample, and INSTANCEVALIDMASK (20) is 1 << its sample** at 4x: drawn into a
  resolved 4x target with the register's bits 0-2 as colour, each bit was set in one sample
  of every pixel (all three channels 63, the average of one 255 and three 0); gl_SampleID as
  that bit's index then took all four values in every pixel (bits 0 and 1 at 127, bit 2 at 0).
  Of the other special registers 16-28 and 40-47, only SEQUENCENUMBER (19, all three bits
  differing in 1008 of 1024 pixels), TASKID (21) and 22 differed between a pixel's samples, none
  as an index [dk: android-sample-id].
- **At pixel rate INSTANCEVALIDMASK is the pixel's covered samples**: 15 inside a 4x triangle;
  on a pixel two triangles split, 12 for one and 3 for the other, and a per-sample run of
  either triangle alone reads its own two samples' bits [dk: android-sample-id].
- **A per-sample run into the PBE keeps every sample where two objects share a pixel** once its
  invalid instances skip every write ([usse.md](usse.md#skipinv)). The samples lost on the
  pixels a strip's diagonal splits (a different count each run, 17-48 of 64, more for longer
  programs) were invalid instances writing other instances' registers; with the bit on every
  instruction none were lost in nine runs [dk: android-sample-id, 2026-12-03].
- **A 4x render stored by plain emits** (the 1x end of tile: one LINEAR emit a 16x16 task,
  TILERELATIVE, sizes and clip in samples) **stores a quarter of each pixel tile**: a 32x32
  texel block at the pixel tile's place counted in samples x 1 (tile (1, 0) at texel 32, not
  64), holding 16x16 pixels, each a 2x2 block of one value; the other three quarters land on it
  or nowhere, and the texels past 64 x 64 of a 128 x 128 target stay as they were
  [dk: android-msdump]. In that store each 16x16 task's emit (PIPENUMBER 0-3 by its 16-texel
  block, as at 1x) writes 16x16 texels at its 16x16 place: texel (2a, 2b), b < 4, is
  o(4m + 2) with m = a0 | a1 << 1 | b0 << 2 | a2 << 3 | b1 << 4 (bits of a and b); the other
  texels come from no o register the end of tile wrote, and o0-o1, o3-o5 and o7 reach none. The
  o registers of a 4x task so hold four words a pixel and the 1x emit takes one in four
  [dk: android-eotprobe]. How the PBE stores all of a 4x tile unresolved is open (libgxm allows
  a 4x surface without downscale, so its end of tile does).

## Macrotiles, cores and order

- **Each core shades whole tiles.** On a 2x2-tile target tile (x, y) goes to core
  (x & 1) | (y & 1) << 1, which the 3D writes back into the region header's RENDERCORE
  [dk: first-render]. Over larger targets the macrotile grid matters: a 240x400 target in a
  2x2 grid split 2.91M / 2.05M / 2.20M / 2.26M cycles over the cores (81% balanced), in a 4x4 grid
  95% balanced, 8.4% faster [dk: usse-rate].
- **Over a 4x4 grid the cores take the tiles as they come.** RENDERCORE read back after the
  same pass, frame after frame (512x256, 128 tiles, 17,000 triangle pieces), named a different
  core for most tiles each time, 28 to 36 tiles a core; only the first macrotile column's
  tiles read core = tile column in every render [open: why]. Every core's 3D cycle count
  runs to the pass's end, so a core's share of the shading (18-31% by its USSE counter) is
  what the tiles it took held, not a split to tune [dk: pipe-use].
- **Without synchronisation the hardware starts a macrotile before the previous one is stored**: a
  macrotile sampling the last tile row of the one before read stale memory in 1860 pixels
  [dk: mtsync].
- **Macrotile sync**: Sony renders a MACROTILE_SYNC target as one 3D kick per macrotile, in
  macrotile order: MASTER_ISP_RGN (0x451C) one macrotile's headers (0xC0), the region bases
  advanced by 0xC0 a macrotile, DPM_3D_DEALLOCATE 2 on every kick but the last (3). Between kicks
  it clears the end-of-render events, gates the clocks, writes the next bases, pulses the ISP2
  reset, forces the clocks on, and kicks; no SLC request, no cache invalidate. A later macrotile
  then reads an earlier one's stores exactly [fw trace: mtsync; dk: mtsync].
  A driver that kicks the macrotiles itself can change anything between them, the depth load base
  among them.

## Visibility counters

- **The Vita's ISP words take the visibility test in the DDK's VISTEST_IN_MEMORY layout**
  (SGX544's): word A bit 14 VISTEST, bits 13:12 the counter index's high bits, bit 18 VISBOOL;
  word B bits 11:0 its low bits. libgxm's sceGxmSetFront/BackVisibilityTestIndex, Op and Enable
  write exactly these [fw: libgxm]. In that layout word B's depth bias is at 25:16 (factor at
  21, units at 16) and UPASSCTL at 15:12 [hdr; not tried].
- **Each core counts the samples that pass at its ISP_VISREGBASE (0x04C0 in its bank) + 4 ×
  index**; the counts carry from one render to the next (a query's passing draw in the first
  of two renders, or in the second, both read as visible) [dk: android-occlusion].
- **A draw whose program can discard loses one tile's count, under libgxm too.** A full-target
  quad through a program with a kill that never fires counted 64512 of 65536 samples at 256x256
  (one 32x32 tile short, on a different core in each render; VISBOOL still 1 on every core) and
  0 at 16x16, a single tile; the same quad through a program without a kill counted every
  sample [dk: visq-live]. libgxm's earlier left-half-killed count, 31744, is the same 32768 less
  one tile.

## The 3D kick and its end

The registers of a 3D are listed in [first-triangle.md](first-triangle.md); Sony's set
includes per-core ISP_VISREGBASE, the region bases (core 0 at 0x0408, cores 1-3 at
0x4510-0x4518), MASTER_ISP_RGN, ISP_OGL_MODE 1, the multisample controls, ISP_TAGCTRL, the pixel
event program (EVENT_PIXEL_PDS_EXEC/DATA/INFO, 0x0A5C-0x0A64), and ISP_START_RENDER (0x0428) = 1
[fw trace: ta-overlap].

- **PIXELBE_END_RENDER** (EVENT_STATUS bit 18) latches when the render is done, with
  DPM_3D_MEM_FREE when it deallocates. Wait also for every core's pixel clocks (CLKGATESTATUS
  mask 0x186): a render whose end was taken from core 0 while cores 2 and 3 still shaded ran the
  next job over them [dk: linux-sgx].
- **Sony's end**: clear 0x0134 = 1, then 0x40000; clocks back to automatic; flush the pixel data
  master's SLC lines [fw trace: ta-overlap].
- **Hung renders leave cores short of the end in pairs**: cores 0 and 1, or 2 and 3, without
  PIXELBE_END_RENDER [dk: scaleaa-hang].
- The ISP's checksums (ISP_FPU, PRECALC, EDGE, TAGWRITE at 0x0910-0x091C) move while it works:
  Sony's watchdog reads them ([microkernel.md](microkernel.md)).
