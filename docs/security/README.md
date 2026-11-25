# Security

How the PlayStation Vita protects itself: the Cmep (F00D) security processor that is the root of
trust, the ARM TrustZone secure world that marshals requests to it, the secure monitor and its SMC
interface, and the kernel services built on top. Traced on firmware 3.60 and 3.65, on a DevKit and
on a retail PCH-1000, and cross-checked against the PS Vita developer wiki.

| Page | Content |
|---|---|
| [Cmep / F00D](cmep.md) | the security processor: SRAM map, boot chain, mailbox, crypto engines and the keyring |
| [Secure module scheduler](smsched.md) | `SceSblSmschedProxy` / `SceSblSsSmComm`, the mailbox protocol, and the secure modules with their commands |
| [SceSblSsMgr](ssmgr.md) | the security services the kernel exposes, the RNG, and Syscon NVS and secure NVS |
| [NPDRM](npdrm.md) | the licence format (rif), activation (act.dat), and the checks `SceNpDrm` applies |
| [Core-dump containers](coredump.md) | the SCECAF format a crash dump is encrypted into |

## Summary

- **The root of trust is the Cmep, not the ARM.** A Toshiba MeP core inside the SoC runs first,
  builds the keyring, and releases the ARM cores from reset. The ARM's TrustZone secure world
  exists mainly to pass requests to the Cmep; the real security operations run there
  ([Cmep](cmep.md)).
- **Two worlds on the ARM.** The secure kernel boot loader (SKBL) runs in the secure world and
  hands all four cores to the non-secure kernel boot loader (NSKBL) at 0x51000000. The secure
  world stays resident afterwards and answers the non-secure kernel over SMC ([Boot](../boot/README.md)).
- **One monitor entry, one function register.** The non-secure side calls the secure monitor with
  `smc #0` and the function number in r12, arguments in r0 to r3, result in r0.
- **One mailbox to the Cmep.** Everything that needs the security processor goes through a single
  shared-memory mailbox served by the secure-module scheduler. NSKBL and the kernel speak the same
  protocol over the same mailbox ([Secure module scheduler](smsched.md)).

## The two worlds

The ARM cores run in TrustZone secure and non-secure states. The SKBL, the TrustZone kernel and
the secure modules it loads run in the secure world; the kernel, its drivers and all applications
run in the non-secure world. Secure DRAM is 0x40000000 for 2 MiB (3 MiB before firmware 3.52) and
is unreachable from the non-secure world: the SKBL and the TrustZone kernel live there. The
Cmep's own register window, 0xE0000000 to 0xE00FFFFF, is secure-only; a non-secure access reads 0
and is ignored.

The secure configuration register ends up as SCR = 0x00000004 after the hand-off: the NS bit is
set so the cores run non-secure, FIQ is routed to Monitor mode, and the AW and FW bits are clear.
FIQs are therefore handled in the secure state.

## The secure monitor

NSKBL and the kernel reach the secure world with `smc #0`. The caller places arguments in r0 to
r3 and the function id in r12; the monitor returns a value in r0. The non-secure kernel's SMC stub
reads the id from a stack slot; the fixed-id early stubs encode the id directly.

The monitor's vector sits at MVBAR + 8. Its dispatcher routes function ids below 0x100 through a
fixed table and ids 0x100 to 0x4FF through a table of registered handlers; the secure interrupt
manager installs that dispatcher during secure-module startup. Negative return values are SCE
facility 0x800F error codes; 0x800F042B ("busy / not ready") is the one the non-secure side
retries rather than treats as fatal.

## What the secure world leaves for NSKBL

Before NSKBL runs, the secure boot chain has already prepared the state it depends on:

- **KBL parameters** at physical 0x40200100 (the canonical secure copy is at 0x40073570, 0x200
  bytes). NSKBL reads the DIP switches, QA flags, product code and hardware information from them
  ([Console types](../console-types.md)).
- **Processor state:** the cores enter the non-secure world in Supervisor mode with the MMU off.
- **VBAR and MVBAR** are set; NSKBL installs its own VBAR early.
- **The GIC** is programmed by the SKBL: interrupts 11, 33, 34, 96 to 111, 135 and 200 to 203 are
  Secure and everything else is Non-secure. NSKBL never programs the GIC itself.
- **Pervasive access windows** are opened through the secure monitor (SMC 0x104, 0x105, 0x106
  below), the TrustZone address-filter programming for the pervasive bus.
- **The keyring** is filled by the Cmep's loaders ([Cmep](cmep.md#the-keyring)).

## SMC functions

Two groups of SMC functions exist. The scheduler mailbox (0x12D to 0x13C) is the path to the Cmep
and is described in [Secure module scheduler](smsched.md). The rest are direct secure services:

| Function | Effect |
|---|---|
| 0x101 | register the shared mailbox memory (physical address, size, virtual address, size) |
| 0x103 | reset / init notify, the first call NSKBL makes; also where the GIC state is installed |
| 0x104 | write `ScePervasiveMisc` +0xB0: pervasive access modes |
| 0x105 | write `ScePervasiveMisc` +0xB4: TAS access modes |
| 0x106 | write `ScePervasive2` +0xFC0: Pervasive2 access modes |
| 0x10C | copy a block of bus registers into shared memory |
| 0x110 | `smc_bus_set_state(bus, command)`: command 0 stop, 1 start, 2 LCD DMAC init. Bus 0 is the GPU power domain, bus 1 the wake-up enumerator, bus 2 the PSP-emulation / Venezia block |
| 0x113 | switch a DMAC's clock gate: r0 the gate register (ScePervasiveGate +0x50 + 4n), r1 on or off; SceLowio's DMAC gate functions. From a bare-metal payload with the MMU off it returns 1 and the register still reads 0 |
| 0x114 | set a secure clock selector (main bus and the GPU crossbar) |
| 0x117 | initialise the CDRAM (EmcTop) controller |
| 0x11A | `smc_set_power_mode`: reboot, hibernate, and the cold-reset / power-off Syscon sequence |
| 0x11B | the clock-switch isolation mask on `SceGrab`, polled until the bus masters are idle |
| 0x122 | address-space context notify: the secure world is told of a TTBR0 / ASID change when the non-secure kernel switches contexts, to keep the monitor's shadow tables coherent |
| 0x168 / 0x169 | write `+0x100` / `+0x104` on every DMA controller |

The scheduler mailbox functions are 0x12D (Invoke), 0x12E (Wait), 0x12F (GetStatus), 0x130
(ChangeF00DStatus), 0x133 (CallFunc), 0x134 (GetCommandF00DRegister), 0x135, 0x136 (WriteCry2Arm),
0x137 (ReadCry2Arm), 0x138 and 0x139 (enable / disable a Cry2Arm interrupt), 0x13A (acknowledge a
completion), 0x13B (Uninitialize) and 0x13C (ExecuteF00DCommand). They are detailed in
[Secure module scheduler](smsched.md). 0x12F takes its arguments unvalidated and reads eight bytes
from a secure-world address into shared memory: the developer wiki lists it as an 8-byte arbitrary
read.
