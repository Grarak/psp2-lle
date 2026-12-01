# Clocks, resets and voltages

The Pervasive block, which resets, gates and clocks every unit of the SoC, the external clock
generator, and the core voltage rails that Syscon controls. Mostly from firmware 3.65 (SceLowio,
ScePower, Second Loader and the secure world's SceDriverTzs) and the developer wiki's Pervasive
pages.

## Summary

- **Pervasive is a set of 4 KiB pages at 0xE3100000.** Misc holds the SoC revision and status;
  Reset and Gate share one table of per-unit offsets; BaseClk selects each clock domain's
  frequency; Vid holds the chip's voltage IDs.
- **Clocks are selectors, not PLL settings.** Each domain takes a small number that picks a fixed
  preset. The ARM cores go up to 500 MHz (selector 9 or 15), the GPU to 222 MHz, the main bus to
  222 MHz through Sony's interfaces.
- **Changing a clock is a routed sequence.** SceLowio steps the ARM selector through a table of
  intermediate presets; the secure world does the same for the bus; the GPU clock changes only
  while the GPU's bus masters are held idle.
- **The core voltages are Syscon rails.** ScePower raises a rail before raising a clock and lowers
  it after lowering one, using the chip's voltage IDs.

## Pervasive

| Address | Page |
|---|---|
| 0xE3100000 | ScePervasiveMisc |
| 0xE3101000 | ScePervasiveReset |
| 0xE3102000 | ScePervasiveGate |
| 0xE3103000 | ScePervasiveBaseClk |
| 0xE3104000 | ScePervasiveVid |
| 0xE3105000 | the UART clock generator |
| 0xE3110000 | ScePervasive2 |

### Misc

| Offset | Content |
|---|---|
| +0x000 | revision. Bit 31 set: LPDDR2SUB disabled, so not a DevKit. Bits 16:8 the new-style Kermit revision (0 = Kermit 1.0 ES4, 1 = Kermit 1.5 ES1); bits 7:0 the old-style major and minor |
| +0x004 | bit 1 set: the secure kernel loader prints "L2 Cache is defective" |
| +0x0B0 | written by SMC 0x104; bits 18:0 writable |
| +0x0B4 | written by SMC 0x105; bits 7:0 writable |
| +0x0C0 | event status: hardware sets bits, software writes 1 and polls for 0. The secure kernel loader waits for bit 3 after writing +0x5C and for bit 4 after writing +0x60 |
| +0x110–+0x11C | SD host related |
| +0x124 | SD host voltage: 3.3 V by default; 1 << n selects 1.8 V for SDIF n |
| +0x180 | Second Loader writes 0x10 when the hardware information's middle byte is below 0x80, 0x1030 otherwise |
| +0x194 | game card related, bit 0 |
| +0x300, +0x304, +0x308 | read-only: 0x3E8A8000, 0x65D3450C, 0x9C421841 |

Revision values:

| SoC | +0x000 |
|---|---|
| ES2.0 | 0x0000002X |
| CXD5315GG-1 | 0x00000042 |
| CXD5315GG (PCH-1000) | 0x80000042 |
| CXD5316GG (PCH-2000) | 0x80000115 |
| CXD5316BGG | 0x94000115 |

The DevKit's SoC reads 0x42: the CXD5315 family without bit 31. NSKBL stores the word in the
boot parameters as `SoCInfo`, and `ksceSysrootGetKermitRevision` hands `SoCInfo & 0x1FFFF` to the
drivers.

### ScePervasive2

| Offset | Content |
|---|---|
| +0xC00 | low alias select: 0 maps address 0 to 0x1F000000, 1 to 0x40000000 |
| +0xF30, +0xF34 | USB PHY ready and its interrupt state, one bit per port 0–2 |
| +0xF40 | bit 0: memory card inserted |
| +0xF44 | memory card insert interrupt state: bit 0 removed, bit 1 inserted |
| +0xF50, +0xF54 | USB VBUS state and its interrupt state |
| +0xFC0 | written by SMC 0x106; bits 17:0 writable (the secure kernel loader writes 0x7FFFF) |
| +0x300–+0x400 | Venezia's memory windows ([Media](media.md#venezia)) |

### Reset and gate

A unit is held in reset while its bit in ScePervasiveReset is set, and clocked while its bit in
ScePervasiveGate is set. Both pages use the same offsets:

| Offset | Unit | Offset | Unit |
|---|---|---|---|
| +0x00 | ARM (gate mask 0x00F10000) | +0xB0 | memory card interface |
| +0x10 | GPU | +0xC0–+0xDC | I2S |
| +0x30 | Venezia | +0xE0–+0xE8 | SrcMix |
| +0x34 | VIP | +0xF0 | SPDIF |
| +0x50–+0x68 | DMAC0–6 | +0x100 | GPIO |
| +0x70, +0x74 | CSI0, CSI1 | +0x104, +0x108, +0x10C | SPI0 (Syscon), SPI1 (motion), SPI2 (OLED) |
| +0x80, +0x84 | DSI0, DSI1 | +0x110, +0x114 | I2C0, I2C1 |
| +0x88 | IFTU | +0x120–+0x138 | UART0–6 |
| +0x90, +0x94, +0x98 | USB0–2 | +0x160, +0x164 | LPDDR2 main, sub |
| +0xA0–+0xAC | SDIF0–3 | +0x170 | timers |
| | | +0x178 | SPM32 (mask 4), SPM128 (mask 8); in the gate page also the 0x1D000000 page (mask 0x10) |
| | | +0x190 | Bigmac or the eMMC crypto engine (cleared by secure kernel command 0xD01) |

The kernel reaches these through `ScePervasiveForDriver` exports in SceLowio, which do
read-modify-write updates of the bits.

### UART clocks

One word per UART at 0xE3105000 + n × 4: bits 17:16 select the input clock (0 off, 1 = 3 MHz, 2
and 3 about 12 MHz) and bits 15:0 are an integer prescaler; a prescaler of 0 stops the port. 115200
baud is 0x1001A and 3 Mbit/s 0x10001.

## Clock domains

ScePervasiveBaseClk, at 0xE3103000. Rates are nominal; "secure" words are writable only from the
secure world.

| Offset | Domain | Settings |
|---|---|---|
| +0x00 | ARM multiplier selector | bits 3:0, below |
| +0x04 | ARM divider | n = 0–8 gives (16 − n) / 16; 9 and above act as 0 |
| +0x10 | GPU: core selector in bits 31:16, MP fabric in 15:0 | 0 = 42, 1 = 55, 2 = 83, 3 = 111, 5 = 166, 7 = 222 MHz; 4 and 6 unmeasured |
| +0x20 | Venezia | 1–7 = 41, 55, 83, 111, 166, 222, 333 MHz |
| +0x30 | VIP | 1–6 = 41, 55, 83, 111, 166, 222 MHz |
| +0x40 | main crossbar, I/O bus and Cmep (secure), written as value \| 0x10000 | 2–6: main 56, 83, 111, 166, 222 MHz, the I/O bus and Cmep about half; 7 is documented as 333 / 166 / 166 |
| +0x44 | camera bus | 1–5 = 41, 67, 83, 133, 166 MHz |
| +0x50 | (secure) | Second Loader writes 1 before the ARM selector |
| +0x60, +0x64, +0xA4 | a clock output | a 4-bit divider and a source bit, gated by +0xA4 |
| +0x70 | audio | SceLowio writes 0x10000 or 0x10001 |
| +0x90, +0x94 | LPDDR2 main, sub (secure) | 1 = about 170 MHz, the only setting used |
| +0xA0, +0xC0 | (secure) | start and stop handshakes of SMC 0x110 |
| +0xB0 | memory card | 0x10000 = 20, 0x10001 = 40, 0x10002 = 60 MHz; 20 MHz by default |
| +0xC4 | GPU crossbar and Compat (secure) | 0 = 166 MHz (Compat 333); 1 and 2 below, the wiki and ScePower disagree on which is 111 |
| +0x100 | DSI1 pixel PLL | [Display](display.md) |
| +0x180 | DSI0 pixel PLL | [Display](display.md) |
| +0x1D0 | HDMI | enable |
| +0x1E0 | (secure) | written by SMC 0x110 |
| +0x1F0 | DMAC5 | 1 = 41, 2 = 83, 3 = 133, 4 = 166 MHz |
| +0x210 | audio | 0–2 |
| +0x214 | system clock | 0 = 222 MHz, 1 = 190 MHz |

The DSI pixel PLLs are the only programmable PLLs in BaseClk: reset and hold bits, a pre-divider,
a loop divider and a post-divider.

### The ARM clock

The 4-bit selector picks a fixed preset of 27.78 MHz (the developer wiki's base), measured for
all sixteen values: 0, 1, 2 and 11 give the lowest clock; 9 and 15 give the highest, ×18, 500 MHz
nominal and 497.1 MHz measured on a DevKit. Bit 4 is not decoded: 16 equals 0. The presets fall
into two families — 41.7, 83.3, 125, 166.7, 250, 333 and 500 MHz (selectors 1, 3, 5, 7, 9, 10, 12,
13, 15), and 111.1, 222.2 and 444.4 MHz (4, 6, 8, 14) — integer divisions of 1000 and 1333 MHz.
PERIPHCLK is half the core clock; at selector 9 the L2 runs at half rate, at 15 at full rate.

| Writer | What it does |
|---|---|
| Second Loader, cold boot | sets VDDA from Vid +0x08; gate ARM = 0, reset ARM = 0x1000F; BaseClk +0x00 = 1, +0x30 = 0, +0x50 = 1; a handshake on +0xC0 bit 0; a gate pulse 0x00C00000; +0x00 = 7 (333 MHz); ScePervasive2 +0xC00 = 0; gate ARM = 0x10000. Every write is polled until it reads back |
| SceLowio `ScePervasiveForDriver_E9D95643(selector, n)` | the routed change below; the divider is written as 16 − n with n from 8 to 16. Refuses selectors 0, 2, 11 and 15 |
| ScePower `kscePowerSetArmClockFrequency` | maps MHz to selector 1, 3, 4, 5, 6, 7 or 14; refuses anything above 444 MHz |

The secure kernel loader, SceDriverTzs and NSKBL never write the ARM selector.

**Routed switching.** SceLowio never changes the selector in one step. A 13 × 13 table gives up
to four intermediate selectors for each pair, written with interrupts off on the calling CPU:

| From → to | Writes |
|---|---|
| 1 → 14 | 5, 13, 6, 14 |
| 1 → 15 | 7, 15 |
| 1 → 9 | 10, 9 |
| 4 → 1 | 12, 3, 1 |
| 8 → 1 | 6, 13, 5, 1 |
| 7 → 9 | 10, 9 |
| 14 ↔ 15, 8 ↔ 9, 4 ↔ 12, 6 ↔ 13 | direct |

A route crosses between the two families only between neighbours less than 12.5 % apart (125 ↔
111, 250 ↔ 222, 500 ↔ 444), and the L2 ratio changes at a constant core clock.

### GPU, bus and the other domains

**GPU.** SceLowio's setter and the secure world both require each half of +0x10 to be at most 7.
ScePower goes up to 222 MHz, keeps the MP fabric at or above the core, and picks VDDG: Vid +0x48
up to 111 MHz, +0x4C or +0x44 (by SoC revision) up to 166 MHz, +0x40 at 222/222. It takes the
highest voltage any of GPU, GPU crossbar and Compat needs. A change runs with interrupts off:
SMC 0x11B(0xF00, 0), at least 3 µs of system time, the write to +0x10, SMC 0x11B(0xF00, 1). SMC
0x11B writes a mask to SceGrab +0x200/+0x204 and polls +0x208/+0x20C until the GPU's bus masters
are idle; it returns 0, or 0x803F0B00 for a mask above bit 11. SceGpuEs4's hooks around the change
only note the new rate (`PVRSRVDevicePre/PostClockSpeedChange` without idling the GPU). A request
of 0 MHz goes through another SceLowio export instead.

**GPU crossbar.** SMC 0x114 operation 2 sets +0xC4 and refuses 3 and above, operation 3 reads it
back; ScePower's maximum is 166 MHz, and the secure kernel loader writes 0 at boot. The wiki gives
1 = 111 and 2 = 83 MHz, but `kscePowerSetGpuXbarClockFrequency` maps requests below 84 MHz to 1,
84–111 MHz to 2 and 112–166 MHz to 0, and its start asks for 111 MHz (2): 2 = 111 and 1 = 83 is
the reading that fits ScePower (with Compat 222 at 2, half of it, as 333 is at 0); not measured.
ScePower waits for a vblank before the write, and makes it only while Compat's clock is 0, raising
VDDG first to the crossbar's ID (+0x48 to 111 MHz, the 166 MHz word above).

**Main bus.** Second Loader sets 6. SMC 0x114 operation 0 accepts only 2–6 and steps through a 5 ×
5 route table (6 → 5 writes 4, 5; 5 → 6 writes 4, 6). ScePower's maximum is 222 MHz. Second
Loader's Cmep delay table has entries for selectors 2–7: 27, 42, 56, 83, 111 and 166 MHz.

**DRAM.** Second Loader writes +0x90 = 1 and then trains LPDDR2 with timing tables chosen by the
device's MR5 and MR8 registers; the secure kernel loader sets +0x94 = 1.

**System clock.** `kscePowerSetSysClockFrequency` selects +0x214 = 1 for requests up to 190 MHz
and 0 for 191–222, raising VDD first; SceLowio accepts only 0 and 1.

## The clock generator

SceClockgen drives a P1P40167 derivative on I2C bus 0 at address 0xD2, fed by a 27 MHz crystal.
Its outputs are the 22.5792 or 24.576 MHz audio clock, 48 MHz (the main Kermit UCLK, always on;
pin 3, also the eMMC clock), 37 MHz with spread spectrum (pin 11, the SoC's PLL reference), a
22.5792 MHz camera clock and a buffered 27 MHz copy for WLAN and Bluetooth. Register 0 holds the
vendor ID in bits 3:0 and the revision in bits 7:4; register 1 bit 2 enables the motion clock
(revision 2 and later).

At boot SceClockgen reads registers 0–2 one byte at a time (index | 0x80) and, for vendor IDs 3,
4, 7–9, 0xC and 0xF, writes register 2 bits 2:0 = 1: a down-spread of 0.5 %. Its spread setter maps
levels 1, 2, 4 and 6 to 0.5, 1, 2 and 3 %. For revision byte 0x4F it also writes registers 3–6:

| Spread level | Register 3 | Register 4 | Register 5 | Register 6 |
|---|---|---|---|---|
| 1 | 0x6D | 0xA5 | 0x5F | 0x89 |
| 2 | 0x6D | 0xA4 | 0x4D | 0x7A |
| 4 | 0x6D | 0xA7 | 0x7B | 0x61 |
| 6 | 0x6D | 0xA3 | 0x37 | 0x46 |

No 3.65 module imports `sceClockgenSetSpectrumSpreadingForDriver`.

Measured on a DevKit against the 48 MHz timer source, both PLL families run 0.58 % below nominal:
an ARM reference of 27.616 MHz, and timer source 0 at 220.9 MHz instead of 222.2.

## Voltages

`sceSysconCtrlVoltageForDriver(rail, value)` (NID 0x7F198FA2) sends Syscon command 0x088E with
the two bytes rail and value:

| Rail | Name | Consumers |
|---|---|---|
| 1 | VDD | IFTU, DMAC, the internal and camera buses |
| 2 | VDDA | ARM cores and L2 |
| 3 | VDDC | the codec engines (Venezia, AVC) |
| 4 | VDDG | GPU core and GPU crossbar |

The value is in 10 mV units. ScePower sends 0x8A − vid, where vid is a word of ScePervasiveVid.
On boards whose hardware information byte 2 is below 0x60 or equals 0x70 (the DevKit's is 0x41),
SceSyscon sends values of 0x40 and more as 0x8C − value and accepts only 0x4D–0x8C there; other
boards take them raw. Ernie maps rails 1–4 to PMIC registers 0x81–0x84, subtracts a per-unit trim
byte from its configuration block, clamps the result to 0x3F and sends it: a 6-bit code, 0 the
highest voltage (nominally 1.40 V) and 0x3F the lowest (0.77 V). No command reads a rail back.

**VDDA by ARM clock** (ScePower's selector-to-word table):

| ARM clock | Vid word | Measured on a DevKit |
|---|---|---|
| 41, 83, 111 MHz | +0x14 | 0x31, 0.89 V |
| 166 MHz | +0x10 | 0.89 V |
| 222 MHz | +0x0C | 0x2F, 0.91 V |
| 333 MHz | +0x08 | 0x27, 0.99 V |
| 444 MHz | +0x04 | 0x1F, 1.07 V |

Selectors 9 and 15 (500 MHz) map to slot 0, which ScePower never loads; Sony defines no voltage
for 500 MHz. ScePower raises the voltage before a clock increase and lowers it after a decrease;
at 444 MHz it also turns off the automatic idle clock-down.

**The Vid table**, the developer wiki's example chip: VDDA +0x00–+0x14 = 0, 0x1F, 0x27, 0x2F,
0x31, 0x31; VDDG +0x40–+0x4C = 0x1D, 0x22, 0x2E, 0x25; +0x60–+0x6C = 0x1D, 0x27, 0x2E, 0x30; VDD
+0xA0–+0xAC = 0, 0x1E, 0x27, 0x2E. Second Loader sends bus selector 6, and anything outside 2–5,
to Vid +0xA4.
