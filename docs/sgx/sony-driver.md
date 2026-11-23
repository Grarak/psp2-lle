# Sony's driver stack: libgxm, SceGpuEs4 and the kick

How the Vita OS gets work onto the GPU, read from its 3.65 binaries (decompiled) and traced
running in an emulator. Function addresses are the 3.65 modules' [fw: libgxm_es4, libgpu_es4,
SceGpuEs4, SceGpuEs4Init].

```
application ─ libgxm (SceGxm): draw stream, PDS programs, state words, shader patcher
     │ SceGpuEs4User (libgpu_es4) and SceGpuEs4ForUser (syscalls)
     ▼
SceGpuEs4: bridge → kick builder → client command buffer → kernel command buffer
     │ kick counter + core 0's EVENT_KICK
     ▼
the microkernel on core 0 ([microkernel.md](microkernel.md)) → TA, 3D, 2D
     │ completions → event program → microkernel → SW_EVENT
     ▼
IRQ 52 → SceGpuEs4's handler → SceGpuMisr thread → waiters woken
```

## What libgxm builds

- **The draw stream** ([ta.md](ta.md)) in its ring buffers: per draw a state block (the 24-word
  MTE state, through a PDS program and an `emitst` USSE program), a vertex secondary, the
  six-word index list (`0x8101F738`), the pixel PDS words (`0x8100F4F8`) and the DMS word
  (`0x8100BA88`, [pds.md](pds.md)).
- **PDS programs** for every shader, written by the shader patcher at bind time; libgxm itself
  holds no static PDS program.
- **USSE code** in the shader heaps: patched GXP programs, with the colour output or the blend
  appended ([usse-instructions.md](usse-instructions.md)).
- **The pixel event program** and its end-of-tile USSE code, and the background object
  ([pbe.md](pbe.md), [isp.md](isp.md)).

### Memory

One GPU address space per application, with user memory mapped at the CPU's address
(`sceGxmMapMemory`). Heaps seen [fw trace: ta-overlap]:

| GPU address | |
|---|---|
| 0x14000000 | kernel code: the microkernel (code base 15) |
| 0x1C000000 | kernel data: the host control block, misc info |
| 0x20000000 | the requestor base of parameter memory, with the pages from 0x2C000000 |
| 0x30000000 | pixel shaders (code base 4 for the end of tile) |
| 0x34000000 | vertex shaders (code base 0) |
| 0x40000000 | general |
| 0x50000000 | TA data (region arrays) |

## SceGpuEs4

### The bridge

- `PVRSRV_BridgeDispatchKM` (a syscall) copies a 0x1C-byte package from the caller, takes the call
  ID 0x1000 + n, and dispatches through a table of 0x94 entries, every call under one mutex
  (`SceGpuSrvKmMutex`). A process other than the GPU's owner waits there.
- Sony's own calls: 0x84/0x85 create and destroy a render context, 0x86/0x87 a render target,
  0x8D/0x8E a transfer context, 0x8F submits a transfer. 0x6C is GETMISCINFO (below), 0x75 a 2D
  submission. The generic kick slot is not registered; the kick is Sony's own handler
  (`0x81000A18`), which copies a 0x2F4-byte kick record.
- **The kernel computes the TA and 3D registers** from that compact record (`0x8100A538`):
  validating the target (sides at most 0x800), deriving the region clip, MTE and ISP flags and
  macrotile choices, and copying the status lists. The command it builds (0x2A4 + 8n bytes, 64-byte
  aligned) goes into the render context's client command buffer.
- **The kick** (`0x810060A8`) fills the command's shared part (dependency and source syncs, the
  TA and 3D status value lists, destination syncs), bumps each sync's pending count, marks it
  ready, and schedules command type 0. If the GPU is powered down (error 0x18) it rolls the counts
  back.
- **The kernel command buffer** (`0x8100681C`): 256 commands of 32 bytes; word 0 the
  microkernel's service address for the type, words 1-7 the arguments. It waits up to 500 ms while
  the buffer is full, then bumps the write offset and the 8-bit kick counter (the word EVENT_KICKER
  points at), and writes core 0's EVENT_KICK (0x8AC8) = 1.

| Command type | Caller |
|---|---|
| 0 TA (a render) | the kick |
| 2 2D | the 2D submission |
| 3 POWER | the power callbacks |
| 4 CONTEXTSUSPEND | |
| 5 CLEANUP | context destruction |
| 6 GETMISCINFO | the start-up check |
| 7 PROCESS_QUEUES | skipped while the microkernel reports no work |

### Render targets

`0x8100C898` creates a render target: the region arrays in the TA data heap and the macrotile
grid, 4x4 from 0x4B000 pixels and 2x2 below, or explicit counts (libgxm's flag 0x40000, counts at
+0x32/+0x33; 3 or more gives 4x4) ([ta.md](ta.md)). libgxm's MACROTILE_SYNC flag (0x20000) becomes
the target's flag 0x10, which makes the microkernel render it one macrotile a kick
([isp.md](isp.md)) [fw; fw trace: mtsync].

### Start-up and the compatibility check

1. SceGpuEs4Init copies the microkernel and its PDS programs into GPU memory, builds the init
   scripts, and starts the device ([microkernel.md](microkernel.md)).
2. `SGXStart` (0x81005758) runs the scripts, clears the host control block's word 0, writes core
   0's EVENT_KICK2 = 1, and polls word 0 bit 0 for 500 ms (else error 0x18).
3. The first command is GETMISCINFO. The microkernel answers with CORE_REVISION, CORE_ID and its
   own build words; the driver (`0x8100561C`) requires its version 0x10711 and build 0x13A5
   (else 0x19), a software core revision that matches the hardware's 0x20106, its structure
   sizes and build options 0x30322518 (else 0x1A). With CORE_REVISION reading anything else the
   driver dumps the GPU and refuses to start.

### Misc-info requests

`SceGpuEs4User_09BB98B2` → GETMISCINFO (`0x81005E68`), by the request's first word:

| Request | |
|---|---|
| 0 | the GPU clock in Hz |
| 1 | revision words, the SoC's among them |
| 2 | the build words |
| 3 | **the performance counters**: bit 0 resets them (0x0040 = 0xFF, 0x0E80 = 1 then 0); status 0 turns them off (0x0078 = 0), anything else on (0x0078 = 1), then each core's 0x0090-0x009C get select words packed from the next 16 words, and 0x0040 = 0 |
| 12 | register 0x0144 and the process time, read together |
| 13 | display markers into the PA debug block (DevKit only): flip and vblank-wait words written to 0xE50D100C |

Sony's Razor HUD sends request 3 with status 3 (reset and on) and its counter selection, and
request 13; it changes no clock.

### Power and suspend

- **Before a power change** (`0x810063F8`): command 3 (1 off, 2 idle), poll host control word 1
  for 8 (off complete) or 4 (idle complete), then every core's clock-gate status. Active power
  management is off.
- **The system event handler** (`GpuSysEventHandler`, 0x81007764): 0x400 arms a suspend gate that
  makes every later bridge call wait; 0x402 refuses (0x804C0006) while a call is still inside;
  0x4005 enters power state 3 (microkernel saved, interrupt disabled, the register block freed);
  0x10005 resumes: `SGXStart` again, and the gate opens. A driver of our own takes the GPU
  through this path ([takeover.md](takeover.md)) [dk: takeover].
- The GPU's power domain itself goes through ScePervasive ([registers.md](registers.md)).

### Interrupts and waiting

IRQ 52 → `SceGpuLisr` → the services' interrupt dispatch → event flag `SceGpuIsr` → thread
**SceGpuMisr**. `sceGpuSignalWait` sleeps until a
generation counter changes; per-sync waiters get their process's event flag
([sync.md](sync.md)).

### Lockups and recovery

- **The host watchdog** (`SGXCheckLockup`, 0x81005A84) samples every 67 ms: USE0_SERV_EVENT XOR
  USE1_SERV_EVENT plus a progress word. Three unchanged samples (134-201 ms of a microkernel that
  starts no task) count a host-detected lockup and raise the recovery thread's event.
- **The microkernel's watchdog** ([microkernel.md](microkernel.md)) raises interrupt flag bit 0,
  which `SGXCheckRecoveryRequest` turns into the same event.
- **`GpuLockupThread`** (0x810096A0) dumps the GPU (`SGXDumpDebugState(..., 7)`: 266 master and
  399 per-core registers, the performance counters, the debug bus), classifies the stop
  (`0x8100A224`, [hangs.md](hangs.md)) and, **on a retail unit, restarts the GPU for classes 3
  and 4** (`SGXStart(dev, 1)`, then the queues again). On a DevKit it prints the analysis
  (SceGpuEs4CoreDump). Otherwise the process gets "GPU has halted" and the application manager
  reports a GPU crash. Whether a restart replays the lost command was not established [open].
- The dump list's sampler is exported (`ksceGpuGetRegisterDump` only copies a cached image);
  called with flags 3 it reads 1,862 values a sample without touching the debug mux, which flag 4
  would [fw].

## libgxm's limits against the hardware's

libgxm checks every argument against limits of its own, and several are not the hardware's
[dk: usse; fw: libgxm]:

| libgxm | The hardware |
|---|---|
| texture address modes per layout, TILED at least 32 texels, block formats only swizzled | the hardware does more ([textures.md](textures.md)) |
| texture formats by a level table | level 2 is exactly the codes the hardware lacks; level 1 is ETC1, which works without the flag that admits it |
| gamma per format | exactly where the hardware converts correctly |
| 16-bit indices below 64000 (vitasdk's header) | every 16-bit index draws |
| colour surfaces: LINEAR, TILED and SWIZZLED; widths up to 4096; formats by level; dither on seven formats | the PBE's pass-through, mono and raw modes and its layout 3 are reachable only directly ([pbe.md](pbe.md)) |
| a scene costs ~500 µs whatever its size | a render driven directly costs 53-177 µs at the same sizes ([performance.md](performance.md)) |
| 1-8 scenes per frame a render target | the hardware has no such objects |
| `sceGxmTransferCopy` sides up to 1024 | the 2D unit's fields are 13 bits |

Several limits relax with the application's SDK version (a mask chosen from it: 0xFFFFE below
1.60 ... 0 from 3.10), so they are policy. `sceGxmVshInitialize` takes wider flags than
`sceGxmInitialize`: the parameter buffer in main memory (bit 0), the display queue's mode (bits
1-2), no parameter buffer (3), and the extended texture formats (4) [fw: libgxm].
