# WLAN and Bluetooth

The PS Vita's wireless chip, "Robin": a Marvell Avastar 88W8787 on SDIF2, with a WLAN and a
Bluetooth function on one SDIO card. `SceWlanBt` drives the WLAN side and `SceBt` the Bluetooth
side; both speak the same host protocol as Linux's `mwifiex_sdio` and `btmrvl_sdio` drivers for
the SD8787.

## Summary

- **One SDIO card, two functions:** WLAN is function 1 (`02df:9119`), Bluetooth function 2
  (`02df:911a`). Their interrupts are subinterrupts 2 and 3 of SDIF2's interrupt 222.
- **The firmware download is a patch layer.** `os0:kd/wlanbt_robin_img_ax.elf` carries Marvell
  build 14.65.9.p223 as download records; the operating system, SDIO transport and WLAN stack it
  extends live in the chip's mask ROM, which is not in any dump.
- **Commands and data go through the function's I/O port.** WLAN commands are mwifiex host
  commands; Bluetooth carries HCI.
- **A standby turns it off in the Vita OS.** Retail 3.60's suspend sends Syscon 0x088A, the
  wireless supply ([Syscon](syscon.md#power)); SceWlanBt's power-off clears the wireless wakeup
  condition (`scePowerSetWakeupCondition(4, 0)`), holds the module in reset (Syscon device reset
  0x10), sends 0x088A with 0 and stops the module's clock at the clock generator (wiki). Nothing
  else turns it off: a suspend that sends none of these finds the firmware still running after
  Ernie's standby (DevKit, 2026-11-26); only SDIF2's own registers need setting again.

## The firmware download

The image's data segment, 0x628F0 bytes (403696), is 390 command-1 download records followed by a
command-4 start record. A record is four little-endian words — command, destination, length,
checksum — and its data; the 3.65 image uses 0x400-byte records with destinations in the
0x00000000, 0x04000000 and 0xC0000000 regions. The first record holds ARM exception vectors; the
start record has no data and starts the downloaded image.

The image targets an ARM926-class core. Its reset code at 0x529C0 writes five set-up registers;
`main()` calls a hardware set-up routine and then jumps through a veneer into ROM at 0x03F02F3D,
from which it does not return. The image references 512 distinct words in 0x03F01401–0x03F4214C,
482 of them Thumb entry points, across about 270 KB of ROM.

SceWlanBt uses the SD8787's download registers: function block size 0x100, request register 0x30,
download address registers 0x40 and 0x41, firmware status 0x60 and 0x61, I/O port at 0x78–0x7A.

## WLAN

**Transport.** After the download SceWlanBt reads the I/O port from 0x78–0x7A, sets register 0x01
(status bits clear on read) to 0x3F, bit 4 of 0x6C, the interrupt mask 0x02 to 0xFF and the CCCR's
function interrupt enable. A command is one 256-byte block written to the port: a four-byte header
(length, type 1) and the command (code, size, sequence, result). On the SDIO card interrupt the
handler reads CCCR 0x05, then the function's first 0x40 registers with one fixed-address CMD53 —
status at 0x03 (bit 0 upload ready, bit 1 download ready), the read bitmap at 0x04, the write bitmap
at 0x06, port 0's length at 0x08 — and reads the reply from the port.

**Commands at start-up**, in order: 0x004D MAC address, 0x0003 hardware specification, 0x00A9
function init, 0x00D9 transmit buffer (0x800), 0x00E4 enhanced power save (auto deep sleep), 0x0083
IBSS coalescing, 0x00DF A-MSDU control, 0x008A inactivity timeouts, 0x0075 event subscription,
0x00E0 (a set with TLV 0x0160). With Wi-Fi off in the registry it stops after 0x0003 and powers the
function down. Wi-Fi Settings repeats 0x0010 multicast list, 0x0028 MAC control and 0x0006 scan
(channels 1–11, 100 ms each) every 5.3 s; turning Wi-Fi off sends 0x00AA function shutdown.

**Connecting** to an access point sends 0x00E4 (power save with a 0x0172 TLV), a scan for that
SSID, 0x00F7 BSS mode, 0x0012 associate, 0x00D6 transmit rates, 0x0028 twice and 0x00A4 signal
query, whose reply is mwifiex's 30-byte `rssi_info_rsp` (the RSSI at body +0x12); a short reply
makes SceWlanBt deauthenticate (0x0024, reason 3). For an open network the connect waits for no
event; security types 2–4 wait for event 0x2B. DHCP runs in the netctl daemon inside
`vs0:vsh/shell/shell.elf`, not in libnetctl.

**Data.** A transmitted packet (type 0) starts with mwifiex's 16-byte TxPD: the frame length at +2,
the frame's offset from the TxPD at +4 (0x10). A received packet (type 0) starts with an RxPD:
length at +2, offset at +4, packet type at +6 — 2 for a frame handed up as it is, 0xE6 for an
A-MSDU that SceWlanBt splits, turning each subframe's LLC/SNAP header into an Ethernet type. Frames
are Ethernet II. SceWlanBt writes each data packet to the next free data port, 1–15, in 256-byte
blocks with an incrementing CMD53 and ADMA2; the ports are FIFOs, so every block of one CMD53 goes
to the same port.

## Bluetooth

SceBt follows the SD8787 Bluetooth transport: it reads 0x60/0x61 (firmware status 0xFEDC), the I/O
port at 0x78–0x7A and the receive unit at 0x63, then sets 0x6C bit 4, the read-status register
0x01 to 3, the mask 0x02 to 3 and a block size of 0x80.

A host packet is a four-byte header — a 24-bit length including the header, and a type byte: 1 for
HCI commands, 0xFE for vendor commands 0xFCxx — padded to 0x80-byte blocks. An event's pending
length is in register 0x62 in receive units; its type is 4, or 0xFE for vendor event 0xFF, and the
upload raises the function interrupt. Writing 2 to configuration register 0 (host power-up) makes
the module report a power-state event (20 00).

SceBt's bring-up issues the standard HCI reads (version, supported commands, features, buffer
sizes, BD_ADDR and the controller parameters) and four vendor commands whose events its state
machine waits for: 0xFC5B module bring-up and shutdown (event data 5B request 00), 0xFC5A host
sleep enable, 0xFC59 host sleep configuration and 0xFC23 auto sleep. While a bring-up is in
progress (mode bit 4 of its state block) SceBt answers ScePower's resume system event 0x100002
with busy, so a module that never completes its bring-up holds the resume.
