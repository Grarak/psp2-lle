# One triangle, register by register

A 64x64 RGBA8 render of one flat triangle over a background colour, with the CPU writing every
register and polling for completion: no microkernel, no command buffers, no interrupts. This
sequence ran on the DevKit on bare metal and draws exactly: 3584 pixels of 0xFF202020 and 512
of 0xFF0000FF [dk: first-render]. It follows Sony's register order, traced from the firmware
[fw trace: ta-overlap]; every value below is either Sony's or was measured to work.
Run with the GPU powered and started ([registers.md](registers.md)).

Register offsets are from 0xE8400000; "+cores" means the offset written in each core's bank too
(bank 0 + 0x8000 + n × 0x4000). Bank-0 writes reach all four cores; the event clears do not
([events.md](events.md)).

## Memory

One 4 MiB GPU window, mapped VA = PA through one directory entry and one page table
([memory.md](memory.md)); J is the job base, here also every requestor base:

| Name | Offset from J | Size | |
|---|---|---|---|
| PT | +0x000000 | 0x40000 | the DPM page table, zeroed, then the free list |
| PAGES | +0x040000 | 418 × 4 KiB | parameter pages 64..481 |
| RGN0-3 | +0x1E2000 + c × 0x300 | 0x300 each | the TE cores' region arrays, 64-byte aligned |
| EXTZ | +0x1E2C00 | 0x300 | a spare region block, zeroed |
| TPC0-3 | +0x1E2F00 + c × 0x200 | 0x200 each | tail-pointer caches, zeroed |
| BGREC | +0x1E3700 | 128 | the background record |
| FB | +0x1E4000 | 0x4000 | 64x64x4, stride 256 bytes |
| STREAM | +0x1EC000 | 13 words + 256 zero bytes | the vertex data master's stream |
| STATE | +0x1EC200 | 96 | the MTE state packet |
| VERTS, INDICES | +0x1EC300, +0x1EC340 | 48, 6 | |
| PDS programs | +0x1EC400 | 64-byte slots | |
| CV, CF | +0x1ED000, +0x1ED400 | 0x400 each | vertex and pixel USSE code, 64-byte aligned |

## One-time set-up

| Register | Value |
|---|---|
| BIF_DIR_LIST_BASE0 0x0C84 and BASE7 0x0C50, in bank 0, the master, cores 0 and 1 | the directory |
| BIF_CTRL_INVAL 0x0C34 (same banks) | 0, then 8 |
| USE_CODE_BASE0 0x0A0C (vertex) | CV >> 6 |
| USE_CODE_BASE1 0x0A10 (pixel) | CF >> 6 \| 1 << 26 |
| TA_CLK_GATE 0x0310 +cores | 1 |

## The TA

**Before it** (GPU idle):

| Register | Value |
|---|---|
| MASTER_SLC_CTRL_FLUSH 0x4D2C | 0x10; poll 0x4D10 bit 1; clear 0x4D14 = 2 |
| MASTER_SLC_CTRL_INVAL 0x4D28 | 1; poll 0x4D10 bit 0; clear 0x4D14 = 1 (idle only, before the CPU writes) |
| (the CPU writes every structure below) | |
| core 0's EVENT_OTHER_PDS_EXEC 0x8A68, DATA 0x8A6C | an idle event program, 1 (so the master's event enables run nothing of ours mid-render) |
| DCU_ICTRL 0x0810, TCU_ICTRL 0x0808, USE_CACHE 0x0A08 | 1 each |
| 0x043C, PDS_INV0 0x0AD0, PDS_INV1 0x0AD4, PDS_INV_CSC 0x0AE0 | 1 each; poll 0x0138 & 7 = 7; clear 0x0140 = 7 |
| CLKGATECTL2 0x0004 | 0x0A8A4A6A |
| DMS_CTRL 0x0A74 | 0x0E208200 (Sony's TA value is 0x0D208200) |

**Requestor bases and the DPM's free list** ([dpm.md](dpm.md)):

| Register | Value |
|---|---|
| BIF_TA_REQ_BASE 0x0C90, BIF_3D_REQ_BASE 0x0CAC | J |
| BIF_ZLS_REQ_BASE 0x0CB0 | 0 (the depth bases are offsets from it) |
| DPM_TA_ALLOC_PAGE_TABLE_BASE 0x0618 | PT |
| DPM_TA_ALLOC_FREE_LIST 0x061C | 0x01E10040 (tail 481, head 64) |
| DPM_TA_ALLOC 0x0648 | 0x01E00000 |
| DPM_START_OF_CONTEXT_PAGES 0x0638 | 0 |
| DPM_TA_PAGE_THRESHOLD 0x0620, PDS 0x0614, ZLS 0x0624 | 0x1B2, 0x80, 0x80 |
| DPM_TA_GLOBAL_LIST 0x0628 | 0x10180 |
| MASTER_DPM_DRAIN_HEAP 0x480C | 0xFFFFFFFF |
| DPM_CONTEXT_PB_BASE 0x0664 | 3 |
| DPM_TASK_TA_FREE 0x0684 | 1; poll **bank 0's** 0x0118 bit 0; clear 0x0114 = 1 |

**TE and MTE** ([ta.md](ta.md)):

| Register | Value (64x64) |
|---|---|
| TE_AA 0x0204 | 0 |
| TE_MTILE1, TE_MTILE2 0x0208, 0x020C | 0x01004004 |
| TE_SCREEN 0x0210 | 0x00001001 |
| TE_MTILE 0x0214 | 0x10 |
| TE_PSG 0x0218 | 0x00400000 |
| TE_PSGREGION_BASE 0x821C/0xC21C/0x1021C/0x1421C | RGN0-RGN3 |
| TE_TPC_BASE 0x8220/0xC220/0x10220/0x14220 | TPC0-TPC3 |
| MTE_CTRL 0x023C | 0xA2 |
| MTE_WCOMPARE, MTE_WCLAMP 0x0240, 0x0244 | 0x358637BD |
| MTE_SCREEN 0x0248 | 0x0003F03F |
| MTE_FIXED_POINT 0x0388 | 0 |
| MTE_MULTISAMPLECTL 0x0250 | 0x88 |
| VDM_CTRL_STREAM_BASE 0x0238 | STREAM |

**The scene reset**, in this order:

| Step | Register | Value |
|---|---|---|
| 1 | DPM_STATE_CONTEXT_ID 0x0630 | 0 |
| 2 | MASTER_VDM_PIM 0x435C | 1 (CLEAR) |
| 3 | MASTER_DPM_TASK_DPLIST 0x4368 | 1 (CLEAR) |
| 4 | TE_RGNHDR_INIT 0x0380 | 1 |
| 5 | 0x0630 | 8 |
| 6 | DPM_TASK_STATE 0x0694 | 2 (clear) |
| 7 | DPM_TASK_CONTROL 0x0698 | 2 (clear) |
| 8 | MTE_OTPM_OP 0x024C | 1 |
| 9 | poll 0x012C for 0x00100240 (OTPM_INV, DPM_CONTROL_CLEAR, DPM_STATE_CLEAR) | clear 0x0134 = 0x00100240 |
| 10 | poll 0x8118 bit 5 (TE_RGNHDR_INIT_COMPLETE; it latches in every core) | clear 0x0114 = 0x20 |
| 11 | poll 0x4360 bit 0 (CLEARED), 0x436C bit 0 (CLEARED) | then 0x4370 = 1 (clears that event) |

**The kick:**

| Register | Value |
|---|---|
| DPM_MTILE_ABORTED 0x0750 | 0 |
| TE_STATE 0x0274 +cores | 0 |
| TE_PSG 0x0218 | 0x01400000 (ENABLE_CONTEXT_STATE_RESTORE; Sony's 0x03400000 with a depth buffer) |
| clear 0x0134 and 0x4134 | 0x2000 |
| **VDM_START 0x0200** | **1** |

**Its end:**
1. poll TA_FINISHED (bit 13) in 0x412C, 0x012C or 0x812C;
2. per core, poll CLKGATESTATUS (0x8008, 0xC008, 0x10008, 0x14008) & 0x00100048 = 0;
3. 0x4320 = 1, 0x4320 = 0, 0x0320 = 1, 0x0320 = 0 (the VDM batch numbers);
4. clear 0x2000 in 0x0134 and 0x4134;
5. MASTER_DPM_PROACTIVE_PIM_SPEC 0x4800 = 0x1FFF;
6. TE_TPCCONTROL 0x0224 = 0x40000000; poll 0x012C bit 10 (TPC_FLUSH); SOFT_RESET 0x0080 = 0x40,
   then 0; clear 0x0134 = 0x400.

## The 3D

**The DPM's 3D side:**

| Register | Value |
|---|---|
| 0x0630 | 8 |
| DPM_3D_PAGE_TABLE_BASE 0x0600 | PT |
| DPM_3D_FREE_LIST 0x0604 | 0x01E10040 (Sony: the head one on) |
| DPM_3D 0x064C | 0x01E00000 |
| DPM_START_OF_3D_CONTEXT_PAGES 0x0660 | 0 (Sony 0x10001) |
| DPM_CONTEXT_PB_BASE 0x0664 | 5 |
| DPM_TASK_3D_FREE 0x0680 | 1; poll bank 0's 0x0118 bit 1; clear 0x0114 = 2 |
| DPM_3D_DEALLOCATE 0x063C | 0 (Sony 3) |
| DPM_PARTIAL_RENDER 0x0658 | 0 |

**The ISP, PBE and pixel event:**

| Register | Value |
|---|---|
| ISP_VISREGBASE 0x84C0 +cores | 0 |
| ISP_RENDBOX1/2 0x040C, 0x0410 | 0 |
| PIXELBE 0x0400 | 0x80 |
| ISP_RENDER 0x0404 | 0 |
| ISP_RGN_BASE 0x0408 (core 0) | RGN0 |
| MASTER_ISP_RGN_BASE1-3 0x4510, 0x4514, 0x4518 | RGN1-RGN3 |
| MASTER_ISP_RGN 0x451C | 0x300 |
| ISP_IPFMISC 0x0414 | 0 |
| ISP_OGL_MODE 0x0418 | 1 |
| ISP_PERPENDICULAR, CULLVALUE 0x041C, 0x0420 | 0x1E3CE508 |
| ISP_ZLS_EXTZ_RGN_BASE 0x850C +cores | EXTZ |
| ISP_DBIAS 0x0424 | 0xE9 |
| 3D_AA_MODE 0x042C, 4KX4K_RENDER 0x044C | 0 |
| ISP_ZLSCTL 0x0480, the depth and stencil bases 0x0484-0x0490 | 0 |
| ISP_BGOBJDEPTH 0x04B8 | 0x3F800000 |
| ISP_BGOBJ 0x04BC | 0x300 (MASK, ENABLEBGTAG) |
| ISP_BGOBJTAG 0x04C4 | (BGREC − J) >> 4 \| 2 << 24 |
| ISP_MULTISAMPLECTL, CTL2 0x04C8, 0x04CC | 0x88, 0x188 |
| ISP_TAGCTRL 0x04DC | 8 |
| ISP_MTILE1/2, ISP_MTILE 0x0520-0x0528 | 0x01004004, 0x01004004, 0x10 |
| DOUBLE_PIXEL_PARTITIONS 0x0148 | 0 |
| EVENT_PIXEL_PDS_EXEC, DATA, INFO 0x0A5C-0x0A64 | the pixel event program, 3, 0x4000 |
| PDS_PP_INDEPENDANT_STATE 0x14AE8, 0x10AE8, 0xCAE8, 0x8AE8 | 0 |
| DCU_ICTRL, TCU_ICTRL, USE_CACHE (bank 0) | 1 each; poll 0x0118 bit 7 and 0x012C bit 26; clear |
| 0x043C, PDS_INV1, PDS_INV_CSC | 1, 1, 1; poll 0x0138 & 5; clear 0x0140 = 5 |
| **ISP_START_RENDER 0x0428** | **1** |

**Its end:**
1. poll PIXELBE_END_RENDER (bit 18) in 0x812C (or 0x412C, 0x012C);
2. per core, poll CLKGATESTATUS & 0x186 = 0;
3. clear 0x0134 (+cores) and 0x4134 = 0x00040001;
4. CLKGATECTL2 0x0004 = 0x0A8A8AAA;
5. SLC flush, then invalidate; then the CPU reads FB.

## The structures

**USSE code** (64-bit words; index = byte offset / 8 from the window):

| Program | At | Words |
|---|---|---|
| copy_state | CV+0x40 | `fa44070000000000 f800094000000000 48830280a00c0000 e9833084a0000000 f920000000000000 50a1f009a0000000 50a17009a2000800 fb2f4000a0200000` |
| copy_terminate | CV+0x80 | `fa44070000000000 f800094000000000 48830280a00c0000 e9833084a0000000 f920000000000000 50a11009a0000000 fb2f4000a0200000` |
| vertex | CV+0xC0 | `fa44070000000000 f800094000000000 0881008190000002 0885010190248002 0881008190400042 0883010150400082 fb275000a0200000` (o0-o2 = pa0-pa2, o3 = 1.0, emit) |
| bg_fs | CF+0x40 | `fa44070000000000 fca3f19100002020 f804014000000000` (`limm o0 = 0xff202020`, SKIPINV, END) |
| end of tile | CF+0x100 | `fa44070000000000`, six `limm r0-r5` of the PBE words, `fb24000001200082` (`emitpix.freep`) |
| tri_fs | CF+0x140 | `fa44070000000000 fca3f181000000ff f804014000000000` |

A pixel program carries its colour as an immediate: a colour given through the pixel primary's
DOUTA drew noise ([pds.md](pds.md)). Without SKIPINV a quad's uncovered instances write o0 too,
and the triangle grows to whole 2x2 quads.

**PDS programs** (32-bit words: data units, then code):

| Program | Units | Words |
|---|---|---|
| state copy | 2 | `STATE 00000017 0 0 \| 00000080 0 0 0 \| 07018113 070401a5 af000000` |
| vertex fetch | 2 | `VERTS 00000003 00000010 0 \| 00000180 0 0 0 \| 67800072 2f0191a3 030401f5 af000000` (IR0 × 16, `movsa` DOUTD, DOUTU) |
| pixel primary (tri_fs) | 2 | `0 0 0 0 \| 00000281 00000002 0 0 \| 070401a5 af000000` (DOUTU only) |
| background primary | 2 | the same, starting bg_fs |

**The stream** (STREAM):

| Word | Value | |
|---|---|---|
| 0, 1 | `0x4406EC40`, `0x12022206` | the state block |
| 2-7 | `0x81C00003`, INDICES, `0x70000000`, 0, `0x7406EC44`, `0x03800302` | the index list: 3 triangle indices, 16-bit, the vertex PDS program |
| 8, 9 | `0x4406EC48`, `0x0800E100` | a vertex secondary (empty) |
| 10, 11 | `0x6406EC4C`, `0x1A022201` | the terminate state |
| 12 | `0xC0000000` | TERMINATE |

**The MTE state** (STATE, here with J = 0x40500000):

```
0000dfff 01d00200 00000000 0e000000 01d00200 00000000 0e000000 0c06ec54
08018000 1406ec58 80000001 00000001 42000000 42000000 42000000 42000000
3f000000 3f000000 00000000 04001000 3727c5ac 00008000 00000000 00000000
```

The presence header; ISP A, B, C front and back (opaque, ALWAYS, no depth write); the secondary
PDS pointer, the DMS word, the primary pointer; the region clip; the viewport (centre 32, scale
32 on x and y; z centre and scale 0.5); WRAP; position-only outputs with W; WCLAMP; MTE control
WCLAMPEN; TEXSIZE and TEXFLOAT 0.

**Vertices**: (−0.5, −0.5, 0.25, 1), (0.5, −0.5, 0.5, 1), (0, 0.5, 0.75, 1), indices 0, 1, 2:
pixels (16, 16), (48, 16), (32, 48). Pixel row y is memory row y.

**The background record**: the background's PDS words, then the corners (0, 0), (64, 0), (0, 64)
as (x + 1024) × 16 << 16 | (y + 1024) × 16, depth 1.0.

**The PBE words**: `00010000 FB 0000001f 00000000 22000000 0003f03f`: U8888 stored as is, the
address, stride 64 pixels, 64x64, clip to 63, 63.

**The page table**: PT[64] = 0xFFFF0041, PT[p] = (p − 1) << 16 | (p + 1) up to PT[481] = 0x01E0FFFF.

## Rules this sequence follows

- Fresh addresses for every program that changes; else soft-reset the PDS with the USE
  ([pds.md](pds.md)).
- DMS_CTRL set, or no vertex task is served.
- Every core's clocks idle before the job is over.
- SLC invalidates only while idle.
- A power cycle before staging a new scene on a core that ran a TA (TE_STATE keeps its value).
