# Ordering and completion

The SGX has no single fence object. Knowing that GPU work is done, and that its results are in
memory, takes several layers, each guaranteeing less than it seems to:

1. a program's data fences;
2. the PBE's fence;
3. the system-level cache, which decides when a store reaches memory;
4. the units' completion events, per bank and per core;
5. the microkernel's status stores and the host interrupt;
6. whatever the driver builds on top.

## 1. A program's data fences

- **`idf drcN, path` issues a fence on data-return counter N; `wdf drcN` waits for it**
  ([usse-instructions.md](usse-instructions.md)). Path 0 is the store path, 1 the PBE.
- **Loads**: an `ldr`, `lda32` or texture read returns its data only after a `wdf` on its
  counter; several loads may share one [dk: mk-probe]. Sony's firmware follows 212 of its
  220 `ldr`s with a `wdf` on the same counter [fw: program A].
- **A `wdf` deschedules the instance**: internal registers do not survive it
  ([usse.md](usse.md)).
- **Stores**: `idf drc0, st` + `wdf drc0` waits until the memory system has **accepted** the stores
  before it, which is not the same as their being in memory: they may sit in the SLC (layer 3).
  Sony fences its stores this way 178 times in program A [fw: program A].
- **A store waits for no load**: a store whose value an earlier load still has in flight stores
  the register's old contents, and a store to a word an earlier load reads can reach memory
  before that read. A `wdf` on the loads' counter goes before such a store [dk: android-gltest].
- **The first run after a takeover never returns from a store fence with no store before it**;
  later runs fence freely ([microkernel.md](microkernel.md)) [dk: mk-probe].

## 2. The PBE's fence

`idf drc0, pixelbe` (`f820400000000000`) + `wdf drc0` (`f920000000000000`) waits until the PBE has
drained the emits issued before it. It is what keeps an averaging emit from overtaking plain ones;
once a tile it costs about 1% of a render's 3D, before every emit 40% ([pbe.md](pbe.md))
[dk: scaleaa-hang].

## 3. The system-level cache

([memory.md](memory.md))
- **A store is in memory only after an SLC flush**, or at once on a cache-consistent page with
  BYP_CC.
- **A program's last store is no fence for its earlier ones.**
- **The SLC writes a dirty line back whole**: a CPU write to memory whose line the GPU holds
  dirty is lost at the write-back. Words the CPU writes after the GPU wrote others of the line
  (a stream link after lists a program wrote) need a line of their own [dk: android-indirect].
- **Sony's microkernel flushes a data master's lines before it reports that unit's completion**:
  the vertex data master's after a TA (A 0x078E, before the status values at A 0x0794), the pixel
  data master's after a 3D [fw: program A].
- **Memory the CPU reads for completion** has to be read after such a flush, or live on
  cache-consistent pages (and be uncached for the CPU, or invalidated by it).
- **Serialise SLC requests.** Two requests in flight share the status bits: a waiter can take the
  other request's completion, read memory before its own write-back, and miss a completion. A
  driver lost a job that way until it locked SLC requests and cleared the status bit before each
  [dk: linux-sgx].

## 4. Completion events

([events.md](events.md))

| Event | Bit | Where |
|---|---|---|
| TA_FINISHED | 13 | every bank (the master's may come before every core's) |
| PIXELBE_END_RENDER | 18 | every bank |
| TWOD_COMPLETE | 27 | the master |
| SW_EVENT | 14 | written by a program |

- **An event says the unit finished, not that memory holds its output**: its stores may still be
  in the SLC (layer 3).
- **An event in bank 0 or the master does not mean every core is done**: wait for each core's
  bit, or its clocks ([registers.md](registers.md)). A job ended on core 0's end of render while
  cores 2 and 3 still shaded corrupted the next job [dk: linux-sgx].
- **Stale bits end later waits early**: clear every bank that latched.
- **The TA runs over the previous 3D** in Sony's firmware (1115 of 1401 TA kicks), each finishing
  before that 3D: a completion has to say which stream it is for [fw trace: ta-overlap].
- Measured on the master's interrupt: every 2D operation's FLUSH (15,451 of 15,451), and one
  interrupt per TA and per 3D over 9,239 renders [dk: host-irq].

## 5. The microkernel and the host

[fw: program A, SceGpuEs4]
- **Status values.** After a TA or a 3D the microkernel stores the command's {address, value}
  pairs (A 0x0794-0x07A0, A 0x09F3-0x09FF).
- **The interrupt.** It stores its interrupt flags (host control word 8), fences them, then writes
  0x4000 to EVENT_STATUS: SW_EVENT is the only interrupt the host enables.
- **The host side**: IRQ 52 → SceGpuEs4's interrupt handler → its deferred thread (SceGpuMisr),
  which wakes `sceGpuSignalWait` waiters through a generation counter and sets per-process event
  flags for sync waiters.
- **Sync objects** are pairs of counters in GPU-visible memory (operations pending and complete,
  for reads and writes); a kick records the pending counts. That the status pairs advance the
  complete counts, and that libgxm's notifications travel as status pairs, is inferred from the
  structures [inferred].

## 6. A driver's own fences

What a driver that replaces Sony's needs, as the test driver does it [dk: mk-jobs, mk-probe]:
- **Counters, not objects.** Each job ends by counting itself done; a fence is the number of jobs
  sent, reached when the done count passes it. 2D operations count the same way, in the
  TWOD_COMPLETE event's task.
- **Each count is fenced on both sides**: the job's own stores accepted before it, the count
  accepted before any wake.
- **The counts live on cache-consistent pages**, uncached for the CPU, so neither side flushes for
  the other ([memory.md](memory.md)).
- **Waking**: the CPU arms the counts it waits for and sleeps on an event flag; after each count
  the microkernel compares, clears the arm and raises SW_EVENT. One interrupt instead of polling.

### Waiting on the CPU

- **`ksceKernelDelayThread(20)` in a kernel thread returns after about 220 µs**: a wait that spins
  100 µs and then sleeps that way ends at 100 + n × 220 µs [dk: frame-costs]. Block on an
  event, or time short waits by spinning.
- **The CPU flushing the SLC while the GPU runs slows the GPU** ([memory.md](memory.md)).
