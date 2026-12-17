# DMA controllers

The SoC's seven DMA controllers, DMAC0 to DMAC6: one register layout, one descriptor (tag)
format and one command word, with crypto, hashing and random numbers on DMAC5. `SceKernelDmacMgr`
(`dmacmgr.skprx`) owns DMAC0–4 and DMAC6; `SceSblSsMgr` drives DMAC5
([SceSblSsMgr](security/ssmgr.md)).

## Summary

- **Every channel is 0x80 bytes of registers.** A transfer is either one-shot, from the channel
  registers, or a chain of 32-byte tags in memory.
- **The command word selects the operation.** Copy, fill and random numbers work everywhere; AES,
  DES, SHA and HMAC need DMAC5's crypto engine and its key ring.
- **DMAC4 is the audio and peripheral controller**: 16 channels behind four interrupt gates, with
  modulo addressing for FIFO ports.
- **DMAC5's key ring holds 32 keys of 0x20 bytes.** The secure world loads most slots; the ARM
  side can write a few.

## Controllers

| Controller | Base | Channels | Interrupts | Use |
|---|---|---|---|---|
| DMAC0 | 0xE3000000 | 2 | 112, 113 | main memory copies |
| DMAC1 | 0xE3010000 | 2 | 114, 115 | main memory copies |
| DMAC2 | 0xE5000000 | 2 | 116, 117 | CDRAM copies |
| DMAC3 | 0xE5010000 | 2 | 118, 119 | CDRAM copies |
| DMAC4 | 0xE0400000 | 16 | 120–123 (gates 0–3) | audio and peripheral FIFOs |
| DMAC5 | 0xE0410000 | 2 | 124, 125 | crypto, hashing, random numbers |
| DMAC6 | 0xE50C0000 | 2 | 126, 127 | Tool (DevKit) SoCs only; the debug SDIO's DMA |

All interrupts have priority 128. SceKernelDmacMgr registers them from one table
(`SceDmacmgrDmac0Ch0` … `SceDmacmgrDmac4Gate3`); DMAC4's four gates are targeted at CPU 3 (mask
0x80000). DMAC6 exists only on Tool silicon and SceKernelDmacMgr registers its interrupts only
when DIP switch 0xC0, 0xC1 or 0xC2 is set.

ScePervasiveReset and ScePervasiveGate +0x50 to +0x68 are DMAC0–6. ScePervasiveBaseClk +0x1F0 is
DMAC5's clock: 1 = 41, 2 = 83, 3 = 133, 4 = 166 MHz.

## Channel registers

| Offset | Register |
|---|---|
| +0x00 | source address |
| +0x04 | destination address, or a key ring slot with command bit 28 |
| +0x08 | length: bits 23:0 the byte count; on DMAC4 and DMAC6 bits 27:24 and 31:28 the source and destination modulo |
| +0x0C | command |
| +0x10 | source key ring slot |
| +0x14 | IV pointer, or the SHA context pointer |
| +0x18 | block size; on DMAC4 the bursts a request moves: bits 31:16 the destination's, 15:0 the source's, in bytes |
| +0x1C | control: write 1 to start a one-shot transfer, 0 to cancel |
| +0x20 | chain start: the physical address of the first tag with bit 0 set; writing it starts the chain |
| +0x24 | status |
| +0x28 | interrupt status: bit 0 complete, bit 1 error; write the value back to clear |
| +0x2C, +0x30 | coherency masks (data, IV) |
| +0x34 | the fill value of SET |
| +0x3C | the current random number generator output (DMAC5): a new word on every read |
| +0x40–+0x48 | source, destination and length of a failed operation; on a running DMAC4 chain +0x48 holds the bytes the current tag has left (with its modulo fields) |
| +0x4C | the address of the tag being executed |

SceKernelDmacMgr's interrupt handler walks its own list of tags and compares each tag's physical
address with +0x4C to find how far the chain got.

**Status.** Bit 0 busy, bit 1 aborted, 0x8000 start error, 0x10000 read error, 0x20000 write
error, 0x40000 illegal configuration, 0x80000 tag error, 0x100000 zero-byte error.

**Bus errors.** The ordinary controllers have bus error address and attribute registers at
+0x110 and +0x114 and their secure variants at +0x118 and +0x11C; DMAC4 has the same block at
+0x810–+0x81C. +0x100 and +0x104 are written by SMCs 0x168 and 0x169.

**Modulo addressing.** A modulo selector of 1–6 wraps the source or destination address within a
window of 1, 2, 4, 8, 16 or 64 bytes, which is how DMAC4 reads and writes a FIFO port that sits
at one address.

## Tags

A tag is eight words, and the chain ends at a next pointer of 0xFFFFFFFF:

| Offset | Field |
|---|---|
| +0x00 | source |
| +0x04 | destination |
| +0x08 | length (with modulo fields) |
| +0x0C | command |
| +0x10 | source key ring slot |
| +0x14 | IV or SHA context |
| +0x18 | block size |
| +0x1C | next tag, its address with bit 0 set |

## The command word

| Bits | Meaning |
|---|---|
| 6:0 | operation, below |
| 7 | use the external key registers instead of a key ring slot |
| 9:8 | key size: 0 = 64, 1 = 128, 2 = 192, 3 = 256 bits |
| 11:10 | hash mode: 0 one-shot digest, 1 init, 2 result, 3 update |
| 12 | raise the completion interrupt for this tag |
| 18:14 | DMAC4: the request the source waits on; 0 none |
| 23:19 | DMAC4: the request the destination waits on; 0 none |
| 24, 25 | source, destination coherent with the L2 cache |
| 26, 27 | IV read, IV write coherent |
| 28 | the destination is a key ring slot, not an address |

| Operation | | Operation | |
|---|---|---|---|
| 0x00 | copy | 0x0C | set (fill) |
| 0x04 | random numbers | | |
| 0x01, 0x02 | AES-ECB encrypt, decrypt | 0x41, 0x42 | DES-ECB encrypt, decrypt |
| 0x09, 0x0A | AES-CBC encrypt, decrypt | 0x49, 0x4A | DES-CBC encrypt, decrypt |
| 0x11, 0x12 | AES-OFB encrypt, decrypt | 0x19, 0x1A | AES-CFB encrypt, decrypt |
| 0x21, 0x22 | AES-CTR encrypt, decrypt (LE 128-bit counter; byte-reverse IV for NIST BE CTR) | 0x3B | AES-CMAC |
| 0x03, 0x0B, 0x13 | SHA-1, SHA-224, SHA-256 | 0x23, 0x2B, 0x33 | HMAC-SHA-1, -224, -256 |

The IV is read from the tag's IV pointer and written back there; the CTR counter advances per
block. A one-shot digest (hash mode 0) is written to the destination; init, update and result
use the SHA context at +0x14. PFS authenticates `files.db` with a one-shot HMAC.

DMAC5 has two external key registers of 0x40 bytes, at +0x200 for channel 0 and +0x280 for
channel 1.

**DMAC5 under a bare-metal payload.** After the Vita OS has suspended into a payload, DMAC5
keeps register writes and +0x3C gives a new word on every read, with ScePervasiveGate +0x64
and BaseClk +0x1F0 reading 0 and no SMC made. A one-shot RNG operation (command 4, 0x40
bytes) does not start there: status and interrupt status stay 0. SceSblSsMgr's own draw is a
tag chain through SceKernelDmacMgr.

## DMAC5's key ring

The key ring at 0xE04E0000 holds 32 slots of 0x20 bytes at +0x000–+0x3FF. At reset
`non_secure_access` at +0x400 reads 0x200000FF — slots 0–7 and 0x1D are accessible from the
non-secure kernel — and +0x404 reads 0xFFFFFFFF.

| Slot | Contents |
|---|---|
| 0x00–0x07 | writable from the ARM side |
| 0x1B | the non-secure kernel's core dump key, set by the secure kernel's command 0x1001 from Cmep keyring 0x51A ([Core dumps](security/coredump.md)) |
| 0x1C | removable media authentication, set by `rmauth_sm` function 2 and used by SceMsif ([Memory card](memory-card.md)) |
| 0x1D | writable from the ARM side |
| 0x1E, 0x1F | MagicGate, set by `mgkm_sm` |

## DMAC4's gates

DMAC4 raises one of four interrupts, gates 0–3. Each gate has a summary word at +0x900 + g × 8
and a mask at +0x904 + g × 8, each covering all sixteen channels; +0x920–+0x93F hold four more
gate controls that the secure SceKernelIntrMgr configures.

SceKernelDmacMgr writes the masks 0xFFFF, 0, 0, 0 at start and again on resume, so every channel
completes on gate 0. Before it stops a channel it clears that channel's bit in all four masks.
Its gate handler walks all sixteen bits of the summary it reads.

**Requests.** On DMAC4 each side of a transfer may wait on a peripheral's request: the
destination's in command bits 23:19, the source's in 18:14, each moving the burst that the block
size register gives for that side. `SceAudio`'s tags use:

| Request | As destination | As source | Burst |
|---|---|---|---|
| 0x0E | | I2S1's FIFO | 0x80 |
| 0x14 | I2S7's FIFO | | 0x80 |
| 0x15 | SrcMix0 input A | SrcMix0 output | 0x10 |
| 0x16 | SrcMix0 input B | | 0x10 |
| 0x17 | SrcMix1 input A | SrcMix1 output | 0x10 |
| 0x18 | SrcMix1 input B | | 0x10 |
| 0x19 | SrcMix2 input A | SrcMix2 output | 0x10 |
| 0x1A | SrcMix2 input B | | 0x10 |
| 0x1B | the SPDIF port | | 0x100 |

Memory into I2S7's FIFO on request 0x14 runs at the sample rate with a destination burst of 0x80
(192,000 bytes in 998.8 ms at 48 kHz, from Linux on the DevKit). With a burst of 0, 0x10 or 0x100
the transfer moves 32 to 64 bytes and stops. Memory into the SPDIF port on request 0x1B with a
destination burst of 0x100 runs at 48 kHz too (channel 7, from Linux on the DevKit).

The audio paths and their channel assignments are in [Audio](audio.md#the-sample-data-path).
