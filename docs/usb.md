# USB

How the PlayStation Vita's USB device controllers work and how firmware 3.65 drives them: the
controller blocks, their Toshiba UDC2 core, the Kermit bridge and per-endpoint DMA, the Pervasive
clock, reset, PHY and VBUS signals, `SceUsbServ`'s PHY bring-up and `SceUdcd`, the only module
that touches the controllers. The DevKit's debug function on bus 1 is described in
[DECI4p transports](deci4p/transports.md).

## Summary

- **Two device controllers**, bus 1 at 0xE40C0000 and bus 2 at 0xE40D0000. Bus 1 carries the
  DevKit's debug link; bus 2 is the handheld's USB connector (MTP and other functions). There are
  also three EHCI host controllers, at 0xE4020000, 0xE40B0000 and 0xE40E0000.
- **The core is a Toshiba UDC2**, the controller documented in chapter 3.16.3 of the TMPA910CRA
  datasheet, register for register. The bridge in front of it and the DMA engine are a Kermit
  design.
- **Endpoint 0 is a processor-driven FIFO; every other endpoint moves its data by DMA**, through a
  descriptor chain per endpoint.
- **The controller starts only when its PHY is ready and VBUS is present**, both read from
  Pervasive2 at 0xE3110000.

## Controllers

| | Bus 1 | Bus 2 |
|---|---|---|
| Base | 0xE40C0000 | 0xE40D0000 |
| Mapped size | 0x1000 | 0x1000 |
| Highest offset used | +0xB28 | +0xB28 |
| Controller interrupt (UDC2 and bridge) | 0x97 (151) | 0x9B (155) |
| DMA interrupt | 0x98 (152) | 0x9C (156) |
| PHY-ready interrupt | 0xA4 (164) | 0xAA (170) |
| VBUS interrupt | 0xA5 (165) | 0xAB (171) |
| Connector | the DevKit's debug USB (`SceDbgUsb`) | the multi-connector (PCH-1000) or micro-USB (PCH-2000) |

- The developer wiki names the interrupts `SceUdcdN_EP0`, `SceUdcdN_EP1-7`, `SceUdcdN_phy-ready`
  and `SceUdcdN_vbus`: the controller interrupt carries the UDC2's endpoint-0 and bus events, the
  DMA interrupt endpoints 1–7. `SceUdcd` registers all four handlers with priority 0x80 and CPU
  mask 0xF.
- `SceUdcd` also has interrupt numbers for a bus 0 (0xB5, 0xB6, 0xBE, 0xBF), but marks bus 0
  absent and maps no controller for it. The wiki's "SceUdcd0" at 0xE3110000 is the Pervasive2
  mapping.
- On a PlayStation TV, `SceUdcd` skips bus 2 as well.
- `SceDeci4pSDbgp`'s I/O region table lists both controllers with a size of 0x10000 (and the EHCI
  blocks at 0xE40B0000 and 0xE40E0000 with 0x1000). Nothing reaches past +0xB28.
- The controllers sit on the Toshiba T9ML7 logic die inside the CXD5315GG package, according to
  the wiki's Kermit page. They need no firmware image of their own.

### Block layout

| Range | Part |
|---|---|
| +0x000–+0x03C | Kermit bridge: interrupt summary, configuration and state |
| +0x200–+0x334 | Toshiba UDC2 core |
| +0x400 + ep × 0x100 | one DMA block per endpoint, endpoints 1–7 |

The UDC2 identification rests on five matches with the datasheet: every register offset from
UD2ADR (+0x200) to UD2INTNAKMSK (+0x334); the UD2CMD command codes, including the rule that
commands 2, 3, 4, 5, 7, 8, 9, 0xD and 0xE are held during a transfer and must be polled; the
EPx_Status encodings; the layout of UD2INT; and the UD2ADR speed field. The firmware's command
polls test exactly the fields the datasheet says each command changes.

The bridge and DMA are not the TMPA910's UDC2AB. UDC2AB has UDINTSTS at +0x000 and UDINTENB at
+0x004, reaches the UDC2 indirectly through UDC2RDREQ/UDC2RDVL, signals USB reset, reset end and
suspend in UDINTSTS bits 9, 10 and 8, and has one master read and one master write DMA. Kermit
never touches +0x000, uses +0x004 as a DMA summary, maps the UDC2 directly at +0x200, signals
reset, reset end and suspend in +0x024 bits 16, 17 and 18, and has a descriptor-chain DMA block per
endpoint. Names of bridge and DMA registers below are descriptive; Sony's names are not known.

## Registers

| Offset | Name | Access | Use |
|---|---|---|---|
| +0x000 | | | never touched |
| +0x004 | DMA summary | RO | bits 1–7: endpoint n's DMA block has status; read by the DMA interrupt |
| +0x010 | bridge configuration | W | 0xFFFFFFFE at start |
| +0x014 | bridge configuration | W | 1 at start |
| +0x024 | bridge interrupt status | R; bits 16–21 W1C | controller interrupt status |
| +0x028 | bridge configuration | W | 0x380000 at start |
| +0x02C, +0x030 | bridge configuration | W | 0 at start, before the PHY wait |
| +0x034 | power request | W | 2 on suspend, 4 on resume |
| +0x038 | bridge state | RO | link-gone, suspend and FIFO-clear bits |
| +0x200 | UD2ADR | R/W | address, device state, speed |
| +0x204 | UD2FRM | RO | frame number; not used |
| +0x208 | UD2TMD | W | test mode |
| +0x20C | UD2CMD | W, bits 11:8 RO | commands |
| +0x210 | UD2BRQ | RO | bmRequestType (7:0), bRequest (15:8) |
| +0x214 | UD2WVL | RO | wValue |
| +0x218 | UD2WIDX | RO | wIndex |
| +0x21C | UD2WLGTH | RO | wLength |
| +0x220 | UD2INT | R/W, bits 7:0 W1C | interrupt flags and masks |
| +0x224 | UD2INTEP | W1C | never touched (masked) |
| +0x228 | UD2INTEPMSK | R/W | 0xFF at every reset end |
| +0x22C | UD2INTRX0 | W1C | never touched |
| +0x230 | UD2EP0MSZ | R/W | 0x40 at start |
| +0x234 | UD2EP0STS | RO | polled after an endpoint-0 stall |
| +0x238 | UD2EP0DSZ | RO | FIFO empty and full checks |
| +0x23C | UD2EP0FIFO | R/W, 16 bits | endpoint-0 data |
| +0x230 + n × 0x10 | UD2EPnMSZ | R/W | maximum packet size, n = 1–7 |
| +0x234 + n × 0x10 | UD2EPnSTS | R/W | type, direction, mode, status |
| +0x238 + n × 0x10 | UD2EPnDSZ | RO | polled by FIFO clear |
| +0x23C + n × 0x10 | UD2EPnFIFO | | never touched: DMA only |
| +0x330 | UD2INTNAK | W1C | never touched |
| +0x334 | UD2INTNAKMSK | R/W | never touched |
| +0x400 + n × 0x100 | DMA block | | see [DMA blocks](#dma-blocks) |

The firmware never touches UD2FRM, UD2INTEP, UD2INTRX0, UD2INTNAK, UD2INTNAKMSK or the endpoint
1–7 FIFOs.

## Bridge

### +0x024, interrupt status

The controller interrupt handler reads this word once, and only while the bus's run state is
"started". If VBUS (Pervasive2 F50) is clear for the bus, it writes the value back and returns.

| Bits | Meaning | Handling |
|---|---|---|
| 7:0 | a copy of UD2INT 7:0 | not cleared here; acknowledged through UD2INT |
| 16 | USB reset start | W1C. On flag-1 boards sets GPIO0 port 24; detaches if configured, cancels all 8 endpoints, forgets the speed |
| 17 | USB reset end | W1C. On flag-1 boards clears GPIO0 port 24. If the speed is unknown, reads it from UD2ADR (& 0x3000 = 0x2000 is high speed, else full speed) and writes UD2INTEPMSK = 0xFF |
| 18 | suspend state changed | W1C, then reads +0x038 (see [Suspend and resume](#suspend-and-resume)) |
| 19, 20, 21 | unknown | W1C only |

### +0x038, state

Read-only; the firmware never writes it. From the way it is used:

- **Bits 0–1, link gone.** If either is set, the endpoint-0 FIFO waits and the DMA cancel loops
  give up.
- **Bit 1, suspended.** After +0x024 bit 18, set means suspend and clear means resume. The UDC2's
  own suspend bit (UD2ADR bit 11) is never read.
- **Bit 2.** Aborting an endpoint issues EP_FIFO_Clear only while this bit is set.

### Other bridge words

+0x010, +0x014, +0x028, +0x02C and +0x030 are written once each at controller start and never
read. 0x380000 is exactly bits 19–21, the unknown bits of +0x024, so +0x028 probably enables or
routes them; +0x010 with only bit 0 clear looks like a mask leaving one source unmasked. +0x034 is
probably a PHY or link power request. +0x004 is never written; its bits presumably clear when the
endpoint's DMA status is acknowledged.

## UDC2 core

Bit fields follow the datasheet.

| Register | Fields | Firmware use |
|---|---|---|
| UD2ADR | 15 stage_err (RO); 14 ep_bi_mode; 13:12 cur_speed (RO: 1 full, 2 high); 11 suspend (RO); 10 configured, 9 addressed, 8 default; 6:0 dev_adr | reset end reads 13:12. SET_ADDRESS writes address \| 0x200, or 0x100 for address 0 while addressed. SET_CONFIGURATION(1) writes address \| 0x400; SET_CONFIGURATION(0) while configured writes address \| 0x200 |
| UD2FRM | 15 create_sof; 13:12 f_status; 10:0 frame | not used |
| UD2TMD | 7:0 t_sel | wIndex >> 8 on the status stage of SET_FEATURE(TEST_MODE) |
| UD2CMD | 15 int_toggle; 11:8 rx_nullpkt_ep (RO); 7:4 endpoint; 3:0 command | below |
| UD2BRQ, UD2WVL, UD2WIDX, UD2WLGTH | the SETUP packet | read on i_setup with 32-bit reads; BRQ is read twice, for byte 0 and byte 1 |
| UD2INT | 15:8 masks (1 = masked): m_nak, m_ep, m_ep0, m_sof, m_rx_data0, m_status, m_status_nak, m_setup; 7:0 flags (W1C): i_nak 7, i_ep 6, i_ep0 5, i_sof 4, i_rx_data0 3, i_status 2, i_status_nak 1, i_setup 0 | below |
| UD2INTEPMSK | bit per endpoint, 1 = masked | 0xFF: data endpoints report only through their DMA blocks |

### UD2INT

The firmware keeps a shadow of the mask byte. Activation sets it to **0xD800**, which masks nak, ep,
sof and rx_data0 and leaves setup, status_nak, status and ep0 enabled. Every acknowledgement writes
shadow | flag, so the masks are rewritten on each one. The first write, at controller start, is
0xD810.

The handler takes the flags in this order:

1. **Bit 7, NAK**: acknowledge only.
2. **Bit 5, endpoint 0**:
   - If UD2EP0DSZ is 0 this is an IN data stage. With more data to send, the firmware waits for the
     FIFO to drain (giving up if +0x038 & 3), writes up to 64 bytes as 16-bit words with an odd last
     byte as a byte write, and issues EP_EOP for a short packet. With nothing left it completes the
     request.
   - Otherwise it is an OUT data stage: the firmware reads the FIFO two bytes per read, waiting for
     DSZ ≠ 0 with the same escape, completes the request and issues Setup_Fin.
   - If the host sent more than asked for, it stalls: command 4, then polls EP0STS & 0xE00 = 0x600.
3. **Bit 3, RX zero**: acknowledge only.
4. **Bit 0, SETUP**: reads the four SETUP registers, issues Setup_Received (0xB), dispatches the
   request and stalls endpoint 0 on an error. Right after the dispatch it issues Setup_Fin (1) when
   bRequest & 0xF5 = 1 (CLEAR_FEATURE, SET_FEATURE, SET_CONFIGURATION, SET_INTERFACE) or bRequest = 5
   (SET_ADDRESS).
5. **Bit 1, status NAK**: for other requests, issues Setup_Fin once UD2EP0DSZ is 0.
6. **Bit 2, status**: carries out what waits for the status stage: SET_FEATURE(TEST_MODE) writes
   UD2TMD, SET_FEATURE(ENDPOINT_HALT) stalls, SET_CONFIGURATION(1) makes the device configured and
   calls the function drivers' attach.
7. **Bit 4, SOF**: used after a resume. Masks SOF again (shadow |= 0x1000), writes UD2INT = old
   shadow | 0x1010 and marks the connection state 0x200.

### UD2CMD

A helper writes the command and polls for up to 1000 µs; the commands in mask 0x63BC are waited
on.

| Command | Name | The firmware waits for | Issued by |
|---|---|---|---|
| 1 | Setup_Fin | | the interrupt handler; SET_ADDRESS and SET_CONFIGURATION |
| 2 | Set_DATA0 | EPxSTS & 0x3000 = 0 | never issued |
| 3 | EP_Reset | EPxSTS & 0xF00 = 0: status Ready and disable clear | endpoint initialisation; CLEAR_FEATURE(ENDPOINT_HALT) |
| 4 | EP_Stall | EPxSTS & 0xE00 = 0x600 | stalling an endpoint; endpoint-0 errors |
| 5 | EP_Invalid | EPxSTS & 0xE00 = 0xE00 | only in an operation that nothing calls |
| 7 | EP_Disable | EPxSTS bit 8 set | endpoint initialisation |
| 8 | EP_Enable | EPxSTS bit 8 clear | never issued |
| 9 | All_EP_Invalid | reads EP1–6 STS and returns without waiting | SET_CONFIGURATION(0) while configured |
| 0xA | USB_Ready | | controller start; enables the D+ pull-up |
| 0xB | Setup_Received | | i_setup |
| 0xC | EP_EOP | | a short endpoint-0 IN packet |
| 0xD | EP_FIFO_Clear | DSZ = 0 and MSZ bit 12 clear | aborting an endpoint (only with +0x038 bit 2); stalling an endpoint (always) |
| 0xE | EP_TX_0DATA | MSZ bit 15 set | never issued |

The firmware never issues EP_Enable. After EP_Disable it issues EP_Reset and waits for
EPxSTS & 0xF00 = 0, which includes the disable bit. The datasheet says only EP_Enable clears
disable; since endpoints work after this sequence, Kermit's EP_Reset clears disable as well.

With EP_TX_0DATA never issued, an endpoint-0 IN data stage that is a whole number of 64-byte packets
and shorter than wLength ends without a zero-length packet.

### Endpoint banks

Each endpoint 0–7 has four words at +0x230 + ep × 0x10: MSZ, STS, DSZ and FIFO. EP7's STS (+0x2A4)
is read after All_EP_Invalid, so all eight endpoints exist.

| Register | Fields | Firmware use |
|---|---|---|
| EP0MSZ | 15 tx_0data (RO); 12 dset; 6:0 max_pkt (reset 0x40) | 0x40 at start |
| EP0STS | 15 ep0_mask; 13:12 toggle; 11:9 status (0 Ready, 1 Busy, 2 Error, 3 Stall) | polled for 0x600 after a stall |
| EP0DSZ | 6:0 size | IN: 0 means the FIFO is empty. OUT: the bytes waiting |
| EP0FIFO | 16 bits per access | 32-bit writes of 16-bit data; an odd last byte as a byte write |
| EPxMSZ | 15 tx_0data; 12 dset (RO); 10:0 max_pkt | wMaxPacketSize & 0x7FF, rounded up to even |
| EPxSTS | 15 pkt_mode (1 dual packet); 14 bus_sel (1 direct, for DMA); 13:12 toggle (RO); 11:9 status (RO: 0 Ready, 2 Error, 3 Stall, 7 Invalid; reset 7); 8 disable (RO); 7 direction (1 IN); 3:2 t_type (1 isochronous, 2 bulk, 3 interrupt); 1:0 num_mf | below |
| EPxDSZ | 10:0 size | polled by EP_FIFO_Clear |
| EPxFIFO | | not used |

Endpoint initialisation builds EPxSTS from 0xC000 (dual packet and direct access) when the endpoint
is 1 or 2 with a packet size up to 0x400, or 3 and up with one up to 0x200, and from 0x4000
otherwise; it then ORs in the type (isochronous 4, bulk 8, interrupt 0xC) and 0x80 for IN. A bulk IN
endpoint 1 gets 0xC088 and a bulk OUT endpoint 2 0xC008. The datasheet's DMA chapter forbids
starting a DMA on an endpoint whose bus_sel selects common-bus access, which is why every endpoint
but endpoint 0 has bit 14 set.

## DMA blocks

Each endpoint 1–7 has a 0x100-byte block at +0x400 + ep × 0x100 (the slot of endpoint 0 is unused).

| Offset | Name | Use |
|---|---|---|
| +0x00 | maximum packet | wMaxPacketSize & 0x7FF, not rounded |
| +0x04 | busy | bit 0: channel busy; abort and stall test it first |
| +0x08 | control | 1 runs the chain at +0x18; 2 cancels, after which the firmware reads it back until it reads 2 (or +0x038 & 3) and writes 0. On a busy channel the firmware only clears bit 0 |
| +0x0C | status | W1C, below |
| +0x10 | configuration | 0x10000 after the endpoint reset |
| +0x18 | descriptor | physical address of the first descriptor |
| +0x28 | actual length | bytes received on OUT, read at completion |

### DMA status

The DMA interrupt handler checks VBUS and the run state, reads +0x004 and, for each set bit 1–7,
reads that block's +0x0C. The branches are exclusive and taken in this order:

| Bit | Firmware action | Request result |
|---|---|---|
| 0 | W1C 1, also 8 and 4 if bits 3 and 2 are set. IN: actual length = requested length. OUT: reads +0x28 | 0 |
| 2 | W1C 4; OUT: reads +0x28 | 0 |
| 3 | W1C 8; OUT: reads +0x28 | 0 |
| 4 | W1C 0x10; OUT: marks the endpoint and reads +0x28 | −4 (0xFFFFFFFC) |
| 6 | W1C 0x40; stalls the endpoint if a stall is pending, else aborts it | −5 |
| 8 | W1C 0x100; aborts the endpoint | −6 |
| 1, 5, 7, 17 | W1C | none |
| 18 | W1C 0x40000; clears the endpoint state | −6 |

Bit 0 is the normal completion; the meanings of the other bits are known only from this handling.

- **Bit 4 completes twice.** The OUT completion reads +0x28 and completes the head request with −4,
  then falls through to the common completion with 0. By then the head has moved to the next queued
  request, which is completed at once with 0 and whatever its length field holds; with one request
  queued the second call returns early.
- **Bit 6 follows a busy stop.** Aborting or stalling a busy channel only clears the run bit, marks
  the endpoint (a stall sets a pending-stall flag) and returns 0x80243006 without completing the
  request. The pending stall is carried out only in the bit-6 branch, so bit 6 is most likely the
  interrupt a busy channel raises once it has stopped.

### Descriptors

A descriptor is 16 bytes: {control, buffer physical address, length, next physical address}; next =
0xFFFFFFFF ends the chain. They live in "SceUdcdDmaTag", a 0x1000-byte block (memory type
0x10200806) with 0x200 bytes, room for 32 descriptors, per endpoint.

| Transfer | Control |
|---|---|
| OUT bulk or interrupt | 0x0D |
| OUT isochronous | 0x1D |
| OUT, type 0 | 0x0C |
| IN | 0x2C |
| IN isochronous | 0x3C |
| IN whose length is a multiple of the packet size, with the request's zero-length flag set | first descriptor 0x20 (isochronous 0x30) chained to {0x2C or 0x3C, 0, 0, 0xFFFFFFFF}, a zero-length packet |

Bits 2 and 3 are always set; bit 5 appears to mean IN, bit 4 isochronous, and bit 0 OUT or "stop on
a short packet". A kick writes +0x18 = the descriptor address and then +0x08 = 1. An OUT transfer
ends on a short packet or a zero-length packet, and +0x28 then holds the bytes received.

The flag at +0x10 of a `SceUdcdDeviceRequest` is this zero-length-packet request (vitasdk calls it
`isControlRequest`).

## Clock, reset, PHY and VBUS

These registers are outside the controller block.

| Register | Use |
|---|---|
| Pervasive Misc 0xE3100084 + bus × 4 | mode, bit 0: 1 device, 0 host |
| Pervasive Misc 0xE310017C | a two-bit power field per bus, bits 2n+1:2n; 2 means quiesced. All three start at 2 (0x2A); starting bus 1 clears its field (0x22) |
| Pervasive Reset 0xE3101090 + bus × 4 | bit 0 host, bit 1 device, bit 3 PHY |
| Pervasive Gate 0xE3102090 + bus × 4 | the same bits |
| Pervasive2 0xE3110F30 | PHY ready, bit n for bus n; read-only |
| Pervasive2 0xE3110F34 | PHY-ready latch, W1C, acknowledged by the PHY-ready interrupt handler |
| Pervasive2 0xE3110F50 | VBUS present, bit n for bus n; checked before starting the controller and at the top of both controller interrupt handlers |
| Pervasive2 0xE3110F54 | VBUS latches, W1C: insertion bit 4n, removal bit 4n + 1 |
| Pervasive2 0xE3110F58 | set to 0x333 at USB start-up; activation clears 3 << bus × 4; meaning unknown |
| GPIO0 port 5 | bus 2 VBUS / cable detect on some boards, active low |
| GPIO0 port 12 | configured with port 5 and read by the "SceUdcdAlarmCookieDetect" timer |
| GPIO0 port 24 | flag-1 boards: set on controller start and at USB reset, cleared at reset end, on disconnect and at activation |
| GPIO1 port 3 | flag-1 and flag-2 boards: set on controller start, cleared on disconnect |

`SceUdcd` maps Pervasive2 at 0xE3110000 itself.

### Bus 2's VBUS source

`SceUdcd` takes a flag for bus 2 from the third byte of the Syscon hardware information (board
names from the developer wiki):

| Third byte | Flag | Boards | VBUS source |
|---|---|---|---|
| 0x40, 0x60 (mask 0xDF = 0x40), 0x30 | 1 | PCH-10xx (IRS-002, IRS-1001) | GPIO0 port 5 low and F50 bit 2; GPIO0 port 24 switched |
| 0x80, 0x82 (mask 0xFD = 0x80), 0x90 | 2 | PCH-20xx (USS-1001, USS-1002) | GPIO0 port 5 low and F50 bit 2; port 24 unused |
| anything else | 0 | the DevKits (IRT-001, IRT-002) | F50 bit 2 only |

On bus 1 the flag is 0, so bus 1 uses F50 alone; no Syscon call appears on its path. With flag 1 or
2, the GPIO path starts the controller and a 500 ms "SceUdcdAlarmCookieDetect" timer when GPIO0
port 5 is low and F50 is set. With the GPIO low and F50 clear it records a connected state (0x200)
with error 0x80243FFE and starts nothing, which looks like a charger-only connection. The Linux
port's device tree for the PCH-1000 describes the same two GPIOs (VBUS on GPIO0 5, active low;
switch on GPIO0 24, active high).

### PHY bring-up: SceUsbServ

`SceLowio` provides the Pervasive operations:

| Export | Effect |
|---|---|
| `ScePervasiveForDriver_4AF7A01E` | assert reset bits |
| `ScePervasiveForDriver_13CC07C9` | release reset bits |
| `ScePervasiveForDriver_A2EFD7AF` | set gate bits |
| `ScePervasiveForDriver_AD1E81EB` | clear gate bits |
| `ScePervasiveForDriver_6B2BE37E` | write the mode bit at 0xE3100084 + port × 4 |
| `ScePervasiveForDriver_4F64DEF6` | quiesce a port: assert reset 0xB, gate off 0xB, select mode 1, release the PHY reset (0x8) and set the port's power field to 2 |
| `ScePervasiveForDriver_BB67EF58` | assert the PHY reset (0x8) and clear the port's power field, before a start |

`SceUsbServ` uses mode 0 with the clock and reset mask 9 (host and PHY) before a host start, and
mode 1 with mask 0xA (device and PHY) before a device start. The other controller's reset bit can
stay asserted while the selected path runs.

At `module_start` `SceUsbServ` brings up PHY 1 and then PHY 2. For each it selects device mode with mask 0xA and calls `ksceUdcdWaitBusInitialized(500, port)` up
to 2000 times; if the PHY never becomes ready it logs the timeout and carries on. It then calls
`SceUdcdForDriver_E9E75C49(port)`, through which `SceUdcd` records that the bus has a working PHY
and leaves the port quiesced (reset 0x3, power field 2). `ksceUsbServMacSelect(port, n)` does
nothing when the port's selection is already n, which `module_start` has made 1 for port 1.

**PHY readiness.** `ksceUdcdWaitBusInitialized` tests bit `port` of F30: if it is set it returns at
once, otherwise it clears the port's event flag and waits on it ("SceUdcd1PhyReady" for bus 1). The
PHY-ready interrupt (0xBE for bus 0, 0xA4 for bus 1, 0xAA for bus 2) writes the bus's mask (1, 2 or
4) to F34, reads F30 and, if the bit is set, sets the event flag. A separate helper busy-polls F30
about ten times. The PHY-ready and VBUS interrupt families are distinct: VBUS is 0xBF, 0xA5 and
0xAB with F50 and F54.

## Programming sequences

### SceUdcd start

At `module_start` `SceUdcd` maps Pervasive2 and each present controller (memory type 0x20100806,
0x1000 bytes), fills a per-bus operations table (PHY enable, activate, deactivate, standard
requests, endpoint initialisation, abort, stall, IN kick, OUT kick) and registers the four
interrupt handlers of each bus.

### Activation

`ksceUdcdActivateInternal(product id, 0, bus)` checks the bus is idle and not yet activated, and
that bDeviceClass is 0 when several function drivers are linked (else 0x80243301). It assigns
endpoint numbers, builds the descriptors and runs the activate operation:

1. Marks the bus activated, sets the UD2INT shadow to 0xD800 and allocates "SceUdcdDmaTag".
2. Waits for PHY ready (busy-wait, argument 200). The port is still quiesced, so this times out;
   the result is ignored.
3. Sets up the bus-2 GPIOs when the flag says so.
4. Clears 3 << bus × 4 in Pervasive2 F58.
5. If the bus has a PHY and VBUS is present (F50 bit bus, or the GPIO for flags 1 and 2), starts
   the controller.
6. In every case enables the VBUS interrupt.

### Controller start

1. `ScePervasiveForDriver_BB67EF58(bus)`: PHY reset on, power field cleared.
2. `ScePervasiveForDriver_A2EFD7AF(bus, 0xA)`: device and PHY gates on.
3. `ScePervasiveForDriver_13CC07C9(bus, 0xA)`: device and PHY resets released. The reset word goes
   0x3, 0xB, 0x1.
4. +0x02C = 0, +0x030 = 0.
5. Waits for PHY ready (argument 250).
6. +0x010 = 0xFFFFFFFE, +0x014 = 1, +0x028 = 0x380000.
7. Run state "started"; UD2INT = 0xD810.
8. UD2EP0MSZ = 0x40.
9. **UD2CMD = 0xA, USB_Ready**: the controller can now be enumerated.
10. Enables the controller and DMA interrupts.

### VBUS

The VBUS handler reads the latches in F54:

- **Insertion** (bit 4 × bus) with F50 set: the controller start above, then
  `ksceKernelPowerTick(0)`. On flag-1 and flag-2 boards the GPIO handler does the same and also
  sets GPIO1 port 3 (and, for flag 1, GPIO0 port 24).
- **Removal** (bit 4 × bus + 1) with F50 clear: disconnect.

The controller interrupt acts only while the run state is "started" and F50 is set; otherwise it
writes +0x024 back and returns.

### Bus reset

+0x024 bit 16 (reset start): acknowledge, detach, cancel every endpoint. Bit 17 (reset end):
acknowledge, read the speed from UD2ADR, write UD2INTEPMSK = 0xFF.

### Control transfers

- **SETUP**: i_setup, acknowledge (0xD801), read the packet, Setup_Received, dispatch.
- **IN data stage.** Queueing the request runs the IN kick at once, still under the bus's spinlock:
  after checking +0x038 & 3 and EP0DSZ = 0 it copies the first packet, at most 64 bytes, into
  UD2EP0FIFO two bytes at a time, and issues EP_EOP when 63 or fewer bytes remain. Each further
  packet is written on i_ep0, which is acknowledged by writing 0x20 to UD2INT. The request completes
  on the i_ep0 that finds DSZ = 0 with nothing left; the status stage then raises i_status_nak,
  answered with Setup_Fin.
- **OUT data stage**: i_ep0 with DSZ ≠ 0, read the FIFO, complete the request, Setup_Fin.
- **No data stage**: Setup_Fin right after the dispatch for SET_ADDRESS, SET_FEATURE,
  CLEAR_FEATURE, SET_CONFIGURATION and SET_INTERFACE.
- **SET_ADDRESS** is handled at SETUP time: UD2ADR = address | 0x200, then Setup_Fin.
- **SET_CONFIGURATION(1)**: UD2ADR = address | 0x400; if already configured, detach and cancel;
  initialise each endpoint (MSZ, STS, DMA +0x00, EP_Disable and wait for bit 8, EP_Reset and wait
  for 0xF00 = 0, DMA +0x10 = 0x10000); Setup_Fin; on i_status the device is configured and the
  function drivers' attach is called.
- **SET_CONFIGURATION(0)** while configured: UD2ADR = address | 0x200, All_EP_Invalid, read EP1–7
  STS, detach and cancel; the device is back in the addressed state. Other values than 0 and 1 are
  refused with 0x80243F01 and stall.
- **CLEAR_FEATURE(ENDPOINT_HALT)**: abort, cancel, then EP_Reset with its wait.
- **SET_FEATURE(ENDPOINT_HALT)**: stall the endpoint.

### Bulk transfers

1. Build the descriptor chain.
2. Kick: +0x18 = its address, +0x08 = 1.
3. The DMA interrupt arrives: +0x004 bit n, then +0x0C bit 0, acknowledged.
4. OUT: read +0x28.
5. Complete the request and kick the next one.

### Abort, stall and clear halt

- **Abort.** Busy (+0x04 bit 0): clear the run bit and return 0x80243006, without a FIFO clear.
  Idle: +0x08 = 2, wait for it to read 2 (or +0x038 & 3), +0x08 = 0, then EP_FIFO_Clear if +0x038
  bit 2 is set.
- **Stall.** Endpoint 0: command 4, wait for EP0STS & 0xE00 = 0x600. Other endpoints, busy: clear
  the run bit, mark a stall pending and return 0x80243006; the stall is issued from DMA status bit
  6. Idle: cancel as above, always EP_FIFO_Clear, then command ep << 4 | 4 and wait for 0x600.

### Suspend and resume

Handled on +0x024 bit 18.

- **Suspend** (+0x038 bit 1 set): save the device state, enter state 4, stop USB charging on flag-1
  and flag-2 boards, write +0x034 = 2, detach if configured and cancel every endpoint.
- **Resume** (bit 1 clear): write +0x034 = 4, wait for PHY ready (argument 250), unmask SOF (shadow
  &= ~0x1000, UD2INT = shadow | 0x10), restore the state and, if configured, abort every endpoint
  and attach again. The first SOF masks SOF again and marks the connection 0x200.

### Disconnect

On a VBUS removal: disable the controller and DMA interrupts, detach and cancel every endpoint,
drive GPIO0 port 24 and GPIO1 port 3 low, and quiesce the port with
`ScePervasiveForDriver_4F64DEF6`. No controller register is written except through the endpoint
aborts; deactivation writes none either.

## SceUdcd

`udcd.skprx` is the hardware driver. Function drivers register with it: on bus 2 through the
ordinary `SceUdcdForDriver` calls (`usbmtp.skprx` for MTP, with `libmtp.suprx` as the user-facing
service, as well as pspcm and storage), on bus 1 through the `Internal` variants, which take a bus
argument (`SceDbgUsb`). `usbserial.skprx` uses bus 2 unless it is given the module argument "1";
the boot script loads it without arguments, and its bus-1 activation is in the export
`SceUsbDevSerial_DAE5C362`.

### Descriptors

`SceUdcd` builds the descriptors a host reads from the linked drivers' tables:

- **Device**: idVendor 0x054C and idProduct the activation's product id; iManufacturer 1 and
  iProduct 2; iSerialNumber 3 only when a driver supplies a serial string. Without a driver product
  string the default manufacturer "SONY" and the default product "PS Vita", quotation marks
  included, are used.
- **Configuration**: bNumInterfaces is the total over all linked drivers and wTotalLength the sum;
  iConfiguration is 0. On the bus-1 path the power fields are 0xC0 and bMaxPower 1, instead of 0x80
  and 0xFA.
- **Interfaces**: bInterfaceNumber is offset by the interfaces of earlier drivers, and iInterface by
  the number of default strings (2), so a driver's first string becomes string 3.
- **Strings**: index 0 returns the language list 0x0409 (`04 03 09 04`), built per bus; 1 and 2 the
  manufacturer and product; 3 and up the drivers' string tables. Index 0xEE, the Microsoft OS
  descriptor, is handled separately.
- **Endpoints**: IN endpoints get the odd numbers 1, 3, 5, 7 and OUT endpoints the even numbers 2,
  4, 6; a clash returns 0x80243305. The DMA interrupt handler tells IN from OUT by this parity.

A device whose class is not 0 must be the only driver on its bus. After activation
`ksceUdcdStartInternal` refuses new drivers on the bus with 0x80243006. Class and vendor requests
go to the driver's request callback; a negative return stalls endpoint 0 (command 4).

## Board

The developer wiki's board pages add these details:

- On PCH-1xxx boards a Texas Instruments TS3USB31RSER connects to the Cookie and Kermit USB
  interfaces. It is a 1:1 SPST analog isolation switch, not a controller or PHY, with one OE input:
  high isolates D+ and D−, low connects them. GPIO0 port 24, which `SceUdcd` drives on flag-1
  boards, may be its OE; the board pages do not establish that net.
- On those boards the external data lanes also go to the SN99057 ("Cookie") in parallel, for
  charge sensing: its pins 34/35 take USB VBUS, 6/7 observe D+ and D− (and connect to the TS3USB31's
  D+ and D− nets), 39/40 are I2C, and 8/9/10 connect to Kermit GPIO B20, A23 and A25. The SN99057
  is a custom TI part with no public datasheet.
- Slim (PCH-2000) boards replace it with a C3008A2, which appears to carry the USB data itself.
