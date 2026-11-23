# Boot

How the PS Vita starts, from reset to the home screen, as firmware 3.60 and 3.65 do it on a
DevKit and on a retail PCH-1000: the secure loaders, the secure kernel boot loader (SKBL), the
non-secure kernel boot loader (NSKBL), the kernel and its boot script, and SceShell. It also
covers resume from suspend and how a failed boot stops.

| Page | Content |
|---|---|
| [KBL parameters](kbl-param.md) | the block the secure loaders leave for the non-secure kernel |
| [Corelock](corelock.md) | SceKernelCorelock, the four-core barrier the loaders and the kernel use |
| [First boot](first-boot.md) | what the firmware needs on storage, in the registry and in Syscon's NVS, and the errors it shows |
| [Retail](retail.md) | what differs when a retail PCH-1000 boots 3.60 and 3.65 |
| [Ensō](enso.md) | how Ensō ex installs into the boot area and hooks NSKBL |

The console identities, DIP switches and QA flags the boot reads are described in
[Console types](../console-types.md); the DevKit's CP board, which fills the DIP switches and
powers the Vita on, in [DevKit CP board](../devkit/cp-board.md).

## Summary

- **Secure first, then non-secure.** The Cmep's loaders and the secure kernel prepare a keyring
  and the KBL parameters. The ARM cores then run the SKBL in the secure world, which hands all
  four cores to NSKBL at 0x51000000 in the non-secure world, in Supervisor mode with IRQs masked.
- **The four cores move together.** NSKBL brackets every stage of its boot with SceKernelCorelock,
  which runs each core's share of a stage in core order and releases all four at once. The SKBL
  and the kernel carry the same barrier ([Corelock](corelock.md)).
- **NSKBL reads os0 itself.** It finds the active os0 entry in the eMMC's MBR and loads
  `os0:psp2bootconfig.skprx` from that FAT volume. This is the hook Ensō uses ([Ensō](enso.md)).
- **A boot script starts the shell.** The kernel loads the remaining modules from the boot
  configuration script and ends by spawning SceShell, which reports through vshbridge when it is
  ready ([Console types](../console-types.md#the-retail-shell-when-idle)).
- **A resume re-enters at address 0.** On a resume the SKBL restores its saved state and enters
  each core in the non-secure world at the low alias of scratchpad RAM, where a trampoline
  restores the kernel's MMU state.

## Stages

| Stage | Processor and world | Location | Hands on |
|---|---|---|---|
| First Loader, Second Loader, secure kernel | Cmep | | the keyring, the KBL parameters with DIP switches and QA flags |
| SKBL (`kernel_boot_loader.self`) | ARM, secure | code at 0x40020000, data at 0x40057400 (3.65) | all four cores in the non-secure world at 0x51000000 |
| NSKBL | ARM, non-secure, MMU off | 0x51000000 | `os0:psp2bootconfig.skprx` and the base kernel |
| Kernel | ARM, non-secure | | the boot script's modules and SceShell |
| SceShell | ARM, user | | the home screen, or Initial Setup on a first boot |

On the UART console, the line `model: VITA` comes before the SKBL's barrier stages. NSKBL's
barrier stages run between a dump of the KBL parameters and the line that reports
`ScePsp2BootConfig` loaded. From then on the kernel prints a line as each module starts, such as
`[SceKernelThreadMgr]: Starting... OK`.

## The secure loaders

Before the ARM cores run, the Cmep's loaders fill the keyring that the secure kernel and the secure
modules read, and the KBL parameters that the ARM side reads. Second Loader copies the DIP switch
block from the Syscon scratchpad into the KBL parameters at every boot
([Console types](../console-types.md#dip-switches)). The slots the secure world fills, among them
the console product code (0x509), the secure system version (0x50E), the DIP switch block (0x510),
the main DRAM size (0x513) and the console's secure-NVS keys, are tabulated in
[the keyring](../security/cmep.md#the-keyring).

The full layout of the KBL parameters is in [KBL parameters](kbl-param.md). For the boot, they
carry, besides the fields listed in [Console types](../console-types.md#qa-flags):

| Field | Content |
|---|---|
| +0x6C bit 17, +0xC4 bit 7 | read by the SKBL to tell a resume from a cold boot |
| +0xD4 | hardware information (0x00416000 on the DevKit examined, 0x00406000 on a PCH-1000), returned by `ksceSysrootGetHardwareInfo` |
| usable main DRAM | 0x3FE00000 on a DevKit, 0x1FE00000 on retail: the total less the 2 MiB secure carve-out |

**Version check.** The secure kernel accepts only its own secure system version, held in keyring
slot 0x50E, before the boot can continue; the mailbox handshake that enforces it is in
[the Cmep mailbox](../security/cmep.md#the-mailbox-0xe0000000). The KBL parameters carry the
firmware version as well, and so does the SKBL SELF's application info (0x0000036000000000 on 3.60).

## SKBL

The secure kernel boot loader runs on the ARM cores in the secure world. Its code segment loads
at 0x40020000; its data segment at 0x40057400 on 3.65 and at 0x40057100 on 3.60. The SELF's
program headers give the placement.

**Reset entry.** Cores 1 to 3 wait in a single WFE. Core 0 reads KBL parameter +0xC4 bit 7 and
+0x6C bit 17:

- on a cold boot it saves the 0x70 bytes at 0x40057400 to 0x40057470 and clears the flag word at
  0x40057400;
- on a resume it copies the saved 0x70 bytes from 0x40057470 back over 0x40057400 and sets the
  word at 0x40057400 to 0x10.

The saved area holds the SKBL's own corelock among other state. Only then does core 0 send SEV,
and all four cores enter the SKBL's main routine, whose stages use that corelock.

**Memory.** The SKBL reads the Pervasive revision word. With bit 31 set (a SoC without the
DevKit's second LPDDR2 bank; the documented DevKit value is 0x00000042) it clears DIP switch
0xD2. With 0xD2 still set, core 0 initialises the LPDDR2 controller at 0xE5888000, on a cold boot
and on a resume: it writes the timing and configuration registers from +0x000 to +0x260, writes 1
to +0x00 and to +0x08, and waits until +0x20 reads 0x11. The 512 MiB SUB bank's window is at
0x80000000. [Retail](retail.md#memory) lists the resulting memory sizes.

**Devices.** The SKBL opens Pervasive gate and reset pairs according to the DIP switches
([Console types](../console-types.md#devices)).

**Progress codes.** The SKBL writes progress codes to GPIO0 (0xE20A0000): 0x80, 0x84 and 0x85,
then 0x86 and 0x87 repeatedly through its barrier stages, and 0x89 as each core leaves.

**Exit.** Each core passes a final corelock barrier, writes progress code 0x89, and enters
Monitor mode with IRQ and FIQ masked. There it sets SCR.NS and returns with RFE to 0x51000000
with CPSR 0x93: Supervisor mode, IRQ masked, FIQ not. Soon after, while core 0 runs NSKBL, the
secure world removes the SKBL region from its own translation table (TTBR0 0x40108000): the
first-level entry for 0x40000000 becomes a fault entry (0x1E0), and the exit code and the SKBL's
vectors are gone. On hardware the four cores leave within nanoseconds of the barrier, and the
firmware relies on that.

### The secure world after the hand-off

The secure world stays resident and serves the non-secure kernel's SMCs; its code includes
routines from the SKBL image. During the DevKit boot, while ScePamgr starts and moves its thread to
each core in turn to program that core's PMCR, other cores run two of its services:

- **Pervasive Misc commands.** Misc +0x54, +0x58, +0x5C and +0x60 (0xE3100054 to 0xE3100060) take
  a command in bit 0. Under a secure lock the routine writes 1, waits until the hardware clears
  bit 0, waits for its completion bit in Misc +0xC0 (bit 1 for +0x54, 2 for +0x58, 3 for +0x5C,
  4 for +0x60), writes that bit back to clear it, and waits until it reads clear. What the four
  operations do is not known. The developer wiki describes +0x54 and +0x58 as single-bit registers
  and +0xC0 as event status set by the hardware and cleared by writing 1.
- **Secure delay.** The secure world times its waits with word timer 7 at 0xE20BE000. The control
  word 0xDD00000D divides the 222 MHz input by 222 (the top byte, 0xDD) for 1 MHz. Each waiter has
  an absolute deadline in counter ticks (200,000 in the wait during ScePamgr's start). The
  interrupt handler stops the timer, acknowledges the status, reads the counter, releases every
  waiter whose deadline is below it and re-arms for the rest. In this mode the counter keeps counting through a compare
  match; bit 4 of the control word, set in the periodic mode (…0x1D), makes it reload instead.
  That reading of bit 4 is inferred from these two uses.

## NSKBL

NSKBL runs at 0x51000000 in the non-secure world. On 3.65 it is the same image on a DevKit and on
retail.

**Vectors.** The first eight words are the vector table, each loading the PC from a literal pool:
reset, undefined instruction, SVC, prefetch abort, data abort, the reserved entry (which goes to
reset), IRQ and FIQ. Each exception handler saves the registers it uses, passes the return
address to its handler routine, clears the exclusive monitor and returns with the SPSR restored.

**Reset.** Every core runs the same sequence:

| Step | Action |
|---|---|
| 1 | mask IRQ and FIQ, clear the exclusive monitor |
| 2 | SCTLR = 0: MMU, caches, branch prediction, alignment checks, high vectors, TEX remap, access flag, Thumb and big-endian exceptions all off |
| 3 | invalidate the instruction caches (inner shareable, then local) and the branch predictor |
| 4 | invalidate the L1 data cache by set and way: 4 ways, 256 sets, 32-byte lines (32 KiB) |
| 5 | invalidate the TLBs (inner shareable, then local), TTBCR = 0 |
| 6 | set up the stacks below, with LR = 0 and SPSR = 0 in each mode |
| 7 | core 0 sends SEV; cores 1 to 3 wait in a single WFE |
| 8 | unmask asynchronous aborts and enter the main routine (Thumb), in System mode with IRQ and FIQ masked |

The core number comes from MPIDR bits 3:0. The stacks:

| Mode | Initial SP |
|---|---|
| Supervisor | 0x5102F100 − core × 0x400 |
| Undefined | 0x5102E100 − core × 0x400 |
| Abort | 0x5102E100 − core × 0x400 (the same as Undefined) |
| IRQ | 0x51030100 − core × 0x400 |
| FIQ | 0; r8 to r12 are set to 0xDEADBEEF |
| System | 0x5102D100 − core × 0x1000 |

**Secure calls.** NSKBL calls the secure monitor with SMC #0 and the function number in r12
(0x103, for example).

**Stages.** NSKBL's boot runs in about a dozen stages, each bracketed by a corelock Lock and
Unlock, so the four cores do their part of a stage one at a time in core order and then meet
again; several stages are empty ([Corelock](corelock.md)). It selects the usable main DRAM with
DIP switch 0xD2: 0x3FE00000 when it is set, 0x1FE00000 when it is clear. It reads the eMMC's MBR,
takes the active os0 partition, parses its FAT file system and loads `os0:psp2bootconfig.skprx`
(`ScePsp2BootConfig`), which starts the base kernel.

**Fatal errors.** When NSKBL fails, core 0 stops in a loop holding an error code and the other
cores remain in their WFE waits. A console identity the secure world cannot classify stops it
with 0x800F052A ([Retail](retail.md#identity)).

## The kernel

`ScePsp2BootConfig` starts the base kernel. SceSysmem carries its own copy of the corelock, and
all four cores meet in it while the kernel starts, for example just after SceKernelThreadMgr has
started. SceProcessmgr sets up the physical memory partitions; DIP switch 0x80 selects the
DevKit's 512 MiB game partition ([Retail](retail.md#memory)).

The boot configuration script, `os0:psp2config_vita.skprx` on a Vita, names the remaining modules
in order (`load` lines). It loads SceGpuEs4 and runs GpuEs4Init before it starts the shell with an
`appspawn` line. Ensō replaces the script with its own copy
([Ensō](enso.md#the-boot-configuration)).

## SceShell

SceShell checks the system package record in Syscon's secure NVS, loads its resources from vs0
and, on a first boot, runs Initial Setup. The requirements and the errors are in
[First boot](first-boot.md). When it is ready, SceShell reports once through vshbridge, which
prints `vshbridge : shell ready` on the kernel console. Timing and the idle shell's behaviour are
in [Console types](../console-types.md#the-retail-shell-when-idle).

## Resume

A resume starts from reset like a cold boot. The SKBL restores its saved data area and, on a
DevKit, re-initialises the LPDDR2 controller (above). It then enters each core in the non-secure
world at address 0, the low alias of the scratchpad RAM at 0x1F000000, where a trampoline
rebuilds the kernel's MMU state. Every core runs it:

| Step | Action |
|---|---|
| 1 | mask IRQ and FIQ, clear the exclusive monitor, continue in Thumb |
| 2 | MMU and caches off; invalidate the instruction cache and branch predictor; clean and invalidate the data cache by set and way |
| 3 | TLBIALLIS, the inner-shareable TLB invalidate |
| 4 | zero the 16 KiB temporary translation table at 0x1F004000 |
| 5 | write three section entries: 0x1F000000 to itself (entry 0x1F0 = 0x1F091402), 0xE2000000 to itself (entry 0xE20 = 0xE2090402), and 0x80000000 to 0x1F000000 (entry 0x800 = 0x1F091402) |
| 6 | TTBR0 = TTBR1 = 0x1F004042, TTBCR = 2, DACR = 0x55555555, CONTEXTIDR = 0xF7 |
| 7 | MMU, data cache and instruction cache on; continue at virtual 0x80000200, which is 0x1F000200 |
| 8 | load the resume context from 0x1F001010 and restore the kernel's TTBR0, TTBCR, VBAR and CONTEXTIDR |
| 9 | core 0 copies the data at 0x1F001800 and sends SEV; cores 1 to 3 wait in a single WFE |
| 10 | every core jumps to the resume function named in the context |

All four cores clear and rewrite the one temporary table. On hardware they run through it side
by side, and the firmware relies on that: a core that is through must not find the table cleared
under it.

## When the boot stops

- **NSKBL** stops on core 0 in a loop holding the error code ([above](#nskbl)).
- **A kernel exception** is reported by SceSysmem: it prints `*** Kernel %s Exception at CPU%d`,
  then `Stopped`, and loops with interrupts masked.
- **A fault while an exception is being saved** sends SceThreadMgr into a loop that branches to
  itself; every core ends there.
- **SceShell** shows a serious-system-error screen with an error code
  ([First boot](first-boot.md#errors)).
