# Cmep / F00D

The security processor at the root of the PlayStation Vita's trust chain: a Toshiba MeP core
inside the SoC, called Cmep or F00D. It runs before the ARM, builds the keyring, and releases the
ARM from reset. Only the ARM secure world can reach its registers or take its interrupts. This
page describes the core, its memory, its boot chain, the mailbox the ARM drives it through, its
crypto engines, and the keyring. It draws on the PS Vita developer wiki (the Cmep, F00D, Bigmac,
Secure Kernel, Second Loader, SLSK and Ernie pages) and on the plaintext MeP firmware images that
ship inside the firmware.

## Summary

- **The Cmep boots first and releases the ARM.** Its boot ROM (First Loader) seeds the most
  secret keys, then runs Second Loader and the secure kernel from the SLB2 partition. The secure
  kernel tells Syscon to release the ARM at address 0, where the ARM secure boot begins.
- **The ARM talks to it through one mailbox** at 0xE0000000: the ARM writes a command and a buffer
  address, the Cmep answers with a status word and raises an interrupt.
- **Its crypto engines are Bigmac and Bignum.** Bigmac is a DMAC5-like AES / DES / SHA / HMAC
  engine that can take its key from a keyring slot; Bignum is the modular-arithmetic unit for
  public-key work.
- **The keyring is a 0x800-slot hardware key store.** Slots have per-slot permission flags and
  group membership; First Loader seeds the root slots and later firmware locks and wipes the rest.

## The core

The Cmep is a MeP (Media Engine) core with 128 KiB of private SRAM at 0x00800000 to 0x00820000.
The same array is also visible, uncached, at 0x00040000; the secure kernel's start-up relies on
running an instruction-cache-enable routine from the uncached alias of the code it is executing
cached, so the two windows must be modelled as one memory.

| Offset in SRAM | Size | Content |
|---|---|---|
| 0x00000 | 0x4000 | boot ROM (First Loader), cleared by itself, present at boot time only |
| 0x1C000 | 0x4000 | the rest of First Loader, boot time only |
| 0x00000 | 0x1C000 | Second Loader |
| 0x00000 | 0x8A00 | the secure kernel |
| 0x08B00 | 0x15000 | the running secure module and its scratch |

Secure modules are loaded at 0x0080B000 and start executing there.

Reset and exception vectors sit at 0x00040000 with the vector-mapping bit clear, not at 0 as the
MeP documentation describes; both Second Loader and the secure kernel clear that bit, which looks
like a hardware change tied to unmapping First Loader. The secure kernel then moves the vectors to
0x00800000 with the interrupt table at 0x00800030. The vector layout is reset at 0x00, NMI 0x04,
RI 0x08, ZDIV 0x0C, BRK 0x10, SWI 0x14, DBG 0x18, DSP 0x1C, COP 0x20, then 32 interrupt vectors
from 0x30. Two of those reach the ARM: vector 0x50 (Arm2Cry via mailbox 0xE0000010) and vector
0x54 (Arm2Cry via 0xE0000014, per secure module).

## Boot chain on the Cmep

1. **First Loader** (the boot ROM) sets up the most secret keyrings, then decrypts and launches
   Second Loader from the SLB2 partition, stripping its per-console layer and then its factory
   layer.
2. **Second Loader** brings up DRAM, decrypts the ARM secure kernel boot loader into DRAM, writes
   the ARM's exception vector and boot context into the 32 KiB scratch buffer the ARM sees
   mirrored at physical 0, loads the ARM authentication module and the revoke list, then resets
   itself pointing at the secure kernel.
3. **The secure kernel** decrypts and then tells Syscon to release the ARM at address 0. The ARM
   secure boot then decompresses the TrustZone kernel, sets VBAR and MVBAR, decompresses the
   non-secure kernel boot loader and enters it with the NS bit set.

The physical address 0 that the ARM starts from is the Cmep scratch buffer, mirrored there and
also aliased at 0x1F000000.

Of these stages the per-console re-encryptions are the binding to one console: `second_loader`
and the secure kernel ship as per-console re-encryptions of the generic images, done by the Cmep
at installation specifically so that a bootloader from another console cannot be flashed in.

## The mailbox (0xE0000000)

The ARM and the Cmep share a register file at 0xE0000000, and the Cmep and a hardware debugger
share a second set of mailboxes in the same block.

| Offset | Direction | Meaning |
|---|---|---|
| +0x00 | Cmep to ARM | status: the Cmep writes a message in the low 16 bits; the ARM acknowledges by writing the same value back. Zero means nothing is pending |
| +0x04, +0x08, +0x0C | Cmep to ARM | result words for channels 1, 2, 3 |
| +0x10 | ARM to Cmep | command word; the ARM writes it and polls until it reads 0 |
| +0x14, +0x18, +0x1C | ARM to Cmep | the physical address of a request buffer, OR'd with 1 |
| +0x20, +0x28, +0x60 | both | Cmep / debugger mailboxes |
| +0x54, +0x58, +0x5C | both | used by the Invoke / status / uninitialise functions |

The command word written to +0x10 carries a valid bit in bit 0 (always 1), the command id in bits
8 to 12, and the command-buffer size in bits 16 to 31. Data is passed through a 0x100-byte shared
buffer set up by command 0.

Command ids the ARM scheduler issues: 0 set up the shared buffer (or hand over the secure-kernel
image), 1 release everything or reset the Cmep, 2 load a secure module, 3 restore a suspended
module, 4 suspend the current module, 5 kill it, 6 force stop, 9 set an 0x80-byte shared buffer,
10 set the signed revoke list, and several undocumented ones.

Status messages from the Cmep: 1 request succeeded, 4 debug string, 0x101 main init started, 0x102
a module can be loaded or resumed, 0x103 module resumed, 0x104 module shut down, 0x106 main
shutting down, 0x107 suspend beginning, 0x108 ready for suspend; 0x8016 invalid address range,
0x802F failed to initialise the E003 / E006 blocks. The result words answer 1 for success, 3 for
an unknown function id, 5 for an invalid buffer physical address (for example one in secure
memory), and 9 for an I/O error.

To call a secure-module function the ARM writes the request buffer's physical address OR'd with 1
to +0x14, +0x18 or +0x1C, and the Cmep answers on the matching result word and raises an
interrupt. The interrupts to the ARM are INTID 200 (`cry2arm0`, module state changes) and INTID
201, 202, 203 (`cry2arm123`, a module function finished); all are secure and target CPU 3. The
ARM secure world turns a completion into a software interrupt (SGI 4) to the non-secure proxy
([Secure module scheduler](smsched.md)).

At cold boot the secure kernel raises status 0x101 and waits for the ARM to zero it, then expects
the ARM to write a 4-byte-aligned request pointer to +0x14. The version check follows: the secure
kernel compares the secure system version in keyring slot 0x50E with its own and, when they match,
answers the scheduler's first request with 0x102; when they differ it answers 0x802F and the
scheduler, which waits for 0x102, never continues.

## Control and crypto registers

The ARM secure world sees the Cmep's hardware as a set of blocks:

| Base | Block |
|---|---|
| 0xE0000000 | the mailbox above |
| 0xE0010000 | Cmep controller: reset gate, sboot status, Bignum / Bigmac reset |
| 0xE0020000 | Cmep configuration and fuse state |
| 0xE0030000 | the keyring controller |
| 0xE0040000 | Bignum: 0x800 bytes of RAM plus status at +0x800, mirrored every 0x1000 |
| 0xE0050000 | Bigmac crypto controller; +0x200 holds an external key |
| 0xE0058000 | the keyring, 0x10000 bytes |
| 0xE0070000 | eMMC crypto controller |
| 0xE00C0000 | the Cmep crossbar |

The controller at 0xE0010000: +0x00 is a reset gate (bit 0), +0x04 is read-only sboot status
(bit 31 means the Cmep is alive, bits 3, 2 and 0 are sboot straps, for example 0x80000005), +0x08
pulses a reset on any write, +0x0C holds a Bigmac reset in bit 0 and a Bignum reset in bit 1, and
+0x10 (on later SoC revisions only) holds per-device reset gates, bit 5 for the keyring controller
and bit 3 for the eMMC crypto block. The keyring controller is also reachable through
`ScePervasiveReset` offset 0x190, for reset and for enabling writes.

### Bigmac (0xE0050000)

Bigmac is the same engine as the ARM-side DMAC5 crypto controller, with the same command word.
It does copy, AES (ECB / CBC / CTR, encrypt and decrypt), SHA-1 / SHA-224 / SHA-256, HMAC, CMAC,
RNG and memset. The command word selects the algorithm in bits 0
to 2, the mode in bits 3 to 5, an external-key flag in bit 7, the key size in bits 8 and 9, the
hash transform in bits 10 and 11, and whether the destination is a keyring slot in bit 28. Unlike
DMAC5, Bigmac does not support DES (it hangs), and with a 128- or 192-bit key DES would be 3DES.
Supporting registers: +0x104 busy channels, +0x108 disabled channels, +0x118 and +0x11C exception
data and flags (bit 8 illegal read, bit 9 illegal write, which must be acknowledged or no further
exceptions are logged), and +0x200 a 0x20-byte external key.

The developer wiki (the Bigmac page) records engine quirks that a faithful model has to keep:
an AES-ECB operation on fewer than 16 bytes keeps the remaining state bytes from the previous
operation; any SHA over a zero-length input produces all zeroes; a slot marked only
decrypt-allowed can still encrypt through CTR mode; and the external-key register can be partly
overwritten.

### eMMC crypto (0xE0070000)

+0x00 is an enable toggle, +0x04 a status word whose bit 0 is the boot-device status (Second
Loader aborts if it is set), and +0x08 holds two 16-bit keyring indices, written as 0x020E020F on
firmware 1.69 to 3.74 (keyring slots 0x20E and 0x20F). An invalid index disables eMMC crypto.

## The keyring

The keyring is a hardware key store of 0x800 slots of 0x20 bytes at 0xE0058000, programmed
through the controller at 0xE0030000. The controller has eight staging words at +0x00 to +0x1C,
a commit word at +0x20, a flag-clear word at +0x24, and a query request / response pair at +0x28
and +0x2C. Writing eight key words and then the slot number to +0x20 commits a key into that slot
(it needs the "write by Cmep allowed" flag); writing `(mask << 16) | slot` to +0x24 clears flag
bits; writing a slot id to +0x28 returns that slot's flags in +0x2C. Setting a key and setting
protection are independent operations: committing a key does not touch the protection word.

Each slot carries permission flags: bit 0 exists, bit 1 enabled, bits 16 to 19 AES-encrypt /
AES-decrypt / SHA-HMAC / AES-CMAC allowed, bit 20 "master may target memory", bit 21 "is master",
bits 22 to 25 group membership, bit 26 "write by Bigmac allowed", bit 27 "write by Cmep allowed",
bit 28 "read by Cmep allowed". Bits 0 to 2 and 21 to 25 are fixed at reset; the rest can only be
cleared, never set. Groups pair masters with slaves so that a master slot can only write into a
slave of its own group; a slave can write a normal keyring slot or external memory. All flags
reset when the Cmep resets.

Slots fall into ranges: 0x000 to 0x0FF slave, 0x100 to 0x1FF reserved slave, 0x200 to 0x2FF fuse,
0x300 to 0x3FF ROM, 0x400 to 0x4FF reserved read/write storage, 0x500 to 0x5FF read/write
storage, 0x600 to 0x6FF one-time-programmable, 0x700 to 0x7FF the SLSK RSA public keys.

The named slots the boot and the security services depend on:

| Slot | Content |
|---|---|
| 0x20E, 0x20F | the eMMC crypto keyring indices |
| 0x502, 0x503 | the XTS keys of the encrypted records in Syscon's secure NVS; specific to each console |
| 0x509 | the product code, big-endian: 01 01 on a DevKit, 01 03 on a PCH-1000 ([Console types](../console-types.md#identity)) |
| 0x50E | the secure system version, checked against the secure kernel's own |
| 0x510 | the DIP switch block, copied in by the secure loader ([Console types](../console-types.md#dip-switches)) |
| 0x511 | the session key for Syscon's secure NVS, derived per console |
| 0x512 | the per-send counter for that session |
| 0x513 | the total main DRAM size: 0x40000000 on a DevKit, 0x20000000 on a PCH-1000 |
| 0x51A | the source of the core-dump encryption key ([Core-dump containers](coredump.md)) |
| 0x602 | a per-console keyring |
| 0x700 to 0x7FF | the SLSK RSA roots for SELF and secure-module signatures |

At cold boot the secure kernel re-locks most ranges but leaves the protection of slots 0x500 to
0x51B (except 0x505) and 0x600 to 0x604 alone, then verifies that selected slots in 0x501 to 0x515
read back their expected protection words, failing with 0x800F032F on a mismatch. Those slots are
filled by First Loader, which is the boot ROM and is not in any firmware dump. On shutdown the
secure kernel's teardown locks the slaves, the reserved and fuse ranges and the ROM, and zeroes
and locks the read/write-storage, OTP and SLSK ranges.

## The Cmep and Ernie (Syscon)

The Cmep and the Ernie (Syscon) microcontroller share an authenticated channel, used for the
secure non-volatile storage ([SceSblSsMgr](ssmgr.md#secure-nvs)). Packets carried by Ernie command
0x00D2 are AES-128-ECB encrypted with a session key held in keyring slot 0x511, with a 4-byte
command, a 4-byte counter from slot 0x512 that increments per send, six zero bytes, optional data,
and a 2-byte tail. The session key is established by a challenge handshake between the two
processors, over Ernie commands 0xA0 (handshake, Second Loader only), 0xD0 (handshake, which sets
up the session key and counter) and 0xD2.

## Where it sits in the ARM physical map

| Address | Size | What |
|---|---|---|
| 0x00000000 | 0x820000 | device boot; the Cmep scratch buffer the ARM starts from is mirrored here |
| 0x1F000000 | 0x8000 | an alias of 0x00000000 |
| 0xE0000000 | 0x100000 | the Cmep control registers above, secure-only |
| 0xE04E0000 | up to 0x20000 | the ARM-side DMAC key ring (not the Cmep's Bigmac ring) |

Secure DRAM, 0x40000000 for 2 MiB (3 MiB before 3.52), holds the ARM secure bootloader and the
TrustZone kernel and is unreachable from the non-secure world.
