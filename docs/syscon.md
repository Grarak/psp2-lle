# Syscon (Ernie)

The system controller: a microcontroller on the motherboard, called Ernie, that powers the SoC on
and off, keeps the clock and the non-volatile storage, reads the buttons and the touch panels, and
answers the kernel's requests over SPI. On the ARM side `SceSyscon` (`syscon.skprx`) is its
driver.

## Summary

- **A request is an SPI0 transfer plus a GPIO handshake.** The driver shifts the request into
  SPI0, raises GPIO0 port 3, and waits for Ernie to signal on GPIO0 port 4 that the response is in
  the receive FIFO.
- **Every packet is command, length, data and an 8-bit inverted checksum.** A response adds a
  status byte and a result byte, whose bit 5 means failure.
- **The boot waits for Syscon.** `SceSyscon`'s initialisation retries each of its first commands
  forever; `ksceSysconWaitInitialized` blocks every later user until they all succeed.
- **The power-off edge is a raw packet sent by the secure world.** Suspend, power-off, reboot and
  cold reset end in the secure kernel loader's power routine sending command 0x00C0 or 0x0801.
- **Ernie is a Renesas 78K0R microcontroller** whose firmware ships in the system update, in
  encrypted 1 KiB blocks; the blocks that hold its keys are not updatable and not in the package.

## Transport

| Resource | Use |
|---|---|
| SPI0, 0xE0A00000 (`SceSpi0Reg`) | the request and response FIFOs |
| GPIO0 port 3, output | `SYSCON_OUT`: low while idle, high while a request waits for Ernie |
| GPIO0 port 4, input, interrupt mode 3 | `SYSCON_IN`: Ernie's "response ready" |
| interrupt 248 (GPIO0 gate 0), subinterrupt 4 | `SceSysconCmdclr`, the response handler |
| ScePervasiveReset and ScePervasiveGate +0x104 | SPI0 reset and clock |

The other SPI units are SPI1 at 0xE0A10000 (the motion controller) and SPI2 at 0xE0A20000 (the
OLED panel); Pervasive +0x108 and +0x10C are theirs.

### SPI

| Offset | Access | Meaning |
|---|---|---|
| +0x00 | read | pop one 16-bit word from the receive FIFO |
| +0x04 | write | push one 16-bit word into the transmit FIFO |
| +0x08 | write | written 0 at the end of a request |
| +0x10 | read, write | 1 starts the transfer; 0 ends it. Reads back the start state: bit 0 reads 1 once the controller has accepted a start and 0 once it has stopped |
| +0x18 | read | bits 1 and 0 are checked before the FIFO levels |
| +0x20 | write | written 0 once at start |
| +0x24 | read, write 1 to clear | status; bit 9 is a receive error. 0x600 is written before every request |
| +0x28 | read | receive FIFO level, in words |
| +0x2C | read | transmit FIFO level; must be 0 when the response arrives |

The users differ in order. `SceSyscon` and the motion driver fill the transmit FIFO first and then
write 1 to +0x10 (the motion driver waits for +0x10 bit 0 to read 1, then for the transmit FIFO
to drain). `SceOled` writes 1 to +0x10 first and then its words; on stop it writes 0 and waits for
bit 0 to clear.

### A request

1. Wait until a delay has passed since the last response: 4000 µs for ordinary commands and 20000
   µs for the rest during boot, 4 µs once the driver drops the delay.
2. Drive GPIO0 port 3 low; drain the receive FIFO; read the transmit level; write 0x600 to +0x24.
3. Push the packet as little-endian 16-bit words, ceil((length + 3) / 2) of them. The periodic
   status polls (commands 0x0101, 0x0102 and 0x0104) use a two-word short form.
4. Write 0 to +0x08 and 1 to +0x10, read +0x10 back, DSB.
5. Drive GPIO0 port 3 high.

### The response

On the GPIO interrupt the handler acknowledges the GPIO, then checks that the receive FIFO is not
empty, that the transmit FIFO has drained and that +0x24 bit 9 is clear (writing 0x200 back if it
is set). It drains whole words, writes 0 to +0x10, reads it back, drives port 3 low and
validates the packet. In polled mode, used around suspend and when the caller is in interrupt
context, the driver polls the GPIO interrupt status instead and calls the same handler.

## Packets

**Request:**

| Byte | Content |
|---|---|
| 0, 1 | command, low byte first |
| 2 | length: 1 + the number of data bytes, 1 to 29 |
| 3 … | data |
| length + 2 | `~(sum of bytes 0 … length + 1)`, 8 bits |
| the rest, up to 32 | 0xFF |

The command's high byte is a direction: 0x00 and 0x01 read, 0x08 and 0x0B write to Syscon, for
example. 0x0001 with no data is the four bytes 01 00 01 FD, words 0x0001 and 0xFD01.

**Response:**

| Byte | Content |
|---|---|
| 0 | Ernie's status byte. Bit 6 is downloader mode, bit 3 power online (an AC adapter or USB power, `SceSysconForDriver_9DA2A5AB`); SceSyscon keeps the byte of every reply, and changes of bits 2, 3 and 5 trigger notifications |
| 1 | only in the checksum |
| 2 | length: 2 + the number of payload bytes |
| 3 | result: bit 5 set means the command failed, and the caller gets 0x80250200 \| result |
| 4 … | payload |
| length + 2 | inverted checksum of bytes 0 … length + 1 |

A response is rejected with 0x80258001 when its length byte is below 2, when fewer than length +
3 bytes arrived or when the checksum is wrong. The simple read helper accepts a length of 3 to 6
and copies length − 2 bytes into a word.

## Boot

`module_start` maps SPI0, clears GPIO0 port 3, sets port 3 to output and port 4 to input with
interrupt mode 3, registers the response handler on interrupt 248 subinterrupt 4, enables the SPI
clock and reset, writes 0 to SPI0 +0x20 and queues the `SceSysconInit` work item. It does not wait
for anything itself.

`SceSysconInit` then issues, each in a loop until it succeeds:

1. 0x0001, the Ernie version;
2. 0x0002, the build timestamp, 12 ASCII digits;
3. 0x0080 with data 18 (versions above 0x01000003) or 2 (above 0x00070501);
4. unless Ernie reports downloader mode: 0x0103, the multi-connector type, and 0x0130 when the
   hardware information has bit 3 set;
5. 0x0003, the buttons, after which it runs the button callbacks.

Then it sets the flag `ksceSysconWaitInitialized` waits for. A single unanswered command stops the
boot here.

## Commands

| Command | Name | Reply | Notes |
|---|---|---|---|
| 0x0001 | Ernie version | 4 bytes | 0x0100060D (1.0.6.13) on firmware 3.65 consoles. Second Loader refuses to boot when it is 0x802FF or below; SceSyscon uses the newer battery commands above 0x70503 |
| 0x0002 | build timestamp | 12 ASCII digits | "201211081704" for 0x0100060D |
| 0x0003 | sleep factor, buttons | 4 bytes | the buttons are active low: all ones is nothing pressed; bit 14 is the power button, bit 27 the headphone jack. Captured 0x00000010 |
| 0x0004 | (run during boot) | 4 bytes | 0x00000010 |
| 0x0005 | hardware information | 4 bytes | 0x00406000 on a PCH-1000 (IRS-002), 0x00416000 on the DevKit examined |
| 0x0006 | hardware information 2 | 0x10 bytes | fails (result 0x3F) when hardware information bit 5 is clear |
| 0x0010 | wakeup factor | 2 bytes | 0xFF14 after a cold boot, 0xFF80 after a resume. Byte 0: bit 7 a resume, bits 0-6 the reason: 1 Ernie's alarm, 14 a power-on from the DevKit's CP board (DevKit, 2026-11-26: 0xFF81, 0xFF8E). Reading it does not clear it. ScePower wakes silently, the screen off, for reasons 1, 2, 15, 29 and 30 (power.skprx 3.65: reason - 1 against the mask 0x30004003) |
| 0x0080 | | none | |
| 0x0090, 0x0091 | read, write scratchpad | | [Console types](console-types.md#the-syscon-scratchpad) |
| 0x00A0, 0x00D0, 0x00D2 | secure handshake, secure NVS | 0x28-byte encrypted packets | sent by the Cmep, [Cmep](security/cmep.md#the-cmep-and-ernie-syscon) |
| 0x00C0 | power state | | the power-off edge, below |
| 0x0100 | controls information | 4 bytes | captured 0x74FFBFFF (0x74FFFFFF on a warm boot) |
| 0x0103 | multi-connector information | 4 bytes | captured 0x0004FF00. Byte 1 is remapped: 0x65 → 4, 0x55 → 5, 0x51 → 2, 0x60 → 0, otherwise 0xFF |
| 0x0130 | | 4 bytes | only when hardware information bit 3 is set |
| 0x0380, 0x038A, 0x0390 | touch panel device information | | the touch panels are on Ernie, not on the SoC; also 0x0392, 0x0393, 0x03A0–0x03A4, 0x03B0–0x03B4, 0x03AC, 0x03BC |
| 0x0800 | power and battery status | 2 bytes | bit 6 a battery (ScePower ignores it on hardware information 0x31xxxx), bit 1 charging, which ScePower believes only while the power is online. 0x0040 on a PS Vita and the DevKit examined, 0x0060 on a PS TV |
| 0x0801 | cold reset | none | below |
| 0x0900, 0x0901, 0x0902 | battery: remaining capacity (mAh), voltage (mV), charge (percent) | up to 4 bytes | SceSyscon sends these to Syscon newer than 0x70503, 0x0802 and 0x0803 before. The DevKit examined, full on its adapter: 2212, 4169, 100 |
| 0x0981, 0x0982, 0x0983 | battery: temperature (0.01 °C), design capacity (mAh), current (mA, signed 16 bits) | | 0x08A0–0x08A2 up to 0x70503; 0x0984 is the time to empty and 0x0985 the state of health (two bytes). The DevKit: 29.9 °C, 0, 0 |
| 0x098A | battery: full capacity (mAh) | | what ScePower takes the remaining capacity's share of. The DevKit: 2212 |
| 0x088E | voltage control | none | the boot sends 0x2201 and then 0x2902 |
| 0x089E | the charge LED (wiki sceSysconSetChargeLedCtrlForDriver) | | ScePower sends 0 at start and 1 at a suspend on the boards before the PCH-2000; the PCH-2000's ScePower calls ksceSysconCtrlDolceLED instead. Not part of the resume |
| 0x1080, 0x1081 | NVS run mode | none | |
| 0x1082, 0x1083 | NVS read, write | | the non-secure NVS, 0x400–0x75F ([SceSblSsMgr](security/ssmgr.md#syscon-nvs)) |
| 0x1100 | Ernie downloader version | 4 bytes, big-endian | 0x00130101 |

Reply sizes the developer wiki gives for the boot path: 0x0→0, 0x1→4, 0x2→0xC, 0x3→4, 0x4→4,
0x5→4, 0x6→0x10, 0x10→2, 0x11→4, 0x15→4, 0x80→0, 0x86→8, 0x88→0x18, 0x100→4, 0x101→8, 0x102→0xC,
0x103→4, 0x104→0xC, 0x130→4, 0x800→2 or 4, 0x883→8, 0x1100→4, 0x1300→8.

Other modules that use Syscon: `SceSblSsMgr` (the version, NVS, 0x1100), SceRtc (the scratchpad
time base), SceHdmi (the HDMI CEC power), SceSdstor (the SD and removable media power),
`SceEnumWakeUp`, `SceCrashDump` and the PS TV's USB Ethernet driver. SceOled and SceDisplay do not.

### NVS

The non-volatile storage is 0xB60 bytes: 0x000–0x3FF the secure NVS, 0x400–0x75F the non-secure
kernel's, 0x760–0xB5F reserved for Test and Tool units. Named fields in the non-secure part,
after the developer wiki:

| Offset | Size | Field |
|---|---|---|
| 0x400 | 0x80 | QA flag token |
| 0x480 | 1 | QA flag token present (1 = not set) |
| 0x481 | 1 | extra UART |
| 0x483 | 1 | safe mode: 0xFF normal; 1, 3, 5, 9, 0x11 the safe mode types |
| 0x484 | 1 | `KervDiagResultFlag` |
| 0x486 | 1 | memory card emulation (0xFF on a PCH-1000, which has no internal ux0) |
| 0x4A0 | 1 | update mode (0xFF = not in update mode) |
| 0x4A4 | 4 | system language |
| 0x4E0 | 0x20 | `KibanID`, the board serial in ASCII |
| 0x500 | | WLAN/Bluetooth flag |
| 0x520 | 0x80 | activation area; the first 0x20 bytes are `SceNVSKitActivationData`, magic "act\n" |
| 0x5A0 | 0x100 | the QA flag token's RSA signature |

A cold boot read 8 bytes at 0x480 as FF FF FF FF 01 FF FF FF and the byte at 0x4A0 as FF.

## Power

ScePower decides; the secure world performs the edge.

**Suspend** (`kscePowerRequestStandby`, ScePower power mode 1). The ScePower main thread waits for
the power locks to drain and runs the suspend worker, which builds a 0x68-byte resume context,
writes its address to scratchpad +0x0C (`ksceSysconSendCommand(0x0C, &address, 4)`, raw command
0x0091), sends raw 0x089E with data 1 (the charge LED; boards before the PCH-2000 only) — runs the
suspend system events, sends SGI 10 to the other cores, saves CP15 into the
context and calls `ksceSysconSetPowerMode(1)`: SMC 0x11A into the secure kernel loader.

The SMCs on the way, retail 3.60 in the emulator (an SMC trace, 2026-11-25), in order: 0x13C
with r0 4 (the secure kernel's command 0x401, the Cmep's module suspend); 0x110 (1, 0) and
0x110 (0, 0), buses 1 and 0 (the GPU) stopped, among Syscon commands 0x0888, 0x0011, 0x0887,
0x088F, 0x088A, 0x0889, 0x089C, 0x089B (the card's power), 0x0891 and 0x089E; then each of the
other three cores' 0x10F (0, 0xDEADBEEF, 0x40000000, 0xDEADBEEF), and last 0x11A (1, 0x8002)
from the suspend worker's core, there core 3. The 0x11A copies a routine to the scratchpad at
0x1F000000 and runs it on the calling core with interrupts off:

1. MMU and caches off.
2. If ScePervasiveReset +0x28 is 0: SceEmcTop +0x24 = 0x10, wait for bit 5 (CDRAM self refresh).
3. If ScePervasiveReset +0x160 is 0: LPDDR2 CH0 command 4 on all four banks, wait for status
   0x4444, then put the interface in reset and gate it off; the same for CH1 (two banks, 0x44)
   under +0x164 ([Memory map](memory-map.md#lpddr2-controllers)).
4. Clear GPIO1 bit 7 and GPIO0 bits 0 and 3, mask every GPIO0 gate.
5. Push the raw packet C0 00 05 mode mask-low mask-mid mask-high checksum into SPI0 (mode 1 and
   mask 0xFF7FFD observed), raise GPIO0 port 3, wait for port 4, drop port 3 and spin.

Ernie then cuts the SoC's power. The other cores are left spinning in ScePower: SGI 10 had each
save its context and call SMC 0x10F, which returns, before core 0 went on. On the next power
button press Ernie powers the SoC again, First and Second Loader run, and the secure kernel loader
takes the resume path ([Boot](boot/README.md#resume)).

**Power-off and reboot.** `kscePowerRequestShutdown(n)` (power mode 0x500) sends 0x00C0 mode 0 for
n = 0 and mode 0x10 otherwise. `sceSysconResetDevice` types, after the developer wiki: 0 power
off, 1 suspend, 2 cold reset, 16 "resume", 17 soft reset (suspend and resume at once, used by
`scePowerRequestSuspendTouchAndGo`). Type 17 goes out as 0x00C0 mode 0x11.

**Cold reset** (`scePowerRequestColdReset`, power mode 0x400) ends in
`SceSysconForDriver_14B99945`, set power mode (2, 0): SMC 0x11A type 2, which the same routine
turns into the raw packet 01 08 01 F5 (0x0801, no data) after the same memory and GPIO steps.
Measured on a DevKit, 0x0801 sent with an ordinary Syscon driver cold-resets the console.

**Resume.** Firmware 3.65 resumes each non-secure CPU with its saved SCTLR, CPACR, TTBR0, TTBCR,
VBAR, CONTEXTIDR and thread ID registers. It installs DACR 0x55555555, and passes the saved TTBR1,
CONTEXTIDR and DACR in r0–r2 instead of restoring TTBR1 and DACR directly.

**From a payload the Vita OS started** (bare metal, the Vita OS gone; DevKit, firmware 3.65):

- SMC 0x11A takes effect after ScePower's SMCs above: 0x13C with r0 4, 0x110 for buses 1 and
  0, and cores 1-3 each through 0x10F (it returns; they then wait) before the calling core's
  0x11A (DevKit, 2026-11-25). The soft reset (0x11) restarted the SoC twice out of two. Standby
  (mode 1, wake mask 0x8002) cut the power; 30 s later a power-on from the CP board resumed
  through the secure kernel loader with the payload's image intact, so the DRAM had been in
  self refresh. Which of the three calls the routine needs was not narrowed down.
- Without them it never took effect (the cold reset, the power-off and the soft reset; Linux,
  the boot loader after Linux and at its first start): the SMC does not return, the power stays
  on, the CP board logs no power event and the HDMI picture, read out of CDRAM, turns black. The
  handler sets a flag in the secure per-core data (0xEC060048) that stops the other cores.
- The non-secure side sends the same 0x00C0 packet itself, through the ordinary handshake or
  the secure routine's own (every GPIO0 gate masked, the raw statuses polled). Ernie answers
  status 0x28, result 0, and cuts the power within milliseconds; mode 0x11 brings it back,
  mode 0 with no wake source leaves it off.
- The secure kernel loader then resumes with a context from outside the Vita OS: its own TTBR0
  table (identity, with the scratchpad at 0 and 0x80000000 and 0xE2000000 mapped for the
  trampoline), VBAR and a function every core is called at.
- The memory steps cannot be done from there: SceEmcTop is secure only (an external abort,
  DFSR 0x1008). Without self refresh, the DRAM kept a 77 KiB image across every soft reset
  measured: 11, the last 5 checked by a sum of the image.
- The memory card stays powered across a soft reset in the state its last driver left;
  power it off first (0x089B) for a new handshake.

## The microcontroller

Ernie is a Renesas uPD79F0109: a 78K0R core with some RL78/G13-style peripherals (an IICA-type
I2C block, DMA channels 2 and 3, the MDUC divider and interrupt vectors 0x60 and 0x62) that the
78K0R/KH3 manual does not list. Its firmware uses two SAU units (CSI00 and CSI02 as masters; UART2
and UART3, the jig RPC link and a console), I2C, two timer arrays, four DMA channels, the
multiplier and divider, the ADC (battery and jig identification), the RTC and flash
self-programming through the on-chip firmware ROM.

**Updates.** The system update carries Ernie's firmware as packet streams (the
`pervasive8-*.pkg` payloads): type 0x01 the version and target hardware information, 0x02 the
image size and firmware type, 0x10 a 0x10-byte header and one AES-CBC encrypted 0x400-byte block,
0x20 the SHA-1 of all plaintext blocks. A type 0x10 packet's segment number is the block's index in
the 256 KiB flash, not a sequence number. The 3.65 DevKit update carries four images:

| Version | Hardware information | Blocks |
|---|---|---|
| 0x01000306 | 0x00102603 | 146 |
| 0x0100060D | 0x00415200 | 145 |
| 0x0100060D | 0x00416000 | 145 |
| 0x0100060B | 0x00601000 | 144 |

The 0x0100060D image for 0x00416000 fills 0x00000–0x00FFF, 0x0C000–0x2EFFF and 0x3B800–0x3BBFF;
the rest of the flash is not programmable by an update, and the developer wiki notes that most
keys live there. Its build string `$Date:: 2012-11-08 17:04:38 +0900#$` is the timestamp command
0x0002 returns.

**Inside the image.** Reset enters at 0xE000. A small scheduler at 0xC000 dispatches through
tables in RAM and flash. The command table for the SoC sits at 0xF808 (with a reduced variant at
0xF910), sorted 8-byte records searched by binary search, covering commands 0x0000–0x0005,
0x0010–0x0015, 0x0100–0x0104, 0x0111–0x0113, 0x0120, 0x0800, 0x0801, 0x0804, 0x0900–0x0902,
0x0A00, 0x1100, 0x1101 and 0x1300. Runs of 6-byte records hold more: 0x0380–0x03A5, 0x0881–0x089E,
0x08B0, 0x08C0–0x08C5, 0x0980–0x098C, 0x09B0–0x09B4 and 0x0200–0x0211. A second table of 55
entries (0x0100–0x0952) is, by its contents, the UART RPC table. The version and the hardware
information sit at 0x00F04 and 0x00F00.
