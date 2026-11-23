# Timers

The SoC's timer block at 0xE20B0000: six 64-bit long-range timers, eight 32-bit word timers and
the system time, and how firmware 3.65 uses them. `SceSystimer` (`systimer.skprx`) manages five
long-range and seven word timers for other drivers; the kernel's scheduler runs on the sixth
long-range timer, which it maps itself.

## Summary

- **System time is long-range timer 5 at 0xE20B6000, counting microseconds.** The kernel reads
  its 64-bit counter as the system time with no scaling and writes absolute microsecond deadlines
  into its compare register. Nothing in the non-secure kernel writes its control register; it is
  already counting when the kernel starts.
- **Every unit is a counter, a compare, a capture, a status and a control register** in a 4 KiB
  page. The word and long-range layouts differ only in widths and offsets.
- **The tick rate is the control register's clock source divided by its prescaler plus one.**
  Source 3 is 48 MHz; 48 MHz divided by 48 gives the system time's 1 MHz.
- **Only two non-secure modules use `SceSystimer`:** SceDisplay and the GPU driver. Delays,
  timeouts and the scheduler all run on the system time.

## The block

| Address | Size | Contents | Interrupts |
|---|---|---|---|
| 0xE20B0000 | 0x1000 | global timer | |
| 0xE20B1000 | 0x5000 | long-range timers 0–4 (`SceLongRangeTimerReg`) | 136–140 |
| 0xE20B6000 | 0x1000 | long-range timer 5: the system time | 141 |
| 0xE20B7000 | 0x7000 | word timers 0–6 (`SceWordTimerReg`) | 128–134 |
| 0xE20BE000 | 0x1000 | word timer 7 (`SceTimerForUsleep`), secure | 135 |
| 0xE20BF000 | 0x1000 | timer bus error registers | |

Each unit has a 4 KiB page: long-range timer n at 0xE20B1000 + n × 0x1000, word timer n at
0xE20B7000 + n × 0x1000. The interrupt is 0x88 + n for a long-range timer and 0x80 + n for a word
timer. Interrupt 135 belongs to the secure world: the secure kernel loader marks it secure in the
GIC, and no non-secure 3.65 module maps 0xE20BE000. The secure world's use of word timer 7 is in
[Boot](boot/README.md#the-secure-world-after-the-hand-off).

## Registers

| Long-range | Word | Register |
|---|---|---|
| +0x00, +0x04 | +0x04 | counter (64-bit low, high; 32-bit) |
| +0x08, +0x0C | +0x00 | compare (64-bit low, high; 32-bit) |
| +0x10, +0x14 | +0x0C | capture |
| +0x18 | +0x14 | interrupt status, write 1 to clear |
| +0x1C | +0x08 | control |

**Interrupt status.** Bit 1 is a compare match. Bit 0 is the other source, which on a word timer
is the counter wrapping. Handlers acknowledge by writing 3 (`SceSystimer`) or 2 (the scheduler)
before they do anything else.

**Reading a 64-bit counter.** Drivers read high, low, high and retry until both high reads agree.

### Control

| Bits | Field | Meaning |
|---|---|---|
| 0 | EN | count |
| 1 | | wrap interrupt; set on a free-running word timer |
| 2–4 | | compare-match interrupt and match mode; set together as 0x1C when an interval is programmed. With bit 4 the counter restarts from 0 at a match; without it (the secure world's 0xDD00000D, for example) the counter is not reset |
| 5 | | enables event selector A |
| 6 | | enables event selector B |
| 7 | | a modifier of event B, by its form polarity or edge |
| 8–10 | XCLK | extended clock source, used when CLKSRC is 2 |
| 12–15 | EVTA | event source A, 0–13 |
| 16–19 | EVTB | event source B, 0–13 |
| 20–23 | CLKSRC | clock source, 0–13; 2 means "take it from XCLK" |
| 24–31 | PRESCALE | divider: tick = source / (PRESCALE + 1) |

Clock sources, from vitasdk's `systimer.h`:

| CLKSRC | Clock |
|---|---|
| 0 | the system clock, 190 or 222 MHz, following `kscePowerSetSysClockFrequency` |
| 2 | reserved: XCLK selects the source |
| 3 | 48 MHz, used by the GPU driver and the scheduler |
| 1, 4–13 | other on-chip clocks, not identified |
| 16–21 (API values) | encoded as CLKSRC 2 with XCLK = value & 7 |

`ksceKernelSysTimerSetClockSource` writes `(control & 0x000FF8FF) | prescale << 24 | source <<
20` for sources up to 13, or `0x200000 | (source & 7) << 8` for 16–21; it rejects 2, 14, 15 and
anything above 21.

## SceSystimer

`module_start` maps the five long-range units as `SceLongRangeTimerReg` (0xE20B1000, 0x5000) and
the seven word units as `SceWordTimerReg` (0xE20B7000, 0x7000), resets each, and registers an
interrupt handler for each with priority 0x80 and target CPU mask 0xF, named
`SceSystimerLongrangeTimer0`–`4` and `SceSystimerWordTimer0`–`6`. It does not enable them.

A timer id is `type << 16 | index`: type 1 for long-range, 2 for word.

**Reset of a unit** (also `ksceKernelSysTimerFree`): control = 0, counter = 0, compare = 0,
capture = 0, status = 3.

**Using a timer.** A driver calls, in order:

| Call | Effect |
|---|---|
| `ksceKernelSysTimerAlloc(type)` | takes the first free unit of the type, enables its interrupt and sets its target to CPU mask 0xF |
| `ksceKernelSysTimerSetClockSource(id, source, prescale)` | writes the control fields above |
| `ksceKernelSysTimerSetHandler(id, callback, cpu mask, argument)` | stores the callback and sets the interrupt target; a mask of 0 fails with 0x80027105 |
| `ksceKernelSysTimerSetInterval(id, ticks)` | writes the compare; fails with 0x80027303 while the timer runs |
| `ksceKernelSysTimerStartCount(id)` | control \|= 0x1D with an interval; without one, \|= 3 on a word timer and \|= 1 on a long-range timer |

`ksceKernelSysTimerStopCount` clears control bit 0. `SetCount` and `ResetCount` stop the counter
around the write when it is running. `GetCount` reads the counter without a lock.

The module keeps a 64-bit software total per unit. Its interrupt handler acknowledges the unit,
then adds the interval to the total and calls the driver's callback; a free-running word timer
instead counts a wrap into the total's high half. Further exports read the total plus the
counter, read the capture register, and select an event into EVTA or EVTB.

| Error | Meaning |
|---|---|
| 0x80028005 | invalid argument |
| 0x80027101 | not allowed in the current interrupt context |
| 0x80027301 | no free timer |
| 0x80027302 | timer not allocated |
| 0x80027303 | timer running |
| 0x80027304 | timer not running |
| 0x80027105 | bad target CPU |

## System time and the scheduler

SceKernelThreadMgr maps 0xE20B6000 itself and registers interrupt 141 with priority 0x30 and CPU
mask 0xF, then enables it. SceSysmem maps the same page; `SceSysrootForKernel`'s "get system time
wide" (NID 0xE20F6FC8) reads it, and ThreadMgr hands sysroot the mapping's address.

- `ksceKernelGetSystemTimeWide` is the plain 64-bit read of +0x00/+0x04;
  `ksceKernelGetSystemTimeLow` reads +0x00 alone. Both are microseconds.
- **Arming.** The scheduler keeps its alarms in a deadline-ordered list. It writes the earliest
  deadline, at least 200 µs from now, to the compare: low word at +0x08, high word at +0x0C. With
  no alarm pending it writes 0xFFFFFFFF to the high word first and then to the low word.
- **The interrupt.** The handler takes the list's spinlock, reads the system time, wakes every
  alarm whose deadline has passed, writes 2 to +0x18 and only then programs the next deadline.
- **Suspend and resume.** ThreadMgr disables interrupt 141, saves the control register and
  writes 0 to stop the counter; at resume it restores the counter, the compare and the control
  register.

The system time therefore counts in compare-without-restart mode: the deadline is absolute, so
the counter must not restart at a match.
