# CTRLP: pad and touch input

CTRLP is the DECI4p protocol through which Target Manager reads and drives the Vita's controls.
`SceDeci4pCtrlp` can stream the real pad and touch panels to the PC (record), replace them with
frames from the PC (playback), and press buttons and offset sticks without a session. It reaches
the firmware's own input path through two hooks in `SceCtrl` and `SceTouch`. This page describes
the 3.65 DevKit firmware. The packet header and DCMP are in [DECI4p](README.md).

## Summary

- One protocol, **0x0002C000**, "CTRLP", version 0x01020000, limit 0x00010000. It registers
  once at `module_start`, only with DIP switch 0xC2 set.
- With DIP switch 0xC3 clear it is on the USB unit (node 0xA100), beside `host0:`; with 0xC3 set
  on the SDIO unit.
- It registers with flag 0x1, so it opens by itself when the host is already connected as it
  loads (2/1 status 3). Otherwise the host opens it with DCMP 0/4.
- **Record** (opcodes 0x02/0x04, data 0x07/0x27) sends the physical pad and touch to the PC.
  **Playback** (0x08/0x0A, data 0x0C/0x28) replaces them inside `SceCtrl` and `SceTouch`.
- **Stateless injection** (0x10/0x2A) presses buttons and offsets sticks through
  `ksceCtrlSetButtonEmulation` and `ksceCtrlSetAnalogEmulation`, with no session. Touch has no
  stateless path.
- Every request gets one reply with opcode request + 1 and the request's tag. The Vita sends two
  unsolicited messages: recorded data (0x07/0x27) and buffer space (0x0F).
- Touch coordinates are in the panel's active-area units, as `SceTouch` reports them: the front
  panel spans 0–0x77F by 0–0x43F.

## Registration

| Offset | Value | Meaning |
|---|---|---|
| +0x00 | 0x38 | structure size |
| +0x04 | 0x0002C000 | protocol |
| +0x08 | 0 | no alias, so no 2/2 |
| +0x0C | 0x01020000 | version |
| +0x10 | 0x00010000 | limit |
| +0x14 | u16 0 | destination node 0 |
| +0x16 | u16 0x0201, or 0x0101 when DIP switch 0xC3 is set | flags |
| +0x18 | "CTRLP" | name |

`module_start`, in order:

1. Returns 1 unless DIP switch 0xC2 is set.
2. Clears its state and sets up a 0xD9C-byte send buffer and a 0xDA0-byte receive buffer.
3. Reads both panels' descriptors with `ksceTouchGetPanelInfo(0)` and `(1)`, to clamp injected
   touches.
4. Sets the button mask to 0x0031FFFF.
5. Notes whether the console is a PlayStation TV (`ksceSblAimgrIsDolce`).
6. Installs `ksceCtrlSetCtrlpCallback` and then `ksceTouchSetCtrlpCallback`. If either fails, it
   returns 2 and never registers.
7. Reads DIP switch 0xC3 and registers.

### Buffers and limits

| Buffer | Size |
|---|---|
| receive buffer | 0xDA0 bytes; a larger packet is rejected with 0x80020005 |
| send buffer | 0xD9C bytes |
| record ring | 256 records of 0x6C bytes, one write head and seven read tails (5 pad ports, 2 touch panels) |
| last-record cache | 7 × 0x6C bytes, one per pad port and touch panel |

0xDA0 is exactly the largest legal playback message: 0x10 header + 8 sub-header + 8 count and
notify level + 0x20 touch records of 0x6C.

### Manager events

| Event | CTRLP |
|---|---|
| 1, message arriving | reads the whole packet into the receive buffer; anything over 0xDA0 is rejected |
| 2, message complete | dispatches on the opcode; needs at least 0x18 bytes |
| 3, may send | builds recorded data, a 0x0F notice or the pending reply |
| 4, send complete | re-arms the data stream and asks to send again if anything is pending |
| 5, status | connection state 0 or open state 0 resets the session |

The reset clears rapid fire on all 5 ports × 16 buttons and drops the session to idle, so a host
disconnect or a DCMP 0/5 ends record and playback, and the next vblank returns the physical pad
and panels to the applications. The event-5 handler tests the open state at +0x24 even for a
connection notice, which is only 0x18 bytes long; it reads past that notice, which at worst
triggers an extra, harmless reset.

## Framing

Every packet, both directions, is the 16-byte DECI4p header followed by an 8-byte sub-header:

| Offset | Type | Field |
|---|---|---|
| +0x10 | u16 | length = 8 + body bytes, the packet size minus 0x10 |
| +0x12 | u16 | opcode |
| +0x14 | u32 | tag |
| +0x18 | | body |

### Replies

Every request gets exactly one reply: opcode = request + 1, the request's tag, and a u32 result at
+0x18, followed by any body.

| Reply | Length | Packet | Body after the result |
|---|---|---|---|
| 0x03, 0x05, 0x09, 0x0B, 0x11, 0x13, 0x15, 0x1B, 0x23, 0x2B | 0x0C | 0x1C | none |
| 0x0D, 0x29 | 0x10 | 0x20 | +0x1C u32 free record slots |
| 0x17 | 0x3C | 0x4C | +0x1C 0x30-byte panel information |
| 0x21, 0x25 | 0x24 | 0x34 | +0x1C six u32 words |
| unknown opcode | 0x0C | 0x1C | none; result 8 |

CTRLP holds one reply at a time and answers a request that arrives while a reply is outstanding
with 0x80020005. In practice the manager refuses such a request first: it answers with DCMP 3/3
(receiver overflow) carrying the dropped request, and the request is lost. A record sent in the
same instant as a start, or a stop sent with a record, is dropped this way; a lost stop leaves the
session open and the physical panel blanked. A host must wait for each reply before it sends the
next request.

### Result codes

| Result | Meaning |
|---|---|
| 0 | success |
| 1 | not enough ring space; the reply's +0x1C carries the free slots |
| 4 | already running: a start while a session is open |
| 7 | bad parameters, or the body is too short |
| 8 | unknown opcode |
| 0x0002C000 | not running: data or stop in the wrong mode |
| 0x0002C002–0x0002C005 | Bluetooth register errors |
| 0x0002C007, 0x0002C008 | Bluetooth delete errors |
| 0x0002C00B | controller type mismatch |

## Messages

"min n" is the body length the dispatcher demands; anything shorter gets result 7. Opcode names
are descriptive.

| Op | Name | min n | Request body from +0x18 | Reply |
|---|---|---|---|---|
| 0x02 | START_RECORD | 4 | u32 channels; u32 record format (0 or 1) when n ≥ 8 | 0x03 |
| 0x04 | STOP_RECORD | 0 | | 0x05 |
| 0x08 | START_PLAYBACK | 8 | u32 channels, u32 sync mode | 0x09 |
| 0x0A | STOP_PLAYBACK | 0 | | 0x0B |
| 0x0C | PLAY_DATA | 8 | u32 count (≤ 8), u32 notify level, records | 0x0D |
| 0x10 | SET_PAD | 0x14 | u32 port, u32 0x10, u32 buttons, u8[8] analog | 0x11 |
| 0x12 | SET_RAPID_FIRE | 0x20 | u32 port, u32 button, 0x18-byte rule; +0x3A u8 port when n ≥ 0x24 | 0x13 |
| 0x14 | CLEAR_RAPID_FIRE | 8 | u32 port, u32 button; +0x22 u8 port when n ≥ 0x0C | 0x15 |
| 0x16 | GET_PANEL_INFO | 4 | u32 panel (< 2) | 0x17 |
| 0x20 | BT_REGISTER | 0x20 | see [Queries](#queries) | 0x21 |
| 0x22 | BT_DELETE | 8 | u32 handle, u16 | 0x23 |
| 0x24 | GET_PORT_INFO | 0 | | 0x25 |
| 0x28 | PLAY_DATA_EX | 8 | as 0x0C, count ≤ 0x20, extended records | 0x29 |
| 0x2A | SET_PAD_EX | 0x14 | as 0x10, plus +0x2C u16, +0x2E u8 port, +0x2F u8 type | 0x2B |

Opcodes 0x06, 0x0E, 0x18, 0x1A, 0x1C, 0x1E, 0x26 and everything above 0x2A answer result 8. Odd
opcodes are replies; the PC never sends them.

### Sessions

There is one session mode: 0 idle, 1 playback, 2 record.

**0x02 START_RECORD** sets mode 2: the Vita sends the physical pad and touch to the PC.

- channels: bit 0 enables the pad, bit 1 touch.
- record format, read only when n ≥ 8: 1 selects extended records and a send threshold of 0x20
  records, 0 plain records and a threshold of 8, anything else result 7. With n < 8 the format is
  plain and the threshold 8.
- The ring and both sequence counters are reset, a system-time base is taken for record
  timestamps, and the last-record cache gets 0x80 in every analog byte.
- Result 4 if a session is open.

**0x08 START_PLAYBACK** sets mode 1: the PC drives the pad and touch.

- channels: the same bits.
- sync mode: bit 0 makes pad records match by sequence number, bit 1 touch records; with the bit
  clear they match by timestamp.
- The same ring reset and analog priming.
- Result 4 if a session is open.

**0x04 STOP_RECORD** requires mode 2 and **0x0A STOP_PLAYBACK** mode 1; each returns to idle. The
wrong mode gives 0x0002C000.

### Records

Every frame, pad or touch, in either direction, is a record: a 0x18-byte header and a payload.

| Offset | Type | Field |
|---|---|---|
| +0x00 | u32 | record size: 0x28 for pad, 0x6C for touch; must be the payload size + 0x18 |
| +0x04 | u32 | sequence number |
| +0x08 | u64 | timestamp, microseconds since the session started |
| +0x10 | u8 | kind: 0 pad, 1 touch |
| +0x11 | u8 | pad port (0–4) or touch panel (0–1), plain records |
| +0x12 | u16 | 0 |
| +0x14 | u16 | 0 in plain records, 4 when the extension is present |
| +0x16 | u8 | pad port, extended records only |
| +0x17 | u8 | expected controller type, 0 = do not check; extended records only |
| +0x18 | u32 | payload size: 0x10 pad, 0x54 touch |
| +0x1C | | payload |

For an extended pad record the Vita moves the port from +0x16 to +0x11 and clears +0x14 and
+0x16 before queueing it. A non-zero +0x17 is compared with the port's controller type and a
mismatch gives 0x0002C00B. Extended touch records keep the panel at +0x11.

The controller type for this check comes from `ksceCtrlGetControllerPortInfo`: port type 1
(built-in) and 4 (DualShock 3) give 2, 8 (DualShock 4) gives 3, anything else 0xFF. Opcode 0x24
maps the built-in pad to 1 instead (below). A host can send 0 at +0x17 to skip the check.

**Pad payload**, 0x10 bytes:

| Offset | Type | Field |
|---|---|---|
| +0x18 | u32 | 0x10 |
| +0x1C | u32 | button word, masked with 0x0031FFFF |
| +0x20 | u8[4] | lx, ly, rx, ry |
| +0x24 | u8[4] | the wide-mode sticks |

0x80 is centre. The first four analog bytes are the sticks a process sampling in
`SCE_CTRL_MODE_ANALOG` receives; the last four are those it receives in
`SCE_CTRL_MODE_ANALOG_WIDE`. A host driving an application that samples in wide mode must send its
axes in both groups.

**Touch payload**, 0x54 bytes:

| Offset | Type | Field |
|---|---|---|
| +0x18 | u32 | 0x54 |
| +0x1C | u32 | status word, copied to and from the touch report's +0x08 |
| +0x20 | u32 | contact count, clamped to 6 |
| +0x24 | 6 × 0x0C | six entries, always all present |

| Entry offset | Type | Field |
|---|---|---|
| +0x00 | u32 | 0x0C |
| +0x04 | u8 | touch id; in playback any value with bit 7 set becomes 0x7F |
| +0x05 | u8 | force, clamped to the panel's range |
| +0x06 | u16 | 0 |
| +0x08 | u16 | x, clamped to the panel's active area |
| +0x0A | u16 | y, clamped to the panel's active area |

A touch record is always the full 0x6C bytes, even with count 0: the whole payload is copied
before the count is applied. The status word is a flags word; `SceTouch` ORs 0x10000 into the
report's copy for background processes.

**Coordinates.** x and y are clamped to the `SceTouchPanelInfo` read at start: minimum and maximum
active-area x and y at +0x00, +0x02, +0x04 and +0x06, minimum and maximum force at +0x10 and
+0x11. These are the units `SceTouch` itself produces from the Syscon report, where the front panel
is clamped to x ≤ 0x77F and y ≤ 0x43F, so a full-screen front touch spans 0–1919 by 0–1087. The
actual bounds come from Syscon commands 0x0380 and 0x0390 and are board data; a host should read
them with opcode 0x16.

### Recorded data, Vita to PC (0x07, 0x27)

| Offset | Type | Field |
|---|---|---|
| +0x10 | u16 | length = 0x0C + the record sizes |
| +0x12 | u16 | 0x07 plain, 0x27 extended |
| +0x14 | u32 | tag from the Vita's own counter |
| +0x18 | u32 | record count, at most 8 (plain) or 0x20 (extended) |
| +0x1C | | records |

The Vita sends one once the ring holds the threshold set by 0x02 and re-arms when the send
completes. Count 0 is legal (0x1C bytes). No reply is expected.

**0x0F, buffer space**: length 0x0C, +0x18 u32 free record slots. The Vita sends it after it has
refused a playback upload with result 1, once the free space has risen back to the notify level.
No reply is expected.

### Playback data, PC to Vita (0x0C, 0x28)

| Offset | Type | Field |
|---|---|---|
| +0x18 | u32 | count of records; 0 is legal and does nothing |
| +0x1C | u32 | notify level: the free-slot count at which the Vita sends 0x0F |
| +0x20 | | records |

- count ≤ 8 for 0x0C and ≤ 0x20 for 0x28, else result 7.
- The session must be in playback, else 0x0002C000.
- If the ring cannot hold count records, nothing is queued, the result is 1, +0x1C carries the
  free slots, and the Vita sends 0x0F when space returns.
- Each record must have record size = payload size + 0x18, payload size 0x10 for kind 0 or 0x54
  for kind 1, and fit in the message. The first record that fails ends the loop; the rest are
  dropped silently.
- The pad port must be ≤ 4, the touch panel ≤ 1.
- On success +0x1C carries the remaining free slots.

Free space is the minimum, over the enabled consumers, of the distance from that consumer's tail
to the head, minus one. The consumers are the 5 pad ports when channel bit 0 is set and the 2
touch panels when bit 1 is set, so enabling only the channels a host drives gives it the whole
255-slot ring.

A record whose timestamp is 0 is consumed on the next frame whatever the sync mode. Otherwise a
record is consumed once its sequence number is at most the frame counter (sync by sequence), or
by its timestamp.

### Stateless pad injection (0x10, 0x2A)

These need no session.

| Offset | Type | Field |
|---|---|---|
| +0x18 | u32 | port; must be 0 |
| +0x1C | u32 | exactly 0x10, else result 7 |
| +0x20 | u32 | button word |
| +0x24 | u8[4] | lx, ly, rx, ry |
| +0x28 | u8[4] | the wide-mode sticks |
| +0x2C | u16 | 0x2A only: extension marker, 4 |
| +0x2E | u8 | 0x2A only: port |
| +0x2F | u8 | 0x2A only: expected controller type, 0 = do not check |

CTRLP makes two calls, and either failing gives result 7:

| Call | Arguments |
|---|---|
| `ksceCtrlSetButtonEmulation` | port, slot 0, buttons & 0x31FFFF, buttons & 0x31FFFF, 0xE10 |
| `ksceCtrlSetAnalogEmulation` | port, slot 0, the eight analog bytes +0x24–+0x2B, 0xE10 |

- **The port must be 0.** Both calls reject any other port with 0x80340001 (their second
  argument, a slot 0–3, is not the port), so a non-zero port always answers 7.
- **0xE10 = 3600** is a countdown decremented once per vblank: an injected state lasts about 60 s
  and then clears itself. Re-send to refresh; send zeros to release.
- **L2/R2 folding.** On a handheld, for plain 0x10 only, L2 (0x100) is folded into L1 (0x400) and
  R2 (0x200) into R1 (0x800) before masking. Use 0x2A to keep them distinct. Playback pad records
  get the same folding.
- **The mask 0x0031FFFF** keeps every button from 0x1 to 0x10000 plus volume up and down
  (0x100000, 0x200000), but not POWER (0x40000) or HEADPHONE (0x80000).

### Rapid fire (0x12, 0x14)

**0x12** takes a port (≤ 4, used for CTRLP's own bookkeeping), a button index and a 0x18-byte rule,
and calls `ksceCtrlSetRapidFire(port byte, button, rule)`. The port passed on is the byte at +0x3A
when n ≥ 0x24, else 0; `ksceCtrlSetRapidFire` itself rejects a non-zero port and any button
≥ 0x10. The rule is six u32 words, three button masks and three counts, where
(w[3] | w[4] | w[5]) − 1 must be below 0x3F. **0x14** clears a rule: port, button, and the port
byte at +0x22 when n ≥ 0x0C. CTRLP keeps a 16-bit mask per port and clears all rules when the
session resets.

### Queries

**0x16 GET_PANEL_INFO**: +0x18 u32 panel (< 2). The reply's 0x30-byte body holds the words at
+0x00, +0x04, +0x08 and +0x0C and the u16 at +0x10 of the panel descriptor read at start (active
area, display bounds, force range); the rest is zero.

**0x24 GET_PORT_INFO**: no body. The reply carries +0x1C u32 5, then five descriptors
{u16 4, u8 port index, u8 type}:

| Port type | Type in the reply |
|---|---|
| 1 (built-in) | 1 |
| 4 (DualShock 3) | 2 |
| 8 (DualShock 4) | 3 |
| other | 0xFF |

**0x20 BT_REGISTER** passes +0x18, +0x20, +0x24, the u16s at +0x2C, +0x2E and +0x30, and a name
at +0x38 to `SceBtForDriver_10D68FAE`. It needs n ≥ 0x20, a name length at +0x34 that fits and a
NUL at the end of the name. The reply carries six words of Bluetooth's result. **0x22 BT_DELETE**
calls `ksceBtDeleteRegisteredInfo(u32 at +0x18, u16 at +0x1C)`.

## How CTRLP reaches the input drivers

### Imports

| Library | NID | Function |
|---|---|---|
| SceCtrlForDriver | 0x06577FE8 | `ksceCtrlSetAnalogEmulation` |
| | 0x1E750326 | `ksceCtrlSetButtonEmulation` |
| | 0x7AD9467E | `ksceCtrlSetCtrlpCallback` |
| | 0xA248CDAE | `ksceCtrlSetRapidFire` |
| | 0xED138A26 | `ksceCtrlClearRapidFire` |
| | 0xF11D0D30 | `ksceCtrlGetControllerPortInfo` |
| SceTouchForDriver | 0x628D9324 | `ksceTouchSetCtrlpCallback` |
| | 0x937DB4C0 | `ksceTouchGetPanelInfo` |
| SceBtForDriver | 0x10D68FAE | register a paired device |
| | 0xE6F659E0 | `ksceBtDeleteRegisteredInfo` |

CTRLP does not use `ksceCtrlRegisterVirtualControllerDriver`, `ksceTouchSetTouchEmulationData`
or `ksceTouchRegisterVirtualTouchDriver`. The last two are stubs that return 0 in this firmware, so
the CTRLP callback is the only touch injection path there is. A virtual controller driver, when
one is registered, replaces the Syscon samples in `SceCtrl` upstream of the CTRLP callback.

### The hooks

`ksceCtrlSetCtrlpCallback` stores one callback (NULL is rejected). `SceCtrl` calls it from its
per-port sample processing with (port, sample, current button-intercept mode). The internal sample
has the button word at +0x08 and the analog bytes at +0x0C–+0x13 and +0x20–+0x23.

`ksceTouchSetCtrlpCallback` stores one callback. `SceTouch` calls it twice per Syscon report, for
panel 0 and panel 1. The report has a u64 timestamp at +0x00, a status word at +0x08, the contact
count at +0x0C and six 0x10-byte entries from +0x10, each {u8 id, u8 force, u16 x, u16 y, ...}.

Both callbacks return 0x80020005 for a bad port or a NULL sample, and return at once while no
session is open, so an idle CTRLP costs nothing.

### How the sources combine

`SceCtrl` polls Syscon every vblank, and a 700 µs alarm re-runs the processing from the last
values if a poll has not returned. For each port:

1. The sample is filled from Syscon, or from a virtual controller driver.
2. The CTRLP callback runs.
3. Button and analog emulation is applied on top.
4. Rapid fire toggles bits.
5. The sample is copied to every sampling process.

So:

- **Playback replaces.** In playback the callback overwrites the button word and all eight analog
  bytes from the matched record; the physical values of that vblank are discarded. With no
  matching record it re-applies the last record. Because that cache starts with nothing pressed
  and the sticks centred, **opening a pad playback session freezes the physical pad at once**,
  before the host sends a record.
- **Record is read-only.** The callback copies the sample into the ring.
- **Emulation merges.** The emulated button word is ORed into the sample. The emulated analog
  bytes are signed offsets: each adds byte − 0x80 to the sample's byte, saturated to 8 bits, so
  0x80 leaves an axis alone, 0xFF is +127 and 0x00 −128. A pair is skipped only when both its
  bytes are 0x80. Emulation cannot release a physically held button; playback can.

**Touch.** `SceTouch` decodes the Syscon report into the front and back reports, calls the CTRLP
callback for both, and then copies them to the sampling processes. Playback overwrites the count
and all six entries and re-applies the last record when none matches; since that cache starts
with count 0, **opening a touch playback session blanks the physical panel** until the host sends
a record. Record is read-only. There is no touch emulation merge. On a PlayStation TV the touch
callback returns at once and touch is not handled.

When a session ends, by a stop, a host disconnect or a DCMP 0/5, the next vblank returns the
physical pad and panels to the applications.

### Touch and libpaf

Applications and system pages built on libpaf (the shell, SceInitialSetup, `SceCommonDialog`)
check touch freshness: their per-frame poll compares the newest sample's timestamp (the report's
+0x00, stamped by `SceTouch`) with the previous poll's, and if the gap exceeds 199,999 µs they
cancel every live contact (event 0x47) instead of reporting a press (0x41). An injected touch,
whether through CTRLP or the Syscon panel, reaches such a page only if the page itself polls at
least five times per second; CTRLP cannot change the gap, since a touch record carries no report
timestamp. `SceCtrl` has no such check.

## Driving input from a host

**Bring-up.** Connect with DCMP 0/0 and watch for the 2/1 of 0x0002C000. If its status lacks bit 1,
send DCMP 0/4 {0x0002C000}. Optionally send 0x24 and 0x16 to learn the controllers and the touch
bounds.

**Press a button.** Send 0x10 with port 0, 0x10, the button word and the eight analog bytes at
0x80: length 0x1C, a 0x2C-byte packet. The reply is 0x11 with result 0. The press holds for 3600
vblanks, about 60 s; re-send to refresh, send buttons 0 to release. Cross is 0x4000. The analog
bytes are offsets added to the physical sticks; absolute stick positions need playback. Use 0x2A
with +0x2C = 4, +0x2E = 0 and +0x2F = 0 to keep L2 and R2 apart from L1 and R1.

**Place a touch.**

| Step | Message | Body |
|---|---|---|
| 1 | 0x08 START_PLAYBACK | channels 2 (touch only), sync 3 (by sequence) |
| 2 | 0x0C PLAY_DATA | count 1, notify level 4, one touch record: size 0x6C, sequence 1, timestamp 0, kind 1, panel 0; payload 0x54, status 0, count 1, entry 0 = {0x0C, id 0, force 0x80, 0, x, y}, entries 1–5 = {0x0C, 0, 0, 0, 0, 0} |
| 3 | 0x0C PLAY_DATA | the same with sequence 2 and count 0: lifts the finger |
| 4 | 0x0A STOP_PLAYBACK | returns the panel to the hardware |

Wait for each reply (0x09, 0x0D, 0x0D, 0x0B) before the next request. Channels 3 would also freeze
the pad. A contact persists between records, so a single record holds a finger down until a
count-0 record lifts it. Always send all six entries. With timestamp 0 the sequence only needs to
be non-decreasing. Result 1 means the ring is full: nothing was queued; wait for 0x0F and resend.

**Set absolute stick positions.** Open a pad session (channels 1, sync 1) and send pad records:
size 0x28, kind 0, port 0, payload 0x10, the button word and the eight analog bytes. These
overwrite the sample outright.

**Read the physical pad.** Send 0x02 with channels 3 and format 0. The Vita then pushes 0x07
packets of 8 records, tagged from its own counter, whenever the ring reaches the threshold; send
0x04 to stop. Format 1 gives 0x27 packets of up to 0x20 extended records.
