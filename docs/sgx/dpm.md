# The parameter memory manager (DPM)

Binning writes into 4 KiB pages of parameter memory that the DPM takes from a free list, and a
render gives them back. Parameter memory is the one resource binning and shading share, and the
one whose exhaustion can stop the GPU for good.

Measured with the DPM programmed from the CPU on bare metal, one-triangle TAs whose page use is
known exactly [dk: renders-h, dpm-oom, ctxsw, ctxsw-wrap], and
with Sony's firmware traced [fw trace: ta-overlap, ctxsw].

## The page table and the free list

- **One 32-bit word per page**: PREV << 16 | NEXT, 0xFFFF for none. The table has room for 64Ki
  pages (0x40000 bytes); Sony places it after its pages [fw: SceGpuEs4].
- **Pages are numbered from the requestor base** ([memory.md](memory.md)): page n is at base +
  n × 4 KiB.

| Register | |
|---|---|
| DPM_TA_ALLOC_PAGE_TABLE_BASE (0x0618) | the TA side's table |
| DPM_TA_ALLOC_FREE_LIST (0x061C) | tail << 16 \| head |
| DPM_TA_ALLOC (0x0648) | the page before the tail << 16 |
| DPM_START_OF_CONTEXT_PAGES_ALLOCATED (0x0638) | the count the context starts from (below) |
| DPM_TASK_TA_FREE (0x0684) = 1 | loads the TA list; completion DPM_TA_FREE_LOAD (EVENT_STATUS2 bit 0) in bank 0 and the master |
| DPM_3D_PAGE_TABLE_BASE, _3D_FREE_LIST, _3D, START_OF_3D_CONTEXT_PAGES (0x0600, 0x0604, 0x064C, 0x0660) | the 3D side's copies |
| DPM_TASK_3D_FREE (0x0680) = 1 | loads the 3D list; DPM_3D_FREE_LOAD (EVENT_STATUS2 bit 1) |
| DPM_CONTEXT_PB_BASE (0x0664) | Sony sets bit 1 while the TA and 3D lists come from different buffers [fw: program A 0x0E52] |

- **Sony loads the lists once.** The TA list at initialisation, the 3D list at the first kick
  (its head one page on from the TA's, START_OF_3D 0x10001); after that pages only come back
  through deallocation [fw trace: ta-overlap].
- **A TA relinks the pages it takes** in the table. A later load of the list from the table
  without writing the list again walks into an end marker: the DPM then faulted at
  base + 0xFFFF × 4 KiB + 0x40 [dk: renders-h].

### Status

| Register | |
|---|---|
| DPM_TA_ALLOC_FREE_LIST_STATUS1 (0x0700), STATUS2 (0x0710); 3D: 0x070C, 0x071C | the lists' current tail << 16 \| head, and the page before the tail |
| DPM_PAGE_STATUS (0x0724) | **high half: pages taken since the last load** (the load sets it from 0x0638); **low half: pages allocated now** (no load resets it; a deallocating render lowers it) |
| DPM_GLOBAL_PAGE_STATUS (0x072C) | the same for global pages |
| DPM_PAGE (0x0728) | 0xFFFE after a deallocation, 0 before |
| DPM_ABORT_STATUS_MTILE (0x0720) | bits 7:5 the core of the last allocation (the stalled core); bits 4:0 0x10 or 0x1F at a stall (below) |
| MTE_FIRST_PAGE | the current block's page; MACROTILE 16 means global [inferred] |
| MASTER_DPM_IDLE (0x4754) | bits 2:0 all set when idle (0xFF on an idle GPU) [dk: baremetal] |

[dk: renders-h, dpm-oom]

## How pages are taken

[dk: ta-rules, dpm-oom]
- **In demand order from the free list's head.**
- **One list per macrotile**: its first page has PREV 0xFFFF and its last NEXT 0xFFFF. A
  macrotile's vertex pages and its stream pages share its list, in allocation order. The MTE runs
  several blocks ahead of the TE.
- **Global blocks** (primitives over more than one macrotile, [parameter-format.md](parameter-format.md))
  take their vertex pages as a list of their own, which DPM_GLOBAL_PAGE_STATUS counts.
- **A render gives a scene's pages back at the free list's tail.** So once the list has turned
  over, every page of the buffer takes its turn, whatever part of it is fast memory
  [dk: dpm-oom, pds-pb].

## Thresholds

The thresholds take effect at the free-list load (DPM_TASK_TA_FREE): written after it they
change nothing [dk: renders-h].

| Register | What reaching it does |
|---|---|
| DPM_TA_PAGE_THRESHOLD (0x0620) | raises DPM_REACHED_MEM_THRESH (EVENT_STATUS bit 3); the TA goes on |
| DPM_ZLS_PAGE_THRESHOLD (0x0624) | **caps the pages taken since the load: the TA stalls** with DPM_OUT_OF_MEMORY_MT (bit 1) before taking the next page |
| DPM_PDS_PAGE_THRESHOLD (0x0614) | 0 changed nothing measured |
| DPM_TA_GLOBAL_LIST (0x0628): SIZE bits 15:0, POLICY bit 16 | caps the global pages taken since the load; **once full, every page is refused, local ones included** |

- With POLICY 1, a refusal of the TA's first page raises DPM_OUT_OF_MEMORY_GBL (bit 2); a refusal
  after a page was taken, and every refusal with POLICY 0, raises OUT_OF_MEMORY_MT
  [dk: dpm-oom].
- Sony's values for a buffer of N pages: TA_PAGE_THRESHOLD N + 16, PDS_PAGE_THRESHOLD
  min(N + 16, N − 34) − 0x100 when that is positive (else 0), ZLS_PAGE_THRESHOLD 0x80, TA_GLOBAL_LIST
  0x10000 | (N − 34) [fw: SceGpuEs4; fw trace: ta-overlap].
- OUT_OF_MEMORY_ZLS (bit 25) was never raised: a forced depth store without EXTERNALZBUFFER still
  went to the external buffer and took no pages. Sony never enables it [dk: dpm-oom].

## Running out

### A stalled TA

- keeps its core's TA, TE and MTE clocked (CLKGATESTATUS 0x00188838) and raises no
  TA_FINISHED;
- names its core in DPM_ABORT_STATUS_MTILE bits 7:5 (0x3F for core 1; the low bits 0x10 after a
  global refusal, 0x1F after a macrotile one);
- **must be the only TA in flight**: a TA kicked while another was stalled left a core's TA
  clocks on until a power cycle, whatever was written to it [dk: renders-h].

### Growing (Sony's recovery)

Sony's handler (A 0x1315-0x1341, A 0x0DE6) [fw: program A], measured [dk: renders-h]:
1. raise the thresholds (Sony: the cap by 0x20, the global list by 0x10);
2. reload the free list from its status: 0x0700 → 0x061C, 0x0710 → 0x0648, 0x0724 → 0x0638, then
   the TA list load;
3. clear the DPM events;
4. write DPM_OUTOFMEM (0x069C) RESTART = 1 to the stalled core's bank, then to bank 0.

It finished every stalled TA within 0.15 s, the pages already taken staying taken, and the
render after it was exact. RESTART alone, with the threshold unchanged, raises the event again;
ABORTALL (4) did not end a stalled TA.

### Rendering part of a scene

A 3D can run while an appended TA is stalled: it draws what was binned before, exactly
[dk: renders-h].

| Render | DPM_PARTIAL_RENDER (0x0658) | DPM_3D_DEALLOCATE (0x063C) | Effect |
|---|---|---|---|
| 0 | 0 | 2 or 3 (ENABLE) | frees the rendered scene's pages to the free list's tail |
| 1 | 1 | 0 | marks the rendered tiles EMPTY in the region arrays, with RENDERCORE; frees nothing |
| 2 | 1 | 2 | both; **after it no free-list load ever completed**, TA or 3D, until a power cycle |

[dk: dpm-oom]
- After a deallocating partial render, a stalled TA finishes with RESTART alone once the
  context's count is back under its cap; it takes pages from the head, not the freed ones at the
  tail.
- The next render of the scene then draws only what was binned after the partial render. For that
  geometry to test against the earlier depth, the partial render has to store depth and the next
  one load it ([isp.md](isp.md)); not measured [open].
- GLOBAL (DEALLOCATE bit 0) made no difference with no global pages.
- A deallocating render without PARTIAL_RENDER also moves the lists' STATUS2 registers.

### A partial render while the TA is mid-scene

Browsers' scenes need it: one Chromium render under Speedometer binned 1758 pages (6.9 MiB) and
stalled for good on an 8 MiB buffer [dk: android-pgo]; libgxm's buffer is 16 MiB.

A TA stalled mid-scene has streams open in the tail pointer cache. Sony's handler aborts it before
the 3D [fw: program A 0x1343-0x1391, 0x1217, 0x13c8-0x13e5]:
1. on the stalled core: MTE_OTPM_OP (0x024C) CSM_INV (1), poll OTPM_INV (EVENT_STATUS bit 20);
   DPM_ABORT_STATUS_MTILE = 0x10; DPM_OUTOFMEM = 4; poll 0x0260 bit 0; copy 0x0258 and 0x025C to
   the master's; the master's DPM_OUTOFMEM = 4;
2. wait for TA_TERMINATE (EVENT_STATUS bit 12, IR0 MPTATERMINATE); wait until the TA signature
   (0x0904-0x090C) reads the same twice, 2500 spins apart; write bit 12 into the stalled core's
   EVENT_STATUS and clear bank 0's;
3. the 3D as after a TA, without the TPC flush: the context store, clear and load,
   DEALLOCATE 3, PARTIAL_RENDER 1;
4. at its end: DPM_MTILE_ABORTED (0x0750) from the master's (0x4820), the stalled core's
   DPM_TASK_CONTROL CLEAR and its DPM_CONTROL_CLEAR, PARTIAL_RENDER 0; RESTART to the stalled core
   and bank 0.

Sony writes DPM_LSS_PARTIAL_CONTEXT (0x065C) 1 around the context requests only when its TA
flags lack bit 1, which its abort sets: after an abort it stays 0.

Measured with this sequence [dk: android-spm]:
- **A TPC flush never completes while the TA is stalled** (the poll ran out).
- **The stalled TA keeps the PDS clocked** beside its TA, TE and MTE (CLKGATESTATUS 0x001888F8)
  through the partial 3D: a wait for the 3D units to idle must leave the PDS out.
- **Partial renders are exact:** 3 to 9 a render, at 1x, 2x and 4x, with depth and stencil stored
  in each and loaded after, and the target loaded through the background after each. 170
  renders after them ran normally.
- **With LSS_PARTIAL_CONTEXT 1 around the context requests** a partial render completed, and a
  later scene's TA then faulted at page 0xFFFF of the parameter buffer's window: the free list
  broken.

### The deadlock

**A TA that runs out of pages while other binned scenes wait for their 3D stops the GPU for
good**: those 3Ds wait for it, and it waits for their pages. Sony's driver raises the cap into a
reserve and restarts the TA [fw: program A]. Without a recovery it must not happen:
- **One buffer for every scene.** A TA's free-list load over another buffer's 3D stops the GPU
  [dk: ta-overlap].
- **A buffer far larger than any render needs**, and a TA started beside waiting scenes only when
  sure of more pages than the largest render takes. The test driver's buffer is 7104 pages (1536 in CDRAM,
  the rest in main memory) with 3000 pages sure to such a TA; a demanding game's allocation
  peaked at 783 pages [dk: pds-pb].

## Keeping several scenes open

A scene can stay open (binned, not rendered) while other scenes are binned and rendered, and be
appended to later [dk: ctxsw]. What it needs back before its next TA is its **DPM state
slot**:

| Register | |
|---|---|
| DPM_STATE_CONTEXT_ID (0x0630) | NCOP bit 3, ALLOC bit 2, DALLOC bit 1, LS bit 0 [hdr] |
| DPM_STATE_TABLE_BASE (0x062C) | where a slot is stored and loaded |
| DPM_TASK_STATE (0x0694) | 1 STORE, 2 CLEAR, 4 LOAD; events DPM_STATE_STORE/LOAD/CLEAR (0x10, 0x20, 0x40) |
| DPM_TASK_CONTROL (0x0698) | Sony only clears it (2); a STORE never completed in 2 s |

- **Sony's sequence** [fw trace: ctxsw]: before a new scene's TA, 0x0630 = 0x2 (LS 0),
  the old scene's table, STORE; then the scene reset (0x0630 = 0xA, TASK_STATE and TASK_CONTROL
  CLEAR, MTE_OTPM_OP invalidate). Before that scene's 3D: 0x0630 = 0x3 (LS 1, the 3D's slot), its
  table, LOAD, DPM_3D_DEALLOCATE 3. One trace: 819 stores, 818 loads. The TA runs in the slot the
  3D side is not using (ALLOC = !DALLOC, A 0x0B91) [fw: program A].
- **A slot is the scene's page chain**: 34 words, `00020040 00000041` (two pages, head 0x40, tail
  0x41) then 32 zeros for a two-page scene.
- **The 3D finds a scene through its region arrays**, so the picture is right either way. **The
  slot decides what the next TA links to and what a deallocating render frees**: with the slot
  loaded, the appended TA chained its pages after the scene's own and the render freed exactly
  them; without it, the TA linked onto the other scene's pages and the render freed the wrong
  ones, leaking the first scene's.
- To append, also point the TE's region and tail-pointer bases, the requestor bases and the
  stream base back at the scene, and mind the four-TA limit ([ta.md](ta.md)).
