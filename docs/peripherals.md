# Peripherals

The SoC's smaller I/O blocks — GPIO, UART, I2C and the SD host controllers — and the eMMC's
layout, including the IdStorage partition. Mostly after the PS Vita developer wiki, checked
against firmware 3.65 where noted.

## GPIO

Two controllers, GPIO0 at 0xE20A0000 (`SceGpio0Reg`) and GPIO1 at 0xE0100000 (`SceGpio1Reg`),
driven by SceLowio.

| Offset | Register |
|---|---|
| +0x00 | port mode (direction) |
| +0x04 | read |
| +0x08 | set (write 1 to drive high) |
| +0x0C | clear (write 1 to drive low) |
| +0x10 | enable |
| +0x14, +0x18 | interrupt mode, 2 bits per port: 0 high level, 1 low level, 2 rising edge, 3 falling edge |
| +0x1C–+0x2C | the five gates' interrupt masks |
| +0x34 | latched read |
| +0x38–+0x48 | the five gates' interrupt status |

Each gate is an interrupt ([Interrupts](interrupts.md#gpio-gate-interrupts)).

A port takes a set only while it is an output: after a standby the bank's outputs are cleared, and
a set written before the port's mode left GPIO0 port 0 low on the DevKit, while the mode first and
then the set raised it. The Vita OS's resume writes the mode first.

**GPIO0 ports:**

| Port | Use |
|---|---|
| 0 | OLED/LCD |
| 3 | Syscon request out |
| 4 | Syscon response in; interrupt mode 3 |
| 5, 12, 24 | USB device controller |
| 6 | game card reader LED |
| 7 | PS button LED (blue) |
| 9 | camera |
| 13 | HDMI in (gate 1, subinterrupt 13 `SceHdmiIntr`) |
| 15 | HDMI out |
| 16–23 | GPO 0–7: boot progress, the LEDs on a DevKit |
| 27, 28 | motion |
| 29 | SD host |
| 30 | 3G modem |

GPIO1 port 7 is the LCD backlight.

**Boot progress.** Every boot stage writes a progress code into GPIO0 ports 16–23 through the set
and clear registers. NSKBL's codes: 0xA1 core 0 pre-init, 0xA2 interrupts registered, 0xA3 serial
console ready, 0xA4 device-address buffer, 0xA5 coprocessors and secondary cores, 0xA6 MMU and
VBAR, 0xA8 boot set-up complete, 0xA9 kernel pre-init done; and on an exception 0xAA undefined
instruction, 0xAB SVC, 0xAC prefetch abort, 0xAD data abort, 0xAE IRQ, 0xAF FIQ. The secure kernel
loader uses 0x81–0x8F (its exceptions at 0x8A–0x8F) and Second Loader 0x40–0x60.

## UART

Seven ports at 0xE2030000 + n × 0x10000; in each window the 0x80-byte register file repeats.

| Offset | Register |
|---|---|
| +0x04 | enable |
| +0x28 | status: bit 8 write FIFO not full, bit 9 port ready |
| +0x54 | written 0x77F after a FIFO read |
| +0x64 | written 0x10001 |
| +0x68 | read FIFO level: bits 5:0 the number of words |
| +0x70 | write FIFO |
| +0x78 | read FIFO |

The baud rate is set in the UART clock generator ([Clocks](clocks-power.md#uart-clocks)). UART0
is the polled debug console and has no registered interrupt. UART1 (interrupt 225) belongs to
`SceDeci4pSDfCtl` and UART6 (230) to `SceDeci4pSCTtyp`; DIP switch 0xC5 selects a UART1 console.

## I2C

| Block | Base | Interrupt |
|---|---|---|
| `SceI2c0Reg` | 0xE0500000 | 142 |
| `SceI2c1Reg` | 0xE0510000 | 143 |

SceLowio registers both with priority 160.

| Offset | Register |
|---|---|
| +0x00 | write FIFO |
| +0x04 | read FIFO |
| +0x10 | device address, 8 bits |
| +0x14 | flags: bits 0 and 1 start and enable, bit 2 transfer done, bit 4 direction (0 to the device, 1 from it), bits 16:8 transfer size |
| +0x18 | speed: 5 on the PCH-1000 board family, 4 on newer ones |
| +0x28 | interrupts |

| Bus | Address | Device |
|---|---|---|
| 0 | 0x34 | the audio codec |
| 0 | 0x74 | the back camera ([Cameras](cameras.md)) |
| 0 | 0xD2 | the clock generator ([Clocks](clocks-power.md#the-clock-generator)) |
| 1 | 0x18 | the compass, on consoles whose motion sensor sits directly on SPI1 ([Motion](motion.md)) |
| 1 | 0x74 | the front camera |
| 1 | 0x70, 0x7A, 0x7C, 0x7E | the ADV7533 HDMI bridge: packet memory, main, CEC, EDID ([Display](display.md)) |
| 1 | 0xC8 | LCD brightness |

## SD host controllers

Four standard SD host controllers (SD Host Controller Specification, Part A2):

| Controller | Base | Interrupt | Contents |
|---|---|---|---|
| SceSdif0 | 0xE0B00000 | 220 | the eMMC |
| SceSdif1 | 0xE0C00000 | 221 | the game card (and SD adapters in that slot) |
| SceSdif2 | 0xE0C10000 | 222 | the Marvell WLAN/Bluetooth SDIO chip |
| SceSdif3 | 0xE0C20000 | 223 | not present on early firmware |

`SceSdif` (`sdif.skprx`) holds a table of the four bases and their names and computes each
interrupt as 220 + index. The register file repeats every 0x100 bytes inside each 0x10000 window.
The Host Controller Version register (+0xFE) reads 0x8901: specification 2.0, vendor version 0x89.
ScePervasiveMisc +0x124 bit n switches controller n to 1.8 V signalling, and Pervasive reset and
gate +0xA0–+0xAC are the four controllers.

**Identification.** Second Loader brings up the eMMC with GO_IDLE_STATE, SEND_OP_COND, SEND_CID,
SET_RELATIVE_ADDR, SEND_CSD, SELECT_CARD, SEND_EXT_CSD, SET_BLOCKLEN and two SWITCH commands. The
game card adds CMD8, CMD5 and CMD55 to its identification and then CMD1 with argument 0x40FF8000;
`SceSblGcAuthMgr` authenticates it over CMD56 through `gcauthmgr_sm` ([Secure modules](security/smsched.md)).

## eMMC

eMMC sizes: 0xE1400000 or 0xE3400000 bytes on a PCH-1000, 0xDE000000 on a PCH-2000, 0xE3400000
on a PS TV.

The partition table of a PCH-1000 (byte offsets):

| Code | Type | Start | Size | Name |
|---|---|---|---|---|
| 0x1 | raw | 0x00040000 | 0x00080000 | IdStorage |
| 0x2 | raw | 0x00800000 | 0x00400000 | SLB2, active |
| 0x2 | raw | 0x00C00000 | 0x00400000 | SLB2, inactive |
| 0x3 | FAT16 | 0x01000000 | 0x01000000 | os0, active |
| 0x3 | FAT16 | 0x02000000 | 0x01000000 | os0, inactive |
| 0xC | FAT16 | 0x03000000 | 0x06000000 | sa0 |
| 0x6 | FAT16 | 0x09000000 | 0x02000000 | tm0 |
| 0x4 | FAT16 | 0x0B000000 | 0x10000000 | vs0 |
| 0x5 | FAT16 | 0x1B000000 | 0x02000000 | vd0 |
| 0xB | FAT16 | 0x1D000000 | 0x10000000 | ud0 |
| 0xE | exFAT | 0x2D000000 | 0x13000000 | pd0 |
| 0x7 | exFAT | 0x40000000 | 0xA1400000 or 0xA3400000 | ur0 |

A PCH-2000 and a PS TV also have an internal exFAT `ux0` (code 0x8). A game card has exFAT `gro0`
(0x9), `grw0` (0xA) and a raw area (0xD).

**The master block** (sector 0): the magic "Sony Computer Entertainment Inc." (0x20 bytes) at
+0x00, version 3 at +0x20, the device size in 512-byte blocks at +0x24, up to 16 partition
entries of 17 bytes from +0x50, and 0xAA55 at +0x1FE. An entry is: +0x00 offset in blocks, +0x04
size in blocks, +0x08 code, +0x09 type (6 FAT16, 7 exFAT, 0xDA raw), +0x0A active, +0x0B flags
(seen as 0x00000F1F, 0x00000F0F, 0x00000FFF, 0x00000F4F), +0x0F two more bytes. An entry with
offset 0 ends the table. NSKBL reads this table to find the active os0 ([Boot](boot/README.md#nskbl)).

## IdStorage

The IdStorage partition is 0x80000 bytes at 0x40000: 1024 sectors, of which the first 32 are the
mapping table. Entry i of the table (16 bits) is the id of the leaf stored in sector i; the
entries covering the table itself hold 0xFFF5, unused entries 0xFFFF, and ids from 0xFFF0 are
reserved. A leaf is one sector, its unused tail 0xFF.

| Leaf | Contents |
|---|---|
| 0x000–0x007 | PSP certificates, identical on every unit |
| 0x020–0x03F | a mirror of 0x000–0x01F |
| 0x040–0x047 | PS Vita certificates |
| 0x048–0x04F | console-unique |
| 0x07E | an RSA-2048 signature over leaves 0x000–0x07D, at leaf offset 0x60 |
| 0x080 | SMI: magic "SMI\0", version 1, the minimum firmware version, and at +0x80 the manufacturing SDK version (which must not exceed Second Loader's, or it panics); encrypted with per-console key slot 0x213. The KBL parameters' minimum firmware version comes from here |
| 0x100 | two 0x100-byte manufacturing strings |
| 0x102 | factory and service product information |
| 0x103 | the unit's hardware information, below |
| 0x104 | test and diagnostic results, when diagnostics ran |
| 0x110 | WLAN region: 3 bytes, from the PS code's product code (below) |
| 0x111 | WLAN MAC address |
| 0x112 | MTP serial: the USB device id, 32 UTF-16 characters |
| 0x114 | device locations: four {type, x, y, z}; type 0 front camera, 1 back camera, 0x10 accelerometer, 0x11 gyroscope |
| 0x115 | product type: 16 ASCII characters, e.g. "PDEL100000010000", "PCH01100AA010002" |
| 0x116–0x11C | colour variation, temperature threshold, audio, Ethernet MAC, browser, shutter and LED parameters |

**Leaf 0x103:**

| Offset | Field |
|---|---|
| +0x000 | Ernie hardware information (0x00406000 on a PCH-1000) |
| +0x004 | Ernie firmware version (0x0100060D) |
| +0x008 | Ernie downloader version (0x00130101) |
| +0x00C | Ernie configuration version |
| +0x020, +0x030 | eMMC firmware versions |
| +0x040, +0x060 | Elmo and Cookie firmware versions |
| +0x080, +0x082 | Barkley (motion) firmware version and hardware information |
| +0x0A0–+0x0A4 | Abby hardware, firmware and data versions |
| +0x0A8, +0x0AA | battery voltage and current calibration |
| +0x0C0, +0x0C8, +0x0D0 | touch panel firmware and configuration versions, panel lot information |
| +0x0E0, +0x0E8, +0x0F0 | WLAN/Bluetooth hardware revision, WLAN MAC, Bluetooth MAC (usually WLAN + 1) |
| +0x100, +0x184, +0x1A8 | battery, OLED and LCD module lot information |

**WLAN region by product code:** 0x100, 0x101, 0x102, 0x104, 0x10B, 0x10F, 0x110, 0x111 →
{0xFF, 0x07, 0x00}; 0x103, 0x106, 0x108, 0x10A, 0x10D, 0x10E → {0xFF, 0x1F, 0x00}; 0x105, 0x107,
0x109, 0x10C → {0xFF, 0x1F, 0x01}.
