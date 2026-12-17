# Display

How the PS Vita puts a picture on its screen and on HDMI: the IFTU plane engines that read
framebuffers, the two DSI heads that stream video, the OLED panel behind DSI0 and the ADV7533 HDMI
bridge behind DSI1, and how firmware 3.65's SceDisplay, SceDsi, SceIftu (both in SceLowio),
SceOled and SceHdmi drive them.

## Summary

- **The pipeline is plane engine → DSI head → panel.** IFTU0 (planes a and b) feeds DSI0, the
  internal OLED or LCD; IFTU1 feeds DSI1, the HDMI bridge on a DevKit or a PS TV. IFTU2 is a
  separate one-shot colour conversion and scaling engine.
- **Every plane is double-buffered.** A flip writes the inactive bank and then selects it; the
  hardware switches at the next frame. Nothing waits for a plane interrupt.
- **Frame pacing is the DSI head's vertical blank.** `ksceDisplayWaitVblankStart` waits on the
  DSI interrupt's frame bit, routed as subinterrupt 1.
- **The DSI heads are Toshiba TC358768 transmitter cores** with a Sony timing generator and
  command queue in place of the TC358768's parallel input. The video stream is a small program
  of packet words.
- **The panels are commanded over SPI2 (OLED, LCD) and I2C1 (HDMI), never over DSI.**

## Blocks

| Block | Base | Interrupt | Role |
|---|---|---|---|
| IFTU0a, IFTU0b | 0xE5020000, 0xE5021000 | 204, 205 | planes a and b of display 0 |
| IFTU0 control (`SceIftuc0Reg`) | 0xE5022000 | | shared by IFTU0a and 0b |
| IFTU1a, IFTU1b | 0xE5030000, 0xE5031000 | 206, 207 | planes a and b of display 1 |
| IFTU1 control (`SceIftuc1Reg`) | 0xE5032000 | | |
| IFTU2 | 0xE5040000 | 255 | colour conversion and scaling, memory to memory |
| DSI0 (`SceDsi0Reg`) | 0xE5050000 | 213 | head 0: the OLED or LCD |
| DSI1 (`SceDsi1Reg`) | 0xE5060000 | 210 | head 1: HDMI |

Pervasive reset and gate +0x80 and +0x84 are DSI0 and DSI1, +0x88 the IFTU; Misc +0x140 and +0x148
are written 0 when a head is enabled and 1 when it is disabled. The DSI pixel PLLs are in BaseClk
at +0x180 (DSI0) and +0x100 (DSI1) ([Clocks](clocks-power.md)).

Head-to-display assignment: on a PCH-1000 and a DevKit, display 0 is DSI0 with IFTU0 and display 1
is DSI1 with IFTU1. On a PS TV (hardware flags byte 0 bit 3) display 0 is DSI1 on IFTU1a/1b.

## IFTU

SceIftu (`SceIftuForDriver`, library NID 0xCAFCFE50) exports nine functions:

| NID | Function |
|---|---|
| 0x0FCBF457 | set CSC parameters 1 |
| 0xD64F4C6B | set CSC parameters 2 |
| 0xE6EE2C6B | `ksceIftuSetOutputFormat(plane, width, height, format, mode)` |
| 0x7CE0C4DA | `ksceIftuSetInputFrameBuffer(plane, state, sync, flag)` |
| 0x357EAE24 | set alpha (planes 1 and 3, the b planes, only) |
| 0xAF19FD85 | `ksceIftuSetMergeSetting(plane, mode)` (b planes only) |
| 0x0D7C02F7 | `ksceIftuEnable(plane)` |
| 0xC11F30B3 | `ksceIftuDisable(plane)` |
| 0x67E37EFC | `ksceIftuCsc(destination, source, parameters)`, an IFTU2 job |

Each block is mapped as 4 KiB of uncached device memory.

### Control block

| Offset | Meaning |
|---|---|
| +0x00 | start: `ksceIftuEnable` writes 1 last |
| +0x04 | control: bit 0 blend plane b into plane a; bit 2 enables plane a's mode, bit 4 plane b's (SetOutputFormat's mode argument) |
| +0x10 | plane a's bank select: 0 = bank +0x200, 1 = bank +0x300 |
| +0x14 | written 0 with plane a's mode |
| +0x18 | plane b's bank select |
| +0x1C | written 0 with plane b's mode |
| +0x20 | merge mode (`ksceIftuSetMergeSetting`; 0x80 is written as 0). Silicon-verified on DevKit: 0 = straight/coverage alpha (`B * a + A * (1 - a)`), 2 = premultiplied Porter-Duff (`B + A * (1 - a)`), 4 = additive weighted by constant alpha (`(A + B) * a`) |

### Plane registers

| Offset | Meaning |
|---|---|
| +0x04 | read: bit 1 the bank being scanned out; bit 0 a switch-pending flag |
| +0x40 | interrupt status; written 0 to acknowledge |
| +0x50 | update trigger: 3 latches a new frame at the next vertical blank; 0 in the interrupt handler and on disable |
| +0x58 | interrupt enable, always 0x108 |
| +0x80, +0x84, +0x88 | background colour components, 10-bit each |
| +0x8C | constant plane alpha, 0–0xFF (used when +0xA0 = 0; written 0 when `alpha == 0x100`) |
| +0x90 | IFTU2 field mode |
| +0xA0 | alpha source select (silicon-verified on DevKit): 1 (`alpha == 0x100`) = use per-pixel framebuffer alpha from plane b; 0 (`alpha <= 0xFF`) = use constant alpha from +0x8C |
| +0x100 | colour space conversion control, bit 0 enables |
| +0x104–+0x12C | CSC matrix 2: two post-adds and a 3 × 3 matrix |
| +0x130–+0x168 | CSC matrix 1: two post-adds, a 3 × 3 matrix and four clamps |
| +0x180 | update period, default 1 |

**Banks.** The plane description is double-buffered at +0x200 (bank 0) and +0x300 (bank 1):

| Bank offset | Field |
|---|---|
| +0x00, +0x04, +0x08 | source framebuffer addresses, planes 0–2 |
| +0x24, +0x28 | source x, y offset (16.16) |
| +0x40 | source pixel format |
| +0x44, +0x48 | source width (16-aligned), height (8-aligned) |
| +0x4C | blank: 1 shows black instead of the framebuffer |
| +0x54 | bytes at the end of each row, plane 0: (pitch − aligned width) × bytes per pixel |
| +0x58 | the same for planes 1 and 2 |
| +0x60, +0x64, +0x68, +0x6C | padding: top, bottom, left, right |
| +0x80, +0x84, +0x88 | destination addresses (IFTU2) |
| +0xA0 | output pixel format |
| +0xA4, +0xA8 | output width, height |
| +0xB4, +0xB8 | destination row padding (IFTU2): bytes past the data at the end of each row, plane 0 and the chroma planes. `ksceIftuCsc` writes (width >> 1) & 0xF to +0xB8, so its 4:2:0 chroma rows are a multiple of 16 bytes: a 432-wide picture's are 224 apart, not 216 [dk: omx5] |
| +0xC0, +0xC4 | horizontal and vertical inverse scale, 16.16 (`src / dst`; 0x10000 = 1:1) |
| +0xC8, +0xCC | destination x, y offset inside the output raster (integer pixels); active output width/height come from cropped source size divided by +0xC0/+0xC4 |
| +0xD0, +0xD4 | initial source x, y sub-pixel sampling phase/offset (0 for integer placements) |

**Pixel formats:** 0x01 BGR565, 0x02 RGB565, 0x04 BGRA5551, 0x08 RGBA5551, 0x10 BGRX8888, 0x20
RGBX8888, 0x40 BGRA1010102, 0x80 RGBA1010102, 0x100 BGRP, 0x1000 RGBX8888_MULT, 0x2000
BGRX8888_MULT, 0x4000 RGBA1010102_MULT, 0x8000 BGRA1010102_MULT, 0x10000 NV12, 0x20000 YCbCr420,
0x200000 YCbCr422. Format 0x10 is red, green, blue, unused in memory order (A8B8G8R8). Bit 31 is
set on some source formats and ignored.

**Enable.** `ksceIftuEnable` writes the interrupt enable (0x108), the update period, both CSC
matrices, zero background, alpha 0xFF and not opaque; then for both banks the output format
(0x2000, 960 × 544), and, with no framebuffer set yet, a blank 960 × 544 BGRX8888 source with zero
padding and 1:1 scale. It then sets the control word's merge and mode bits, selects bank 0, writes
start = 1 and enables the plane's interrupt. SceIftu registers handlers for 204–207 at start but
enables each only here.

**A flip.** `ksceIftuSetInputFrameBuffer` reads the live bank from +0x04, writes the new
description into the other bank, and selects it in the control block. If the update period
differs it sets a deferred-reload flag and writes 3 to +0x50; the interrupt handler then reloads
the bank. The plane interrupt handler acknowledges (+0x50 = 0, +0x40 = 0) and performs that
deferred reload, and nothing else; no thread waits on it.

**Blending (silicon-verified on DevKit IFTU0 & IFTU1).** Alpha is a property of plane b, controlled
by +0xA0 (alpha source), +0x8C (constant alpha 0–0xFF), and control +0x20 (merge mode):

- **+0xA0 = 1 (`alpha == 0x100`), per-pixel framebuffer alpha:**
  - `merge = 2`: premultiplied Porter-Duff `B + A × (1 − Ba)`. A blank plane b outputs `(0, 0, 0, A=0)`, so plane a passes through unchanged. SceAppMgr/SceShell use this to composite translucent UI surfaces on plane b over plane a.
  - `merge = 0`: straight (coverage) alpha `B × Ba + A × (1 − Ba)`.
- **+0xA0 = 0 (`alpha <= 0xFF`), constant plane alpha from +0x8C:**
  - `merge = 2`, `+0x8C = 0xFF`: opaque plane b (`B`, replacing plane a regardless of framebuffer alpha).
  - `merge = 0`: constant cross-fade `B × a + A × (1 − a)` (e.g. `+0x8C = 0x80` gives `0.5 × B + 0.5 × A`).
  - `merge = 4`: additive weighted by constant alpha `(A + B) × a`. SceDisplay fades its boot logo in on plane a (with plane b blank) by stepping +0x8C from 0 to 0xFF by 3 per vertical blank.
- **Control +0x04 bit 0 = 0:** plane b bypassed (pure plane a).

**IFTU2.** `ksceIftuCsc` locks a mutex, programs IFTU2's update period, CSC matrices, control,
background and alpha, the source bank and the destination (+0x2A0–+0x2B8, +0x280–+0x288), writes
+0x50 = 3, +0x58 = 0x108, the field mode at +0x90 and start = 1, then waits without a timeout for
IFTU2's interrupt. The handler reads and clears +0x40 and sets the event flag. Field modes: +0x00
= 1 progressive, 5 field mode 2, 0xD field mode 3, with +0x90 = 1 only for field mode 1.

SceLowio's IFTU start enables the IFTU gate (+0x88), releases the IFTU reset and only then writes
IFTU2. After a cold reset the reset bit reads 1, and IFTU0 scans out regardless. An IFTU2 access
made while it is held left every later IFTU2 access aborting, even after the release (DevKit,
2026-11-25); released first, IFTU2 converts each camera frame.

## DSI

SceDsi (`SceDsiForDriver`, library NID 0xEC897883):

| NID | Function |
|---|---|
| 0xF2921E29 | set panel type |
| 0x78E6E3CF | `ksceDsiSetLanesAndPixelSize(head, lanes, bits)`: head 0 accepts only 2 lanes and 24 bits; head 1 2 or 3 lanes and 24 or 30 bits |
| 0xB3A70C05 | `ksceDsiGetVicResolution(vic, &width, &height)` |
| 0x97BFEA76 | `ksceDsiSetVic(head, vic)` |
| 0x4DF9E924 | `ksceDsiGetPixelClock(head)` |
| 0x8610B795 | set refresh scale (numerator, denominator) |
| 0x5BE5AA9B | `ksceDsiEnableHead(head)` |
| 0x114D1413 | `ksceDsiDisableHead(head)` |
| 0xC2E85919 | `ksceDsiStartDisplay(head, mode)` |
| 0x7640F607 | `ksceDsiSendBlankingPacket(head)` |
| 0x6F8029A1 | get the current line: ((+0x04C >> 16) & 0x1FFF) − 1 |
| 0x89C00D2F, 0xBA6BC89F | generic and DCS short writes over LP |
| 0x98120684, 0x3FB0DF1F | generic and DCS reads over LP |

No 3.65 module imports the four LP exports; only SceDisplay imports SceDsi. The interrupts (213 for
head 0, 210 for head 1) are registered with priority 0xA0 and five subinterrupts. Head 0 starts
with 2 lanes, panel type 0 and a non-continuous clock; head 1 with 3 lanes, panel type 2 and a
continuous clock. Code paths for newer SoCs test the Pervasive revision's bits 16:8.

### Modes

SceDsi's mode table maps a VIC to a mode:

| VIC | Mode |
|---|---|
| 0x0000 | 960 × 544, the OLED |
| 0x0080, 0x0020 | 960 × 544, alternative internal timings |
| 0x8300, 0x8370 | 720 × 480, progressive and interlaced |
| 0x8480, 0x84F0 | 720 × 576, progressive and interlaced |
| 0x8500, 0x8580 | 1920 × 1080i, 60 and 50 Hz |
| 0x8600, 0x8680 | 1280 × 720, 60 and 50 Hz |
| 0x8710, 0x8790, 0x8730 | 1920 × 1080p, 60, 50 and 24 Hz |
| 0x8900 | an HDMI mode with flags 0xF |

Setting panel type 0 on head 0 restores the three internal entries; any other type replaces the
first with the LCD's mode and clears the other two.

A mode is 0x38 bytes: flags (bit 3: width − 2), the HS clock for 24 bits and its D-PHY table, the
same for 30 bits, htotal, vtotal, interlaced, hfp, hsync, hbp, vfp, vsync, vbp. Width = htotal −
hfp − hbp − hsync; height = vtotal − vbp − vsync − vfp, or vtotal + 1 − 2 (vfp + vsync + vbp)
interlaced. The "pixel clock" is the D-PHY HS clock in 100 Hz units.

| Mode | HS clock | htotal | vtotal | hfp, hsync, hbp | vfp, vsync, vbp |
|---|---|---|---|---|---|
| OLED | 2243100 (224.31 MHz) | 1050 | 594 | 20, 66, 4 | 4, 4, 42 |
| LCD | 0x0023F48B | 1120 | 585 | 136, 4, 20 | 4, 4, 33 |
| 720p60 | 2967033 | 1650 | 750 | 110, 40, 220 | 5, 5, 20 |

All three run at 59.94 Hz: 3150 ticks × 594 lines × 59.94 Hz is 112.15 MHz, times four unit
intervals is 448.6 Mbit/s per lane (24-bit pixels at 37.38 MHz over 2 lanes); 720p's 3300 × 750
gives 593.4 Mbit/s on 3 lanes.

### Registers

**The timing generator** (Sony's, at +0x000–+0x078). u is the timing generator's ticks per
pixel: 3 for 2 lanes and 24 bits, 2 for 3 lanes and 24 bits, 2.5 for 3 lanes and 30 bits; a tick
is four unit intervals of one lane. Values are OLED / 720p:

| Offset | Meaning | OLED / 720p |
|---|---|---|
| +0x000 | start; written last by StartDisplay, 0 by SendBlankingPacket; reads 0 | 1 / 2 |
| +0x004 | 3 interlaced, 0 progressive; \| 0x100 for 30-bit 480p and 720p | 0 |
| +0x008 | htotal × u | 0xC4E / 0xCE4 |
| +0x00C | vtotal; the interrupt handler writes the next frame's line count | 0x252 / 0x2EE |
| +0x010, +0x02C, +0x05C | 0x00010001 | |
| +0x014 | (hsync + hbp) × u << 16 \| ((hsync + hbp + width) × u + 1) | 0x00D20C13 / 0x02080C09 |
| +0x01C | (vsync + vbp) << 16 \| (vtotal + 1 − vfp) | 0x002E024F / 0x001902EA |
| +0x024 | hsync × u << 16 \| 1 | 0x00C60001 / 0x00500001 |
| +0x030 | vsync << 16 \| htotal × u | 0x00040C4E / 0x00050CE4 |
| +0x03C | 1 | |
| +0x040 | ((vtotal + 1) / 2 + vsync + vbp − 8) << 16 \| (vsync + vbp − 8) | 0x014F0026 / 0x01880011 |
| +0x060 | (vsync + vbp) << 16 \| 1 | 0x002E0001 / 0x00190001 |
| +0x06C | 0x40000000 \| (vsync + vbp + vtotal / 2) << 16 \| 1 | 0x41570001 / 0x41900001 |
| +0x070 | 0 progressive | |
| +0x048 | read: busy; DisableHead waits for bits 3:0 to clear. Reads 1 (DSI0), 3 (DSI1) while running | |
| +0x04C | read: bits 28:16 the current line + 1 | |
| +0x050 | interrupt status, write 1 to clear. Bit 1 is the frame | |
| +0x054 | interrupt enable | 2 |

**TX-CTRL and the command queue** (+0x400–+0x51C; TX-CTRL at the TC358768's offsets):

| Offset | Meaning |
|---|---|
| +0x410 | DSI_STATUS: bit 20 LP transmitter ready, bit 5 read FIFO empty |
| +0x414 | DSI_INT: bits 0, 1, 2, 12, 18 LP command done or error; bit 24 HS program done |
| +0x418, +0x438, +0x444, +0x450 | interrupt enables, set only through the command queue |
| +0x430 | DSICMD_RDFIFO, read four bytes at a time |
| +0x500 | the HS command queue |
| +0x504 | queue mode: 12 HS video, 8 LP command; read back after writing |
| +0x508 | 0xFFFFFFFF commits a program |
| +0x50C | DSI_INT_CLR |
| +0x510 | the LP command queue |
| +0x514 | 0xFFFFFFFF clears pending status |
| +0x518 | DSI_START: 1, the first write of EnableHead |
| +0x51C | 1 after the video program; the LP engines write 0 to run their queue |

**PPI** (TC358768 + 0x600), from a 9-word table per mode: +0x804 STARTCNTRL, +0x810 LINEINITCNT,
+0x814 LPTXTIMECNT, +0x818 TCLK_HEADERCNT, +0x81C TCLK_TRAILCNT, +0x820 THS_HEADERCNT, +0x824
TWAKEUP, +0x828 TCLK_POSTCNT, +0x82C THS_TRAILCNT, +0x830 HSTXVREGCNT, +0x834 HSTXVREGEN (7: clock
and 2 lanes; 0xF: clock and 3 lanes), +0x838 TXOPTIONCNTRL (bit 0 continuous clock), +0x83C
BTACNTRL1.

| PPI table | +0x810 … +0x830 | +0x83C |
|---|---|---|
| OLED, older SoC | 2BCF 6 0F05 1 0806 4906 16 3 20 | 0x00060006 |
| OLED, newer SoC | 2BCF 6 1007 1 0808 4906 16 3 20 | 0x00060006 |
| 720p | 39F5 7 1507 5 0507 4871 0B 0 20 | 0x00070007 |

**D-PHY** (TC358768 + 0x800): +0x900–+0x90C lane PHY control (bits 1:0 = 2, newer SoCs only),
+0x940–+0x94C lane control: 0x200 enabled, 1 disabled (bit 0 LaneDisable).

### Command queue words

| Bits 31:24 | Meaning |
|---|---|
| 0xA0–0xBF | CONFW SET: a 5-bit TX-CTRL index (TC offset − 0x400) / 4 and 16 bits of data |
| 0x80–0x9F | a full write of a TX-CTRL register: index and 24 bits |
| 0x30 | DSI_LPCMD: lane select in bits 6:3, LP code in bits 2:0 (0x30000039 / 0x79 stop state on clock + 2 / 3 lanes; 0x30000003 bus turnaround) |
| 0x10 | short packet: data1 << 16 \| data0 << 8 \| data type |
| 0x40 | long packet header: word count << 8 \| data type; type 0x3E takes the pixels from the IFTU, 0x19 sends a blanking packet |
| 0x28 | wait for a timing event: 1 HS start, 2 HS end, 4 VS start, 8 VS end, 0x10 active start |
| 0x04 | loop: bits 23:16 items − 1, bits 15:0 count − 1; 0xFFFF forever |
| 0x0C | end |

The OLED program, 19 words (non-burst video with sync events, every line padded with blanking):

| Words | Meaning |
|---|---|
| 0x0407FFFF | loop 8 items forever |
| 0xA3000082 | DSI_CONTROL = TxMd, 2 lanes |
| 0x28000004, 0x10000001, 0x400B4019 | wait VS start; VSS; blank 2880 |
| 0x0402002C, 0x28000001, 0x10000021, 0x400B4019 | 45 lines (vsync + vbp − 1): wait HS; HSS; blank 2880 |
| 0x0403021F, 0x28000001, 0x10000021, 0x40000219, 0x400B403E | 544 lines: wait HS; HSS; blank 2; 2880 bytes of RGB888 |
| 0x04020003, 0x28000001, 0x10000021, 0x400B4019 | 4 lines (vfp): wait HS; HSS; blank 2880 |
| 0x0C000000 | end |

On the LCD the blanking words are 0x400B7819. The HDMI program is 33 words with sync start and end
packets (HSS/HSE, VSS/VSE), which the ADV7533 needs, and DSI_CONTROL 0xA30000A4 (continuous clock,
3 lanes).

### Sequences

**EnableHead:** +0x054 = 0, +0x518 = 1; on newer SoCs the +0x900 lane controls; +0x940–+0x948 (and
+0x94C with 3 lanes) = 0x200; the PPI table and +0x83C; +0x834; +0x838 = 0; +0x804 = 1; +0x514 =
0xFFFFFFFF; the program into +0x500; +0x51C = 1; then the head's interrupt is enabled.

**StartDisplay** returns at once: it writes the timing generator, clears +0x050 by writing back
what it reads, sets +0x054 to the subinterrupt mask (2: the frame), writes +0x838 and +0x508 =
0xFFFFFFFF, and finally +0x000: 1 for head 0 with mode 0 or 1 and head 1 with mode 2, otherwise
2, 2, 3, 4 for modes 1–4.

**The interrupt.** The handler reads +0x050 and writes it back. On the frame bit it steps two
64-bit accumulators by htotal × vtotal and writes vtotal to +0x00C, or vtotal + 1 once a refresh
scale has pushed one accumulator a line ahead. It then triggers subinterrupt n for every status
bit n (0–4) that is set and enabled. SceDisplay registers subinterrupt 1 of 213 and 210: its
handler counts vertical blanks, pulses the display event and, for a display not mirrored to HDMI,
raises SGI 8 for the touch panel's sampling. `ksceDisplayWaitVblankStart` waits on that event
until the count has advanced far enough. Once running, a head's register traffic is four accesses
a frame: read +0x050, write it back, read it, write +0x00C.

**LP short write:** +0x51C = 1, wait for +0x410 bit 20, +0x504 = 8, then into +0x510: interrupt
enables (0x8E00BF7F, 0x911AFFFF, 0x940001FF, 0x86043F0F), DSI_CONTROL in LP mode (0x83003C23, or
0x83003C25 with 3 lanes), the short packet, a bus turnaround (0x30000003) and the end word;
acknowledge +0x414, +0x51C = 0, wait for completion, acknowledge 0x1000. A read writes
DSI_CONTROL, Set Maximum Return Packet Size (0x10000037 | size << 8), the read request and the end
word, then reads +0x430 while +0x410 bit 5 is clear.

**Blanking and disable.** SendBlankingPacket sets queue mode 12, waits for bit 24 of +0x414 to
clear, queues DSI_CONTROL (0xA30000A2 or 0xA4), a zero-length blanking packet (0x40000019), stop
state on all lanes (0x30000039 or 0x79), 0xA6002000 and 0x18000001, commits, waits for bit 24,
acknowledges and writes +0x000 = 0. DisableHead sends it on both heads, disables the interrupt,
waits for +0x048 to go idle, then +0x514 = 0xFFFFFFFF, lanes = 1, +0x834 = 0, +0x804 = 1.

### The pixel PLL

`kscePervasiveDsiSetPixelClock(head, clock)` looks the HS clock up in a 20-entry table (HS clocks
from 1006301 to 3712500) and programs the BaseClk block:

| Step | Writes |
|---|---|
| hold | +0x08 = 1, +0x04 = 1 |
| flags, when changed | +0x24 = flags |
| reset | +0x00 = 1; with flags bit 4 the pre-divider +0x30, +0x34, +0x38 |
| | +0x00 = 0; 1 ms |
| loop and post-divider | +0x40, +0x44, +0x48; +0x20; +0x04 = 0; 1 ms |
| release | +0x08 = 0 |

| Mode | Pre-divider | Loop | Post |
|---|---|---|---|
| OLED (2243100) | 0x1A, 0xC01, 0x08100301 | 0x1001F, 0, 0x04180301 | 2 |
| 720p (2967033) | 0x31, 0xC00, 0x04180301 | 0x6004F, 0, 0x08100301 | 0 |

A clock of 0 writes +0x08, +0x04 and +0x00 = 1: off.

## SceDisplay's bring-up

For one head:

| Step | DSI0 (OLED) | DSI1 (HDMI) |
|---|---|---|
| panel controller | SPI2 out of reset and set up | ADV7533 power-up over I2C1 |
| lanes and pixel size | the defaults, 2 and 24 | `ksceDsiSetLanesAndPixelSize(1, 3, 24)` |
| VIC | 0 | 0x8600 (0x8300 in safe mode) |
| pixel PLL | BaseClk +0x180 | BaseClk +0x100 |
| clock gate, reset release | Pervasive +0x80 = 0xF, reset +0x80 &= ~7 | +0x84 |
| Misc | +0x140 = 0 | +0x148 = 0 |
| EnableHead | 19-word program | 33-word program |
| IFTU | output format and enable for planes 0, 1; CSC, alpha, merge | planes 2, 3 |
| panel power | GPIO0 port 0 set | |
| panel configuration | 13 commands over SPI2 | |
| StartDisplay | mode 1: +0x000 = 1 | mode 1: +0x000 = 2 (PS TV: mode 0 after a vertical blank, +0x000 = 1) |
| panel on | sleep out, display on, brightness | ADV7533 video set-up, TMDS on |

The OS takes about 120 ms between EnableHead and StartDisplay. SceDisplay then submits its boot
logo: it unpacks it into a 2 MiB block at 0x1C000000, shows it on plane a and fades it in; later
SceShell's surfaces scan out on plane b, alternating between two banks in CDRAM.

**Screen off and suspend.** A screen-off (the power button's first press) is two commands over
SPI2, display off and sleep in; both heads keep streaming. On suspend SceHdmi blanks the bridge,
DSI1 is disabled, gated, put in reset and its PLL stopped; DSI0 is disabled (Misc +0x140 = 1),
SPI2 is put in reset and the panel's supply (GPIO0 port 0) dropped. At resume every register value
is the same as at boot. The resume's order: SPI2 out of reset and its clock on, GPIO0 port 0 made
an output, the IFTU's clock and reset, DSI0's PLL, clock and reset, Misc +0x140 cleared, then port
0 set, 120 ms and the panel's start as at boot.

A standby loses the display blocks' state: the IFTU's planes come back with their CSC words at
reset values and GPIO bank 0 with its outputs cleared (below in [GPIO](peripherals.md#gpio)). On
the DevKit's OLED after a standby, plane b scanning over a blank plane a with merge mode 2 showed
black while the panel reported itself on; plane a alone with merge mode 0, the boot's set-up,
showed the picture. The emulator shows both.

## The OLED panel

The PCH-1000's panel is an AMS495QA01/QA04, 4.95 inches, 960 × 544, with a Magnachip
D53E6EA8966 controller (Linux has a driver for the QA01). Video comes over DSI; commands over SPI2
at 0xE0A20000 as 9-bit MIPI DCS frames: a D/CX bit and 8 data bits, packed least significant bit
first into 16-bit FIFO words, so a byte B is the frame (bitrev8(B) << 1) | D/CX.

**Start.** SceOled maps SPI2, takes it out of reset and sets it up with its clock on only for the
set-up: +0x08 = 0x00030001, +0x14 = 0xF, +0x0C = 3, +0x20 = 0. It sets GPIO0 port 0 (the panel
supply) to output. On hardware information type 0x80 (PCH-2000) it initialises synchronously,
otherwise on a work queue item `SceOledInit`.

**Identification.** If the supply is off it switches it on for 20 ms. It sends read_DDB_start
(0xA1) with six dummy bytes, pads to a 16-bit boundary, and reads four words; discarding the first
two 9-bit frames, five bytes follow. The panel is accepted when the fifth is 0xFF and the supplier
ID (bytes 0 and 1) is 0; bytes 2 and 3 are kept for `ksceOledGetDDB`. Otherwise every SceOled
export fails with 0x803F0A03. `ksceOledWaitReady` polls the result every millisecond without a
timeout. SceOled registers no interrupt.

**Commands at boot and resume:** F0 5A 5A, F1 5A 5A, B0 02, F3 3B, F4 33 42 00 08, F5 00 06 26
35 03, F6 02, C6 0B 00 00 3C 00 22 00 00 00 00, F7 20, F5 00 06 27 35 03, B2 06 06 06 06, B1 07
00 10, F8 7F 7A 89 67 26 38 00 00 09 67 70 88 7A 76 05 09 23 23 23 — then, after video has
started, sleep out (11), display on (29) about 220 ms later, and the brightness.

**Brightness** is a panel command, not a backlight: F9 01 and 21 gamma bytes, F9 00, 26 00 and B2
with an ELVSS value (0x12 at the maximum, 0x15 at the minimum). The gamma tables equal Linux's
`ams495qa01` table. Minimum: F9 01 79 78 8D D9 DF D5 CB CF C5 E5 E0 E4 DC B8 D4 FA ED E6 2F 00 2F
with B2 15; maximum: F9 01 9F 9F BE CF D7 C9 C2 CB BB E1 E3 DE D6 D0 D3 FA ED E6 2F 00 2F with B2
12. Inverting the colours rewrites the IFTU planes' CSC instead.

SceOled's command scripts use 0x0D as a delay in frames and 0xFF as the end: on is delay 4, 11,
delay 13, 29, delay 1; off is 28, delay 1, 10, delay 6.

The PCH-2000's LCD uses the LCD mode and blanking word above; its commands also go over SPI2 and
its backlight over I2C (bus 1, address 0xC8). SceLcd (`lcd.skprx`) loads for hardware information
type 0x80 and starts as SceOled does, with the same SPI2 set-up, but also drives GPIO1 port 7
with GPIO0 port 0 as the panel's supply, and initialises on its work queue item `SceLcdInit`.

**Identification** reads the DDB as SceOled does: read_DDB_start (0xA1) as a 9-bit frame, then six
8-bit zero dummies and 9-bit zero frames up to a 16-bit boundary. The answer differs: SceLcd drops
the first nine bits it receives and takes five plain bytes after them, most significant bit first
(it bit-reverses each byte of the LSB-first stream), with no D/CX bits. The acceptance test is the
OLED's (fifth byte 0xFF, supplier 0); a failure leaves state 2 and the SPI in reset, and display-on
never runs.

**Display on** runs a command script in 16 ms steps: delay 4, sleep out (11), the panel's
tables, display on (29), as SceOled's. **The backlight** is two registers: 0x0E switches it on (1)
or off (0), 0x05 is the level, raised in steps of 0x40 with 16 ms between them (work queue item
`SceLcdBlSetBrightness`).

## HDMI

A DevKit and a PS TV have an ADV7533 DSI-to-HDMI bridge on I2C bus 1: the main map at 0x7A, the
CEC/DSI map at 0x7C (moved there by main 0xE1), EDID at 0x7E and packet memory at 0x70. SceHdmi
(`hdmi.skprx`, byte-identical on DevKit and retail) loads only for hardware information types
0x10, 0x31, 0x41, 0x51, 0x70 and 0x72.

**Initialisation** (a work queue item `SceHdmiInit`):

1. Hold SceI2c's ready flag for bus 0; Syscon command 0x886 with 1 (the bridge's CDC HPD input,
   `ksceSysconCtrlHdmiCecPower`).
2. GPIO0 port 15 to output: high on hardware information up to 0x001023FF (early prototypes), low
   on everything else, a DevKit included.
3. Main 0xE1 = 0x7C; the chip ID: CEC 0x00–0x02 and main 0x00 must read 75 33 01 14 or 75 33 03
   14; main 0x92–0x97 = 0 (interrupts off).
4. GPIO0 port 13 to input as the bridge's interrupt (GPIO0 gate 1, subinterrupt 13,
   `SceHdmiIntr`); the state machine thread `SceHdmiDeviceSm`.
5. Release bus 1; CEC 0x16 = 0x20 (pixel divider, 3 lanes), 0x1C = 0x30, 0x20 = 0x30.
6. Decide HDCP: required unless the console is a Tool and either lacks the kernel debug QA flag
   (KBL parameter 0x2D bit 0) or has DIP switch 0xE5 set — a DevKit normally runs without HDCP.

**Power-up**, when a sink is first seen: main 0x41 = 0x10; CEC 0x03 = 0x89, 0x15 = 0xD0, 0x17 =
0xD0, 0x57 = 0x11, 0x24 = 0x20; main 0x9A = 0xE0, 0xBA = 0x70, 0xDE = 0x82, 0xE5 = 0x80; CEC 0x26
= 0x3C; CEC 0x05 &= 0xCF; main 0xE4 |= 0xC0; main 0xD6 = (x & 0xBF) | 0x40 (HPD from the CDC HPD
input); CEC 0x10 = 0xC0, 0x11 = 0x08, 0x20 = 0x30; main 0xE7 |= 0x20. The firmware never powers
the bridge down over I2C.

**Video set-up**, after SceDisplay starts DSI1, for 720p60: the bridge's internal timing generator
with CEC 0x25 = 0x12 and the timings in 0x28–0x37 (htotal 1650, hsync 40, hfp 110, hbp 220, vtotal
750, vsync 5, vfp 5, vbp 20), CEC 0x27 = 0x90 then 0xD0 (generator on), CEC 0x26 = 0x1C then 0x3C;
main 0x0A = 0x41 and 0x15 = 0x20 (48 kHz audio, 24-bit RGB input), CEC 0x07 = 0x80. Main 0x3B =
(x & 0x81) | 0x40, 0x3C = the VIC (4), 0x17 aspect and sync polarity, the CSC at 0x18–0x2F as
identity with the CSC on, 0x4C the colour depth.

**State machine:**

| State | Action |
|---|---|
| 0 | clear packet memory (0xFE bytes at 0x70), TMDS off (main 0xA1 \|= 0x3C), reset |
| 1 | wait for hot plug: main 0x42 bit 6 (bit 5 monitor sense) |
| 2 | power-up, interrupt enables (0x94 \|= 0xC6, 0x95 \|= 0x80), read the EDID, choose HDMI or DVI |
| 3 | wait for hot plug and monitor sense |
| 4 | wait for SceDisplay's mode set |
| 5 | wait for main 0x9E bit 4 (input PLL locked); frame encryption off; packet enables; 200 ms; TMDS on (0xA1 &= 0xC3); 500 ms; without HDCP clear AVMUTE (0x4B = (x & 0x3F) \| 0x80) |
| 6, 7, 9 | HDCP authentication |
| 8, 10 | running, interrupt-driven |

"Reset" sets AVMUTE, turns TMDS off and selects DVI. The EDID is read from 0x7E in 128-byte blocks
after checking the 00 FF FF FF FF FF FF 00 header; an HDMI vendor block (IEEE 03 0C 00) selects
HDMI mode (main 0xAF bit 1). The AVI infoframe goes to main 0x52 onwards; the SPD infoframe ("SCEI",
"PSP2" or "PS TV") to packet memory. SceDisplay waits for SceHdmi's initialisation by polling its
chip-ID export every millisecond, and when it turns the HDMI head off it sets main 0x0D bit 6 and
0xD5 bit 0 (black image). On resume SceHdmi clears GPIO port 15 and restarts the state machine, but
does not send Syscon 0x886 again.

The PS TV additionally runs CEC, through Pervasive BaseClk +0x1D0; SceHdmi never touches that on a
DevKit.

**Audio.** The bridge takes S/PDIF from the SoC's SPDIF unit ([Audio](audio.md#spdif)). SceHdmi's
audio set-up writes N to main 0x01–0x03 and, under masks, 0x0A (mask 0x1F: 0x10 for S/PDIF, I2S
otherwise), 0x0B (mask 0xC0: 0xC0), 0x0C (mask 0xC7: 0x80 for S/PDIF) and 0x0D (mask 0x1F: 0x18);
the audio infoframe (type 0x84, two channels, everything else "refer to stream header") goes to
packet memory. From Linux on the DevKit, with N 6144 and those values on top of the 720p set-up,
48 kHz S/PDIF reached an HDMI sink at the right pitch; the bridge read back 0x0A = 0x50,
0x0B = 0xCE, 0x0C = 0xB8, 0x44 = 0x79 and a measured CTS of 0x121C0 (74,176, 48 kHz at
74.176 MHz) in 0x04–0x06. Linux reaches the bridge through I2C bus 1 (`/dev/i2c-1`, address 0x3D
for the main map).
