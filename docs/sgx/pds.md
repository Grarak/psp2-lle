# The data masters and the data mover (PDS)

The USSE cores have no reset vector, and a task never starts itself. Every vertex, pixel,
end-of-tile and microkernel task is started by a short program for the PDS (the programmable
data sequencer), in an instruction set of its own. The PDS program also loads the task's inputs.
libgxm's shader patcher writes these programs at run time; Sony's firmware carries only its
microkernel's [fw: libgxm_es4, SceGpuEs4Init; sdk: libgxm Overview].

## The three data masters

| Data master | Runs PDS programs for | Started by |
|---|---|---|
| Vertex | each draw's state block, then each batch of indices of its index list | the TA's VDM_START ([ta.md](ta.md)) |
| Pixel | each primitive's visible pixels in a tile (the draw's primary and secondary programs); the end of each tile (the pixel event program) | the 3D's ISP_START_RENDER ([isp.md](isp.md), [pbe.md](pbe.md)) |
| Event | events and kicks | [events.md](events.md) |

## A PDS program

### Layout

- **Data first, code after it.** The data's size is given in 16-byte units wherever the program
  is named (EVENT_OTHER_PDS_DATA, a state word, an `emitpds` operand); the code starts right
  after [fw: SceGpuEs4Init; dk: first-render].
- **The data words of the two data segments interleave in pairs**: words 4k and 4k+1 are
  DS0[2k] and DS0[2k+1], words 4k+2 and 4k+3 are DS1[2k] and DS1[2k+1] [hdr; fw: SceGpuEs4Init,
  whose patch offsets fit exactly].
- **Each data segment's first 48 words are data, the rest (48 to 63) temporaries** [hdr:
  EURASIA_PDS_DATASTORE_TEMPSTART]. A `mul` product written to a data word read back as the
  word's old value; written to temporary 48 it read back right [dk: android-instancing].
- **A pointer to a PDS program** in a state word is (data units << 27) | (address >> 4); the bit
  31 of the address goes in the DMS word ([ta.md](ta.md)) [fw: libgxm; dk: first-render].

### Instructions

The forms Sony's programs use [fw: SceGpuEs4Init, libgxm]:
- `movs` to an output port, from data words or the input registers;
- `movsa`, a DMA with an address computed in a temporary;
- `mul` of IR0, IR1 or the timer with a data word (a vertex's index times its stride): 16 x 16
  bits into a 32-bit word. Source 1 is a DS0 halfword (2w the low half of word w, 2w + 1 its
  high half) or, with src1sel, IR0L, IR0H, IR1L, IR1H (0 to 3); source 2 a DS1 halfword
  [hdr; dk: android-instancing];
- `tstz`, `bra` (conditional on p0), `and`, `xor`;
- `halt` (0xAF000000) ends the program.

`movs` is `7 << 24 | src1sel << 23 | src1 << 18 | src2sel << 17 | src2 << 12 | swizzles << 4 |
port`, with ports DOUTD 3, DOUTU 5, DOUTA 6; source 1 is DS0 or, with src1sel set, a register
such as IR0; source 2 is DS1 [hdr; dk: first-render].

### Outputs

| Output | Words | Does |
|---|---|---|
| DOUTU | 3 | **starts the USSE task**: word 0 = code base (bits 3:0), instruction index (bits 23:4), temporaries in units of 4 (bits 31:24); word 1 = per-instance mode (bit 0), SDSOFT (bit 1), TEXTUREDEPENDENCY (bit 3), sample rate (bits 5:4); word 2 = the end of tile's X/Y and end-of-render flags |
| DOUTA | 2 | writes one of the task's primary attributes: value, and the attribute number in word 1 bits 19:8 |
| DOUTD | 2 | **DMA into the task's primary attributes**: word 0 the address, word 1 bits 7:0 the word count − 1 and bits 19:8 the attribute offset |
| DOUTI | 1 | issues an iterator and/or a texture read for a pixel task ([tsp.md](tsp.md)) |
| DOUTT | 4 | the texture control words of an issued read ([textures.md](textures.md)) |

[hdr; dk: resident, draws-4]

libgxm's pixel programs set DOUTU word 1 to 6 (SDSOFT | ITERATORSDEPENDENCY) for every Sony
program seen [fw: libgxm].

## Where the outputs land

- **DOUTA and DOUTD write the task's own primary attributes (PA), never the secondary ones (SA).**
  A KICK2 whose program DMAs a pattern the CPU just wrote reads that pattern in pa0-pa7
  [dk: resident].
- **SA comes from attribute persistence.** A task emitted with sideband bit 10 set makes its
  primary attributes its pipe's new SA: sidebands 0x443 (pipe 0) and 0x1443 (pipe 1) left their
  DOUTD words as pipe 0's and pipe 1's SA. A USSE write to a PA register in such a task lands in
  SA too (`limm pa5`, `limm sa6` and a DOUTA to pa3 all read back as sa3, sa5, sa6 in the next
  task on the pipe) [dk: resident]. Sony's attribute loader fills its microkernel's SA
  this way ([microkernel.md](microkernel.md)).
- **SA is per pipe** ([usse.md](usse.md)): tasks that are not persistent read their own pipe's
  SA [dk: resident].
- **Attribute chunks are pooled and never cleared.** A new task's PA can be a freed task's PA
  word for word, and a replaced SA chunk goes back to the pool with its words
  [dk: resident]. Never read an attribute the program did not load.

### Per-draw values

- **A pixel primary program's DOUTA reaches one task per primitive and tile.** DOUTA writes word
  AO of an instance-major chunk (stride 4 words): the words appear at the same seven pixels in
  every render, one task per primitive and tile, and every other pixel reads stale words
  [dk: first-render]. Why is not settled [open]. A background colour given this way drew a
  checkerboard of stale values [dk: linux-sgx].
- **So per-draw constants go into SA, through a secondary program.** A draw's secondary PDS
  program (state word 7, its SA size in the DMS word) DMAs the draw's constant image into SA,
  and the pixel program reads it there. Three draws a pass with their own colour words, rewritten
  by the CPU between kicks: every pixel of 600 frames right; the DMA reads the words anew at
  each kick [dk: draws-1]. It runs for each pipe that shades the draw: 16 strips with
  their own uniform each were right in all four quadrants of every tile [dk: usse].
- **A vertex secondary** goes in the draw's state block on the vertex data master: its word is
  all pipes, SECONDARY, and its attribute size in 4-word units [dk: draws-2].
- **Loads that a secondary USSE program makes itself may not have landed** when the draw's first
  vertices read them: a program that prefetched its uniforms with `lda32` (a `wdf` after every
  eight and at the end) gave the first 30 draws' vertices a wrong w, the same bits every run;
  DMAing the same image from the secondary PDS program was right from the first instruction
  [dk: vertex-secondary].
- **A vertex secondary USSE program must open with a PHAS** (`fa44070000000000`), or the TA never
  finishes: its vertex tasks queue on every core with nothing reaching the MTE
  [dk: vertex-phas].

## The sideband: a task's identity

An emitted task carries a 14-bit sideband [hdr]:

| Bits | Field | Measured |
|---|---|---|
| 1:0 | data master: 0 vertex, 1 pixel, 3 event | |
| 4:2 | output parameter count | |
| 5 | EMITCURRENTPIPE | |
| 9:6 | instance count | |
| 10 | attribute persistence | [dk: resident] |
| 11 | sequential dependency | |
| 13:12 | pipe | [dk: resident] |

An event task's sideband comes from EVENT_OTHER_PDS_INFO ([events.md](events.md)). How a USSE
program emits a task with a sideband is in [usse-instructions.md](usse-instructions.md).

## Vertex fetch

The vertex data master runs a draw's vertex PDS program once per batch, with IR0 the vertex's
index (and IR1 the completed wraps of an instanced draw, [ta.md](ta.md)) [fw: libgxm]. The
program computes `base + index × stride` with `mul` and DMAs the attributes with `movsa`.

- **An attribute per instance** takes IR1's low half for the index. **Per n instances** (no
  divide in the PDS): the high half of IR1L × ceil(65536 / n), a `mul` into a temporary and a
  second `mul` of its high halfword by the stride; exact while i × (magic × n − 65536) < 65536
  for every instance i [dk: android-instancing].
- **IR0 and IR1 into the program's registers**: `movs` to DOUTA with source 1 the input register
  and source 2 the data pair holding DOUTA's control word; the vertex program reads each as two
  U16 halves (gl_VertexID, gl_InstanceID) [dk: android-instancing].

- **The DMA reads from any byte address at any stride.** Bases 1, 2 and 3 bytes past a word and
  strides of 17 and 19 bytes load exactly the floats stored there [dk: fetch-align].
- **Index lists take 16-bit indices at any even address** (0, 2 ... 14 bytes past a 16-byte
  boundary) [dk: fetch-align]. The index formats are 16 and 32 bits
  ([ta.md](ta.md)).

## Pixel inputs

A pixel program's PDS program starts the task, then issues its inputs ([tsp.md](tsp.md)):

- **A pixel PDS program's last issue must be marked last**: USELASTISSUE on a USE iterator, or
  TEXLASTISSUE on a texture read with no iterator after it. A program whose only issue was a read
  without TEXLASTISSUE (`0x0000F100`: TC0, RHW, no USE issue) never started its pixel task, and
  the 3D never finished [dk: raw64-pds]. A read alone with TEXLASTISSUE starts it: a background
  object that loads its target through one read (`0x0000F800`) restored every pixel in about two
  thirds of 4000 renders [dk: android-pdsreuse], as libgxm's `0x0000F900` reads alone ([tsp.md](tsp.md)).
  Issue an iterator after the textures to keep the texels first [dk: raw64-pds].
- **The issues fill the primary attributes in PDS order**, and within one DOUTI the iterator
  comes before its texel [dk: raw64-pds; fw: libpaf's programs].
- **An issued texture read needs TEXTUREDEPENDENCY** (DOUTU word 1 bit 3): without it the
  program runs before the texel lands and reads stale registers [dk: draws-4].
- libgxm's programs are DOUTU, one DOUTI per varying, one DOUTT per texture, HALT
  [fw: libgxm].

## Task sizes (DMS)

Each draw carries words telling the data masters how many registers one pixel or vertex takes
and how many 2x2 blocks a task holds; the hardware allocates unified-store registers by them,
so wrong words let tasks share registers [hdr; fw: libgxm].

The pixel DMS word (state word 8 of a draw, [ta.md](ta.md)) [hdr; fw: libgxm]:

| Bits | Field |
|---|---|
| 31:27 | PIXELSIZE: registers a pixel, ÷ 4 |
| 26 | PDSPARTIAL |
| 25:22 | PDSTASKSIZE: 2x2 blocks a PDS task; 16 stored as 0 |
| 21:17 | SECATTRSIZE: SA registers, in chunks of 32 |
| 16:15 | USETASKSIZE − 1: 2x2 blocks a USE task |
| 14, 13 | bit 31 of the secondary, primary PDS program address |

libgxm computes it with its own routine [fw: libgxm `CalculatePixelDMSInfo`]:
- the budget is 0x900 registers (3328 in the unified store less 8 output partitions of 128): the
  routine reproduces all eight words captured from Sony's draws only with budgets
  0x8A0-0x900;
- with `pac` = 0x900 / 32 − the SA chunks: the USE task limit is (pac − 2) / 3 chunks, the PDS
  task gets pac − 4 − 2 × (USE chunks − 1) chunks, the quarter limit is ((pac − 4) / 4) × 32
  registers;
- a pixel's size is its primary attributes plus temporaries (the temporaries rounded up to an
  even count), aligned to 4.

PIXELSIZE has five bits, so a pixel takes at most 124 registers. 64 primary attributes and 64
temporaries are 32 fours, which is out of the field's range: the word said none, the pixel task's
instances shared their registers and the GPU stopped [dk: android-pixel-size]. The compiler keeps
the two banks to 124 together.

So the inputs count as much as the temporaries: a pixel of 32 registers or fewer gets four
tasks, 24 five, 16 eight [fw: libgxm]. The vertex word (index list word 5) is computed the same
way with input instances = min((0x900 − 126 − the SA aligned to 32) / 3 / input size, 8)
[fw: libgxm].

DMS_CTRL (0x0A74) sets how many unified-store partitions vertex and pixel work may use: its
reset value 0x00208200 allows none, and a TA then serves no vertex task and never finishes.
Sony writes 0x0D208200 before a TA and 0x0E208200 before a 3D [fw trace: ta-overlap;
dk: linux-sgx].

## The rule for PDS code

**The PDS keeps running a program at an address it has run, whatever is invalidated.** After an
event program's line was rewritten, none of these made the next kick run the new program
[dk: resident]:
- PDS_INV0, INV1, INV3 and INV_CSC with their completion;
- DCU_ICTRL, USE_CACHE;
- an SLC flush and invalidate;
- a kick of another program in between.

Only a soft reset of the PDS drops it, and the PDS is reset only together with the USE
(SOFT_RESET 0x000C8D00, with the GPU idle, [registers.md](registers.md))
[dk: resident, sgx-mark].

What breaking it looks like: a kick runs an old program over memory that has changed under it.
In one case the thread ran without its first instructions, stored through a junk register, the
MMU faulted outside the page table, and the thread kept its USE slot (DM_SLOT 0xAAAAAAAB): every
later kick queued behind it, and only a power cycle cleared it [dk: resident].

**A TA's and a 3D's programs are dropped by the per-kick invalidates.** With INV_CSC and INV0 or
INV1, waited on through PDS_CACHE_STATUS, before every TA and 3D, 7000 renders that each reused
the addresses of the one before with other programs (other per-draw PDS code and data, another
pixel event program's data) ran the new ones, every pixel right [dk: android-pdsreuse]. The
caching above is of an event program kicked by register; the pixel event program's code there
was one constant, never rewritten.

So:
- **A taken-over GPU starts with the system's programs cached** at addresses about to be reused:
  reset the PDS with the USE at the takeover ([takeover.md](takeover.md)).
- **Never write PDS code at an address that has run.** The test driver keeps its per-draw programs in two
  halves used in turn, and maps each use of a half at GPU addresses of its own (64 windows over
  the same memory): a half is rewritten only under addresses that have not run, and the GPU
  idles for the reset once in 64 flips [dk: pds-pb].

## Watching the PDS

- **PDS_PDM_PC_BASE (0x0B38)**, per core: the pixel data master's current program, in PDS words.
  At a hang it shows which cores reached their end of tile and which are still in a pixel program
  [dk: linux-sgx].
- **PDS_EVDM_PC_BASE**: the last event program ([events.md](events.md)).
- **PDS_PP_INDEPENDANT_STATE (0x0AE8)**: Sony writes 0 in every core's bank before each 3D
  [fw trace: ta-overlap].
