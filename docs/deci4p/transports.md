# DECI4p transports

DECI4p packets reach the PC by two routes. The Vita's own USB device port carries them directly,
through `SceDbgUsb`. Two debug SDIO controllers carry them to the DevKit's CP board, whose relay
forwards them to the PC. This page describes both transports in firmware 3.65 (DevKit 3.650.011).
The packet format and the managers are in [DECI4p](README.md); the USB device controller is in
[USB](../usb.md).

| Manager | Unit | Transport module | Hardware | Node |
|---|---|---|---|---|
| `SceDeci4pDfMgr` | 0 | `SceDbgSdio` | debug SDIO controller 0xE5810000, channel 0 | 0xA000 |
| `SceDeci4pSDfMgr` | one per core | `SceSDbgSdio` | debug SDIO controller 0xE5800000, channels 0–3 | 0xA201–0xA208 |
| `SceDeci4pDfMgr` | 1 | `SceDbgUsb` | USB device controller bus 1, 0xE40C0000 | 0xA100 |

On the PC the USB route is the device 054C:04CD, "PS Vita", interface "USB Debug Interface". The
CP route is the CP board's own USB device, 054C:0432, "PSP2 Devkit", interface "deci". Both are
vendor-class devices with one bulk IN and one bulk OUT endpoint, and on a DevKit both appear
through its single mini-USB cable. Neither is a serial device.

## USB: SceDbgUsb

### Summary

| Item | Value |
|---|---|
| Controller | UDC bus 1 at 0xE40C0000; interrupts 0x97 (controller), 0x98 (DMA), 0xA4 (PHY ready), 0xA5 (VBUS) |
| Device | 054C:04CD, bcdUSB 0x0200, bcdDevice 0x0120, class FF/00/00, one configuration |
| Interface | 0, alternate 0, class FF/00/00, two bulk endpoints: 0x81 IN and 0x02 OUT, 512 bytes at high speed and 64 at full speed |
| Payload | raw DECI4p packets, no extra header; class and vendor requests stall |
| Vita receive | two 0x12000-byte OUT requests; a transfer is kept only if it is at least 4 bytes long and byte 3 is 0x40 |
| Vita send | one IN transfer per DfMgr write call, at most 0x12000 bytes, ending with a short packet or a zero-length packet |
| Link up | the status stage of SET_CONFIGURATION(1) |
| First Vita packet | DCMP 2/4 {0x0F, 1} to node 0x6000, 24 bytes |
| Host sends | DCMP 0/0, then 0/4 for each protocol |

### Module start

`SceDbgUsb` (`dbgusb.skprx`) is loaded by the boot script in development mode, after `udcd` and
`usbserv`. Its `module_start`:

1. Returns 1, without staying loaded, unless DIP switch 0xC2 is set and 0xC3 is clear.
2. Allocates three 0x12000-byte buffers (memory type 0x10F08006, alignment 0x1000): two named
   `SceDbgUsbRead%d` and one `SceDbgUsbWrite`.
3. Creates the mutexes `SceDbgUsbRead` and `SceDbgUsbWrite`, the event flags `SceDbgUsbStatus`,
   `SceDbgUsbFreeFifo` and `SceDbgUsbDoneFifo`, and the threads `SceDbgUsbStatus` and
   `SceDbgUsbReadQueue` (priority 0x1D, stack 0x4000).
4. Brings up USB. A failure stops and unregisters the drivers, and `module_start` returns 2.
   1. `ksceUsbServMacSelect(1, 1)`, which changes nothing: SceUsbServ has already selected 1 for
      port 1.
   2. `ksceUdcdRegisterInternal(driver, 1)`.
   3. `ksceUdcdStartInternal("USBDeviceControllerDriver", 0, 0, 1)`, the per-bus pseudo-driver.
   4. `ksceUdcdStartInternal("USB_DbgUsb_Driver", 0, 0, 1)`.
   5. `ksceUdcdActivateInternal(0x4CD, 0, 1)`: product id 0x04CD on bus 1.

There is no `module_stop`.

The driver "USB_DbgUsb_Driver" has three endpoints (0, IN, OUT), one interface, high- and
full-speed descriptors and a string table, no product or serial string of its own, and these
callbacks:

| Callback | Behaviour |
|---|---|
| process request | returns −1: every class or vendor request on endpoint 0 stalls |
| start, stop | return 0 |
| attach | sets status 0x10000010 |
| detach | clears status 0x10, sets 0x10000000 |
| write complete | clears 0x100, sets 0x1000 |
| receive complete | below |

Status event-flag bits:

| Bit | Meaning |
|---|---|
| 0x1 | bound to DfMgr |
| 0x10 | configured (attach has been called) |
| 0x100 | send in progress |
| 0x1000 | send done |
| 0x10000000 | wake the status thread |

### Exports and imports

Library `SceDbgUsbForDriver` (NID 0x7001B5EF):

| NID | Role | Behaviour |
|---|---|---|
| 0xA6BFCC0A | bind | stores DfMgr's event flag and sets status 0x10000001; 0x8024FFF1 if already bound |
| 0x08CF16D1 | unbind | clears status 0x1 and forgets the event flag; 0x8024FFF3 if not bound |
| 0x83B67515 | read(buffer, length) | copies bytes out of the received transfers; an emptied transfer goes back to be re-armed; raises DfMgr's data bit again while data is left. 0x8024FFF3 if unbound, 0x8024FFF2 if not configured |
| 0x40C65DB2 | write(buffer, length) | copies min(length, 0x12000) bytes into the write buffer, sets status 0x100, queues the IN request and waits, with no timeout, for status 0x1000. Returns the length, or 0 on a short send; 0x8024FFF3 if unbound, 0x8024FFF2 if not configured |

| Imported library | Functions |
|---|---|
| `SceThreadmgrForDriver` | mutexes, event flags, threads |
| `SceSysmemForDriver` | memory blocks |
| `SceSysclibForDriver` | memset, memcpy, snprintf, stack guard |
| `SceDipswForDriver` | `ksceKernelCheckDipsw` |
| `SceCpuForDriver` | `ksceKernelSpinlockLowLockCpuSuspendIntr`, `ksceKernelSpinlockLowUnlockCpuResumeIntr` |
| `SceUdcdForDriver` | `RegisterInternal`, `UnregisterInternal`, `StartInternal`, `StopInternal`, `ActivateInternal`, `ReqSendInternal`, `ReqRecvInternal` |
| `SceUsbServForDriver` | `ksceUsbServMacSelect` |

### Descriptors

What the PC reads, after `SceUdcd` has filled in the vendor, product and string indices (see
[USB](../usb.md#sceudcd)):

| Descriptor | Field | Value |
|---|---|---|
| device | bcdUSB | 0x0200 |
| | class, subclass, protocol | 0xFF, 0, 0 |
| | bMaxPacketSize0 | 64 |
| | idVendor, idProduct | 0x054C, 0x04CD |
| | bcdDevice | 0x0120 |
| | iManufacturer, iProduct, iSerialNumber | 1, 2, 0 |
| | bNumConfigurations | 1 |
| configuration | wTotalLength | 0x20 |
| | bNumInterfaces, bConfigurationValue, iConfiguration | 1, 1, 0 |
| | bmAttributes, bMaxPower | 0xC0, 1 (2 mA) |
| interface | number, alternate, endpoints | 0, 0, 2 |
| | class, subclass, protocol | 0xFF, 0, 0 |
| | iInterface | 3 |
| endpoint | 0x81 | bulk IN, wMaxPacketSize 0x200 (high speed) or 0x40 (full speed), bInterval 0 |
| endpoint | 0x02 | bulk OUT, the same sizes |
| string 0 | languages | 0x0409 |
| string 1 | manufacturer | "SONY" |
| string 2 | product | "PS Vita" with the quotation marks as part of the string |
| string 3 | interface | "USB Debug Interface" |

### Host to Vita: OUT endpoint 0x02

- **Receive requests.** As soon as the device is configured, the read-queue thread queues both
  0x12000-byte receive requests (physically contiguous, completion callback set). The Vita arms OUT
  before it sends anything.
- **Completion.** A transfer is kept only if its return code is 0, more than 3 bytes arrived and
  byte 3 is 0x40, the DECI4p version byte. Otherwise the buffer is re-armed and **the data is
  silently dropped**. A kept transfer goes onto the done list, and DfMgr's data bit (0x2) is set if
  the driver is both bound and configured.
- **Length.** The transfer length comes from the endpoint's DMA block (see
  [USB](../usb.md#dma-blocks)); a transfer shorter than 0x12000 bytes completes with the number of
  bytes actually received. A transfer ends on a short packet or a zero-length packet, so a host must
  end every OUT transfer whose length is a multiple of wMaxPacketSize with a zero-length packet,
  unless it is exactly 0x12000 bytes.
- **Stream.** The read export serves bytes across one transfer until it is used up. DfMgr reads a
  16-byte header and then the body by the header's size. Several whole packets in one transfer
  work. A packet split across two transfers fails: the second transfer does not start with a
  header, fails the version-byte test and is dropped, which desynchronises the stream.
- **Checks in DfMgr.** A body over 0x11000 bytes is rejected. A bad version prints "[DECI] unknown
  packet version", sleeps 10 ms and returns; the 16-byte header is consumed and nothing else. There
  is no resynchronisation: one lost or extra byte breaks unit 1 until the device is reconnected.

Rule for a host: **send one or more whole DECI4p packets per OUT transfer, never a split packet,
at most 0x12000 bytes per transfer.**

### Vita to host: IN endpoint 0x81

- The write request asks `SceUdcd` for a zero-length packet: when an IN transfer is an exact
  multiple of wMaxPacketSize, a zero-length packet follows it. Every IN transfer therefore ends
  with a short packet or a zero-length packet.
- **One write call is one IN transfer**, at most 0x12000 bytes. DfMgr's USB write loops the export
  over its length. DfMgr's packet write fills the 16-byte header in place and hands the caller's
  buffer to the transport in one call; a later call for the same message continues the packet with
  no new header. So DCMP messages (0x14, 0x18 or 0x28 bytes) are one transfer each, but a DRFP WRITE
  request is two transfers: 0x2C bytes of DECI4p and DRFP header, then the data. **A host must treat
  IN as a byte stream** and cut packets by the u24 size at +0.
- The write export waits with no timeout: a host that stops reading IN stalls DfMgr's send thread.
- Before configuration the write export returns 0x8024FFF2; DfMgr's USB DCMP path ignores that
  error and consumes the message.

### Endpoint 0

`SceUdcd` handles the standard requests. SET_CONFIGURATION(1) configures the endpoints;
SET_CONFIGURATION(0) invalidates them and detaches; any other configuration value stalls. Class and
vendor requests go to the driver, which refuses them, so they stall. There is no vendor or class
handshake: the only handshake is DCMP, in-band.

### Link up

1. The status stage of SET_CONFIGURATION(1) calls the driver's attach, which sets status
   0x10000010.
2. The status thread wakes. If the configured bit changed and the driver is bound, it sets DfMgr's
   event flag to 0x4 (configured) or 0x8 (unconfigured). If the bound bit changed while configured,
   it sets 0x4; this covers DfMgr binding after configuration.
3. DfMgr's USB receive thread, on 0x4, prints "[DECI] PS Vita DevKit (target) USB: connecting",
   sets unit 1's link-up flag and sends DCMP 2/4 {0x0F, 1}.
4. On 0x8 it prints "disconnected", clears the link-up flag and disconnects the host.

Unit 1's transport-initialised flag was already set when DfMgr's USB threads started.

### Host procedure

1. **Enumerate**: GET_DESCRIPTOR(device), SET_ADDRESS, GET_DESCRIPTOR(configuration) for 9 and
   then 0x20 bytes, the strings if wanted, and SET_CONFIGURATION(1).
2. **Read IN from now on** as a byte stream. The first packet is the 24-byte 2/4. It passes the
   delivery gate because its destination is 0x6000; the 2/1s queued before this point were dropped
   by the gate.

   | Offset | Value | Field |
   |---|---|---|
   | +0x00 | 0x000018 | size |
   | +0x03 | 0x40 | version |
   | +0x04 | 0xA100 | source |
   | +0x06 | 0x6000 | destination |
   | +0x08 | 0x00000100 | protocol, DCMP |
   | +0x0C | 0 | reserved |
   | +0x10 | 2, 4 | type, code |
   | +0x14 | 0x0F, 1, 0, 0 | subject, state |

3. **Send DCMP 0/0** on OUT as one 20-byte transfer (a short packet). Source and destination are
   not checked; 0x4000 and 0xA100 follow the convention of the CP route.

   | Offset | Value | Field |
   |---|---|---|
   | +0x00 | 0x000014 | size |
   | +0x03 | 0x40 | version |
   | +0x04 | 0x4000 | source |
   | +0x06 | 0xA100 | destination |
   | +0x08 | 0x00000100 | protocol |
   | +0x0C | 0 | reserved |
   | +0x10 | 0, 0, 0 | type, code, padding |

4. **The Vita connects the host**: it prints "USB: connected" and replays 2/1, and 2/2 where needed,
   for every entry on unit 1, to destination 0x4000.
5. **Send DCMP 0/4** for each protocol to open, 24 bytes: the header above with size 0x18, then
   +0x10 type 0, code 4, and +0x14 the u32 protocol (for DRFP 0x00011100).
6. **Serve the protocols.** DRFP requests arrive with source 0xA100 and destination 0; replies go
   OUT, one whole packet per transfer.

A DCMP 1/0 echo is answered by the Vita itself; no keepalive is needed.

**Disconnect.** A bus reset, SET_CONFIGURATION(0) while configured, or VBUS removal detaches the
driver. DfMgr then sees 0x8, prints "USB: disconnected", clears the link and disconnects the host,
and pending DRFP requests fail with 0x80010013.

### Data that arrives before DfMgr binds

The receive-complete callback raises DfMgr's data bit only while the driver is bound and
configured, and nothing raises it later for a transfer already on the done list: the status thread
raises only the configured and unconfigured events. `SceDbgUsb` loads, and a PC can configure it,
before DfMgr loads and binds. A PC that sends as soon as the device appears can therefore complete
OUT transfers that DfMgr is never told about. Once both receive requests are used up that way, the
read-queue thread waits for a free buffer, DfMgr waits for data, and no OUT transfer is armed again
for the rest of the boot; every later host write times out. On the host side the sign is a 0x0F/1
status arriving after the host's first writes. A host avoids this by sending nothing until it has
received the 2/4 {0x0F, 1}, which DfMgr sends only after it has bound.

## Debug SDIO

### Controllers

Two controllers, each a 64 KiB window, carry DECI4p to the CP board. The Vita writes an SDIO card's
information into its window, and the CP's SD hosts enumerate each controller as SDIO function 1 of
a card.

| Controller | Module | Channels | Interrupts | Used by |
|---|---|---|---|---|
| 0xE5800000 | `SceSDbgSdio` (`sdbgsdio`), needs DIP switch 0xC1 | 4, one per core | 176–179 according to the developer wiki; `SceSDbgSdio` registers none and polls | SDfMgr |
| 0xE5810000 | `SceDbgSdio` (`dbgsdio`) | 2 | 0xB8 + n, `SceDbgSdio1Mbox<n>` | DfMgr unit 0, channel 0 |

The developer wiki names the two blocks SceSDbgSdio0 and SceDbgSdio1. `SceSDbgSdio` also registers a suspend handler (`SceKernelSuspendForDriver_105C5752`) that repeats
the card set-up when it runs on CPU 0.

### Card set-up

Each module writes the CIS tuples and then writes +0x040 = 0, then 1:

| Window | Tuples |
|---|---|
| common CIS, +0x400 | MANFID 0xFF55/0xAABB (`20 04 55 FF BB AA`); FUNCE type 0 with block size 0x800 and speed 0x32 (`22 04 00 00 08 32`); end (`FF`) |
| function CIS, +0x480 | MANFID again; FUNCE type 1, 0x2A bytes, with maximum block size 0x800, OCR 0x00FC0000 and the serial number's low byte at +0x48B = the unit (0 for 0xE5800000, 1 for 0xE5810000); FUNCID (`21 02 0C 00`); vendor tuple 0x80 with version 0x101 (`80 02 01 01`); end |

Bit 0 of +0x040, written last, probably signals card presence to the CP, whose card-detect
interrupt only starts a rescan.

### Channel registers

| Offset | Use |
|---|---|
| +0x040 | bit 0: card present (probably) |
| +0x100 + n × 0x10 | doorbell to the CP for channel n: the Vita writes commands and acknowledgements; the CP clears them by writing them back |
| +0x108 + n × 0x10 | doorbell to the Vita: the CP's commands and acknowledgements; the Vita clears them by writing them back |
| +0x140 | pending channels, bit n per channel, read by `SceDbgSdio`'s interrupt handler |
| +0x400, +0x480 | the common and function CIS |
| +0x800 + n × 0x100 | descriptor window for the CP's messages; the Vita's acknowledgement at +0x10, inline payload at +0x20 |
| +0xC00 + n × 0x100 | descriptor window for the Vita's messages; the CP's acknowledgement at +0x10, inline payload at +0x20 |

The offsets appear to be the SDIO function's offsets as the CP sees them, and a command written to
one doorbell appears to raise the other side's interrupt: SDIO function 1's interrupt on the CP, the
channel's GIC interrupt on the Vita.

A descriptor is four u32: aperture offset, size, flags, block size. Flag 0x2 selects an inline
payload, at most 0xE0 bytes at window +0x20; flags 0 announce a stream. A typical Vita message is
the inline descriptor {0xC20, 0x18, 2, 0x100}.

### Transmit and receive

| Direction | Sequence |
|---|---|
| Vita transmit, inline | write the descriptor and payload, write command 0x2 to the doorbell to the CP, busy-wait for 0x40000 in the doorbell to the Vita, clear it |
| Vita transmit, stream | write the descriptor, command 0x2, busy-wait for 0x20000; then for each chunk write command 0x4 and busy-wait for 0x40000 |
| Vita receive | write the acknowledgement at +0x810 + n × 0x100 and 0x20000 to the doorbell to the CP, busy-wait for 0x4 in the doorbell to the Vita, clear it, copy from the channel's 0x800 window, write 0x40000 to the doorbell to the CP |

None of the busy waits has a timeout, so a transmit blocks until the CP takes the message. At boot
each of `SceSDbgSdio`'s four channels queues a packet before the CP's driver is loaded; each
completes once that driver is up.

`SceDbgSdio`'s interrupt handler returns unless bit n of +0x140 is set; it then writes the low 16
bits of the doorbell to the Vita back to it and sets its event flags. The acknowledgements 0x20000
and 0x40000 are never handled by interrupt; the busy waits poll them.

### The CP side

The CP board runs Linux. Its `sce_sdio` driver accepts a card whose vendor tuple has version
0x101 or later and whose serial number is 0 or 1. It creates four ports per card and offers ports
0–3 of unit 0 (0xE5800000) and port 0 of unit 1 (0xE5810000) as device nodes. Its relay daemon, `dfcpm`, connects those ports to
the CP's USB device and so to the PC; it rewrites no header field in either direction. In FIFO mode
the CP pads a transfer to the 64-byte SDIO block size, and it accepts messages of up to 0x11000
bytes. It clears a stream's data command before its CMD53 read of the chunk has completed, so the
Vita can post its next descriptor while the CP is still reading the previous chunk.

The relay is described in [CP relay](../devkit/cp-relay.md), the board in [CP board](../devkit/cp-board.md).
