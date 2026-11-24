# Memory card

The PS Vita memory card is a Memory Stick PRO-type card behind the SoC's MSIF controller at
0xE0900000. `SceMsif` (`msif.skprx`) drives it: it loads small programs into the controller's
micro-sequencer, authenticates the card, and moves sectors by DMA. `SceSdstor` presents the card
as storage.

## Summary

- **The controller runs programs.** SceMsif uploads a short program of 16-bit words for each kind
  of transfer and starts it; the program issues the card's TPC commands, tests the card's status
  and ends with an exit code the driver reads.
- **Transfers move by linked DMA descriptors** of three words each.
- **A card must authenticate before data I/O.** Vendor commands 0x48 and 0x49 set up a session
  and fetch the card's media key, 0x4A authenticates the console to the card, and 0x4B returns an
  ECDSA-224 signature over the media key, checked against a root inside SceMsif.
- **The card's layout** is a raw media ID area and an exFAT `ux0` partition.

## Hardware

| Resource | Use |
|---|---|
| 0xE0900000, 0x1000 | the controller |
| interrupt 60, `SceMsifIns` | insert and remove (subinterrupts 0 and 1: `SceSdstorCardInsert`, `SceSdstorCardRemove`) |
| interrupt 61, `SceMsifSmshc` | the controller |
| ScePervasive2 +0xF40 bit 0 | card inserted |
| ScePervasive2 +0xF44 | insert interrupt state: bit 0 removed, bit 1 inserted |
| ScePervasiveReset, ScePervasiveGate +0xB0 | reset and clock |
| ScePervasiveBaseClk +0xB0 | the clock: 0x10000 = 20, 0x10001 = 40, 0x10002 = 60 MHz; SceMsif selects speed 4, 5 or 6: 20 MHz for the serial bus, 40 for the 4-bit parallel bus, 60 for the 8-bit one |
| 0x1D000000, 0x1000 | a read-as-zero, write-discard page SceMsif uses as a DMA source or sink; gated by ScePervasiveGate +0x178 mask 0x10 |

Both interrupts have priority 128 and target CPU mask 0xF.

## Registers

| Offset | Use |
|---|---|
| +0x00 | command: bit 0 start, bit 2 done, bit 3 acknowledge. The driver writes 0x60 before the parallel-mode program and sets bit 0 to start |
| +0x02 | the word address to start the program at |
| +0x04 | bit 0: controller reset, self-clearing. SceMsif sets it and polls for it to clear before any card access |
| +0x08 | result: bit 6 means the program ended with an exit code in bits 3:0; bits 5 and 7 are other endings |
| +0x10 | the command's sector count |
| +0x20 | the program data port: 16-bit words, stored one after another from the address in +0x02 |
| +0x24 | parameter bytes for the program: the 7 bytes of an EX_SET_CMD |
| +0x28 | a value a program leaves for the driver |
| +0x30 | TPC: bits 10:0 size, bits 15:12 the TPC |
| +0x34 | data FIFO |
| +0x38 | status: bit 8 timeout, bit 9 CRC error, bit 12 ready, bit 14 FIFO ready |
| +0x3C | system control: bits 7:6 bus mode (01 serial), bit 15 reset |
| +0x80, +0x84, +0x88 | port 0 DMA descriptor: address, next, size and flags |
| +0x90, +0x94, +0x98 | port 1 DMA descriptor |
| +0xA0 | configuration, written at card bring-up by SoC revision: below 0x100, bits 14:8 = 3 (0 on a PS TV); at 0x100, bits 23:16 and 3:0 = 0x35 and 0xC, or 0x07 and 0xA from hardware info 0x800000 on. SceMsif keeps it across its controller reset |

**DMA descriptors** are three words: a physical address, the address of the next descriptor and
a flags-and-length word whose low 16 bits are a word count; bit 30 links to the next descriptor.
A long transfer is a chain.

The controller's interrupt status reports command end (CED) with bit 3 as the acknowledge; the
interrupt handler also checks bit 2 of the card status for an error.

## The micro-sequencer

Program memory is 0x100 words; SceMsif refuses a program that would not fit, and loads every
program at word 0. The sequencer's registers are the host's offsets plus 0x80: its register 0xB4
is the host's data FIFO +0x34 and 0xB8 the host's status +0x38.

| Program | Words | Use |
|---|---|---|
| parallel-mode set-up | 0x24 | run after switching to the parallel bus; leaves a value in +0x28 |
| write | 0x34 (parallel), 0x38 (serial) | sector writes |
| read | 0x3B (parallel), 0x41 (serial) | sector reads |

The serial variants issue GET_INT (TPC 0x7001, one byte) and test the byte in the high half of
register 0xB4; the parallel ones test the low byte of 0xB8 directly.

| Encoding | Meaning |
|---|---|
| `aCdd` | branch. Bit 7 of dd is always set; bits 6:0 are a signed word displacement from the branch itself. `a2` is unconditional; `a0` and `a1` follow a test, one for each outcome |
| `4r00 iiii` | load register r with an immediate. Register 7 holds the exit code (1, 3, 4, 0xA, 0xB); register 4 takes 0x03E8, by its value a millisecond timeout |
| `89rr aaaa mmmm`, `8arr aaaa mmmm` | test register rr: true when ((register ^ a) & ~m) == 0. `89b8 0080 ff7e` is "CED set, CMDNK clear". rr = 00 tests the value the previous test loaded |
| `27xx tttt`, `24xx tttt` | issue the TPC word tttt as +0x30 takes it: `9807` is EX_SET_CMD with the 7 parameter bytes, `2a00` and `da00` READ_LONG_DATA and WRITE_LONG_DATA of 0x200 bytes |
| `34xx tttt …` | a TPC with inline data: `3421 9007 2500 0000 0000 0000` sends the PRO STOP command (0x25) after an error |
| `62a9` | store register 6 to +0x28 |
| `0301` | at word 1, where every exit jumps: the end, with register 7 as the exit code |
| `0000` | no operation |

**Bus speed.** SceMsif brings a card up on the 4-bit parallel bus at 40 MHz. Its 8-bit mode
(card system parameter 0x40, +0x3C bit 6, 60 MHz) is only ever re-applied on resume, and the
card has no pins for it: nine contacts, four of them data. On a DevKit the 4-bit bus also
runs at 60 MHz: reads and writes come back right, at 24 us a sector against 33.5 (19.7
against 14.4 MB/s in 128 KiB commands). A command costs about 0.4 ms before its first
sector at either clock, and +0xA0 changes neither figure.

A block command in PIO form, as Linux's driver and xerpi's bare-metal code use it: EX_SET_CMD
carries the command, count and sector through the data FIFO, the card raises BREQ, and each
sector is one READ_LONG_DATA or WRITE_LONG_DATA TPC of 0x200 bytes; BREQ follows a sector while
more remain, CED the last one.

## Authentication

The card speaks standard Memory Stick PRO TPCs plus four vendor commands; 0x48 and 0x49 must run
before any read.

| Command | Direction | Content |
|---|---|---|
| 0x48 | to the card, 32 bytes (WRITE_SHORT_DATA) | an 8-byte session followed by the generation byte from `rmauth_sm` function 1, then zeros |
| 0x49 | from the card, 64 bytes | +0x00 the 16-byte media key, +0x10 card information, +0x18 a challenge, +0x20 an 8-byte tag: 2-key 3DES-CMAC over the first 32 bytes followed by the session |
| 0x4A | to the card, 32 bytes | the first 8 bytes are the CMAC of session and challenge; unlocks normal data I/O |
| 0x4B | from the card | a version word and two 28-byte ECDSA signature integers, big-endian |

After 0x49 SceMsif calls `rmauth_sm` function 2 (request size 0x60, the media key at +0x40),
which derives the 3DES key from the media key and installs it in DMAC5 key ring slot 0x1C; the
following transfers use DMAC command 0x0F003241, 3DES ([DMA](dmac.md)).

SceMsif hashes the media key with SHA-224 and verifies the 0x4B signature against an ECDSA-224
root. The root and its curve are in SceMsif's text as a 0xE0-byte table encrypted under a key
from portability class 4; decrypted it is eight big-endian 28-byte integers: root X, root Y, p, a,
b, n, generator X, generator Y, on a curve with a = p − 3. The mount path in 3.65 does not always
issue 0x4B.

## The card's layout

A raw area of type 0xD at 0x400000, size 0x400000 — the media ID — and an exFAT partition of
type 0x8, `ux0`, from 0x800000. The exFAT metadata starts at sector 0x4000.

`ux0` has two FATs and two allocation bitmaps (TexFAT's layout, `NumberOfFats` 2), and the Vita OS
keeps only the pair `VolumeFlags.ActiveFat` names: on a DevKit's 7652 MiB card, 32 KiB clusters,
the other pair differed from it in 116173 FAT entries and 202100 bitmap bits, its bitmap missing
most files' clusters. A writer outside the Vita OS reads and writes only the active pair. On the
same card 45067 clusters (1.4 GB) were marked used that no file held: what forced power-offs
during the Vita OS's own writes leave, which only a file system check gives back. The Vita OS
counts them as used. [dk: an image of the whole card, read raw from Linux]

On a console without internal `ux0` storage Syscon NVS byte 0x486 is 0xFF and `ux0` comes only
from the card ([Syscon](syscon.md#nvs)).
