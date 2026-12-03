# The shader cores (USSE): architecture, scheduling and costs

Each of the four cores has a USSE, the programmable unit that runs every vertex, pixel and
end-of-tile program, and on core 0 the microkernel. This part describes how it holds and runs
tasks; the instructions are in [usse-instructions.md](usse-instructions.md).

## Pipes, tasks and instances

- **Four pipes a core.** Each schedules its own tasks: 16 slots, up to 4 active, taken round
  robin every clock. A task that waits (for an instruction cache miss, a load or texture read,
  a branch condition) is descheduled and gives way [sdk: GPU User's Guide, ch. 4].
- **A task covers instances**: one per pixel for a pixel task (2x2 blocks of them), one per
  vertex for a vertex task. The DMS words set how many a task holds ([pds.md](pds.md)).
- **A 32x32 tile's four 16x16 quadrants run on the four pipes.** A value a task leaves in its
  pipe's SA shows in exactly one 16x16 block of each tile [dk: first-render].
- **Slots.** USE<n>_DM_SLOT (pipes 0-3 at 0x0AA4, 0x0AA8, 0x0B80, 0x0B84) holds two bits for
  each of the pipe's 16 slots: the data master of the task in it (0 vertex, 1 pixel, 3 event) or
  2 when free. 0xAAAAAAAA is an idle pipe; a stuck event task shows as 0xAAAAAAAB
  [fw: SceGpuEs4CoreDump; dk: resident, widescreen]. A task reads its own slot
  from special register g22 (SLOTNUMBER) [fw: program A].
- **Service counters.** USE<n>_SERV_VERTEX, _SERV_PIXEL and _SERV_EVENT count the tasks started
  for each data master and pipe (16 bits, wrapping); bit 16 (EMPTY) is set when no task of that
  kind waits for the pipe [fw: SceGpuEs4 `SGXCheckLockup`; dk: sgx-mark]. A vertex
  counter left non-empty after a reset leaves the next TA hung ([registers.md](registers.md)).

## Registers

| Bank | Scope | |
|---|---|---|
| temporaries (r) | the task | taken from the unified store as the task's DOUTU declares |
| primary attributes (pa) | the task | its inputs: what the PDS wrote, iterators, texels ([pds.md](pds.md)) |
| secondary attributes (sa) | **the pipe** | constants a secondary program loaded |
| outputs (o) | the pixel | the tile's colour on chip (below) |
| internal (i0-i3) | the instance, until it is descheduled | fast; see below |
| special and global (g) | the core, the task | PIPENUMBER, SLOTNUMBER, CORENUMBER, the end of tile's position ([pbe.md](pbe.md)) |
| constants | | 0, 1, 2, 0.5 and other fixed values ([usse-instructions.md](usse-instructions.md)) |

- **The unified store is 3328 registers a core** [hdr], from which the temporaries, the primary
  attributes and the output partitions are taken. libgxm's task sizing leaves 0x900 of them to
  tasks once 8 output partitions of 128 are set aside ([pds.md](pds.md)) [fw: libgxm].
- **SA is per pipe.** A draw's secondary program runs on each pipe that shades the draw, and a
  value written there stays on that pipe until the next load: a pixel sees only values written
  by earlier pixels of the same quadrant position [dk: usse, resident].
- **Internal registers do not survive a deschedule**: a load's or texture read's wait, a branch,
  a label, a phase boundary, and in pixel tasks the boundary after the instruction that follows
  a dual-issue word, which no NOSCHED bit guards ([usse-instructions.md](usse-instructions.md))
  [dk: usse-internal-w]. A program that kept them live across a load's wait drew exploded
  vertices [dk: console-runs]. Sony's compiler never keeps them live across those
  points, and sets them afresh after each wait [sdk: psp2cgc's output].
- **GLOBCOM0-15 (0x0B40-0x0B7C)** are the only registers all pipes of a core share. They hold 8
  bits. One latch per core holds the last GLOBCOM write's low 14 bits: the first read of that
  register (by the USSE or the CPU) returns the 14 bits and empties the latch, even in a later
  task; a write to another GLOBCOM register replaces it [dk: cp-open,
  baremetal]. Sony's microkernel uses GLOBCOM1 as the count of its task monitor
  and GLOBCOM15 in its cache invalidate handshake [fw: program A].

### The output registers: pixel-local storage

- **A pixel program's o registers are the tile's colour, on chip.** They hold the pixel's current
  colour when the program starts, and what is in them at the end is the new colour
  [sdk: GPU User's Guide, psp2cgc `__nativecolor`]. Blending, colour masks and logic operations
  can therefore read the colour in place with no memory traffic: a translucent draw's program
  read exactly the background or the blends before it, in 442,368 of 442,368 bytes
  [dk: draws-5].
- **Under an opaque draw they hold nothing written in the tile.** The ISP removes what is
  hidden, the background object included, and the programs read earlier renders' leftovers,
  which changed between runs [dk: draws-5].
- **The output buffer is not cleared between renders**; a value read before anything in the
  render wrote it is stale [dk: pbe-emits].
- **Wider pixels**: with DOUBLE_PIXEL_PARTITIONS (0x0148) = 1 an o register holds a 64-bit pixel
  and a tile takes twice the partitions ([pbe.md](pbe.md)) [dk: pbe-emits].
- Whether a pixel program may address another pixel's o registers was not measured [open].

## Code

- **Sixteen code bases** USE_CODE_BASE_0-15 (0x0A0C + 4n) [hdr]. A base holds a GPU address
  >> 6, with the data master in bits 27:26 (the pixel data master's base reads
  `(address >> 6) | 1 << 26`) [dk: first-render; fw: SceGpuEs4Init]. A program address is a
  20-bit instruction index (8-byte units) from the base its DOUTU names
  ([pds.md](pds.md)).
- **Writing a code base from a USSE program needs the supervisor call**
  ([microkernel.md](microkernel.md)).
- **The code cache** keeps a line that has run, and the code is fetched through the SLC
  ([memory.md](memory.md)): new code at an address that has run needs USE_CACHE written and an
  SLC flush and invalidate. With the invalidates, a program rewritten before every frame ran its
  new words in every pixel of 600 frames on all four cores; without them every pixel ran frame
  0's [dk: draws-7, mk-sv-temps].
- **No instruction cache limit was found**: eight layers cycling over eight copies of a
  194-instruction program (about 12 KiB of code), and 999 sprites interleaving sixteen copies of
  a 98-instruction program in each tile (about 16 KiB), cost at most 0.5% more than one copy
  [dk: texperf].

## Running pixel programs

### Phases and discarding pixels

A program can run in phases: a PHAS instruction names the next phase and how it runs (per pixel,
selective, or per sample; what it waits for). An END inside a first phase ends that phase, not
the program; the result comes from the last phase [fw: libpaf's programs; dk: console-runs].
How the ISP treats a program that kills pixels, and the phase rules, are in
[usse-instructions.md](usse-instructions.md) and [isp.md](isp.md).

### SKIPINV

The skip-invalid bit skips a task's instances whose pixels are not covered. Without it the pipes
execute them: clearing it on a 128-instruction chain changed nothing on an opaque full-screen
rectangle and cost 21-24% under blending and overdraw [dk: usse-rate]. Sony's compiler
sets it on every instruction except those whose results reach the coordinate of a texture read
that computes its level of detail from its 2x2 neighbours, which need all four instances
[sdk: psp2cgc's output]. **A texture read takes the bit too where it needs no neighbour**: on
reads point sampled from a one-level texture (19 a pixel in a lit scene of small triangles) it
cut the scene's 3D time 4.2%, eight games' pictures unchanged [dk: lit-scene-costs].

**The bit is per instruction, and a value one instruction computes skipped is stale for the next
that does not skip.** IMAE's (`mad.i32`) is bit 55, which Vita3K's table leaves as a don't-care
(the DDK's EURASIA_USE1_SKIPINV, as in the other integer forms). With it set on the `mad.i32` that
added a load's offset to its base and clear on the load (an invalid instance kept for a loop's
branch), the invalid instances loaded through a register holding only the packed index: two of
the four cores faulted at page 0 (data cache requestor, bit 10) and the job never ended; the same
bit on both, every case was right [dk: Linux psp2sgx unitest uni1-uni8, 2026-11-26].

**In a per-sample run an invalid instance must skip every instruction that writes a register.**
An invalid instance there has no registers of its own: a program that cleared the bit on a
derivative's sources (Sony's placement, above), or on IMA32 (whose bit 55 is SKIPINV too), wrote
into other instances' temporaries, and their later store went to the value found there. The
GPU stopped on data-cache faults at page 0, a float constant of the program, or another page, in
anything from one run in three to every run. With the bit on every instruction, no run stopped in
45 [dk: Linux psp2sgx gltest msl:d and msl:s, dEQP sample_qualifier, 2026-12-03]. A derivative
beside an uncovered sample then reads that instance's stale value.

### Task sizing and partitions

- The DMS words decide how many tasks fit ([pds.md](pds.md)).
- **DMS_CTRL (0x0A74)** grants vertex and pixel work their unified-store partitions; its reset
  value grants none and the TA never finishes. Sony writes 0x0D208200 before a TA and 0x0E208200
  before a 3D [fw trace: ta-overlap; dk: linux-sgx].

## What a program costs

[dk: usse-rate, texperf, frame-costs, fragment-costs]

- **The issue rate:** a 128-instruction dependent chain over an opaque 960x544 rectangle ran 14.7
  fragment-instructions a clock: 92% of one instruction a pipe a clock on 16 pipes. At 111 MHz it
  was 14.25: the USSE, not memory, is the limit.
- **Per pixel:** about 0.28-0.33 ns a pixel-instruction across the four cores for long programs
  (an issue-bound background program: 4.07 ms for 192,000 pixels at 73 instructions). Short
  programs cost about twice that a pixel-instruction (a 100x60 blur on a 128x64 target: ~0.65 ns),
  their fixed costs per tile and pass showing.
- **Blending and overdraw** cost 20-30% of the rate (fragments of one pixel run in order), small
  targets more: a blended 240x400 target ran 10-10.5 a clock.
- **Declared temporaries limit the tasks in flight.** On the dependent chain 40 temporaries ran
  at a quarter of 4 temporaries' rate (2.56 against 10.5). An opaque layer hardly notices
  (0-64 temporaries within 0.11 ns a pixel), but stacked blended layers do: eight blended layers
  cost 388 µs with 0 temporaries and 802 µs with 32. Each layer's tasks wait for the layer below
  at each pixel, and fewer tasks in flight hide less of that wait.
- **More than 64 temporaries in a vertex program: not shown to work.** The USSE's temporary
  bank is 128 registers (`EURASIA_USE_TEMPORARY_BANK_SIZE`) and the DOUTU temp count field
  reaches past it, but the one vertex program run with more than 64 (a transform feedback
  program of 19 live quads, psp2sgx with its class raised to 128) left the process with a
  SIGSEGV at an unmapped pc, memory corruption from its writes the likely cause, not proven
  [dk: fix6s]. psp2sgx keeps vertex programs within 64.
- **Primary attributes count like temporaries** in a task's size ([pds.md](pds.md)): a game's heavy
  lit programs had 18 PAs and so 4 tasks a pipe whatever their temporaries
  [dk: lit-registers].
- **Latency is hidden only with tasks in flight.** A texture read the PDS issues before the
  program starts costs nothing beyond the rectangle's rate, whatever the layout, format, size,
  blend or declared registers ([tsp.md](tsp.md)) [dk: texperf].
- **In a lit scene of small triangles a word costs the same whatever it depends on.** Padding
  every fragment program of such a scene (about 200 words a program) with 32 words cost 21%
  whether each word read the one before, none read another,
  or the words carried no NOSCHED; NOSCHED on every word of every program changed nothing
  (0.7%). A no-op costs almost nothing in a short program and 0.68 of an arithmetic word in a
  run of more than about 45 (0.43 for 32 at the start of a long program)
  [dk: lit-scene-costs].
- **A dependent read costs about a word and its wait about another**: 13 more point-sampled
  reads a program cost as much as 13 words, their 13 waits as much again; a wait with nothing
  pending cost 0.4 of a word (programs of 8 to 10 reads and 5 to 7 waits)
  [dk: lit-scene-costs].
- **The same scene by registers a pixel**, its programs replaced by as many no-ops (10 to 18
  primary attributes; the temporaries declared): 2 temporaries 101.6 ms, 8 104.8, 16 105.5,
  24 109.7, 32 111.0, 48 119.7, 64 127.6. With their real words and their own 28 to 32
  temporaries the programs took 133.7 ms, and 156.6 with 64 declared: the words' places in
  the pipes are most of the time, what they compute about a fifth [dk: lit-scene-costs].
- **An F16 instruction costs what an F32 one does.** The 128-instruction chain of VMAD2s with
  their F16 format bit set ran 12.59 fragment-instructions a clock against 12.67 as compiled
  (F32), and 5.09 against 5.19 with a lit program's 24 primary attributes and 36 temporaries
  declared: F16 saves words and registers only where it needs fewer of them
  [dk: usse-f16].
- **Triangle size alone costs nothing down to 8 fragments a triangle.** A 240x400 target
  covered once by opaque quads of 32, 16, 8 and 4 pixels a side ran the 128-instruction chain
  at 12.7-13.5 fragment-instructions a clock, quads of 2 pixels at 10.0. With 24 primary
  attributes and 36 temporaries declared the quads of 8 pixels and more ran at 4.1-5.1 and the
  smaller ones as before: a small triangle's tasks hold fewer blocks than the task size allows
  [dk: usse-small].
- **A game's lit scene uses about a third of the pipes.** By the USSE's performance counter
  ([performance.md](performance.md)) two games' scene passes (240x400, 17,000 and 32,000
  triangle pieces, programs of about 200 words) ran 36% and 38% of 16 pipes' clocks, their
  full-screen passes 58-78%: a word costs each fragment about 2.7 slots in the scenes and 1.3
  full-screen. What takes the rest, as far as it was separated: punch-through fragments' words
  at about 4 slots ([isp.md](isp.md)); the registers a pixel (2 temporaries declared in place
  of 28-36 took 8-10% off a pass, the PDS's iterators and reads gone as well another 10-13% of
  the padded work, the pipes' use then 52%); and a tile's four quadrants unevenly filled,
  each on its own pipe (a factor of 1.24 if a tile waits for its fullest quadrant, from the
  scene's fragment counts a pixel). With every fragment counted (every draw translucent, one
  fixed load, 2 temporaries, no iterators) a fragment-instruction took 1.58 slots, where the
  same load on an evenly covered target takes 1.2 [dk: pipe-use, usse-small].
- **Program switches between layers cost nothing measurable**, and a scene's time does not carry
  the USSE work of the heavy scene before it (2.6%) [dk: texperf].
- **The clock:** 222 MHz during renders, not lowered while the USSE works
  [dk: usse-rate].

One task alone, the microkernel's case, is in [microkernel.md](microkernel.md).
