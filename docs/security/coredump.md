# Core-dump containers

The encrypted container the PlayStation Vita writes a crash dump into, SCECAF. When a process or
the kernel crashes outside development mode, the firmware saves a core file in this format; the
nested captures inside it carry the frame buffers and a GPU register snapshot from the moment of
the crash. Where core dumps are written, and when they are suppressed, is in
[Console types](../console-types.md#firmware-behaviour) and [DBGP](../deci4p/dbgp.md); this page
describes the container itself. The keys and the crypto engine are in [Cmep](cmep.md).

## Summary

- **A core file is an encrypted, authenticated container.** Its payload is AES-128-CBC encrypted
  and every part is covered by an HMAC-SHA256.
- **Its key comes from the secure world.** The secure kernel loads the core-dump encryption key
  into a DMAC5 key-ring slot from a Cmep keyring slot; the record wrapping uses the portability
  secure module's shared keys.
- **It carries more than the ARM core.** Nested containers hold the two frame buffers and a GPU
  register snapshot taken at the crash.

## The container

A SCECAF container begins with a 48-byte header, followed by 64-byte section records and 48-byte
section-hash records; the last 32 bytes of the header region are the header's HMAC. The section
HMACs cover the ciphertext, and the payload is encrypted with AES-128-CBC. Standard core files
verify with ordinary HMAC-SHA256.

The keys are selected by id. The header and section HMAC keys are 32 bytes; the payload AES keys
are 16 bytes, with separate keys for debug-encrypted material. The portability secure module
(`encdec_w_portability`) unwraps the key records: it decrypts separate 32-byte records with its
portability class 2 keys and compares a marker in the first decrypted bytes. Standard material
uses six records; debug-encryption material uses two.

The core-dump encryption key itself is installed by the secure kernel: its `SetCoredumpEncryptKey`
command loads the key into DMAC5 key-ring slot 0x1B from Cmep keyring slot 0x51A
([Secure module scheduler](smsched.md#the-secure-kernels-own-commands)).

## What a core file contains

The decrypted payload is a gzip-compressed ARM ELF core. A retail core observed had 91 program
headers: 57 LOAD segments and 34 notes. A memory-block note declares the process's allocations
(the shader patcher heaps, the graphics parameter buffer, the command rings and the frame-buffer
allocation among them); those allocations are described by the note but are not all backed by a
LOAD segment, so some memory is named without being captured.

Two of the notes hold further SCECAF containers:

- **The frame buffers.** A note holds a nested container with two captures, each a 20-byte
  descriptor and a 960 by 544 image of 4-byte pixels. They are the crash-time contents of the two
  process frame buffers, compressed and encrypted with the debug AES key; their nested header
  declares one HMAC id but the writer uses another, and they verify with the debug key.
- **The GPU snapshot.** A note holds a serialized GPU register state, format version 0x10003: 266
  master registers, 399 registers across the four GPU cores, and 109 debug-multiplexer selections,
  behind a short descriptor.

## A kernel core file

A data or prefetch abort in a system call or kernel thread reboots the console; SceCrashDump
then spends about 100 s at the next boot writing `ux0:data/psp2core-SceKernelProcess.spsp2dmp`
(49 MB on a DevKit) and a 240-byte `crash_report.caf`. The container opens with the same keys as
a process core. Its ELF has five notes: COREFILE_INFO, SYSTEM_INFO, HW_INFO, BUILD_VER_INFO and
KERNEL_INFO, whose descriptor (after 12 bytes) is a second ELF core:

| Part of the inner ELF | Contents |
|---|---|
| note 0x1000 | firmware version, a page-table base, 48 bytes of wrapped key material |
| note 0x1001 | the physical addresses of the pages in the second LOAD |
| note 0x1100 | the last 4 KiB of the TTY, in plain text |
| note 0x1200 | the crash report, unencrypted 32-bit words, not text (below) |
| LOAD, 36 MiB | physical memory from 0x40200000 |
| LOAD | the pages note 0x1001 lists |

**The memory image stays encrypted** with the boot's session key (its bytes are uniform noise;
[Cmep](cmep.md) has the key's path), so stacks and data cannot be read. **The crash report is
enough to place a fault**: the three hash words the TTY's `*** Kernel DABT Exception at CPUn
<...>` line prints, then up to twenty return addresses found on the faulting stack, each as the
stack address that held it, the address, and the module's fingerprint and base (the fingerprint
is a word found in the module's decrypted ELF, which names the module); then r0-r12, sp, lr, pc,
the status registers with DFSR and DFAR (a second report: DFAR equal to the r3 the faulting
`ldr r3, [r3]` used), and one module by name with its fingerprint and base
(the module whose system call the thread was in, in the one report read).

Outside development mode, after writing the file, SceShell shows "Saved Core File" with the path
and keeps the crashed process until the dialog is closed
([Console types](../console-types.md#firmware-behaviour)).
