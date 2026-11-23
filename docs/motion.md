# Motion sensors

The PS Vita's gyroscope, accelerometer and compass. On most consoles they sit behind a
microcontroller, "Barkley", which the SoC talks to over SPI1; one hardware variant has an IMU
directly on SPI1 instead. `SceMotionDev` (`motion.skprx`) is the kernel driver and SceMotion the
user library.

## Summary

- **The hardware information selects the variant.** Type 0x82 has an IMU on SPI1 and a compass on
  I2C; every other type, the DevKit and the PCH-1000 included, has Barkley.
- **Barkley is an STM32F100 with Sony's application.** Two application images ship in the system
  update; the factory boot loader and calibration are not in them.
- **Every exchange is a 59-byte full-duplex SPI frame** of sub-packets, sent every 8 ms while
  sampling.
- **Units come from calibration records** stored per console, read from Barkley or, for newer
  firmware, from Syscon.

## Variants

| Hardware information & 0xFF0000 | Sensors |
|---|---|
| 0x820000 | an IMU on SPI1 whose WHO_AM_I (register 0x75) reads 0xAF, set up for ±2000 dps, ±4 g and 500 Hz, and an AK09911 compass on I2C bus 1 at address 0x18 |
| anything else | the Barkley microcontroller on SPI1 (0xE0A10000) |

## Barkley

The developer wiki identifies the DevKit's Barkley as an STM32F100R8H6B (64 KiB flash, 8 KiB RAM)
and the retail one as a private STM32P10SoE variant. Its board table connects MCU ball F6 to Kermit
ball A26 and B5 to E25 (on the standard TFBGA64 part, PC6 and PD2), and describes B7 (PC10) as
pulled down. Sony's application configures PC6 as an open-drain output released high, PC10 as an
input with pull-up and PD2 as a floating input; it drives PC6 low before shutting SPI down to
sleep and releases it after waking. On a retail PCH-1000 the compass behind Barkley is an AK8975C
(developer wiki); the accelerometer is an analog Kionix KXTC9-2050 whose X, Y and Z outputs go to
the MCU's ADC.

**Firmware.** The system update carries two applications, `motionC-00.pkg` and `motionC-01.pkg`.
Each payload has a 16-byte header — a big-endian length at +6 and the flash offset at +8 — and every
payload byte after it is inverted. Both are 0xC400 bytes for flash 0x08003000–0x0800F400, with an
initial stack pointer of 0x20000400 and reset vectors 0x0800A325 (00) and 0x0800B7CD (01). The
factory part of the flash, 0x08000000–0x08003000 and 0x0800F400–0x08010000, is not in the
updates.

Application 01 expects a 24 MHz external oscillator: its clock table, keyed by system clock and
oscillator frequency, selects the PLL at 24 / 6 × 4 = 16 MHz. It uses SPI2 as the slave of the
SoC's SPI1, with DMA channels 4 and 5 moving 0x3B-byte (59) frames between SPI2's data register and
two RAM buffers, plus I2C1, the ADC, TIM1, AFIO and EXTI. Both applications also touch 0x40011C00,
which is GPIOF on high-density STM32F100 parts and reserved on low- and medium-density ones.
Application 01 reports device ID 0x1010.

## The SoC side

**Bring-up:**

1. Syscon 0x0887 with 1: motion power.
2. GPIO0 port 27 to output (drive), port 28 to input.
3. SPI1: +0x08 = 0x30001, +0x0C = 6, +0x14 = 0x20007, +0x24 = 0xF01.
4. Pervasive Misc +0x188 bit 0 cleared.
5. Syscon 0x088F (device reset) with (2, 0), 2 ms, then (2, 1).

A transfer fills the transmit FIFO, writes 1 to +0x10, waits for +0x10 bit 0 to read 1, then for
the transmit FIFO to drain, and checks +0x18 bits 1 and 0 before the receive and transmit levels
([Syscon](syscon.md#spi)).

**Frames.** Every exchange is 59 bytes in both directions: a length byte L = 3 + the sum of the
sub-packet lengths, the sub-packets `[command] [length] [payload …]`, a 0, and a checksum, the 8-bit
sum of bytes 0 to L − 2. L = 0 means no data.

| Command | Meaning |
|---|---|
| 0C 02 | device information; the reply, 0x07, carries the version at payload bytes 2 and 3 (length 0x18 or more) |
| 85 02 | a fallback query, by its use the boot loader's |
| 04 04 block f | a calibration block, for versions below 0x2000 |
| 06 03 mode | set the sampling mode |
| 0F 03 m | sampling control; 3 sleeps, 1 starts |
| 02 02 | a sample request, for versions below 0x2000 |

For versions 0x2000 and above the calibration comes from Syscon command 0x1390 [block, offset (16
bits), length] instead.

**Sampling.** An alarm, `SceMotionAlarm`, polls every 8 ms. Samples come back in sub-packet 0x02:
[02] [length] [two bytes] [sequence, 16 bits] [mask, 32 bits] [data]. Each nibble of the mask is
one sample: bit 1 gyroscope, bit 2 accelerometer, bit 3 magnetometer, 6 bytes each. Gyroscope and
accelerometer values are offset binary; magnetometer values are signed. Physical units come only
from the calibration records — 20 bytes each, class 0 accelerometer or 1 gyroscope, with a
reference value and the raw x, y and z — from which the user library derives offset and scale.

**Sampling modes.** `ksceMotionDevSetSamplingMode` submits a request only while acquisition is
stopped (driver state 2); during acquisition (state 1) it returns 0x80360003 without sending
anything. The request is `06 03 mode`. Barkley's application rejects modes of 8 and above and
maps modes 0–7 to packet formats 0, 1, 2, 3, 0, 1, 6, 7 with their own filter and deadline
settings. Modes 2 and 3 produce no samples on the normal path: mode 2's callback is empty, and mode
3's 61-byte encoding does not fit the 56-byte payload.

**Recovery.** When the driver's recovery flag is set it reads GPIO28, then for device IDs of
0x2000 and above with GPIO28 high adds a 16 ms delay before resetting the device; IDs below 0x2000
send an empty exchange and wait 2 ms whatever the pin reads. Either way the driver then goes on to
the real transfer: GPIO28 is not a ready signal it waits for.
