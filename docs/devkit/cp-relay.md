# CP relay

`dfcpm` is the daemon on the DevKit's [CP board](cp-board.md) that connects the PC to the Vita.
It reads DECI4p packets from the CP's USB device and from the Vita's debug SDIO ports, forwards
them, and serves a few protocols of its own: the CP's console, settings, firmware update, sensors
and the Vita's power. This page describes it as a PC acting as Target Manager sees it, for the CP
firmware of DevKit 3.65 (userland 1.3.0.1). The packet header, the node numbers and DCMP are in
[DECI4p](../deci4p/README.md); the SDIO and USB transports in
[DECI4p transports](../deci4p/transports.md).

## Summary

- **One bulk pair carries everything.** The PC talks to the CP's USB device 054C:0432; the
  protocol number, port byte included, selects the Vita port. `dfcpm` rewrites no header field in
  either direction.
- **The destination node routes.** A packet from the PC goes to the Vita when its destination is
  above 0x6000, a packet from the Vita goes to the PC when its destination is below 0x6000. The
  CP's own replies go to destination 0.
- **The CP serves some protocols itself**, whatever the destination: parts of DCMP (0x100), 0x2000,
  0x3000, 0x4000, 0x10002000, the second manager 0x10000100, its console 0x80030081 and the event
  log 0x800011xx.
- **Nothing needs an answer.** There is no handshake, keepalive or timer. The PC sends DCMP 0/0
  and 0/4 to bring Vita protocols up, and answers the Vita's suspend statuses with 0/6.

## Transports

`/sbin/init` runs `dfcpm --shell -h usb -t sdio -k /dev/ttyS1` in a loop. `-h` names the PC side,
`-t` the Vita side and `-k` the console UART; a side is `usb`, `sdio[:suffix]`, `uart[:device]` or
`tcp[:host[/port]]` (by default the local host, port 8542 for the PC side and 8541 for the Vita
side). With a TCP Vita side the power state machine is disabled.

- **USB.** A thread reads the node list of `/dev/sce_usb` and opens `/dev/sce_usb_h00`
  ([the gadget](cp-board.md#the-gadget)), falling back to `/dev/sce_deci` when `/dev/sce_usb`
  cannot be opened. The PC is connection 0x80000000; every PC-side connection id is negative.
  `dfcpm` reads a 16-byte header, then the rest of the packet, and writes one packet per `write`.
- **SDIO.** Every 10 ms `dfcpm` tries to open `sce_sdio_t00`–`t03` (unit 0) and `sce_sdio_t1`
  (unit 1) ([debug SDIO](cp-board.md#debug-sdio)) and moves one message per `read` or `write`.
  When a node opens, the CP registers protocols 0x100 and 0x101 (unit 0) or 0x102 (unit 1) for it,
  with node 0xA000. Up to 16 connections each hold up to 256 protocol registrations.

## Packets from the PC

### Validation

`dfcpm` reads the header and then size − 0x10 more bytes, at most 0x10FF0. It does not check the
version byte, and nothing guards against a size below 0x10, after which the stream is lost. Read
errors are ignored and never close the connection. The dispatcher drops a packet shorter than
0x10 bytes, shorter than its size field, or larger than 0x11000 bytes.

A PC therefore sends packets of 0x10 to 0x11000 bytes, with version byte 0x40: the gadget's `poll`
waits for a whole packet only when the queued bytes start with a valid header.

### Dispatch

`dfcpm` looks up a local handler by protocol & ~0xFF and calls it with the port (the low byte of
the protocol) and the low byte of +0x0C. It never checks the source or destination node: a packet
on a protocol the CP owns is handled by the CP wherever it is addressed.

| Key | Service |
|---|---|
| 0x100 | DCMP ([below](#dcmp-at-the-cp)) |
| 0x10000100 | second manager instance |
| 0x2000 | settings, registry, power, clock and event log relay |
| 0x3000 | CP firmware, power lock, RTC, serial number |
| 0x4000 | sensors, ADC, battery |
| 0x10002000 | settings ("cp:" keys) |
| 0x80030000 | TTY: 0x80030000–0x800300FF, of which port 0x81 is the CP console |
| 0x80001100 | event log: 0x800011xx |

A code the service does not know, or a handler that declines, sends the packet to the forwarder.
A packet too short for its handler (for example a 0x2000, 0x3000, 0x4000 or 0x10002000 payload
shorter than 0xC bytes) is dropped.

### Forwarding

| From | Rule |
|---|---|
| the PC | sent to every Vita connection (at most five) that registered exactly this protocol, port byte included, and only if the destination is above 0x6000. If a connection's queue is full, the CP sends the PC a DCMP 3/3 to the packet's source node, with payload {0x0303, the whole packet}. With no registration, or a destination of 0x6000 or below, the packet is dropped silently |
| the Vita | sent to the PC if the destination is below 0x6000, retrying up to 100 times 10 ms while the PC's queue is full, then dropped |

Packets pass byte for byte. Packets the CP builds carry source 0x6000 and +0x0C = 0 (1 for TTY and
event log packets) and go to destination 0, which the CP uses to mean "the host"; only its 2/1
registrations and echo replies go to 0x4000. A PC must accept any destination below 0x6000.

A packet for a Vita port:

| Offset | Value |
|---|---|
| +0x00 | size \| 0x40 << 24, size from 0x10 to 0x11000 |
| +0x04 | source 0x4000; the CP uses it only as the destination of a 3/3 |
| +0x06 | destination above 0x6000, normally the node from the Vita's 2/1 (0xA000, 0xA20n) |
| +0x08 | the exact protocol from the Vita's 2/1 |
| +0x0C | 0 |

PC traffic for the Vita on 0x100, 0x2000, 0x3000 or 0x4000 with a code the CP knows is consumed
by the CP and never reaches the Vita.

## DCMP at the CP

The CP handles DCMP messages from both sides. Payload offsets are from the packet start.

| Message | Minimum payload after the type word | CP action |
|---|---|---|
| 0/0, 0/2 | | forwarded |
| 0/1, 0/3 | | from the PC: consumed between a 0/6 and the Vita's next 0x8E or 0x8F status with state 0, otherwise forwarded |
| 0/4 | 4 | +0x14 protocol. 0x80030081 turns the CP console on, 0x80001101 the event log; both consumed. Others forwarded |
| 0/5 | 4 | as 0/4, turning them off |
| 0/6 | 4 | PC only. +0x14 u8 kind (1 or 3), +0x15 u8 unit (0 for the connections holding 0x101, 1 for 0x102). The CP sends 0/kind to those connections and consumes the message |
| 1/0 | 0x24 | echo, answered by the CP whatever the destination: source 0x6000, destination 0x4000, the request's length, payload {0x0101, the request's second word, the rest of the request} |
| 1/1 | 0x24 | forwarded |
| 2/1 | 0x14 | registration (below), then forwarded. A 2/1 for 0x80030081 is consumed |
| 2/2 | 8 | forwarded |
| 2/4 | 4 | status ([below](#status-messages)) |
| 3/c, c below 5 | | first passed to the error handler of the CP service that owns the embedded packet's protocol, then forwarded |

The 0/6 message and the suspend handshake it belongs to are described in
[DECI4p](../deci4p/README.md#suspend-resume-and-power-off).

**Registrations.** A 2/1 from the Vita with bit 0 of its status clear removes the entry; with bit 0
set the CP stores {version, limit, node} for that connection. A registration of 0x2000 makes the
CP push its settings to the Vita as 0x2000 6/4 and 6/3. The 2/1 then goes to the PC with the
Vita's own header; while no PC is connected it is dropped, and `dfcpm` never replays it. The CP's
own registration of its console is {0x80030081, version 0x01000004, limit 0x00020000, node 0x6000,
status 1}. A PC should not register 0x2000: the CP would push 6/4 and 6/3 at it.

### Status messages

The Vita's DCMP 2/4 statuses ([DECI4p](../deci4p/README.md#24-status-to-the-cp)) are addressed to
the CP. With key = subject << 8 | state:

| Key | CP action |
|---|---|
| 0x0F01, 0x0E01 | ready count + 1, at most 5 |
| 0x8E01, 0x8F01 | ready count − 1 |
| 0x8E00, 0x8F00 | ends the 0/1 and 0/3 filter; the fourth byte is replaced by the SDIO unit number |
| 0x8000, 0x8100 | stores the Vita's announced power mode: 0x81 marks the next power-sense drop as a suspend, 0x80 as a shutdown |
| 0x0001, 0x0101 | with no PC connected: sends 0/1 to that connection. 0x0001 with a PC connected: sends 0x2000 4/4 to the connection that registered 0x2000 |
| any other | no action |

In every case the CP consumes the Vita's packet and sends the PC a new one: source 0x6000,
destination 0, protocol 0x100, payload {0x0402, subject | state << 8 | byte 2 << 16 | byte 3 <<
24}. The suspend statuses therefore reach the PC as 0x8E or 0x8F with the SDIO unit in the fourth
byte, which is what the PC's 0/6 names.

The CP also sends statuses of its own to the PC, from source 0x6000 to destination 0; the value
is the word at +0x14:

| Status | Meaning |
|---|---|
| 2/4 0x80 | the CP is about to power off, reset or force off a Vita that is on |
| 2/4 0 | the Vita came on from off |
| 2/4 1 | the Vita came on from standby |
| 2/4 0x180 | the Vita is off |
| 2/4 0x181 | the Vita is in standby |
| 2/4 0x300, 0x301 | power-on or resume timed out |
| 2/3, no body | a blocked SDIO write has finished; probably "target queue writable again" |

With 0x180 and 0x181 the CP also removes the PC's 0x10000100 entry, and with 0, 1, 0x180 and 0x181
it sends its console 2/1 (and the event log's) again.

**The second manager, 0x10000100.** The CP keeps a second manager instance for paired
second-node connections (connection id | 0x10000000). It consumes 2/1, answers a 2/4 0x0F01 with
0/0 and swallows 1/1 and 4/3. Power requests that ask the Vita to act send {0x0204, code} on it to
node 0xA300 ([below](#power-requests-0x2000-40-and-42)). No Vita module of 3.65 registers it, and
it is not part of the SDIO path.

## Connections

**PC connects** (`/dev/sce_usb_h00` opens):

1. The PC count goes up.
2. The CP sends DCMP 0/0 (0x14 bytes, destination 0x8000) to up to five Vita connections that
   hold 0x100.
3. It sends the PC the 2/1 for its console, 0x80030081, and one for 0x80001101 when
   `/log_via_nttyp` is set.

**PC disconnects** (the data node goes away on a gadget disable or suspend): the CP sends 0/1 to
the same connections, frees the connection and its queued packets, and turns the PC LED off. When
the node returns, the connection is recreated with the same id and the steps above repeat; the
Vita sees 0/1 and then 0/0 and replays every 2/1 and 2/2.

**Vita connects** (an SDIO node opens): the CP registers 0x100 and 0x101 or 0x102 for it, but
sends no 0/0, even with a PC connected. A Vita that starts after the PC is therefore not connected
until the PC sends 0/0 itself.

**What a PC does:**

1. Open the USB device. The CP's 2/1 for 0x80030081 arrives first; the PC sends nothing first.
2. On every Vita 2/4 with subject 0x0F and state 1, or on the first Vita 2/1, send DCMP 0/0 to
   0xA000.
3. Collect the 2/1 and 2/2 replays and send 0/4 for each protocol it wants.
4. Send data with the header above.
5. Answer each 0x8E or 0x8F status with state 0 with 0/6 {kind, unit}.

The CP console stays on across reconnects; only 0/5 turns it off.

## Flow control and time-outs

There is no idle time-out, keepalive or echo requirement; `dfcpm`'s only clocks serve the CP update
window, the clock service, event log time stamps and its board monitor. A failed `write` drops that
one packet. The PC's queue counts as full above 0x4268000 bytes and drains below 0x41BE000; only
forwarded packets can be dropped, while packets the CP builds always queue, so a PC that stops
reading makes `dfcpm` grow rather than disconnect.

## CP services

All services reply from 0x6000 to destination 0 when the requester is the PC. No service waits for
a reply from the PC.

### 0x3000: firmware, power lock, clock

The Vita registers 0x3000 as CPUP ([DECI4p](../deci4p/README.md#cpup-0x3000)). Requests carry +0x10
u8 code (below 0x16, three bytes ignored), +0x14 u32 id0, +0x18 u32 id1 and the arguments from
+0x1C; a reply is {u32 code + 1, id0, id1, status, data}.

| Code | Request | Reply |
|---|---|---|
| 0 | CP firmware version | 1: status 0 and the version, or 0x3003 |
| 2 | begin an update {size, flags} | 3 |
| 4 | update chunk {offset, length, data}; the last chunk writes `/tmp/cpupdate.bin` | 5: 0, 0x3002 overflow, 2 bad session, 0x3001 bad state |
| 6 | cancel the update | 7 |
| 8 | verify the package with `/confidential/cpupdate_key.pub` | 9 |
| 0xA | update state | 0xB |
| 0xC | install; also sets switches 0x80 and 0x9F in the stored DIP switch block | 0xD |
| 0xE | power lock, from the Vita only: data word 0 = 0 locks, 1 unlocks; ignored from the PC | |
| 0x10 | refused for the PC | 0x11, status 5 |
| 0x12 | set the RTC (bit 0 writes the board microcontroller's register 0x19); refused for the PC | 0x13, status 5 |
| 0x14 | CP serial number, for the Vita only | |

An update session must finish within 30 s.

### 0x4000: sensors

The same request layout, codes below 0x14. Each even code 0–0x12 is answered with code + 1 to
destination 0. Code 0 returns a list of eight named entries (0x4001 or 0x4002 on error) and code 4
id and value pairs. The service reads the board's ADC and thermal sensors and writes battery values
into the I2C register map of [the CP board](cp-board.md#i2c).

### 0x2000: settings, registry and power

The Vita's side of 0x2000 is TSMP ([DECI4p](../deci4p/README.md#tsmp-0x2000)). Payload: +0x10 u8
type, u8 code, u8 more-flag, u8 0; +0x14 u32 A; +0x18 u32 B; data from +0x1C. Types are below 8,
codes below 14.

| Request | Handling |
|---|---|
| 3/2, 3/6 | answered with 3/3 and 3/7 |
| 4/0 | power state, answered with 4/1 ([below](#power-requests-0x2000-40-and-42)) |
| 4/2 | power request, answered with 4/3 |
| 4/4 | relayed to the Vita as 4/4 if it registered 0x2000; otherwise 4/5 with 0x2008, 0x2009 or 0x2010 |
| 4/5 | from the Vita: relayed to the PC |
| 5/0, 5/2 | settings read; the named DIP switches read back as `bootparam:<name>` |
| 5/4 | settings write, answered with 5/5 |
| 5/6 | answered with 5/7 |
| 5/7 | relayed to the other side |
| 6/1 | answered with 6/3 to the Vita |
| 6/5, 6/6 | accepted from the Vita only |
| 6/8 | save control, from either side: data word 0 = 0 holds settings saves, non-zero saves and flushes. Relayed to the other side, destination 0, as {0x0806, A, 0, value} |
| 6/0xC | event log records, from the Vita only. Each record starts with a u32 size of at least 0x40; the CP stamps +0x20 with the time in seconds, +0x24 with 0 and +0x28 with a u64 time in µs, and relays {0x0C06, the source connection id, the request's word +4, the request's word +0x10, records} to the PC |
| 7/0 | answered with 7/1 {0, the CP time in seconds} |
| 7/4 | answered with 7/5 |

**Settings writes** carry typed entries. Type 1 `/bootparam` with a 0x20-byte value replaces the
whole DIP switch block; type 4 with one of the five switch names and a value of 0 or 1 changes one
switch; type 3 `/usbdirect` sets the USB direct setting. Each is applied, pushed to the Vita and
stored ([the DIP switch block](cp-board.md#the-dip-switch-block)).

### 0x10002000

The same layout as 0x2000, types below 7 and codes below 10. 5/4 writes settings, 6/2 is logged
and consumed, and everything else is forwarded.

### Event log, 0x800011xx

The CP consumes every well-formed 0x800011xx packet from the PC. Its own event packets use the TTY
layout below with protocol 0x80001100 + n. Opening 0x80001101 with 0/4 enables them; with
`/log_via_nttyp` set, the CP then flushes its event ring as 0x80001101 packets.

### CP console, 0x80030081

| Offset | Field |
|---|---|
| +0x00 | size \| 0x40 << 24, size = 0x2C + length |
| +0x04 | source 0x6000, destination 0 |
| +0x08 | 0x80030081 |
| +0x0C | 1 |
| +0x10 | u16, 0 |
| +0x12 | flags: 0x80 marks a dmesg request or its end; the CP writes it as a u32, so +0x13 to +0x15 are 0 |
| +0x14, +0x18, +0x20, +0x24 | 0 |
| +0x1C | not written by the CP's output path: stale bytes |
| +0x28 | data length |
| +0x2C | text, no terminator |

**Output.** The CP's log lines, prefixed "[CP]", go into a ring of 1024 chunks and are sent to the
PC while the console is on: from boot until the PC sends 0/5.

**Input.** A packet with less than 0x18 bytes of payload, or with a length beyond it, is dropped.
On port 0x81 with flag 0x80 the CP replays its ring to the requester and ends with
"[End of dmesg]\n" (flag 0x80, length 0x10 including the NUL). Other input on port 0x81 is
discarded in this build. Packets on the Vita's TTY ports, 0x80030000–0x800300FF other than 0x81,
are forwarded.

## Power requests (0x2000 4/0 and 4/2)

A PC asks the CP to power the Vita on, off or through reset with 0x2000 4/2, and asks for its state
with 4/0. The PC needs no DCMP connect and no registration: the CP's handler catches the packets.
The hardware actions and the state machine behind them are in
[the CP board](cp-board.md#power-control).

| Offset | 4/2 request (0x20 bytes) | 4/0 request (0x1C bytes) |
|---|---|---|
| +0x00 | 0x40000020 | 0x4000001C |
| +0x04 | source 0x4000, destination 0x6000 | the same |
| +0x08 | 0x2000 | 0x2000 |
| +0x0C | 0 | 0 |
| +0x10 | 0x0204 (type 4, code 2) | 0x0004 |
| +0x14 | A | A |
| +0x18 | B | B |
| +0x1C | u32 code | |

A 4/2 with less than four data bytes is dropped. Nothing else is checked: not the nodes, the
more-flag or data after the code. A and B come back unchanged, so a PC uses a distinct A for each
request.

| Reply | Layout |
|---|---|
| 4/1, 0x24 bytes | {0x00000104, A, B, 0, value}: 1 while the board microcontroller blocks Syscon commands, otherwise 0x100 on, 0 off, 0x200 standby, 0x2009 unknown |
| 4/3, 0x20 bytes | {0x00000304, A, B, status}, sent once the request's work is done |

| 4/3 status | Meaning |
|---|---|
| 0 | accepted, also when the state machine ignores the event |
| 4 | no connection has registered 0x10000100, which on 3.65 is always the case |
| 8 | unknown code, or 0x1000 |
| 0x2007 | wrong power state for the code |
| 0x2011 | the board microcontroller blocks Syscon commands |
| 0x2014 | the Vita holds the power lock (0x3000 code 0xE) |

Requests are built from three steps:

- **Off**: needs class on, else 0x2007. Sends the PC 2/4 0x80, then powers off.
- **Ask the Vita**: needs class on, else 0x2007. Sends {0x0204, code} on 0x10000100 to node 0xA300;
  returns 4 when nobody registered it.
- **On**: needs class off or standby, else 0x2007. Waits while the class is on or any SDIO
  connection is open, then powers on.

| Code | Steps | Result |
|---|---|---|
| 0 | ask the Vita (0); on 4, off | clean power-off, with the Syscon power-off as the fallback |
| 0x100 | on | power on with Syscon 0x205 {2}; from standby, a resume |
| 0x200 | ask the Vita (0x200) | probably a suspend; no fallback |
| 0x1000 | none | status 8 |
| 0x8000 | ask the Vita (0x8000); on 4, mark automatic power-on, off | reboot: off, then on |
| 0x8001 | off | Syscon power-off |
| 0x8002 | mark automatic power-on, off | power cycle: off, the 1 s settle, on |
| 0x40000100 | mark the pulse, on | power on with the power-button pulse |
| 0x40008000 | mark the pulse and automatic power-on; ask the Vita (0); on 4, off | as 0x8000, powering on with the pulse |
| 0x40008002 | mark the pulse and automatic power-on, off | as 0x8002, powering on with the pulse |
| 0x80000000 | reset event | hard reset through the reset line; the Vita ends off |
| 0x90000000 | ask the Vita (0) | no fallback |
| 0xA0000000 | forced-off event | Syscon power-off from any state |
| 0x80008000, 0x80008002 | by class | off: as 0x100. On: as 0x8000 or 0x8002. Standby: mark automatic power-on, forced off, then on |
| other | none | status 8 |

- **A standby as the PC sees it:** status 0x81, five 0x8E statuses answered with 0/6, then standby
  (0x181). 0x100 wakes it. The DECI link comes back about 4 s after the power-on, slightly before
  the system's resume completes (status 0x101), so pad input sent at once can reach the Vita before
  the application's resume callback, which ignores it.
- **0x80000000** has no class check. With the Vita on, the CP powers it off and runs the reset at
  the off edge; with it off, in standby or powering on, the reset runs at once. In states 2, 3,
  0x101, 0x200 and 0x210 the event is ignored and the status is still 0.
- **0xA0000000** behaves the same with the forced off in place of the reset.
- **Automatic power-on**: entering class off with the mark set powers the Vita on again. Every path
  clears the mark except 0x8000 (on status 4), 0x8002, the 0x4000800x codes and the standby case.
  A refused request does not undo its marks: 0x8002, 0x40008000 and 0x40008002 set the mark before
  the class check fails, so the next time the Vita goes off for any reason, the CP powers it on. At
  CP boot, a positive `dfcpm_auto_power_on_target` setting powers the Vita on after the Syscon
  probe and the pending DIP switch push.
- **The pulse mark** makes the next power-on use GPIO75 instead of Syscon 0x205; every power-on
  clears it.

**Timing.** The handler runs on the USB receive path and holds the power mutex, so 4/3 arrives
after its blocking work: one Syscon 0x205 exchange for an off (at most about 1 s for the wake, the
reply and the pause; the Vita is still on and the state is 0x101), the 0x206, 0x203, 0x210 and
0x205 exchanges for an on, about 1.3 s plus the DIP switch push for a reset while off. The outcome
follows later as the CP's 2/4 statuses above.

**Measured on a DevKit.** One suspend produces one 0x8E status for unit 1 (DfMgr's USB unit) and
about 3 s later four for unit 0 within 30 ms, one per core from SDfMgr; each needs its 0/6. A
clean power-off sends 0x8F on unit 1 and still 0x8E from each SDfMgr instance; the Vita's own USB
DECI4p link also receives 0x8F and has to answer it with 0/3 there, or the power-off times out.
With every status answered, the Vita is off 3.5 s after the request. A title hung in an assertion
kept the Vita from dropping its power sense after Syscon 0x205 {0}, which left the CP in state
0x101; once the title was killed over LOADP, a clean power-off (code 0) took the Vita off and the
CP back to off.

## What the PC must answer

Nothing, for the relay to keep working. Registrations, statuses and the 0x2000 relays are
one-way, the CP keeps no acknowledgement tables, and there are no timers. Only DCMP 0/0 and 0/4
change what the Vita sends, and only the 0/6 answers to the suspend statuses let a suspend or a
clean power-off complete.
