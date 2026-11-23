# DECI4p

DECI4p is the debug link of the DevKit firmware. It connects the Vita to Sony's Target Manager
on a PC, which runs the host tools (`psp2run`, `psp2ctrl`, the debugger, the profilers) and serves
the `host0:` file system. This page covers the Vita side of firmware 3.65 (DevKit 3.650.011): the
packet format, the two link managers, their control protocol DCMP, the registered protocols and
what a host has to send to bring a link up. The protocols are described in their own documents
(see [Protocol documents](#protocol-documents)), the transports in [transports.md](transports.md).

## Summary

- **Every message is one packet with a 16-byte header**: size, version 0x40, source and
  destination node, protocol number. There are no sequence numbers, acknowledgements, windows or
  retransmissions, and no fragmentation: a packet is at most 0x11000 bytes.
- **Two managers carry all traffic.** `SceDeci4pDfMgr` runs one protocol table over two units,
  unit 0 on the debug SDIO link to the DevKit's CP board and unit 1 on the Vita's own USB port.
  `SceDeci4pSDfMgr` runs one instance per CPU core over a second SDIO controller.
- **Each client module registers a protocol** with the manager, which announces it to the host.
  The host must connect (DCMP 0/0) and then open each protocol it wants (DCMP 0/4). Nothing comes
  back for an open.
- **DIP switch 0xC3 picks the route.** With it clear, `SceDbgUsb` loads and the Target Manager
  protocols (`host0:`, the loader, the debugger, input, capture, DTrace) bind to the USB unit.
  With it set, they all go over the CP board.

## Nodes

Each end of a link has a 16-bit node number. The Vita writes its own node into every packet it
sends.

| Node | Owner |
|---|---|
| 0x4000 | the PC (Target Manager) |
| 0x6000 | the CP board of a DevKit |
| 0x8000 | pseudo node used inside the Vita: the source and destination of the status pseudo-packets a manager hands its clients, and the source in `SceDeci4pUserp`'s header template (the manager rewrites it) |
| 0xA000 | `SceDeci4pDfMgr` unit 0 (debug SDIO) |
| 0xA100 | `SceDeci4pDfMgr` unit 1 (USB) |
| 0xA201, 0xA202, 0xA204, 0xA208 | `SceDeci4pSDfMgr` on cores 0–3: 0xA200 \| 1 << cpu |
| 0 | destination of most Vita packets; the CP routes it to the PC |

Most protocols register destination node 0, so their packets leave with destination 0.

## Packet header

All integers are little-endian. Offsets in the protocol documents are from the first byte of the
packet, header included, unless a document says otherwise.

| Offset | Type | Field | Vita behaviour |
|---|---|---|---|
| +0x00 | u24 | total size, header included | receive rejects more than 0x11000 ("[DECI] illegal packet size") |
| +0x03 | u8 | version, 0x40 | any other value logs "[DECI] unknown packet version" |
| +0x04 | u16 | source node | written on send: 0xA000 on unit 0, 0xA100 on unit 1 |
| +0x06 | u16 | destination node | written on send from the registration's destination node, except for DCMP; never checked on receive by DfMgr |
| +0x08 | u32 | protocol | all 32 bits are matched against the registered protocols; the low byte is the port |
| +0x0C | u32 | reserved | 0 on send, never read on receive |

A host can therefore reply with any source and destination; DfMgr dispatches by protocol alone.

## The managers

### SceDeci4pDfMgr

DfMgr loads only with DIP switch 0xC2 set. It creates two units:

- **Unit 0**, node 0xA000, on the debug SDIO controller at 0xE5810000 (`SceDbgSdio`). It always
  exists.
- **Unit 1**, node 0xA100, on the USB device port through `SceDbgUsb`. It exists only if
  `SceDbgUsb` is loaded, which it is only with DIP switch 0xC2 set and 0xC3 clear.

Each unit has a manager socket (0xFFF for unit 0, 0xFFE for unit 1) for DCMP. Protocol sockets
are numbered from 0x1000. The table holds 32 protocols.

Each unit has a flag word:

| Flag | Set by |
|---|---|
| 0x1 | transport initialised: at start for SDIO, when DfMgr's `SceDeci4pDfMgrUsbSend` and `SceDeci4pDfMgrUsbRecv` threads start for USB (no cable or host needed) |
| 0x2 | link up: at initialisation for SDIO; for USB it follows the cable (set when the PC configures the device, cleared when it is unconfigured) |
| 0x4 | host connected: DCMP 0/0 or 0/2 sets it, 0/1 or 0/3 clears it |
| 0x40 | transport write error |

When unit 1 links up, DfMgr prints "[DECI] PS Vita DevKit (target) USB: connecting" and sends
DCMP 2/4 {0x0F, 1} (see [Status to the CP](#24-status-to-the-cp)); when it goes down it prints
"disconnected" and treats the host as disconnected.

### SceDeci4pSDfMgr

SDfMgr runs one instance per core, node 0xA200 | 1 << cpu, each on its own channel of the debug
SDIO controller at 0xE5800000 (`SceSDbgSdio`). It handles DCMP connect, disconnect, open and
close like DfMgr but does not answer echo requests. On receive it accepts destination 0x8000,
0xA000, 0xA200 or its own node and returns 0x8009000C for anything else; it answers an unknown
protocol with DCMP 3/2. The SDfMgr instances are apparently connected by the CP board, not by the
PC.

### Client interface

Clients use the exports of `SceDeci4pDfMgrForDebugger`:

| Export | Role |
|---|---|
| `SceDeci4pDfMgrForDebugger_529979FB` | register a protocol |
| `SceDeci4pDfMgrForDebugger_1CC6ED4B` | unregister |
| `SceDeci4pDfMgrForDebugger_BADEF855` | request to send |
| `SceDeci4pDfMgrForDebugger_C3390112` | write header and payload bytes of the message being sent |
| `SceDeci4pDfMgrForDebugger_5F2C7E11` | read bytes of the message being received |
| `SceDeci4pDfMgrForDebugger_CACAB5F9`, `_6D26CC56` | get and set the packet size |
| `SceDeci4pDfMgrForDebugger_7EAE4FA2` | clear a receive overflow |
| `SceDeci4pDfMgrForDebugger_D0CCF840` | send a notification |

The manager calls each client's callback with one of five events:

| Event | Meaning |
|---|---|
| 1 | a message is arriving; the argument is its total size |
| 2 | the whole message has been read |
| 3 | the client may send: it writes the header and payload with `C3390112`, in one or more calls |
| 4 | send complete |
| 5 | status: a connection or open pseudo-packet (below) |

Some clients also handle an event 6, but DfMgr never raises it in 3.65.

## Registration

### Registration structures

DfMgr's register call takes a 0x38-byte structure:

| Offset | Type | Field |
|---|---|---|
| +0x00 | u32 | size, 0x38 (checked) |
| +0x04 | u32 | protocol |
| +0x08 | u32 | alias protocol, sent as DCMP 2/2 when flag 0x2 is set |
| +0x0C | u32 | version, reported in 2/1 |
| +0x10 | u32 | limit, reported in 2/1 |
| +0x14 | u16 | destination node for the protocol's packets |
| +0x16 | u16 | flags |
| +0x18 | char[32] | name |

SDfMgr's structure is 0x1C bytes: the same fields up to the flags, then a pointer to the name.

| Flag | Meaning |
|---|---|
| 0x1 | open at registration, but only if the unit is already connected; it does nothing at a later connect |
| 0x2 | an alias follows: the manager sends 2/2 after 2/1 |
| 0x100 | marks unit 0 by convention; not tested |
| 0x200 | bind to unit 1 (USB), if unit 1's transport-initialised flag is set; otherwise the entry goes to unit 0 |

A duplicate protocol returns 0x80080003, a full table 0x80080004.

The 2/1 announcement reports node 0xA100 whenever flag 0x200 is set, even when the entry was
bound to unit 0. Every Target Manager protocol registers once, in its module's `module_start`;
none registers again later. DfMgr starts its USB threads and returns, and the boot script loads
`SceDeci4pDrfp` next. A protocol that registers before those threads have set unit 1's
transport-initialised flag stays on unit 0 for the rest of the boot.

### Outcome of a registration

| Unit state | Flag 0x1 | Entry state, 2/1 status | Callback |
|---|---|---|---|
| connected | set | open at once, status 3 (7 with an alias) | none |
| connected | clear | registered, status 1 (5 with an alias) | connection state 1 |
| not connected | clear | registered | connection state 0 |
| not connected | set | registered | connection state 0, then open state 0 |

### DIP switches

| Switch | Effect |
|---|---|
| 0xC1 | required by `SceSDbgSdio` |
| 0xC2 | required by DfMgr, `SceDbgUsb` and every Target Manager protocol module; without it they return from `module_start` without staying resident |
| 0xC3 | clear: `SceDbgUsb` loads and the Target Manager protocols add flag 0x200 (USB). Set: no USB unit, and those protocols add 0x100 and use the CP route |

The modules that read 0xC3 are DRFP, DBGP, LOADP, PAMP, VCP, CTRLP, DTRACEP and `rdrfp`. The
modules that read only 0xC2 (CPUP, TMCP, TSMP, TTYP, userp) always use unit 0 unless they ask for
0x200 themselves. On a DevKit the CP board supplies DIP switches 0xC0–0xDF through Syscon; it
leaves 0xC3 clear unless a stored boot parameter sets it.

## Protocol registry

"Flags" lists the registration flags; "0x101 / 0x201" means 0x101 with DIP switch 0xC3 set and
0x201 with it clear.

| Protocol | Name | Module | Version | Limit | Flags | Document |
|---|---|---|---|---|---|---|
| 0x100 | DCMP | DfMgr, once per unit | 0x01000400 | 0x00020004 | 0x101 (unit 0), 0x201 (unit 1) | [DCMP](#dcmp) |
| 0x100 | DCMP | SDfMgr, per core | 0x01000400 | 0x00020004 | | [DCMP](#dcmp) |
| 0x2000 | TSMP | `SceDeci4pTsmp` | 0x02100000 | 0x00020005 | 0x1, destination 0x6000 | [TSMP](#tsmp-0x2000) |
| 0x2000 | | SDfMgr, per core | 0x01000000 | 0 | | |
| 0x3000 | CPUP | `SceDeci4pCpup` | 0x01000000 | 0x00010000 | 0x1 | [CPUP](#cpup-0x3000) |
| 0x4000 | DTRACEP_PMEP | `SceDeci4pDtracep` | | | 0x1, destination 0x6000 | [dtracep.md](dtracep.md) |
| 0x11100, alias 0x11000 | DRFP | `SceDeci4pDrfp` | 0x01000000 | 0x00020001 | 0x2 / 0x202 | [drfp.md](drfp.md) |
| 0x12000 | | not identified; announced on the USB unit | | | | |
| 0x20000 | DBGP | `SceDeci4pDbgp` | 0x01001601 | 0x01000300 | 0x101 / 0x201 | [dbgp.md](dbgp.md) |
| 0x24000 | LOADP | `SceDeci4pLoadp` | 0x01010000 | 0x00020000 | 0x101 / 0x201 | [loadp.md](loadp.md) |
| 0x28000 | PAMP | `SceDeci4pPamp` | 0x01020001 | 0x01010000 | 0x1 / 0x201 | |
| 0x29000–0x29003 | DTRACEP0–3 | `SceDeci4pDtracep` | 0x01000002 | 0x00020000 | 0x101 / 0x201 | [dtracep.md](dtracep.md) |
| 0x2B000 | VCP | `deci4p_vcp` | | | 0x200 with 0xC3 clear | [vcp.md](vcp.md) |
| 0x2C000 | CTRLP | `SceDeci4pCtrlp` | 0x01020000 | 0x00010000 | 0x101 / 0x201 | [ctrlp.md](ctrlp.md) |
| 0x2E000 | TMCP | `SceDeci4pTmcp` | 0 | 0 | 0 | [TMCP](#tmcp-0x2e000) |
| 0x80030000–0x80030007 | TTYP0–7 | `SceDeci4pTtyp` | 0x01000004 | 0x00020001 | 0x1 | [TTYP](#ttyp-ttyp0-7) |
| any | user sockets | `SceDeci4pUserp` | 0x01000000 | 0x00020001 | 0x201 | [libdeci4p sockets](#libdeci4p-sockets) |
| 0x90030080 + cpu, alias 0x80030090 + cpu | STTYP0–3 | `SceDeci4pSTtyp`, through SDfMgr | 0x01000000 | 0x00020001 | 0x3 | [STTYP and SCTTYP](#sttyp-and-scttyp) |
| 0x900300C0, alias 0x800300C0 | SCTTYP | `SceDeci4pSCTtyp`, through SDfMgr | 0x01000000 | 0x01000000 | 0x3 | [STTYP and SCTTYP](#sttyp-and-scttyp) |

The CP board registers protocols 0x3000 and 0x4000 itself.

## DCMP

DCMP (protocol 0x100) is the managers' control protocol. Its payload starts with a type and a
code:

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8 | type |
| +0x11 | u8 | code |
| +0x12 | u16 | 0 |
| +0x14 | | body |

The smallest message is 0x14 bytes. Messages are written "type/code": 0/4 is type 0, code 4. As a
little-endian word +0x10 reads type | code << 8, so 0x0102 is 2/1.

### Host to Vita

DfMgr handles the same set on both units:

| Message | Size | Action | Reply |
|---|---|---|---|
| 0/0, 0/2 connect | exactly 0x14 | sets the unit's host-connected flag unless it is already set, replays 2/1 (and 2/2 where needed) for every entry on the unit, and sends connection state 1 to every client; on USB prints "[DECI] PS Vita DevKit (target) USB: connected" | the replay only |
| 0/1, 0/3 disconnect | exactly 0x14 | clears the host-connected flag and sends connection state 0 to every client; entries keep their open bit | none |
| 0/4 open | exactly 0x18, u32 protocol at +0x14 | the first registered entry with that protocol, on either unit, is opened; its client gets open state 1. An unknown protocol is ignored | none |
| 0/5 close | exactly 0x18, u32 protocol at +0x14 | the entry is closed; its client gets open state 0 | none |
| 0/6 | any | body drained | none |
| 1/0 echo | at most 0x38 | | 1/1 |
| 2/3, 2/4, 2/5, 2/6 | | ignored and not drained | none |
| any other | | logged ("0x%02x:0x%02x" for type 3 and up) and drained | none |

A type 0 message with the wrong size is ignored. An open sent on one unit opens an entry bound to
the other, but the entry's packets still leave through its own unit.

The 1/1 echo reply has the request's size and goes to the request's source node:

| Offset | Value |
|---|---|
| +0x10 | 1 |
| +0x11 | 1 |
| +0x12 | the request's code |
| +0x14 | u16 copied from the request |
| +0x16 | the request's u16 at +0x16, plus 1 |
| +0x18 | up to 0x20 bytes copied from the request |

### Vita to host

#### 2/1, registration status

0x28 bytes, to node 0x4000.

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8, u8 | 2, 1 |
| +0x14 | u32 | protocol |
| +0x18 | u32 | version |
| +0x1C | u32 | limit |
| +0x20 | u16 | the announcing manager's node (0xA000, 0xA100 or 0xA20n), not the entry's destination |
| +0x22 | u16 | 0 |
| +0x24 | u8 | status: bit 0 registered, bit 1 open, bit 2 an alias follows; 0 means unregistered |
| +0x25 | 3 bytes | 0 |

2/1 is sent at registration, at unregistration and for every entry at each connect.

#### 2/2, alias

0x1C bytes, to 0x4000, sent right after 2/1: +0x14 u32 protocol, +0x18 u32 alias.

#### 2/3, receiver ready

+0x14 u32 protocol. Sent after a receive overflow has been cleared (see
[Flow control](#flow-control)).

#### 2/4, status to the CP

0x18 bytes, to node 0x6000. Because its destination is the CP, it passes the delivery gate even
before the link is up.

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8, u8 | 2, 4 |
| +0x14 | u8 | subject |
| +0x15 | u8 | state |
| +0x16 | u8 | argument, for subjects 0x80 and 0x81 with state 3 |
| +0x17 | u8 | argument, for subject 0 with state 2 |

| Subject/state | Sent when |
|---|---|
| 0x0F/1 | "DECI manager ready": DfMgr has started with its transports up, the USB unit has linked up (unit 1), or an SDfMgr instance is ready |
| 0x0E/1 | resume, system event 0x100000 |
| 0x01/1 | resume, system event 0x400000 |
| 0x8E/0, 0x8F/0 | suspend, system event 0x401: 0x8E when its argument is 0, else 0x8F. DfMgr sends it on unit 0, and on unit 1 too when 0xC3 is clear; each SDfMgr instance sends 0x8E |
| 0x80/0, 0x81/0 | system event 0x200 (0x81 when its argument is 0) |
| 0x80/3, 0x81/3, argument 1 | system event 0x100 refused because of a busy process |
| 0x00/2, argument = counter | SDfMgr, with a counter that starts at 0x0B |

#### Other messages

- **2/7** is SDfMgr's crash-dump notice.
- **2/8 to 2/0x13** are DfMgr notifications, one of them sent through
  `SceDeci4pDfMgrForDebugger_D0CCF840`.
- **3/2, no such protocol**, and **3/3, receiver overflow**, go to the offending packet's source.
  The size is 0x14 + min(size of the offending packet, 0x10FEC); +0x10 = 3, +0x11 = the code,
  and +0x14 holds the offending packet, header and body. A new error message waits until the
  previous one has gone out.

### Delivery gate

DCMP messages wait in a ring of 48. A queued message is written only if its destination is 0x6000
or the unit has both the transport-initialised (0x1) and link-up (0x2) flags. On USB, messages
queued before the link is up are consumed without being sent; the 2/1s among them are replayed
at the next connect.

### Connection and entry states

| Object | State | Flags | Reached by |
|---|---|---|---|
| unit | link | 0x1, 0x2 | initialisation (SDIO); USB configuration |
| unit | connected | 0x1, 0x2, 0x4 | DCMP 0/0 or 0/2 |
| unit | link again | 0x1, 0x2 | DCMP 0/1 or 0/3 |
| entry | registered | 0x1 | registration |
| entry | open | 0x2 | DCMP 0/4, or flag 0x1 at registration on a connected unit |
| entry | registered again | 0x1 | DCMP 0/5 |
| entry | free | | unregistration, announced as 2/1 status 0 |

The status pseudo-packets handed to clients as event 5:

| Notice | Size | Layout |
|---|---|---|
| connection | 0x18 | header source and destination 0x8000, protocol 0x100; +0x10 = 2, +0x11 = 0, +0x14 u8 state (0 or 1) |
| open | 0x28 | +0x10 = 2, +0x11 = 1, +0x14 protocol, +0x18 version, +0x1C limit, +0x20 u16 node, +0x24 u8 state (0 or 1) |

### Send gating

The request-to-send and write calls always allow protocols 0x100, 0x2000, 0x3000 and 0x4000 (the
test is (protocol & ~0x1000) == 0x2000, plus 0x100 and 0x4000). Any other protocol needs unit
flags 0x1, 0x2 and 0x4 and an open entry, otherwise the call returns **0x8008000A**. Request to
send also returns 0x80080007 when the entry is already queued and 0x8008000B when the 64-slot
send ring is full.

## Data on a protocol

**Receive.** For each packet DfMgr reads the header, checks version and size, and looks up the
first registered entry with that protocol, without checking source or destination. An unknown
protocol is answered with 3/2. Otherwise the client gets event 1 with the size and reads with
`5F2C7E11`; the first read of a new message returns the 16-byte header followed by as many body
bytes as asked for. Event 2 follows once the whole message has been read.

**Send.** The client calls `BADEF855`; the unit's send handler raises event 3; the client writes
the header and payload with `C3390112`, in one or more calls, and the unit tracks the bytes still
owed; event 4 ends the message. Error 0x80080008 means there was nothing to send. Each unit sends
one message at a time.

**Sizes.** A packet is at most 0x11000 bytes including the header, a libdeci4p payload at most
0x10800 bytes.

### Flow control

The only flow control is overflow handling:

1. A client's callback returns 0x8008000B when it cannot hold a message.
2. DfMgr marks the entry, sends 3/3 with the offending packet and discards the rest of it.
3. On its next read the client calls `7EAE4FA2`.
4. DfMgr sends 2/3 {protocol} and clears the mark.

A host should treat 3/3 as "message dropped" and 2/3 as "receiver ready again". Clients such as
CTRLP and LOADP accept one request at a time, so a host must wait for each reply before it sends
the next request.

## Bringing a link up

What a host acting as Target Manager sends:

1. **Wait for the Vita's first packet.** On USB this is 2/4 {0x0F, 1} to node 0x6000, sent when
   the PC has configured the device (see [transports.md](transports.md)).
2. **Send DCMP 0/0**, exactly 0x14 bytes. The Vita replays 2/1, and 2/2 where needed, for every
   entry on the unit, which is the host's protocol list, and sends connection state 1 to every
   client.
3. **Send DCMP 0/4** for every protocol whose 2/1 status lacks bit 1, exactly 0x18 bytes with the
   protocol at +0x14. Nothing comes back.
4. **After any 0/1 or transport loss, send 0/0 and every 0/4 again.** DfMgr keeps the entries
   open, but the clients have set their "not open" state, which only open state 1 clears.

A DCMP 1/0 echo is answered by the Vita itself. No keepalive is needed.

### Suspend, resume and power-off

A suspend or power-off waits until the link answers each 0x8E or 0x8F status by disconnecting the
unit. On the direct USB link the host sends 0/1 for 0x8E and 0/3 for 0x8F. Over the CP, the PC
sends the CP-only message 0/6 with +0x14 u8 kind (1 for 0x8E, 3 for 0x8F) and +0x15 u8 SDIO unit
(0 for SDfMgr's controller at 0xE5800000, 1 for DfMgr's at 0xE5810000), and the CP turns it into
0/1 or 0/3 for the Vita. Each SDfMgr instance sends its own 0x8E and spins until its connection is
closed, so each needs its answer.

Measured on a DevKit: with every status answered, the Vita reaches standby about 3.2 s after the
request and resumes in 0.4 s, and a clean power-off completes in about 3.5 s. Unanswered, the
Vita never reaches standby, the application stops, and a later power-off times out; only a forced
power-off works. Until the statuses are answered, DfMgr's handler for system event 0x402 fails
with 0x80010010.

After a resume DfMgr waits for every unit it has to reconnect, and sends no 2/1 to a host that
merely opens a new session. A host reconnects by sending 0/0 when it sees the resume status
0x0E/1; DfMgr then replays its 2/1s.

## libdeci4p sockets

`SceDeci4pUserp` implements `sceKernelDeci4pOpen` and the other libdeci4p calls. It registers
the application's protocol with flags 0x201, version 0x01000000 and limit 0x00020001, so a
socket uses USB when the USB unit exists and SDIO otherwise; its 2/1 always reports node 0xA100.
There are 16 sockets.

The socket state follows the manager's events:

| Event | State change |
|---|---|
| connection 0 | sets NOCONNECT and NOPROTOCOL (0x60000000) and raises event flags 0x30 |
| connection 1 | clears NOCONNECT only |
| open 0 | sets NOPROTOCOL |
| open 1 | clears NOPROTOCOL |
| whole message buffered | sets DATA_READY \| pending payload bytes (0x10000000 \| n); a read that leaves data behind sets it again |

Each change is passed to the application through `ksceKernelNotifyCallback` if it has registered
a callback. The state starts at 0: userp clears it after registration returns, which discards the
event-5 notices of the registration itself. A socket opened before the host connects therefore
shows neither NOCONNECT nor NOPROTOCOL, its reads block, and its writes fail with NO_CONNECT until
the host sends 0/4. NOPROTOCOL appears only after an explicit 0/5 or 0/1.

| Call | Condition | Result |
|---|---|---|
| read | reserved argument non-zero | 0x80080808 |
| read | bad socket | 0x80080802 |
| read | NOCONNECT | 0x8008080A |
| read | NOPROTOCOL | 0x8008080B |
| read | nothing buffered | blocks on event flags 0x35; 0x10 gives 0x8008080A, 0x20 gives 0x8008080B |
| read | buffer smaller than the payload | 0x8008080C |
| read | bad user address | 0x80080804 |
| read | otherwise | the payload size; one message per read |
| write | size above 0x10800 | 0x80080805 |
| write | NOCONNECT, or the send gate returns 0x8008000A | 0x8008080A |
| write | NOPROTOCOL | 0x8008080B |
| write | any other send error | 0x80080800 |
| write | otherwise | waits for send complete |
| open | all 16 sockets in use, or the manager's table is full | 0x80080809 |
| open | protocol already registered | 0x80080801 |
| open | any other registration error | 0x80080800 |

## System protocols

### TSMP (0x2000)

TSMP synchronises settings and the event log between the Vita and the CP. The Vita sends only to
the CP (destination 0x6000); the copies of TSMP packets the PC sees come from the CP. TSMP is
exempt from send gating, so the host has nothing to do for it.

Short messages are 0x20 bytes: +0x10 u8 type, +0x11 u8 code, +0x14 0, +0x18 0, +0x1C u32
argument. The CP parses {type, code, u16, argument 1, argument 2, body}; it handles type 6 with
codes 0, 1, 5, 6, 8, 9 and 0xA–0xD. The sync thread reads the registry through
`SceRegMgrForDebugger` (NIDs 8E798E47, B9A0BB77, C588D3E7, D668ABD2, 8AE5757E, 46AC0CCB), fills
the buffer "SceDeci4pTsmpUifileBuf" with records such as {size, 10, "NPXS19999", size}, and prints
"[DECI] Setting/EventLog synchronization failed" on error. Its first wait for the communication
thread times out after 500 ms, later ones never. The 0x0C06 packets are 0x54 or 0x6C bytes and
carry records keyed by title ID ("NPXS19999", "main", "NPXS10062").

### CPUP (0x3000)

CPUP is a Vita–CP service channel. It is exempt from gating and opens at registration. The module
exports `SceDeci4pCpupForDriver` (13 functions), which no 3.65 module imports. The CP registers
0x3000 itself and parses its messages as {u8 type below 0x16, u32, u32, body}. A host needs to do
nothing for it.

### TMCP (0x2E000)

TMCP is the Vita side of `sceKernelDeci4pCreateHostProcess` and
`sceKernelDeci4pCreateHostProcessAndWait`, which start a process on the PC. It installs its
request handler with `SceSysrootForDriver_1834D482` and cleans up at process exit. It registers
with flags 0 and is not exempt from gating, so nothing flows until the host sends 0/0 and 0/4
{0x2E000}.

Request 0x10, Vita to host, at most 0xC24 bytes:

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8 | 0x10 |
| +0x11 | u8 | 0 |
| +0x12 | u16 | sequence, 1 to 0x7FFE |
| +0x14 | u32 | flags from the caller's parameter structure |
| +0x18 | | three records {u32 length including the NUL, bytes, zero padding to 4}: path name, command line, working directory; a missing string is sent as "" |

Reply 0x11, host to Vita:

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8 | 0x11 |
| +0x12 | u16 | sequence, which must match |
| +0x14 | u32 | status |
| +0x18 | u32 | host error code |
| +0x1C | u32 | host process id |

| Status | Result of the call |
|---|---|
| 0 | success; the host process id is returned |
| 7 | 0x8008080D |
| 0x2E001 | 0x8008080F, host process creation disabled |
| 0x2E002 | 0x80080810, host process creation failed; the host error code is returned |
| other | 0x80080800 |

Exit notice 0x81, host to Vita: +0x14 u32 host process id, +0x18 u32 error (non-zero gives result
0x80080800 and exit code −1), +0x1C u32 exit code. It is delivered through the caller's exit
information and callback, or to a waiting AndWait call.

On the Vita side the call fails with 0x8008080A when the protocol is not open, 0x80080811 when all
32 slots are in use, and 0x8008080E when the protocol is closed while waiting. A host need not
open TMCP; if it does, it must answer every 0x10 request, because the caller waits with no
timeout.

### PAMP (0x28000) and DTRACEP_PMEP (0x4000)

`SceDeci4pPamp` registers 0x28000 with flags 0x1, plus 0x200 when 0xC3 is clear.
`SceDeci4pDtracep` registers protocol 0x4000, DTRACEP_PMEP, with destination 0x6000 and flags 0x1;
0x4000 is exempt from send gating. Neither is described further here.

## TTY consoles

### TTYP (TTYP0-7)

`SceDeci4pTtyp` registers eight console ports, 0x80030000 + n, on DfMgr unit 0. Packet layout:

| Offset | Type | Field |
|---|---|---|
| +0x10 | u16 | origin: 0x1000 for a process or user thread, 0x8000 for the kernel |
| +0x12 | u8 | kind: 0 output, 1 input acknowledgement, 2 process exit |
| +0x14 | u32 | process id (probably) |
| +0x18 | u32 | thread id (probably) |
| +0x1C | u32 | 0 |
| +0x20 | u64 | timestamp from `ScePamgrForDriver_FE9BFD27`, or 0 |
| +0x28 | u32 | data length |
| +0x2C | bytes | data |

**Output.** `ScePmMgrForDriver_2AC815A2` returns the console mode: 0 sends kernel console output
over DECI, 1 prints to the UART. While a port is not open or is stopped, its characters go to the
kernel debug putchar (`SceDebugForKernel_3A21194E`) instead and are not lost. Data goes out in
packets of at most 0x1000 bytes through three transmit buffers. After a send, 0x8008000A
marks the port stopped and any other error marks it closed.

**Status.** Connection 0 stops the port and flushes its queue, connection 1 restarts it; open 0
closes and flushes, open 1 opens. A port starts open, but the notices of its own registration
close it again, so the host has to send 0/0 and then 0/4 for every TTYP port it wants.

**Input.** The port reads the 0x2C-byte header and then the data, eight bytes at a time, into a
0x400-byte ring; the header fields are not checked. Unless the port is raw, 0x03 sets the break
flag (when enabled), 0x13 (XOFF) stops output and 0x11 (XON) restarts it. When the message is in,
the port answers with kind 1, echoing +0x10, +0x14, +0x18 and +0x1C, with length 0. The Vita
expects no acknowledgement of its output.

**Process exit.** When a process exits or is killed, TTYP sends kind 2 on TTYP0 with +0x14 = the
process id and length 0.

### STTYP and SCTTYP

Both register through SDfMgr with flags 0x3, so they open as soon as their SDfMgr instance is
connected.

- **STTYP0-3** are per-core kernel consoles, protocol 0x90030080 + cpu. Output is buffered up to
  0xFF bytes and '\n' becomes "\r\n".
- **SCTTYP**, protocol 0x900300C0, has a fixed source node 0xA202 and takes the `SceUart6`
  interrupt; it probably relays UART 6.

Their packets use the TTYP layout with +0x10 = 0x8000, +0x12 = 0, a timestamp from
`SceSysrootForDriver_273EAE53` at +0x20, the length at +0x28 and the data at +0x2C. Input is
read as a 16-byte header and discarded.

## Protocol documents

| Document | Protocol |
|---|---|
| [drfp.md](drfp.md) | DRFP (0x11100): the `host0:` remote file system |
| [ctrlp.md](ctrlp.md) | CTRLP (0x2C000): pad and touch record, playback and injection |
| [loadp.md](loadp.md) | LOADP (0x24000): starting and stopping processes and modules |
| [dtracep.md](dtracep.md) | DTRACEP (0x29000–0x29003): DTrace |
| [dbgp.md](dbgp.md) | DBGP (0x20000): debugger sessions and core dumps |
| [vcp.md](vcp.md) | VCP (0x2B000): framebuffer capture |
| [transports.md](transports.md) | how DECI4p travels over USB and over the debug SDIO controllers |
| [USB](../usb.md) | the USB device controller hardware under `SceDbgUsb` |
| [CP relay](../devkit/cp-relay.md) | the DevKit CP board's relay, `dfcpm`, and the protocols it serves itself |
