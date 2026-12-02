# USSE instructions: encodings and measured behaviour

The USSE's instructions are 64 bits. Vita3K's tables decode the common forms; Sony's
psp2shaderperf decodes them all but cannot print the firmware-only control operations. This
part lists the encoding rules and behaviours that are easy to get wrong, each measured on the
DevKit or read from Sony's compiled code. `hi` and `lo` are the word's upper and lower 32 bits;
`op1 = hi >> 27`.

Raw microtests below ran as bare USSE words, through a test group of the bare-metal probe
or through the test driver; "Sony's compiler" is psp2cgc's output.

## Reading and writing programs

- **Search firmware for instruction words byte by byte.** (A UTF-8 `grep -P '\x80'` matches the
  character U+0080, not the byte.)
- **psp2shaderperf hides the data-fence words** (`wdf`) and some flag bits: after a texture read,
  GXP word n+1 is listing entry n. Compare raw words [sdk: psp2shaderperf; fw: libpaf].
- To list arbitrary words with psp2shaderperf, put them in a GXP compiled by psp2cgc as its
  primary program (count at 0x3C, offset relative to 0x40 at 0x40, total size at 0x08,
  secondary count 0) [sdk: psp2shaderperf].
- **A PHAS is followed by a NOP**, and a GXP's primary program carries its own PHAS
  (`fa44070000000000`) [fw: libpaf, the shader patcher's output].
- **The shader patcher appends the colour output** to a GXP's program when bound: a move into
  o0/o1 (`3884054183000000`, `o0.xy = pa0.xy` with END), or the blend ([pbe.md](pbe.md))
  [fw: libgxm's patched programs].

## Register numbers

- **Units differ by instruction class.** Vector float operations (VECMAD, VECNONMAD, the
  single-issue VDP/VMAD forms, VECCOMPLEX, float and C10 VMOVC) and texture-read sources count
  their unified-store operands in **register pairs**: field value n is register 2n. VPCK's
  64-bit sources are doubled too, its destination is not. Integer VMOVC, VBW and the scalar
  integer instructions count words. Special-bank numbers are never doubled
  [sdk: psp2shaderperf; fw: Sony's programs].
- Vita3K's tables print doubled destinations undoubled: `18b18181c042d101` lists there as
  `VMAD o1`, Sony's tool as `mad.f32 o2.xy`.
- **The top temporary numbers alias the internal registers.** A doubled 6-bit field reaches i0 at
  60 (word 120); VECCOMPLEX's 8-bit fields at 124 (word 248); an undoubled 7-bit field at 124
  [fw: Sony's programs: `rsq.f32 i2.x, i0.x` is destination 126, source 124].
- **F32 lanes z and w are the next register.** Sony prints words 25 and 26 as `sa24.yz`.
- **An F16 register packs four lanes in two words**: x and y the low and high halves of the
  first, z and w of the second.
- **Constants (FPCONSTANT) are word pairs**: an F32 operand reads x from one and y from the
  other, F16 reads four halves. Entry 0 is 0, entries 2-3 are 1, entry 4 is 2, entry 12 is 0.5;
  34 is F16 (1, 1, 1, 1), `3c003c00 3c003c00` [hdr; fw: Sony's programs].
- **Special numbers with bit 0x40 are the global registers** G0-G15 (0-15), BFCONTROL 16,
  PIPENUMBER 17, OUTPUTBASE 18, SEQUENCENUMBER 19, INSTANCEVALIDMASK 20, TASKID 21,
  SLOTNUMBER 22, QUADRANTX 23, TILEY 24, INSTNRINTASK 40, TILEXY 43, CORENUMBER 45 [hdr; values
  measured in [pbe.md](pbe.md)].
- **BFCONTROL's bit 0** is set in a pixel program for a triangle counter-clockwise in normalised
  device coordinates, whichever way the viewport turns y, unlike the ISP's cull winding, which
  follows the flip [dk: android-face].

## Vector float operations

### Write masks: F32 writes only lanes x and y of a unified-store register

[dk: usse-f32-masks]
- `add.f32` of r4-r7 = 1 2 3 4 and r12-r15 = 10 20 30 40 into r8: mask 0xF wrote r8 and r9 (11, 22)
  and left r10 and r11; masks 0xC, 0x4 and 0x8 wrote nothing, whatever the swizzle.
- **A unified-store second source's z or w lane reads neither word**: `add.f32 r10.xy, r4.zwzw,
  r12.zwzw` gave 3 and 4 (source 1's z and w alone). Source 1's z and w read correctly.
- **To write lanes z and w, write the next pair's x and y**: `add.f32 r10.xy, r4.zwzw, ...`.
- Internal-register destinations take one bit a lane, all four, with one exception: **a
  three-wide dot product writes the lanes its mask names among x, y and z and never w**; a
  four-wide one writes w, and VECCOMPLEX (rsq) writes w [dk: usse-internal-w]. Sony's
  programs put scalar results in lanes x and y only.
- F16 masks name lanes: mask 1 writes the first word's low half, mask 6 the first word's high
  half and the second word's low half [dk: usse].
- A program that broke this rule read whatever other tasks had left in those registers: dots that
  changed every frame in a game's shadows [dk: shadow-reads].

### Constants in a first source's lanes

VECNONMAD's first-source swizzle (12 bits from four fields: `lo` 21:15, `hi` 3:2, `hi` 18, `hi`
22:21) can select the constants 0, 1, 2 and 0.5 in any lane [hdr]. `add.f32 r8.xy` of r4 = 1 2 3
4 with a constant lane, and r12 = 10 20, gave (x, 0) 11 20, (x, 1) 11 21, (x, 2) 11 22, (x, 0.5)
11 20.5 and (0, x) 10 21; `min.f32` of (x, 2) and (10, 20) gave 1 2. A constant lane reads no
register [dk: usse-constants].

### Operations

- **VECNONMAD** OP2: MUL, ADD, FRC, DSX, DSY, MIN, MAX, DP (codes 0-7) [hdr; fw: Sony's programs].
  **FRC takes two sources**: source 1 − floor(source 2); the compiler passes x twice.
- **The F16 form** is the F32 word with opcode 0b00010: MUL, ADD, MIN and MAX of (1, 2, 3, 0.5) and
  (2, 2, 2, 2) gave the F16 results in all four lanes [dk: usse].
- **The F16 DP is a four-lane dot**: (1, 2, 3, 0.5) . (2, 2, 2, 2) gave 13; mask x wrote lane x
  alone, mask xyzw the dot into every lane [dk: usse-f16].
- **VMAD2's data format bit (`hi` bit 26) makes it F16 over four lanes**: (1, 2, 3, 0.5) x (2, 2,
  2, 2) + (0.5, 1, 1.5, 2) gave 2.5 5 7.5 3 with mask 0xf, the first word alone with mask 0x3
  [dk: usse-f16].
- **VECCOMPLEX's types (`hi` 22:21 destination, 8:7 source; 1 is F16)**: RSQ of F16 4, 0.25 and
  16 (the source component picks the half) gave F32 0.5, 2 and 0.25; with an F16 destination it
  wrote 0x3800 into the register's low half alone, from an F16 or an F32 source
  [dk: usse-f16].
- **VECCOMPLEX** OP2: RCP, RSQ, LOG, EXP (0-3). **EXP and LOG are base 2**, in VECCOMPLEX and as
  the dual-issue FEXP and FLOG [hdr].
- **An F32 VPCK with identity selection is a move** (`40c00dbcaf998002`, `mov.f32 i0.xyzw,
  pa0.xyzw`) [fw: Sony's programs].
- Each VECMAD source has its own 8-entry swizzle table; the single-issue vec3 tables contain
  constants (XY0, X10, 000, 111, HALF, 222, X00) [hdr; fw].
- **A VMOVC swizzle applies to the moved sources only**; the tested source 0 keeps the identity:
  each lane tests the same lane of source 0 and takes the swizzled lane of source 1 or 2
  [fw: Sony's programs].
- **A repeat count** (VMOVC RCNT, `hi` 13:12, plus one) repeats a move over the next registers,
  destination and source each advancing one register [fw: Sony's programs].
- **Full-mask instructions read unwritten internal lanes** in Sony's code, where the next
  instruction overwrites the lane: treat such lanes as undefined, not as an error.
- `or.u32 dest, src, 0x0` (VBW) is the compiler's word copy between banks; it moves bits, so a
  copy of an F16 pair is exact [fw: Sony's programs; dk: frame-costs].
- **VTST with ALU select 0 and op 13 tests the product** src1 × src2 per channel, op 14 the
  difference, with the same sign and zero tests [dk: frame-costs].

### Dual-issue words

A DVEC3 or DVEC4 word holds two operations: one writes an internal register (GPIDNUM, mask
WMSK), the other the unified store; with `hi` bit 10 set the first operation writes the unified
store [hdr].
- **Both operations read their sources before either writes.** Sony's lighting programs compute
  correctly only that way (a `dot` feeding an `rsq` paired with an add that overwrites the dot's
  register; a `log` feeding a `mul` paired with an `exp` of its register) [fw: libpaf]; measured
  each way round: an operation reading the register the other writes, internal or through the
  unified-store destination, read the old value [dk: usse-dual].
- **A dual-issue word costs one word**: 32 of them in every fragment program of a scene cost
  what 32 single words did, half of the 64 they replace [dk: usse-dual].
- **A dual-issue word has no NOSCHED bit, and in pixel tasks the hardware does not take it as
  set**: the boundary after the instruction that follows the word is unguarded, and an internal
  register live across it is lost when the pipe runs another task there. A game's frame drew
  its scenery wrong with an internal register read six words past such a word, and right with
  the same programs unpaired [dk: usse-internal-w]. (The headers' "taken as set" does
  not hold; the microtests run one task alone and cannot show it.) So a pair goes only where no
  internal register is live past the next instruction, or the one after when that is a pair too.
- Measured forms [dk: usse-dual]: a unified-store destination naming an internal
  register writes xyz (w kept); a scalar result writes one unified-store register (odd ones
  too) or the one lane the internal mask names; DVEC4 writes and reads lane w; a unified-store
  vector source's z and w read the next registers; VMAD is source 0 x source 1 + source 2,
  FSUBFLR source 0 - floor(source 1); the constant swizzles and the unified store's negate and
  absolute flags work.
- The extended swizzle sets (GPI1SWIZEXT, USSWIZEXT) are not measured: the one case that tried
  one lost its internal registers at an unguarded boundary of the test itself
  [dk: usse-dual].
- **A pair that failed in pixel tasks** (`x - 0.5` twice in one word, the second result into a
  whole internal register through the unified-store destination, a dot product of the two
  straight after: right in the microtests, wrong in a game's full-screen pass, right without
  pairs that leave an internal register live past the instruction after the word
  [dk: usse-dual]) is the unguarded boundary above.
- Units follow each operation: a vector result doubles its unified-store number, a scalar one
  (FRSQ, FRCP, ...) does not. The unified-store mask is implied: xy for an F32 vector result, x
  for a scalar one; xyz or xyzw when the destination aliases the internal registers [hdr; fw].
- Scalar operations read the first lane of their swizzle. With fewer than two sources for the
  first operation, GPI2 is i2 and `lo` bits 15 and 14 carry the unified store's extended swizzle
  and abs flags [hdr].
- `hi` bit 22 is OP1EXT in DVEC3 and WMSKW in DVEC4; only DVEC3 reaches the extended operations
  (FMAD, FADD, FMUL, FSUBFLR, FEXP, FLOG); the second operation has its own extension bit
  (`hi` 11) [hdr].
- `hi` bit 21 makes the instruction F16; register units stay as in F32, and the implied masks
  double in lanes (xyzw for a vector result, xy for a scalar one) [hdr; fw: Sony's programs].
- Sony lists VSSQ as `dot d, a, a`.

## Packing and unpacking (VPCK)

[dk: usse, baremetal, vpck-int, draws-3]

- **The scale flag (`lo` bit 18) changes the meaning.** Scaled, a pack converts four lanes between
  normalised U8 and F16/F32; unscaled, a pack to U8, S8 or O8 converts two lanes and writes them
  twice: F32 3, 200, 7, 300 packed with a full mask gave `0xc803c803`.
- **Scaled packs to U8 multiply by 255 and round to nearest** using the full product: 0.75 gave
  0xBF, 0.25 gave 0x40, 0.5 gave 0x80, 511/512 (254.502) and both its F32 neighbours gave 0xFF,
  j + 0.5 + 0.002 gave j + 1 at j = 254, 127, 64 and 2.
- **Saturation**: 2.0 → 0xFF, -1.0 → 0, +inf → 0xFF, NaN, -inf and -0.0 → 0.
- **Partial masks write bytes**: mask xy writes bytes 0 and 1, mask xz bytes 0 and 2.
- **F32 to F16 saturates at the largest finite half**: 262016 → 0x7BFF; 0.1 → 0x2E66, -2.5 →
  0xC100, 1e-8 → 0.
- **U8 to F32 unscaled gives the integer** (byte 0x40 → 64.0); **S8 and S16 to F32 unscaled
  sign-extend** (bytes ff 01 7f 80 → -1, 1, 127, -128; halves 7fff 8000 0003 fffe → 32767,
  -32768, 3, -2; S16's select counts halves across both source registers).
- **A mask-0xF U8 to F32 unpack writes two registers**, not four (the F32 pair rule above).
- **A pack to S16** from i0 and under a predicate both work: 3.0, -2.0, 40000.0, -40000.0 gave 3,
  0xFFFE, 0x7FFF, 0x8000, writing only the destination's low 16 bits.
- **An unscaled pack to U16 covers 0-65535**: whole F32 values from 511 to 64,960 packed
  exactly, the halves at and above 32768 included [dk: android-int].
- **U8 byte selects**: lane x `lo` 1:0, y `lo` 17:16, z `lo` 15:14, w `lo` 20:19; the formats
  are `hi` 11:9 (source) and 8:6 (destination), U8 0, F16 5, F32 6; the mask `hi` 5:2 and END
  `hi` 18 [dk: baremetal].
- `hi` bit 21, which Sony's patcher sets on its packs and nothing decodes, changed nothing.
- **An iterated value packs differently from the same value in a register**: the iterator
  delivers less than F32 ([tsp.md](tsp.md)), so an iterated 511/512 packed to 0xFE.

## Integer colour operations (SOP2, SOPWM, SOP3)

The integer colour unit reads a register as four unsigned bytes, x in the low byte (Sony's
listing calls it `fx8`). Its arithmetic is exact byte arithmetic: products, sums and blends of
unsigned bytes [dk: usse, usse-sop, sop2-product].

- **A product x·y is x·y/255 rounded to nearest**: 192·192 → 145, 240·240 → 226, 240·128 → 120;
  texel × colour over 68 million bytes, none off by one.
- **A sum of two products rounds once**: `src1 · src1.a + src2 · (255 − src1.a)` gave
  round((A·C + B·(255 − C)) / 255) in every channel tried (243·116 + 95·139 → 162, not 163).
- **A complemented factor is 255 − x.** ADD saturates at 255; SUB (source 1 − source 2) clamps at
  0; MIN and MAX as named.
- **SOP2 selectors**: colour factor 1 SRC1, SRC2, SRC1ALPHA, SRC2ALPHA, MINSRC1A1MSRC2A (1-5) and
  6 = 2 × source 2's colour, saturating after the product (200·400/255 → 255, 64·400/255 → 100);
  colour factor 2's 6 (ZEROSRC2MINUSHALF) gave 0; alpha factor 1: SRC1ALPHA, SRC2ALPHA, and 3 =
  2 × source 2's alpha. SRC1MOD complements source 1's colour only, ASRC1MOD its alpha only; a
  negated destination alpha came out 0.
- **SOP2 keeps COP and AOP in `lo` 19:16 and its alpha selectors in `hi` 21:20 and 10:9; SOPWM
  keeps COP in `hi` 21:20, AOP in 10:9 and a write mask in 14:11**, with selectors numbered
  differently: ZERO, MINSRC1A1MSRC2A, SRC1, SRC1ALPHA, (two reserved), SRC2, SRC2ALPHA. ONE is a
  complemented ZERO. SOPWM has no alpha selectors [hdr; dk: baremetal].
- **One word, two halves**: a SOP2 word holds the colour operation and the alpha operation; Sony
  prints the alpha half as a co-issued `+` line [fw: libpaf].
- **SOP3** is three-source U8 math with one rounding: colour = CSEL1 · src1 COP CSEL2 · src2
  (CSEL 2-7: SRC1, SRC1ALPHA, SRC0, SRC0ALPHA, SRC2, SRC2ALPHA); a lerp `src1 · src0 + src2 ·
  (1 − src0)` rounds once (200·100 + 60·155 → 115), a multiply-add saturates (77·33 + 200 → 210).
  COP 2 and 3 were not run [open].
- **The blends are OpenGL's**: SRC_ALPHA/ONE_MINUS_SRC_ALPHA ADD, ONE/ONE ADD (saturating),
  SUBTRACT (clamped), REVERSE_SUBTRACT (the sources swapped) and ADSTMOD all gave GL's bytes
  [dk: baremetal].
- Sony's compiler gives its integer colour operations secondary-attribute operands converted once
  a draw by the secondary program (`pack.fx10.f16 sa0, sa0`, then `mul.fx10 pa0, sa0, pa0`)
  [sdk: psp2cgc].

## Integer ALU

[dk: baremetal, usse, ima16-forms]

- **SRC2ROT (`hi` 10:6) rotates an immediate source 2 only**; a register source 2 is not rotated.
- **PARTIAL (`hi` bit 2) shifts are two 16-bit lanes**: SHL, SHR, ASR and ROL of 0x89AB1234 by 4
  (8 for ROL) gave 9AB02340, 089A0123, F89A0123, AB893412; with a register count each lane takes
  its own half of source 2. A bitwise operation with PARTIAL is full width.
- **A full shift by 32 or more gives 0**: the count is not taken modulo 32.
- **IMA32 multiplies by the low half of source 1 per step.** Step 1 is src0 × lo16(src1) + src2,
  step 2 is (src0 × hi16(src1) << 16) + src2; both together give the 32×32 multiply-add. The low
  half is unsigned; `hi` bit 7 negates source 2.
- **IMA16 computes two 16-bit lanes** with no carry between them (the destination's upper half is
  a result); `hi` bit 21 negates source 2; the odd modes saturate each lane. Its byte forms
  (S1FORM, S2FORM: 1 zero-extends a byte, 2 sign-extends, 3 subtracts 128; SEL1H, SEL2H pick the
  upper byte) were measured; a form-1 immediate is zero-extended from 7 bits.
- **I16 tests compute two lanes, and the predicate follows the low lane** (ISUBU wrote 7A9C4445
  where a 32-bit subtract gives 7A9B4445).
- **Immediates are signed where the source is signed.** A 7-bit #0x7F reads as -1 in IMAE's 32-bit
  and S16 source 2, in IADD32's and ISUB32's source 2; as 127 in IMA32, IADDU32, ISUBU32 and the
  Z16 forms. The 16-bit forms sign-extend it to 16 bits and use it in both lanes. Sony's
  microkernel decrements with `i32mad rN, rN, #1, #0x7f` (A 0x05AE) [fw: program A].
- **Two encodings read no immediate**: source 1 of IADD32 and source 2 of IMUL16 (they read an
  unknown value).
- **Sony's VTST decrement is a 16-bit operation** (3 − 1 gave 0xFFFF0002) [dk: mk-probe].

## Tests and predicates

- **Three predicate encodings**: VECMAD's 2-bit short form (none, p0, !p0, per channel, `hi`
  25:24; bit 26 is the F16 flag); a 3-bit form (none, p0-p2, !p0-!p2) in VECNONMAD and the
  single-issue forms; the generic EPRED (always, p0-p3, !p0, !p1, pn) in VECCOMPLEX, VMOVC, VPCK
  and the texture read [hdr], and in VTST, where a channel whose predicate is false keeps its
  destination predicate: a chain of tests each under the last one's result ANDs them [inferred:
  the encoding has the field; that a false channel keeps its predicate is not probed].
- **A test's sign and zero tests read the result's flags**: sign none/negative/positive (`hi`
  11:10), zero none/zero/non-zero (`hi` 9:8), joined by AND (`hi` bit 7) or OR; a test that is
  none counts as true. **Zero counts as positive.** Sony's microkernel depends on it (its slot
  check, A 0x0D71) [hdr; fw: program A].
- **A float equality never holds for infinities.** A float VTST tests a − b, and inf − inf is a
  NaN, neither zero nor equal: +inf == +inf tests false (GLSL's isinf, |x| == inf, was false for
  an infinity). An equality with an infinity compares the words with the integer VTST instead
  (an infinity has one encoding; |x| is the word with bit 31 clear) [dk: android-isinf].
- VECMAD and VECNONMAD cannot end a phase (their `hi` bit 18 is another field); the single-issue
  forms, VECCOMPLEX, VMOVC and VPCK take END at `hi` 18 [hdr].

## Loads and stores

- **A load waits for its data-return counter.** A load from memory (`lda32`) or a register (`ldr`)
  returns its data only after a `wdf` on its counter (DRC 0 or 1); several loads may share one
  [dk: mk-probe; fw: Sony's programs].
- **A fetch reads from one word past its offset.** A load with MOEEXPAND set and a fetch count
  (`lda32.fetchN`) starts at the base + offset + 1 word; a single load without fetch reads the
  word at the offset [fw: Sony's programs and their uniform buffer bases].
- **MOEEXPAND clear turns the repeat count into a fetch count**: RMSKCNT (`hi` 15:12) + 1 words
  into consecutive registers [hdr].
- **A load of more than four words needs that many consecutive registers inside the program's
  declared counts.** A 16-word load that ran 12 registers past the 64 declared temporaries gave
  speckled pixels: what it wrote landed outside the task [dk: light-noise].
- Load fields: `hi` NOSCHED 22, MOEEXPAND 21, address mode 11:10, increment mode 9:8 (none, pre,
  post; pre and post write the base back), destination bank 7 (PA or temporary), range enable 6,
  data type 5:4, increment sign 3, DRC select 0; `lo` destination 27:21, base in source 0, offset
  in source 1 [hdr].
- **psp2cgc's uniform loads.** A secondary program loads the default uniform buffer into SA
  with an SA base and an immediate offset up to 0x7C words (`lda32.fetch4 sa12, [sa0, 0x7c]`
  for element 31), and past that an offset held in SA (`[sa0, sa1]`). A primary program
  computes the address first (`pack.u16.f32`, `mad.u32 pa1.x, pa2.x, 0x10, sa0.x` for an index
  times 16 bytes onto the buffer base) and loads at `[reg, 0x0]`, SKIPINV set on the load
  [sdk: psp2cgc 3.65, big and bones probes]. The Linux driver's primary programs load the same
  way, from a base at sa0 holding the buffer's address less one word
  ([usse.md](usse.md#skipinv) for the bit that broke it in loops) [dk: unitest uni8].
- **A store's repeat count does not repeat it**: `str.x2` did not write the next register
  [dk: mk-probe].
- **The LOCAL address mode** (address mode 1) gives each instance memory of its own: the offset
  register's hi16 times the instance's number is added to the base. The PowerVR compiler spills
  this way, a pipe's area at the scratch base + (core × 4 + pipe) × 64 instances × the stride,
  from CORENUMBER and PIPENUMBER [b: usc2 regalloc.c SetupSpillArea]. A store adds the
  register's lo16 bytes too; a fetch of four ignores lo16 (0, 4, 8 and 16 read alike) and reads
  from one word past its base, so a load at byte k moves the base by k − 4. With 64 instances a
  pipe and 16 pipes, 4096 compute invocations kept their words apart [dk: android-scratch].
- **A store fence** (`idf drc0, st`, then `wdf drc0`) waits until the memory system has accepted
  the stores before it: accepted by the SLC, not in memory ([sync.md](sync.md)). **A fence with
  no store before it stops the GPU**: a pixel program of the fence and its colour alone faulted
  in the data cache every run, the same program with a store first or without the fence ran
  ([hangs.md](hangs.md)) [dk: android-mrt-fence, mk-probe]. A program whose store a branch
  skips in half the pixels, the fence after it, ran right [dk: android-mrt-fence]. A vertex task
  whose instances all branched past the stores, the fence at the program's end, faulted the
  data cache on pipes that had stored nothing since the GPU's reset [dk: android-vk-fence].
- **A pixel program can write its own target**: `sta32` of each pixel's words at base + y ×
  stride + x × bytes (the pixel from the position iterator, its centre truncated), after the
  discard phase and fenced before the end, stored every pixel right, one and two words a
  pixel, beside the PBE's target and alone; discarded pixels stored nothing. The PowerVR driver
  writes extra render targets this way on this core [dk: android-mrt; b: usegen.c
  USEGenPixDirectFragment].

## Texture reads in a program (SMP)

- **Where a read happens.** Sony's compiler issues a read from the PDS, before the program, only
  for an unconditional read at an unmodified varying (`tex2D(s, t.xy)`, `tex2Dproj(s, t.xyw)`,
  `texCUBE(s, t.xyz)`); a computed coordinate, another swizzle, a read in a branch and every
  vertex-program read become an SMP in the program [sdk: USSE tutorial, psp2cgc].
- **An SMP is followed by a `wdf`**; consecutive reads share one [fw: Sony's programs].
- **The texture's four control words come from the SMP's state operand**, usually SA: `tex2D.f16
  r0, r0.xy, sa32` reads sa32-sa35 [fw: libpaf]. Source 1 can also be four temporaries or
  primary attributes the program wrote: the PowerVR compiler reads a texture array on this core
  (which has none) by computing the address word, base + layer × stride, in the program [b:
  usc2 regpack.c, icvt_core.c SetupSmpStateArgument]; a 2D array read that way is right
  [dk: android-arrays].
- **A 2x2 block's read takes one instance's control words for all four** (outside per-instance
  mode): where the layer changed inside a block, the instances of the other layer read the
  first one's. Per instance, each read takes its own [dk: android-arrays].
- **The destination number is not doubled**; an F32 result fills four registers, F16 two, and an
  F16 or F32 result starts on a 64-bit boundary [hdr; fw].
- **The coordinate type** is `hi` 4:3: 0 F32, 1 F16, 2 C10; an F16 coordinate is the two halves
  of one word [hdr; fw: libpaf].
- **FCONV** (`hi` 15:14): 0 none (the raw texel), 2 F16, 3 F32 [hdr]. The raw form is filtered
  too ([tsp.md](tsp.md)).
- **LOD replace** (`hi` 9:8 = 2) takes the LOD from source 2 (an F32); a replaced LOD of 0 reads the
  top level [fw: Sony's programs].
- **A vertex program can read a texture** with an SMP (source 0 from the output bank)
  [fw: libpaf].
- A cube read is an SMP with three coordinates (CDIM 2) [dk: hwtex-cube-mips].
- `hi` bit 19 is MINPACK and `hi` 6:5 the raw-sample mode on this core [hdr].
- Sony's compiler samples into F16 when the result goes straight to the output
  [sdk: psp2cgc].

## Phases and discarding pixels

- **PHAS** carries IMM (`hi` 18), END (19), MODE (13: parallel or per instance), RATE (12:11:
  pixel, selective, sample), WAITCOND (10:8: none, punch-through, vcull, ..., end) and a
  temporary count (7:0, in fours); its `lo` holds the next phase's absolute 20-bit instruction
  index [hdr; fw: Sony's programs]. `fa44070000000000` is `phas 0, 0, pixel, end, parallel`.
- **A discard is a first phase of its own** [fw: Sony's compiled programs]: `PHAS` with
  WAITCOND punch-through and the successor's index; a VTST into a predicate; **ATST8**
  (`f9300406f0000081` in a game's foliage) with SPRED naming the pass predicate; a NOP with END,
  which ends the phase; then the successor's PHAS and the colour.
- **SPRED is the pass condition**: the pixel is killed where the predicate fails.
- **ATST8's sources name the SA word holding the ISP's alpha-test feedback**: AREF (bits 31:24),
  ACMPMODE (15:13), DWDISABLE (bit 3). The pixel passes where the predicate holds and the
  compared value passes against AREF: with the compiler's literal replaced, NEVER and GREATER
  0xC0 killed every pixel, ALWAYS, LESS 0x40 and EQUAL 0 passed the same pixels, EQUAL 0x3C
  killed every pixel. DWDISABLE did not stop the depth write [dk: usse].
- **ATST8's src0 is the value compared**, in DEPTHF's layout: bank bit 34, number bits 20:14;
  the compiler's word names bank 1 register 0 there, which reads as 0 against AREF (the
  probe above). With src0 a U8 colour (a temporary), no pass predicate (bits 42:41 zero) and
  the control word's AREF the alpha test's reference, the kills followed the colour's alpha
  but differed from an exact test on its alpha byte along alpha-tested foliage's edges
  (11632 pixels of a 512x256 frame), and the frame's 3D was 0.5% slower than the byte's
  unpack and a VTST [dk: atst8-src0]. Which value it compares exactly is open.
- **Three phases, or a second kill inside the second phase, locked the GPU**
  [dk: console-runs].
- **A depth write (`depthf`) sends the feedback and ends the phase**: a program that tested its
  alpha, wrote its depth, and only then killed never killed anything [dk: wbuffen-game].
- **A discard with a depth write is the `depthf` itself, predicated**: Sony's compiler sets
  its pass predicate as ATST8's (`p1 depthf r0`, `fb300400f0000000`, SPRED in `hi` 10:9) and
  emits no kill [sdk: psp2cgc].
- What the ISP must make of such a program: [isp.md](isp.md).

## Scheduling bits

- **NOSCHED keeps an instance scheduled across the next instruction boundary**: the bit on
  instruction i covers the boundary after instruction i + 1. It is `hi` bit 11 in the vector
  forms, `wdf` and branches, `hi` bit 22 in VPCK, VTST, VBW, the integer operations, SMP, loads,
  stores and `limm` [hdr]. A dual-issue word has none and is not taken as set (above). Sony's
  compiler sets it exactly where an internal register is live across that boundary; placed on the producer instead, it gave sparse per-pixel noise in
  textured and lit draws [dk: console-runs]. A `wdf` is `f9200800...` when the next
  instruction writes a live internal register and `f9200000...` otherwise [fw: Sony's programs].
- **SKIPINV**: [usse.md](usse.md).

## Firmware-only operations

The special class (`op1` = 0x1F), as Sony's microkernel uses it [fw: program A; sdk:
psp2shaderperf; hdr]:

| Form | Encoding | Use |
|---|---|---|
| `ba`, `br` | category 0 (`hi` 53:52), operation `hi` 40:38 = 0/1; target in the low 20 bits; `hi` 41 saves the link | branches; predicate in `hi` 58:56 |
| `lapc` (Sony: `ret`), `setl`, `savl`, `nop` | operations 2-5 | the link register |
| `phas`, `sprvv` | category 0 with `hi` 54: operation 2; `hi` 55 makes it `sprvv`, `hi` 50 the immediate form, `hi` 51 END | phases; the supervisor call |
| `idf drcN, path` | category 2 (`hi` 52), operation 0; counter `hi` 1:0, path `hi` 47:46: 0 store, 1 pixel back end | issue a data fence |
| `wdf drcN` | category 2, operation 1 | wait for it; `wdf drc0` is `f920000000000000` |
| `setm #n` | operation 2 | attach a monitor to the task just emitted; its completion counts in core 0's GLOBCOM1 |
| `emitpix`, `emitst`, `emitvtx`, `emitprimitive`, `emitpds` | operation 3, target `hi` 47:46 (0 pixel back end, 1 MTE, 2 PDS) | hand data to another unit ([pbe.md](pbe.md), [ta.md](ta.md), [microkernel.md](microkernel.md)) |
| `limm` | operation 4: a 32-bit value from `lo` 20:0, `hi` 8:4 and 17:12 | load an immediate |
| `lock #n`, `release #n` | operation 5: `lo` bit 0 release, mutex `lo` 7:4 | a mutex shared by every task of the core; the firmware uses #7 and #0 |
| `ldr`, `str` | operation 6, `hi` 51 store; an immediate register number in `lo` 6:0, 20:14 and `hi` 5:2 (address = number × 4) or a register holding it | read and write control registers |
| `wop #n` | operation 7 | wait for an output partition |

- **`emitpds`** takes the task word (data size in 16-byte units from bit 23, and 0x900 or
  similar below), the PDS program's address >> 4, and the new task's IR0, in three registers whose
  numbers the encoding counts in pairs; its 14-bit sideband sits in `hi` 55:54, 40:35 and `lo`
  27:22 ([pds.md](pds.md)) [fw: program A; dk: mk-probe].
- **A mutex taken twice by its holder waits for good**: Sony parks faulted threads that way
  ([microkernel.md](microkernel.md)).
- `ldr`/`str` reach any control register by index, up to index 16383. A store to a code base,
  SOFT_RESET or BIF_BANK0 takes effect only through the supervisor call
  ([microkernel.md](microkernel.md)).

## Two compiler facts

- **psp2cgc has no flat varyings**: it parses `nointerp` as an identifier, in every placement
  tried. The hardware's iteration issue has flat-shading modes, which nothing measured has used
  ([tsp.md](tsp.md)) [sdk: psp2cgc].
- **psp2cgc (SDK 3.5.0) crashes on a guarded division** such as `x == 0.0 ? 0.0 : min(a / x,
  1.0)`; `min(a * (1.0 / max(x, 1e-30)), 1.0)` compiles [sdk: psp2cgc].
