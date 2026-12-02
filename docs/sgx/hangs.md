# What hangs or faults the GPU, and how to read a stop

A GPU that stops does not come back without a reset of its domain, and on a DevKit some states
survived everything but a power cycle. Sony's driver detects lockups and restarts the GPU
([sony-driver.md](sony-driver.md)); a driver without that has to avoid every cause. This part
lists the causes found, then how a stop was read.

## The causes

| Cause | What it looks like | Avoid it by | |
|---|---|---|---|
| a register read before the start sequence | the bus hangs | the start sequence first ([registers.md](registers.md)) | [dk: baremetal] |
| one register of Sony's dump list read right after the start | the bus hangs | reading it only from a set-up GPU | [dk: baremetal] |
| PDS code rewritten at an address that has run | the old program runs over new data: MMU fault, a USE slot held for good, every later kick queued | fresh addresses, or a PDS + USE soft reset with the GPU idle | [dk: resident] |
| SOFT_RESET of the PDS alone | the next TA's first vertex task never served | resetting the PDS with the USE (0x000C8D00) | [dk: sgx-mark] |
| USSE code rewritten at an address that has run, without USE_CACHE and an SLC flush and invalidate | old or mixed code runs: wrong pictures, a microkernel that stops | both invalidates | [dk: draws-7, mk-sv-temps] |
| DMS_CTRL left at its reset value | no vertex task served, TA_FINISHED never comes | Sony's value before each run | [dk: linux-sgx] |
| a vertex secondary USSE program without a leading PHAS | the TA never finishes: vertex tasks queued on every core, nothing reaches the MTE | opening it with a PHAS | [dk: vertex-phas] |
| a pixel PDS program whose last issue is not marked last (a read without TEXLASTISSUE, no USE issue) | the 3D never finishes | USELASTISSUE on the last iterator, or TEXLASTISSUE on a read with none after it | [dk: raw64-pds] |
| a program with three phases, or a second kill in its second phase | the GPU locks | one kill, in a first phase of its own | [dk: console-runs] |
| the tile's last emit with NOADVANCE | the render never ends | NOADVANCE on every emit but the last | [dk: eot-task] |
| an odd OOFF in an emit | the 3D hangs | even values | [dk: pbe-emits] |
| an averaging (SCALE_AA) emit while plain emits are in the PBE | the 3D hangs once a core has several tiles | a PBE fence before each tile's first averaging emit | [dk: scaleaa-hang] |
| an averaging emit with an empty clip, then plain emits in the tile | this render or a later one hangs | a real clip on every averaging emit | [dk: scaleaa-hang] |
| ZLS format 3 (F32ZI8S) | MMU faults from the ZLS, the render hangs | formats 0-2 | [dk: zls-stencil] |
| a depth base that is not an offset from BIF_ZLS_REQ_BASE | an MMU fault at base + address | BIF_ZLS_REQ_BASE = 0 | [dk: renders-h] |
| gamma 1 or 3 on 64-bit or 9-11-bit-field textures; a reserved texture format; a P4 read after a YUV 4:2:2 read in one render | a page fault | the formats' rules ([textures.md](textures.md)) | [dk: hwtex] |
| the clipper lockup | a TE core in the clipper for good | no user clip planes, a wide guard band, SPLIT_MODE ([ta.md](ta.md)) | [dk: clipper, crashes] |
| a TA out of parameter pages while other scenes wait for their 3D | the GPU stops for good | one buffer, a large one, and a page budget ([dpm.md](dpm.md)) | [dk: pds-pb] |
| a line list of an odd count (its last line one vertex short) | that core's TA never finishes, its requestors ACTIVE; among other draws, the next scene reset's PIM clear never completes | whole primitives only | [dk: baremetal-lines, android-pim] |
| a USSE load in a vertex task from an unmapped page (the data cache's fault) | that core's requestors stay ACTIVE with its BIF fault set while its clocks idle, so the job looks done; the next TA's PIM clear never completes, the stop falling on that later job (often another process's). Polls of the requestors and of BIF_INT_STAT at a job's end did not catch it | loads that stay inside their buffer: a fetch reads from one word past its offset ([usse-instructions.md](usse-instructions.md)), so a four-word fetch from a word near an image's end reads the page after it | [dk: android-image-atomics] |
| a compute program's store fence in a task none of whose instances stored (the vertex task's fence below): shared_var.work_group_size.float_64_1_1, its job right after one of another process (SurfaceFlinger's, 5 runs of 5) | the stopped job at its MASTER_VDM_PIM_STATUS poll before its own VDM_START, while one core tiles: TA, TE, MTE, DPM, PDS, data cache and BIF clocks on (CLKGATESTATUS 0x01F888B8), all 64 USE slots read 0 (vertex), its TA_FINISHED clear while the other cores' are set again after the job before cleared them, and a data cache fault at a different page each run (types 1 and 5). The job before had passed the master's and every core's TA_FINISHED and the cores' clock polls. Draining the data caches and BIF reads before the directory switch, and every core's own end of render, changed nothing | the fence on the stores' own path | [dk: android-pim-open, android-vk-fence] |
| a TA kicked while another is stalled on parameter memory | a core's TA clocks on until a power cycle | one TA at a time while one is stalled | [dk: renders-h] |
| a partial render that also deallocates | no free-list load ever completes again | not combining them | [dk: dpm-oom] |
| a TA's free-list load over another buffer's 3D | the GPU stops | one parameter buffer | [dk: ta-overlap] |
| a per-core cache invalidate during a 3D | that core's 3D stops | bank 0's invalidates only | [dk: ta-overlap] |
| a job ended on core 0's end of render while other cores shade | the next job faults on those cores | every core's clocks idle first | [dk: linux-sgx] |
| the VDM batch numbers not reset after a TA | the next TA's other cores get no batch | Sony's end of a TA ([ta.md](ta.md)) | [dk: linux-sgx] |
| the first run after a takeover reaching a store fence with no store before it | the run never ends | a store first | [dk: mk-probe] |
| a pixel program's store fence with no store before it (`idf drc0, st`, `wdf drc0`, then the colour) | a data cache fault at a page the process has not mapped, the job's list stuck at its PDS cache invalidate before the 3D, every run | the fence only after a store | [dk: android-mrt-fence] |
| a vertex task's store fence with no store before it: every instance branched past the program's stores, the fence at its end (a compute program run as vertices) | a data cache fault at a page nothing maps, the same pages run after run, on a pipe that had stored nothing since the GPU's reset: the first small copies after a reset stopped, none once bigger ones had stored on every pipe | the fence on the stores' own path, before the branch joins | [dk: android-vk-fence] |
| an event task's values in r36 or above | the registers it programs get garbage | r0-r35 | [dk: mk-probe] |
| code bases written by a USSE program without the supervisor call | the write is lost; the next 3D that needs them hangs in its first tiles | the supervisor call ([microkernel.md](microkernel.md)) | [dk: mk-jobs] |
| the ISP's mask over part of an upscaled render | the 3D hangs within minutes, a task slot held | not using it there | [dk: upscale-passes] |
| two SLC requests in flight | a completion read before its data, missed | one request at a time, the status cleared before each | [dk: linux-sgx] |

Seen but not explained [open]:
- a 3D that never ended with core 0 holding one task slot, twice in long soaks of one layout of
  the test driver's, not reproduced in replays [dk: widescreen];
- with Sony's SLC requests around a 2D copy, the next fill's leading SLC flush never completed
  (10 of 13 launches), seen only while another bug (stale code bases) was present
  [dk: mk-jobs];
- an end of tile storing with a store fence hung once [dk: eot-task].

## Reading a stop

### The registers

Read every bank: bank 0, the master and each core ([registers.md](registers.md)).

| Register | Tells |
|---|---|
| EVENT_STATUS 0x012C | which completions latched: 0x04100600 a set-up waiting; 0x04142600 with the TA and the render done ([events.md](events.md)) |
| CLKGATESTATUS 0x0008 | which units still run on which core: the stuck core |
| BIF_INT_STAT, BIF_FAULT 0x0C04, 0x0C08 | an MMU fault: requestor, type, page; 0x00080000 alone is no fault ([memory.md](memory.md)) |
| USE0-3_DM_SLOT | tasks resident: 0xAAAAAAAA idle, 0xAAAAAAAB an event task stuck |
| USE0-3_SERV_VERTEX, _PIXEL, _EVENT | tasks queued: EMPTY clear with counts means tasks waiting |
| PDS_PDM_PC_BASE 0x0B38 | where each core's pixel data master is: an end-of-tile program, or a pixel program |
| VDM_BATCH_NUM_STATUS, the master's | the batch each core reached |
| DPM_ABORT_STATUS_MTILE 0x0720, DPM_PAGE_STATUS 0x0724 | a stalled TA's core; the pages in use |
| the MTE checksums (0x0900-0x090C), the ISP and PBE checksums (0x0910-0x0924) | whether the MTE, ISP and PBE moved since a reference |

### The debug bus

Each core has a debug bus of 109 words: write 1 to 0x0078 in the core's bank, select each ID
through 0x0090 and 0x0094, and read the word at 0x0070; SceGpuEs4 keeps the IDs in its data
[fw: SceGpuEs4; dk: clipper-planes]. Words read on the DevKit:
- **0x25 (PERF_TA_2)**: bit 4 MTE_CLIP_BARY, bit 7 MTE_CLIP_STALL_BARY [hdr]. 0x90 at a clipper
  lockup.
- **0x27**: 0x12412 for an idle MTE; **0xA230 for a core stuck in the clipper** (CLIP_EXEC, control
  and TE stalled) [dk: clipper].

### Sony's classification

SceGpuEs4's lockup thread classifies a dump (`0x8100A224`) [fw: SceGpuEs4]: with no MMU fault, a
core whose word 0x25 has bit 4 set is **class 4**, printed on a DevKit as "GPU coredump analysis:
GPU may have been halted by a known clipper hardware bug" (technote 274); a retail unit restarts
the GPU for classes 3 and 4. A clipper lockup that shows only in word 0x27 is not class 4
[dk: clipper].

SceGpuEs4CoreDump's report of a fault names the stage and the requestor, for example
[dk: msaa-partial]:

```
- Partial Render in progress.
- Page fault: Page not mapped
  - Requester: Hidden Surface Removal: Depth / Stencil Surface, Visibility Buffer, Read or Write
  - Address range: 0x70132000 - 0x70132fff = Main Memory (CPU-uncached)
- TileXY: ISP output: 0,1 (0,16 px)
- Depth buffer width: 64 samples (64 pixels)
- 2X MSAA active
```

Its tables also name the requestor bits and sub-units of BIF_INT_STAT ([memory.md](memory.md))
[dk: mmu-requestors].

### A long job is not a hang

A job past a driver's timeout can be work still running. The 3D spreads a render's tiles over
the cores, so a small target is one core's: a 16x16 target whose every pixel loops over 32768
loads and stores ran on core 0 alone, which issued 2.4 million memory writes in its 3 s against
128 on the other three. Its list stood at the PDS cache invalidate (PDS_CACHE_STATUS still
missing CSC and DSC1) the whole time, with no BIF fault. The same loop over 8192 texels a pixel
ended in 2.55 s, right; one invocation of it alone takes 0.26 s. Read the cores' memory-write
counters (EMU_MEM_WRITE, 0x0EBC) twice before calling such a stop a lockup [dk: gap3-iloop].

### Finding the draw

A replay of the recorded frame on the DevKit stops in the same state when the stop belongs to
the frame (a 556-draw frame's clipper lockup stopped its replay in its first run, 2 s in); its
draws can then be skipped, its state words changed and its split settings varied one launch at a
time [dk: crashes]. Skipping draws moves every run boundary of the TE split after them:
a bisection by skipping draws says nothing about which draw carries a run-dependent trigger
[dk: crashes].
