# Audio

How the PlayStation Vita's audio hardware works and how firmware 3.65 (DevKit and retail) drives
it: the I2S units, the SrcMix sample-rate converters, the Aclkgen sample clocks, SPDIF, the codec
and the DMA that carries samples between them. Traced on a DevKit and on a retail PCH-1000.

## Summary

- **I2S is configured once and then left alone.** At boot `SceAudio` brings up I2S7, the
  speaker and headphone output, and I2S3, the unit I2S7 is slaved to, in 12 register accesses.
  I2S1 is enabled when the microphone is used. Otherwise the CPU never touches an I2S register,
  even while sound plays.
- **Samples reach I2S only by DMA, through two SrcMix units.** The mixer's buffer goes from DRAM
  into SrcMix0, SrcMix0's output into SrcMix1, and SrcMix1's output into the I2S7 FIFO. BGM and
  voice ports bypass the mixer and go straight to the converters' other inputs.
- **The playback units have no interrupt.** Only I2S0, I2S1 and I2S2 have one, and its handler
  is an error stop for the capture paths. Playback is released by DMA completion.
- **Everything runs at 48 kHz by default.** Aclkgen divides the 24.576 MHz audio master clock
  to 48 kHz for every SrcMix port; 44.1 kHz and eight other rates come from the same divider.

## The audio cluster

Everything lives in 0xE0420000–0xE04DFFFF. `SceAudio` maps each block separately. It takes the
I2S bases, interrupt numbers, Pervasive ids and master/slave relations from four tables in its
read-only data.

| Block | Base | Size | Interrupt | Role |
|---|---|---|---|---|
| I2S0 | 0xE0420000 | 4 KiB | 193 | source of the capture/loopback path; not enabled at boot |
| I2S1 | 0xE0430000 | 4 KiB | 194 | microphone input; enabled when it is used |
| I2S2 | 0xE0440000 | 4 KiB | 196 | not enabled at boot |
| I2S3 | 0xE0450000 | 4 KiB | — | master of I2S0, I2S1 and I2S7 |
| I2S4 | 0xE0470000 | 4 KiB | — | slave of I2S5 |
| I2S5 | 0xE0460000 | 4 KiB | — | master of I2S2 and I2S4 |
| I2S6 | — | — | — | does not exist (no base, Pervasive id 0xFF) |
| I2S7 | 0xE0490000 | 4 KiB | — | speaker and headphone output, slave of I2S3 |
| SrcMix0–2 | 0xE04A0000 + n × 0x10000 | 4 KiB | — | sample-rate converters and mixers, microcoded |
| SPDIF | 0xE04D0000 | 16 KiB | — | set up at boot; 0xE04D8000 is its DMA data port |
| Aclkgen | 0xE04DC000 | 4 KiB | — | sample clocks for the SrcMix ports |

I2S4 and I2S5 are swapped in address order, in both the base and the Pervasive-id tables. The
Pervasive ids of I2S0–7 are 0, 1, 2, 3, 5, 4, (none), 7.

Almost all CPU traffic into the cluster is SrcMix programming: at boot the firmware pushes 35
commands into the three units, 13,661 words in all, 13,548 of them microcode and coefficient
uploads. The rest are the 12 I2S accesses, 68 Aclkgen and 44 SPDIF accesses, and SrcMix commit and
status words.

## Power and reset

Each unit has a reset bit in Pervasive Reset (0xE3101000) and a clock gate in Pervasive Gate
(0xE3102000), at +0xC0 + id × 4 for I2S, +0xE0 + n × 4 for SrcMix and +0xF0 for SPDIF. `SceAudio`
reaches them through `SceLowio`'s `ScePervasiveForDriver` exports.

An I2S unit is brought up with: reset set, gate off, gate on, reset released. SPDIF and the three
SrcMix units get a shorter sequence: gate on, then a clear of the reset bit (already clear).
SrcMix2 is gated off again at the end of boot; it is the microphone path's converter and is
enabled when that is used.

At the same initialisation `SceAudio` writes BaseClk (0xE3103000) +0x210 = 1 and Pervasive Misc
(0xE3100000) +0x190 = 1 (`ScePervasiveForDriver_A1D2E440`, which writes through the Misc base);
the gate page reads as zero from +0x190 up. Neither changes afterwards.

The Vita OS's suspend leaves the I2S units and converters held in reset and gated off, with BaseClk
+0x70 at 0: whatever runs after it brings every unit up again. A unit touched while gated off or in
reset stops the core with an external abort. DMAC4's reset and gate (+0x60) are secure registers:
they read as 0 from the Vita OS's kernel and from Linux, writes from either do not stick, and
DMAC4 runs regardless.

## I2S

### Registers

| Offset | Access | Values written | Meaning |
|---|---|---|---|
| +0x04 | W | 0x100, then 0x1 on a slave | start/mode: a master is left at 0x100, a slave at 0x1 |
| +0x10 | W | 0x2810 | format word, the same for every unit and every mode |
| +0x14 | R | — | status; bit 1 is an error/underrun flag |
| +0x18 | W | 1 | slave set-up |
| +0x20 | W | 2 | slave set-up |
| +0x24 | W, R | 1 | slave set-up; read back to close the sequence |
| +0xF8 | W | 0 | cleared on enable |
| +0x100 | DMA | — | sample FIFO, only ever a DMA address; the DMA lengths select a 16-byte modulo window, so writes land in +0x100..+0x10F |

These are the only values the firmware ever writes to an I2S unit, whatever the rate, output or
device. The format is fixed at 16-bit stereo, the rate comes from the converters' clocks, and
nothing is reconfigured at run time. The firmware never reads a FIFO level, so it reveals nothing
about the FIFO's depth.

### Enable sequence

The default output unit is I2S7. Because it slaves to I2S3, the enable routine brings up I2S3 in
the middle of I2S7's sequence:

| Step | Access | Value | What |
|---|---|---|---|
| 1 | Pervasive Reset +0xDC | 1 | reset I2S7 (Pervasive id 7) |
| 2 | Pervasive Gate +0xDC | 0, then 1 | cycle I2S7's clock gate |
| 3 | Pervasive Reset +0xDC | 0 | release I2S7 |
| 4 | I2S7 +0x10, +0xF8, +0x04 | 0x2810, 0, 0x100 | I2S7 format and start |
| 5 | Pervasive Reset/Gate +0xCC | as steps 1–3 | I2S3 out of reset |
| 6 | I2S3 +0x10, +0xF8, +0x04 | 0x2810, 0, 0x100 | I2S3, the master |
| 7 | I2S3 +0x24 | read | end of I2S3 |
| 8 | I2S7 +0x18, +0x24, +0x20 | 1, 1, 2 | I2S7 slave set-up |
| 9 | I2S7 +0x04 | 1 | I2S7 now runs as a slave |
| 10 | I2S7 +0x24 | read | end of I2S7 |

### Read-back

After the enable sequence +0x08 and +0x0C read 0x100 and 0x100 on I2S3 and 0x103 and 0x101 on
I2S7, and I2S7's +0x14 reads 1; I2S3's +0x18 reads 7 though nothing writes it. +0x00 and +0x04 read
as 0. The values are the same under the Vita OS and after the same sequence from Linux.

### Interrupts

Only I2S0, I2S1 and I2S2 have an interrupt (193, 194, 196). The handler reads +0x14. If bit 1 is
set and the unit's capture stream is active, it waits for that stream's DMA and stops it, removes
the unit from the enabled mask and puts the unit back into reset. It never writes an I2S register
to acknowledge. The streams it can stop are the I2S0 capture and the I2S1/I2S2 input chains,
never playback.

## Clocks

### The audio master clock

BaseClk +0x70 selects the audio master clock. `ScePervasiveForDriver_925D9D24(n)` writes
0x10001 for n = 1 and 0x10000 for n = 0. Every caller (`SceAudio` and both codec drivers) passes 0,
so the register only ever holds 0x10000, which is 24.576 MHz: the divider table below is built for
it. The Vita never switches to a 44.1 kHz-family master clock; it synthesises those rates with
dual-modulus division.

### Aclkgen

Aclkgen derives three clocks per SrcMix unit: clock A paces input port +0x100, clock B input port
+0x140, and clock C the outputs at +0x200 and +0x240. Clock k of unit u is a word pair at
+0x08 + u × 0x18 + k × 8:

- word 0 = d | n0 << 16;
- word 1 = (d − 1) | n1 << 16, or word 0 again when n1 = 0;
- rate = 24.576 MHz × (n0 + n1) / (d × n0 + (d − 1) × n1): n0 periods of d and n1 of d − 1;
- bit 3u + k of +0x00 enables the clock.

| Rate (Hz) | 48000 | 44100 | 44184 | 32000 | 24000 | 22050 | 16000 | 12000 | 11025 | 8000 |
|---|---|---|---|---|---|---|---|---|---|---|
| d | 512 | 558 | 557 | 768 | 1024 | 1115 | 1536 | 2048 | 2230 | 3072 |
| n0 | 1 | 41 | 70 | 1 | 1 | 82 | 1 | 1 | 17 | 1 |
| n1 | 0 | 106 | 249 | 0 | 0 | 65 | 0 | 0 | 130 | 0 |

The 44100 row is exact: 24.576 MHz × 147 / 81,920 = 44,100 Hz.

**+0x100 is a reload strobe.** When the driver rewrites a clock that is already running, it writes
that clock's enable bit to +0x100; a clock being switched on goes through +0x00 alone. At boot all
three units' clocks are set to 48 kHz and enabled (+0x00 ends at 0x1FF); unit 0 is programmed
twice, so its second programming writes +0x100 = 0x007, and later reprogramming writes 0x038,
0x1C0, 0x005 and 0x030.

## The codec

I2S7 feeds the WM1803E codec on I2C bus 0 (7-bit address 0x1A), whose register map resembles the
WM8962's; other hardware revisions use a second codec driver (`codec_cx.skprx`). `SceCodec`'s own
initialisation is about ten writes (reset, clocking, a write-sequencer start). The bulk of the
roughly 3,900 writes during boot comes a couple of seconds later, when the codec is first used:
its DSP program and coefficients (registers 0x2000 and up) and the routing scripts. Speaker versus
headphone is chosen inside the codec, not by selecting another I2S unit. The audio interface format
(R7) and the FLL (R155 and up) are never written, so the codec stays an I2S slave clocked from
MCLK. On the handheld the system volume is applied in the codec.

Under the Vita OS the DevKit's codec reads as a WM8962 (R15 0x6243, customer ID 0, revision D in
R1): R7 is 0x0002, an I2S slave with 16-bit words, and R8 0x01E4 keeps SYSCLK on. Sony's driver
picks another register script for customer ID 1.

Each press of a volume button writes the codec's headphone volume (R2, R3, left and right) and
speaker volume (R40, R41) once, one step per press: the speaker goes 0xED, 0xEC, 0xEB downwards.
The writes come from a kernel driver thread, not from SceShell; the same thread also writes R40
and R41 about six seconds into the boot.

## SrcMix

Each SrcMix unit has two input streams and two outputs and runs microcode the firmware uploads at
boot. It is programmed through a command FIFO that writes into internal registers, which are not
mapped into the address space.

| Offset | Access | Meaning |
|---|---|---|
| +0x000 | W | command FIFO: the command word, then its parameters |
| +0x080 | W | commit: 0 opens a command, 1 executes it, 0x100 aborts or clears an error |
| +0x084 | R | status: 0 idle/done, bit 8 error |
| +0x090..+0x098 | W | 0x00010001 each, units 0 and 1 only |
| +0x100 | DMA | input stream A (clock A) |
| +0x140 | DMA | input stream B (clock B) |
| +0x200 | DMA | output (clock C), to the next unit or to I2S |
| +0x240 | DMA | a second, independent output of the same mix (clock C) |

The driver's idiom for every command: wait for status 0, write commit = 0, push the command word
and its parameters, write commit = 1, wait for status 0 again.

### Commands

Configuration commands have the form 0x20RRNN: write NN + 1 parameter words to the internal
registers starting at register RR. The ranges the driver writes are contiguous (0x10–0x11,
0x12–0x18, 0x19, 0x1A–0x21, 0x22–0x28), one register file. Uploads use opcode 0x60 with a table
selector in bits 16–23.

| Command | Parameters | Purpose |
|---|---|---|
| 0x20 | none | reset/clear |
| 0x60, 0x120060, 0x280060, 0x300060 | 0x100, 0x586, 0x400, 0x71E words | microcode and coefficient uploads, 18,064 bytes in all, the same to each unit |
| 0 | none | finish the upload |
| 0x201900 | 1 | register 0x19, once at init |
| 0x201206 | volL << 7, volR << 7, 0x4A4D, 0x2526, 0x80000, 0x2526, 0x1293 | registers 0x12–0x18: volume, then fixed parameters |
| 0x201A07 | 0x400000 ×3, 0x7FFFFF, 0x1000, 1, 0x7FF000, 0x7FFFFF | registers 0x1A–0x21, fixed |
| 0x202206 | 0x80, 0x444444, 0x7FFFFF, 0x777777, 0x200, 0xFFFE80, 0x7FFFFF | registers 0x22–0x28, fixed |
| 0x201000 + n, 0x201100 + n | n + 1 words | registers 0x10/0x11: rates and routing; 0x2011NN leaves the output rate unchanged |

Apart from the volume, every parameter is a constant sent the same way to every unit at every
initialisation, so the converter's behaviour beyond conversion, mixing and volume is fixed by its
microcode. The parameters are 24-bit fixed-point values (unity 0x400000, full scale 0x7FFFFF), and
so are two of the four uploaded tables: the datapath is 24-bit. The effects the API offers (ALC,
compression, effect types) are applied in software, not here.

The rates and routing come from `SceAudioForDriver_28B3AF10(unit, rateA, rateB, rateOut)`. The
boot configures unit 0 as stream A in at 48 kHz, 48 kHz out, and unit 1 as stream B in at 48 kHz,
48 kHz out. A BGM port sets unit 1's stream A to its own rate and a voice port unit 0's stream B;
each converter then converts that stream to 48 kHz and mixes it in.

### Volume

Volume is an unsigned Q1.15 gain, 0x8000 = 0 dB, sent as vol << 7, so 0x400000 is unity at 24
bits. Units 0 and 2 are always at 0x8000. Unit 1, the last stage before I2S, takes
`SceAudioForDriver_15FB30DF(vol)` (at most 0x8000), re-applied at every re-initialisation. On a
PlayStation TV, SceAVConfig sets it from the system volume in 1 dB steps: step 30 is 0x8000
(0 dB), 29 is 0x7214 (−1 dB), 28 is 0x65AC (−2 dB), down to step 1 at 0x048A (−29 dB) and step 0,
mute. On the handheld SrcMix1 stays at 0 dB and the codec applies the volume.

### The second output

+0x240 is an independent output of the same mix. `SceAudioForDriver_81EB0AE5(path, buffer,
length)` path 1 runs its own DMA chain from SrcMix0's +0x240 into a RAM buffer while +0x200 keeps
feeding SrcMix1 and I2S. Path 0 instead reads the main stream after it has been redirected to RAM
(output mode 2, below); SceAVConfig's Bluetooth audio thread uses path 0, 512 frames at a time, and
hands the samples to `ksceBtSendAudio`. No module in 3.65 uses path 1.

## SPDIF

`SceAudio` sets SPDIF up once, after its gate and reset. In order: +0x3200 = 1, +0x2000 = 0,
+0x3000 = 0, +0x3204..+0x3230 = 0, +0x3234 = 0x1F0040 (0x1E0040 on a tool unit, a DevKit, unless its QA flag
is set and DIP switch 0xE5 is clear), +0x3238..+0x3248 = 0, +0x3200 = 0x400000, +0x0000 = 0,
+0x3200 = 0x80400000, +0x001C = 1. Each word of the two zeroed ranges is written twice. The data
port at 0xE04D8000 is only ever a DMA destination.

From Linux on the DevKit, the same script after the gate and reset, then memory into the data port
on DMAC4 channel 7 with destination request 0x1B, a destination burst of 0x100 and a 16-byte
destination modulo, plays the 16-bit stereo frames I2S7 takes, at 48 kHz, both channels in order
(SceAudio's own SPDIF tags have the same burst and modulo). +0x3200 then reads 0x88410000 and
+0x3234 reads 0 while the transfer runs.

`SceAudio`'s module start brings up I2S, then SPDIF, then SrcMix, and fails if any of them fails.

## The sample data path

All playback DMA is on DMAC4 (0xE0400000), 16-bit stereo, 4 bytes per frame, 48 kHz. The DMA
channel of a converter input is unit × 3 + input.

| DMAC4 channel | Source | Destination | Tags |
|---|---|---|---|
| 0 | DRAM mix buffer | SrcMix0 input A (0xE04A0100) | 3,840- and 256-byte buffers, each as two tags (N − 16, then 16 bytes) |
| 2 | SrcMix0 output (0xE04A0200) | SrcMix1 input B (0xE04B0140) | 3,840- and 256-byte tags, alternating; the first reads 32 bytes from the null page |
| 5 | SrcMix1 output (0xE04B0200) | I2S7 FIFO (0xE0490100) | 3,840- and 256-byte tags, alternating; the first reads 256 bytes from the null page |
| 1 | voice port buffer | SrcMix0 input B (0xE04A0140) | while a voice port plays |
| 3 | BGM port buffer | SrcMix1 input A (0xE04B0100) | while a BGM port plays |

The null page at 0x1D000000 reads as zero and ignores writes.

**Ports.** A process can open up to eight MAIN ports (48 kHz only), one BGM, one voice and one
extension port. MAIN ports are 16-bit mono or stereo; their grain is a non-zero multiple of 64
frames up to 65,472. BGM and voice ports may also run at the other rates.

**The mixer.** `SceAudio`'s mixer thread mixes the MAIN ports of every process in 32-bit, with
per-port volume, and narrows to 16-bit with a saturating rounding shift right by 8. BGM and voice
ports are only volume-scaled in software and go straight to their converter inputs.

**The home screen music** is a BGM port. SceShell plays `pd0:data/systembgm/home.at9` (ATRAC9,
decoded by the shell), so it reaches I2S through channel 3, SrcMix1 and channel 5. The file is on
the pd0 partition, which a console gets from the factory and from the separate "preinst" update;
the main system update does not contain it.

**Chains and pacing.** Each buffer is queued as a DMA tag chain with physical addresses at both
ends; the SrcMix destination ports are fixed once at init, and only the source and length change.
While the DMA path is active, nothing in the driver times the audio: each new buffer is chained
behind the running one, at most one is outstanding, and the converters' sample clocks set the pace.
DMA completion releases `sceAudioOutOutput`. When a stream has no DMA path, the driver instead
sleeps one buffer's duration on the process clock.

**Destinations.** SceAVConfig sets an output mode per stream with
`SceAudioForDriver_AC9383D0(stream, mode)` from its output-device status. Stream 0 is the SrcMix1
output chain, and its mode picks that chain's destination:

| Mode | Destination | Used for |
|---|---|---|
| 0 | the I2S FIFO | speaker and headphones |
| 1 | the SPDIF data port, 0xE04D8000 | HDMI (output device 8); HDMI audio uses no I2S unit |
| 2 | a RAM buffer, or the null page until one is supplied | Bluetooth (output device 16), drained by SceAVConfig's Bluetooth audio thread |

Stream 1's mode only enables the capture of +0x240.

**Pacing.** Each side of a channel waits on a request ([DMA controllers](dmac.md#the-command-word)):
the destination's in command bits 23:19, the source's in 18:14, with the burst each moves in the
tag's block size word. Tags read from a playing DevKit:

| Channel | Path | Command | Block size |
|---|---|---|---|
| 0 | RAM → SrcMix0 input A | 0x1A80000 | 0x00100000 |
| 2 | SrcMix0 output → SrcMix1 input B | 0xC54000 | 0x00100010 |
| 5 | SrcMix1 output → I2S7's FIFO | 0xA5C000 | 0x00800010 |
| 5 | SrcMix1 output → SPDIF | 0xDDC000 | 0x01000010 |

The second tag of each buffer adds the completion interrupt (bit 12). `SceAudio` ORs the output's
request into channel 5's base command 0x5C000: 0xA00000 for I2S7, 0x900000 for I2S4, 0xD80000 for
SPDIF. The DevKit with HDMI connected plays in mode 1 (SPDIF); `SceAudioForDriver_AC9383D0(0, 0)`
moves the next buffers to I2S7.

I2S needs no converter: from Linux, with only the I2S enable sequence above, memory into I2S7's
FIFO with command 0xA00000 and a destination burst of 0x80 runs at 48 kHz (9,600 bytes in 48.7 ms,
192,000 in 998.8 ms). Without the burst the transfer stops after 64 bytes.

**Capture.** The microphone runs the other way: I2S1's FIFO, DMAC4, SrcMix2, DMAC4, a ring buffer.
Its chain names the destination by virtual address. I2S1 comes up as I2S7 does, a slave of I2S3
(the same register values). Read on the DevKit while a voice port recorded: channel 6 carries
I2S1's FIFO (0xE0430100) into SrcMix2 input A in 128-byte tags, command 0xCB9000 (destination
request 0x19, source request 0x0E: I2S1) with block size 0x00100080, and channel 8 SrcMix2's output
to the ring. From Linux, I2S1's FIFO read straight into memory on request 0x0E with a 0x80-byte
source burst records at 48 kHz; I2S1 carries the codec's ADC as stereo frames.

**The microphones.** `SceAudioIn` asks `SceCodec` for one of three input set-ups
(`SceCodecForDriver_C1DB7BAF`), each a short register script on the WM8962's input side:

| Mode | Input | R0 / R1 | R0x20 / R0x21 | R0x25 / R0x26 | R0x22 |
|---|---|---|---|---|---|
| 0 | IN1L through the left input PGA | R0 0x127 | R0x20 0x20 | R0x25 0x18, R0x26 0 | 8 (left PGA to MIXINL) |
| 1 | IN1R through the right input PGA | R1 0x127 | R0x21 0x20 | R0x26 0x18, R0x25 0 | 1 (right PGA to MIXINR) |
| 2 | IN4L through the left input PGA | R0 0x119 | R0x20 0 | R0x25 0x11, R0x26 0 | 8 |

R0x11D gets 2 (modes 0 and 2) or 3 (mode 1). `SceAudioIn` starts in mode 2; `SceAVConfig` sets 0 for
the built-in microphone and 1 when its output device is 0x400 (a headset with a microphone), and
other values for the PS TV and USB and Bluetooth inputs. A DevKit recording through a voice port
left mode 0 in the codec: IN1L, the left PGA at 0x27, MIXINL at 4, ADCL; the right input off, and
MICBIAS off.
