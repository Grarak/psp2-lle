# Corelock

SceKernelCorelock is the four-core barrier of the PS Vita's boot. NSKBL brackets every stage of
its boot with it, the SKBL has its own copy, and SceSysmem carries the same code for the kernel.
Within a stage the cores run one at a time, in core order 0 to 3, and all four leave together.
This page describes the object, its lock and unlock sequences, and what the barrier and the
boot's other synchronisation points assume of the hardware. The names come from CreepNT's
repsp2, a public reimplementation of the 4.00 boot loader, which declares the same structure with
the same initial values as 3.65. The stages themselves are in [Boot](README.md).

## Summary

- **One object.** A spinlock word, an arrival count and a turn token: {1, 4, 4} at rest.
- **Three copies of one algorithm.** NSKBL, the SKBL and SceSysmem implement the same lock and
  unlock; only their addresses differ.
- **Core 0 leads.** Every caller names core 0 as the first CPU: it runs each stage first, waits for
  the other three and re-arms the barrier.
- **The release is transient.** The count returns to 4 only until the leader's next decrement,
  about twelve instructions later on an empty stage. The other cores must read it within that
  window.

## The object

| Offset | Size | Field | At rest | Meaning |
|---|---|---|---|---|
| +0x00 | 32 bits | spin | 1 | spinlock: 0 is free, otherwise the return address of the holder. At rest it is closed until core 0 opens it |
| +0x04 | 16 bits | count | 4 | arrivals still to come; each core's unlock decrements it |
| +0x06 | 16 bits | owner | 4 | the core whose turn it is; 4 is nobody |

The instances:

| Where | Object |
|---|---|
| NSKBL | `g_boot_corelock`, used by every stage of its boot, and a second one, `kbp_corelock` (repsp2's names) |
| SKBL | at the start of its data segment (0x40057404 on 3.65), inside the 0x70 bytes it saves at a cold boot and restores on a resume |
| SceSysmem | the kernel's copy, with the same layout |

## Lock

Lock(object, first CPU):

1. Read the core number from MPIDR bits 3:0.
2. If it is the first CPU, set owner to the core number and return. The leader neither waits for
   its turn nor takes the spinlock.
3. Otherwise wait in WFE until owner equals the core number.
4. Take the spinlock: an exclusive load of the spin word; while it is non-zero, WFE and retry;
   then an exclusive store of the return address.

## Unlock

Unlock(object):

1. Set owner to (core number + 1) mod 4.
2. Decrement count atomically and keep the old value: LDREXH, subtract, STREXH, retried until the
   store succeeds, between two DMBs.
3. Release the spinlock: store 0, DSB, SEV (the kernel's copy also issues a DMB before the store).
   Then DSB and SEV again.
4. If the old count was 4, this core arrived first and is the releaser: wait in WFE until count,
   read as a signed halfword, is 0 or less; then re-arm the object (spin = 1, count = 4,
   owner = 4), DSB, SEV.
5. Otherwise wait in WFE until count reads 4.

## One stage

| Order | Core | Lock | Unlock sets | Count | Then waits for |
|---|---|---|---|---|---|
| 1 | 0 | returns at once | owner 1 | 4 → 3 | count ≤ 0 |
| 2 | 1 | owner = 1, then the spinlock core 0 opened | owner 2 | 3 → 2 | count = 4 |
| 3 | 2 | owner = 2, then the spinlock | owner 3 | 2 → 1 | count = 4 |
| 4 | 3 | owner = 3, then the spinlock | owner 0 | 1 → 0 | count = 4 |
| 5 | 0 | | re-arms {1, 4, 4} and sends SEV | 4 | all four continue |

The work of the stage happens between each core's Lock and Unlock, so the spinlock serialises it.
NSKBL's boot uses the pair about a dozen times, and several stages are empty: a Lock directly
followed by an Unlock.

## What the barrier relies on

**The release window.** Count = 4 is both the release signal and the armed state of the next
round. On an empty stage the leader goes from writing 4 back to its next decrement in about
twelve instructions. On hardware the waiting cores leave WFE a few cycles after the SEV and read
the 4 well within that window. A core that reads the count only after the leader's next decrement
sees 3 and keeps waiting, while the leader waits for a count of 0 that needs that core's
decrement: the boot stops for good. Anything that runs this firmware must let every waiting core
re-read the count before the leader has run a dozen instructions.

**Exclusive updates.** Apart from the leader's re-arm, only the exclusive decrement writes the
count. A core takes a published value back only through an exclusive load and store: the
decrement, or the relocking of a spinlock it has just released.

**SEV.** Every unlock sends two SEVs, the leader's re-arm one more, and the IRQ-saving spinlocks
the leader takes while it works alone send their own. Every wait re-reads its condition after
WFE returns, so an early wakeup only costs another WFE.

## Other synchronisation in the boot

**Single WFEs.** Three places hold cores 1 to 3 with a single WFE that is not in a loop, until
core 0 sends SEV:

- the SKBL's reset entry, while core 0 saves or restores the data area that holds the SKBL's
  corelock;
- NSKBL's reset sequence;
- the resume trampoline in scratchpad RAM ([Boot](README.md#resume)).

The architecture allows WFE to return without an event. The firmware assumes it does not here:
in the SKBL, a core that falls through early runs into the corelock while core 0 is still
rewriting it.

**Leaving the SKBL.** After the SKBL's last barrier each core runs a handful of instructions to
reach the non-secure world, and the secure world removes the SKBL's mapping soon after core 0 has
gone through ([Boot](README.md#skbl)). A core that has not left by then faults on a page that no
longer exists.

**The resume trampoline.** All four cores clear and rewrite one shared temporary translation
table ([Boot](README.md#resume)). The firmware assumes they run through it side by side.

**SceThreadMgr's rendezvous.** SceThreadMgr meets the four cores with a different pattern: one
core clears a counter, sends SEV, waits until the other three have raised the counter to 3, and
only then resets it with a plain store. The other cores have acknowledged by then, so nothing is
taken back unseen.

**A real exclusive monitor.** SceUlt's semaphores are lock-free queues of {count, waiter} pairs
updated with LDREXD and STREXD, and their waiter records are reused at fixed addresses. A STREXD
must fail when the location has been written since the LDREXD, even if the value has returned to
what was loaded. An exclusive store that only compares values, like a compare-and-swap, accepts
such a stale update and loses a wakeup: a worker thread then sleeps with its semaphore at count 1
and itself still queued.
