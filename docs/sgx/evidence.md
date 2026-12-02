# The experiments behind the tags

Each `[dk: NAME]` tag in these files names one experiment below. `[fw trace: NAME]` names the
experiment during which Sony's firmware was traced.

All DevKit runs were on one PDEL DevKit (firmware 3.65), driven from a PC: bare-metal payloads
through its communication processor, Vita OS programs over its debug link. Where a run was on a
retail unit, the entry says so.

## Bare metal: the GPU programmed from the CPU, no OS

A payload entered through the power-off path ([takeover.md](takeover.md)) programs the SGX
directly: no microkernel, no interrupts. Later sessions keep it resident and take register and
memory commands from the PC.

| Name | What ran | Established |
|---|---|---|
| baremetal | register tests and USSE microtests run from core 0's event program: bank aliasing, GLOBCOM, the start sequence, kick inputs, the SLC, integer ALU slots | bank 0's broadcast, IR words of the kicks, the SLC flush rules and lost stores, integer ALU behaviour, the bus hangs |
| resident | scripts over the resident payload: DOUTD and DOUTA targets, SA per pipe, attribute persistence, cache staleness, PDS program caching, soft reset bits | where PDS outputs land, SA per pipe, the DCU and code cache rules, the PDS keeps run programs until a soft reset |
| first-render | the first TA and 3D from the payload, then the pixel-probe runs 01-16 | a TA's output; the one-triangle recipe drawing exactly; a pixel primary's DOUTA reaching one task per primitive and tile; the background through SA |
| renders-h | H1-H5: depth store and load, colour load through the background, empty tiles and the render box, DPM thresholds and out-of-memory recovery, TAs appended into an open scene; five TA-format scenes | ZLS addressing and formats, empty tiles skipped, DPM thresholds and grow, append order, TE core rotation |
| ta-rules | eleven TA-only scenes: strips, fans, lines, partition sizes, stacked blocks over page edges, global and local primitives, block cuts | the parameter format and the block rules |
| dpm-oom | the global list's size and policy; partial renders with and without deallocation | global pages, OUT_OF_MEMORY_GBL, deallocation to the free list's tail, partial render's EMPTY marking |
| ctxsw | one scene kept open across another scene's TA and render, its DPM state slot stored and loaded | what the state slot holds and does |
| ctxsw-wrap | a scene's TAs wrapping round the four TE cores | a TA on a used core replaces that core's region data |
| zls-stencil | ZLS formats 3, the separate stencil, DF32M's mask, ISP_BGOBJ's mask and stencil | format 3 hangs; stencil and mask storage |
| zls-offset | depth loads from offset bases, tiled and linear | load bases at 16-byte granularity |
| pbe-emits | seven sessions of multi-emit end-of-tile programs: pack modes, layouts, swizzles, sidebands, OOFF, two-word pixels | the pack modes, NOADVANCE, odd OOFF hangs, SCALE_AA after a plain emit hangs, 64-bit pixels |
| pbe-tiles | emits with chosen words into self-naming pictures; eight TWIDDLED strips a tile | the PBE's clip, sizes, bases and TILERELATIVE; x-first tiles from the PBE |
| eot-task | one end-of-tile program for every tile; the task's registers; emit timing | the end-of-tile task's inputs, the emit rules, an emit's cost |
| pbe-downscale | SCALE_AA strips and full-size emits from one end of tile over 2x2 tiles | averaging stores and the layout-switch loss |
| ptla | 2D unit command streams from the CPU: fill, copies, formats, layouts, colour key, copy order; Sony's kick traced | the 2D unit's behaviour |
| cdram | CDRAM mapped for the GPU: copies, a render target and a texture in it | CDRAM behaves as memory to the GPU |
| te-split | TAs over the split threshold, the runs' cores and PIMs read back | how MASTER_MP_PRIMITIVE cuts a TA |
| wbuf | TA-format scenes with WBUFFEN | the W depth |
| sgx-mark | game-sized TAs and 3Ds, then soft resets with the GPU idle | bit 8 alone hangs the next TA; 0x000C8D00 works |
| cp-open | GLOBCOM writes and reads over the resident payload | the GLOBCOM latch |

## Under the Vita OS, through libgxm

| Name | What ran | Established |
|---|---|---|
| hwtex | texture control words written by hand, sampled over an F32 target through three queries, about 38 runs | the layouts, formats, decodes, swizzles, gamma, palettes and faulting codes |
| hwtex-cube-mips | mipmapped cube textures | cube face slots |
| usse | raw-USSE microtests (VPCK, SOP2, shifts, immediates, F16 operations) and libgxm claims tests (address modes, limits, the kill's feedback word, WPOS's fourth lane, secondary programs per pipe) | the instruction rules and libgxm's limits against the hardware |
| usse-f32-masks, usse-constants | raw-USSE microtests of F32 write masks and first-source constants | the F32 pair rule; constants in lanes |
| usse-sop | SOP2 sums and SOP3 | one rounding a sum |
| usse-dual | raw-USSE microtests of dual-issue words (vector, scalar and extended forms); their cost in a driver's fragment programs | both read before either writes; the forms that work; one word's cost; a pair that fails in pixel tasks (explained by usse-internal-w) |
| usse-internal-w | raw-USSE microtests of scalar results into an internal register's lanes; a game frame replayed with and without dual-issue words | a three-wide dot product writes no lane w; a dual-issue word leaves the boundary after its next instruction unguarded |
| vpck-int, ima16-forms | integer unpacks; IMA16's byte forms | |
| gxm-surveys | libgxm's MSAA, store and transfer groups | sample positions, resolve, dither, gamma stores, transfers |
| msaa-partial | a partial render inside a downscaled MSAA scene | early resolve; the 2x depth stride |
| mtsync | MACROTILE_SYNC targets reading their own earlier macrotiles; the firmware traced | one kick per macrotile |
| usse-rate | instruction rates by load, SKIPINV, declared counts; libgxm against the test driver; the GPU's cycle counters | the issue rate, SKIPINV's cost, the clock, core balance |
| usse-f16 | usse-rate's chain of VMAD2s with and without their F16 bit; raw-USSE F16 forms (F16 DP, F16 VMAD2, VECCOMPLEX RSQ with F16 types) | an F16 word costs an F32 word; the F16 DP is a dp4; F16 VMAD2 writes four lanes; RSQ takes and gives F16 by type 1 |
| usse-small | usse-rate's chain over a 240x400 target covered once by quads of 32 to 2 pixels, opaque, additive and with a lit program's register counts declared | triangle size alone is free down to 8 fragments a triangle; declared registers cost a factor of three only in larger triangles |
| texperf | issued texture reads by layout and declared registers; blended layers; program switching | issued reads cost nothing; no instruction cache limit |
| texperf-scenes | scenes of game pass sizes | libgxm's ~500 µs a scene |
| filter-weights | a sweep inside one texel | 6-bit truncated weights |
| fetch-align | index lists and vertex fetches at every alignment and odd strides | any alignment works |

## Under the Vita OS, through a driver of our own

The test driver takes the GPU from SceGpuEs4 ([takeover.md](takeover.md)) and drives it from a
kernel module. Its test program checks each result against the CPU's computation.

| Name | What ran | Established |
|---|---|---|
| takeover | the take and hand-back: holds up to 30 minutes, 100 cycles, suspend while owned | the takeover |
| store-routing | GPU stores through the test driver's own MMU to uncached, cached and cache-consistent pages | BYP_CC, the event program's counters |
| triangle-events | the one-triangle recipe 1000 times; event registers of every bank at five phases | where events latch; render times |
| full-screen | 960x544 renders into CDRAM and the display flip | untouched tiles keep their bytes |
| draws-1 … draws-7 | per-draw constants through SA, a vertex path, iterators, a texture, blending over the output buffer, 2000 draws with region clips, the code cache | each rule in its file; the iterator's precision; the code cache |
| sop2-product | texel × colour in one SOP2 | the product's rounding |
| vertex-phas | draws of the first game renders, replayed | the vertex secondary's PHAS |
| host-irq | completions routed to the CPU's interrupt through the master's host enable | every master event interrupts; SLC request timing |
| stencil, pack5551 | the ISP's stencil words; A1R5G5B5's swizzles | |
| mk-probe | a microkernel of our own: kicks, event inputs, register access by index, instruction costs, parallel register writes, a compiled job list | what an event task has and costs |
| mk-jobs | the job queue run by that microkernel under a game | the supervisor call for privileged registers; EVENT_KICK |
| mk-sv-temps | the microkernel's stops after rewriting its code space | code is fetched through the SLC |
| pds-pb | the PDS arena's windows; a 7104-page parameter buffer | |
| suspend | suspend and resume while the test driver owns the GPU | |

## Games through the test driver

Live runs of games whose GPU work goes to the test driver, and frame replays: one frame's
commands recorded in a game and replayed on the DevKit with probe switches, its results compared
with the recording.

| Name | What ran | Established |
|---|---|---|
| console-runs | the first renderer's console runs | internal registers across a wait; the kill's phase rules; NOSCHED placement |
| vertex-secondary | a game pass dumped vertex by vertex | a secondary program's own loads may land late |
| light-noise | a game's lit pass | a load past the declared registers |
| ta-overlap | Sony's firmware traced during a boot; the test driver running the TA over the 3D | which registers Sony writes during a 3D; one parameter buffer; broadcast invalidates only |
| raw64-pds, etc1a4-split | a game's texture copies | a pixel PDS's last issue must be marked last; 64-bit reads and pixels; P4's nibble order; untile correctness |
| clipper-planes | a game with user clip planes | the clipper lockup and clip planes; the debug bus |
| clipper | a test program flooding the clipper | the lockup's triggers; the guard band |
| crashes | a game's frame, replayed | the lockup depends on the TE split; SPLIT_MODE |
| scaleaa-hang, upscale-2x | probes of averaging and plain emits over many tiles | the two SCALE_AA rules |
| upscale-passes | upscaled renders | the mask hangs scaled renders |
| pbe-rotate | a game's frame replayed with rotated emits | ROTATE |
| frame-costs, fragment-costs, lit-registers | a game's frames, replayed with probe switches | VTST's product; per-pixel instruction costs; the tiled store's cost; the mask instead of a kill |
| shadow-reads | a game's shadow passes | the F32 pair rule in a game |
| wbuffen-game | a game that W-buffers | W-buffering through the TA; depth feedback's cost; depthf ends the phase |
| kill-cost | a game's full-screen alpha-tested pass | a kill's cost against alpha 0 |
| stage-2d | a game mixing 2D operations into its 3D | 2D operations drain the 3D; load costs |
| page-moves | a game's scene transitions | page moves through the GPU's own MMU writes |
| mmu-requestors | a game, on a retail unit and the DevKit | an MMU fault's requestor names |
| widescreen | a game, long soaks | an unexplained 3D stop |
| cmdlist-render | CPU reads of CDRAM | |
| retail360 | the 3.60 firmware in an emulator | the 3.60 driver |
| msaa-games | the test driver's 2x MSAA: seven games' saved states, each with it off and on; one game's stop at its first 2x pass | Sony's 2x registers and the averaging emit render correctly; its cost; a CPU map needs the SLC emptied before the 2D unit's first use |
| lit-scene-costs | a lit scene: an alpha test in a first phase of its own, dual-issue words padded into every fragment program, skip-invalid on point-sampled reads; then padding by kind (dependent, independent, without NOSCHED, no-ops), extra reads and waits, declared temporaries | a first phase runs for the pixels its kill drops; a dual-issue word's cost; the bit on a texture read; a word's, a read's and a wait's cost; the time by registers a pixel |
| pipe-use | two games' frames replayed with the SGX's performance counters and per-core cycle counters read around each pass; pass types retyped and reordered behind one fixed load; padding in punch-through programs alone; the mask outside every viewport; the fixed load without iterators | what the performance counters count; the cores evenly busy; the pipes a third used in lit scenes; the cost of punch-through draws between opaque ones; the guard band's margin shaded; registers a pixel on real frames |
| mask-margin | two games' frames replayed with the ISP's mask over a stored part's margin (whole margin, then inside the part's tiles with the draws' region clip), and with the vertex colour read from a fixed-point issue | a mask-update object makes its tile a rendered one; a colour issue without its float bit |
| fragment-conversions | the test driver's fragment programs replayed on five games' frames: the vertex colour from a fixed-point iterator, a texture DOUTI before every iterator, U8888 and ETC1 texels read raw | the same pictures each way; a raw ETC1 read costs more than an F16 one |
| byte-copies | test programs: DMAs at byte offsets, D24S8 and D16 depth buffers read back by DMA at 1x and 2x | U8 copies at any byte; I16ZI16Z's linear rows; a U16 texel read raw; a 2x store's sample rows |
| linear-stores | five colour formats stored LINEAR by the PBE, read back as a texture, blended over by the next render, read by the CPU and by DMA, against a software renderer; games at 1x, 1.5x and 2x MSAA | two- and three-byte LINEAR stores and their LINEAR reads exact |
| compressed-cubes | a test program's compressed cube maps (ETC1, ETC1A4 and U8888 cubes of 16 to 512, one level and mipmapped, every face drawn and hashed) against U8888 copies of the same cubes | ETC1 and U8 cube face slots; TWIDDLED stores off a 128-byte multiple fail |

## Other drivers

| Name | What ran | Established |
|---|---|---|
| linux-sgx | a Linux GPU driver of our own (for an Android port) on the DevKit, rounds over two days, each stop dumped by SceGpuEs4's register list | DMS_CTRL, multi-core event latching, per-core clocks at a job's end, SLC request races, VDM batch numbers, a microkernel polling for a render |
| android-ptla | that Linux driver's 2D jobs, run by its microkernel: copies of parts of twiddled surfaces, whole ones queued from two address spaces, downscales of random texels in six formats checked channel by channel, and its renders' ends with DPM_3D_MEM_FREE in and out of MASTER_EVENT_PDS_ENABLE | part of a twiddled surface leaves the 2D unit busy; MASTER_PTLA_STATUS; the pending event-program start (2D completion, 3D memory free); the downscale's filter |
| android-texfmt | that Linux driver: one texel each of 26 formats (normalised, snorm, packed, F16, F32, 8-, 16- and 32-bit integers, four 32-bit channels in two planes) compared in the program | NORM-off integer reads through F32; raw 32-bit integer reads |
| flatwhich | that Linux driver, es3test flatwhich: three different words, inside the viewport and on a triangle past it, under every issue, VDM and MTE flat setting with COORDISCOL | texture coordinate sets iterate Gouraud inside the viewport; the MTE shade model sets what clipped vertices carry |
| android-flat | that Linux driver: a list triangle's flat uint, float and int (different at each vertex) read back exactly through an RGBA32UI target, Gouraud, FLATSHADE vertex 2, and with the set marked a colour | texture coordinate sets ignore flat shading; iterated words keep 17 significant bits |
| android-mrt | that Linux driver: four targets (one by the PBE, three written by the pixel program with sta32) and an R32UI target 0 written by the program under an emit clipped to nothing | direct pixel stores; an empty emit ends the tile |
| baremetal-lines | a bare-metal payload: the test driver's one-draw recipe, run by the CPU, as a triangle, a line list of 2 and one of 3 indices | an odd-count line list's TA never finishes on its core; the requestors' PIM statuses read 0 after finished TAs |
| android-pim | that Linux driver's dEQP-GLES3 runs stopping at a scene reset, bisected to two cases; their draws alone (es3test restartseq), with and without the count trimmed to whole primitives | an odd-count line list leaves a requestor ACTIVE and the next PIM clear waiting for good |
| android-ui | that Linux driver's launcher recorded off HDMI, a render whose background was transparent | a tile no primitive reaches is skipped whole and keeps memory's colour |
| android-npotwrap | that Linux driver: non-power-of-two LINEAR textures whose texels name themselves, drawn over coordinates −1 to 2 with REPEAT and MIRROR | LINEAR wraps at its size |
| android-zsplit | that Linux driver: draws over a glFlush (red at z 0.5 with stencil 1 on one half, then green at 0.7 and blue at 0.3 where the stencil is 1), d24s8 and d16; dEQP's 222 GLES2 stencil cases | depth and stencil carried across renders by I24ZI8S/I16ZI16Z linear loads and stores |
| android-stencil | that Linux driver: dEQP's 222 GLES2 stencil cases with a depth-stencil config, before and after the stencil test, with and without 2SIDED | 15, 57 and 211 passes: 2SIDED makes back faces take the back words |
| android-pdsreuse | that Linux driver: 3000 and 4000 renders into four targets of different sizes with five pixel program shapes, each waiting for the GPU so the next took the addresses of the one before; in the second set two thirds without a clear, drawing half the target over its load; every pixel read back against a copy on the CPU | the per-kick PDS invalidates keep reused addresses right; a lone texture read with TEXLASTISSUE starts a pixel task |
| android-texcost | that Linux driver's fixed scenes timed by the master's EMU counters, the performance counters read around them: one 960x544 quad of a plain colour, of a texture, of a texture times a colour, of two textures, of a texture at a computed coordinate, and 4096 textured quads; varyings iterated in 4D and in 2D, the first read issued by the PDS, its texel converted to F32, F16 or not at all | an F32-converted read costs the shading over three times an F16 or unconverted one; 2D iterators; the texture read counters count issued reads; the USSE count's calibration holds |
| android-pgo | that Linux driver under Chromium's PGO training runs (Speedometer 3.1, YouTube, Reddit), each GPU stop's register dump and the driver's buffer log | a 4x depth buffer padded in samples overran by the ZLS store; one browser render binning 1758 pages (6.9 MiB of parameters) |
| android-spm | that Linux driver: one render of 150000 and 400000 one-pixel strips past a 16 MiB parameter buffer, at 1x, 2x and 4x, colour, depth and stencil set before and tested after the splits; Sony's out-of-memory path read from program A | a TPC flush never ends with the TA stalled; Sony's abort before a partial 3D; the PDS clocked through it; partial renders exact with the abort, broken free list with LSS partial context |
| android-instancing | that Linux driver: four instances placed by IR1, attributes of divisors 1, 2 and 3 over eight instances, gl_VertexID from a first vertex of 2, instanced index lists; every pixel compared | WRAPCOUNT and IR1; the PDS's data words and temporaries; the divided instance index |
| android-arrays | that Linux driver: 2D arrays read with the address word computed in the program, a layer each row computes with a boundary inside a 2x2 block, in block and per-instance mode; a mipmapped array minified to level 1; a layer rendered to | computed control words in temporaries or primary attributes; one instance's control words for a 2x2 block |
| android-image-atomics | that Linux driver's dEQP-GLES31 image atomics and synchronization runs (ga13-ga23): GPU stops at the next job's PIM clear, the core dumps' requestor and BIF registers, the job counted done before the stop and its address space; then image atomics fetching only the aligned four words holding their word | a data-cache fault on a page past an image left that core's requestors ACTIVE and the next PIM clear waiting; with the fetch inside the image the stops went away |
| android-indirect | that Linux driver's indirect draws and dispatches (dEQP-GLES31 draw_indirect, compute.indirect_dispatch, ga13-ga18): a patch program writes the VDM's index lists into a job's data, the CPU the stream link back after them | the CPU's link lost while the line was dirty in the SLC (the VDM linked to 0); kept, in a line of its own |
| android-pim-open | that Linux driver's dEQP-GLES31 shared_var.work_group_size.float_64_1_1 (ga25-ga29), the stops' core dumps (each core's CLKGATESTATUS, EVENT_STATUS, USE slot registers, BIF fault) and the microkernel lists of the stopped job and the one before, with three kernel changes tried | the state above; the driver without the fix stopped 3 runs of 3 (vk31), with its stores fenced on their own path it ran 3 of 3 (vk30) |
| android-mrt-fence | that Linux driver: gltest's two-target framebuffers (device/sony/vita tests/gltest mrt), the clears apart, the target-1 address probe (PSP2SGX_DEBUG=rtprobe), eleven builds bisected, core dumps (ga31) | a pixel program's store fence with no store before it stops the GPU: a clear of target 0 beside a second target the program writes, its program the fence and the colour, faulted every run; with a store first, or the fence left out, every case ran; storage writes a branch skips in half the pixels, fenced after, ran right (gltest fs:branch, ga32) |
| android-vk-fence | that Linux driver's Vulkan driver: device/sony/vita tests/vk16b's 16-byte texel copies (a compute program run as vertices, each 8x8 group's stores in one branch) and reads, each its own process (vk25, vk27-vk29), dEQP-VK's r32g32b32a32_sint image cases (vk24, vk29), the stops' core dumps | a 32x1 or 1x1 copy, or a 1D read whose upload is one, stopped the GPU every run after a reset until 23x8 and 32x16 copies had run; fenced on the stores' path, 102 dEQP cases ran without a stop and every copy and read was right (vk29) |
| android-fragdepth | that Linux driver's GL and Vulkan drivers writing gl_FragDepth with `depthf` and DEPTHFEEDBACK: dEQP-GLES3 fbo.depth depth_write_clamp and depth_test_clamp (depth gradients from -1 to 2 and -0.5 to 3) for 16-bit, 24-bit and F32 depth (vk34, vk36) | depths under 0 compared equal, depths over 1 did not and were stored (vk34); with the program's minimum with 1 the 10 cases passed (vk36) |
| android-kick | that Linux driver's microkernel: dEQP-VK's sample stopped twice (vk12, vk41) at a transfer job's first poll, the core dumps (the stopped job published last, the run started by a kick, core 0's clocks idle once the run had ended); the fix's counters over boot, gltest load, dEQP-GLES3 and dEQP-VK (vk45) | the CPU's kick during a run that took the same job left the kick's start pending and core 0's PDS busy for the rest of the run |
| android-gltest | that Linux driver's gltest (device/sony/vita tests/gltest) printing what dEQP only fails: image atomics returning old values, SSBO compare chains, occlusion queries around discarding draws | a store before its value's load returned stored the old register; a store overtook an earlier load of its word; with a wdf before stores both went away |
| android-sample-rate | that Linux driver: a pixel program run per sample into 2- and 4-sample textures, each sample writing a special register or fract(gl_FragCoord), every sample read back (device/sony/vita tests/gltest ss:N, ssp:N, ga34) | which special register names a per-sample run's sample at 4x; where such a run iterates |
| gap2 gltest bc | that Linux driver's BC1-BC5 textures (device/sony/vita tests/gltest bc:KIND:W:H, gap2): 64x64 SWIZZLED blocks, 8- and 16-byte, the first blocks forced into BC1's three-colour mode, equal endpoints, the six-value alpha mode and signed -128, every texel fetched and compared with a CPU decode | SWIZZLED block order and bytes for 16-byte blocks as for 8-byte ones; the decode rules in textures.md hold for every texel |
| gap3-iloop | that Linux driver's image copy loops (device/sony/vita tests/gltest iloop, tests/vkiloop; gap3): one compute invocation copying an R32F image texel by texel took 95 ms at 64x64 and 258 ms at 64x64x8 (Vulkan; 320 ms dispatched indirectly), every texel right. Every pixel of a 16x16 target doing the same: 0.81 s at 64x64, 2.55 s at 32x32x8, and at 128x128 and 64x64x8 the kernel's 2 s job timeout, with the list at the PDS cache invalidate, no BIF fault, and core 0's memory-write counter at 0x24E72E against 0x80 on the others. dEQP-VK's synchronization cases with such accesses never passed; each of the cases that stopped after them passed alone (8 of 8) |
| gap3 gltest pvrtc | that Linux driver's PVRTC1 textures (device/sony/vita tests/gltest pvrtc:KIND:W:H[:cube], gap3): 2bpp and 4bpp, RGB and RGBA, mipmapped to 1x1, every block's colours black and white with random modulation so a texel is its own block's; every texel of every level (of every face) fetched and compared. With IMG_texture_compression_pvrtc's padded level sizes: 5457 of 5461 right at 64x64 4bpp, 1315 of 1367 at 64x16, 191 of 510 on an 8x8 cube, all 14 counts reproduced by a model of the unit's reads; with levels down to one block: all of 19 textures right, 256x8, 8x256, 256x4 and 4x256 among them |
| android-msdump | that Linux driver: a 64x64 4-sample texture drawn by a program run per sample naming its pixel and sample, its memory written to a file once rendered (PSP2SGX_DEBUG=msdump; device/sony/vita tests/gltest msl, ga34 request 14) | what a 4x render's plain emits store; what INSTNRINSLOT names |
| android-face | that Linux driver: gl_FrontFacing of a counter-clockwise and a clockwise triangle under both front-face windings, drawn into a framebuffer object and into a pbuffer, whose viewports turn y opposite ways (device/sony/vita tests/gltest face:fbo, face:pb) | what BFCONTROL's bit 0 names |
| android-eotprobe | that Linux driver: the 4x end of tile writing pa0, special registers and every o register's index into o0-o123 before its emit, the target read raw (PSP2SGX_DEBUG=eotprobe,msdump; gltest msl, ga34 requests 15-16) | which o register each stored texel of a 4x plain emit comes from |
| android-sample-id | that Linux driver: gl_SampleID read from each special register in turn (PSP2SGX_SAMPLE_REG), a 4x renderbuffer drawn per sample with its bits as colour and resolved (gltest sid, ga34 requests 17-18); gl_SampleMaskIn at pixel rate (smi), one triangle of a split alone (sid:x1/x2), dEQP's sample programs as they are (dqs, dqb, dqc, dqv; requests 21-31) | which register names a per-sample run's sample; the covered samples at pixel rate; samples lost on split pixels |
| android-scratch | that Linux driver: 4096 compute invocations storing four words each through LOCAL stores and loads of their scratch (gltest scr, PSP2SGX_SCRATCH_PROBE; ga36 requests 1-6), the load's offset word and base varied | the LOCAL mode's per-instance stride; a store's lo16; a fetch's ignored lo16 and one-word skip |
| android-pixel-size | that Linux driver: a fragment program of 64 temporaries writing primary attributes up to pa63 against one writing up to pa59 (gltest spill:30,4 and spill:29,4, ga36 requests 20-22) | PIXELSIZE's five bits: 128 registers a pixel stopped the GPU, 124 ran |
| android-ptla-raw | that Linux driver: linear to twiddled copies of RAW32, RAW64 and RAW128 surfaces at sides 2 to 64 (as far as 16 KiB holds), each texel checked at its Morton index (ptlatest, ga36 request 39) | the RAW formats' twiddle |
| android-copy-layer | that Linux driver: glCopyImageSubData between formats from layer 8 of a 65x65x9 R32I array, drawn by u_blitter's texel fetch with the layer from an iterated coordinate, each texel naming its layer, level and place (device/sony/vita tests/gltest ci:N, ga34) | iterated whole numbers converted toward zero |
| android-lod-varying | that Linux driver: texelFetch of a 256x256 RGBA16F texture of 9 levels, each level its own colour, the level int() of a smooth varying from a vertex attribute alike at every vertex, over dEQP's 4x4 quad grid at five viewport offsets in a 960x544 target, and over a 16x16 two-triangle strip; then with the varying multiplied by 1 + 2^-14 before the conversion (device/sony/vita tests/gltest tfq and lod, cpu40e, cpu40h, tf43g) | iterated whole numbers converted toward zero |
| android-occlusion | that Linux driver: GL_ANY_SAMPLES_PASSED queries on the ISP's visibility counters, around visible, depth-failed and no draws, with a glFlush between a query's draws both ways, a query reused | the VISTEST_IN_MEMORY layout's fields; the cores' counters at ISP_VISREGBASE; counts carrying across renders |
| android-isinf | that Linux driver: Skia's stroke tessellation vertex program (a conic marked by an infinite attribute w) against its C port by transform feedback, isinf as a float equality and as an integer one (gltest skstroke, ga58-ga59) | float VTST equalities with infinities |
| android-int | that Linux driver: native 32-bit integers (IMA32, the integer and bitwise VTST forms, VBW shifts, U16/S16 packs and unpacks), floats to integers in 16-bit halves from exact inputs to ±1.06e9 and 4.3e9, every pixel compared | the U16 pack range; integer words that read as NaN or denormal floats pass through moves unchanged |
| android-npot-mips | that Linux driver: 123x107 2D and 123x107x7 array textures of seven levels, one colour per level and layer, minified to level 2 through mirrored repeat; dEQP-GLES3's 2D array filtering case of that size | where the texture unit places a mipmapped linear texture's levels |
| android-cubes | that Linux driver's cube textures under dEQP's texture cases: mipmapped cubes of 4 and 8 texels a side with their faces touching (the 8-texel one in 2 KiB slots too), every face drawn and compared | small mipmapped cubes' faces touch |
| eot2x | libgxm's 2x MSAA traced | libgxm resolves 2x in the PBE |
| atst8-src0 | U8 fragment programs replayed with the kill word testing the colour itself | ATST8 compares its src0: a U8 colour's alpha, near but not equal to an exact test on the byte |
| msaa2x-trace | libgxm's 1x downscale and 2x MSAA renders under Sony's firmware in an emulator, every register write the kernel and the microkernel made | a 2x render's TE_AA, 3D_AA_MODE, multisample controls, macrotile rounding, region array size, depth layout and resolve emit |
