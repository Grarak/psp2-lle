# What the TA writes: region headers, control streams and vertex blocks

Decoded from TA-only captures on the DevKit: scenes built so that every word has a known
source, each checked by a tool that regenerates the scene and tests every primitive against the
tiles it lands in (0 problems in every capture) [dk: renders-h, ta-rules]. The
field names follow the hardware definition headers [hdr]; the positions and meanings are the
captures'.

Addresses in parameter memory are **offsets from the requestor base** (BIF_TA_REQ_BASE and
BIF_3D_REQ_BASE, [memory.md](memory.md)), and DPM page n is at base + n × 4 KiB.

## What one TA writes

| Where | What |
|---|---|
| DPM pages taken from the free list | vertex blocks (MTE) and control-stream chunks (TE), in one pool |
| the DPM page table | the taken pages' links, and the new free-list head ([dpm.md](dpm.md)) |
| the region array of the TE core that ran | region headers of the tiles it touched |
| the tail-pointer caches, ISP_ZLS_EXTZ_RGN_BASE | nothing (0 non-zero words in every scene) |

The other three cores' arrays hold only what TE_RGNHDR_INIT wrote. The core that bins is not
always core 0 ([ta.md](ta.md)).

## Region headers

Three words a tile.

**The array** [dk: renders-h]:
- Core c's array starts at RGN + c × size, size = count² × mx × my × 12 rounded up to 64 bytes:
  0x300 for a 2x2 grid of 4x4-tile macrotiles.
- It covers the whole macrotile grid, not just the screen: 64 headers even for a 2x2-tile
  screen.
- **Macrotile-major**, macrotile mt = mtx × count + mty (so mt 1 is the bottom-left one); tiles
  row-major inside each macrotile.
- **TE_RGNHDR_INIT** (0x0380) writes every header of every core's array: EMPTY on screen,
  INVALID off screen, with the macrotile flags; word 1 keeps whatever it held.

**Word 0:**

| Bits | Field | |
|---|---|---|
| 7:0 | YPOS | in 16-pixel units (tile row × 2) |
| 9 | INVALID | the tile is outside TE_SCREEN |
| 10 | EMPTY | on screen, no stream on this core |
| 15:12 | MACROTILE | |
| 23:16 | XPOS | in 16-pixel units |
| 25:24 | RENDERCORE | 0 after a TA; **the 3D writes back the core that rendered the tile** (0-3 on a 2x2-tile target: (tx & 1) \| (ty & 1) << 1) [dk: dpm-oom, first-render] |
| 26 | FIRSTMACROTILE | on the first header of every macrotile with a valid tile |
| 28 | LASTINMACROTILE | on the last valid tile of each macrotile |
| 29 | ZLOADENABLE | the tile loads depth ([isp.md](isp.md)); the TA never sets it |
| 30 | ZSTOREENABLE | the tile stores depth; the TA never sets it |
| 31 | LASTREGION | on the array's last valid header |

Macrotiles with no valid tile carry neither FIRST nor LAST. A MACROTILE_SYNC target has
LASTREGION on the last header of every on-screen macrotile ([isp.md](isp.md))
[fw trace: mtsync].

**A TA clears EMPTY and writes word 1** in the array of its TE core, for each tile its geometry
touches; the other cores' headers stay EMPTY [dk: renders-h].

**Word 1 (CONTROLBASE)** is the tile's control stream as a byte offset from the requestor base,
64-byte aligned, the other bits 0. It is written only for tiles that got a stream.

**Word 2** is 0 on every tile after a TA; its fields (ZLSBASE, LASTTILEINPAGE, ZBURSTSIZE) are
the driver's.

## Control streams

**Objects** (bits 31:30):

| Type | Word | |
|---|---|---|
| 2 PIM | `0x80000000 \| value` | the first word of every stream (below) |
| 1 PRIMBLOCK | PB0, PB1, then PB3 if LINKVERTPTR, then PB2 if PRIMMASKPRES | a block of primitives |
| 3 STREAMTERM | `0xC0000000` | ends every stream |
| 0 STREAMLINK | bits 27:4 the next chunk's offset | continues the stream |

**PB0:**

| Bits | Field |
|---|---|
| 29 | PPWORDS: the block has point sizes |
| 28:25 | VERTEXCOUNT − 1 |
| 24:22 | ISPSTATESIZE: 2 (ISP A and B) |
| 21 | LINKVERTPTR: the block crosses a page; PB3 names the other page |
| 20 | PRIMMASKPRES |
| 19 | FULLMASK |
| 18:17 | PRMSTART |
| 16 | VTMSTART |
| 15:8, 7:0 | vertex mask byte, primitive mask byte (with PRIMMASKPRES, a 16-bit vertex mask) |

**PB1:** PRIMCOUNT − 1 (31:27), READISPSTATE (26), VERTEXPTR (24:0): the word offset from the
requestor base to the block's ISP A word, not its start. **PB2** is the 32-bit primitive mask.
**PB3** bits 25:10 are the other page's number.

**Masks** (all 246 blocks of the five scenes, no exception):
- the vertex mask is exactly the set of vertices the selected primitives use;
- FULLMASK when the tile uses every primitive of the block;
- otherwise the byte form when both masks fit one aligned byte (VTMSTART and PRMSTART pick the
  bytes);
- otherwise PRIMMASKPRES: a 16-bit vertex mask in PB0 plus PB2.

**READISPSTATE** is set when the block's ISP state ID differs from the previous block's in the
same stream, or the block is the stream's first (253 of 253 blocks).

**Storage and order:**
- A tile's stream starts in a 64-byte chunk of a stream page taken from its macrotile's page
  list, interleaved with that macrotile's vertex pages ([dpm.md](dpm.md)).
- An object goes into a chunk only if a one-word STREAMLINK still fits after it; otherwise the
  link goes in, at word 15 (or 14, word 15 unwritten).
- Later chunks come from the same stream page in demand order, interleaved across tiles; a full
  stream page (64 chunks) continues on a new page of the same list through an ordinary
  STREAMLINK.
- Chunks are handed out in the order the TE first writes to each tile; within one block the TE
  walks its tiles in raster order [inferred].
- A tile's blocks follow submission order (64 of 64 streams).

### PIM values

The PIM orders primitives of different TAs and runs in a tile [dk: ta-rules,
renders-h, te-split]:
- The first TA after a scene reset writes PIM 4; MASTER_VDM_PIM_STATUS (0x4360) then reads 0x14
  (VALUE 5). A TA writes the value it starts with + 4 and leaves + 5.
- MASTER_VDM_PIM (0x435C) loads a start value (LOAD bit): VALUE 0x100 gave PIM 260 in all 46
  streams. The draw count does not change it.
- Each run of a split TA takes the next value ([ta.md](ta.md)).
- The DPM's per-requestor PIM statuses (0x4790-0x47AC) read 0 after a finished TA; a stalled TA
  leaves PIMs there.
- What the 4 counts is open [open]. The scene reset clears MASTER_VDM_PIM, so two TAs appended
  after another scene's TA both write PIM 9.
- The fields [hdr]: MASTER_VDM_PIM CLEAR (bit 0), LOAD (bit 1), VALUE (29:2); MASTER_VDM_PIM_STATUS
  CLEARED (bit 0), LOADED (bit 1), VALUE (29:2); MASTER_DPM_TASK_DPLIST (0x4368) CLEAR, LOAD,
  STORE (bits 0-2), their completions in MASTER_DPM_DPLIST_EVENT_STATUS (0x436C), cleared through
  0x4370; the DPM's REQUESTOR0-7_PIM_STATUS (0x4790-0x47AC) STATUS (27:0), ACTIVE (bit 28), TERM
  (bit 29), PIM_END (bit 30). The scene reset's 1 in MASTER_VDM_PIM is the CLEAR.
- **The requestors read 0 after every finished TA** [dk: baremetal-lines].
- **A line list of an odd count never finishes on its core.** Alone in a TA (3 indices: the
  second line one vertex short), the TA never ended: the other cores raised TA_FINISHED with their
  clocks idle; that core raised none, kept TA, TE and MTE clocked (0x00188878), and its requestors
  (0 and 4 for core 0) stayed ACTIVE at the run's PIM. A list of 2 finished [dk: baremetal-lines].
  Among a render's other draws, the job saw TA_FINISHED and the next scene reset's PIM clear never
  completed, requestors ACTIVE (with MASTER_MP_PRIMITIVE 0x503E8: cores 0, 1 and 3 at PIMs 15,
  16 and 6; with 0x103E8, all four at 0, 2, 3 and 4). Draws trimmed to whole primitives never
  stopped [dk: android-pim].
- IMG's errata list BRN 31079, a VDM PIM wrap worked around in the driver
  (SGX_KICKTA_FLAGS_VDM_PIM_SPLIT, SGXMKIF_TAFLAGS_VDM_PIM_WRAP), for the SGX543 revision 113
  that carries the PSP2 build switches [hdr: sgxerrata.h, sgxapi.h, sgx_mkif_client.h]; the
  workaround's code is not in the headers.

## Vertex blocks

A block is packed word by word in a parameter page, with no padding between blocks:

| Words | Content |
|---|---|
| 3 | the PDS state: the secondary pointer (state word 7), the DMS word (word 8) with the **ISP state ID** in its low bits, the primary pointer (word 9) |
| vertices × TSP size | each vertex's data for the iterators |
| ISPSTATESIZE | ISP A, ISP B: copies of the state words |
| ⌈primitives / 2⌉ | index words, two primitives each |
| 1 | the vertex format word (VF) |
| 1 | the TSP format word |
| vertices × 2 | ISP vertices: an X/Y word and Z |
| ⌈primitives / 2⌉ | point sizes, with PPWORDS |

- **The ISP state ID** counts state changes, one per draw even where the ISP words are identical
  (four identical draws got 1, 2, 3, 4). TE_STATE (0x0274) bits 20:16 of the core that binned read
  the last ID modulo 32; the block's field holds at least 6 bits (51 draws carried 1-51)
  [dk: renders-h, ta-rules].
- **TSP data** a vertex, in order: 1/w, the base colour (packed ARGB8888, rounded to nearest),
  then each texture coordinate set as F32 (TC0, TC1, ... with 2, 3 or 4 lanes from TEXSIZE). A
  set named in TEXFLOAT is stored as F16 pairs, the low half the first lane; an odd lane count
  pads with a copy of the last lane.
- **Index words**: each half one primitive: A bits 3:0, edge AB bit 4, B 8:5, edge BC 9, C 13:10,
  edge CA 14, BACKFACE 15; the second primitive in 31:16. With an odd count the high half copies
  the low half. The 4-bit indices cap a block at 16 vertices.
- **VF**: CLIP_MASK (31:16) a bit per vertex made by the clipper, WPRESENT (bit 6) from the
  selects, TSP_SIZE (5:0) the vertex's TSP size counted as if every set were F32.
- **TSP format word**: bit 2n set when set n has S, 2n+1 when it has T, bit 20 + n when set n is
  F16, bit 30 when the base colour is present; 0 for 1/w alone.
- **ISP vertex**: word 0 = X << 16 | Y, each (pixel + 1024) × 16; word 1 = Z as F32 after the
  viewport ([ta.md](ta.md)). One vertex after another.
- **Point sizes**: 16 bits a point in sixteenths of a pixel (0x80 = 8 pixels), two a word.

**Blocks across a page edge.** A block does not wait for a new page: at a page's end it continues
at the start of the next page of its list, word by word, even inside a vertex. Its PBs then set
LINKVERTPTR with the other page in PB3; when VERTEXPTR lands on the second page, PB3 points back
at the page holding the PDS and TSP words. Whether a backward link is followed was not shown
(the pages were adjacent) [open].

## How primitives form blocks

[dk: ta-rules]

**A primitive's class**: its pre-clip screen bounding box, grown by 8 pixels each side and
converted to macrotile indices clamped to the grid. One macrotile makes it local to that
macrotile's list, more make it global ([dpm.md](dpm.md)). The margin is exactly 8 pixels (a box
ending at 120 is global, at 119 local). Off-screen and clipped primitives stay local when the
clamped box is in one macrotile. The class is coarser than the binning.

**A block ends:**
1. at a new draw;
2. in a local block, before a primitive of any other class;
3. in a global block, before a local primitive when the two before it are local primitives of one
   macrotile;
4. otherwise at the caps (16 vertices, 24 primitives); the next block keeps the class.

After 2 or 3 the next block takes its first primitive's class. A global block takes local
primitives. The rule agrees with all 95 triangle draws captured; rules 3 and 4 are fitted to
them [inferred]. The VDM's partition size plays no part: partition sizes 4, 8 and 16 leave every
page byte-identical.

## Open

- The block rule with culled primitives deciding a cut; lines and points in the class rule; a
  primitive with a w ≤ 0 vertex.
- The point-size halves' order (two equal sizes so far); the sprites' far-edge binning; line
  binning and width.
- The macrotile numbering with a 4x4 grid.
- The two-sided and depth-bias words; fog, offset colour and per-vertex point size in the TSP
  layout; TSP format bits 31 and 19:10.
