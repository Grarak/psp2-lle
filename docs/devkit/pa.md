# Performance analyser

The performance analyser (PA) is a debug block at 0xE50D0000 that samples the GPU's performance
counters and other event sources into a trace buffer in memory, stamped with a 333 MHz time base.
Sony's GPU profiler Razor uses it through `ScePamgr` (`pamgr.skprx`), which only DevKit firmware
contains, and the PC drives captures over DECI4p through `SceDeci4pPamp` (protocol 0x28000, see
[DECI4p](../deci4p/README.md#pamp-0x28000-and-dtracep_pmep-0x4000)). The developer wiki lists the
block as "Debug/PA", `ScePfmReg` and `SceDeci4pDtracepPaReg`. This page describes it for firmware
3.65.

## Summary

- **The block** is 0x2000 bytes of non-secure registers with interrupt 244 (0xF4). `ScePamgr`
  maps it as `ScePfmReg` and registers the interrupt as "SceKernelPaPmoni".
- **It is powered only in development mode.** The secure world opens its clock gate and reset at
  boot when DIP switch 0x9F is set; the non-secure kernel cannot. Unpowered, the block does not
  answer and the first read of it never completes.
- **`ScePamgr` stays resident only with DIP switch 0xD4.** At boot it makes six register accesses;
  everything else follows from capture requests.
- **GPU samples need the SGX's own counters.** The PA records the SGX's hardware performance
  counters, which are off until the GPU driver is asked to enable them.

## Power and access

| Condition | Effect |
|---|---|
| DIP switch 0x9F (development mode) | the secure kernel loader opens Pervasive Gate/Reset +0x48, DebugPA, with gate value 3, after +0x154 (Debug Bus) and +0x174, each gate before its reset ([Console types](../console-types.md#development-mode-switch-0x9f)) |
| DIP switch 0xD4 | `ScePamgr`'s `module_start` initialises the PA; without it the module does not stay resident |
| DIP switch 0x9F, and 0xD4 or 0xD5 for the large window | SceSysmem maps a window of the PA for user mode; the developer wiki says the KBL parameters and switches 212 and 213 enable the user-mode mapping |
| development mode | SceSysmodule loads `SCE_SYSMODULE_PERF` (its table entry has flags 0x21, development mode only); otherwise the load fails with 0x805A1000 |

`ScePamgr` enables no clock or reset of its own. The Pervasive Reset and Gate words of DebugPA,
the Debug Bus and +0x174 are secure-only: from the non-secure kernel they read 0 and ignore
writes. On a retail PCH-1000 without development mode, `ScePamgr`'s first read of the block
(+0x10BC) never completes, with or without DIP switch 0xE4. With 0x9F set on the same console,
`ScePamgr` starts and the PA writes traces.

Setting up a trace buffer needs `SceSysmemForDriver_A7C0D1FC(address) >= 0`. On a DevKit that
accepts only the PA window that SceSysmem maps at user address 0x40000000 from the DevKit-only
LPDDR2 memory in development mode.

## Boot

Across a boot to the home screen the block sees six accesses, all from `ScePamgr`'s `module_start`:

| Access | Register | Value |
|---|---|---|
| read | +0x10BC | bit 0 clear: not yet claimed |
| write | +0x1048 | 0xFFFF |
| write | +0x1050 | 0xFFFF |
| write | +0x10C4 | 0 |
| write | +0x10C0 | 0 |
| write | +0x10BC | 1 |

`ScePamgr`'s suspend handler clears +0x10BC and its resume handler sets it again. At start it
also maps the CoreSight blocks below and runs a CP15 write on each core.

## Registers

The register uses below are those of `ScePamgr`; the block is not otherwise documented.

| Offset | Use |
|---|---|
| +0x80 | written 1 by the start and stop path |
| +0x84 | used alongside the time base |
| +0x88, +0x8C | 64-bit free-running time base, low and high; read until the high word is stable. `sceKernelPaGetTimebaseValue` and `ScePamgrForDriver_FE9BFD27` return it, and DECI4p's TTY packets use it as their time stamp. `sceKernelPaGetTimebaseFrequency` returns 333 (MHz) |
| +0x1000, +0x1018, +0x1040 | used once each |
| +0x1044–+0x1050 | trace channel enables; +0x1048 and +0x1050 are 0xFFFF when idle; saved and restored across suspend |
| +0x1080 | control: bit 3 set when a GPU trace is configured, bit 4 when a counter trace is |
| +0x1084–+0x1094 | trace buffer: +0x1084 and +0x1088 the buffer's physical address, +0x108C its size, +0x1090, +0x1094 flags (bit 2 tested by the start path) |
| +0x10AC–+0x10B8 | configuration, saved and restored across suspend |
| +0x10BC | bit 0: PA claimed. Every PA call fails with 0x80027205 while it is clear |
| +0x10C0, +0x10C4 | cleared at start, restored on resume |
| +0x10C8–+0x10FC | trace buffer set-up, including the wiki's "address" (+0x10F0) and "attribute" (+0x10F4) |
| +0x1100–+0x1124 | +0x1100 = 1 starts a capture; the rest is configuration |
| +0x1140–+0x115C, +0x1170–+0x118C | 16 counter-select words |
| +0x1190 | sampling mode: 3 bits, 4 on SoC revisions above 0x20 (`SceSysrootForKernel_403B509E`) |
| +0x1194 | two 16-bit sampling periods |

**Event ports.** `ScePamgr` registers a table with SceSysroot (`SceSysrootForDriver_C94C76FA`),
whose third function, reached through `SceSysrootForDriver_6655F48C`, is
`ScePamgrForDriver_328C006F(bank, channel)`. It returns the mapped address of PA + bank × 0x1000 +
channel × 4 for bank 0 or 1 and a channel below 16, and 0 otherwise. SceDisplay uses bank 1 channel 3 (+0x100C) for Razor HUD's flip and vblank-wait
markers.

**CoreSight.** `ScePamgr` also maps the Cortex-A9 debug and trace blocks and the L2 cache
controller:

| Block | Address |
|---|---|
| debug, cores 0–3 | 0xE3310000, 0xE3312000, 0xE3314000, 0xE3316000 |
| PMU, cores 0–3 | 0xE3311000, 0xE3313000, 0xE3315000, 0xE3317000 |
| CTI, cores 0–3 | 0xE3318000–0xE331B000 |
| PTM, cores 0–3 | 0xE331C000–0xE331F000 |
| TPIU | 0xE3203000 |
| funnel | 0xE3204000 |
| ITM | 0xE3205000 |
| PL310 L2 cache controller | 0x1A002000 |

## Capture

A capture goes through `ScePamgr`'s system calls: `sceKernelPaRegister` (or
`sceKernelPaRegisterShared`) for a key, `_sceKernelPaSetupTraceBufferByKey`,
`_sceKernelPaAddCounterTraceByKey`, `_sceKernelPaAddArmTraceByKey`, `_sceKernelPaAddBusTraceByKey`,
`_sceKernelPaAddGpuTraceByKey`, `sceKernelPaSetBookmarkChannelEnableByKey`,
`sceKernelPaStartByKey`, `sceKernelPaStopByKey` and `_sceKernelPaGetGpuSampledData`.

A GPU trace, as Razor HUD starts one:

1. `sceKernelPaRegisterShared(0x7A207888, 0x7A207777)` returns the key.
2. `_sceKernelPaSetupTraceBufferByKey(key, {flags 1, address, size, 0, capture flags})`, 0x14 bytes.
   `ScePamgr` translates only the first page to a physical address. Address, size and the fourth
   field must be 0x80-aligned and flags & 0xFFFEFFF0 must be 0. It writes +0x1094 = flags &
   0x1000F, +0x1084 = +0x1088 = the physical address, +0x108C = the size and +0x1090. The fifth
   field matters only to CPU captures.
3. `_sceKernelPaAddGpuTraceByKey(key, {mode 2, the period 0x3408 twice, selects A[4], selects B[4],
   eight zero words})`, 0x48 bytes, copied to +0x1190, +0x1194, +0x1140 and +0x1150. Both period
   halves must be at least 0x20. Sets +0x1080 bit 3.
4. `sceKernelPaSetBookmarkChannelEnableByKey(key, 0 and 1, 0xFFFF)`, then `sceKernelPaStartByKey`.
   `sceKernelPaGetWritePointer` returns +0x1088, the physical address of the next block;
   `sceKernelPaGetTraceBufferStatus` bit 0 means running.

A period of 0x3408 ticks is 40 µs at 333 MHz. At that period the USSE/texture group writes about
4 MB/s (nine entries per sample).

### The SGX counters

The PA samples the SGX's hardware performance counters, which stay off until the GPU driver gets
PowerVR's `SGXGetMiscInfo` request 3, `SGX_MISC_INFO_REQUEST_SET_HWPERF_STATUS`. `libgpu_es4`
exports `SGXGetMiscInfo` as `SceGpuEs4User_09BB98B2`. Razor HUD sends {request 3, 0, status 3
(reset the counters, graphics counters on), PerfGroup[8], PerfBit[8]}, 0x4C bytes, with
`sceGxmGetTopContextInternal()` as the device data.

`gpu_es4`, byte-identical on retail and DevKit firmware, handles it without a development-mode
check. The SGX is at 0xE8400000 (`SceSGX543Reg`, 0x20000 bytes); register names are PowerVR's.

| Status | Register writes |
|---|---|
| bit 0 | `EUR_CR_PERF` (0x40) = 0xFF and a pulse of `EUR_CR_EMU_CYCLE_COUNT` (0xE80) |
| any other bit | `EUR_CR_PERF_DEBUG_CTRL` (0x78) enable, and each core's `EUR_CR_PERF0`–`3` (+0x8090 + core × 0x4000): group in bits 0–6 and 16–22, counter in bits 8–12 and 24–28 |
| 0 | clears 0x78 |

The driver's other Tool and development-mode checks (Tool = SceSysmem device type 0x0101) cover
information queries, a display call and lock-up analysis, not the counters.

The same request with status 0 switches them off. Razor HUD's counter programming per metric
group:

| Group | PerfGroup[8] | PerfBit[8] |
|---|---|---|
| 0 | 3 3 0 0 0 0 0 0 | 0 8 0x1C 0x1C 0x1C 8 0x12 0 |
| 1 | 0 0 0 0 0x64 0x44 1 0 | 0x1C 0x1C 0x1C 0x1C 0 0 0 0 |
| 2 | 0 0 0 0x2C 0x2C 0x2C 0 0 | 0x1C 0x1C 0x1C 0xF 0xA 1 0x18 0 |
| 3 | 0 0 0 0 0 0x36 0x36 0 | 0x1C 0x1C 0x1C 0x1C 0x1C 0x12 6 0 |

The GPU clock comes from the same export as a query: with `sceGxmGetTopContextInternal()` and an
information structure, +8 returns the GPU core clock in Hz. Razor HUD treats 166,000,000 as
166,500,000.

### Metric groups

Razor HUD's four groups. Every core gets the same selects.

| Group | Selects A | Selects B | Job types (vertex, fragment) | Busy counter indices |
|---|---|---|---|---|
| 0, parameter buffer | 0 | 0x07014100 | 7, 8 | 3, 4, 5 |
| 1, USSE and texture | 0 | 0x07FF2929 | 1, 2 | 14, 15, 16 |
| 2, primitive, vertex and pixel | 0x1F000000 | 0x070F1F1F | 3, 4 | 19, 20, 21 |
| 3, TA and ISP bytes | 0 | 0x07010100 | 5, 6 | 2, 3, 4 |

### Trace records

- The trace is a sequence of 128-byte blocks: a u16 sequence number, seven u16 tags, then seven
  16-byte entries.
- In a tag, the high byte is the entry type (0x61 GPU sample, 0x60 counter sample, 0x7F event),
  with bit 7 marking an overflow; the low byte is the entry's index within its sample.
- A GPU sample's first entry holds a 48-bit time stamp in PA ticks (u32, then u16) and five u16
  counters. Each further entry holds eight counters, up to popcount(selects) × 4.
- Counters run core by core, each core in select-bit order: selects A, then selects B. Bits 24, 25
  and 26 of selects B are the core's vertex, fragment and firmware busy GPU cycles in the sample
  period.
- An event with entry byte 0xB & 0x1F = 0x12 carries a value at +0xC, whose top nibble selects
  what it describes per core.

**Job edges.** With P the number of GPU cycles in a period (GPU Hz × period / PA Hz: 6660 at
166.5 MHz and 40 µs), each busy counter value v of a sample at time ts is read as: a job that is
running ends at ts + v if v < P; a new job starts at ts + (P − v) if none is running and v ≠ 0.
Cycles convert to PA ticks at PA Hz / GPU Hz.

**Measured on a retail PCH-1000 in development mode.** With a trace set up as above but the SGX
counters off, the PA writes complete GPU samples at the 40 µs period with advancing time stamps,
48,648 of them into an 8 MiB buffer in 1.95 s, with the GPU at 111 MHz, and every counter reads 0.
With the counters enabled through request 3, the same trace carries each frame's TA and 3D jobs.
