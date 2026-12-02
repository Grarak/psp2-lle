# Texture control words, layouts and formats

Measured by writing texture control words by hand, sampling each texture over an F32 target and
reading every sample back, through three queries (half4, float4 and the raw words), over about
38 survey runs [dk: hwtex, hwtex-cube-mips]; and by testing libgxm's limits one
field at a time [dk: usse (the libgxm claims group)]. What the sampling then does
(precision, filtering) is in [tsp.md](tsp.md).

## The control words

A texture is four 32-bit words, DOUTT0-3 (libgxm's `SceGxmTexture`) [sdk: GPU User's Guide,
"Texture Control Word Encoding"; hdr].

| Field | Bits | Measured |
|---|---|---|
| TEXTYPE | w1 31:29 | seven types (below); type 1 samples as type 0; no volume type |
| format | w0 bit 31 (extension) << 7 \| w1 28:24 | the codes below |
| USIZE, VSIZE | w1 19:16 and 3:0 (log2) for swizzled types; width − 1 and height − 1 in w1 23:12 and 10:0 for the others | log2 13-15 sample the first texels: sides beyond 4096 wrap every 4096 |
| MIPMAPCLAMP | w0 20:17 | the highest level sampled; 15 turns mipmapping off (libgxm writes 15 for one level); 13, 14 and values past the chain's 1x1 level read as the last real level |
| DADJUST | w0 26:21 | LOD bias in eighths, zero at 31 |
| LODMIN | w2 1:0 (high) and w3 27:26 (low) | the lowest level sampled, 0-15 |
| UADDRMODE, VADDRMODE | w0 8:6, 5:3 | 0 REPEAT, 1 MIRROR, 2 CLAMP, 3 MIRROR_CLAMP; the border modes below |
| MAGFILTER, MINFILTER, MIPFILTER | w0 12, 10, 9 | one-bit linear flags |
| SADDRMODE | w0 2:0 | values 1-7 changed nothing on a 2D texture |
| ANISOCTL | w0 16:14 | values 1-7 changed nothing: no anisotropic filtering |
| texture address | w2 31:2 | the address >> 2 |
| stride (LINEAR_STRIDED) | w0 26:17, 11:9, 2:1 | (bytes / 4) − 1, split over STRIDEHI, STRIDELO, STRIDEEX |
| NORM | w3 31 | off: fixed-point channels as integers ([tsp.md](tsp.md)) |
| swizzle | w3 30:28 | below |
| PALETTEADDR | w3 25:0 | the palette address >> 6 |
| gamma | w0 28:27 | below |

[dk: hwtex]

**Fields that share bits are real limits** [sdk: GPU User's Guide]: LINEAR_STRIDED keeps its
stride where the other types keep DADJUST, MIPMAPCLAMP, MINFILTER and MIPFILTER, so a strided
texture has one level, no LOD bias and minifies with MAGFILTER; non-swizzled sizes are 12 bits
(4096); swizzled sizes above 12 wrap at 4096 [dk: usse].

**libgxm checks every field it writes, and only when written**: its release build does not check
textures again at bind time, so control words written directly reach the hardware
[fw: libgxm; sdk: libgxm Overview]. vitaGL writes them this way.

## Layouts

| Layout | Texel order |
|---|---|
| SWIZZLED | **Morton order with y in the low bit**: texel (1, 0) is index 2, (0, 1) index 1. Not square: Morton over the smaller side, the larger side's remaining bits above |
| SWIZZLED_ARBITRARY | the same over the next power of two |
| TILED | 32x32 tiles, row-major inside a tile and between tiles (a 40x36 texture's texel (39, 0) is index 1031) |
| LINEAR | rows of the width rounded up to 8 texels |
| LINEAR_STRIDED | rows at the stride |
| CUBE | six SWIZZLED square faces back to back, +X, −X, +Y, −Y, +Z, −Z |
| CUBE_ARBITRARY | six SWIZZLED_ARBITRARY faces, each its sides' powers of two squared |

[dk: hwtex]

- **Mip levels follow each other with no gap**, level 0 first: SWIZZLED level L is w_L × h_L
  texels (a 32x32 U8888 chain's levels at words 0, 1024, 1280, 1344, 1360, 1364).
- **A mipmapped LINEAR level takes its power-of-two size**: level L is placed after the levels
  before it at (pot(h) >> L) rows of max(pot(w) >> L, 8) texels, while its own rows are its width
  rounded up to 8 texels. A 123x107x7 U8888 array of seven levels read level 2 at 81920 bytes
  from a layer's start (128 x 128 + 64 x 64 texels); placed at its own sizes the read landed in
  the next layer's level 0, and past the last layer the GPU stopped with an MMU fault
  [dk: android-npot-mips]. A single level is unpadded.
- **A mipmapped cube face is its whole chain to 1x1 whatever the clamp**, in a slot rounded up to
  2 KiB (U8888 faces 2048, 6144 and 22528 bytes apart at 16, 32 and 64 texels); without mipmaps
  the faces touch [dk: hwtex-cube-mips].
- **Up to 8 texels a side a mipmapped cube's faces touch too**, each its chain's bytes after the
  one before: U4U4U4U4 faces 170 bytes apart at 8 texels (levels 0 and 1 of every face compared)
  and 42 at 4, U8 faces 21 apart at 4 (level 0 of every face). The 8-texel cube laid out in 2 KiB
  slots read zeros for the second face [dk: android-cubes]. The PowerVR driver has the same
  rule: slots above 8 texels for uncompressed texels, above 16 for PVRTC (sgxdefs.h
  `EURASIA_TAG_CUBEMAP_NO_ALIGN_SIZE`). PVRT cubes follow it: faces touching at 8 and 16
  texels, 2 KiB slots at 32, 2bpp and 4bpp, each face its chain of PVRT levels (below)
  [dk: gap3 gltest pvrtc]; 4-byte texels at 8 and under were not run here. Such faces of 1-
  and 2-byte texels do not start on words.
- **ETC1 and U8 cubes place their faces the same way**: an ETC1 face its blocks in SWIZZLED order.
  Without mipmaps the faces touch (16 to 512 texels a side); with them, 2 KiB slots (64 and 128 a
  side). Checked by drawing every face of random cubes against copies of the same cubes as U8888
  [dk: compressed-cubes].
- **A cube face's texel** is (s · w, t · h) with OpenGL's s = (sc / |ma| + 1) / 2 and t alike, sc
  and tc being +X (−z, −y), −X (z, −y), +Y (x, z), −Y (x, −z), +Z (x, −y), −Z (−x, −y): all 24
  samples. A plain 2D read of a cube samples the direction (u, v, 1). A program reads a cube with
  three coordinates (CDIM 2) [dk: hwtex].
- **Each axis spans its size rounded up to a power of two, P**: texels from the size up to P read
  the last column or row, and REPEAT and MIRROR wrap over P, not the size.
- **LINEAR wraps at the size itself**: 5x3, 6x4, 4x3 and 7x8 textures drawn point-sampled over
  coordinates −1 to 2 with REPEAT and with MIRROR came back texel for texel [dk: android-npotwrap].
- **The bilinear footprint does not wrap there**: a linearly filtered LINEAR texture of a size
  that is no power of two blends the wrong texels along each seam of REPEAT and MIRROR (dEQP
  texture.wrap.*_linear_npot: a line of wrong pixels along every seam, nothing else); four point
  reads at wrapped indices, mixed in the program, are exact [dk: texl1, es3ui].
- **A linear filter at a texel's centre is not exactly that texel**: reading the centres of a
  6x5 RGBA8 texture of random texels through a LINEAR sampler came back up to 7 of 255 off (a
  few percent of a neighbour); the same reads with the filter fields cleared were exact
  [dk: texl1, es3ui].
- **Half floats filter linearly**: R16F, RG16F and RGBA16F read halfway between two texels
  give their mean [dk: texl1 f16filter].
- **LOD replace truncates the LOD**: a NEAREST_MIPMAP_NEAREST read at LOD 1.75 took level 1
  (OpenGL's rule takes level 2); passing ceil(lod + 0.5) − 1 is exact [dk: texl1, es3ui gradoff].
  LOD replace works on CUBE textures and on arrays' computed state [dk: texl1 cubelod, arraylod].
- **CUBE_ARBITRARY is no cube to an SMP of three coordinates**: words of libgxm's form
  (type 7, width − 1 and height − 1) over a 16x16 cube read every direction (x, y, z) as the
  2D direction (x, y, 1): face +Z's slot, s = (x + 1)/2, t = (1 − y)/2, z and any third
  coordinate ignored; claiming 12 texels a side spans 12 [dk: cprobe, es3ui cubeprobe2].
- **No seamless cube filtering**: a linear read across a face edge clamps to the face
  (dEQP texture.filtering.cube.*), and neither the DDK nor libgxm has a setting for it.
- **None of these is a layout of x-first 8x8 tiles** (x in the low bit of their Morton order).
  Read as a SWIZZLED texture 8 texels wide, though, a texture of such tiles is its tiles
  stacked, each one transposed: a copy to a readable layout is a draw of plain quads with
  transposed, point-sampled coordinates. Copies made this way matched a CPU decode of the tiles
  in 6400 of 6400 checks [dk: etc1a4-split].

### Address modes beyond libgxm's

Each tested by drawing a texture whose texels name themselves [dk: usse]:

| libgxm's limit | On the hardware |
|---|---|
| MIRROR only on SWIZZLED | LINEAR (4x4, 6x5), SWIZZLED_ARBITRARY and TILED mirror exactly |
| only CLAMP on LINEAR_STRIDED | MIRROR_CLAMP is exact; REPEAT and MIRROR work over the next power of two and clamp past the size |
| TILED needs 32 texels | a 16x16 TILED texture samples every texel |
| block formats only swizzled or cube | LINEAR block textures read in a layout of their own (below) |
| 16-bit indices below 64000 | indices up to 65535 draw |

Real hardware limits found the same way: U8U8U8 on LINEAR_STRIDED reads only row 0 right; a
64-bit strided format needs an 8-byte stride (36 bytes broke rows 1 and 3).

### Border modes

With the `*_BORDER` address modes a texture's memory starts with a border block and the image
follows [dk: hwtex]:
1. **Corners**: 52 texels, four corners (top left, top right, bottom left, bottom right) for each
   side 1, 2, 4 ... 4096; side s uses texels 4·log2(s) to 4·log2(s) + 3.
2. **Edges**: for each side 1, 2, 4 ... up to the texture's, 4s texels: bottom, left, right, top.
3. **The image** at texel 52 + 4·(2s − 1): 56 for 1x1, 176 for 16x16, 304 for 32x32.

- Offsets count texels of the texture's format; a non-square texture uses its larger side.
- CLAMP_FULL_BORDER reads the near border below 0 and the far border from P on; CLAMP_IGNORE_BORDER
  clamps to the image; CLAMP_HALF_BORDER is OpenGL's CLAMP (bilinear reads half the edge and half
  the border); REPEAT_IGNORE_BORDER repeats over P.
- Top and bottom edges step a texel per texel; left and right step a texel per row on the
  SWIZZLED types and the row stride on the others.
- **A border is per texel**: one border colour is the block filled with it.

## Formats

A format code is the extension bit << 7 | w1 28:24 [dk: hwtex]. Sony's names are
libgxm's base formats. In the decodes, `unorm5r8[0]` is a 5-bit field at bit 0 widened to 8 bits
by repeating its top bits, then normalised; the half4 query unless noted.

| Code | Format | Decode |
|---|---|---|
| 0x00, 0x01 | U8, S8 | unorm8 / snorm8 |
| 0x02 | U4U4U4U4 | unorm4 at 0, 4, 8, 12 |
| 0x03 | U8U3U3U2 | r unorm3r8[5], g unorm3r8[2], b unorm2[0], a unorm8[8] |
| 0x04 | U1U5U5U5 | unorm5r8 at 0, 5, 10; a bit 15 |
| 0x05 | U5U6U5 | r5[0], g6[5], b5[11], a 1 |
| 0x06 | S5S5U6 | snorm5r8[0], snorm5r8[5], unorm6r8[10]; a signed field widens as v << 3 \| (v & 15) >> 1 |
| 0x07, 0x08 | U8U8, S8S8 | |
| 0x09, 0x0A, 0x0B | U16, S16, F16 | float4 for U16 and S16; U16 read raw holds the texel in the word's low half: through the F16 pack's raw store it copies exactly [dk: byte-copies] |
| 0x0C, 0x0D | U8U8U8U8, S8S8S8S8 | |
| 0x0E | U2U10U10U10 | unorm10 at 0, 10, 20; unorm2 at 30 |
| 0x0F-0x11 | U16U16, S16S16, F16F16 | |
| 0x12 | F32 | |
| 0x13 | F32M | \|f32\|: the sign bit masked |
| 0x14 | X8S8S8U8 | r unorm8[0], g, b snorm8[8], [16], a 1 |
| 0x15 | X8U24 | float4 r = v / 2^24 |
| 0x16 | reserved | decodes like X8U24, raw returns all 32 bits |
| 0x17, 0x18 | U32, S32 | raw only |
| 0x19 | SE5M9M9M9 | rgb9e5 |
| 0x1A | F11F11F10 | |
| 0x1B | F16 × 4 | |
| 0x1C, 0x1D | U16 × 4, S16 × 4 | float4 |
| 0x1E | F32F32 | |
| 0x1F | U32U32 | raw only |
| 0x80-0x83 | PVRT 2bpp, 4bpp, PVRT-II 2bpp, 4bpp | below |
| 0x84 | ETC1 | below |
| 0x85-0x8B | BC1, BC2, BC3, BC4, signed BC4, BC5, signed BC5 | below |
| 0x90, 0x91, 0x92 | YUV420 two-plane, three-plane, YUV422 | below |
| 0x94, 0x95 | P4, P8 | palettes |
| 0x98, 0x99 | U8U8U8, S8S8S8 | a 1 |
| 0x9A | U2F10F10F10 | uf10 × 3, unorm2 alpha |

### Swizzles (w3 30:28)

Every uncompressed format under all eight swizzles, by its channel count [dk: hwtex]:
- **One channel**: R, 000R, 111R, RRRR, 0RRR, 1RRR, R000, R111, naming lanes from alpha to red.
- **Two channels**: GR, 00GR, GRRR, RGGG, GRGR, RG; 6 and 7 read as GR.
- **Three channels**: bit 0 mirrors the fields over the bits they span (on U5U6U5, U8U8U8 and
  SE5M9M9M9 a red-blue swap; on mixed formats each lane keeps its kind and width); bits 1 and 2
  are ignored.
- **Four channels**: bit 0 swaps red and blue, bit 2 makes alpha one, bit 1 mirrors the fields
  over the whole texel (on equal-width fields a lane reversal).
- U8U3U3U2 ignores the swizzle. Decoded block formats read as U8 × 4 where only bit 2 (alpha one)
  acts, BC4 as U8, BC5 as U8U8.

### Compressed and YUV formats

Every sample of the survey fits these rules [dk: hwtex]:
- **Block order**: SWIZZLED Morton over the block grid, y in the low bit, each block's bytes
  in their own order, for 8- and 16-byte blocks alike: every BC1-BC5 texel of 64x64 textures,
  the edge modes among them, matched a CPU decode by the rules below [dk: gap2 gltest bc].
  **LINEAR**: texel i = y · stride + x (stride the width rounded up to 8) is texel i % 16 of
  block i / 16, row by row inside the block, for 8- and 16-byte blocks alike.
- **BC1-BC5**: endpoints 565 bit-replicated; with c0 > c1 colours 2 and 3 are (2a + b + 1) / 3
  and (a + 2b + 1) / 3, otherwise (a + b + 1) / 2 and black with alpha 0 (BC2 and BC3 follow the
  same rule and keep the alpha block's value); alpha blocks (n·a0 + (d − n)·a1 + d / 2) / d with
  d = 7 or 5; signed BC4/BC5 read −128 as −127.
- **ETC1**: each half of the 8-byte block is a little-endian word, the colour word first: the
  reverse of the KTX byte order. It decodes under a plain `sceGxmInitialize` too, without the
  extended-format flag [dk: usse]. A 4-bit-alpha ETC1 has no format; it goes as
  compressed colour plus an A8 texture [dk: etc1a4-split].
- **PVRT** follows Sony's GPU User's Guide (Appendix B) apart from mode 2: each texel takes its own
  word's base colours, not the north-west word's (the guide's rule missed up to 768 of 1024
  samples). An 8x8 2bpp texture is one word that wraps onto itself; PVRT-II's mode 1 index 2 is
  transparent black; 2bpp PVRT-II has no palette; only ABGR and 1BGR swizzles exist. LINEAR PVRT,
  which Sony does not list, decodes every texel as if it were a block from 8-byte words in rows of
  the width.
- **A SWIZZLED PVRT level is its blocks in Morton order, y in the low bit** (PVRTC1's own order),
  **and goes down to one block**: 4x4 texels at 4bpp, 8x4 at 2bpp. The next level starts after
  that one block, where OpenGL's IMG_texture_compression_pvrtc pads every level to 2x2 blocks:
  a level one block high or wide is its blocks in a row, without the padding. These are the
  PowerVR driver's level sizes (`GetCompressedMipMapOffset`; its upload drops the padding).
  With the padded sizes, levels past 4x4 (8x4) and every one-block-high or -wide level read
  wrong. A model of the unit's reads (this order, these sizes, the cube rule above) predicted
  14 textures' counts of right texels exactly. Laid out so, every texel of every level was
  right: 2bpp and 4bpp, square, 4:1 and 64:1 either way, cubes of 8 to 32 [dk: gap3 gltest
  pvrtc].
- **YUV**: limited range in 9-bit fixed point, each channel clamp((596 (Y − 16) + u (U − 128) +
  v (V − 128) + k) >> 9, 0, 255), alpha 1:

  | | R: u, v | G: u, v | B: u, v | k |
  |---|---|---|---|---|
  | CSC0 (BT.601) | 0, 817 | −201, −416 | 1033, 0 | −64 |
  | CSC1 (BT.709) | 0, 918 | −109, −273 | 1082, 0 | +64 |

  The swizzle chooses the order and the conversion: for 4:2:0 bit 0 swaps U and V and bit 1
  selects CSC1; for 4:2:2 bits 1:0 choose V Y0 U Y1, U Y0 V Y1, Y0 V Y1 U or Y0 U Y1 V and bit 2
  selects CSC1. LINEAR planes are rows of the width rounded up to 8, one after another (two-plane
  chroma V first). SWIZZLED YUV, which Sony does not allow, decodes by rules of its own (4:2:2
  reads V, Y, U at bytes 4·t(x, y) + 0, 1, 2; 4:2:0's chroma lands inside the luma bytes).
- **Palettes**: P4 and P8 look up PALETTEADDR << 6, one U8888 word an index, in main memory or
  CDRAM [dk: hwtex]. **P4 takes a byte's low nibble first**: 4-bit alpha read as P4 through a palette of (17n) << 24 matched the source nibbles in every
  dump [dk: etc1a4-split].

### Gamma (w0 28:27)

Mode 1 (R) and 3 (GR) convert sRGB to linear; mode 2 changes nothing [dk: hwtex]:

| Formats | Modes 1 and 3 |
|---|---|
| U8888, U888, U4444, U1555, U565, U8332, PVRT, PVRT-II, ETC1, BC1-3 | sRGB to linear on R, G, B; alpha linear |
| U8, BC4 | R |
| U8U8, BC5 | mode 1 R, mode 3 R and G |
| the signed formats and YUV | the lanes change, by no curve of the channel |
| channels wider than 8 bits | the texel's bytes decoded as U8 channels and converted |

**Gamma 1 or 3 page-faults the GPU** on the five 64-bit formats (0x1B-0x1F) and on the 32-bit
formats with 9- to 11-bit fields (0x0E, 0x19, 0x1A, 0x9A): a USSE data access while the PBE is
active, at an address that depends only on the format (0x32062000, 0x3C002000, 0x34342000, ...),
which looks like F16 sample values. libgxm allows gamma exactly on the formats the hardware
converts correctly [fw: libgxm `sceGxmTextureSetGammaMode`].

## Reads that fault the GPU

- gamma 1 or 3 on 0x0E, 0x19-0x1F and 0x9A (above);
- **every reserved format code but 0x16**: 0x8C-0x8F, 0x96, 0x97 and 0x9B-0x9F read texture
  address 0 ("Non-Dependent Texture" at 0x0); 0x93 faults in a USSE access at 0x3C000000;
- **a P4 read right after a YUV 4:2:2 LINEAR read in the same render** faults in "Palette Texture
  Color lookup" at an address that is neither the palette nor the texture, and repeats exactly;
  after any other format the same P4 draw reads its palette. Some YUV state outlives the draw
  [inferred].

[dk: hwtex]

libgxm's format table gives each format a level: level 2, never accepted, is exactly the codes the
hardware has no format for; level 1 is ETC1 alone, which `sceGxmVshInitialize`'s flag bit 4
admits [fw: libgxm].

## Not measured

- Mip levels past a chain's 1x1 level; a bordered chain's levels past 0; CUBE_ARBITRARY with
  mipmaps; block formats under border modes.
- Gamma on the signed formats and YUV, decoded.
