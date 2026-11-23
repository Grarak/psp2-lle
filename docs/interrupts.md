# Interrupts

How the PlayStation Vita's interrupts are wired and how firmware 3.65 handles them: the Cortex-A9
GIC, the split between the secure and non-secure worlds, the kernel's dispatcher, the software
interrupts the scheduler uses between cores, the per-CPU VFP exception banks, and a table of the
interrupt IDs in use.

## Summary

- **One GIC, in the MPCore region at 0x1A000000.** The CPU interface is at 0x1A000100 and the
  distributor at 0x1A001000. SceKernelIntrMgr maps both and is the only non-secure module that
  programs them.
- **Ten interrupts and the block 96–111 are secure.** The secure kernel loader marks them group 0;
  everything else is non-secure. FIQs are taken in the secure world.
- **Cores signal each other with GIC software interrupts.** The scheduler uses SGI 2 to hand a
  core work and SGI 7 to park every other core while it changes global state.
- **A handler keeps its interrupt by returning -1.** Any other return value makes the dispatcher
  disable that shared peripheral interrupt.
- **0xE3320000 is not an interrupt controller.** It holds one VFP/NEON exception capture bank per
  CPU, with interrupts 36–39.

## The GIC

SceKernelIntrMgr's `module_start` maps 0x2000 bytes at 0x1A000000 and initialises the GIC: CPU
interface control 0, every enable cleared, then CPU interface control 1 and distributor control 1.

| Operation | Register |
|---|---|
| `ksceKernelEnableIntr` | GICD_ISENABLER, 0x1A001100 + (id / 32) × 4; refuses ids below 16 |
| `ksceKernelDisableIntr` | GICD_ICENABLER, 0x1A001180 + … |
| pending test and clear (kernel exports) | GICD_ISPENDR (+0x200), GICD_ICPENDR (+0x280) |
| `ksceKernelTriggerSGI` | GICD_SGIR, 0x1A001F00 |

The developer wiki notes that the GIC implements priority bits 7:1, 128 levels.
`ksceKernelSetIntrTargetCpu` accepts a CPU mask in bits 0–8 or in bits 16–24.

### Secure interrupts

The secure kernel loader marks these group 0 (secure); all others are group 1:

| ID | Name | Owner |
|---|---|---|
| 11 | ScePervasive | SceDriverTzs |
| 33 | SceBusErrorSecure | SceKernelBusError |
| 34 | SceEmcTop | SceDriverTzs |
| 96–111 | (never seen in use) | |
| 135 | SceTimerForUsleep | the secure SceKernelIntrMgr |
| 200 | SceSblSmSchedCry2Arm0 | SceSblSmsched |
| 201–203 | SceSblSmSchedCry2Arm123 | SceSblSmsched |

After the secure boot the Secure Configuration Register is 0x4, FIQ to the monitor and AW and FW
clear; NSKBL runs with 0x5. NSKBL leaves its FIQ stack pointer at 0 because it can never take an
FIQ. ([Security](security/README.md))

### Exception entry

On every kernel exception entry the kernel sets DACR to 0x15450000 (0xFFFF0000 for syscalls
0x100–0xFFF), CPACR to 0xF00000, FPEXC to 0x40000000 and FPSCR to 0, and clears TPIDRPRW,
CONTEXTIDR and TPIDRURO as the developer wiki records. The entry code also writes 0x87 to this
CPU's VFP exception bank (below).

### The dispatcher

The interrupt entry reads GICC_IAR (GICC +0x0C), rejects ids above 255 and unregistered vectors,
and calls the registered handler with its argument. Then:

- a return value of -1 keeps the interrupt enabled;
- for an SGI or PPI (id ≤ 31) nothing more happens;
- for any other id the dispatcher writes the id's bit to GICD_ICENABLER: the interrupt is
  **disabled** until a driver enables it again;
- in every case it writes GICC_EOIR (GICC +0x10).

A driver that returns anything but -1 from its handler therefore gets one interrupt only.

## Software interrupts between cores

`ksceKernelTriggerSGI(id, filter, target)` (`SceIntrmgrForDriver` NID 0x29F62500) checks id ≤ 15
(else 0x80027102) and filter ≤ 2 (else 0x80027106). With filter 0 the target is a CPU list, in
the low nibble or in bits 16–19 (an empty list fails with 0x80027105), and the write is `id |
mask << 16`; otherwise it writes `id | filter << 24`. SGIs are always enabled in the GIC: drivers
only register handlers for them, and `ksceKernelEnableIntr` refuses them.

| SGI | Name | Priority | Role |
|---|---|---|---|
| 2 | SceThreadmgrSGI | 0x30 | the scheduler's per-CPU request queue |
| 7 | SceThreadmgrSGILow | 0x50 | holds the other cores while one changes global state |
| 8 | (subinterrupt 5: SceTouchVblank) | | touch sampling on the vertical blank |
| 15 | SceUsbMass | 208 | storage insert and remove (subinterrupts 0 and 1) |

**SGI 2.** Each CPU has a request list in ThreadMgr's per-CPU data. A core that wants another
core to act — make a thread runnable, change its priority or affinity, signal an event — pushes a
request onto that core's list with a compare-and-swap and sends SGI 2 to it only when the list
was empty, so requests coalesce. The handler swaps out the CPU's flag word, acts on its bits
(reschedule, preempt, ...), then pops and dispatches every request (26 request types). Work
queues reach other cores this way: `ksceKernelEnqueueWorkQueue` links a work item into the
queue's priority-ordered list and signals its semaphore, and waking a worker that lives on
another core ends in SGI 2.

**SGI 7.** The sender sets a global flag to 4 and sends SGI 7 to every other core. Each target's
handler loops on WFE while the flag is 4. When the sender is done it clears the flag, issues DSB
and SEV, and the others return.

**Idle.** SceLowio's idle routine runs WFI with interrupts masked; a pending interrupt aimed at
the core, SGI 2 included, wakes it. The last core to go idle also programs a ScePervasiveGate
register pair (7, then 1 to the first word, 8 to the second) to enter a low-power state, and
restores the saved pair when it wakes.

## VFP exception banks

`SceVfpIntRegs` at 0xE3320000: four 0x1000-byte banks, bank n for CPU n. SceExcpMgr maps them
and stores each CPU's bank address at VBAR +0x24 in that CPU's vector page; at boot it writes 1
to each bank's +0x100.

| Offset | Access | Meaning |
|---|---|---|
| +0x000 | write | exception trap control: 0x87 on every kernel exception entry, the incoming thread's saved value on a context switch. It is per-thread state |
| +0x004 | read | "VFP 1STISR", the first latched exception status |
| +0x100 | read | status; bits 12:8 are a 5-bit index |
| +0x100 | write | 1 acknowledges and clears; written on every exception return |
| +0x200–+0x3FF | read | the captured NEON register file, d0–d31 |

The banks raise interrupts 36–39, `SceThreadmgrVfpException0`–`3`, each targeted at its own CPU
(mask 1, 2, 4, 8); ThreadMgr registers them with priority 16 and enables them again on resume.
The handler is a crash report: it copies the 512-byte capture, prints "[ VFP/NEON exception
occured ]" with the core and the first status, dumps the registers and stops.

## GPIO gate interrupts

Each GPIO controller has five gates, each an interrupt. SceLowio registers all ten with one
handler that maps the interrupt back to its gate, reads the gate's status masked by its enable
mask and calls the callback of each pending pin in turn.

| ID | Name | Priority |
|---|---|---|
| 248–252 | SceGpio0Gate0–4 | 0x50, 0x70, 0xA0, 0xC0, 0xD0 |
| 253, 254 | SceGpio1Gate0–1 | 0x50, 0x70 |
| 49–51 | SceGpio1Gate2–4 | 0xA0, 0xC0, 0xD0 |

SceSyscon uses SceGpio0Gate0: it steers interrupt 248's target to CPU 3 around suspend and back
to all cores afterwards ([Syscon](syscon.md)).

## Interrupt IDs

| ID | Name | Source |
|---|---|---|
| 2, 7 | SceThreadmgrSGI, SceThreadmgrSGILow | ThreadMgr |
| 11 | ScePervasive | secure |
| 15 | SceUsbMass | SceSdstor |
| 32 | bus error | SceKernelBusError |
| 33 | SceBusErrorSecure | secure |
| 34 | SceEmcTop | secure, the CDRAM controller |
| 36–39 | SceThreadmgrVfpException0–3 | the VFP exception banks |
| 49–51 | SceGpio1Gate2–4 | SceLowio |
| 52 | SceGpuLisr | the SGX |
| 60, 61 | SceMsifIns, SceMsifSmshc | the memory card interface |
| 112–119 | SceDmacmgrDmac0Ch0 … Dmac3Ch1 | DMAC0–3, two channels each |
| 120–123 | SceDmacmgrDmac4Gate0–3 | DMAC4, target CPU 3 |
| 124, 125 | DMAC5 | |
| 126, 127 | DMAC6 | DevKit only |
| 128–134 | SceSystimerWordTimer0–6 | |
| 135 | SceTimerForUsleep | secure |
| 136–140 | SceSystimerLongrangeTimer0–4 | |
| 141 | SceThreadmgrTimer | the system time |
| 142, 143 | SceI2c0, SceI2c1 | |
| 145–156, 164, 165, 170, 171 | USB | |
| 160, 162 | CSI0, CSI1 | |
| 166, 168 | CIF0, CIF1 | |
| 176–179, 184 | debug SDIO | DevKit only |
| 193, 194, 196 | I2S0, I2S1, I2S2 | |
| 200–203 | SceSblSmSchedCry2Arm0, Cry2Arm123 | secure |
| 204–207 | SceIftu0a, 0b, 1a, 1b | registered, not enabled |
| 210 | SceDsi1 (subinterrupt 1: SceDisplayVbStartHDMI) | |
| 213 | SceDsi0 (subinterrupt 1: SceDisplayVbStartMainLCD) | |
| 220–223 | SceSdif0–3 | |
| 225 | SceUart1 | SceDeci4pSDfCtl |
| 230 | SceUart6 | SceDeci4pSCTtyp |
| 244 | the performance analyser | |
| 248–254 | SceGpio0Gate0–4, SceGpio1Gate0–1 | SceLowio |
| 255 | SceIftu2 | SceLowio |

Shared interrupts carry subinterrupts. SceSdstor's card insert and remove are subinterrupts 0 and
1 of 221 (the game card), 60 (the memory card) and SGI 15; 222's subinterrupts 2 and 3 are
`SceWlanBtRobinWlan` and `SceBtIntr`.
