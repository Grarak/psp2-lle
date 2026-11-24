# Measured costs

What the SGX's work costs, as measured on the DevKit through libgxm and through a driver of our
own (the test driver). GPU clock 222 MHz unless said.

## Counters

The EMU counters (0x0E80-0x0E98, 0x0EB4-0x0EC8) exist in the master and in every core
[hdr; dk: usse-rate]:
- **3D_CYCLE (0x0E90)** per core: its delta over a render is the core's busy cycles, which shows
  how evenly the cores shared it. With a 4x4 macrotile grid every core's count runs to within
  6% of the fullest's in passes of 17,000-32,000 triangle pieces: the cores stay busy to the
  pass's end [dk: pipe-use];
- **FINAL_3D_CYCLE (0x0E98)**: 5,681,102 cycles over a 25.59 ms render, 222 MHz;
- **MEM_STALL (0x0EC4)**: 20-37k cycles a pass against about 3.6M cycles of 3D: memory was not the
  limit;
- **EMU_MEM_WRITE** counts the USSE's stores (a run of 17 stores adds 0x11)
  [dk: store-routing].

**The performance counters** (eight a core, EUR_CR_PERF_COUNTER0-7 at 0x0044-0x0060 of each
core's bank) count what the select words name: PERF0-3 (0x0090-0x009C of each core's bank)
hold two selects each, a group in bits 6:0 and 22:16 and a signal in bits 12:8 and 28:24.
Sony's driver sets them for Razor: EUR_CR_PERF (0x0040) = 0xFF and a pulse of 0x0E80 clear
them, PERF_DEBUG_CTRL (0x0078) = 1 enables, the four select words go to each core, then
EUR_CR_PERF = 0 [fw: SceGpuEs4 0x81005E68 case 3] ([sony-driver.md](sony-driver.md)). The same
writes from a driver of our own count around a render, read as deltas [dk: pipe-use]:

| Select (group, signal) | Razor's name [sdk: razor_hud.h] | What a count is |
|---|---|---|
| 1, 0 | USSE processing | **3.8 fragment-instructions** (3.79-3.88 over four passes whose fragments and instructions were known, 17 to 48 million fragment-instructions): times 3.8 it is the work a pass ran, over 16 pipes' clocks the pipes' use. A 960x544 quad counted 144,893 with one ALU instruction a pixel and 404,979 with three; the phase marker and its NOP did not show [dk: android-texcost] |
| 0x2C, 1 | rasterised pixels before hidden surface removal | a triangle's piece in a tile, rasterised |
| 0x2C, 0xF and 0x2C, 0xA | rasterised output pixels, samples | a piece sent on to be shaded (equal without multisampling) |
| 0x64, 0 and 0x44, 0 | dependent and non-dependent texture read requests | **both count the reads the PDS issues, one a pixel pair**: 261,888 over a 960x544 quad (356,352 when 4096 quads tile it), the same in both; a program's own reads (SMP) count 0 in either [dk: android-texcost] |
| 0, 0 | | TA clocks |
| 0, 0x18 | | a per-render count, equal on every core (12,957 where the tiles held 16,900 pieces) |

The counters' SUM_MUX bits (EUR_CR_PERF 15:8) changed no count.

EUR_CR_TIMER is in [registers.md](registers.md).

## Shading

[dk: usse-rate, texperf, frame-costs, fragment-costs]

| Load | Rate |
|---|---|
| a 128-instruction dependent chain, opaque 960x544 | 14.7 fragment-instructions a clock (92% of one a pipe a clock on 16 pipes); 14.25 at 111 MHz |
| the same, eight additive layers | 11.9-12.6 a clock |
| blended layers on a 240x400 target | 9.8-10.5 a clock |
| a 73-instruction program over 192,000 pixels | 0.28 ns a pixel-instruction, issue-bound |
| a 60-instruction blur over 6000 pixels | ~0.65 ns a pixel-instruction |
| 8 → 64 multiply-adds a layer | 0.32 ns a pixel-instruction |

- **SKIPINV** clear costs 21-24% under blending and overdraw, nothing when opaque.
- **Temporaries**: 40 against 4 cut a dependent chain to a quarter; eight blended layers cost 388 µs
  with 0 and 802 µs with 32. An opaque layer does not notice ([usse.md](usse.md)).
- **A texture read the PDS issues costs nothing beyond the draw's rate** under libgxm, whatever
  its layout, format, size, blend or declared registers; three cost no more than one in a small
  pass [dk: texperf, texperf-scenes]. Those reads were F16 (`tex2D<half4>`) and libgxm's plain
  rectangle cost 4.3 ns a pixel.
- **Its conversion does cost, at a faster pass's rate.** A 960x544 quad's 3D took 81.1k cycles a
  frame in a plain colour and, with one issued read of a 256-texel-square U8888 texture as the
  colour, 98.4k converted to F16 (two words), 98.2k unconverted (one word) and 139.6k converted to
  F32 (four words): the F32 read costs over three times the others. Over 4096 quads tiling the
  same target 138.2k against 198.7k; with a second, dependent read 231.8k against 276.4k. A pass
  bound by its program (a texture times a colour: three ALU instructions a pixel) did not change
  [dk: android-texcost].
- **Varyings iterated in 2D** where they are texture coordinates (S and T, two words) rather than
  4D: 2% less 3D for a lone coordinate, 21% for a coordinate beside a 4D colour, nothing for
  passes bound elsewhere [dk: android-texcost].
- **Program switches** between layers cost nothing; sixteen programs interleaved in a tile cost
  0.5% more than one.
- **Writing depth from the program** (depth feedback) cost a W-buffered pass 36-42 ms against 13 ms
  with the TA's W depth [dk: wbuffen-game]; killing pixels in full-screen overlays cost
  5% against giving them alpha 0 [dk: kill-cost].
- **Primary attributes and temporaries together size a task** ([pds.md](pds.md)): cutting a game's
  heavy programs from 18 to 14 primary attributes took its scene from 96% to 100% speed
  [dk: lit-registers].

## Renders and their fixed costs

| What | Time |
|---|---|
| a one-triangle 64x64 render, submission to completion | TA 41 µs, 3D 44 µs on average [dk: triangle-events] |
| two rectangles over 960x544 | TA 555 µs, 3D 1.83 ms [dk: full-screen] |
| 2000 draws in one 960x544 pass | TA 6.1 ms (about 3 µs and 170 bytes of parameter memory a draw), 3D 3.2 ms [dk: draws-6] |
| a 543-draw TA | 1150 µs with SPLIT_MODE, 1700-1840 µs with runs of 500 to one run [dk: crashes] |
| **a libgxm scene, any size** | **about 500 µs**; above that a full-target layer costs 2.5-2.7 ns a pixel [dk: texperf-scenes] |
| a render of the same shapes driven directly | 53-177 µs [dk: texperf-scenes] |

- **A light render costs its store.** A tile's store is 4 emits (one LINEAR emit from each task),
  about 4 µs; storing x-first 8x8 tiles ([pbe.md](pbe.md)) takes 32 emits, about 37 µs a tile.
  One quad over 256x128: 157 µs stored as x-first tiles, 43 µs (1.3 ns a pixel) as one LINEAR
  emit a tile
  [dk: eot-task, frame-costs].
- **Loads are cheap**: loading a pass's colour (a texel a pixel) was a tenth of a light pass; a
  depth load cost nothing measurable (a 629 µs pass, 628 µs without either load; a game's frame
  within 1.5% with and without its loads) [dk: stage-2d, fragment-costs].
- **Hidden surface removal works only inside one render and only for opaque geometry**: a frame
  split over more renders pays the stores and loads and loses the overdraw rejection.
- **The core balance follows the macrotile grid**: 81% balanced with a 2x2 grid on a 240x400
  target, 95% with 4x4, which was 8.4% faster ([isp.md](isp.md)) [dk: usse-rate].

## The 2D unit

- Behind the 3D, encoding a pass into x-first tiles cost about 60 µs a pass and 3.5-5 ns a pixel
  [dk: frame-costs].
- **A 2D operation on memory the queued 3D uses drains the 3D**: about 80 µs of 3D idle an
  operation ([ptla.md](ptla.md)) [dk: stage-2d].

## The microkernel and the CPU

| What | Cost |
|---|---|
| a KICK2 to a program's marker, empty body | 18 µs [dk: mk-probe] |
| one task alone, an instruction | 0.2-0.27 µs; a register read 1.1 µs; a memory load 2.4 µs |
| a register write, four threads in parallel | 55 ns (the register bus) |
| a one-triangle render as a compiled job list on core 0 | 365-400 µs kick to end, against 264-272 µs driven from the CPU's interrupt handler [dk: mk-probe] |
| an SLC flush and invalidate from an interrupt handler | 3.7 µs on average, 28 µs at most [dk: host-irq] |
| a kernel thread's `ksceKernelDelayThread(20)` | about 220 µs [dk: frame-costs] |
| CPU reads of CDRAM | about 100 MB/s, however read [dk: cmdlist-render] |

The microkernel buys no speed for a render: it buys the CPU time the lists would take
([microkernel.md](microkernel.md)).
