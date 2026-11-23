# VCP: framebuffer capture

VCP is the DECI4p protocol through which Target Manager captures the screen of a DevKit.
`deci4p_vcp` registers protocol **0x0002B000**. It adds flag 0x200 when DIP switch 0xC3 is clear,
which puts it on the USB unit (node 0xA100, USB device 054C:04CD); with that setting it does not
answer on the CP's SDIO route (node 0xA000, reached through the CP's USB device 054C:0432). On a
DevKit both USB devices appear on the PC through the one mini-USB cable. The packet header and
DCMP are in [DECI4p](README.md).

VCP copies the final display framebuffer through Sony's display capture functions. It does not
read the GPU.

## Requests

Offsets are into the payload, after the 16-byte DECI4p header.

| Request | Reply | Request payload | Meaning |
|---|---|---|---|
| 0x10 | 0x11 | u32 op, u32 (1 \| selector << 16), u32 pid | capture a frame and return its size; pid 0, or a 12-byte payload without it, selects the owner of the slot |
| 0x14 | 0x15 | u32 op, u32 first row, u32 row count | read captured rows, RGBA8888 |

Each reply starts with u32 op and u32 status.

- The capture reply is 28 bytes; width and height are u32 at payload offsets 16 and 20.
- The row reply is u32 op, u32 status, u32 rows returned, then rows × width × 4 bytes of pixels.

## Selectors

The selector is head << 1 | slot. VCP passes it as
`ksceDisplayGetProcFrameBufInternal(pid, selector >> 1, selector & 1, …)`; `SceDisplay` keeps one
framebuffer per head and slot for each process. An application's `sceDisplaySetFrameBuf` fills
slot 0, the shell's frame is in slot 1. On the home screen selectors 1 and 3 answer and 0 fails
with **0x2B002** (no owner); while an application runs, selectors 0 and 2 return its frame (the
same bytes) and 1 and 3 fail with 0x2B002. A client should try selector 0 and then 1.

The copy is SceDisplay's `ksceDisplayCaptureFrameBufDMACInternal`: it waits for a vertical
blank, allocates a DMA operation on the DMAC2/DMAC3 pair (the CDRAM controllers, assignment
0x11), builds a chain of one tag per scanline — 544 tags of 0xF00 bytes for the 960 × 544 screen —
queues it and waits for it ([DMA](../dmac.md)).

Measured on a DevKit: a full 960 × 544 capture over USB takes about 5.4 s.
