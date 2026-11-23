# DevKit CP board

A PS Vita DevKit (PDEL, DEM-3000) contains a second computer, the communication processor
(CP) board, codename GROVER (GCP-00x). It runs Linux and sits between the Vita and the PC: it
relays DECI4p between the Vita's debug SDIO controllers and its own USB device port, hands the
Vita its DIP switch block through Syscon, and powers the Vita on, off and through reset. This page
covers the board's SoC, its boot chain and eMMC, and its links to the Vita, for the CP firmware
shipped with DevKit system software 3.65. The relay daemon as a PC sees it is in
[CP relay](cp-relay.md), the Vita side of the SDIO link in
[DECI4p transports](../deci4p/transports.md), and the differences between DevKits and other
consoles in [Console types](../console-types.md).

## Summary

- **SoC.** An NEC/Renesas EMMA Mobile1-S ("mp200"), an ARM1176JZF-S with RAM at
  0x30000000–0x3FFFFFFF, three SD hosts (one for the eMMC, two for the Vita's debug SDIO
  functions), three UARTs, two I2C channels, three SPI controllers and a USB 2.0 device controller
  with a ULPI PHY.
- **Boot.** A boot ROM loads a 4 KiB miniboot from the eMMC into SRAM; miniboot decrypts NBL
  stage 2 into DRAM; NBL loads Linux 2.6.23 and its root file system images from one of two
  kernel banks according to a signed boot profile.
- **Relay.** `sce_sdio.ko` turns the Vita's debug SDIO functions into character devices,
  `sce_usb.ko` presents the USB device 054C:0432 "PSP2 Devkit", and the daemon `dfcpm` connects
  the two ([CP relay](cp-relay.md)).
- **Vita control.** GPIO lines reset the Vita, pulse its power and sense its power state. A
  38400-baud UART to the Vita's Syscon carries power commands and the push of the DIP switch
  block.

## Firmware

The CP firmware ships inside the DevKit system update as the CpUp package: `spec`, the boot
profiles `normal0.txt` and `normal1.txt`, `nbl.nui` (miniboot and NBL stage 2), `vmlinux.trf`,
`fsimage0.trf`, `fsimage1.trf`, and the install scripts `pre.sh` and `post.sh`. `spec` gives the
versions as NBL 0.9.7.5, KERNEL 1.1.6.0 and USERLAND 1.3.0.1.

| Image | Content |
|---|---|
| `vmlinux.trf` | the kernel as a raw Image (not a zImage), linked at 0xC0008000, plaintext |
| `fsimage0.trf` | the root file system (AXFS), plaintext |
| `fsimage1.trf` | the SCE file system (AXFS) mounted at `/confidential`, encrypted |
| `nbl.nui` | miniboot (0x1000 bytes) followed by NBL stage 2 (0x5532C bytes), both encrypted |

The kernel identifies itself as `Linux version 2.6.23.17-alp_nl-grover`, built with gcc 4.1.2
for Sony CE Linux 5.0.2.8. Its configuration (embedded as IKCONFIG) includes `ARCH_MP200`,
`MACH_GROVER`, `CPU_V6`, `CACHE_L2X0` with `MP200_L220`, `HZ=100`, `PREEMPT`, `AEABI`, `VFP`,
`SERIAL_8250` with three ports, `I2C_MP200` (two channels), `MP200_SPI0`, `MP200_WATCHDOG`,
`MMC_MP200` and `MMC_SD_MP200` with multiple hosts, `GROVER_USE_IO_RW_DIRECT_TO_DETECT_SDIO`,
`GROVER_SUPPORT_SDIO_IRQ`, `USB_GADGET_MP200` (dual speed, no VBUS interrupt), `SMSC911X`, `AXFS`
with `SNSC_FIRST_MOUNT_AXFS_AS_ROOTFS`, and `SNSC_NBLARGS` with
`SNSC_NBLARGS_RESERVE_ENTRY_REGION`. `CMDLINE` is empty; initrd support, `DEBUG_LL` and the RTC
class are off.

The machine record is MACH_GROVER, number 0x817, with boot parameters at 0x30000100. The kernel
accepts only an ARM1176 (CPUID & 0x0007F000 = 0x0007B000).

## Board identity

GPIO52, GPIO53, GPIO55 and GPIO56 are straps that form a 4-bit board id, bit 0 to bit 3 (GIO
+0x50 bits 20, 21, 23 and 24). NBL passes it to Linux as ATAG_REVISION, `sce_gpio.ko` reads it
again, and `dfcpm` bases several decisions on it. The DevKit examined has board id 4. Board ids
0 and 1 are earlier board revisions with an SMSC Ethernet chip (`smsc911x` driver); with board id 0,
`sce_gpio.ko` removes its interface and `dfcpm` loses its GPIO access.

## Peripheral map

Platform devices carry no resources, apart from the Ethernet chip: every driver hard-codes its base
and interrupt. The kernel maps 45 fixed device windows of 64 KiB (128 KiB at 0xA0000000).

| Physical base | Block | Interrupt | Linux driver or user |
|---|---|---|---|
| 0x00000000 | SMSC Ethernet, board ids 0 and 1 only | GIO pin 77 | `smsc911x` |
| 0x30000000 | DRAM | | |
| 0x40090000 | DMA controller | 37, shared by all channels | `dma` |
| 0x40130000 | SPI2 | 42 | `mp201_spi`, device "spi2", unused |
| 0x50000000, 0x50010000, 0x50020000 | UART0–2, 8250 family | 9, 10, 11 | `serial8250` |
| 0x50030000 | I2C channel 1, slave, own address 0xA4 | 39 | `mp200_i2c` |
| 0x50040000 | I2C channel 0, master | 33 | `mp200_i2c` |
| 0x50050000 | SDIA, SD/SDIO host | 5 | `mp200_mmc_sd.0` (mmc1) |
| 0x50060000 | SDIB, SD/SDIO host | 7 | `mp200_mmc_sd.1` (mmc2) |
| 0x50090000 | SDIC, MMC host for the eMMC | 29 | `mp200_mmc` (mmc0) |
| 0x60000000 | USB 2.0 device controller, ULPI PHY | 41 | `mp200_udc` |
| 0x80010000 | L2C-220 cache controller | | `l2x0` |
| 0xA0000000 | SRAM, 128 KiB; miniboot runs here; the page at 0xA001F000 holds the TLP key | | |
| 0xC0000000 | timers TI0, TI2, TI3; watchdog TW0 at +0x1000; TG0–TG5 at +0x2000 | TI0 54; TG0–5 34, 35, 36, 44, 45, 46 | `mp200_timer`, `mp200_wdt` |
| 0xC0020000 | interrupt controller, 96 lines | | |
| 0xC0050000 | GIO, 128 GPIO pins | cascaded on 26, 27, 50–53, 79, 80 | `sce_gpio.ko` |
| 0xC00A0000 | DDR controller (MEMC2 at 0xC00A2000) | | miniboot only |
| 0xC0110000 | SMU: clock gates, resets, clock control, power mode | | |
| 0xC0120000 | SPI0, to the board microcontroller | 24 | `sce_gpio.ko`, polling |
| 0xC0130000 | SPI1 | 25 | `mp201_spi`, device "spi1", unused |
| 0xC0140000 | chip control ("CHG"): boot mode, pad and pin function control | | miniboot, `sce_gpio.ko` |
| 0xC0160000 | uwire | | initialised, never used |

The `pcm`, `mp200_fb`, `mp200_image`, `mp200_dsp` and `mp200_dtv` platform devices have no
driver. Interrupt helpers exist for PCM0 (13) and PDMA (19) but nothing requests them. The ACPU
boot ROM, 32 KiB at 0xFFFF0000 according to the Grover pages of the developer wiki, is not part
of the firmware update.

## Interrupt controller

The controller at 0xC0020000 has 96 lines in three 32-bit banks.

| Offset | Meaning |
|---|---|
| +0x00, +0x04, +0x100 | enable set, banks 0, 1, 2 (lines 0–31, 32–63, 64–95); write 1s |
| +0x08, +0x0C, +0x104 | enable clear; write 1s; all three are written 0xFFFFFFFF at initialisation |
| +0x14 | raw status of bank 1 (bit 22 = line 54, the system tick); banks 0 and 2 are probably at +0x10 and +0x108 |
| +0x18, +0x1C, +0x10C | masked pending status, banks 0, 1, 2 |
| +0x24 | edge latch clear, bank 1 only: write 1 << (line − 32) |
| +0x84 | written 1 once at initialisation |

Linux takes the lowest pending line first: it scans +0x18, then +0x1C, then +0x10C. No vector,
priority or FIQ registers are used. Lines 33, 34–36, 39, 43, 44–46 and 54–61 are edge-triggered,
all in bank 1, which is why only bank 1 has an acknowledge register; every other line is
level-triggered. Lines 43 and 55–61 have no user.

## Timers

The timer block at 0xC0000000 counts at 5,939,200 Hz or at 32,000 Hz. SMU +0x148 selects the rate
per timer (bits 3 << 2n set: 32 kHz); SMU +0x138 bits 17:16 = 2 give the watchdog its 32 kHz
count.

| Timer | Registers | Use |
|---|---|---|
| TI0, +0x000, line 54 | +0x000 control (0 stop, 7 start), +0x004 (2 restarts the count from zero), +0x008 reload = period − 1, +0x00C ticks since the last reload, counting up | the Linux tick: reload 0xE7FF, 59,392 ticks = 10 ms. The interrupt is acknowledged at the interrupt controller only |
| TI2, +0x200; TI3, +0x300 | as TI0 | stopped by Linux; NBL uses TI0 with reload 0xFFFFFFFF for its delays |
| TW0, +0x1000 | +0x1000 control, +0x1004, +0x1008 reload | watchdog. Default period 32 s (reload 0xF9FFF). Linux reboots by arming it and waiting: its expiry resets the SoC. Miniboot uses +0x1008 as a scratch register |
| TG0–TG5, +0x2000 + n × 0x100 | +0x0 control (7 start, 0 stop), +0x8 reload, +0xC count | general timers; lines 34, 35, 36, 44, 45, 46; gate 0x30004 + n, reset 0x60008 + n |

Writing 2 to TI0's +0x004 appears to clear the up-counter, which then runs to whichever reload
is current: Linux writes it while NBL's reload 0xFFFFFFFF is still set, and expects its first tick
10 ms after start.

## SMU

The SMU at 0xC0110000 holds clock gates, resets, clock controls and the power mode. Gates, resets
and clock controls are addressed by an id, (group << 16) | bit.

| Group | Registers | Write sequence |
|---|---|---|
| 0–4, clock gates | value/enable pairs +0x1B4/+0x1B8, +0x1BC/+0x1C0, +0x1C4/+0x1C8, +0x1CC/+0x1D0, +0x84C/+0x850 | enable := bit, value := bit (open) or 0 (close), enable := 0 |
| 5–8, resets | +0x04/+0x08, +0x0C/+0x10, +0x18/+0x1C, +0x83C/+0x840 | as gates; value bit set = released |
| 0x10–0x15, clock control | +0x1A0, +0x1A4, +0x1A8, +0x1AC, +0x1B0, +0x848 | plain read-modify-write |

A value register changes only the bits its paired write-enable register enables.

| Offset | Use |
|---|---|
| +0x20 | \|= 0x101 by the watchdog set-up |
| +0x80 | power mode. Idle writes 3 and polls until bits 11:8 read 3; a mode change polls until bits 11:8 equal the mode. Miniboot writes 1 |
| +0x84, +0x88, +0xF0 | miniboot's reset code writes 0x79, 0, 0x00244200 |
| +0xF8 | 0x00244202 before idle |
| +0x118 | SPI0 clock; 0xF4 |
| +0x134 | I2C: bits 7:0 = 0x72 for channel 0, bits 23:16 = 0x72 for channel 1 |
| +0x138–+0x14C | timer clock selects: 0x20000, 0, 0, 2, 0, 0x92 |
| +0x150 | 0x93 (uwire) |
| +0x158 + 4n | 0x30 for each enabled UART n |
| +0x1FC | 1 then 0 around the DDR controller's first command |
| +0x220, +0x224 | 0x00530103, 0x00020402 at platform initialisation |
| +0x3E8/+0x3EC, +0x3F0/+0x3F4, +0x890/+0x894 | SD host power-up: 0x300, then 0 (SDIB, SDIC, SDIA) |

## UARTs

Three 8250-family ports share a 59,391,750 Hz clock. Registers are 8-bit at a 4-byte stride, with
a remapped index:

| Offset | Read | Write |
|---|---|---|
| +0x00 | RBR | THR |
| +0x04 | IER | IER |
| +0x08 | IIR | |
| +0x0C | | FCR |
| +0x10 | LCR | LCR |
| +0x14 | MCR | MCR |
| +0x18 | LSR | |
| +0x1C | MSR | |
| +0x20 | SCR | SCR |
| +0x24, +0x28 | DLL, DLM | DLL, DLM, reached directly without LCR.DLAB |

Each port needs gate 0x20005, its own gate 0x20006 + n, SMU +0x158 + 4n = 0x30 and reset
0x5001B + n released.

| Port | Use |
|---|---|
| UART0, ttyS0 | the kernel console, 115200 8N1; miniboot and NBL print on it |
| UART1, ttyS1 | `dfcpm`'s console port; after the bytes 0D 0E 0C 01 it carries DECI4p packets |
| UART2, ttyS2 | the link to the Vita's Syscon, 38400 8N1 ([below](#the-syscon-link)) |

## L2 cache

The L2C-220 at 0x80010000 is enabled with auxiliary value 0x00020000 and mask 0xFE000000, after
+0xF40 := 2. Before idle Linux writes +0x730 = 1 (cache sync) and waits for it to read 0.

## SD hosts

| | SDIC | SDIA | SDIB |
|---|---|---|---|
| Linux host | mmc0 | mmc1 | mmc2 |
| Base, interrupt | 0x50090000, 29 | 0x50050000, 5 | 0x50060000, 7 |
| Card | the eMMC | a Vita debug SDIO function | a Vita debug SDIO function |
| DMA channel read / write | 101 / 69 | 99 / 67 | 100 / 68 |
| Gate / reset id | 0x40007 / 0x80004 | 0x40005 / 0x80002 | 0x40006 / 0x80003 |
| Card detect | none | GPIO72 (Linux IRQ 168) | GPIO82 (Linux IRQ 178) |
| caps / OCR | 0x1F / 0x10000 (2.8–2.9 V) | 0x3F / 0x310000 | 0x3F / 0x310000 |
| SDIO | no | yes | yes |
| Clock gate | closed after power-up and after every request | open once powered | open once powered |

Common limits: 400 kHz to 50 MHz, 512-byte blocks, at most 65,535 blocks, 0x10000-byte segments
and requests, 128 segments. SDIC is registered first and is always mmc0; it is the only host with
MMC-only voltage, no card detect and no SDIO support, and it allows two cards on its bus, which
excludes SDIO.

Nothing in the firmware names the host of each Vita controller. `sce_sdio.ko` tells the two Vita
functions apart by the serial number in their CIS, so each Vita controller is most likely one card
on its own host, SDIA or SDIB, in either order.

The registers follow the Toshiba TMIO / Renesas SDHI pattern of 16-bit registers at doubled
offsets:

| Offset | Use |
|---|---|
| +0x000 | command: index \| 0x0800 data \| 0x1000 read \| 0x2000 multi-block \| response type (R1/R5/R6 0x400, R1b 0x500, R2 0x600, R3/R4 0x700, none 0) \| 0x40 after CMD55; SDIA/SDIB add 0x4000 for CMD53 |
| +0x008, +0x00C | argument, low and high 16 bits |
| +0x010 | stop: bit 0 stop, cleared before each command; 0x100 automatic CMD12 for multi-block |
| +0x014 | block count |
| +0x018–+0x034 | response, eight 16-bit words |
| +0x038, +0x03C | status, low and high halves; as one word: bit 0 response end, bit 2 access end, bit 23 (+0x03C bit 7) DAT0 idle, bit 24 (+0x03C bit 8) buffer read ready, errors 0x807F0000 (bit 19 data timeout, bit 22 command timeout) |
| +0x040, +0x044 | interrupt mask, 1 = masked |
| +0x048 | clock control: write 0, then the value; bit 8 probably enables the clock and the low byte divides an 80 MHz source |
| +0x04C | block length |
| +0x050 | card options: bit 15 set = 1-bit bus, clear = 4-bit |
| +0x060 | PIO data port, one 16-bit word per access (used by miniboot) |
| +0x068 | 1 enables SDIO mode (SDIA, SDIB) |
| +0x06C | SDIO status, bit 0 card interrupt; written back inverted to acknowledge |
| +0x070 | SDIO interrupt mask; bit 0 clear enables the card interrupt |
| +0x1B0 | DMA enable: 2 during a data transfer |
| +0x1C0 | soft reset: write 0, then 7 |
| +0x200, +0x204 | 0x8104 and 0x301 at power-up; +0x204 := 1 above 40 MHz |
| +0x300 | DMA data port |

Clock control values: SDIC uses 0x700 above 40 MHz, then 0x301, 0x302, 0x304, 0x308, 0x310, 0x320
for more than 20, 10, 5, 2.5, 1.25 and 0.625 MHz, and 0x140 below; SDIA and SDIB use 0x500, then
0x101–0x120, and 0x140.

**Power-up.** Open the gate and release the reset; the SMU writes above; +0x200 := 0x8104,
+0x204 := 0x301; +0x1C0 := 0, then 7; +0x1B0 := 0; +0x040 := 0x0300FFFE, +0x044 := 0x300; clear
+0x038, +0x03C and +0x06C; SDIA/SDIB +0x068 := 1; +0x070 := 0xFFFF; +0x010 := 1;
+0x050 := 0x80EE.

**Request.** Open the gate and clear the status. For data: block size, block count, +0x1B0 := 2,
and a DMA transfer per scatter-gather segment between RAM and +0x300 (multi-block also sets
+0x010 := 0x100). Then clear +0x010 bit 0, write the argument, then the command. The DMA channel is
started before the command is written.

**Interrupt.** SDIA and SDIB first service SDIO: with the card interrupt enabled, read +0x06C and
write back its complement; bit 0 disables the card interrupt and wakes the SDIO thread. The
command status is +0x038 | +0x03C << 16, minus the masked bits. Response end reads the response;
for R1b the driver waits, with no timeout, for DAT0 idle. With data, response end is masked rather
than acknowledged, and access end finishes the request: +0x010 := 1, +0x1B0 := 0, status cleared,
+0x040 := 0xFFFE. After the last DMA segment the driver unmasks access end (+0x040 bit 2), which
must then be raised if it is already latched.

**Card detect.** GPIO72 and GPIO82 are inputs with both-edge interrupts; an edge only starts a
rescan. With `GROVER_USE_IO_RW_DIRECT_TO_DETECT_SDIO` the presence check is CMD7 (result ignored)
and a CMD52 read of CCCR register 0; a failure removes the card. `GROVER_SUPPORT_SDIO_IRQ` drops
the 10 ms SDIO poll, so the Vita function has to raise a real card interrupt.

## DMA controller

The controller at 0x40090000 shares line 37 across all channels. A channel id is index (bits 3:0),
group (bits 7:5) and mode (bits 25:24).

| Group | Control | Interrupt block | Mode register | Channel registers | Channels |
|---|---|---|---|---|---|
| 0, memory to memory | 0x40090000 | +0x100 | +0x800 | 0x40091000 + n × 0x100 | 4 |
| 2, memory to peripheral | 0x40094000 | 0x40094100 | 0x40094800 | 0x40095000 + n × 0x100 | 15 |
| 3, peripheral to memory | 0x40096000 | 0x40096100 | 0x40096800 | 0x40097000 + n × 0x100 | 15 |

- Control: +0x00 write 1 << n starts channel n; +0x04 status, bit n busy, bit n + 16 writable;
  +0x08 write 1 << n stops it, and the driver polls +0x04 until bit n clears.
- Interrupt block: a 0x20-byte window per four channels, one byte lane each. +0x00 status;
  +0x04 a second byte passed to the callback; +0x08 enable; +0x0C and +0x10 := 0xFF at start and
  stop; +0x10 acknowledges. Linux enables bits 0 and 2 and ignores bit 0; NBL polls bit 4 and
  acknowledges bits 2–7.
- Mode register: two bits per channel.
- Channel: source +0x00, destination +0x20, block size at +0x0C (to peripheral) or +0x2C (from
  peripheral), total size +0x40 (below 0x01000000), parameter +0x50 (0xE4E40010 for every SD
  channel), current position +0x04 or +0x24.
- Users: the SD hosts and the SPI controllers. Gates 0x19, 0x1A, 0x1C, 0x1D and reset 0x5000E
  are opened at probe; gate 0x1E is reference-counted per channel.

## USB device controller

The controller at 0x60000000 (line 41, gate 0x2000B, reset 0x6001C) has the register layout of the
ChipIdea/ARC device controller, with the operational registers at +0x140 and a ULPI PHY.

| Offset | Register | Use |
|---|---|---|
| +0x088, +0x08C | GPTIMER1LD, GPTIMER1CTRL | 0x1E847F (2 s) and 0xC0000000: the suspend timer |
| +0x140 | USBCMD | bit 0 run; bits 23:16 := 1; bit 13 setup tripwire; bit 12 add-dTD tripwire |
| +0x144 | USBSTS | write 1 to clear; bits 0x4, 0x40, 0x80, 0x100 and 0x2000000 are used |
| +0x148 | USBINTR | 0x02000147 on start and resume, 0 on stop |
| +0x14C | FRINDEX | & 0x3FFF |
| +0x154 | DEVICEADDR | address << 25 \| 0x01000000 |
| +0x158 | ENDPOINTLISTADDR | the physical queue-head list |
| +0x170 | ULPI viewport | write 0x60000000 \| register << 16 \| data; read 0x40000000 \| register << 16, poll bit 30, data in bits 15:8 |
| +0x184 | PORTSC1 | bit 0 connect, bit 6 force resume, bit 7 suspend, bit 23 PHY clock off, bits 27:26 speed (0 full, 1 low, 2 high) |
| +0x1A8 | USBMODE | \|= 0x0A, device mode |
| +0x1AC, +0x1BC | ENDPTSETUPSTAT, ENDPTCOMPLETE | write 1 to clear; complete bits 0–15 OUT, 16–31 IN |
| +0x1B0, +0x1B4, +0x1B8 | ENDPTPRIME, ENDPTFLUSH, ENDPTSTAT | |
| +0x1C0 + 4n | ENDPTCTRL0–15 | stall bits 0/16, type bits 3:2/19:18, enable and reset 0xC0/0xC00000, toggle reset 0x40/0x400000 |

OTGSC, CONFIGFLAG, the identification registers and the PORTSC PHY-select bits are never touched:
the controller comes up in ULPI mode.

**Start.** GPIO79 high (GIO +0x88 := 0x80008000) enables the PHY; open the gate and release the
reset; USBMODE |= 0x0A; USBCMD bits 23:16 := 1; ENDPOINTLISTADDR; ULPI registers 0x0F := 0x02 and
0x12 := 0x02 (clear the VbusValid rising and falling interrupt enables); USBINTR := 0x02000147;
run; ULPI register 0x0C := 0x04 (clear DmPulldown). **Stop**: flush, clear run, USBINTR := 0,
reset, close the gate, GPIO79 low. Every register write after start requires the PHY enabled
(GPIO79 reads as an output and high) and the port not suspended.

**VBUS.** There is no VBUS interrupt or GPIO: the driver treats VBUS as always present. Disconnect
is inferred from suspend: USBSTS 0x100 starts the 2 s timer, and at its expiry the driver suspends
(PORTSC bit 23) or, if not connected, disconnects. A port change or SOF while suspended resumes or
disconnects.

**Data structures.** The queue-head list is 0x800 bytes, 0x800-aligned, 32 × 64 bytes indexed
2 × endpoint + IN; the setup packet appears at +0x28. The transfer descriptor pool holds 256 ×
32 bytes, 8 per endpoint direction: +0 next (1 terminates), +4 length << 16 | 0x80 active |
0x8000 interrupt on completion, +8 buffer pointers, at most 0x4000 bytes. Completion status 0x20
is an overflow, 0x08 a transaction error. Each endpoint has a 0x4000-byte bounce buffer.

## GIO

The GPIO block at 0xC0050000 has 128 pins in four 32-pin blocks at +0x000 (pins 0–31), +0x040
(32–63), +0x080 (64–95) and +0x200 (96–127).

| Block offset | Use |
|---|---|
| +0x00 | write 1: the pin becomes an output |
| +0x04 | write 1: the pin becomes an input; read: 1 = output |
| +0x08, +0x0C | output latch for the block's pins 0–15 and 16–31: write (mask << 16) \| value |
| +0x10 | input level |
| +0x14 | interrupt input enable |
| +0x18 | write 1: enable the pin interrupt |
| +0x1C | write 1: disable it |
| +0x24 | masked pending status |
| +0x28 | write 1: clear pending |
| +0x100–+0x10C, +0x140–+0x14C, +0x180–+0x18C, +0x300–+0x30C | trigger type, 4 bits per pin: 0 rising, 1 falling, 2 high level, 3 low level, 4 both edges |

Pins 0–15 cascade on interrupt-controller line 50, 16–31 on 51, 32–47 on 52, 48–63 on 53, 64–79
on 79, 80–95 on 80, 96–111 on 26 and 112–127 on 27; Linux numbers pin p as interrupt 96 + p. Linux
reads the trigger types the boot code leaves in the type registers to choose edge or level
handling.

`sce_gpio.ko` exposes the pins as files in `/proc/sce_gpio`. A write takes "0" or "1" (optionally
followed by a newline) and sets the output latch as given; a read returns the latch for an output
and the input level otherwise. The pin behind a file depends on the board id; the table shows
board ids other than 0, which includes the DevKit's 4.

| Pin | Direction | File | Role |
|---|---|---|---|
| GPIO0 | in | F0018 | SPI0 slave ready; must read 0 or SPI0 transfers spin |
| GPIO1 | out | F0019 | SPI0 select, low during a transfer |
| GPIO2–5 | in | F0029 | 4-bit DIP switch on the CP board, inverted. NBL enters its shell when GPIO2 reads high |
| GPIO6–9 | out | F0014–F0017 | LEDs; F0015 lights while a PC is connected, F0016 while a Vita link is up |
| GPIO10, GPIO70, GPIO76 | out | F001c, F001b, F001d | LEDs toggled on each power-sense signal |
| GPIO49 | out | F0021 | Vita reset, probably the Syscon reset, active low; idles high |
| GPIO50 | in, both edges, Linux IRQ 146 | F0006 | Vita power sense, probably high when on. Each edge raises SIGIO on `/dev/sce_gpio` |
| GPIO51, 71, 74, 95, 84 | in | F0001, F0002, F0005, F0007, F0041 | read-only status pins; GPIO74 also selects the recovery boot |
| GPIO52, 53, 55, 56 | in | F002a (the id as one hex digit) | board id straps |
| GPIO57 | out | F001e | Syscon UART wake pulse |
| GPIO58 | in | F0025 | Syscon UART peer ready, active low |
| GPIO59, 61–65, 67, 68 | in | | miniboot's key seed |
| GPIO60 | out | F0022 | no user |
| GPIO66, GPIO94 | out | F001f, F0024 | |
| GPIO72, GPIO82 | in, both edges | F0003, F0004 | SDIA and SDIB card detect |
| GPIO73 | out | F001a | driven high by NBL; miniboot drives it high on an error |
| GPIO75 | out | F0023 | Vita power-on pulse, probably the power button |
| GPIO77 | in | | Ethernet interrupt, older boards |
| GPIO78 | in | F0040 | board ids 2 and up |
| GPIO79 | out | | ULPI PHY enable |
| GPIO80, GPIO83 | out | F0042, F0043; F0046 sequences both | USB hub reset and enable: F0046 drives GPIO80 low then high, then GPIO83 high |
| GPIO87 | out | F0020 | Syscon UART link enable |

F0030 and F0031 are the SPI0 transfers to the board microcontroller; F0045 rewrites pad control
fields of chip control +0x214 and +0x328 (around the hub EEPROM write); F1000–F1002 write raw words
to chip control +0x400, +0x404 and +0x408. At load `sce_gpio.ko` sets chip control
+0x214 := 0x05552800 and +0x380 |= 0x05000000, and makes GPIO83 an output.

The power-sense interrupt schedules a tasklet that sends one SIGIO. Edges that arrive before the
tasklet runs merge into one signal.

## I2C

| | Channel 0 | Channel 1 |
|---|---|---|
| Base, line | 0x50040000, 33 | 0x50030000, 39 |
| Gates, reset | 0x20003, 0x20004; 0x6001A | 0x20001, 0x20002; 0x60019 |
| Mode | master, clock gated when idle | slave, own address 0xA4, clock on |
| Users | `/dev/i2c-0`: devices 0x33 and 0x48 and the hub EEPROM at 0xA0 | the register map below |

The 16-bit registers follow the NEC IIC block: +0x00 data; +0x08 control (0x80 enable, 0x40
release, 0x20 wait release, 0x08 wait on the ninth clock, 0x04 acknowledge enable, 0x02 start,
0x01 stop; reset writes 0, then 0x88); +0x0C own address << 8; +0x10 clock select; +0x1C status
<< 8 (0x8000 master, 0x4000 arbitration lost, 0x2000 extension code, 0x1000 address match,
0x0800 transmit, 0x0400 acknowledge, 0x0200 start, 0x0100 stop); +0x28 written 3, bit 7 must read
0 before a start.

On channel 1 the kernel itself answers as a slave device with 256 registers. The first byte written selects the
register; reads return 16-bit values high byte first. `dfcpm` fills registers 0x06, 0x08, 0x10,
0x12, 0x14, 0x16, 0x20, 0x28 and 0x2C with battery parameters, defaults 0xBB3, 0x1049, 0, 0, 0,
0xFFFF, 0xBAF, 100 and 100. The layout is that of a TI bq27xxx fuel gauge (temperature in 0.1 K,
voltage in mV, state of charge in percent), so the CP probably stands in for a battery gauge on
the Vita's side of this bus.

Devices 0x33 and 0x48 on channel 0 serve ADC, thermal and power sequencing for `dfcpm`.

## SPI and the board microcontroller

| | SPI0 | SPI1 | SPI2 |
|---|---|---|---|
| Base, line | 0xC0120000, 24 | 0xC0130000, 25 | 0x40130000, 42 |
| DMA read / write channel | 108 / 76 | 109 / 77 | 110 / 78 |
| User | `sce_gpio.ko`, polling the registers directly | none | none |

SPI0 data ports are +0x10 (transmit) and +0x14 (receive). Set-up: gates 0x30015 and 0x30016,
clock controls 0x130007 and 0x140002, reset 0x60016 released, SMU +0x118 := 0xF4; +0x00 := 0x710,
+0x38 := 0, +0x04 bits 6:3 := 3, then a pulse of +0x08 bit 8 for about 10 ms. A byte is sent with
+0x10 := byte, +0x08 := 9 and a poll for +0x08 bit 0 clear; received with +0x08 := 5, a poll for
+0x08 & 0x41 clear and a read of +0x14.

Behind SPI0 sits the board microcontroller, which `dfcpm` calls the CP syscon; the board's parts
list names a PIC16F724. GPIO0 reads 0 when it is ready and GPIO1 selects it.

| Frame | Bytes |
|---|---|
| query | 0x5A, command, length; the reply is length + 4 bytes ending in a byte sum |
| register write | 0xA5, register − 0x10, length, data, byte sum |

| Query or register | Use |
|---|---|
| query 0 | version |
| query 5 | RTC status |
| query 6 | flags; polled every 125 ms on board ids 3 and up. A valid reply with bit 4 of the data byte clear blocks every Syscon command and power request ([CP relay](cp-relay.md#power-requests-0x2000-40-and-42)) |
| query 9 | the time, in BCD |
| register 0x14 | reset control: 0x03, then 0x43, around the Vita reset pulse |
| register 0x15 | status and LED byte: 0x82, \| 0x04 and \| 0x40 on internal conditions, \| 0x20 for the `/usbdirect` setting; 0x80 before a CP reboot |
| registers 0x16, 0x19 | 0x19 sets the RTC |

The board's real-time clock is an EPSON RX-4581 according to the developer wiki. The kernel's RTC
is software only; `dfcpm` reads the time from the microcontroller and adds the stored offset
`dfcpm_rtc_diff`, so the RTC probably sits behind the microcontroller.

`/usbdirect` is a stored setting that sets bit 0x20 of register 0x15 while it is on. It probably
switches a USB multiplexer that connects the PC straight to the Vita. It defaults to on for board
ids above 2.

## Boot chain

### Miniboot

The boot ROM reads the MBR of the eMMC card at RCA 1, loads 4096 bytes from the first active
partition into SRAM at 0xA0000000 and jumps there (developer wiki). That partition is p1, and its
first 4 KiB are miniboot.

1. **Reset.** Miniboot clears SCTLR M, C, Z and I; writes chip control +0x04 := 0, SMU +0x84 :=
   0x79, +0x88 := 0, +0xF0 := 0x00244200; sets SMU +0x80 := 1 and polls for 0x100 in bits 11:8;
   writes 0 to 0xA00F0000 and sets its stack at 0xA0020000. Loaded anywhere else, it first copies
   itself to 0xA0000000.
2. **Key and blob.** It reads an 8-bit seed from GPIO pins, derives RIV = lcg(seed) and
   ERK = lcg(RIV), with lcg(x) = x × 1103515245 + 12345 modulo 2^32, and decrypts the 0x20-byte
   blob at 0xA0000FE0, its last 32 bytes. The cipher is a CBC-style XOR over little-endian words:
   P[i] = C[i] ^ ERK ^ C[i − 1], with C[−1] = RIV. A zlib CRC-32 over all 0x1000 bytes, with blob
   +4 zeroed, must equal blob +4 (error "#C:h").
3. **Boot source.** Chip control +0x00 bits 3:1 equal to 1 or 6 select the eMMC. Any other value
   means stage 2 is already in DRAM: miniboot only checks and decrypts it ("#C:i" if absent).
4. **Bank.** If TW0 +0x08 (0xC0001008) has bit 2 set, this is the second pass ("miniboot B"):
   miniboot clears it, takes byte or sector addressing from bit 3, and loads stage 2 with DDR
   initialisation but without UART initialisation or CMD6. Otherwise it picks sector addressing
   when the SDIC argument register holds less than 0x200 and reads GPIO74 (after chip control
   +0x324 bits 11:8 := 4):
   - GPIO74 high: load stage 2 from `nbl1` at p1 +0.
   - GPIO74 low: set TW0 +0x08 bit 2 (and bit 3 for byte addressing), send CMD6, read 0x1000
     bytes from p1 +0x80000 (the `nbl` region) into 0xA0001000 and jump there. That copy of
     miniboot loads stage 2 from `nbl`. A normal boot has GPIO74 low.
5. **Load.** UART0 initialisation (first pass only: chip control +0x380 |= 0x40000000; IER 0,
   MCR 0, LCR 0x80, DLL 0x7C, DLM 0, LCR 3, FCR 1, 7, 1, 7, 1); DDR initialisation; CMD6 (first
   pass only); a CMD18 read of blob +0x08 bytes to 0x31F01000, starting where the boot ROM's read
   ended; a CRC-32 check against blob +0x0C ("#C:i"); decryption of blob +0x1C bytes from offset
   blob +0x18 with RIV blob +0x10 and ERK blob +0x14.
6. **Jump.** Miniboot zeroes the blob, issues a DSB and a prefetch flush, sets r0 = 0 and branches
   to 0x31F01000. Stage 2 starts in SVC mode with the MMU and caches off, UART0 at 8N1, the DDR
   controller programmed and the eMMC in high-speed timing.

The decrypted blob of the 3.65 `nbl.nui`:

| Offset | Value |
|---|---|
| +0x00 | 0xCD56C506, unused |
| +0x04 | miniboot CRC-32 |
| +0x08 | stage 2 length, 0x5532C |
| +0x0C | stage 2 CRC-32, 0x4068A35B |
| +0x10 | RIV, 0x3D0E58A3 |
| +0x14 | ERK, 0xDED7C26C |
| +0x18 | decryption offset, 0 |
| +0x1C | decryption length, 0x5532C |

The developer wiki gives seed 0x5A, ERK 0x41065F68 and RIV 0x1FB7C28B for miniboot, which the
generator above reproduces; that seed decrypts the 3.65 image. No key is stored anywhere.

**Seed and board id.** Miniboot sets pad control (chip control +0x318 |= 0x40440000,
+0x31C |= 4), reads the board id from GIO +0x50 bits 20, 21, 23 and 24, and uses seed 0 for board
id 0. Otherwise, after more pad set-up (+0x31C |= 0x44404000, +0x320 |= 0x44044), seed bits 0–7
are GPIO63, 64, 65, 67, 68, 59, 61 and 62. Seed 0x5A is GPIO61, 64, 67 and 68 high and GPIO59, 62,
63 and 65 low. On board id 4, GIO +0x50 reads 0x20800000 and +0x90 reads 0x19 (0x419 with GPIO74
high).

**eMMC access.** Miniboot never sends CMD0, 1, 2, 3, 7, 9, 13 or 16, never sets the block length
and never parses the MBR: it continues from the state the boot ROM leaves.

| Item | State miniboot needs from the boot ROM |
|---|---|
| eMMC | card at RCA 1 selected, in transfer state, 512-byte blocks |
| SDIC +0x08, +0x0C | the argument of the ROM's last read (0x8000, 0 with byte addressing; 64, 0 with sector addressing) |
| SDIC +0x14 | its block count, 8 |
| SDIC +0x4C | 0x200 |
| chip control +0x00 | bits 3:1 = 1 or 6 |
| SMU +0x80 | bits 11:8 follow the written mode |
| TW0 +0x08 | bit 2 clear at cold boot, kept across the jump to miniboot B |

Miniboot computes its next address as argument + 512 × count + offset with byte addressing, or
argument + ⌈(512 × count + offset) / 512⌉ with sector addressing: after the ROM's eight sectors
of p1, that is p1 +0x1000.

- **CMD6** has argument 0x03B90100 (EXT_CSD[185] HS_TIMING := 1) and command word 0x0506 (R1b).
  Miniboot sets +0x50 |= 0xEE, waits for DAT0 idle ("#C:g") and sets the clock to 0x700.
- **CMD18** has command word 0x0012, with no response-type, data or multi-block bits: the
  controller derives them from the index. Block count in +0x14, +0x10 := 0x100 for the automatic
  CMD12.
- A command: clear +0x38 and +0x3C, write the command, wait for +0x38 bit 0 or an error in
  +0x3C & 0x807F ("#C:a" on timeout, "#C:b" on error), clear +0x38 bit 0.
- Data: for each block wait for +0x3C & 0x817F ("#C:c"), fail on 0x807F ("#C:d"), clear +0x3C
  bit 8 and read (+0x4C) / 2 halfwords from +0x60. After the last block wait for +0x38 bit 2
  ("#C:e", error "#C:f") and clear +0x38 bits 0 and 2. No interrupts and no DMA.

**DDR initialisation** (MEMC2 = 0xC00A2000):

| Step | Register | Value |
|---|---|---|
| 1 | chip control +0x400 bits 19:10 | 0 |
| 2 | SMU +0x1FC | 1 |
| 3 | MEMC2 +0x20 | 6; wait for bit 1 ("#A:a") |
| 4 | MEMC2 +0x24 | 0x15141516 |
| 5 | SMU +0x1FC | 0 |
| 6 | MEMC2 +0x20 | 0x000D0803 |
| 7 | MEMC2 +0x00 | 0x1C1D |
| 8 | MEMC2 +0x04 | 0x54443203 |
| 9 | MEMC2 +0x08 | 0x08DD1042 |
| 10 | MEMC2 +0x10 | 0x1D, then a 200 ms delay |
| 11 | MEMC2 +0x0C | 0x80400033 |
| 12 | MEMC2 +0x10 | 0x18; wait for bits 9:8 = 3 ("#A:b") |
| 13 | 0xC00A1000 | 0x1F |
| 14 | MEMC2 +0x10 | 0x90 |
| 15 | MEMC2 +0x14, +0x18, +0x1C | 0x00690069, 0x37771F1F, 0x1515 |
| 16 | SMU +0x1A4, +0x1B0 | 0xFFFF, 0x3F |
| 17 | MEMC2 +0x24 | lane calibration |
| 18 | 0xC00A0000, +0x08 | 0x102, 0 |

Calibration tries 64 delay codes: each code goes into all four bytes of +0x24, 0xAAAAAAAA and
0x55555555 are written over 0x30000000–0x3000007F, and each byte lane is compared. Each lane takes
the centre of its passing window (lane 3 plus one). A window of five codes or fewer is error
"#B:e".

**Errors and delays.** An error prints "\r\n#<class>:<letter>\r\n" on UART0, drives GPIO73 high
(GIO +0x80 |= 0x200, +0x88 := 0x02000200), zeroes the blob and halts. Delays use the ARM11
performance monitor: PMNC := 5, then a poll of the cycle counter.

### NBL stage 2

Stage 2 is 0x5532C bytes, loaded at 0x31F01000 and run with its own MMU mapping (virtual
0xC1F01000; the GIO at 0xE0050000). Its version string is "5.0-GROVER_20100930", and it is built
from libstand with a FAT reader (uvfat), a TRF loader, boot profiles, an NBLArgs builder and a
shell.

- It reads GPIO74: high forces the recovery profile, low the normal one. GPIO2 high enters the NBL
  shell. NBL also looks for `.nsh` scripts under `/sdsony/grover/bin/` on an SD card in `mmca1`.
- It initialises the eMMC itself ([Card identity](#card-identity)), rebuilds the SDM region table
  in RAM, updates the boot record in `nblconfig`, and runs a repairing fsck on `emmca5`–`emmca8`
  (a failure only prints "fsck failed").
- It loads the kernel and the file system images named by the selected boot profile, checks the
  profile's signature, builds the command line and the ATAGs, fills the NBLArgs page and jumps to
  the kernel.

**File system images** load page-aligned from 0x3E000000 upward and must end below 0x40000000; at
most eight. The profile line is `fsimage: emmca5:uvfat:/fsimage0.trf,rootfs
emmca5:uvfat:/fsimage1.trf`.

**Command line.** NBL edits the profile's command line in three steps:

1. NBL buffers its console output until something unbuffers it (the shell, a profile command, the
   NBL environment variable `console` set to `on`). If it is still buffering, it deletes
   `console=` and appends ` console=ttynull`; with `console` set to `sp` it appends ` dem=0x20`
   instead.
2. When a root image is loaded, it deletes `root=`, `rootflags=` and `rootfstype=` and appends
   ` root=/dev/null rootflags=physaddr=<address> rootfstype=axfs`.
3. For each loaded image i it replaces `fsimage<i>=` with ` fsimage<i>=<address>`.

**ATAGs**, built at 0x30000100 in this order:

| Tag | Content |
|---|---|
| ATAG_CORE (0x54410001) | two words, no payload |
| ATAG_REVISION (0x54410007) | the board id |
| ATAG_MEM (0x54410002) | start 0x30000000, size 0x0E000000 (224 MiB) |
| ATAG_INITRD2 (0x54420005) | only when the profile names an initrd |
| ATAG_CMDLINE (0x54410009) | the command line, at most 1023 characters |
| ATAG_NONE | end |

Linux therefore sees 224 MiB, and 0x3E000000–0x3FFFFFFF stays outside its memory. The kernel
accepts the list in r2 only if the first tag is an ATAG_CORE of exactly five words; NBL's two-word
tag fails that test, and the kernel falls back to its fixed boot parameter address 0x30000100,
where the same list is. Without any list it assumes 16 MiB at 0x30000000. There are no Sony tags.

**Hand-off.** NBL shuts its devices down and calls a trampoline at its physical address that
clears SCTLR bit 0 (the MMU) and jumps to the kernel at 0x30008000 (the profile's kernel address,
or 0xC0008000, mapped as (x & 0x0FFFFFFF) | 0x30000000) with r0 = 0, r1 = 0x817 and
r2 = 0x30000100. Any r1 other than 0x817 stops the kernel. GPIO73 is high.

### NBLArgs

NBL fills a page at physical 0x31FFE000 (0x1000 bytes), which the kernel reserves along with every
entry's data. A missing magic only prints "No valid NBLArgs region found"; the boot continues.

| Offset | Header field |
|---|---|
| +0x00 | magic 0x4E626C41 ("AlbN") |
| +0x04 | first entry, kernel virtual address (physical + 0x90000000) |
| +0x08 | equal to +0x04 when there are no entries |
| +0x0C | end of the entries |

An entry is 0x50 bytes: +0x00 key, 32 characters; +0x20 non-zero when valid; +0x24 data address;
+0x28 data size; +0x2C parameter string. The kernel copies up to 50 entries.

| Key | Content | Consumer |
|---|---|---|
| `nblver` | u16 0x6E56, then the base version (+0x04, 32 characters), release (+0x24, 16) and extra (+0x34, 16) strings | the kernel's version report; optional |
| `sdminfo` | u16 0x7342 ("Bs") at +4, u16 above 0x1FF at +6, and the SDM disk and region tables (0xE4-byte disk records with 16-character names) | `sdmdrv.ko`, which does not load without it |

The NBL shell's `nblargs -a` adds further keys.

### Linux and the root file system

The root is mounted as AXFS straight from memory (execute in place): `root=/dev/null` is not a
block device, so the kernel's AXFS-first rule mounts `/dev/root` with `rootflags`, whose
`physaddr=` names the page-aligned image. Unknown `name=value` options such as `fsimage1=` reach
`/sbin/init` as environment variables. The init script of fsimage0:

1. mounts fsimage1 at `/confidential` and, if set, fsimage2 at `/devel`; loads `sdmdrv.ko` and
   `sce_gpio.ko`;
2. on the recovery bank only, writes the USB hub's 256-byte configuration to the EEPROM at 0xA0
   on `/dev/i2c-0` (around `/proc/sce_gpio/F0045` = 1, then 0);
3. writes 1 to F0046, which releases the USB hub;
4. loads `sce_usb.ko` with `deci_major_no=251 devicename="PSP2 Devkit"`;
5. runs `nblconfig -bootdone` and loads `sce_sdio.ko`;
6. runs `dfcpm --shell -h usb -t sdio -k /dev/ttyS1` in a loop.

`/work` is partition 8. `dfcpm` treats a missing `/work/settings.bin` as "no settings".

### Boot-state devices

`sdmdrv.ko` reaches partition 1 (`/dev/mmcblk0p1`) through the region table of `sdminfo` and
provides:

| Node | Device | Interface |
|---|---|---|
| `/dev/nblcfg` | 252,5 | `nblconfig`: ioctl 0x4E00 boot done, 0x4E01 kernel select (2 normal, 1 recovery), 0x4E03 read {boot status, kernel select, retry count} |
| `/dev/nblupdate` | 252,4 | ioctl 0x40145501: write an `nbl.nui` into region `nbl` |
| `/dev/bootprof` | 252,6 | the `bootprof` tool, ioctl 0x40084202 |
| `/dev/sdmreg` | 252,7 | the NBL environment ("registry"), used by `nblenv`: ioctl 0x400C5202 set, 0xC00C5209 get |
| `/dev/sdmlog` | 252,8 | the log ring |

`/dev/bootimg`, `/dev/crash` and `/dev/rmon` exist as static nodes with no driver.

## The eMMC

The eMMC is a Samsung KLM2G1DEHE-B101 on SDIC. Its partition table spans at least 3,801,088
sectors.

### Partitions

NBL requires 0xAA55 in the MBR and in every EBR. Primary slots 1–4 are `emmca1`–`emmca4` by
position; the first primary of type 0x05, 0x0F or 0x85 is the extended partition, whose EBR chain
gives `emmca5` onward (entry 1 the partition, entry 2 the link to the next EBR). Only `emmca1`–8
exist. Type bytes are printed, never checked. Linux numbers the partitions the same way.

| Partition | Start LBA | Sectors | Use |
|---|---|---|---|
| p1, `emmca1` | 64 | 2,560 | raw SDM disk, type 0x83, active: miniboot, NBL, boot records, registry, log |
| p2 | 2,624 | 3,798,464 | extended |
| p5, `emmca5` | 2,640 | 500,080 | kernel bank `Linux-normal0`, FAT16 |
| p6, `emmca6` | 502,736 | 500,080 | kernel bank `Linux-normal1`, FAT16 |
| p7, `emmca7` | 1,002,832 | 125,040 | recovery bank |
| p8, `emmca8` | 1,127,888 | 250,032 | `/work`, settings, FAT16 |

Each EBR sits 16 sectors before its partition. NBL's `fdisk` default creates p1 with 0xA00
sectors starting at heads × sectors.

### Partition 1, the SDM disk

Nothing on the card describes p1: NBL builds the region table on every boot, allocating regions
first-fit in 0x8000-byte blocks, and passes it to Linux as `sdminfo`.

| Region | Offset in p1 | Size | Content |
|---|---|---|---|
| `nbl1` | 0x000000 | 0x80000 | miniboot and stage 2 used with GPIO74 high (recovery); never written by updates |
| `nbl` | 0x080000 | 0x80000 | miniboot and stage 2 used with GPIO74 low; written by `nblupdate` |
| `nblconfig` | 0x100000 | 0x10000 | boot records |
| `bootprof` | 0x110000 | 0x10000 | boot profiles |
| `sdmreg` | 0x120000 | 0x10000 | the NBL environment |
| `sdmlog` | 0x130000 | 0x10000 | log |

**Wear levelling.** Each region is a ring of chunks, each with a u16 colour; a chunk is valid when
its own check passes and its colour is 0x00FF or 0xFF00. The scan takes the colour of the first
valid chunk and stops at the first valid chunk of the other colour: the latest chunk is the last
valid one before it. A write goes to latest + 1 with the same colour, inverting the colour when it
wraps to chunk 0; with nothing valid it goes to chunk 0 with colour 0xFF00.

**nblconfig.** 16 chunks of 0x1000 bytes, padded with 0xFF:

| Offset | Field |
|---|---|
| +0x00 | u16 0x434E ("NC") |
| +0x04 | boot status: 1 booting, 2 done |
| +0x05 | kernel select: 1 recovery, 2 normal |
| +0x06 | retry count |
| +0x7C | u16 colour |
| +0x7E | u16 sum of bytes 0–0x7D |

NBL writes {NC, 2, 2, 0} when no record is valid ("NBL config is initialized."), and on every boot
a record with the kernel selection and boot status 1. Linux's init marks boot status 2. If
`nblconfig -show` does not print "Normal", init rewrites the USB hub EEPROM.

**Boot profiles.** Two chunks of 0x8000 bytes: the profile blob from +0, 0xFF up to +0x7FF8, then
u16 0x4250 ("BP") at +0x7FF8, the colour at +0x7FFA and a zlib CRC-32 of the chunk (with this
field zeroed) at +0x7FFC. The blob starts with u32 0x42745066 ("fPtB") and its total length,
followed by records {u16 class, u16 id, u16 0, u16 length} with their data padded to 4 bytes:

| Class | Id | Content |
|---|---|---|
| 1 | 1, 2 | names of the normal and the recovery profile, at most 0x20 bytes each |
| 2 | 0x10 | profile name |
| 2 | 0x11, 0x12, 0x13, 0x15 | kernel, command line, initrd, preboot command; present when not empty, at most 0x100 bytes |
| 2 | 0x16, 0x17 | timeout and retry count, u32, always present |
| 2 | 0x19 | file system images |
| 2 | 0x18 | signature, at most 0x201 bytes |

The `bootprof` tool reads text profiles: lines end at LF or CR, blank and `#` lines are skipped,
`[global]` takes `normal` and `recovery`, `[name]` starts a profile (at most four), and entries are
`key : value`. With GPIO74 low NBL boots the profile named by class 1 id 1 with no retry and no
timeout; with GPIO74 high it needs the recovery name and profile, or halts with "no recovery
profile name". The CpUp files `normal0.txt` and `normal1.txt` each define one profile,
`Linux-normal0` or `Linux-normal1`, with kernel `emmcaN:uvfat:/vmlinux.trf`, a command line,
timeout 20, retry 3, the two file system images on the same partition and a 512-hex-digit
signature. Installing a bank loads its profile with `bootprof load -u`, and `bootprof bootname`
makes it the normal profile.

**Profile signature.** RSA-2048, e = 65537, PKCS#1 v1.5 block type 1 around a bare 20-byte SHA-1
digest (no DigestInfo). The signed message is the profile's class-2 records in order without the
signature, followed by the 256 bytes after the kernel TRF's payload (the last 256 bytes of
`vmlinux.trf`). The modulus is stored in the last 0x1000 bytes of stage 2, one bit per byte (key
byte i bit b = page[8i + b] & 1); NBL copies the page to 0xA001F000. Of the resulting bytes,
0x20–0x11F are the modulus and 0–0x1F the IV and key that the developer wiki calls "NBL Configs".
A failed check is not fatal: it only clears a flag in NBL.

**sdmreg.** Chunks of 0x8000 bytes with a 0x40-byte plain header: u16 0x7353 ("Ss"; NBL also
accepts 0x7352), version at most 2, colour, a CRC-32 at +0x08 over the chunk with that field
zeroed, and a random word at +0x0C. The body is AES-128-CBC under the TLP key, which `sdmdrv.ko`
reassembles from the scattered key page at physical 0xA001F000, with random padding. With no valid
chunk, NBL and `sdmdrv.ko` print "There is no valid SDMreg. Creating..." and start empty. It holds
`dfcpm`'s settings (`deci_settings*`), `dfcpm_rtc_diff`, the CP id (`dfcpm_cp_id_0`–`3`, which
`post.sh` copies from the eMMC's CID when absent), the activation key and the bank versions
(`CP_VERSION_<bank>`). With an empty registry, `dfcpm` uses CP id 0xFFFFFFFF × 4, serial
0xFF × 0x80, activation key 0xFFFFFFFF × 5 and RTC offset 0. `dfcpm` asks `cpupdate.sh` for the
CP firmware version, and with `CP_VERSION_<bank>` absent the console shows "error 4" and
"[ERR] exit with 1"; the relay keeps running.

**sdmlog.** 64 chunks of 0x400 bytes: u16 0x535C, colour at +0x04, CRC-32 at +0x08. An empty region
is accepted.

**nbl.nui.** Header: +0x00 magic 0xE624C469, +0x04 0x00010000, +0x0C a checksum, +0x14 total size
(0x5636C), +0x18 entry table offset 0x20. The single entry (type 0, region `nbl`) is at offset 0x40
with length 0x5632C: miniboot followed by stage 2. `nblupdate` checks the magic and CRC-32 and
writes the payload sector by sector from offset 0 of `nbl`, without erasing or verifying. The
update script runs `nblupdate -n`, so `nbl1` keeps the factory NBL.

### Kernel banks

The banks are FAT16 volumes holding `vmlinux.trf`, `fsimage0.trf` and `fsimage1.trf`. The update
script mounts a bank with `shortname=winnt`, copies the kernel, loads its profile and copies the
images. NBL's FAT reader requires 512-byte sectors, computes the cluster count from the MBR
partition size, picks FAT32 when the root entry count is 0, and opens at most six volumes.

**TRF container.**

| Offset | Field |
|---|---|
| +0x00 | magic 0x23642745 |
| +0x04 | u16, at most 0x100 |
| +0x06 | u16 flags: bit 0 must be set, bit 1 = encrypted (0x0101 for vmlinux and fsimage0, 0x0103 for fsimage1) |
| +0x08 | total size |
| +0x0C | header size, 0x120 |
| +0x10 | payload size |
| +0x1C | a 32-bit value, probably a checksum |
| +0x20–+0x11F | 256-byte signature |

The payload starts at the header size (aligned to 16 when encrypted) and is followed by a
256-byte trailer, which the boot profile signature covers. NBL decrypts encrypted payloads while
loading.

### Card identity

| Code | Requirement |
|---|---|
| Linux | CSD_STRUCTURE 1, 2 or 3 (3 defers to EXT_CSD[194], which must be 1 or 2); SPEC_VERS at most 4; EXT_CSD read for SPEC_VERS 4 or CSD_STRUCTURE 3; SEC_COUNT above 0x400000 selects block addressing, otherwise byte addressing sized from the CSD; EXT_CSD[196] 1 for 26 MHz, 3 for 52 MHz; CMD6 HS_TIMING, and BUS_WIDTH 4-bit for SPEC_VERS 4 |
| NBL | CMD0; an SD probe with CMD8 and ACMD41 (argument 0x40000000); CMD1 with argument 0, then CMD1 with OCR & 0x3FFFFFFF until bit 31 is set (100 × 10 ms); CMD2 until an error, CMD3 with RCA 1, 2, …, CMD9. SPEC_VERS 4 or higher is required ("Extended CSD is not supported."); EXT_CSD read with CMD7 and CMD8; SEC_COUNT above 0x400000 switches to sector addressing; CARD_TYPE bit 1 selects 52 MHz, bit 0 26 MHz; a non-zero HC_ERASE_GRP_SIZE sends CMD6 0x03AF0101 (ERASE_GROUP_DEF). Reads use CMD17/CMD18, writes CMD24/CMD25; no CMD16 or CMD23 |

Both follow SEC_COUNT for addressing, never the OCR, so a card of 2 GiB or less is byte-addressed.

### Keys

- `/confidential/cpupdate_key.pub` is the developer wiki's "ES2 CPUP Pub" modulus. `cuiutil`
  uses it (RSA, e = 0x10001) to unwrap CP update packages: a "pUpC" header, then an RSA block with
  IV, key and SHA-1, then an AES-128-CBC payload.
- The boot profile modulus and the "NBL Configs" key are in the last page of stage 2, as above.
- The `sdmreg` key comes from the TLP key page at 0xA001F000.
- NBL decrypts `fsimage1.trf` with a key kept in obfuscated form in stage 2.

## Links to the Vita

| Link | CP side | Vita side |
|---|---|---|
| Debug SDIO, unit 0 | SDIO function on SDIA or SDIB; `sce_sdio_t00`–`t03` | controller 0xE5800000, `SceDeci4pSDfMgr`, one channel per core |
| Debug SDIO, unit 1 | the other host; `sce_sdio_t1` | controller 0xE5810000, `SceDeci4pDfMgr` unit 0 |
| Syscon UART | UART2, 38400 8N1, with GPIO57, GPIO58 and GPIO87 | the Vita's Syscon |
| Reset | GPIO49, low for 700 ms | Syscon reset, probably |
| Power button | GPIO75, a 100 ms high pulse | probably the power button |
| Power sense | GPIO50, both edges | probably the Vita's power rail |
| I2C | channel 1, slave 0xA4 | probably the battery gauge |
| USB | the board's USB hub | the Vita's debug USB port (UDC bus 1) and the CP's own device share one mini-USB cable |

### Debug SDIO

The Vita's two debug SDIO controllers each present an SDIO card; the Vita side, including the CIS
and the register windows, is in [DECI4p transports](../deci4p/transports.md#debug-sdio). The
register offsets there are the SDIO function 1 offsets the CP sees.

`sce_sdio.ko` reads CIS tuple 0x80 (a 16-bit version of at least 0x101) and the card serial
number from the function's FUNCE tuple, which must be 0 or 1 ("Invalid serial number" otherwise).
It writes its own version, 0x103, to function offset 0x800, creates four ports per card and claims
the card interrupt. All data moves with CMD53.

| Node | Minor | Unit, port | `dfcpm` protocol |
|---|---|---|---|
| `sce_sdio_t00` | 0 | 0, 0 | 0x101 |
| `sce_sdio_t01`–`t03` | 1–3 | 0, 1–3 | 0x101 |
| `sce_sdio_t1` | 16 | 1, 0 | 0x102 |
| `t04`–`t07` | 4–7 | | open fails with ENODEV |

The device major is 153; minor >> 4 is the unit and minor & 0xF the port. Each node opens once.
Port p uses status +0x100 + p × 0x10 (write 1 to clear), command +0x108 + p × 0x10, the Vita's
descriptor window +0xC00 + p × 0x100 and the CP's +0x800 + p × 0x100, each with the other side's
acknowledgement at +0x10.

A descriptor is four u32: aperture offset, size, flags, block size. Flag bit 1 marks an inline
payload of at most 0xE0 bytes at window +0x20. Flag bit 0 selects FIFO mode (byte reads and writes
padded to 64 bytes); without it the CP uses memory mode, in block-size chunks padded to 4 bytes.

| Direction | CP sequence |
|---|---|
| Vita to CP | status bit 2 announces a descriptor. The CP reads 0x100 bytes of the Vita's window and writes the acknowledgement {0x11000, 0, 0, 0} at +0x10. Inline: it copies the payload and writes 0x40000 to the command register. Streamed: it writes 0x20000, then for each chunk waits for status bit 4, reads the chunk and writes 0x40000. |
| CP to Vita | command 2 (3 when asked). A message of at most 0xE0 bytes goes inline: descriptor and payload, command \| 4. A longer one: the descriptor, a wait for status 0x20000, the Vita's acknowledgement {offset, maximum, flags, block size} from +0x810 + p × 0x100, then each chunk with command 4 and a wait for 0x40000. |

`read` never blocks and returns one message (0 when none; more than 0x11000 bytes fails); `write`
takes one message of at most 0x11000 bytes and blocks while its 8-slot transmit ring is full. The
receive ring holds 16 messages.

### The Syscon link

UART2 at 38400 8N1, raw, connects the CP to the Vita's Syscon. `dfcpm` enables the link by writing
1 to F0020 (GPIO87).

**Wake.** Before every command the CP writes 1 and then 0 to F001e (GPIO57), 32 ms apart, and polls
F0025 (GPIO58) every 10 ms for up to 1 s until it reads 0. If it never does, the command fails and
nothing is sent.

**Request.** The bytes {command low, command high, 0, 2n low, 2n high, data[n], checksum low,
checksum high}, where n is the data length and the checksum is the complement of the 16-bit sum
of the preceding bytes, are sent as upper-case hexadecimal followed by CR LF. Command 0x201 with
no data is "0102000000FCFF".

**Reply.** Characters are skipped until one of 0–9 or A–F (upper case only). Then 10 header
characters: 4 for the code, a little-endian u16 that must equal command | 0x8000; 2 for a status
byte; 4 for the data length, a little-endian u16 counted in hexadecimal characters. Then the data,
a 4-character checksum and two more characters (CR LF). At most 0x110 characters. `dfcpm` checks
neither the status nor the checksum and pauses 32 ms after each command.

| Command | Data sent | Reply | Use |
|---|---|---|---|
| 0x201 | none | 16 characters, two little-endian u32; the first is the hardware information (0x00416000 on the DevKit) | probe, up to five times 1 s apart; the result is cached |
| 0x203 | none | none | precedes 0x210 and 0x211; probably selects the scratchpad area |
| 0x205 | {0, 0} power off, {2, 0} power on | none | power |
| 0x206 | 32 bytes | 4 characters, byte 0 \| byte 1 << 8 | power state, mapped to 0 (0x04 and 0x8020, off), 1 (0x08, suspended), 2 (0x10), 3 (0x20, 0x8004, 0x8008, 0x8010, on), 4 (0x4004) and 5 (0x4020) |
| 0x210 | none | exactly 0x40 characters: the 0x20-byte DIP switch block | read back |
| 0x211 | the 0x20-byte block | none | write the block |

The developer wiki's Syscon UART page documents the same framing, and its commands 0x105 (power,
0 off and 2 on) and 0x106 (power state, "0400" off, "0800" suspended, "2000" on) match 0x205 and
0x206. The Vita's Syscon firmware tests whether any byte of the block is non-zero, and that test
feeds its power-state handling and its handlers for these UART commands.

### The DIP switch block

The Vita's DIP switches 0x80–0xFF and the CP's identity reach the Vita as a 0x20-byte block that
`dfcpm` writes into the Syscon scratchpad at 0xE0 with 0x203, 0x211 and 0x210. The Vita's Second
Loader copies it into the kernel at boot; what the switches do is in
[Console types](../console-types.md#dip-switches).

| Offset | Content |
|---|---|
| +0x00 | u32 CP time: the RTC in seconds plus the stored offset |
| +0x04, +0x05 | CP firmware version, nibble-packed (0x13, 0x01 for 1.3.0.1) |
| +0x06 | board id, low byte |
| +0x07 | board id, high byte, with a flag |
| +0x08 | u32 RTC seconds without the offset |
| +0x0C | not written by the push |
| +0x10 | switches 0x80–0x9F |
| +0x14 | switches 0xA0–0xBF |
| +0x18 | switches 0xC0–0xDF |
| +0x1C | switches 0xE0–0xFF |

Switch n is bit n & 7 of byte n >> 3. The developer wiki names the fields two CP timestamps, CP
version, board ID, ASLR seed, SDK flags, shell flags, debug-control flags and system-control
flags. The KBL parameters of the DevKit examined record CP version 0x1301 and board id 4.

`dfcpm` knows five switches by name, used by its settings protocol:

| Switch | Name |
|---|---|
| 0x80 | `/memory_size_switch` |
| 0x81 | `/release_check_mode_console` |
| 0x98 | `/platform_emulation_dolce` |
| 0x9F | `/development_mode` |
| 0xB8 | `/enable_extra_tty` |

- **Default.** Switches 0x80 and 0x9F set, everything else clear, including 0xC3. A stored
  `/bootparam` of exactly 0x20 bytes replaces the default; it is the only way to set 0xC3 or any
  switch without a name.
- **Changes.** A PC changes the block through the settings protocol
  ([CP relay](cp-relay.md#0x2000-settings-registry-and-power)): a whole `/bootparam` value, or a
  named switch set to 0 or 1. Each change is applied, pushed and stored. A CP update install sets
  0x80 and 0x9F again. The CP itself reacts to 0x9F (its development-mode flag) and 0x98 (a mode
  change that deletes `/work/settings.*`).
- **Storage.** In the NBL environment as `deci_settings<type><name>`, for example
  `deci_settings1/bootparam`, with the value in lower-case hexadecimal.
- **Push.** Each push refreshes +0x00–+0x0B. With board id 2 or less, `dfcpm` pushes at once.
  Otherwise it marks the push pending, and a thread retries every 100 ms while the Syscon link is
  usable (the board microcontroller's query 6); the power-on and reset sequences push too. At
  boot an automatic power-on waits until the pending push is done. No push happens in download
  recovery mode.
- **Read-back.** 0x203 and 0x210 read the block back before every power-on; an all-zero block
  after a push is counted (`dfcpm_bootparam_unset_count`) but not pushed again.

### Power control

The CP can power the Vita on and off, reset it and force it off while the Vita's ARM cores are not
running. Its hardware actions:

| Action | Sequence |
|---|---|
| Power off | Syscon 0x205 {0, 0}. Refused when the setting `dfcpm_dl_recovery_mode` is set |
| Power on | Syscon 0x206; refused when it fails or reports 3 (on) or 5. Then 0x203 and 0x210 (read-back, result ignored). Then Syscon 0x205 {2, 0}, or a 100 ms pulse on F0023 (GPIO75) when the request asked for it |
| Reset | board microcontroller register 0x14 := 3, 100 ms; F0021 (GPIO49) low for 700 ms; register 0x14 := 0x43, 100 ms; F0021 high, 400 ms; a DIP switch block push. About 1.3 s plus the push. The Vita ends off |
| Forced off | Syscon 0x205 {0, 0}, then 700 ms |

`dfcpm` follows the Vita's state through power-sense edges on GPIO50. On board id 3 and up it
never reads the pin level: it counts edges and flips a parity, assuming the Vita is off when it
starts, so the first edge means "on". A lost edge inverts its view.

| State | Class | Meaning |
|---|---|---|
| 0 | on | the Vita is on |
| 0x101 | on | power-off sent, waiting for the off edge; no timeout |
| 2 | off | just off; settles for 1 s |
| 1 | off | off, idle; the state at start |
| 3 | off | power-on requested during the settle; runs after it |
| 0x100 | off | power-on sent; 1 s timeout |
| 0x200 | off | power-on refused by the 0x206 check; waiting for Syscon |
| 0x11 | standby | suspended |
| 0x110 | standby | resume sent; 1 s timeout |
| 0x210 | standby | resume refused; waiting for Syscon |

| State | Event and result |
|---|---|
| 0 | off request: power off, 0x101. Reset or forced-off request: power off, 0x101, and run the reset or forced off at the off edge |
| 1 | on request: power on, 0x100 (0x200 on failure). Reset: run it, stays 1. Forced off: run it, stays 1 |
| 0x11 | on request: power on, 0x110 (0x210 on failure). Reset or forced off: run it, 1 |
| 0x100, 0x110 | reset or forced off: run it, 1. Power-on timeout: 1 |
| 0x101 | off edge: 2, always off, never standby |
| 2 | on request: 3. Settle done: 1 |
| 3 | settle done: power on, 0x100 or 0x200 (1 while the Syscon link is blocked) |
| 0x200, 0x210 | Syscon ready again: 0x100 or 0x110, then power on (result ignored) |
| other | on edge: 0. Off edge: 0x11 if the Vita's last power status announced a suspend, else 2 |

- Power requests are refused while the board microcontroller blocks Syscon commands, and a
  power-on from state 3 then returns to state 1.
- The Vita's DCMP 2/4 status with subject 0x81 and state 0 marks the next off edge as a suspend;
  subject 0x80 marks it as a shutdown. The mark is sticky.
- After 0x200 or 0x210 a settle thread polls 0x206 every 10 ms, up to 100 times, for 0, 1 or 4,
  and then reports Syscon ready. If its first 0x206 fails, the state waits for a power-sense edge.
- A power-on waits until every SDIO link to the Vita has closed; on hardware the links drop when
  the Vita's SDIO functions lose power.
- After 0x205 {2} or the pulse, the on edge must come within about 1 s, or the request times out
  (state 1); a later on edge still reaches state 0. After 0x205 {0}, there is no timeout: if the
  Vita never drops its power sense, state 0x101 is permanent, power-on requests fail and other
  requests do nothing.

Each class change, and each power-on timeout, is reported to the PC
([CP relay](cp-relay.md#power-requests-0x2000-40-and-42)). On the request interface see the same
page.

## USB

### The gadget

`sce_usb.ko` is a composite gadget, "USB DECI4p Gadget Driver", with one configuration.

| Field | Value |
|---|---|
| bcdUSB | 0x0200 |
| class, subclass, protocol | 0xFF, 0, 0 |
| idVendor, idProduct, bcdDevice | 0x054C, 0x0432, 0x0220 (module parameters can override them) |
| strings | language 0x0409; manufacturer "Sony Computer Entertainment Inc."; product the `devicename` parameter, "PSP2 Devkit" (default "TEST Devkit"); a serial number only when the `iSerialNumber` parameter is set |
| configuration | value 1, string "deci", bmAttributes 0xC0 (0xE0 with `autoresume`), bMaxPower 1 (2 mA) |
| interface | 0, alternate 0, class 0xFF/0/0, string "deci", two endpoints |
| endpoints | 0x81 bulk IN and 0x01 bulk OUT, 512 bytes at high speed, at most 64 at full speed |

Endpoint 0 handles only the standard requests; every class or vendor request stalls. There are no
other descriptors.

| Node | Behaviour |
|---|---|
| `/dev/sce_usb` (251,0) | opens once. `read` blocks until the list of data nodes changes and returns {u32 count, u32 0x40, 8 zero bytes} followed by 64-byte entries {u8 type 'h', u8 id 0, u16 0, path "/dev/sce_usb_h00"} |
| `/dev/sce_usb_h00` (251,1) | created when the PC selects the configuration, removed on disable or suspend; opens once. `read` blocks (EAGAIN when non-blocking; EPIPE or EIO after a USB error). `write` splits into IN requests of at most 0x1000 bytes and ends with a zero-length packet |

The gadget queues 40 OUT requests of 4096 bytes and keeps 20 IN buffers, writable while at least
17 are free. It adds no framing; `poll` on the data node waits for a whole DECI4p packet when the
queued bytes start with a valid header (byte 3 = 0x40, size at most 0x11000). The gadget never
controls the pull-up: the controller starts when the gadget binds.

### The hub

The USB connection to the PC goes through a two-port hub that carries both the CP's gadget and the
Vita's own debug USB port. Its configuration, written to an I2C EEPROM at address 0xA0 by the
recovery bank and read with the SMSC USB251x layout, identifies an SMSC USB2512: VID 0x0424, PID 0x2512, DID 0x0AA0, CFG1 0x8B, CFG2 0x98,
port 1 non-removable, maximum power 0x32/0xFA. Only bytes 0x00–0x10 of the 256-byte image are
used. GPIO80 and GPIO83 reset and enable the hub.
