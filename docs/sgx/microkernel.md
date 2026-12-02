# The microkernel

The SGX runs its own job scheduler: short USSE programs on core 0, started by events
([events.md](events.md)). Sony's driver ships one; a driver that replaces Sony's needs one of
its own, or has to drive every step from the CPU's interrupt. This part describes Sony's from
its code, then what the hardware gives a microkernel, as measured.

## Sony's microkernel

### Where it lives

Two USSE programs stored in the clear in SceGpuEs4Init's data segment [fw: SceGpuEs4Init]:

| Program | Size | Placed at (GPU) |
|---|---|---|
| A | 0xFA78 bytes, 8015 instructions | 0x14000000 |
| B | 0x2C28 bytes | 0x14010000 (index 0x2000) |

Both run from code base 15 (USE_CODE_BASE_15, 0x0A48). SceGpuEs4Init patches addresses into
placeholders (A+0xD10, 0xD20, 0xD28, 0xD68, 0xD70, 0xDF0, 0x1BF0, 0x7500, 0x79B8, 0x79D0; B+0x70).
Program B repeats stretches of A, but its job-emitting placeholders are never patched, so A is
the live copy [fw: SceGpuEs4Init]. The code lives in `SceGpuKernelDevMem`, mapped VALID |
READONLY [fw trace: takeover].

Instruction indexes "A 0x…" below are A's. Every instruction decodes with Vita3K's tables and
Sony's psp2shaderperf; the firmware-only forms are in [usse-instructions.md](usse-instructions.md).

### The start chain

1. **Core 0's boot program**, at EVENT_OTHER_PDS_EXEC from the init script, starts A 0x1A2 with
   8 temporaries. The first EVENT_KICK2 runs it whatever IR0 and IR1 hold.
2. **A 0x1A2** emits two tasks of an attribute loader, persistent on pipes 0 and 1 (sidebands
   0xC43 and 0x1443), then the dispatcher installer.
3. **The attribute loader** DMAs 63 words of the driver's control block (the "TA3D block",
   0x174 bytes) into the task's attributes; persistence makes them pipes 0's and 1's secondary
   attributes sa0-sa62 ([pds.md](pds.md)). sa1 is the host control block's address.
4. **The installer (A 0x1BA)** writes the real dispatcher into core 0's EVENT_OTHER_PDS_EXEC
   (0x8A68, data size 6), runs the initialisation routines, and sets BIF_BANK0 through the
   supervisor call.
5. **The dispatcher** copies IR0 and IR1 to pa0 and pa1 and starts:

   | Event (IR1 without the kick pointer, IR0) | Entry |
   |---|---|
   | IR1 SWEVENT (a host kick) | A 0x006, the general handler |
   | IR0 PTLACOMPLETE alone | A 0x1D9E |
   | IR1 ISPBREAKPOINT, IR0 MP3DMEMFREE or MPPIXENDRENDER | A 0x15F6 |
   | IR0 MPTAFINISHED alone | A 0x06B0 |
   | IR0 MPTATERMINATE, MPGBLOUTOFMEM or MPMTOUTOFMEM | A 0x11FE |
   | anything else (the timer among them) | A 0x006 |

[fw: SceGpuEs4Init's PDS programs, program A]

Bank 0's own event program copies IR0, IR1 and the TA3D block's address into pa0-pa2 and starts
program B at 0x2000, which makes one supervisor call. Cores 1-3's vector is a bare `phas.end`
(B 0x200E) [fw: SceGpuEs4Init]. Which events and cores this program serves was not settled
([events.md](events.md)) [open].

### How a run works

[fw: program A; instruction counts fw trace: ta-overlap]

- **A run is short and never waits for a render.** Its only loops are hardware handshakes that
  end within a few reads: a DPM state request, an SLC request, a cache invalidate, the data
  mover's readiness before an `emitpds`. A TA's end and a render's end arrive as new events
  and start new runs.
- **A 0x006 sorts the event bits** (IR1 0x20, 0x40; IR0 0xC, 0x360, 0x10, 0x1000, 0x2), does what
  must happen inside the event (for a TA's end, read the DPM's page count), and **posts work**
  through A 0xF2A: it ORs a work bit into a pending word in memory and, if the bit is new,
  emits a task of the task-demultiplexer program with the bits as its IR0. The posting run then
  ends.
- **One task entry per unit:**
  - A 0x06C2, the TA: completes the finished TA, starts the next queued TA (`VDM_START`, A 0x0C7D);
  - A 0x161A, the 3D: completes the render, starts the next (`ISP_START_RENDER`, A 0x157D,
    0x179D, 0x1AF0, 0x1C87);
  - A 0x1DAC, the 2D unit: clears TWOD_COMPLETE, sets the 2D clock back to automatic, raises
    SW_EVENT for the host, starts the next transfer.
- **The common tail (A 0x013B) is the scheduler:** it looks at each unit's queue heads and posts
  the units with queued work.
- **State lives in memory and the secondary attributes:** sa8 (2D), sa9 (TA), sa10 and sa11 (3D),
  the queues in the TA3D block. No thread holds state between runs.
- **Registers are written from values in memory.** 490 immediate-address `str`s in A, each value
  loaded from the command or the TA3D block: about 11 instructions and 1.5 data fences a register
  write. A full TA kick writes about 78 registers, a 3D kick about 80.

| Run (traced, the shell drawing) | Instructions, mean / longest |
|---|---|
| TA kick task | 396 / 1066 |
| end of render, with the next 3D kick | 1075 / 1358 |
| 3D kick task | 240 / 888 |
| TA finished | 403 / 431 |
| host kick | 191 |
| timer (1 ms) | 79 |

### The TA runs over the 3D

In a trace of the Vita OS booting and drawing, 1115 of 1401 TA kicks came while a 3D was in
flight, and every one of those TAs finished before that 3D [fw trace: ta-overlap].
During a 3D the microkernel writes only:
- the TA's registers and the vertex code base's neighbours;
- the broadcast cache invalidates (0x0810, 0x0808, 0x0A08), PDS_INV0 and PDS_INV_CSC;
- the vertex and all-data-master SLC requests;
- the clock gates on (0x0004 = 0x0A8A4A6A).

It keeps these for between one 3D's end and the next 3D's kick: the clock gates' return to
automatic, the ISP2 reset pulse, the TSP parameter cache (0x043C), PDS_INV1, BIF_3D_REQ_BASE,
BIF_ZLS_REQ_BASE and the pixel SLC requests. The DPM's TA free list is loaded once, at
initialisation ([dpm.md](dpm.md)).

### The supervisor call

Some registers take a write from a USSE program only in supervisor mode: **the code bases,
SOFT_RESET and BIF_BANK0** [dk: mk-jobs]. Sony writes them only this way: SOFT_RESET
(register index 0x20), BIF_BANK0 (0x31E) and each core's code base (A 0x01E5-0x01F4)
[fw: program A].

- **USE_SPRV (0x0BA0 in each core bank)** holds the supervisor vector: core 0's 0x37A, cores
  1-3's 0x200E [fw: SceGpuEs4Init].
- **The helper (A 0x11DE)** saves r24-r26 into sa40-sa42 and the link and p0-p3 into r29, then
  executes `sprvv.end`.
- **Core 0's vector (A 0x37A)**: if sa40 bit 0 is set, `str [sa41 × 4] = sa42`; then `phas.end`,
  whose next-phase field SceGpuEs4Init patches to the instruction after the helper's `sprvv`
  (A+0x1BF0 |= 0x11E8). The helper restores the predicates and link from r29 and returns.

Measured from a task of our own [dk: mk-jobs, mk-sv-temps]:
- a plain `str` to USE_CODE_BASE_n, in bank 0 or a core's bank, leaves the register unchanged
  on every core; through the helper and vector each core takes its value, inside `lock #7` too;
- the vector returns through its `phas.end`'s next-phase field: with 0 there the thread went on
  at index 0;
- the vector does not see the calling task's secondary attributes (it read 0x2C000000,
  0x318A0000, 0x34E53454 where the task had written 1, an index and a value): pass the register
  and value through memory. Sony's own tasks run in the attributes its loader set up, which the
  vector does see;
- the caller's temporaries survive the call: 124,966 calls with r0-r25 stored before and compared
  after, none changed.

### The host interface

[fw: SceGpuEs4; details in [sony-driver.md](sony-driver.md)]

- **The kernel's command buffer**: 256 commands of 32 bytes, a write and a read offset in memory.
  The driver writes a command, bumps the kick counter and writes EVENT_KICK.
- **Command types**: 0 TA (a render), 2 2D, 3 POWER, 4 CONTEXTSUSPEND, 5 CLEANUP, 6 GETMISCINFO,
  7 PROCESS_QUEUES. The first command is the misc-info request: the microkernel answers with
  CORE_REVISION, CORE_ID and its own build words (A 0x150-0x16C).
- **The host control block** (0x84 bytes): word 0 the init status (bit 0 set by the microkernel
  once running; the driver polls it 500 ms after its first kick), word 1 the power status, words
  3 and 4 the lockup counts, word 5 the watchdog's sample rate (100), word 6 the timer clock
  (111000), word 8 the interrupt flags.
- **Completion**: after a TA or 3D the microkernel flushes the data master's SLC lines, stores
  the command's {address, value} status pairs (A 0x0794-0x07A0 after a TA, A 0x09F3-0x09FF after
  a 3D), stores the interrupt flags, fences, and raises SW_EVENT ([sync.md](sync.md)).

### Power-off and resume

A POWER command (A 0x8A-) marks the request, waits until its pipe's event service queue reads
EMPTY, stores sa0-sa42 back into the TA3D block (A 0x6A5-0x6AC), writes host control word 1 =
0x1C and idles. On resume the boot program's attribute loader brings the words back, so the
queue heads in sa20-sa22 survive the domain's power-off [fw: program A]. The store uses a
register offset, which counts in words like an immediate one [fw: program A].

### The watchdog

The 1 ms timer task (A 0x059A-0x05CE) keeps a count per unit. Every 100 ticks it computes the
unit's signature, an XOR of registers that move while the unit works [fw: program A]:

| Unit | Signature |
|---|---|
| TA | each core's USE0-3_SERV_VERTEX counts, 0x0900-0x090C, the DPM page count (0x0724 high half), 0x4334 |
| 3D | each core's USE0-3_SERV_PIXEL counts, ISP_STATUS2 (0x04E4), ISP_FPU/PRECALC/EDGE/TAGWRITE_CHECKSUM (0x0910-0x091C), PBE_PIXEL_CHECKSUM (0x0924) |
| 2D | MASTER_PTLA_REQUEST |

A signature equal to the last one enters A 0x042F: it marks the render's status, counts a
lockup, sets interrupt flag bit 0 (hardware recovery), raises SW_EVENT and parks the thread at
A 0x0F12 (`lock #0` taken twice: a thread that holds the mutex waits on itself for good). A
render's kick (A 0x1AC0-0x1AC7) sets a skip flag, so a render is first compared about 200 ms
after its kick. The driver's side of recovery is in [sony-driver.md](sony-driver.md).

## Writing a microkernel: what the hardware gives it

Everything below was measured on the DevKit with event programs of our own
[dk: mk-probe, mk-jobs].

### Starting

- **Every completion starts a program on core 0** with the event in IR0
  ([events.md](events.md)): the TA's, the 3D's and the 2D unit's. Raise SW_EVENT to wake the CPU.
- **Kick with EVENT_KICK2.** EVENT_KICK started none of our runs.
- **The first run after a takeover must store something before its first store fence.** A run
  that reaches `idf drc0, st` + `wdf drc0` with no store before it never ends (eight launches,
  whatever else the run did); with a store first it ends, and later runs fence freely.

### What a task has

- **Registers r0-r35 only.** With 64 temporaries declared, r36-r63 hold nothing the task writes:
  neither `limm` nor `ldr` results land there, and they read back the same unrelated words every
  run. Sony's event tasks declare 32. (36 is also the event task's attribute size; a link is not
  shown.)
- **Secondary attributes persist.** A task emitted with sideband 0x443 (persistent, pipe 0)
  makes its attributes pipe 0's SA; values a plain KICK2 task writes with `limm sa20` are read
  back two runs later.
- **Read the event's inputs before any load and wait.** A program that waited on a load first
  lost IR0 in pa0 ([pbe.md](pbe.md)).
- **Register access by index works:** `str [rN × 4]` and `ldr rD = [rN × 4]` read and write any
  register, as Sony's microkernel does (A 0x0190, 0x0CBE).
- **Several `ldr`s ahead of one `wdf` all land** (three and eight, into r21-).

### What it costs

| One thread alone, per instruction | |
|---|---|
| ALU (I32MAD2, VBW), `limm`, `str` to a register, `sta32` to memory | 0.195-0.267 µs |
| a taken branch | 0.242-0.259 µs |
| `ldr` of a register + `wdf` | 1.13 µs (1.0 with NOSCHED) |
| `lda32` + `wdf` through the SLC | 2.37 µs |
| a KICK2 to the thread's marker, empty body | 17.7-18.3 µs |
| cold code | about +0.1 µs |

- **Interpreting a list is slow:** a walker that read each register write from a list took about
  10 µs an operation (38 instructions and 3 waits). The same list compiled into straight-line
  code (immediate stores, polls inline) ran 5.7 times faster; Sony's firmware writes registers
  with immediate stores for the same reason.
- **Register writes from several threads** saturate at about 55 ns a write: four threads store
  2.7 times as fast as one, more threads or other pipes add nothing. The register bus, not the
  issue rate, is the bound.
- **A task polling a register keeps core 0's PDS and USE clocked** (CLKGATESTATUS 0x8880).
- **An enabled event that latches while a task runs starts its program only after the task**,
  and until then core 0's PDS clock reads busy (CLKGATESTATUS bit 7): a task that polls for that
  clock never sees it idle. Seen with TWOD_COMPLETE ([ptla.md](ptla.md)) and with
  DPM_3D_MEM_FREE: a render's end that waited for PIXELBE_END_RENDER by event and then polled the
  cores' pixel clocks ran out at core 0 (0x8880) when a small render's pages were free before
  the poll's first read, in two runs of two; the run after it had IR0 MP3DMEMFREE alone. With
  the event's bit out of MASTER_EVENT_PDS_ENABLE and the event polled in EVENT_STATUS, the same
  renders ended [dk: android-ptla]. An event a task polls for must not be one that starts the
  event program.
- **The host's kick is such an event too.** A run that takes the jobs the CPU published, with a
  flag the CPU reads to decide whether to kick, has a window where both act: the run clears the
  flag, reads the job count again and sees a new job, while the CPU, having published that
  job, reads the flag clear and kicks. The kick's start then waits for the run's end, core 0's
  PDS clock reads busy, and the next job's poll for idle cores ran out (0x880) after some 6000
  and 17000 jobs. A run that finds a job after clearing the flag must end and leave the job to
  the CPU, which kicks under its own lock when the flag is still clear: that path was taken at
  least 11 times in about 104000 jobs with no stop [dk: android-kick].
- **Do not wait for a render inside a task.** A driver whose job code polled for the 3D on core
  0's USSE saw the wait run out at 275 ms while cores 1-3 had finished, and core 0 finished a few
  milliseconds after the poll gave up [dk: linux-sgx]. That the poll took the pipe
  slots core 0's pixel tasks needed is a hypothesis [inferred]. Sony's design never waits: each
  completion is a new event.

### Emitting tasks

A task emits another with Sony's sequence (A 0x0F33-0x0F3B): wait for LOOPBACK (0x0B04) bit 0,
then `emitpds` with the task word (data size in 16-byte units at bit 23 | 0x900), the PDS
program's address >> 4, and the new task's IR0 ([pds.md](pds.md)). Our encoder produced
A 0x0F3B's word exactly [dk: mk-probe].

### What a replacement microkernel came to

A microkernel built from these rules runs every render, 2D operation and page-table update of a
driver's GPU work from a job queue in cache-consistent memory, with IRQ 52 raised only where the
CPU asked to be woken. A game ran at the same speed as with the lists run from the CPU's
interrupt handler, with that CPU work gone [dk: mk-jobs]. Its stops on the way were each a rule above: code
bases written without the supervisor call, EVENT_KICK, stale code from the SLC after the code
space was rewritten ([memory.md](memory.md)) [dk: mk-sv-temps], and temporaries above
r35.
