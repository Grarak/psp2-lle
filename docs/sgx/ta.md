# The tile accelerator (TA)

The binning run. The vertex data master walks a stream of draws; vertex programs run for each
batch of indices; the **MTE** turns their output into screen-space primitives (viewport,
clipping, culling); the **TE** sorts the primitives into tiles. Both write parameter memory,
whose pages the DPM hands out ([dpm.md](dpm.md)). What they write is in
[parameter-format.md](parameter-format.md).

## The vertex data master's stream

VDM_CTRL_STREAM_BASE (0x0238) points at a stream of 32-bit words; VDM_START (0x0200) = 1 starts
the TA [fw trace: ta-overlap; dk: first-render]. A draw is:

1. **A state block**: a word `0x4 << 28 | PDS address >> 4` and a word giving the PDS
   program's data size, the pipes and the attribute size (`0x12022206`: 2 units, sequential
   dependency, MTE_EMIT, pipe 1, 6 × 4 words). Its PDS program DMAs the draw's 24-word MTE
   state ([below](#the-draws-state)) and starts a USSE program that hands it to the MTE
   (`emitst`) [fw: libgxm; dk: first-render].
2. **Optionally a vertex secondary block**: `0x4 << 28 | address >> 4`, then `0x0800E100` (one
   unit, every pipe, SECONDARY) [dk: draws-2].
3. **An index list**, six words [fw: libgxm `WriteIndexList`]:

   | Word | Content |
   |---|---|
   | 0 | `0x81C00000` (INDEXLIST, words 2-5 present) \| primitive type \| index count |
   | 1 | the index list's address; any even address works for 16-bit indices [dk: fetch-align]; libgxm's precomputed draws set bit 0, unexplained [open] |
   | 2 | index size (bit 24: 16 or 32 bits) \| (input instances − 1) << 28 |
   | 3 | WRAPCOUNT (22 bits): for an instanced draw the indices of one instance |
   | 4 | the vertex PDS program's address >> 4 \| (partition size − 1) << 28 |
   | 5 | the vertex DMS word ([pds.md](pds.md)) \| BATCH_INCREMENT \| the PDS data size |

   libgxm's SceGxmPrimitiveType and SceGxmIndexFormat values are these fields' bits.
4. The stream ends with a terminate state block and `0xC0000000` (TERMINATE). A stream may hold
   no draw at all [fw: libgxm].

**Instanced draws:** the index data holds one instance; the TA reads index n % WRAPCOUNT at list
position n, and the vertex PDS program gets IR1 = the instance (n / WRAPCOUNT) to offset an
instance stream: Sony's instanced program multiplies IR1 by its instance stride
[hdr; fw: InitialSetup's program, libgxm].

## The draw's state

The 24-word packet the MTE receives, in libgxm's draws and in the test driver's [fw: libgxm;
dk: ta-rules]:

| Word | Content |
|---|---|
| 0 | presence: `0x0000DFFF`, every word below present |
| 1-3 | ISP words A, B, C for front faces ([isp.md](isp.md)) |
| 4-6 | ISP words A, B, C for back faces |
| 7 | secondary pixel PDS program: (data units << 27) \| address >> 4 |
| 8 | pixel DMS word ([pds.md](pds.md)); the TA stores it with the draw's ISP state ID in its low bits ([parameter-format.md](parameter-format.md)) |
| 9 | primary pixel PDS program, as word 7 |
| 10-11 | region clip ([isp.md](isp.md)) |
| 12-17 | viewport floats: x centre, x scale, y centre, y scale, z centre, z scale |
| 18 | WRAP (0) |
| 19 | OUTSELECTS: the vertex program's outputs (below) |
| 20 | WCLAMP, a float (1e-5 in libgxm's draws) |
| 21 | MTE control: WCLAMPEN bit 15, WBUFFEN bit 14 [hdr; dk: wbuf] |
| 22 | TEXSIZE: 3 bits a texture coordinate set: 1 is S and T, 3 adds a third lane, 7 a fourth |
| 23 | TEXFLOAT: a bit a set stored as 16-bit floats |

**OUTSELECTS** says what a vertex carries: the position (always), W present, the base colour
(bit 11), the texture coordinate sets, and VTXSIZE (bits 30:24), the words the MTE reads a vertex
after the position. **VTXSIZE decides what is read**: with VTXSIZE 4 against a program writing 5
words the MTE read shifted words and binned garbage; a word past what the selects name passes
into the vertex's data after 1/w [dk: renders-h, ta-rules].

## The MTE

### Registers

| Register | Sony's value | |
|---|---|---|
| MTE_CTRL (0x023C) | 0xA2 | global macrotile threshold 2, WCLAMPEN, bit 7 (OPENGL) [hdr] |
| MTE_WCOMPARE, MTE_WCLAMP (0x0240, 0x0244) | 0x358637BD (1e-6) | |
| MTE_SCREEN (0x0248) | (height − 1) << 12 \| (width − 1) | |
| MTE_MULTISAMPLECTL (0x0250) | 0x88 | |
| MTE_FIXED_POINT (0x0388) | 0 | |
| MTE_OTPM_OP (0x024C) | 1 (invalidate) at each scene reset | Sony never loads or stores it [fw trace: ctxsw] |

[fw trace: ta-overlap]

### The viewport and positions

[dk: renders-h, ta-rules, gxm-surveys]

- A screen coordinate is centre + scale × x/w (and y alike), with x right and y down.
- **Positions are stored in sixteenths of a pixel, from −1024 to 3071 pixels**: each axis as
  (pixel + 1024) × 16 in 16 bits. Every vertex snaps to 1/16 pixel, and nothing lies outside
  that range.
- **The snap rounds to nearest, ties up**: an edge at an odd multiple of 1/32 pixel rounds up
  (6.5/16 → 7/16), not to even.
- **Depth** is the viewport's z mapping of z/w: z centre + z scale × z/w, stored as an F32, not
  clamped.
- **W-buffering.** With WBUFFEN (word 21 bit 14) the depth is z centre + z scale × 1/w, the same
  1/w the vertex carries, and z plays no part (centre 0.5, scale 0.5: w 1 → 1, w 2 → 0.75, w 4 →
  0.625). It is not clamped either (a vertex under the w clamp got 50000.5). 1/w is linear on
  the screen, so the ISP's interpolated depth is exact across a triangle: a depth test in the
  order of w with no program writing depth [dk: wbuf]. A game's W-buffered pass drawn
  this way took 13 ms of 3D where writing the depth from the program took 36-42 ms
  ([isp.md](isp.md)) [dk: wbuffen-game].

### Clipping

[dk: renders-h, ta-rules, usse]

- **Near and far at z′ = 0 and 1 after the viewport**: with z centre and scale 0.5 that is
  −w ≤ z ≤ w in clip space, OpenGL's range. Through libgxm, z = ±0.5 drew and ±1.5 was clipped.
  That MTE_CTRL bit 7 selects this range is a reading of its name [inferred]. Another clip range
  (−w ≤ z ≤ 0, say) has to be mapped onto it by the vertex program.
- **x and y are clipped at a guard band, not at the viewport**: 1.5 times the viewport's half
  extent either side of its centre (−16..80 pixels for a 64-pixel viewport). What lies between
  the viewport and the band is drawn and binned like anything else. The band follows the
  viewport's scale: dividing a position's x and y by k and multiplying the scales by k leaves
  every pixel in place and the band k times wider [dk: clipper]. That margin is
  shaded too: a game's scene pass with a 400x240 viewport in a 512x256 target sent 22% more
  triangle pieces on to be shaded and took 24% longer (20.9 against 16.9 ms) than the same
  pass with the ISP's mask cleared outside the viewport, for pixels that were never stored
  ([isp.md](isp.md)) [dk: pipe-use].
- **A zero viewport stops the TA**: draws of tessellated points and triangles, every vertex at
  (−4, −4, 0, 1), with the viewport's x and y scales 0 (a guard band of 0) and a 0x0 scissor,
  stopped the GPU at the next scene's PIM clear (MASTER_VDM_PIM_STATUS, 0x4360, bit 0 never
  set), whatever the vertex program stored, its task size or its lock. The same draws with a
  1x1 viewport and scissor ran. Which of the two stops it is open [dk: gap8-gap10].
- **w at or below WCLAMP (word 20) is clamped**: such a vertex gets 1/w = 100000 at 1e-5.
- **User clip planes** come from the vertex program's outputs (OUTSELECTS' clip mode) [hdr].
  They feed the clipper lockup ([below](#the-clipper-lockup)).
- **Pieces of a clipped primitive** share one block and reuse the original vertices; near and far
  pieces come out as a fan, guard-band pieces in strip order. Edge flags mark only edges on an
  original edge. Pieces that come out degenerate are written but never binned, and whole blocks
  of degenerate clipped data can be written and referenced by no tile: the MTE writes a block
  before the TE knows whether it covers anything.

### Culling

[dk: renders-h]
- Degenerate primitives, primitives entirely off screen (tested before clipping: a primitive
  crossing the guard band but wholly off screen is dropped), and primitives whose bounding box
  holds no pixel centre are dropped.
- **Winding is in device space (x right, y down)**: cull mode 1 drops a primitive of positive
  signed area and keeps the other, marked BACKFACE. Mode 2 drops the negative side [inferred].

### Primitive types

[dk: ta-rules]
- **Strips**: (0, 1, 2), (1, 3, 2), (2, 3, 4): odd primitives as (i, i+2, i+1), keeping the
  winding. **Fans**: (0, 1, 2), (0, 2, 3). Every edge of a strip or fan primitive is flagged.
- **Lines**: object type LINE, each line stored as (a, b, b).
- **Points**: object type SPRITEUV, stored as (i, i, i) at the sprite's top-left corner, with
  its size in sixteenths of a pixel in a point-size word.
- **Blocks hold at most 16 vertices and 24 primitives** (the 4-bit indices allow 16 vertices; the
  primitive count field would allow 32).

## The TE

### Tiles and macrotiles

- **Tiles are 32x32 pixels.** TE_SCREEN (0x0210) = (tiles down − 1) << 12 | (tiles across − 1).
- **Tiles are grouped into macrotiles**, a 2x2 or 4x4 grid over the target: TE_MTILE1/2 (0x0208,
  0x020C) and TE_MTILE (0x0214), with the ISP's copies at 0x0520-0x0528. Each macrotile side is
  rounded up to 4 tiles. Sony's driver chooses 4x4 from 0x4B000 pixels (307,200) and 2x2 below,
  or takes explicit counts from the render target's flags [fw: SceGpuEs4 render target creation].
  The grid also decides how the cores share the 3D: a 2x2 grid on a small target left one core
  with the busy quadrant ([isp.md](isp.md)) [dk: usse-rate].
- Each TE core writes its own region array (TE_PSGREGION_BASE, 0x021C in each core's bank) and
  tail-pointer cache (TE_TPC_BASE, 0x0220) [fw trace: ta-overlap].

### Binning

[dk: renders-h, ta-rules]
- **A primitive goes into a tile** when its bounding box (in sixteenths of a pixel, floor(min/32)
  to floor(max/32)) reaches the tile and no edge has all four of the tile's closed corners
  strictly outside it. Zero-area primitives go nowhere.
- **An edge lying exactly on a tile boundary also bins into the tile past it**, and that tile is
  then stored [dk: scaleaa-hang]. A plain half-open tile test gets these primitives
  wrong.
- **A tile no primitive reaches is skipped by the 3D**: no background, no load, no store, and
  its memory keeps its bytes ([isp.md](isp.md)) [dk: renders-h, full-screen].

## The split over the cores

**MASTER_MP_PRIMITIVE (0x4144)** decides how the four TE cores share a TA [hdr; dk:
te-split, crashes]:

| Bits | Field | Sony |
|---|---|---|
| 15:0 | SPLIT_THRESHOLD | 1000 |
| 16 | MODE | 1 |
| 17 | OMIT_OPT_WORDS | 0 |
| 18 | SPLIT_MODE | 0 |

- **A TA is cut into runs of SPLIT_THRESHOLD primitives** (a list's n/3, a strip's n − 2; not
  indices or vertices), the last run shorter. Run i bins on core (c + i) mod 4, c the core after
  the last run of the TA before; the next TA starts after its last run. Runs start inside draws
  [dk: te-split].
- **Each run's control streams start with the next PIM value** (4, 5, ...), and
  MASTER_VDM_PIM_STATUS's VALUE ends at 4 + runs ([parameter-format.md](parameter-format.md)).
- **Within one TA, a core that takes several runs keeps them all** in its tiles' streams.
- **DPM_ABORT_STATUS_MTILE (0x0720) bits 6:5** name the core of the DPM's last allocation.
- `0x1FFFF` (a threshold above any TA) bins every TA on one core.
- **SPLIT_MODE** (`0x503E8`) changes how the runs go to the cores in a way that was not decoded;
  its pictures are word-identical to one-core binning, it is the fastest setting (a 543-draw TA
  in 1150 µs against 1700-1840 µs with runs of 500 to one run), and it keeps the clipper lockup
  below away [dk: crashes].

### Several TAs into one scene

- **A TA can be appended to an open scene**: a second TA without the scene reset (no region
  header init, no DPM state clear, no free-list load) adds its primitives, and the 3D draws the
  union exactly [dk: renders-h].
- **The ISP draws appended TAs in the order they ran**, whichever cores they ran on
  [dk: renders-h].
- **The TE core moves on with every TA kick**, whatever scene it belongs to, and a scene reset
  does not restart it [dk: renders-h].
- **A TA on a core the scene already used replaces that core's region data in the tiles it
  touches**: the earlier TA's primitives there are lost. A scene holds at most four TAs before its
  3D, one on each core [dk: ctxsw-wrap].

## The clipper lockup

The SGX543's clipper can lock up its TE core. Sony's driver recognises it from the debug bus
("GPU may have been halted by a known clipper hardware bug") and restarts the GPU; the
hardware's errata list names BRN36513 for this revision [fw: SceGpuEs4; hdr]. A driver with no
recovery has to keep it from happening.

**What it looks like** [dk: clipper-planes, clipper, crashes]: the TA
never finishes; no MMU fault, no DPM event; every core's USE slots free; one core clocked (TA,
TE, MTE) and named by DPM_ABORT_STATUS_MTILE, its VDM on a batch the others have passed. On the
debug bus ([hangs.md](hangs.md)) the stuck core reads word 0x27 = 0xA230 (CLIP_EXEC, control and
TE stalled), against 0x12412 for an idle MTE, and sometimes word 0x25 (PERF_TA_2) with bit 4
(MTE_CLIP_BARY) and bit 7 (MTE_CLIP_STALL_BARY). Sony's classifier tests only word 0x25's bit 4
and misses the 0xA230 form [fw: SceGpuEs4 `0x8100A224`].

**What triggers it**, from a test program that floods the clipper with one kind of triangle, four
draws of 1024 a frame [dk: clipper]:

| Triangles | Result |
|---|---|
| inside the view; one or two vertices past the near plane; w through zero with x and y inside; three vertices at (0, 0, 0, 0); empty geometry-shader output | 120-150 s, no stop |
| one vertex past the guard band; axis-aligned quads at one w past the band | no stop |
| a projected scene crossing the near plane and the screen edges, as games draw it | no stop |
| **more than one vertex past the guard band, at different w** | locked up in 10-30 s |
| **positions no single projection makes** (x, y, z, w independent, w through zero) | locked up in 8-13 s, at any band width and every split setting |

**What keeps it away:**
- **No user clip planes.** A game's scene drawn with clip planes (to keep a viewport smaller than
  its buffer) stopped the GPU within minutes; without them it ran 300 s
  [dk: clipper-planes].
- **A guard band as wide as the stored coordinate range allows** ([above](#clipping)): the band
  widened to 3.9 and 6.3 times kept the 10-30 s case running 300 s [dk: clipper].
- **SPLIT_MODE.** Whether a core locks up depends on what it has clipped since its run of
  primitives started. A game's frame that locked one core at the same primitive every time, with
  runs of 1000 or 2000, ran clean with runs of 500, 1500 or 4000, with one run per TA, and with
  SPLIT_MODE; MODE clear, OMIT_OPT_WORDS, PSOCULL_DISABLE, the cull mode, the band's width, the w
  clamp and the near plane as a clip plane all left it locking [dk: crashes]. The
  frame's triangles alone, re-drawn, never locked: the run around them matters.

## Ending a TA

[fw trace: ta-overlap; dk: linux-sgx, first-render]
- **TA_FINISHED** (EVENT_STATUS bit 13) latches when the TA is done; each core's own bit and its
  clocks say when that core is ([events.md](events.md)). A one-triangle TA took 41 µs on
  average (95 µs at most) from its submission to its completion seen by the CPU
  [dk: triangle-events].
- **Sony's end of a TA**: clear TA_FINISHED; MASTER_DPM_PROACTIVE_PIM_SPEC (0x4800) = 0x1FFF;
  flush the vertex data master's SLC lines; MASTER_VDM_BATCH_NUM (0x4320) and VDM_BATCH_NUM
  (0x0320) each 1 then 0; TE_TPCCONTROL (0x0224) = 0x40000000 (flush the tail-pointer cache) and
  wait for TPC_FLUSH; clear it. Leaving the batch numbers unreset left two cores with no batch on
  the next TA [dk: linux-sgx].
- **A TA costs about 3 µs a draw**: 2000 draws in one pass took 6.1 ms of TA, about 170 bytes of
  parameter memory a draw [dk: draws-6].

The whole register sequence of a TA, from the scene reset to the kick, is in
[first-triangle.md](first-triangle.md).
