# Cameras

The PS Vita's two cameras: the sensors, the serial camera receivers (CSI) and the capture engines
(CIF) that write frames to memory, and how firmware 3.65's `SceCamera` (`camera.skprx`) and
SceLowio drive them.

## Summary

- **Two VGA sensor modules ("OV2B1AG")**, both at I2C address 0x74: the front camera on I2C bus 1,
  the back camera on bus 0. The driver programs them with register scripts; no firmware is
  uploaded to them.
- **Each port is a serial receiver and a capture engine.** The capture engine writes planar YUV
  4:2:2 into one of three buffers in SRAM and interrupts when a frame is done.
- **Other formats are conversions.** YUV 4:2:0, ABGR and ARGB come from the YUV 4:2:2 buffer
  through IFTU2 ([Display](display.md#iftu)).

## Hardware

| Port | CSI | Interrupt | CIF | Interrupt |
|---|---|---|---|---|
| 0 | 0xE3050000 | 160 | 0xE3020000 | 166 |
| 1 | 0xE3060000 | 162 | 0xE3030000 | 168 |

On a console with hardware information 0x416000, camera n uses port 1 − n, so port p's sensor is
on I2C bus p. The CSI interrupt handler acknowledges nothing and returns at once.

| Resource | Use |
|---|---|
| ScePervasiveGate +0x70 + 4p, bit 0 | port p's clock; SceLowio enables it before programming and starting the CIF and disables it when the receiver shuts down |
| ScePervasiveReset +0x70 + 4p, bit 0 | port p's reset |
| ScePervasiveMisc +0x144 | 1 holds both receivers and capture engines off; it reads 1 after a cold reset, SceLowio's CSI resume writes 0 (`ScePervasiveForDriver_5B4EF352`) and no decompiled 3.65 module calls the setter, `_0C1A7FFA`. While it is 1 the sensor streams, the CSI's status words stay zero and no CIF frame finishes (DevKit) |
| ScePervasiveBaseClk +0x44 | the camera bus clock, up to 166 MHz |
| the clock generator's camera clock | `SceClockgenForDriver_06663ECA` on, `_82F39378` off (22.5792 MHz); on the generator revision 0x2F those functions leave the generator's registers alone |
| GPIO0 port 9 | by its use a reset shared by both sensors; ports 10 and 11 the sensors' power-down lines |
| `SceCameraSRAM`, physical 0x1C000000, 0x1C2000 bytes | three frame slots shared by both cameras |

The serial interface's protocol is not identified: the name CSI does not settle CSI-2 against
CCP2, and OmniVision's material for the OV7738 lists SMIA and CCP2.

## The sensors

The developer wiki's component list calls the modules OV7738-based; the driver expects the ID of
an OV7735.

- Register addresses are 16-bit, big-endian, and auto-increment over bursts of up to 60
  registers. Masked script entries are read-modify-write, so the sensor must read back what was
  written.
- Chip ID: 0x300A and 0x300B read 0x77 and 0x35. The driver then reads the revision, 0x302A; a
  value with (revision & 0xEF) ≠ 0xE0 sets a variant flag that only changes the 50/60 Hz banding
  values and turns on flicker polling of 0x3C0C.
- Software reset 0x0103 bit 0; streaming 0x0100 bit 0.

**Start:** power up and software reset; an initialisation script of 128 entries and another of
79; the variant's tail; then the format, resolution, frame-rate and range scripts, the last of
which ends with 0x0100 = 1 (stream on).

**Frame rate.** The eleven frame-rate scripts set HTS (0x380C/0x380D), VTS (0x380E/0x380F) and the
system divider (0x3035 bits 7:4). With the format script's PLL — 0x3036 / (0x3037 bits 3:0 × (0x3037
bit 4 ? 2 : 1)) = 17 — every script satisfies fps = 48036480 / (divider × HTS × VTS) to within
0.2 %, for a sensor input clock of 2.8256753 MHz per unit of the PLL ratio. The "3" and "7"
settings run at 3.75 and 7.5 fps, which the per-rate read timeouts reflect.

**Geometry.** The sensor produces the target size itself (0x3808–0x380B); the CIF is given the
same size and does not crop.

## The capture engine

SceLowio's CSI driver (`SceCsiForDriver_2AFEA1B0`) programs a CIF:

| Offset | Meaning |
|---|---|
| +0x00 | write 1 to stop |
| +0x04 | write 1 to start |
| +0x08 | bit 0: running |
| +0x0C | 0x301100 \| (mode >> 4) |
| +0x24 | 0xFF0000 \| (mode & 0xF); mode 0x10 planar YUV 4:2:2, 0x11 packed, 0x30 raw |
| +0x34, +0x3C | width, height |
| +0x4C, +0x54, +0x58 | buffer 1: Y, U, V |
| +0x78, +0x7C, +0x80 | buffer 2: Y, U, V |
| +0x84, +0x88, +0x8C | buffer 3: Y, U, V |
| +0x50, +0x5C | Y pitch, chroma pitch |
| +0xB4 | the buffer just finished, 1–3 |
| +0xBC | bit 24: frame done, write 1 to clear |

The interrupt handler reads +0xBC, writes it back and passes +0xB4 to `SceCamera`. At 640 × 480 a
slot is 0x96000 bytes: Y at 640 × 480, then U and V at 320 × 480 each.
