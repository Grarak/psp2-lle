# LOADP: the process loader

LOADP is the DECI4p protocol through which Target Manager starts and stops programs on a DevKit:
`psp2run` and the launch, kill and module commands of `psp2ctrl`. `SceDeci4pLoadp` launches a SELF
by path or an installed title by ID, kills processes, loads and unloads modules, and reports the
creation and exit of every process. This page describes the 3.65 DevKit firmware. The packet header
and DCMP are in [DECI4p](README.md).

## Summary

- One protocol, **0x00024000**, "LOADP", version 0x01010000, limit 0x00020000. It registers once
  at `module_start`, only with DIP switch 0xC2 set; with 0xC3 clear it is on the USB unit.
- It registers with flag 0x1 but is normally announced with status 1 (not open), so the host opens
  it with DCMP 0/4. It is not exempt from send gating.
- **Opcode 0x00** starts a SELF by path with arguments, through `ksceAppMgrLaunchAppByPath` or,
  without an option block, through a bare process spawn. **0x06** starts an installed title by
  title ID. **0x04** and **0x08** kill by process id and by title ID.
- Every request gets one reply with opcode request + 1. Process exit is not part of the reply:
  LOADP sends **unsolicited notices** (0x80 created, 0x81 exited, 0x82 killed, 0x90/0x91 module
  loaded/unloaded) for every process.
- One worker thread handles one request at a time; a request that arrives while another runs is
  dropped.

## Registration and resources

| Offset | Value | Meaning |
|---|---|---|
| +0x00 | 0x38 | structure size |
| +0x04 | 0x00024000 | protocol |
| +0x08 | 0 | no alias |
| +0x0C | 0x01010000 | version |
| +0x10 | 0x00020000 | limit |
| +0x14 | u16 0 | destination node 0 |
| +0x16 | u16 0x0201, or 0x0101 when DIP switch 0xC3 is set | flags |
| +0x18 | "LOADP" | name |

`module_start` creates a mutex, an event flag, a 0x20000-byte heap, a 0x11000-byte receive buffer
and a semaphore, all named "SceDeci4pLoadp", starts a worker thread (priority 0x1E, stack 0x4000)
and installs a process handler with `ksceKernelSysrootSetProcessHandler`.

The module also exports two syscalls in library `SceDeci4pLoadp` (NID 0x7C088954): 0x9A46C1BA
wraps `SceAppMgrForDriver_504023C8` and 0xAA103B3F wraps `ksceAppMgrDestroyOtherAppByPid`, both
allowed only when `SceSblACMgrForDriver_AD717E7A(0)` permits. They carry no DECI4p traffic.

## Framing

| Offset | Type | Request | Reply and notice |
|---|---|---|---|
| +0x10 | u8 | flags; most opcodes require 0 | the request's opcode; 0 in notices |
| +0x11 | u8 | opcode | request opcode + 1; 0x80 and up for notices |
| +0x12 | u16 | not read | 0 |
| +0x14 | | body | u32 result, then the body |

There is no tag; replies are matched by order, which works because LOADP runs one request at a
time.

- The receive callback reads 0x14 bytes, requires 0x14 ≤ size ≤ 0x11000, reads the rest and
  wakes the worker.
- **While a request is being handled, the callback reads nothing and returns 0x80080001**, and the
  new request gets no LOADP reply. A host must wait for each reply before it sends the next
  request.
- An opcode without a handler is answered with result 8.
- Replies and notices share one queue of at most 0x40 packets. They are sent only while the
  protocol is open; otherwise they are dropped with 0x8008000A.

### Results

The short error reply is 0x18 bytes: +0x10 request opcode, +0x11 reply opcode, +0x14 result. 0 is
success.

| Result | Meaning |
|---|---|
| 4 | a helper started by 0x30–0x38 is still running; also kernel 0x80802021 |
| 7 | bad argument (0x36, 0x38) |
| 8 | unknown opcode |
| 9 | bad packet size (0x20–0x26) |
| 0x30002 | malformed or short request |
| 0x30008 | out of memory; also kernel 0x8001000C |
| 0x30010 | path longer than 0x400 |
| 0x30012 | no such process |
| 0x30014 | bad module id |
| 0x30026 | refused: the process is not one LOADP may touch (`SceSblACMgrForDriver_4CBD6156`), or the title is NPXS19999 |
| 0x3003E, 0x3003F | process status has bit 0x10 set, or its low byte is 3 (module opcodes) |
| 0x30040 | not a PlayStation TV (0x34) |

Kernel errors are mapped, with "*** load error happened: 0x%08x ***" printed; anything unknown
becomes 0x3003A:

| Kernel error | Result |
|---|---|
| 0x80010002, 0x80010016, 0x8002D01C, 0x80800007, 0x8010390C | 0x3000A |
| 0x80010058 | 0x30083 |
| 0x80010011 | 0x30084 |
| 0x8002D000, 0x8002D001, 0x8002D015 | 0x30081, 0x30082, 0x30080 |
| 0x8002D01F, 0x8001005B | 0x30010 |
| 0x80029001, 0x8002D012, 0x80802002 | 0x30012 |
| 0x800F0627, 0x800F0B30, 0x800F0B32 | 0x30029, 0x3002A, 0x3002B |
| 0x800F0537, 0x800F0B37 | 0x30030 |
| 0x800F0B3A | 0x30019 |
| 0x80800005 | 0x30035 |
| 0x80800015–0x8080001A | 0x30036–0x30039 and 0x30028 |
| 0x80800020–0x80800023 | 0x30022–0x30025 |
| 0x80802025 | 0x3003B |

## Launching

### 0x00: create a process from a SELF path

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8 | flags: bit 0 debug launch (below); bit 1 sets 0x40000000 in the launch parameter's flags |
| +0x11 | u8 | 0x00 |
| +0x14 | u32 | launch flags; only bit 9 (0x200, sets 0x10000000, or 0x50000000 with flags bit 1) and bit 10 (0x400, sets 0x20000000) are read |
| +0x18 | u32 | not read |
| +0x1C | u32 | copied to the launch parameter at +0x0C |
| +0x20 | u32 | copied to the launch parameter at +0x10 |
| +0x24 | u32 | argument count; above 0x40 counts as 0x40 |
| +0x28 | u32 | path length, NUL included; above 0x400 gives 0x30010 |
| +0x2C | bytes | path, zero-padded to 4; LOADP forces a NUL at length − 1 |
| … | | per argument: u32 length with NUL, then the bytes padded to 4 |
| … | | optional option block: u32 size, then size − 4 bytes |

- The packet must be at least 0x2C bytes and hold the padded path, every argument and the option
  block, else 0x30002.
- The option block is present when more than 4 bytes follow the last argument. It is passed
  unread to `ksceAppMgrLaunchAppByPath`, which copies 0x814 bytes of it into the application slot.
  LOADP's own launches use a zeroed 0x814-byte block whose first word is 0x814.
- The 0x40-byte launch parameter is {+0x00 0x40, +0x04 flags | 0x80000000, +0x0C, +0x10}.
  SceAppMgr rejects it with 0x80802002 if flags & 0x0FD00FFF is non-zero; none of the bits LOADP
  sets are in that mask.
- The argument buffer passed on is the path and then each argument, each NUL-terminated: the path
  is argument 0 and is not sent twice.

**Path checks.** If `ksceSysrootUseExternalStorage()`, `SceQafMgrForDriver_B9770A13()` and
`ksceSblQafMgrIsAllowHost0Access()` all return 0, the path must start with `host0:`, `ux0:data/`
or `sd0:`, else 0x3000A; if any is non-zero any path is allowed. A `host0:` SELF whose program
identification is {0x28008000, 3}, matches that of `os0:ue/cui_setupper.self` and is older is
replaced by `os0:ue/cui_setupper.self`.

**Route 1, with an option block.** `ksceKernelSearchModuleByName("SceAppMgr")` must succeed, else
0x30083. LOADP calls `ksceAppMgrLaunchAppByPath(path, arguments, argument size, 0x80000000 for a
debug launch else 0, &parameter, option block)` and, once it has a process id, waits without a
timeout until the process handler's "created" slot reports a status. A non-zero status kills the
process with `ksceAppMgrKillProcess` and becomes the result.

- When `SceQafMgrForDriver_7B14DC45()` is non-zero, SceAppMgr takes its own options from the
  arguments: `-budget <name>`, `-memsize <MiB>`, `-phcontmemsize <MiB>`, `-la_type <x>`,
  `-titleid <id>`, `-param <text>`, `-exit_to <id>`, `-livearea_off`, `-nonsuspendable`,
  `-usecdlg`. Without `-titleid` the application runs as NPXS10999.
- It fails with 0x80802025 when `SceProcessmgrForDriver_C715591F()` returns 1 (a process is
  debug-suspended) and with 0x80802013 while SceAppMgr's state word is non-zero. `-budget shell` first waits for
  the running shell to exit.
- This route does not need the shell; SceAppMgr notifies it only if one is registered.

**Route 2, without an option block.** At least one of the three checks above must be non-zero,
else 0x30083. LOADP calls `SceProcessmgrForKernel_5A57766C("main", type, path, argument size,
arguments, &parameter, gxmdbg)`, which is `ksceKernelCreateProcess` followed by
`SceProcessmgrForKernel_026F3E87` with the arguments. type is 0x01000000, or 0x81000000 for a debug
launch; gxmdbg is 1 when the registry key `/DEVENV/TOOL/game_uses_gxmdbg` is non-zero. SceAppMgr is
not involved: there is no application slot, budget or `app0:`, and no wait.

**Debug launch** (flags bit 0). After either route LOADP calls
`SceSblACMgrForDriver_4CBD6156`; if it returns 0 the process is destroyed and the result is
0x30026. On success it also calls `SceSysrootForDriver_F4340469(−1, pid, time)`. This is the
"load and stop at entry" mode for the debugger (see [DBGP](dbgp.md)), which then resumes the
process; with flags 0 the process simply runs.

**Reply 0x01**, 0xC8 + padded path length bytes:

| Offset | Type | Field |
|---|---|---|
| +0x10 | u8, u8 | 0x00, 0x01 |
| +0x14 | u32 | result 0 |
| +0x18 | u32 | process id |
| +0x1C, +0x20, +0x24 | u32 | words +0x08, +0x30 and +0xB4 of the main module's control block |
| +0x28–+0x3F | | 0 |
| +0x40 | u32 | 0xFFFFFFFF |
| +0x44 | u32 | main thread id as user code sees it (`ksceKernelGetUserThreadId`) |
| +0x48, +0x4C | u32 | words 0x1E and 0x10 of the main thread's 0x128-byte information record (`SceThreadmgrForDriver_555CA6BB`) |
| +0x50 | char[0x1A] | module name |
| +0x70 | u32 | 4 |
| +0x74 | 3 × 4 u32 | up to three segments, each: control-block bytes +0x78 and +0x79 (the latter shifted left 20), control-block words +0x7C and +0x74, and 1 << alignment |
| +0xB4 | u32 | path length |
| +0xB8 | bytes | path, padded to 4 |
| … | 4 × u32 | words +0x40 to +0x4C of the module control block |

A launcher needs only the result and the process id. Right after a successful reply LOADP sends
notice 0x80 with +0x14 = 0xFFFFFFFF, +0x18 = the process id and the system time. A failure is the
short reply.

### 0x06: launch an installed title

Request: +0x10 0, +0x11 0x06, +0x14 u32 length, +0x18 title ID. The packet must be at least 0x24
bytes with +0x10 = 0, else 0x30002. LOADP copies length bytes into a 10-byte buffer without
checking the length, so a host sends length 10: nine characters and the NUL, padded to 12.

- "NPXS19999" is refused with 0x30026.
- `SceAppMgrForDriver_1B6C2FED(title, 0)` launches it: it allocates an application slot with launch
  flags 0x20000, queues SceAppMgr event 6 for the shell and waits, with no timeout, on the
  semaphore "SceAppMgr:semafordbg". The shell performs the launch, as for a LiveArea start, so this
  opcode needs the shell running and the title installed. Sent before the shell runs, it may never
  be answered, and LOADP then accepts no further request.
- `SceAppMgrForDriver_21BE167A(title, &pid)` reads the process id.

No argument or parameter string can be passed this way.

**Reply 0x07**, 0x2C bytes: +0x10 0x06, +0x11 0x07, +0x14 0, +0x18 process id, +0x1C 10, +0x20 the
title ID. 0x80802002 (no such application) gives 0x30012.

### 0x04 and 0x08: kill

- **0x04, by process id**: +0x14 u32 pid. Pid 0 or 0xFFFFFFFF gives 0x3000A. The pid must be
  among the up to 16 processes listed by `SceProcessmgrForKernel_EFFF2975(3, …)` (0x10005
  excluded), else 0x30012, and `SceSblACMgrForDriver_4CBD6156(pid)` must return 1, else 0x30026.
  Then `ksceAppMgrKillProcess(pid)`. Reply 0x05, 0x1C bytes: +0x14 0, +0x18 pid.
- **0x08, by title ID**: the request layout of 0x06. `SceAppMgrForDriver_21BE167A` finds the pid
  (for NPXS19999 the 4CBD6156 check applies), then `SceAppMgrForDriver_0C5D65F1(title)`. Reply
  0x09, laid out like 0x07.

### Notices

LOADP's process handler sends a notice for every process, not only those it started. All have
+0x10 = 0.

| Opcode | Size | Body |
|---|---|---|
| 0x80 | 0x24 | created: +0x14 pid (0xFFFFFFFF from the launch paths), +0x18 the handler's second argument (the pid from the launch paths), +0x1C u64 time |
| 0x81 | 0x24 | exited: +0x14 pid, +0x18 the handler's second argument, probably the exit status, +0x1C u64 time |
| 0x82 | 0x20 | killed: +0x14 pid, +0x18 u64 time |
| 0x83 | 0x1C + padded length | +0x14 u32, +0x18 length, +0x1C text of at most 0xFF bytes |
| 0x84 | 0x24 | +0x14 pid, +0x18 u64 time, +0x20 u32 |
| 0x85 | 0x28 | +0x14 pid, +0x18 u64 time, +0x20 u32, +0x24 mapped result |
| 0x90 | 0x90 + name + extra | module loaded: +0x14 pid, +0x18 module id, +0x1C u64 time, the module description, +0x88 name length, +0x8C name |
| 0x91 | 0x24 | module unloaded: +0x14 pid, +0x18 module id, +0x1C u64 time |

Notices are dropped while the protocol is not open, so a host that wants 0x81 keeps LOADP open.
A program's console output does not come through LOADP but through TTYP, which sends its own
process-exit notice (see [TTY consoles](README.md#tty-consoles)).

### Sequence for a host

1. DCMP 0/0, then wait for the 2/1 of 0x24000; if its status lacks bit 1, send 0/4 {0x24000}.
2. Send 0x00 (path, arguments, a zeroed 0x814-byte option block, flags 0) or 0x06 (title ID).
3. Wait for reply 0x01 or 0x07: result at +0x14, process id at +0x18. Send nothing else
   meanwhile.
4. Watch for notice 0x81 or 0x82 with that process id. To stop the program, send 0x04 {pid} or
   0x08 {title ID}.

## Other opcodes

| Opcode | Function |
|---|---|
| 0x10 | load a module: +0x10 flags (bit 1 picks load flags 0x50000 over 0x40000), +0x14 pid, +0x18 path length, +0x1C path. Pid 0 or 0xFFFFFFFF means the kernel, which needs `SceQafMgrForDriver_382C71E8()` non-zero and uses `ksceKernelLoadModule`; otherwise `ksceKernelLoadModuleForPid`, with the path rules of 0x00. Reply 0x11 describes the module like reply 0x01, module id at +0x1C |
| 0x12 | start a module: +0x14 pid, +0x18 module id, +0x1C argument count, +0x20 NUL-terminated arguments each padded to 4; `ksceKernelStartModuleForPid` or `ksceKernelStartModule`. Reply 0x13 {0, pid, module id}; notice 0x91 follows when the start result is 1 |
| 0x14 | stop a module, same layout; reply 0x15 |
| 0x16 | unload a module: +0x14 pid, +0x18 module id; reply 0x17, then notice 0x91 |
| 0x20, 0x22, 0x24, 0x26 | `SceAppMgrForDriver_3B4F305B(1 to 4, title)`, which sends SceAppMgr event 0x13 with that sub-code and the title to the shell and waits. The title is {+0x14 length, +0x18 bytes}, or "NPXS10998" when the packet is 0x14 bytes or the title is all zero. The packet must be 0x14 or at least 0x24 bytes, else result 9. Replies 0x21–0x27 are short |
| 0x30 | `vs0:app/NPXS10082/spawn.self -budget mini <text>` with {+0x14 length, +0x18 text}; reply 0x31 {0, pid} |
| 0x32 | `spawn.self -budget mini -uninstall <text>`; reply 0x33 |
| 0x34 | `vs0:app/NPXS10103/ds4_pairing.self`, PlayStation TV only; reply 0x35 |
| 0x36 | `spawn.self -budget mini -sd-import <text> [-u 0xNN]` or `-raw-sd-import <text>`, chosen by +0x14 & 3; reply 0x37 |
| 0x38 | `spawn.self -budget mini -sd-format <title> [-a \| -u 0xNN]` or `-raw-sd-format`, chosen by +0x14 & 7; reply 0x39 |

Opcodes 0x30–0x38 allow one helper at a time (result 4 otherwise) and remember its process id;
when it exits or is killed, LOADP forgets it and calls `SceDeci4pDfMgrForDebugger_D0CCF840`. They
are probably the package and SD-card commands of `psp2ctrl`.
