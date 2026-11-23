# DBGP: debugger sessions and core dumps

DBGP is the DECI4p protocol of the debugger. `SceDeci4pDbgp` (`deci4p_dbgp`) attaches to
processes, reads and writes threads, registers and memory, lists modules, and writes core dumps.
This page describes firmware 3.65 and covers sessions, attach and the core dump in detail; the
thread, memory and module groups are listed. The packet header and DCMP are in
[DECI4p](README.md).

## Core dumps in development mode

In Development Mode the kernel writes no core file when an application crashes unless the
setting "Forced Dump on Devmode" is on (registry `/CONFIG/COREDUMP/force_dump_on_devmode`, off by
default; RegMgr's default table does not contain the key, only `enable_coredump` and
`behave_cex_on_devkit` under `/CONFIG/COREDUMP/`). SceAppMgr's crash handler reads it. Without it
the application stays debug-suspended (process state 0x11, SceAppMgr state 0x700), and every
later launch fails with 0x80802025 until the process is killed. The host writes the dump with
`pdump` (Target Manager's `InitiateCoredump`), which needs the process attached and stopped, and
then kills it.

## Registration and sessions

- `module_start` registers protocol 0x20000 only with DIP switch 0xC2 set: version 0x01001601,
  limit 0x01000300, flags 0x201 with 0xC3 clear (USB unit) or 0x101. It registers a sysroot
  debugger handler table and creates session 0, for pid 0.
- A **session** is a 0x4344-byte block with its own thread, 0x33000 bytes of buffers (memory
  type 0x10F0D006) and an event flag, bound to one process id. There are at most 16.
- On receive DBGP reads the first 0x14 bytes, then the word at +0x14 if the packet is longer than
  0x17 bytes. Groups 0x20 and 0x30 always go to session 0; any other group goes to the session of
  the process id at +0x14, or to session 0.

## Packet layout

| Offset | Size | Request | Reply |
|---|---|---|---|
| +0x10 | 1 | 1 | 1 |
| +0x11 | 1 | group | group |
| +0x12 | 1 | opcode | opcode + 1; notices have their own |
| +0x13 | 1 | tag | the request's tag; 0 in notices |
| +0x14 | 4 | process id | 0 |
| +0x18 | 4 | per opcode | result: 0 or an error |
| +0x1C | | arguments | body |

A request shorter than its handler expects gets error 9, an unknown opcode error 8. The process
checks answer:

| Error | Meaning |
|---|---|
| 0x20011 | no such process, or pid 0x10005 |
| 0x20050 | process not stopped (process status bit 4 clear) |
| 0x20051 | this session is not attached to the process |
| 0x20052 | already attached |
| 0x20053 | not debuggable (`SceSblACMgrForDriver_4CBD6156`) |

## Groups

| Group | Opcodes |
|---|---|
| 0x10, threads and registers | 0x00 version (reply 0x38 bytes, +0x34 = 0x03650011), 0x04/0x06 get/set registers, 0x10, 0x12, 0x30–0x34, 0x48–0x4C; notices 0xC0–0xD5 |
| 0x20, processes | 0x00 process list, 0x10 attach, 0x12 detach, 0x20–0x26, 0x30, 0x32, 0x40 |
| 0x30, memory | 0x00, 0x02, 0x10–0x16, 0x20, 0x30, 0x32; notices 0x31, 0x33 |
| 0x40, modules | 0x00 module list, 0x02 metadata, 0x10 library list |
| 0x60 | 0x02 |
| 0x70 | 0x00–0x0A |
| 0x80, core dump | 0x00 dump, 0x02 (`SceSysrootForDriver_80FBC69D`, probably cancel); notices 0x20, 0x22 |

### 0x20/0x10, attach

+0x14 process id, +0x18 session flags (optional; bit 2 enables event 6). Creates the process's
session, registers it with `SceUlobjMgr` and replies 0x11 with no body.

### 0x20/0x12, detach

+0x14 process id, +0x18 0. Needs the attached session, else 0x20051. Replies 0x13.

### 0x80/0x00, core dump

Sent to the attached session with the process stopped.

| Offset | Field |
|---|---|
| +0x14 | process id |
| +0x18 | 0 |
| +0x1C | destination: 0 default order, 1 `host0:`, 2 `ux0:data`, 10 a host path |
| +0x20 | path length |
| +0x24 | path, padded to 4; empty lets `SceCoredump` name the file `psp2core-…` |
| then | optional level: 0 full (mask 0x1EF0), 1 mini (0xF); left out, the Dump Level setting applies |

DBGP calls `ksceKernelSysrootCoredumpTrigger(pid, …)` and replies 0x01 with +0x1C the process id
and +0x20 the trigger's result, the dump id. Notices from the dump's callbacks follow:

| Notice | Body |
|---|---|
| 0x80/0x22, progress | +0x1C process id, +0x20 dump id, +0x24 percent |
| 0x80/0x20, done | +0x1C process id, +0x20 dump id, +0x24 (path length rounded up to 4) + 0xC, +0x28 status (0; 0x200E1 failed; 0x200E2 for 0x8001008C), +0x2C path length, +0x30 path |

A full sequence is attach, dump, detach, then kill the process (through [LOADP](loadp.md)
opcode 0x04). Dumping a crashed application to `host0:` this way takes about 0.2 s; the progress
notices advance in steps of 5 percent, and the file is named like
`host0:psp2core-<number>-0x<id>-<name>.psp2dmp`.
