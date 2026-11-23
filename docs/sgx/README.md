# The PS Vita's GPU: SGX543MP4+ hardware reference

The PS Vita's GPU is an Imagination PowerVR SGX543MP4+: four SGX543 cores behind a master, at
physical address 0xE8400000. Sony's driver (SceGpuEs4) and graphics library (libgxm) hide it
completely; no public document describes it at the level of registers, memory formats and
instruction encodings. These files do, as far as it has been measured.

Everything here was established in one of three ways:
- **measured on a DevKit**: bare-metal probes that own the GPU with no OS, test programs under
  the Vita OS (through libgxm, or through a driver of our own), and frame replays of real
  workloads;
- **read from Sony's firmware**: the GPU driver and the microkernel it runs on the GPU,
  disassembled and decompiled, and traced while it runs in an emulator;
- **read from Sony's SDK** documentation and tools.

Each claim carries a tag saying which (below). Register and field names follow the SGX's
public hardware definition headers; where a name comes only from there and was never measured,
the tag says so.

## The parts

| Part | File |
|---|---|
| Register space, banks, identity, clocks, power-up and resets | [registers.md](registers.md) |
| Memory interface: MMU, faults, system-level cache, the units' caches, video memory | [memory.md](memory.md) |
| Events, kicks, the event timer and the host interrupt | [events.md](events.md) |
| The microkernel: Sony's firmware on the GPU, and writing one | [microkernel.md](microkernel.md) |
| Data masters and the data mover (PDS) | [pds.md](pds.md) |
| Shader cores (USSE): architecture, scheduling, costs | [usse.md](usse.md) |
| USSE instructions: encodings and measured behaviour | [usse-instructions.md](usse-instructions.md) |
| Tile accelerator (TA): vertex data master, MTE, TE, the split, the clipper | [ta.md](ta.md) |
| What the TA writes: region headers, control streams, vertex blocks | [parameter-format.md](parameter-format.md) |
| Parameter memory manager (DPM): pages, thresholds, out of memory, scene state | [dpm.md](dpm.md) |
| Image synthesis (ISP): visibility, depth, stencil, mask, ZLS, multisampling | [isp.md](isp.md) |
| Iterators and texture sampling (TSP) | [tsp.md](tsp.md) |
| Texture control words, layouts and formats | [textures.md](textures.md) |
| Pixel back end (PBE) and the end of tile | [pbe.md](pbe.md) |
| 2D unit (PTLA) | [ptla.md](ptla.md) |
| Ordering and completion, layer by layer | [sync.md](sync.md) |
| Sony's driver stack: libgxm, SceGpuEs4, the kick | [sony-driver.md](sony-driver.md) |
| Taking the GPU from Sony's driver and giving it back | [takeover.md](takeover.md) |
| One triangle, register by register | [first-triangle.md](first-triangle.md) |
| What hangs or faults the GPU, and how to read a stop | [hangs.md](hangs.md) |
| Measured costs | [performance.md](performance.md) |
| The experiments behind the tags | [evidence.md](evidence.md) |

## The GPU in one picture

```
             master (0xE8404000)
  ┌─────────────────────────────────────────────────────────────┐
  │ vertex data master: walks the draw stream, splits it over    │
  │ the cores; system-level cache; 2D unit (PTLA); MMU top;      │
  │ master event status                                          │
  └───────┬───────────────┬───────────────┬───────────────┬──────┘
          │               │               │               │
       core 0          core 1          core 2          core 3
  (0xE8408000)     (0xE840C000)    (0xE8410000)    (0xE8414000)
  each: PDS, USSE (4 pipes), MTE + TE (+ DPM client), ISP, TSP + texture unit, PBE
  core 0's USSE also runs the microkernel
```

A render is two runs over one target:

1. **Binning (the TA).** The vertex data master walks the draw stream. For each batch of
   indices the data mover (PDS) starts a vertex program on a shader core (USSE). The MTE turns
   the program's output into screen-space primitives (clipping, culling, the viewport), the TE
   sorts them into 32x32-pixel tiles, and both write into parameter memory, whose pages the DPM
   hands out. The cores share the work in runs of primitives.
2. **Shading (the 3D).** For each tile with something in it, the ISP decides visibility per
   sample on chip; the pixel data master starts the pixel programs for what is visible, fed by
   the iterators and texture reads the PDS issues; colour stays in on-chip registers. At the
   end of the tile an end-of-tile program tells the PBE where and how to write the tile to
   memory. The cores share the tiles.

Completions latch in event registers, which either start a program on core 0 (the
microkernel's way) or raise the CPU's interrupt 52.

## Conventions

- **Register offsets** are from 0xE8400000. 0x0000-0x3FFF is **bank 0**, 0x4000-0x7FFF the
  **master**, 0x8000 + n × 0x4000 **core n**'s bank. The same offset in bank 0 and in a core
  bank is the same register (`0x012C` and `0x812C` are both EVENT_STATUS). How the banks relate
  is in [registers.md](registers.md).
- **GPU addresses** are virtual, through the GPU's own MMU ([memory.md](memory.md)).
- **Instruction words** are 64-bit USSE words written as 16 hex digits, high word first;
  `hi` and `lo` are their upper and lower 32 bits. PDS words are 32 bits.
- **"A 0x…"** is an instruction index in Sony's microkernel program A ([microkernel.md](microkernel.md)).
- Sizes: KiB and MiB are powers of two; a page is 4 KiB unless said otherwise.

## Evidence tags

| Tag | Meaning |
|---|---|
| `[dk: NAME]` | Measured on a DevKit; NAME is an experiment in [evidence.md](evidence.md) |
| `[fw: …]` | Read from Sony's firmware: a microkernel instruction index, or a driver or library function |
| `[fw trace: NAME]` | Sony's unmodified firmware traced in an emulator: what it writes and in what order, not hardware timing |
| `[sdk: …]` | Sony's SDK documentation or tools (GPU User's Guide, libgxm Overview, psp2cgc, psp2shaderperf) |
| `[hdr]` | A name or field position from the SGX hardware definition headers, not measured |
| `[inferred]` | Fits every measurement, but not shown directly |
| `[open]` | Not measured |

The hardware measured is a PDEL DevKit running firmware 3.65. Its GPU reads CORE_ID
0x01174403 and CORE_REVISION 0x00020106 (2.1.6) [dk: takeover]. A few findings come
from retail units and say so.

## Sources

- Sony's firmware: SceGpuEs4 (the kernel driver), SceGpuEs4Init (which carries the microkernel),
  libgpu_es4 and libgxm_es4 (user mode), SceGpuEs4CoreDump, from the 3.65 DevKit and CEX
  firmware (the driver binaries are byte-identical between the two).
- Sony's SDK: GPU User's Guide, libgxm Overview and Reference, the USSE and hidden surface
  removal tutorials; psp2cgc (the Cg compiler) and psp2shaderperf (its disassembler).
- Vita3K's USSE instruction tables, as a cross-check of encodings.
- The SGX's public hardware definition headers, for register and field names.
- The community Vita wiki, for the physical memory map and the power and clock calls.

Programs whose results are quoted: a bare-metal SGX probe; a Vita OS test program that goes
through libgxm; a GPU driver of our own that takes the GPU from SceGpuEs4 (the test driver), its
test program and a frame replay player; and games whose GPU work runs on the test driver, with
the frames the replays recorded. [evidence.md](evidence.md) lists every experiment.
