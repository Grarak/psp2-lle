# Kernel exceptions and syscalls

How firmware 3.65's kernel takes exceptions: the handler chains SceExcpmgr keeps per exception
kind, the SVC path every syscall goes through, the thread state the context switch saves, and the
clocks a process can read without a syscall.

## Summary

- **Each exception kind has a chain of handlers.** A handler that does not want the exception
  jumps on to the next one; the head of each chain sits in a literal pool that every CPU's vector
  table loads from.
- **A syscall is `svc` with the number in r12.** The handler switches to the thread's kernel
  stack, opens the kernel's memory domains, calls the entry from a table of 0x1000 and checks for
  pending work on the way out.
- **The thread object is TPIDRPRW.** During a syscall it points to a frame holding the user
  registers, the syscall number and the return address.
- **Performance counters are per thread.** The context switch saves and restores the whole PMU,
  and the IRQ handler stops the counters while it runs.

## Exception handler chains

`ksceExcpmgrRegisterHandler(kind, priority, handler)` (SceExcpmgrForKernel NID 0x00063675):

- `kind` 0–7 is the vector: 1 undefined instruction, 2 SVC, 3 prefetch abort, 4 data abort,
  6 IRQ. `priority` 0–7, lower runs first.
- `handler` is a 4-byte-aligned block (bit 0 may mark Thumb): word 0 is the next handler in the
  chain and the code starts at `handler + 8`. Registration links the block in front of the next
  lower-priority handler; at a cold boot a block whose first two words are not 0 is refused.
- The code address of each chain's head goes into a literal pool at the vector base + 0x100 +
  kind × 4, written with DACR opened to 0xFFFF0000 and the cache line cleaned. Each CPU's vector
  table, 0x40 bytes apart, jumps through its slot with `ldr pc, [pc, #imm]`.
- A handler that passes an exception on loads word 0 of its block, adds 8 and jumps there, with
  the exception state untouched.

`SceExcpmgrForKernel_DA7BB671(kind, handler)` unlinks a handler again; `_416C0E20` sets the
default handler every chain ends in and `_4337DD78` returns it.

| Kind | Priority | Module |
|---|---|---|
| IRQ | 0 | SceKernelIntrMgr (ARM code) |
| SVC | 0 | SceKernelIntrMgr (Thumb) |
| undefined instruction, prefetch abort, data abort | 4 and 6 | SceKernelThreadMgr |

The vector page also holds per-CPU pointers: VBAR +0x24 is the CPU's VFP exception bank
([Interrupts](interrupts.md#vfp-exception-banks)), +0x2C ThreadMgr's per-CPU data and +0x38 a
SceLowio idle pointer.

## The SVC path

1. Save r0–r3, LR and SPSR; check that the caller was in user mode.
2. Switch to System mode, read TPIDRPRW (the running thread), save the thread's DACR and write
   0x15450000, the kernel's domains.
3. Move to the thread's kernel stack (thread object +0x30), reserve a 0x60-byte frame, save the
   user registers there and store the frame's address at thread object +0x44.
4. Look the syscall number in r12 (below 0x1000) up in SceKernelIntrMgr's syscall table, set
   FPSCR, enable IRQs and call the entry.
5. On return, with IRQs off, check the thread for pending work (signals, a reschedule), clear
   +0x44, restore DACR and the registers, and return to user mode.

Syscalls 0x100–0xFFF run with DACR 0xFFFF0000. The two DACR writes are what invalidate the
syscall's jump cache.

**The frame:**

| Offset | Content |
|---|---|
| +0x00–+0x30 | user r0–r12 (r12, the syscall number, at +0x30) |
| +0x50 | user SP |
| +0x54 | user LR |
| +0x58 | user PC, the return address after the `svc` |
| +0x5C | SPSR |

So a thread with a non-zero word at +0x44 is inside a syscall, and the frame names the syscall
and its caller. TPIDRPRW is the running thread's ThreadMgr object, not a per-CPU block: the
context switch stores the incoming thread in word 0 of the core's control block and writes the
same pointer to TPIDRPRW. ThreadMgr reads the thread's process at +0x18.

With DIP switch 0xE4 set (a DevKit), a context switch also restores each thread's CP14 debug
registers; a retail unit skips that. The kernel context-switches the breakpoint and watchpoint
registers (DBGBVR0–5, DBGBCR0–5, DBGWVR0–3, DBGWCR0–3) and DBGDSCRext.

## Performance counters

**The context switch saves and restores the PMU per thread:** PMCR, PMOVSR, PMSELR, PMCCNTR and
each of the six event counters' PMXEVTYPER and PMXEVCNTR are saved; the restore writes
PMCNTENCLR from the incoming thread's context, the six counters, PMCCNTR, PMUSERENR, PMSELR,
PMOVSR and PMCR. A thread's cycle counter does not advance while it is descheduled.

**The IRQ handler stops the counters while it runs:** at entry it reads PMCNTENSET and writes
that mask to PMCNTENCLR, and at exit writes PMCNTENSET back. The SVC handler leaves the PMU
alone, so a thread's cycle counter counts its user time and its syscalls.

**User access.**

| Call | Effect |
|---|---|
| `SceThreadmgrForDriver_5053B005(pid, value)` | writes `value` as PMUSERENR into every thread of the process (0: the caller's), and for pid 0 into PMUSERENR now |
| `SceThreadmgrForDriver_1AAFA818(pid, value)` | the same for PMCR |
| `SceProcessmgrForDriver_B1C3EFCA(pid, value)`, `_61B9B6FA(pid, value)` | the PMUSERENR and PMCR a process's later threads start with; refused (0x80029008) unless DIP switch 0xE4 is set |
| `ScePamgrForDriver_F9883A43` | enables user PMU access for the caller's process (PMCR 0x11, PMUSERENR 1, defaults and threads) |
| `ScePamgrForDriver_C7144212` | turns it off |

On any unit an existing thread can be given user-mode access to the PMU; the per-process default
for future threads is a DevKit's only.

## Process time

`sceKernelGetProcessTimeWide` and `sceKernelGetProcessTimeLow` in SceLibKernel are not syscalls:
they read a timer mapped into every process (the Wide form re-reads the high word until it is
stable) and subtract the process's start time. Each call is a few uncached device reads, a few
microseconds. `gettimeofday` (`sceKernelLibcGettimeofday`) by contrast is a syscall whose kernel
side converts the RTC tick into a calendar date.
