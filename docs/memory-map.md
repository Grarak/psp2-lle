# Physical memory map

The ARM side's physical address space on the PlayStation Vita's SoC (Kermit): RAM, the scratch
memories, the graphics memory and the peripheral blocks, with the DevKit's extra memory. The
security processor (Cmep), the media processor (Venezia), the GPU and the DevKit's communication
processor have address spaces of their own and are described with those units.

The common ranges follow the PS Vita developer wiki's "Physical Memory" page and were checked
against what firmware 3.65 maps and uses on a DevKit.

## Summary

- **Main RAM starts at 0x40000000.** A retail console has 512 MiB there; a DevKit has 1 GiB, the
  second half an extension the retail board does not have. The first 2 MiB belong to the secure
  world.
- **A DevKit has another 512 MiB at 0x80000000**, on the second LPDDR2 channel (LPDDR2SUB),
  which the secure kernel loader brings up before anything else touches it.
- **The 128 MiB of graphics memory (CDRAM) sits at 0x20000000**, behind a secure controller that
  only the secure world programs.
- **Address zero is an alias.** By default it shows the 32 KiB power scratchpad at 0x1F000000;
  the boot-time vectors and the fallback DIP switches are read through it.
- **Every peripheral sits in 0xE0000000–0xEFFFFFFF.** The kernel maps 0xE0000000–0xE7FFFFFF
  flat (virtual equals physical); the GPU and the bus fabric are above that.

## RAM and scratch memory

| Range | Size | Contents |
|---|---|---|
| 0x00000000–0x0003FFFF | 256 KiB | ARM boot window. By default an alias of 0x1F000000; ScePervasive2 +0xC00 selects the alias: 0 for 0x1F000000, 1 for 0x40000000 |
| 0x1A000000–0x1A002FFF | 12 KiB | Cortex-A9 MPCore private region (SCU, GIC, timers); the PL310 L2 cache controller at 0x1A002000 |
| 0x1C000000–0x1C1FFFFF | 2 MiB | SRAM. The boot logo's 2 MiB buffer lives here |
| 0x1D000000–0x1D000FFF | 4 KiB | read-as-zero, write-discard page used by SceMsif; gated by ScePervasiveGate +0x178 mask 0x10 |
| 0x1F000000–0x1F007FFF | 32 KiB | SPAD32K, the power scratchpad: the secure loader's hand-off and the suspend code use it |
| 0x1F840000–0x1F85FFFF | 128 KiB | SPAD128K (SceVeneziaSpram): Venezia's scratch memory and the start handshake with SceAvcodec |
| 0x20000000–0x27FFFFFF | 128 MiB | CDRAM, the graphics memory |
| 0x30000000– | | secure Cmep area, not described further |
| 0x40000000–0x5FFFFFFF | 512 MiB | main RAM (LPDDR2 channel 0) |
| 0x60000000–0x7FFFFFFF | 512 MiB | DevKit only: the main RAM's extension |
| 0x80000000–0x9FFFFFFF | 512 MiB | DevKit only: LPDDR2SUB, a separate performance RAM |
| 0xA0000000–0xBFFFFFFF | | a second LPDDR2SUB bank, disabled |
| 0xC0000000–0xDFFFFFFF | | reserved for Venezia's views of memory; not ARM-visible |

SPAD32K's first 32 KiB appear at address zero, so the "fallback DIP switches" at physical 0x80
are SPAD32K +0x80; Test and Tool units without a CP board take their DIP switches from there.

### Main RAM at boot

| Address | Contents |
|---|---|
| 0x40000000–0x401FFFFF | secure world (TrustZone); the secure modules and their data |
| 0x40200100 | the KBL parameters, 0x200 bytes, placed by the secure kernel loader |
| 0x50000000 | NSKBL as loaded (compressed) |
| 0x51000000 | NSKBL decoded; its first 0xC0 bytes are the reset vectors |
| 0x52000000– | the boot modules |

The KBL parameters give the non-secure kernel DRAM base 0x40200000 and size 0x1FE00000 on a
retail console, the 512 MiB less the secure 2 MiB. NSKBL sizes memory from DIP switch 0xD2:
0x3FE00000 when it is set, 0x1FE00000 when it is clear ([Boot](boot/README.md#nskbl)).

## LPDDR2 controllers

The two LPDDR2 channels each have a controller with a bank command block.

| Channel | Controller | Banks | Memory |
|---|---|---|---|
| CH0 | 0xE6000000 | 4 | main RAM |
| CH1 | 0xE5880000 (command block at +0x8000) | 2 | LPDDR2SUB at 0x80000000, DevKit only |

ScePervasiveMisc +0x000 bit 31 means "LPDDR2SUB disabled": it is set on every console that is not
a DevKit. ScePervasiveReset and ScePervasiveGate +0x160 and +0x164 are the main and sub
interfaces; ScePervasiveBaseClk +0x90 and +0x94 their clocks (1 selects 170 MHz).

The secure kernel loader programs CH1's configuration and timing registers, then commands both
banks and polls a status word in which each bank has a nibble:

| Sequence | Commands (+0x8000, +0x8008) | Status +0x8020 waited for |
|---|---|---|
| cold boot | 1, 1 | 0x11 |
| resume | 5, 5, then 1, 1 | 0x44, then 0x11 |
| suspend (self refresh entry) | 4 on both channels | 0x4444 on CH0, 0x44 on CH1 |

After a cold initialisation it writes 0xDEADCAFE to 0x80000000. The suspend routine, which the
secure kernel loader copies to 0x1F000000 and runs before handing the SoC to Syscon, commands CH1
on a retail console too, although no memory sits behind it there; the bank status still has to
answer.

## CDRAM

CDRAM's controller is SceEmcTop at 0xE8200000, secure, with interrupt 34. Only the secure world
programs it.

**Cold boot.** SceLowio's `SceCdramInit` work queue calls SMC 0x117 (`SceCdramForDriver`), which
runs on whichever of cores 1 and 2 picks up the work:

| Step | Writes |
|---|---|
| timings | +0x00 = 0x2051, +0x04 = 0x72233, +0x08 = 0x7725245, +0x0C = 0x1414, +0x10 = 0x1F0704, +0x14 = 0x1F0C0F, +0x18 = 0x20B, +0x1C = 0x6, +0x38 = 0x8C, +0x3C = 0x69462300, +0x2C = 0x15FFF |
| first command | +0x28 = 0xE0000, then go: +0x24 = 1 |
| | +0x24 = 0x30, then +0x24 = 0 |
| four commands, each followed by go | +0x28 = 0x40400, 0x20000, 0x20000, 0x31 (mode-register writes, by their form) |
| last command, then run | +0x28 = 0x200000, +0x24 = 3 |
| enable | +0x00 = 0x2651, +0x230 = 0, +0x244 = 1, +0x234 = 0, +0x230 = 1 |

**Suspend.** The suspend routine writes +0x24 = 0x10 (self refresh) and puts both LPDDR2
interfaces, Pervasive +0x160 and +0x164, in reset.

**Resume.** Right after SceDriverTzs starts, before NSKBL, the secure side releases Pervasive
+0x164 (+0x160 stays in reset, as at a cold boot), rewrites the timings, issues command 0xE0000
with go, and repeats the enable sequence. There are no mode-register commands and no +0x24 = 3:
this is a self-refresh exit.

`SceCdramForDriver` also exports SMCs 0x118 and 0x119 (NIDs 0x2D728EBF and 0x0657FC1B): self
refresh entry and exit, as the developer wiki guesses. SceDriverTzs's handlers do what the suspend
routine does: 0x118 writes +0x24 = 0x10 and waits for bit 5 when bit 5 is clear; 0x119 writes
+0x24 = 0 when bit 5 is set. No 3.65 module imports them. SMC 0x117 runs its sequence once: a
second call (libbaremetal's `cdram_enable` after the Vita OS's) returns without touching the
controller.

**From the non-secure side** (Linux through `/dev/mem`, DevKit): both LPDDR2 controllers end a
read with an external abort, as SceEmcTop does; Pervasive reset +0x160 and +0x164 and BaseClk
+0x90 and +0x94 read 0.

**Use.** SceProcessmgr makes two partitions of it: ScePhyMemPartGameCdram at 0x20000000, 112
MiB, and ScePhyMemPartShellCdram at 0x27000000, 16 MiB. libgxm puts its parameter buffer in CDRAM
by default; Sony's samples put colour and display surfaces there and depth, vertices and shader
code in main RAM. The GPU reaches CDRAM only through its page tables, with the same page flags as
uncached main RAM ([SGX memory](sgx/memory.md)).

## Peripherals

The blocks below are at their physical addresses; interrupts are GIC interrupt IDs.

| Base | Block | Interrupts | Notes |
|---|---|---|---|
| 0xE0000000 | Cmep and secure loader registers (secure) | 200–203 | [Cmep](security/cmep.md) |
| 0xE0100000 | GPIO1 | | port 7 is the LCD backlight |
| 0xE0400000 | DMAC4 | 120–123 | [DMA](dmac.md) |
| 0xE0410000 | DMAC5 (crypto) | 124, 125 | key ring at 0xE04E0000 |
| 0xE0420000–0xE04DFFFF | audio: I2S, SrcMix, SPDIF, Aclkgen | 193, 194, 196 | [Audio](audio.md) |
| 0xE0500000, 0xE0510000 | I2C0, I2C1 | 142, 143 | [Peripherals](peripherals.md#i2c) |
| 0xE0900000 | memory card interface (MSIF) | 60, 61 | [Memory card](memory-card.md) |
| 0xE0A00000, 0xE0A10000, 0xE0A20000 | SPI0 (Syscon), SPI1 (motion), SPI2 (OLED) | | [Syscon](syscon.md#spi) |
| 0xE0B00000, 0xE0C00000, 0xE0C10000, 0xE0C20000 | SDIF0–3 (SD host controllers) | 220–223 | [Peripherals](peripherals.md#sd-host-controllers) |
| 0xE2030000 | UART0–6, one 0x10000 window each | 225 (UART1), 230 (UART6) | [Peripherals](peripherals.md#uart) |
| 0xE20A0000 | GPIO0 | | |
| 0xE20B0000–0xE20BFFFF | global timer, long-range and word timers | 128–141 | [Timers](timers.md) |
| 0xE20C0000 | PWM | | |
| 0xE3000000, 0xE3010000 | DMAC0, DMAC1 | 112–115 | [DMA](dmac.md) |
| 0xE3020000, 0xE3030000 | camera interfaces CIF0, CIF1 | 166, 168 | |
| 0xE3050000, 0xE3060000 | camera serial interfaces CSI0, CSI1 | 160, 162 | |
| 0xE3100000 | ScePervasiveMisc | 11 (ScePervasive, secure) | [Clocks and power](clocks-power.md) |
| 0xE3101000, 0xE3102000 | ScePervasiveReset, ScePervasiveGate | | |
| 0xE3103000 | ScePervasiveBaseClk | | |
| 0xE3104000 | ScePervasiveVid (voltage IDs) | | |
| 0xE3105000 | UART clock generator | | |
| 0xE3110000 | ScePervasive2: scratch and Compat SRAM controls, USB and memory card status, the low alias | | |
| 0xE3200000–0xE332FFFF | ARM debug and trace (TPIU, funnel, ITM, per-core debug, PMU, CTI, PTM at 0xE3310000) | | |
| 0xE3320000 | per-CPU VFP exception banks, 0x1000 each | 36–39 | [Interrupts](interrupts.md#vfp-exception-banks) |
| 0xE4020000–0xE40EFFFF | USB: EHCI hosts and the device controllers UDCD1 (0xE40C0000), UDCD2 (0xE40D0000) | 145–156, 164, 165, 170, 171 | [USB](usb.md) |
| 0xE5000000, 0xE5010000 | DMAC2, DMAC3 | 116–119 | [DMA](dmac.md) |
| 0xE5020000–0xE506FFFF | display: IFTU, DSI | 204–207, 210, 213, 255 | [Display](display.md) |
| 0xE50C0000 | DMAC6, DevKit only | 126, 127 | |
| 0xE50D0000 | performance analyser (ScePfmReg) | 244 | [Performance analyser](devkit/pa.md) |
| 0xE5800000, 0xE5810000 | debug SDIO, DevKit only | 176–179, 184 | [DECI4p transports](deci4p/transports.md#debug-sdio) |
| 0xE5880000, 0xE6000000 | LPDDR2 controllers CH1, CH0 | | above |
| 0xE8000000 | SceSonyRegbus: GPU control (secure) | | |
| 0xE8100000 | SceCompatSharedSram | | the PSP's 0xBFC00000 |
| 0xE8200000 | SceEmcTop, the CDRAM controller (secure) | 34 | above |
| 0xE8300000 | SceGrab (secure) | | |
| 0xE8400000 | SGX543MP4+, 0x20000 bytes | 52 | [SGX](sgx/README.md) |
| 0xEC000000, 0xED000000, 0xEE000000 | SonicsSX crossbar agent registers | | |

## The CPU

Four Cortex-A9 cores, r2p10.

| Register | Value |
|---|---|
| MIDR, REVIDR | 0x412FC09A |
| CTR | 0x83338003 |
| CLIDR | 0x09200003 |
| TLBTR | 0x00000402 |
| MPIDR | 0x8000000n on core n |
| PL310 cache ID (0x1A002000 +0x000) | 0x410000C7 (r3p1-50rel0) |
| PL310 cache type (+0x004) | 0x1E440440 |

NSKBL programs the L2 cache controller with +0x100 control = 1, +0x104 auxiliary = 0x60090001
(full line of zero, 16 ways of 128 KiB, instruction prefetch, early BRESP), +0x108 tag RAM latency
= 0, +0x10C data RAM latency = 0x131, +0xF60 prefetch = 0x20000000 or 0x21000000 and +0xF80 power
= 2. The secure kernel loader prints "L2 Cache is defective" when ScePervasiveMisc +0x004 bit 1
is set. The kernel context-switches the debug registers and writes the ThumbEE and Jazelle
registers.

**Non-cacheable mappings and the L2.** The auxiliary value leaves the shared attribute override
(bit 22) off, and the register takes writes from the secure world only. The controller then
treats a *shareable* non-cacheable access as cacheable without allocation: a read is answered
from any line it holds of the page, a write goes to the line and to memory. Memory a device
writes (the GPU) reads stale through a shareable non-cacheable mapping wherever a line exists
(DevKit, Linux, the GPU driver's 2D-unit test):

- the lines left from zeroing a page through its cached mapping: every 32 bytes read as zeros
  until the line was evicted, with the page cleaned but not invalidated;
- single lines filled later, during the reads: in a loop reading 130 KiB that the GPU kept
  rewriting, a few 32-byte lines in 100 s read what the GPU had written several copies before,
  for half a second and more, while the GPU read the same bytes back right. What fills them
  was not found.

A *non-shareable* non-cacheable mapping (the page table entry's S bit clear) passes the L2:
pages straight from zeroing read right with no cache maintenance, and 2 x 6000 rounds of the
loop read no stale word, against stale lines in both runs of it through shareable mappings.
Linux maps everything shareable on SMP, write-combined mappings included.
