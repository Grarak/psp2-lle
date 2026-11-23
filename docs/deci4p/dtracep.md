# DTRACEP: DTrace

The DevKit firmware carries Sony's port of DTrace. `SceDeci4pDtracep` (`deci4p_dtracep`) holds
the kernel half, with the `profile` and `tick`, `syscall`, `sdt` (with `sched` and `proc`),
`fasttrap` (pid and USDT) and interrupt providers. The PC drives it over DECI4p; Sony's host half
is `dtrace.exe` with `libdtrace10.dll`. The SDK ships the CDDL sources of both halves (the kernel
side, libdtrace and `sys/dtrace.h`), all but the transport under libdtrace, which this page
describes for firmware 3.65. The packet header and DCMP are in [DECI4p](README.md).

## Registration

- `module_start` registers four ports, DTRACEP0–3, protocols **0x29000–0x29003**: version
  0x01000002, limit 0x00020000, destination 0, flags 0x201 with DIP switch 0xC3 clear (USB unit)
  or 0x101. Each port has an event flag and a request thread.
- It also registers **DTRACEP_PMEP**, protocol 0x4000, with destination 0x6000 and flags 0x1.
  Every DTrace open registers this port and starts the thread `SceDeci4pDtracepPmep` (priority
  0x1E, on core 3), which asks the host for a message and waits for it on event flag bit 1
  without a timeout. Sony's host tools send it: the names and values of the D variables
  0x208–0x20F. Close sets bit 2, which that wait ignores, waits 2 s for the thread, fails to
  delete it and deletes the event flag under it; the orphaned thread then either spins on core 3
  at priority 0x1E, starving everything below it, or reaches a kernel panic. A host that opens
  DTrace must answer the PMEP message.
- DfMgr's sender calls a port's callback with 3 until it answers 0x80080008, then with 4. The
  DTrace ports never answer 0x80080008, so queueing more sends than there are replies (two in a
  row) makes the callback take from an empty queue.
- A DevKit announces 0x29000–0x29003 on the USB unit (node 0xA100) with status 1, registered and
  not open. A host opens a port with DCMP 0/4.

## Packets

Offsets here are into the DECI4p payload, after the 16-byte header.

| Offset | Type | Request | Reply |
|---|---|---|---|
| +0x00 | u8 | command | command + 1, or 0x80 for a message |
| +0x04 | u32 | the handle from open, or a tag for hello and open | echoed |
| +0x08 | 8 bytes | 0 | 0 |
| +0x10 | | arguments | u32 result, then the output |

- The Vita pads every packet to a multiple of 8 bytes.
- A request shorter than its handler needs gets {command + 1, +0x10 0x40002}; an unknown command
  gets {command + 1, +0x10 8}.
- The callback queues the request for the port's thread, which runs one command at a time under a
  global mutex. The handle is looked up among the open states; an unknown handle gives result
  0x80010009.

### Session commands

| Command | Request | Reply |
|---|---|---|
| 0, hello | +0x10 u32 version | 1: +0x10 0, +0x14 version + 1. Then a 0x80 message: +0x10 the version, +0x14 length, +0x18 "ZOMG! Ponies!!" (DTrace's own test string) |
| 2, open | +0x10 u32 (passed on; 0 works), +0x14 u32 length including the NUL, +0x18 path | 3: +0x10 the handle, or an error. Only `/dev/dtrace/dtrace` and `/dev/dtrace/helper` open (else 0x80010013). The first open initialises the providers |
| 4, close | handle | 5: +0x10 result |
| 6, more | handle | 7: +0x10 0, +0x14 more flag, +0x18 length, +0x1C data: the rest of an ioctl's output, at most 0xFFD4 bytes a packet |
| 8, upload | +0x10 total size, +0x14 chunk length, +0x18 chunk | 9: +0x10 result. Builds the input buffer of the next ioctl, for a DOF too large for one packet |

### ioctls

Commands **0x20 to 0x44** call `dtrace_ioctl` with the defined `DTRACEIOC_n` in order: 1, 2,
4–13 and 15–21.

| Command | ioctl | Argument |
|---|---|---|
| 0x20 | 1 PROVIDER | 0x5C bytes |
| 0x22 | 2 PROBES | 0x144, `dtrace_probedesc_t` |
| 0x24 | 4 BUFSNAP | 0x28, `dtrace_bufdesc_t`; output follows |
| 0x26 | 5 PROBEMATCH | 0x144 |
| 0x28 | 6 ENABLE | +0x10 u32 0, then the DOF; or a non-zero u32 to use the uploaded buffer |
| 0x2A | 7 AGGSNAP | |
| 0x2C | 8 EPROBE | 0x38, `dtrace_eprobedesc_t`; output follows |
| 0x2E | 9 PROBEARG | |
| 0x30 | 10 CONF | none; reply +0x14 is `dtrace_conf_t` (0x30 bytes) |
| 0x32 | 11 STATUS | |
| 0x34 | 12 GO | reply +0x14 u32, the CPU |
| 0x36 | 13 STOP | |
| 0x38–0x44 | 15 AGGDESC, 16 FORMAT, 17 DOFGET, 18 REPLICATE, 19–21 Sony's list queries | |

- **The result at +0x10** is the ioctl's return value when `dtrace_ioctl` succeeds and its error
  otherwise. Sony's port returns SCE-style errors (0x8001xxxx), so every error is negative and any
  value from 0 up is success. ENABLE's value is the number of probes the enabling matched: 1 for
  one `profile:::profile-N` (measured on a DevKit).
- **Fixed-size ioctls** copy the argument to the kernel and return +0x10 the value, followed by the
  argument as the kernel left it.
- **BUFSNAP** replies +0x10 value, +0x14 more, +0x18 length, +0x1C the `dtrace_bufdesc_t` (0x28),
  then up to 0xFFAC bytes of data from +0x44.
- **EPROBE** replies +0x10 value, +0x14 more, +0x18 length, then from +0x1C the output alone: the
  `dtrace_eprobedesc_t` and its records, up to 0xFF9C bytes. The argument is not echoed. The
  request's `dtepd_nrecs` is the capacity: the kernel copies at most that many records and reports
  the true count, so 0 returns the 24-byte header alone.
- Command 6 fetches the rest of a BUFSNAP or EPROBE output.
- Commands 0x50 and 0x52 are Sony additions, "ioctl commands to increase communication
  efficiency".
- The structures are those of `sys/dtrace.h` in an ILP32 layout with `#pragma pack(4)`: pointers
  take 4 bytes plus 4 of padding (`DTRACE_PTR`) and u64 fields align to 4. `dtrace_probedesc_t` is
  0x144 bytes, `dtrace_bufdesc_t` 0x28, `dtrace_eprobedesc_t` 0x38 with one `dtrace_recdesc_t` of
  0x20.

## A minimal consumer

A sampling profiler needs only a few commands:

1. Hello, open `/dev/dtrace/dtrace`, then CONF for the DIF version and register counts.
2. ENABLE a DOF in libdtrace's layout: DOF version 2, ILP32, little-endian, DIF version 2, 8 and 8
   registers; an ECB for `profile:::profile-N`, optionally with a `pid == P` predicate; five
   `DTRACEACT_DIFEXPR` actions (timestamp, arg1, arg0, tid, pid); options `bufsize` and
   `bufpolicy=switch`. A user stack adds a `DTRACEACT_USTACK` action (0x101) with
   `DTRACE_USTACK_ARG(N, 0)`.
3. EPROBE for each enabled probe id from 1 upwards, for the record offsets; an unknown id returns a
   negative error.
4. GO, then BUFSNAP for each CPU at every interval. Each BUFSNAP switches that CPU's buffers.
5. STOP, a last BUFSNAP, then close.

Sony's `profile` provider fires `dtrace_probe(id, CPU->cpu_profile_pc, CPU->cpu_profile_upc,
late)`: arg0 is the kernel PC and arg1 the user PC of the interrupted context. Sampling needs the
interrupted CPU to take the timer interrupt, so code that runs with interrupts masked is not seen.

A USTACK record is a u64 process id followed by N u64 PCs. The firmware's `dtrace_getupcstack`
takes the user thread's context and walks it with `SceBacktraceForDriver_888E99B8`, copying each
frame's PC and padding unused frames with zeros; a second path collects stack pointers as well.
