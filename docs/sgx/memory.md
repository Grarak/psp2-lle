# The memory interface: MMU, faults, caches and video memory

Every access the GPU makes, from any unit, goes through its own MMU, then the system-level cache
(SLC), then memory. Each core also has caches of its own in front of that, which nothing keeps
coherent with the CPU.

## The MMU

### Tables

- **Two levels, 4 KiB pages.** A page directory of 1024 entries, each covering 4 MiB and
  pointing at a page table of 1024 entries [fw: SceGpuEs4; dk: cdram].
- **A directory entry** is the page table's physical address with bit 0 set (valid).
- **A page table entry** is the physical page (bits 31:12) and flags [hdr]:

  | Bit | Flag | Measured |
  |---|---|---|
  | 0 | VALID | required |
  | 2 | READONLY | Sony maps its microkernel's code with it (0x5) [fw trace: takeover]; a store to such a page was not tried [open] |
  | 3 | CACHECONSISTENT | stores to such a page bypass the SLC (below) [dk: store-routing] |
  | 4 | EDMPROTECT | Sony uses 0x19 on six of its microkernel's pages [fw trace: takeover] |

  Sony's microkernel directory maps 50 pages VALID | CACHECONSISTENT, 6 with EDMPROTECT and 19
  read-only code pages: every page the microkernel writes is cache-consistent
  [fw trace: takeover].
- **Video memory needs nothing special.** CDRAM is mapped with the same entries as main memory
  (below).

### Directories and requestors

Up to eight directories: BIF_DIR_LIST_BASE0 (0x0C84) and BIF_DIR_LIST_BASE1-7 (0x0C38-0x0C50)
[hdr]. **BIF_BANK0 (0x0C78)** gives each requestor its directory [hdr]:

| Bits | Requestor |
|---|---|
| 3:0 | event data master (the microkernel) |
| 7:4 | TA |
| 15:12 | 3D |
| 19:16 | 2D unit (PTLA) |

Sony's values [fw trace: ptla, ta-overlap]:
- 0x7 normally: the microkernel on directory 7 (the driver's own, set once by the init script),
  the TA and the 3D on directory 0;
- 0x1017 while VitaShell ran and 0x2007 in Settings: the TA's or the 3D's index moves to another
  application's directory, the microkernel's stays on 7;
- 0x00010007 for a 2D operation: the PTLA on directory 1, which the microkernel points at the
  transfer's directory just before;
- during a TA's free-list load, and right before each render's start, the microkernel writes
  BIF_BANK0 = 0 and then 7 again [fw trace: ta-overlap]. What the toggle does was not
  measured [open].

So each application gets its own GPU address space for its TA, 3D and 2D work while the
microkernel keeps the driver's [inferred]. BIF_BANK0 is written by a USSE program only through
the supervisor call ([microkernel.md](microkernel.md)) [fw: program A]. A driver may as well
give every requestor the same directory: the test driver does, from the CPU, with no effect on anything
measured [dk: store-routing].

### Changing a mapping

- **Translations are cached.** After an entry changes, write BIF_CTRL_INVAL (0x0C34) = 8
  (INVAL_ALL) before anything uses it [fw trace: ptla; dk: store-routing].
- **A map from the CPU also needs the SLC emptied** before the 2D unit uses the new pages: with the
  GPU idle, new entries written by the CPU and BIF_CTRL_INVAL written in every bank, a PTLA fill as
  the first work in the new block faulted at its first page now and then (3 of 8 launches; type 5,
  requestor bit 4, a mapped page), and never in 8 launches with MASTER_SLC_CTRL_FLUSH and
  _INVAL after the map. The 3D kicks request the SLC's write-back and invalidate anyway; the 2D
  unit's operations request none [dk: msaa-games].
- **BIF_INT_STAT reads 0x00080000 afterwards**: bit 19 is FLUSH_COMPLETE, not a fault. It reads so
  in every bank after any invalidate, and after a takeover [dk: store-routing,
  scaleaa-hang].
- **The GPU can change its own mappings in queue order.** Map the page tables for the GPU, and
  a program the microkernel runs between two jobs can store new entries and write the
  invalidate. Work queued before the change reads the old page and work queued after it reads
  the new one, with no wait for the GPU to go idle. The test driver moves guest pages between physical pages
  this way while games run [dk: page-moves].

### Requestor bases

Parameter memory is addressed relative to a base per requestor [hdr; dk: ta-rules]:
- **BIF_TA_REQ_BASE (0x0C90)** and **BIF_3D_REQ_BASE (0x0CAC)**: the DPM's pages, the region
  headers' control-stream pointers and the primitive blocks' vertex pointers are offsets from
  them ([parameter-format.md](parameter-format.md)). The TA base keeps bits 27:20 only (1 MiB
  granularity): 0x200 written reads 0 [dk: mk-sv-temps].
- **BIF_ZLS_REQ_BASE (0x0CB0)**: the depth and stencil load and store bases are offsets from it.
  Sony writes 0; with a non-zero base a store faulted at base + address [dk: renders-h].

## Faults

An access through no valid mapping stops the unit that made it, and the GPU does not go on.
Each bank latches its own fault [hdr; dk: zls-stencil]:

| Register | Fields |
|---|---|
| BIF_INT_STAT (0x0C04) | FAULT_REQ bits 13:0: the requestor, one bit each; FAULT_TYPE bits 18:16; FLUSH_COMPLETE bit 19 |
| BIF_FAULT (0x0C08) | the faulting page (bits 31:12) and SB (bits 8:4) |

- **Read every bank.** Bank 0, the master and each core report separately; cores often differ
  (in one hang, core 0 read no fault while cores 1 and 2 did) [dk: zls-stencil].
- **Fault type 1** is a page with no directory entry [fw: SceGpuEs4CoreDump's tables;
  dk: mmu-requestors]. Type 5 was seen with a store to an unmapped page by the ZLS and
  by the TE [dk: zls-stencil, mk-sv-temps].
- **Requestor bits seen:**

  | Bit | Who | Seen |
  |---|---|---|
  | 2 | the TE's writes [inferred] | a TA with a zeroed region base [dk: mk-sv-temps] |
  | 5 | the vertex stage | before any MTE work [dk: linux-sgx] |
  | 10 | the data cache: a PDS DMA or a USSE load ("Data Cache (PDS DMA or Shader)", sub-unit 0 USSE) | vertex programs reading through a bad pointer [dk: mmu-requestors; fw: SceGpuEs4CoreDump] |
  | 12 | the ZLS's stores | [dk: zls-stencil] |
  | 13 | the ZLS's loads | [dk: zls-stencil] |

  SceGpuEs4CoreDump carries the names of all of them; a Vita OS crash report names the requestor,
  the address's memory class, the tile and the render's MSAA mode
  ([hangs.md](hangs.md)) [dk: msaa-partial].
- **An address that looks like a float is a program reading a pointer from data.** 0xBF800000
  is -1.0f [dk: mmu-requestors].
- A texture fault reports the texture's address, a USSE access while the PBE is active reports
  wherever the program's bad address pointed ([textures.md](textures.md)).

## The system-level cache (SLC)

One cache between all four cores and memory, shared by every unit.

### Requests

| Register | Bits [hdr] |
|---|---|
| MASTER_SLC_CTRL_INVAL (0x4D28) | ALL bit 0; vertex, pixel, event data master bits 1-3 |
| MASTER_SLC_CTRL_FLUSH (0x4D2C) | ALL bit 4; vertex, pixel, event data master bits 5-7 |
| MASTER_SLC_EVENT_STATUS (0x4D10) | bit 0 invalidate done, bit 1 flush done |
| MASTER_SLC_EVENT_CLEAR (0x4D14) | write the bits to clear |
| MASTER_SLC_CTRL_BYPASS (0x4D04) | BYP_CC (bit 26) and others |

- **A request is a write; its completion latches in MASTER_SLC_EVENT_STATUS and raises no
  interrupt**: the SLC's events have no bit in MASTER_EVENT_STATUS, so whoever waits polls
  [dk: host-irq].
- **Bit 0 of the flush register is no field**: a flush written as 1 completes nothing and
  flushes nothing [dk: baremetal].
- **Sony writes one value to both registers.** 0x11 flushes and invalidates everything, 0x22 the
  vertex data master's lines, 0x44 the pixel data master's; each register takes its own bits. It
  then polls for both events at once and clears exactly those [fw: program A 0x10C1].
- **Sony's pattern** [fw: program A; fw trace: ta-overlap]:

  | When | Request |
  |---|---|
  | before a TA | 0x22, then 0x11 after the cache invalidates |
  | before a 3D | 0x44, twice |
  | after a TA, before its completion is reported | flush 0x20 (vertex data master), no invalidate |
  | after a 3D | flush 0x40 (pixel data master), no invalidate |
  | around a 2D operation | none |

  Every invalidate comes with a flush, before a unit starts; after a unit only its data master is
  flushed.
- A flush and invalidate from an interrupt handler took 3.7 µs on average and 28 µs at most
  [dk: host-irq].

### What it means for stores

- **A GPU store reaches memory only when the SLC writes the line back.** A program's stores were
  counted by the hardware (EMU_MEM_WRITE) but none was in memory until a flush
  [dk: baremetal].
- **A program's last store is no fence for its earlier ones.** A marker stored last was in memory
  18-29 µs after the kick while up to 17 of the 31 stores before it were not
  [dk: baremetal].
- **An invalidate while work stores drops those stores for good.** A line dirtied between the
  flush's completion and the invalidate is discarded; the next flush writes back only bytes
  dirtied after it [dk: baremetal]. Flush while waiting; invalidate only once the
  work is done. An interrupt handler that invalidated while a render stored produced dots of
  wrong colour [dk: linux-sgx].
- **A CPU write to memory the GPU has dirty in the SLC is lost** when the SLC writes its line
  back over it [dk: linux-sgx, mk-probe]. Flush and invalidate with the GPU
  idle before the CPU writes memory the GPU wrote.
- **The CPU flushing the SLC while the GPU runs slows the GPU** [dk: mk-probe].

### Cache-consistent pages

With MASTER_SLC_CTRL_BYPASS = 0x04000000 (BYP_CC, Sony's value), stores to pages mapped
CACHECONSISTENT are in memory without any flush (15 of 15 stores 5 ms after the kick), while the
same stores to pages without the flag are in none of it until a flush, whether the CPU maps them
cached or not [dk: store-routing].
- It does nothing for the CPU's own data cache: a CPU-cached copy of such a page still reads
  stale (15 of 15 words) until the CPU invalidates it [dk: store-routing].
- So: memory the CPU and the GPU share for control (queues, counters, markers) goes on
  cache-consistent pages, mapped uncached on the CPU side.

### Code goes through the SLC

**The USSE fetches its code through the SLC** (BYP_CC does not bypass the code requests). A
program rewritten at an address that has run can run a mix of new and old instructions, the old
ones from the SLC, even after the USE code cache was invalidated. Writing new code at old
addresses needs an SLC flush and invalidate as well as the code cache's invalidate. With both,
1351 code-space rewrites ran clean; with the code cache's alone, stale code ran within 17
[dk: mk-sv-temps].

## The units' caches

Each core caches what its units read. None of these caches sees CPU writes or the SLC's
invalidates.

| Cache | Invalidate | Completion | Measured |
|---|---|---|---|
| data (DCU): PDS DMA and USSE loads | DCU_ICTRL (0x0810) = 1 | EVENT_STATUS2 bit 7 (0x80) | a line fetched once returns its old words after the CPU rewrites it, until invalidated; lines never fetched come fresh: no prefetch [dk: resident] |
| USSE code | USE_CACHE (0x0A08) = 1 | | a line that has run keeps running its old code after a rewrite until invalidated [dk: resident, draws-7] |
| texture (TCU) | TCU_ICTRL (0x0808) = 1 | EVENT_STATUS bit 26 (0x04000000) | [fw: program A] |
| PDS data and code | PDS_INV0, INV1, INV3, INV_CSC (0x0AD0, 0x0AD4, 0x0ADC, 0x0AE0) | PDS_CACHE_STATUS (0x0138): CSC 0x1, DSC0 0x2, DSC1 0x4, DSC3 0x10; clear through 0x0140 | **do not drop a PDS program that has run**: only a soft reset does ([pds.md](pds.md)) [dk: resident] |
| TSP parameters | 0x043C = 1 | | Sony invalidates it with PDS_INV1 before every 3D [fw trace: ta-overlap] |

- **Bank 0's invalidates reach all four cores**: USE_CACHE through bank 0 dropped the code lines
  of every core, where a per-core soft reset of cores 0 and 1 left cores 2 and 3 running old
  code [dk: first-render].
- **During a 3D use only bank 0's.** A per-core invalidate stops a 3D running on that core; Sony
  uses only the broadcast ones while a 3D is in flight [dk: ta-overlap].
- **Sony invalidates under a lock.** The microkernel brackets DCU_ICTRL, TCU_ICTRL and USE_CACHE,
  the poll of their events and the matching clears with `lock #7`/`release #7`
  [fw: program A].
- **A code cache invalidate from a running program does not cover that program**: a microkernel
  task that invalidated and then branched to code written since ran it stale. Code placed one
  cache line and a prefetch past every address that has run needs no invalidate at all
  [dk: mk-jobs].
- Code in CDRAM runs about 5% faster than in main memory for a lone microkernel thread
  [dk: mk-probe].

## Video memory (CDRAM)

The Vita's 128 MiB of CDRAM sits at physical 0x20000000-0x27FFFFFF.

- **To the GPU it is memory like any other.** Mapped through ordinary page tables, the USSE's
  loads and stores, the PBE's emits and texture reads work in CDRAM exactly as in main memory,
  and the GPU sees the CPU's writes [dk: cdram].
- **To the CPU, under the Vita OS, it is uncached.** CPU stores go straight through, and GPU
  writes need no cache maintenance on the CPU's side. CPU reads cost about 100 MB/s however the
  CPU reads (memcpy 101, NEON 64-byte loads 99, word pairs 111), against 515 MB/s for memcpy of
  cached main memory [dk: cmdlist-render].
- Memory the GPU writes and the CPU reads is therefore best in CDRAM; memory the CPU reads often
  is best built in cached memory and copied once.
- The parameter buffer and the region arrays work in main memory too: the test driver's 7104-page buffer
  keeps 1536 pages in CDRAM and the rest in main memory [dk: pds-pb].
