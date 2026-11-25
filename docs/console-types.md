# Console types

Sony built the PS Vita in three kinds: retail consoles (CEX), TestKits (DEX, PTEL) and DevKits
(Tool, PDEL and DEM-3000). They share the SoC and most of the kernel. They differ in the
identity the secure world hands the kernel at boot, in the hardware a DevKit adds (a second
computer, more memory, debug links), in their firmware sets, and in the DIP switches and QA flags
that decide at run time which debug features exist. This page lists those differences for
firmware 3.65 and what gates each debug capability. Measurements are from a DevKit and from a
retail PCH-1000.

## Summary

- **Identity** is a product code in the KBL parameters: 0x0101 for a DevKit, 0x0102 for a
  TestKit, 0x0103 and up for retail.
- **A DevKit adds** the [CP board](devkit/cp-board.md), a Linux computer that relays the debug
  link and controls the Vita's power; another 512 MiB of main memory and a 512 MiB LPDDR2 "SUB"
  bank; a debug USB port on USB device controller bus 1; and the debug SDIO links.
- **The kernel is largely the same.** SceSysmem, SceIntrmgr and the GPU driver are byte-identical
  on retail and DevKit firmware; the DevKit adds the DECI4p and profiling modules.
- **DIP switches gate the debug features.** Switches 0x80–0xFF come from a 0x20-byte block in the
  Syscon scratchpad that a DevKit's CP fills. On retail the block is empty, but anything written
  into it reaches the kernel at the next boot.
- **QA flags** are 16 bytes in the KBL parameters, filled from Syscon at boot and all zero on
  retail. Among other things they decide whether LOADP may start a process without SceAppMgr.

## Identity

`SceSblAIMgr` reads the product code at KBL parameter +0xA2, big-endian:

| Product code | Predicate | Consoles |
|---|---|---|
| 0x0100 | `IsTest` | internal test units |
| 0x0101 | `IsTool` | DevKits, including PDEL and DEM-3000 |
| 0x0102 | `IsDEX` | TestKits (PTEL) |
| 0x0103–0x0111 | `IsCEX` | retail models |

SceSysmem's device type carries the same value; the GPU driver, for example, treats device type
0x0101 as a Tool. The Syscon hardware information is 0x00416000 on the DevKit examined and
0x00406000 on a PCH-1000. A DevKit's KBL parameters also carry the CP board's version and board
id (0x1301 and 4 on the DevKit examined).

## Hardware

| | DevKit | TestKit | Retail |
|---|---|---|---|
| Main DRAM | 1 GiB at 0x40000000–0x7FFFFFFF: 512 MiB plus a 512 MiB "LPDDR2TOP" extension | 512 MiB | 512 MiB at 0x40000000–0x5FFFFFFF, of which 0x1FE00000 bytes remain after the secure carve-out |
| Extra memory | 512 MiB of LPDDR2 "SUB" performance memory | | none |
| CDRAM | 128 MiB at 0x20000000–0x27FFFFFF | | the same |
| Game partition | 512 MiB with DIP switch 0x80 | | 256 MiB |
| CP board | yes, with its DIP switch block in the Syscon scratchpad at 0xE0 | no | no |
| USB device ports | bus 1 (the debug port, through the CP's hub) and bus 2 | | bus 2 |
| Debug SDIO | two controllers, connected to the CP | nothing attached | nothing attached |
| Out-of-band power control | the CP can power the Vita on and off, reset it and force it off | no | no |

The USB controllers are described in [USB](usb.md), the DevKit's debug links in
[DECI4p transports](deci4p/transports.md).

## Firmware

### Firmware sets

The DevKit and TestKit 3.650.011 sets are different builds: `os0:kd/bootimage.skprx`,
`os0:psp2bootconfig.skprx` and `os0:psp2config_vita.skprx` differ between them, while the NSKBL
files they share do not tell the two apart. A DevKit's encrypted user modules do not authenticate
on retail: the Razor libraries (`librazor*.suprx`) fail in SceAuthMgr with 0x800F0516.

### Modules only on the DevKit

Retail 3.65's `os0:kd`, counting the modules inside `bootimage.skprx`, holds 101 kernel modules;
the DevKit's holds 131. Missing on retail: `dbgusb`, `dbgsdio`, `sdbgsdio`, every `deci4p_*`
module (`ctrlp`, `cpup`, `dbgp`, `dfmgr`, `drfp`, `dtracep`, `loadp`, `pamp`, `rdrfp`, `scttyp`,
`sdbgp`, `sdeci2p`, `sdfctl`, `sdfmgr`, `sdrfp`, `sttyp`, `tmcp`, `tsmp`, `ttyp`, `userp`,
`vcp`), `pamgr`, `syslibtrace`, `bsod`, `net_ps_dev` and `usb_ether_smsc`.

The Target Manager and profiling stack and its static size (load segments, page-rounded):

| Module | Bytes | Needs, among modules retail lacks |
|---|---|---|
| SceDbgSdio | 155,648 | |
| SceDbgUsb | 12,288 | |
| SceDeci4pDfMgr | 36,864 | SceDbgSdio, SceDbgUsb |
| SceDeci4pTtyp | 65,536 | |
| SceDeci4pUserp | 16,384 | |
| SceDeci4pCtrlp | 49,152 | |
| SceDeci4pLoadp | 28,672 | |
| SceDeci4pTmcp | 16,384 | |
| SceDeci4pTsmp | 32,768 | |
| SceDeci4pDbgp | 102,400 | |
| SceDeci4pDtracep | 159,744 | SceSysLibTrace, SceDeci4pDbgp |
| SceDeci4pPamp | 290,816 | |
| ScePamgr | 24,576 | SceSysLibTrace |
| SceSysLibTrace | 180,224 | (also exports `Nidsymtbl`) |
| total | 1,171,456 | |

What these modules need besides their imports:

- **The Tool memory partition.** LOADP, TTYP, userp and DRFP allocate their heaps, and LOADP its
  thread stack, with memory type 0x10F0D006; `SceDbgUsb`'s buffers use 0x10F08006, and DfMgr's
  SDIO worker stacks are Tool memory too. The retail kernel has no such partition: the heaps fail,
  and the thread stack panics the kernel.
- **Large buffers.** DTrace has a 16 MiB heap, VCP a 2 MiB capture frame, and the SCE debugger
  (SDbgP) a 4.5 MiB workspace plus four of 1 MiB.
- **The debug SDIO unit.** DfMgr sends its CP statuses (DCMP 2/4) on unit 0 whatever DIP switch
  0xC3 says: at shell ready, from a callback registered with `SceSysrootForDriver_C5EAF5F7`, and
  in its suspend handler. Registrations without flag 0x200, such as TTYP0–7's, also go to unit 0
  ([DECI4p](deci4p/README.md#registration)).
- **UDC bus 1.** `SceDbgUsb` drives the DevKit's debug port; a retail console's only connector is
  bus 2.
- **DIP switches**: 0xC2 for DfMgr, `SceDbgUsb` and the protocol modules, 0xC7 as well for TTYP,
  and 0xD4 for ScePamgr ([below](#dip-switches)).

### Shared code

`sysmem.elf` and `intrmgr.elf` are byte-identical on retail and DevKit 3.65, and so is `gpu_es4`.
ScePower's power-transition code is the same on both. Retail SceProcessmgr imports
`ksceKernelCheckDipsw` like the DevKit's and has the same switch 0xE4 branch. The debug
machinery of the kernel is therefore present on retail and only switched off.

## DIP switches

The kernel's 256 switches live in SceSysmem as eight 32-bit words; `ksceKernelGetDipswInfo(n)`
returns word n, switches 32n to 32n + 31. `ksceKernelCheckDipsw` (`SceDipswForDriver`, NID
0xA98FC2FD) reads a switch. `ksceKernelSetDipsw` (NID 0xB2AD48BE) changes only this non-secure
array, not the copy the secure world reads.

Switches 0x80–0xFF come from the 0x20-byte block at Syscon scratchpad 0xE0–0xFF, which a DevKit's
CP pushes ([the block's layout](devkit/cp-board.md#the-dip-switch-block)). Second Loader copies the
block into the KBL parameters at every boot, and the secure kernel loader keys off it as well (the
developer wiki: it is read into Bigmac keyslot 0x510). Switch n is bit n & 7 of scratchpad byte
0xE0 + (n >> 3): 0x9F is byte 0xF3 bit 7, 0xE4 is byte 0xFC bit 4.

On a retail PCH-1000 the block is all zero and the kernel's words are zero apart from word 3
(switches 0x60–0x7F), 0xFF2A29C8. A switch written into the block survives a reboot, and Second
Loader passes it to the kernel at the next boot: 0xE4 appears as word 7 = 0x10. A DevKit's CP sets
0x80 and 0x9F by default; a DevKit's byte for switches 0xC0–0xC7 is 0xE7 (0xC3 and 0xC4 clear).

| Switch | Effect |
|---|---|
| 0x80 | `/memory_size_switch`: the 512 MiB game partition on a DevKit |
| 0x81 | `/release_check_mode_console` |
| 0x98 | `/platform_emulation_dolce`, PlayStation TV emulation |
| 0x9F | `/development_mode` ([below](#development-mode-switch-0x9f)) |
| 0xB8 | `/enable_extra_tty` |
| 0xC1–0xC3 | the DECI4p modules and their route ([DECI4p](deci4p/README.md#dip-switches)) |
| 0xC7 | required, with 0xC2, by `SceDeci4pTtyp` |
| 0xD2 | changes an allocation in SceProcessmgr |
| 0xD4 | `ScePamgr` stays resident; SceModulemgr preloads `libperf` into every new process |
| 0xD4, 0xD5 | with 0x9F, the large user-mode window of the [performance analyser](devkit/pa.md) |
| 0xE4 | hardware debug ([below](#hardware-debug-switch-0xe4)) |
| 0xE5 | on a Tool with a QA flag set and 0xE5 clear, SPDIF +0x3234 is set up differently ([Audio](audio.md#spdif)) |

The names beginning with a slash are those of the CP's settings protocol.

## The Syscon scratchpad

Syscon keeps 0x100 bytes of scratchpad RAM that survive a reboot and are backed by the battery
(SceRtc keeps its time base there). `sceSysconReadScratchPadForDriver` sends Syscon command 0x90
and `sceSysconWriteScratchPadForDriver` command 0x91. In the packet, bytes 0–1 are the command and
byte 2 the length counting itself; a read's payload is {offset low, offset high, size} and a
write's {offset low, offset high, size, data}; a read's reply data starts at byte 4. Each packet
moves 1 to 24 bytes, and offset + size must not exceed 0x100.

| Offset | Content |
|---|---|
| +0x0C | resume context address. ScePower writes it with `ksceSysconSendCommand(0x0C, address, 4)`, which SceSyscon sends as raw command 0x0091 to offset 0x0C; a later suspend or soft reset (raw 0x00C0, mode 1 or 0x11) resumes through it. The developer wiki says the word is set at cold boot on retail (by Second Loader) and not on a DevKit; KBL parameter +0xD0 is read from it |
| +0x10 | SceRtc's time base |
| +0x18 | secure tick; set on retail, not on a DevKit (developer wiki) |
| +0x22 | tool and debug secure tick; set on a DevKit, not on retail (developer wiki) |
| +0xE0–+0xFF | the DIP switch block |

Syscon's own firmware (version 0x0100060D) reads the block too: it keeps the scratchpad at its
RAM address 0xFD90E, tests whether any of the 0x20 bytes is non-zero, and uses the result in its
power-state transitions and in its handlers for the CP's UART commands.

## QA flags

The QA flags are 16 bytes at KBL parameter +0x20, in non-secure memory. The secure world fills
them at boot from Syscon's non-volatile storage (the QAF token at 0x400, "QAF enable" at 0x480 and
a version in SNVS sector 0x15), and nothing checks them again afterwards. The KBL parameters are
at SceSysroot +0x6C and are returned by `ksceKernelSysrootGetKblParam` (`SceSysrootForKernel`,
NID 0x9DB56D1F). On retail the block is all zero, so every QA flag query answers 0.

| Query | Reads |
|---|---|
| `ksceSblQafMgrIsAllowHost0Access` (`SceQafMgrForDriver_082A4FC2`) | QA byte 0x0E bit 0 |
| `SceQafMgrForDriver_B9770A13` | QA byte 0x0D bit 1 |
| `ksceSysrootUseExternalStorage` (`SceSysrootForDriver_55392965`) | bit 2 of the word at KBL parameter +0x6C |

The DevKit templates `QAF_SYS_DEV_I`, `QAF_MGVIDEO_DEV_I` and `QAF_MGVIDEO_ADV_I` are 33 00 00 00
00 00 07 05 73 01 00 11 06 03 03 01, with byte 0x0E = 0x03; `QAF_QATEAM_MINI_E` and
`QAF_QATEAM_FULL_E` have 0x00 there.

These three queries decide whether LOADP may start a process without SceAppMgr, and from paths
other than `host0:`, `ux0:data/` and `sd0:` ([LOADP](deci4p/loadp.md)). On a retail PCH-1000 a
LOADP spawn without SceAppMgr fails with 0x80010058; with QA byte 0x0E bit 0 set in the running
kernel's copy it goes through. Checks made inside the secure world (system updates, MagicGate,
activation) do not use this copy.

## Debug capabilities and their gates

| Capability | DevKit | Retail | Gate |
|---|---|---|---|
| DECI4p through the CP board | yes | no CP, no modules | DIP switches 0xC1, 0xC2, 0xC3 set |
| DECI4p over the Vita's own USB port | the debug port, UDC bus 1 | no debug port, no modules | 0xC2 set, 0xC3 clear |
| LOADP: starting processes without SceAppMgr or from any path, loading kernel modules | QA flags of a DevKit template | all QA flags 0 | [QA flags](#qa-flags) |
| hardware breakpoints and watchpoints | yes | present, switched off | 0xE4 at boot |
| CoreSight debug and trace | yes | present, switched off | 0xE4 at boot |
| performance analyser | yes | not powered | 0x9F, and 0xD4 for `ScePamgr` ([Performance analyser](devkit/pa.md)) |
| automatic core dumps | in development mode only with "Forced Dump on Devmode" | yes | development mode turns them off ([DBGP](deci4p/dbgp.md#core-dumps-in-development-mode)) |
| power control with the ARM cores off | the CP | none | the CP board |

## Hardware debug (switch 0xE4)

With switch 0xE4 set at boot:

- The secure kernel loader opens the ARM debugger's Pervasive Gate/Reset pair (+0x04) and sets
  Pervasive Gate +0x2000 bits 20–23 (0x00F00000).
- SceThreadmgr sets DBGDSCR.MDBGen on every core. Measured on a PCH-1000: DBGDSCR 0x03048002,
  DBGAUTHSTATUS 0xFF, OS lock clear, DBGDIDR 0x3513702A (six breakpoint and four watchpoint pairs,
  debug architecture v7.1). Without 0xE4, the first access to a CP14 debug register hangs the
  console.
- SceProcessmgr gives every new process a breakpoint and a watchpoint table. SceIntrmgr's exports
  `IntrSetDebugBreakpointContext` and `IntrSetDebugWatchpointContext` set the kernel's own tables.
- `deci4p_sdfmgr` unlocks each core's CoreSight debug registers through the lock access register
  (+0xFB0, key 0xC5ACCE55).

The kernel then owns the CP14 breakpoint and watchpoint registers:

| Writer | When | Slots |
|---|---|---|
| SceIntrmgr | return to a thread | breakpoints 2–4 and watchpoints 1–3 from the thread's process, breakpoint pair 5 from the thread |
| SceIntrmgr | kernel entry | the same slots from the kernel's tables |
| SceExcpmgr | abort entry | every BCR and WCR cleared while the kernel handles the abort |
| SceExcpmgr | abort exit | the tables again |
| SceThreadmgr | core start | all cleared |

A process's slots are set with `SceProcessmgrForKernel_597E6D2C(pid, slot 0–4, BVR, BCR)` and
`SceProcessmgrForKernel_B2421F93(pid, slot 0–3, WVR, WCR)`; `9DF739C7` and `A2EE1B7F` set and
clear a watchpoint's enable bit. They accept any slot, but only breakpoints 2–4 and watchpoints
1–3 are ever loaded, and a CP14 write made directly is overwritten at the next return to a thread.
A breakpoint hit is a prefetch abort (DBGDSCR.MOE: breakpoint), a watchpoint hit a data abort with
fault status 0x2 (debug event). Without a debugger the process then crashes with a core dump; with
DBGP attached the thread is debug-suspended. Measured on a PCH-1000.

The switch must be set before the first thread exists. Setting it in the kernel's array on a
running system arms the per-thread save and restore for threads whose debug fields were never
initialised: the next process creation ends in a kernel data abort.

## Development mode (switch 0x9F)

Switch 0x9F is development mode (`/development_mode` in the CP's naming), which the firmware
checks with `ksceSblACMgrIsDevelopmentMode`.

### Devices

The secure kernel loader opens Pervasive Gate/Reset pairs depending on the switches:

| Switch | Pairs opened |
|---|---|
| 0xC2 | +0x68 DMAC6, +0x154 Debug Bus |
| 0xE4 | +0x04 ARM debugger, and Gate +0x2000 = 0x00F00000 |
| 0x9F | +0x68 DMAC6, +0x154 Debug Bus, +0x174, +0x48 DebugPA (gate value 3) |
| a DevKit, in addition | +0x40 and +0x44 SceDbgSdio, +0x124 Uart1, +0x164 LPDDR2SUB |

For the development-mode group the order is gate then reset of +0x154, then +0x174, then +0x48.
The Debug Bus has only its gate and reset: the base clocks are the same on a DevKit and a
PCH-1000. These Pervasive words are secure-only; the non-secure kernel reads them as 0 and its
writes are ignored.

### Firmware behaviour

- **Crashes.** In development mode SceAppMgr suspends a crashed application (state 0x11,
  debug-suspended), writes no core dump and tells the shell nothing, unless
  `/CONFIG/COREDUMP/force_dump_on_devmode` is set; the PC writes the dump through DBGP
  ([DBGP](deci4p/dbgp.md)). Outside development mode the kernel writes `psp2core-*.psp2dmp` itself,
  to `host0:` while DRFP serves it and otherwise to `ux0:data`, and SceShell shows "Saved Core File
  Succeeded" (C2-12828-1) with the path, keeping the process until the dialog is closed. While any
  process is debug-suspended, `SceProcessmgrForDriver_C715591F` returns 1 and launches through
  SceAppMgr fail with 0x80802025.
- **Performance tools.** SceSysmodule loads `SCE_SYSMODULE_PERF` only in development mode, and the
  performance analyser is powered only then.
- **Power without a CP.** On a PCH-1000 with 0x9F in the block (0xE4 alone changes nothing
  here), a ScePower cold reset (a reboot) leaves the console off instead of restarting it, and a
  suspend does not resume: the console stays off until the power button and then boots afresh. A raw Syscon command 0x0801 restarts it even then, back in
  development mode. Probably Syscon, as on a DevKit, leaves powering on to the CP. A reboot with
  0x9F cleared from the block first comes back without development mode; a reboot from a boot
  without it, with 0x9F written into the block, comes back in development mode.

ScePower's transitions are 0x404 (cold reset), 0x505 (standby) and 0x101 (suspend). A cold reset
sends Syscon 0x0091 (the resume context), 0x0888, 0x089B, 0x089A, 0x088F, 0x0887, 0x0387, 0x088A,
0x0889 and 0x089C, and then 0x0801, which the secure kernel's power routine (SMC 0x11A, type 2)
sends last. Syscon's command table maps 0x0801 to a handler that posts power event 0x54. The
sequence is the same with and without development mode; only the resume context address and the
per-boot 0xD3 session envelope differ.

## The retail shell when idle

- **Readiness.** SceShell reports that it is ready once, through vshbridge (NID 0x71D9DB5C), which
  prints "vshbridge : shell ready" on the kernel console and calls SceSysroot's shell-status
  dispatch with 0. On a PCH-1000 this happens 13 to 14 s after power-on. Its timing varies with
  what runs before the shell, and touch input sent before it does not unlock the lock screen.
- **Auto-suspend.** An idle retail shell suspends the console after about half a minute, which
  also drops any USB link. Calling
  `ksceKernelPowerTick(SCE_KERNEL_POWER_TICK_DISABLE_AUTO_SUSPEND)` every few seconds prevents it.
  A DevKit under a Target Manager stays up. As part of a suspend the firmware sends the motion
  sensor its reset and power-off requests.
- **Screen off.** When the screen turns off, SceShell has SceAppMgr suspend the foreground
  application through a SceProcessmgr request (type 4): every thread goes to SUSPENDED (0x100).
  The only exemption is development mode with a debug-suspended process
  (`ksceSblACMgrIsDevelopmentMode()` and `SceProcessmgrForDriver_C715591F()`).
