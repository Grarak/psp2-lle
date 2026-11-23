# Events, kicks, the event timer and the host interrupt

Every unit reports its completion by latching a bit in an event status register. An event then
goes one of two ways: it starts a short program on core 0 through the event data mover (how
Sony's microkernel works, [microkernel.md](microkernel.md)), or it raises the CPU's interrupt.

## Status registers

| Register | Host clear (write 1s to clear) |
|---|---|
| EVENT_STATUS (0x012C) | EVENT_HOST_CLEAR (0x0134) |
| EVENT_STATUS2 (0x0118) | EVENT_HOST_CLEAR2 (0x0114) |
| MASTER_EVENT_STATUS (0x412C) | MASTER_EVENT_HOST_CLEAR (0x4134) |
| PDS_CACHE_STATUS (0x0138) | PDS_CACHE_HOST_CLEAR (0x0140) |
| MASTER_SLC_EVENT_STATUS (0x4D10) | MASTER_SLC_EVENT_CLEAR (0x4D14) |

[fw: program A; hdr]

### EVENT_STATUS bits

| Bit | Mask | Event [hdr] | Measured |
|---|---|---|---|
| 0 | 0x1 | DPM_3D_MEM_FREE | a deallocating 3D; absent with DPM_3D_DEALLOCATE 0 [dk: triangle-events] |
| 1 | 0x2 | DPM_OUT_OF_MEMORY_MT | [dk: renders-h] |
| 2 | 0x4 | DPM_OUT_OF_MEMORY_GBL | [dk: dpm-oom] |
| 3 | 0x8 | DPM_REACHED_MEM_THRESH | [dk: renders-h] |
| 4-6 | 0x10, 0x20, 0x40 | DPM_STATE_STORE, _LOAD, _CLEAR | [dk: ctxsw] |
| 7-9 | 0x80, 0x100, 0x200 | DPM_CONTROL_STORE, _LOAD, _CLEAR | a CONTROL store never completed [dk: ctxsw] |
| 10 | 0x400 | TPC_FLUSH | [fw trace: ta-overlap] |
| 11 | 0x800 | TPC_CLEAR | |
| 13 | 0x2000 | TA_FINISHED | [dk: first-render] |
| 14 | 0x4000 | SW_EVENT: a program's store | [dk: mk-probe] |
| 18 | 0x40000 | PIXELBE_END_RENDER | [dk: first-render] |
| 19 | 0x80000 | OTPM_FLUSHED | |
| 20 | 0x100000 | OTPM_INV | [dk: first-render] |
| 21 | 0x200000 | OTPM_LOADED | |
| 24 | 0x1000000 | DPM_TA_MEM_FREE | |
| 25 | 0x2000000 | OUT_OF_MEMORY_ZLS | never raised in any run [dk: dpm-oom] |
| 26 | 0x4000000 | TCU_INVALCOMPLETE | [dk: first-render] |
| 27 | 0x8000000 | TWOD_COMPLETE (master) | the 2D unit's completion [dk: ptla] |
| 29 | 0x20000000 | TIMER | |

EVENT_STATUS2: DPM_TA_FREE_LOAD (bit 0), DPM_3D_FREE_LOAD (bit 1), TRIG_TA (bit 4),
TE_RGNHDR_INIT_COMPLETE (bit 5), DCU_INVALCOMPLETE (bit 7) [hdr; dk: first-render,
dpm-oom].

Typical values: 0x04100600 is a GPU set up for a render and waiting (DPM control cleared, TPC
flushed, OTPM and TCU invalidated); 0x04142600 adds TA_FINISHED and PIXELBE_END_RENDER
[dk: triangle-events, scaleaa-hang].

### Which bank latches what

Measured with the one-triangle recipe in bank 0, the master and every core at five phases
[dk: triangle-events, first-render, linux-sgx]:

- **Bank 0 and the master read the same.**
- **The completions of requests made through bank 0** (TPC_FLUSH, OTPM_INV, DPM_CONTROL_CLEAR,
  TCU_INVALCOMPLETE, DCU_INVALCOMPLETE, TE_RGNHDR_INIT_COMPLETE) latch in every core too.
  DPM_STATE_CLEAR and the free-list loads latch in bank 0 and the master only:
  DPM_TA_FREE_LOAD read 0x81 at 0x0118 and 0x4118 and 0x80 at 0x8118.
- **TA_FINISHED and PIXELBE_END_RENDER reach every bank.**
- **TA_FINISHED in bank 0 or the master does not mean every core is done.** The master showed
  it while core 0 had not set its own yet, and cores 0 and 1 set theirs later. A core still
  tiling keeps its TA, TE and VDM clocks on (CLKGATESTATUS, [registers.md](registers.md)). Wait
  for every core's clocks before the end of a run is acted on [dk: linux-sgx].
- **A clear in bank 0 clears the master's copy, not the cores'.** The cores kept 0x04100200
  after a bank-0 clear; each core bank needs its own clear. A core's stale bit ends a later wait
  on that bank at once: core 0's bank can show an old TA_FINISHED [dk: renders-h].
- **A program's SW_EVENT** (0x4000 into 0x012C) shows in the master's status as bit 14; core 0's
  own bank (0x812C) is separate [dk: mk-jobs]. The store set bit 31 too, which stayed
  after the clear; what it is was not found [dk: mk-probe].
- The SLC's events have no bit here [dk: host-irq].

## Routing an event

### To the CPU

| Register | Sony's value | |
|---|---|---|
| EVENT_HOST_ENABLE (0x0130) | 0x4000 | SW_EVENT only: the microkernel decides when the CPU is woken |
| EVENT_HOST_ENABLE2 (0x0110) | 0xC00 | |
| MASTER_EVENT_HOST_ENABLE (0x4130) | | |

[fw: SceGpuEs4Init's init script]

The SGX's interrupt is IRQ 52 (0x34) [fw: SceGpuEs4 `SGXInstallInterrupt`]. Its level follows
the enabled bits; clearing the bit ends it.

- **Every enabled master event interrupts.** With MASTER_EVENT_HOST_ENABLE = bit 27 alone,
  every 2D operation's FLUSH raised IRQ 52: 15,451 interrupts for 15,451 completions in 17 s,
  none missed and no other bit seen. With bits 13 and 18 added, every TA and every 3D raised
  one: 9,239 renders driven by them, one TA and one 3D interrupt each
  [dk: host-irq].
- An interrupt whose bit was cleared before the handler read it finds nothing enabled set;
  handle that [dk: host-irq].

### To the event data mover

**EVENT_PDS_ENABLE (0x0A58)** chooses the events that start the event program. Sony's values
[fw trace: ta-overlap]:
- master 0x4A58 = 0x0804300F: the DPM events (bits 0-3), 12, TA_FINISHED (13), PIXELBE_END_RENDER
  (18) and TWOD_COMPLETE (27);
- core 0's 0x8A58 = 0x2200C000, which reads back 0x22008000 (bit 14 does not stick, from the
  start) [dk: mk-jobs]. It includes the timer (bit 29).

The program it starts is core 0's **EVENT_OTHER_PDS_EXEC (0x8A68)**, with
**EVENT_OTHER_PDS_DATA (0x8A6C)** the size of its data in 16-byte units and
**EVENT_OTHER_PDS_INFO (0x8A70)** = 0x12001 [fw: SceGpuEs4Init]:
- INFO holds a sequential-dependency bit (0), an attribute size of 9 units of 4 registers (36)
  and USE_PIPELINE_0 [hdr]. The task runs on pipe 0: it reads pipe 0's secondary attributes
  [dk: resident].
- Sony writes bank 0's EVENT_OTHER_PDS_EXEC (0x0A68) with another program first, then core 0's.
  A bank-0 write reaches every core, so cores 1-3 are left with the bank-0 program
  [inferred] ([microkernel.md](microkernel.md)). Kicks and completions run core 0's.
- The data mover remembers a program by address: rewriting the program at the same address does
  not change what runs ([pds.md](pds.md)).
- PDS_EVDM_PC_BASE reads (EXEC + 16 × DATA) >> 2 of the last event program run: where its code
  starts [dk: store-routing].
- USE0_SERV_EVENT (0x0B10) counts event tasks started (16 bits, wrapping; bit 16 EMPTY says no
  event task waits for pipe 0) [dk: store-routing; fw: SceGpuEs4 `SGXCheckLockup`].

### The event's inputs: IR0 and IR1

The event program sees the event in its input registers IR0 and IR1 [hdr]:

- IR0: 0 ZLSOUTOFMEM, 1 TIMER, 2 MP3DMEMFREE, 3 MPPIXENDRENDER, 4 MPTAFINISHED, 5 MPTATERMINATE,
  6 MPMEMTHRESH, 7 TCU_INV, 8 MPGBLOUTOFMEM, 9 MPMTOUTOFMEM, 10 3DFREELOAD, 11 TAFREELOAD,
  12 PTLACOMPLETE, 13 DPM_DEADLOCK, 14 3D_LOCKUP, 15 TA_LOCKUP, 16-17 SW_EVENT1-2,
  18 TE_RGNHDR_INIT_COMPLETE, 19 MTE_STATE_FLUSHED, 20 DCU_INV, 21 ISP2_ZLS_CSW_FINISHED,
  22 MTE_CONTEXT_DRAIN, 27 MP_MTE_CONTEXT_DRAIN.
- IR1: 0 DPMINITEND, 1 OTPM_LOADED, 2 OTPM_INV, 3 OTPM_FLUSHED, 4 PIXENDRENDER, 5 ISPBREAKPOINT,
  6 SWEVENT, 7 TAFINISHED, 8 TATERMINATE, 9 TPCRESET, 10 TPCSTORE, 11 MEMTHRESH, 12 GBLOUTOFMEM,
  13 MTOUTOFMEM, 14 3DMEMFREE, 15 TAMEMFREE, 16-23 a kick pointer.

What the DevKit presents [dk: baremetal, mk-probe]:

| Cause | IR0 | IR1 |
|---|---|---|
| core 0's EVENT_KICK2 | 0x00010000 | 0 |
| the same with the event data master named in the code base | 0x00010000 | 0x00010000 |
| core 0's EVENT_KICK | 0 | 0x40 (SWEVENT); no kick pointer, although the kick word held 0x5A |
| a TA's end | 0x10 (MPTAFINISHED) | |
| a 3D's end | 0x08 (MPPIXENDRENDER) | |
| a 2D operation's end | 0x1000 (PTLACOMPLETE) | 0 |

So a program on core 0 is started by every completion a driver waits for (the TA, the 3D, the 2D
unit), with the event in IR0. That is what a microkernel needs.

## Kicks

| Register (core 0) | |
|---|---|
| EVENT_KICK2 (0x8AC0) | starts core 0's event program; Sony writes it once, at start-up [fw: SceGpuEs4 `SGXStart`] |
| EVENT_KICK (0x8AC8) | Sony's kick after every command: it bumps an 8-bit counter in the word EVENT_KICKER (0x0AC4) points at, then writes 1 [fw: SceGpuEs4 `SGXScheduleCCBCommandKM`] |

- **EVENT_KICK started no run of a program other than Sony's** (with the event timer off, the
  first job was never taken), where EVENT_KICK2 does [dk: mk-jobs]. Whether Sony's own
  dispatcher program is what makes EVENT_KICK work for Sony was not tested [open]. Kick with
  EVENT_KICK2.
- A KICK2 reaches a program in about 18 µs (kick to a stored marker seen by the CPU, empty body)
  [dk: mk-probe].

## The event timer

Core 0's EVENT_TIMER (0x8ACC): bit 24 enables it, the low bits are the period in timer clocks
[hdr]. On expiry it latches TIMER and, if EVENT_PDS_ENABLE allows bit 29, starts the event
program with IR0 TIMER (bit 1). Sony programs 0x0101B198 (111000 clocks, its 1 ms) for its
watchdog [fw: SceGpuEs4Init]. A driver of our own can leave it off: its programs then run only on
kicks and completions, and an event that went missing stops the queue visibly instead of
costing a millisecond unseen [dk: mk-jobs].

## Raising an event from a program

A USSE program raises SW_EVENT by storing 0x4000 into bank 0's EVENT_STATUS (`str [0x012C]`):
the program read back 0x80004000, the CPU 0x80004000, and after EVENT_HOST_CLEAR = 0x4000,
0x80000000 [dk: mk-probe]. With EVENT_HOST_ENABLE = 0x4000 that is IRQ 52.

Sony's microkernel interrupts the host only this way: it stores its interrupt flags to memory,
fences the store (`idf`, `wdf`), then writes 0x4000 (eight sites, A 0x047E-0x1F24)
[fw: program A]. Fencing first matters: the CPU reads the flags after the interrupt
([sync.md](sync.md)).
