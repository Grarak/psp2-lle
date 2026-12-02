# Iterators and texture sampling (TSP)

What feeds a pixel program: the varyings, interpolated across each primitive, and the texels.
The PDS issues both before the program starts ([pds.md](pds.md)); a program can also read
textures itself ([usse-instructions.md](usse-instructions.md)). The texture formats and layouts
are in [textures.md](textures.md).

## The issue words (DOUTI)

One DOUTI issues a USE iterator (a varying into the program's primary attributes), a texture
read, or both [hdr; fw: libgxm's and libpaf's programs]:

| Field | |
|---|---|
| USEISSUE | the varying: TC0-TC9 (0-9), V0 10, V1 11, FOG 12, POSITION 13, ZABS 14, NONE 15 |
| USEDIM, USEFORMAT | 2D or 4D, F32 or F16 |
| USELASTISSUE | the last USE issue; the program's last issue carries it or TEXLASTISSUE ([pds.md](pds.md)) |
| USEPERSPECTIVE (bit 24) | see below |
| TEXISSUE, TEXPROJ, TEXLASTISSUE | the texture read: its coordinate set, RHW (perspective-correct) or T (projected), the last texture issue (the program's last when no iterator follows) |
| flat shading | per-vertex flat modes beside Gouraud |

Words seen: `0x0E40000F` (TC0 to the program, 2D, F32, last; no texture), `0x0E400900` (TC0 to
both the program and a texture read), `0x0ED0A00F` (V0, the colour, four F32 lanes),
`0x2E40000F` (TC0 as F16), `0x0000F900` (a texture read of TC0, RHW, last; no USE issue),
`0x0E40D00F` (the pixel position, 2D) [fw: libgxm, libpaf; dk: draws-2,
draws-4]. The `movs` carrying a DOUTI gives the words it fills, one less than the
count: TAGSIZE (`movs` bits 7:6) for a texel, ITRSIZE (5:4) for an iterator [hdr; fw].

- **The issues fill the primary attributes in issue order; within one DOUTI the iterator comes
  before its texel** [dk: raw64-pds; fw: libpaf].
- **A texture-only DOUTI can come before every iterator**: a pixel PDS program whose first DOUTI
  is a texture read (no USE issue), its varyings after it, drew games' frames as before
  [dk: fragment-conversions].
- **Texture 0 is the issued one.** A DOUTI issues one texture read for the program; every other
  texture the program reads is a dependent read whose control words it takes from SA
  [fw: libpaf].

## Iterators

### Precision

[dk: draws-3]

The iterator does not deliver full F32. Every value has its low 8 mantissa bits zero: a 16-bit
significand. Values are set up as a plane **per 32-pixel tile, relative to the tile's corner**:
- R = 1/det, truncated to 24 significant bits;
- the slopes, rounded to nearest at 16 bits;
- the corner value, Cramer's rule times R, rounded to nearest at 25 bits;
- the pixel's value C + A·(x − tx) + B·(y − ty) at the pixel centre, truncated to 16 bits.

That model gives 99.0% of the DevKit's words over 24 layouts; most of the rest lie exactly on a
16-bit boundary, where the DevKit returns them exactly. A layout whose width × height is a power
of two gives the plane value truncated to 16 bits exactly. The error is constant across a tile
and changes at tile edges. A pack to U8 of an iterated 511/512 gives 0xFE, of the same value in a
register 0xFF ([usse-instructions.md](usse-instructions.md)).

### What an iterator delivers

- **Colours keep their bytes**: the TA packs a vertex's base colour to ARGB8888 (rounded to
  nearest), and the colour iterated as four F32 lanes and packed back gave every byte of every
  pixel in 600 frames [dk: draws-2].
- **A colour issue without its float bit delivers those bytes**: V0 issued four-dimensional
  with bit 20 clear writes one register, the colour's four bytes in the order a pack of the
  four F32 lanes gives. Frames whose programs read that register in place of the pack came out
  identical in every pixel [dk: mask-margin, fragment-conversions].
- **The pixel position (USEISSUE 13)**: x and y at the pixel centre (from the top left, + 0.5),
  z the depth, and **in the fourth lane 1/w** (1.0 at w = 1, 0.5 with every clip coordinate
  doubled) [dk: usse]. With WBUFFEN the depth lane is the TA's W depth
  ([ta.md](ta.md)).
- **Perspective.** USEPERSPECTIVE (bit 24) is named for perspective-correct iteration [hdr];
  libgxm's issues leave it clear on every varying, and psp2cgc's varyings are perspective-correct
  [sdk: psp2cgc]. What the bit changes was not measured [open].
- **No flat varyings in practice.** The issue's flat-shading modes are never used by Sony's
  compiler, which has no flat varyings at all ([usse-instructions.md](usse-instructions.md)); a
  flat value must be the same at all three vertices [sdk: psp2cgc].
- **A texture coordinate set ignores the flat-shading field**: with FLATSHADE vertex 2 in its
  issue word it came back interpolated (a list triangle's three different words gave their
  barycentric mix at the centre). Colours follow the MTE's shade model, texture coordinates are
  always Gouraud [b: the DDK's GLES1]. Inside the viewport no setting made a set flat: the
  issue's flat field 0-3, the VDM index list's flat field (word 2 bits 26:25) 0-2 and the MTE
  shade model (control bits 18:17) 1-3, each with the set marked a colour (COORDISCOL), all gave
  the barycentric mix [dk: android-flat, flatwhich]. The shade model only moves what the
  clipper's new vertices carry: a triangle reaching past the clip edges read vertex 0's word
  exactly with shade model 1, mixes with 2 and 3 [dk: flatwhich].
- **An iterated word keeps 16 significant bits, truncated toward zero**: a float whose three
  vertices differed only in the last bits came back with its low 8 mantissa bits cleared
  (15 stored bits and the implicit one), and an integer's bits read as a NaN came back as the
  canonical NaN 0x7FFFFF00 [dk: android-flat]. Integers sent as floats show the truncation, after
  an error just short of the value: at all three vertices alike, 65535 and 65281 came back one
  lower and -19661 one higher, toward zero, while 13107 and 32704 came back exact; signed
  16-bit values moved a quarter away from zero before rounding all came back exact
  [dk: flatwhich, yv12a]. **A whole number iterated alike at all three vertices is not
  safe to truncate**: an array layer sent as 8.0 at each vertex and converted toward zero
  read layer 7 in every pixel [dk: android-copy-layer]. It depends on the triangles: 1.0 to 4.0 alike at
  every vertex of a 4x4 grid of quads in a 128x112 viewport (32 triangles of 32x28 pixels)
  converted one lower in every pixel, at any viewport offset, while the same values over a
  two-triangle 16x16 strip converted exactly; raising the value by 2^-14 of itself before the
  conversion gave the right integer in every pixel [dk: android-lod-varying].
- **A coordinate's last thousandths are not resolved**: over a 64x64 quad whose value runs from
  1.50001 at one corner through 1.5 at the other two to 1.49999 (dEQP's layer-rounding quad),
  floor(value + 0.5) in the program came out 1 over the whole triangle above the diagonal
  (its corners 1.5 and 1.50001 kept to 16 bits), and as a 2D array read's layer it changed
  up to 7 pixels off the diagonal, against an exact boundary on it [dk: gap7 lrnd].

## Texture reads

### Issued and dependent reads

- **A read issued by the PDS costs nothing beyond the draw's own rate**: an opaque 960x544
  rectangle whose program is one issued read ran within 0.08 ns a pixel of a plain colour, for
  LINEAR, SWIZZLED and TILED, U8888 and A8, 16x64 to 256x256, stretched or 1:1, bilinear,
  blended, and with 0-64 temporaries declared [dk: texperf]. Three issued reads cost no
  more than one in a small pass [dk: texperf-scenes]. Those reads were converted to F16; **an
  F32 conversion (four words) costs over three times an F16 or unconverted one**, in a pass
  fast enough to show it ([performance.md](performance.md)) [dk: android-texcost].
- **An issued read needs TEXTUREDEPENDENCY** in DOUTU ([pds.md](pds.md)).
- **A dependent read** (SMP in the program) returns after a `wdf`, and its latency is hidden only
  by other tasks in flight ([usse.md](usse.md)).
- **An issued read and a program's own read of the same texel give the same pixels**: a shadow map
  read either way gave identical results [dk: shadow-reads].
- **LINEAR reads of 16- and 24-bit colour formats**: U5U6U5 (swizzle 1), U1U5U5U5 and U4U4U4U4
  (swizzle 2) and U8U8U8 (the 24-bit code, swizzle 1) read LINEAR rows a multiple of 8 texels
  apart give back what the PBE stored in the matching pack, converted to half4 and stored again
  [dk: linear-stores].

### Results by query

What a read returns depends on the conversion the reading instruction or DOUTT asks for (FCONV:
none, F16 or F32) [dk: hwtex]:
- **half4 (F16)** is exact for fixed-point channels of 8 bits or fewer, 10-bit channels, F16,
  rgb9e5 and the small floats; for 16- and 32-bit channels it returns one byte.
- **float4 (F32)** is exact for 16-bit channels and F32; U32, S32 and U32U32 read 0; 10- and 2-bit
  channels come back at F16 precision.
- **raw (no conversion)** returns the texel's bits for byte-aligned single-field formats,
  sub-byte formats widened to U8 × 4, and U2U10U10U10 as its F16 bits. A format whose raw result
  is one word leaves the second word stale.
- **A raw read of U8U8U8U8 (swizzle 0) gives the bytes an F16 read packed to U8 gives,
  bilinear filtering included**, and so does a raw read of ETC1: every picture of two games'
  frames was the same either way. The raw ETC1 read costs more: a scene pass of mostly ETC1
  textures took 9.17 ms with its ETC1 texels read raw, 8.86 ms with them read as F16 (the U8888
  ones raw in both) [dk: fragment-conversions].
- **Lanes a format lacks** are undefined in every query.
- **NORM** (control word 3 bit 31) off returns fixed-point channels as integers (U8888 bytes 0,
  1, 2, 3; S8 −128..127; U5U6U5 green widened to 8 bits first), and constant-one alpha as 255. That
  is the texel half of an integer fetch; the coordinate stays a float (a point sample at
  (i + 0.5) / size).
- **An F32 read with NORM off gives those integers exactly as floats** for the 8- and 16-bit
  formats (U8, S8, U8U8, U8U8U8U8, S8S8S8S8, U16, U16U16, S16S16, U16 × 4), and **a raw read of
  U32, S32 and U32U32 gives their words**: integer textures of every ES 3.0 width
  [dk: android-texfmt].

### 64-bit reads

U32U32 read raw (two words), two U8888 textures read raw into one 64-bit pixel, and F16x4 through
the F16 conversion (every half unchanged, NaN, infinity, denormal and zero patterns included) are
exact [dk: raw64-pds].

## Filtering

- **Bilinear weights are 6 bits, truncated**: the fraction of the texel coordinate is cut to
  1/64 in both directions, for U8888 and F16x4 alike (all 131,072 bytes of a sweep inside one
  texel) [dk: filter-weights].
- **An unconverted read is filtered too**: a raw U8888 word is filtered byte by byte, the
  horizontal pass first, rounded to nearest (halves up) after each pass: all 262,144 bytes of a
  2x magnification [dk: draws-4].
- **F16 filters, F32 does not**: magnified with linear filtering, F16 ramps interpolate, F32
  steps [dk: usse].
- **No anisotropic filtering**: the anisotropy field's values 1-7 changed nothing
  ([textures.md](textures.md)) [dk: hwtex].
- The survey's bilinear samples still differ from exact 6-bit weights by up to 0.6 of a U8 step
  on some draws; the iterated coordinate's precision is the suspect [open].
- Mip blending and trilinear filtering were not measured [open].

## Reads that fault the GPU

Gamma on some formats, the reserved format codes, and a 4-bit palette read right after a YUV
4:2:2 read in the same render take the GPU down ([textures.md](textures.md)).

## The TSP's registers in a 3D

Sony rewrites TSP_CONFIG (0x0800 = 0x10), the texture filter registers (USE_FILTER*) and the
YUV conversion registers (TPU_YUV*) before every render [fw trace: ta-overlap]. A
driver that set them once at start-up drew correctly [dk: linux-sgx]. The texture
cache's invalidate is in [memory.md](memory.md).
