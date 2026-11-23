# SceSblSsMgr

The kernel's security-services module, `ss_mgr.skprx`. It owns the ARM-side DMAC5 crypto engine
and its key ring, seeds the kernel random-number generator, and exposes Syscon's non-volatile
storage to the rest of the kernel. The security processor it ultimately depends on is in
[Cmep](cmep.md); the scheduler that reaches it is in [Secure module scheduler](smsched.md).

## Summary

- **It brings up the DMAC5 crypto engine.** Its start maps the DMAC5 key ring and seeds
  `SceSblRng` with a hardware random draw through DMAC5.
- **It exposes Syscon NVS.** `ksceSblSsGetNvsData` / `ksceSblSsSetNvsData` read and write the
  non-secure part of Syscon's non-volatile storage; the secure part is reachable only through the
  Cmep's authenticated channel to Syscon.
- **Its crypto work is keyed by the secure world.** The engine's real keys are loaded into the
  DMAC5 key ring by the Cmep's secure modules; `SceSblSsMgr` drives the transfers.

## Start-up

`SceSblSsMgr`'s module start, in order:

1. copies the aimgr and target-id words from the KBL parameters (offsets +0x20 to +0x2F, +0x70 to
   +0x7F and +0xA0 to +0xA7) into its globals;
2. creates its mutexes;
3. maps the DMAC5 key ring at physical 0xE04E0000, 0x1000 bytes, and clears its 0x2C-slot shadow;
4. seeds `SceSblRng`: it draws 0x40 random bytes through DMAC5 (the RNG command) and, if that
   succeeds, folds them with two fixed HMAC-SHA1 keys and the system time into the generator's
   state. An unseeded generator does not stop the module; a stalled DMAC5 would.

## The DMAC5 crypto engine

DMAC5 is the ARM-side crypto DMA controller, the same engine as the Cmep's Bigmac. Its channel
registers are at 0xE0410000 (channel 0) and 0xE0410080 (channel 1); the per-channel command,
key and IV block is at +0x200. Its key ring is the 0x20-slot store at 0xE04E0000. Completion is
reported on GIC interrupt 0x7C for channel 0 and 0x7D for channel 1 (`SceDmacmgrDmac5Ch0` /
`Ch1`).

An operation is driven as a DMA tag chain. The command in the tag's control word selects the
operation: 1 and 2 are AES or DES encrypt and decrypt, 3 is a hash or HMAC, and 4 is the random
generator. Key-size bits select 64, 128, 192 or 256 bits. The key comes from a key-ring slot, or,
with the external-key flag, from the channel's own key register; the result can be written to a
key-ring slot instead of memory. A one-shot hash (mode 0) writes its digest to the tag's
destination, while the stateful init / update / result modes use a separate context pointer.

The engine's completion is edge-driven: the interrupt-status register is write-one-to-clear, the
interrupt deasserts when it reaches zero, and an error is reported in the status register. The
real keys the engine uses are loaded into its key ring by the Cmep's secure modules (for example
`kprx_auth`'s SetDmac5Key); an operation keyed by such a slot cannot be reproduced without the
hardware-derived key, while one keyed by a slot the software itself wrote is exact.

The exports this engine backs include `ksceSblDmac5Rnd` (the random draw), `ksceSblDmac5EncDec`
(block crypto) and the SHA / HMAC paths used by the authentication and PFS code.

## Syscon NVS

Syscon holds 0xB60 bytes of non-volatile storage. It is split into two parts with two different
transports:

| Range | Access | Keyed by |
|---|---|---|
| 0x000 to 0x3FF | the secure NVS (SNVS); reachable only through the Cmep's authenticated channel to Syscon, Ernie command 0x00D2 | the console's XTS keys in keyring slots 0x502 and 0x503 |
| 0x400 to 0x75F | the non-secure NVS; read with Syscon command 0x1082 and written with 0x1083 | not encrypted here |

`SceSblSsMgr`'s `ksceSblSsGetNvsData` / `ksceSblSsSetNvsData` (`sceSblNvsReadForKernel` /
`sceSblNvsWriteForKernel`) serve the non-secure range only; they explicitly refuse 0x000 to
0x3FF. (Syscon's battery-backed scratchpad, a separate 0x100-byte region reached with commands
0x90 and 0x91, is described in [Console types](../console-types.md#the-syscon-scratchpad).)

### Secure NVS

The encrypted records at 0x000 to 0x3FF are reached only through the Cmep. The `update_service`
secure module reads them with Ernie command 0x00D2: the command takes a 16-byte encrypted request
and returns the requested 32 bytes encrypted, with a checksum and CBC framing, over the session
key in keyring slot 0x511 and the counter in slot 0x512 ([Cmep](cmep.md#the-cmep-and-ernie-syscon)).
The records themselves are encrypted with the console's XTS keys in slots 0x502 and 0x503, so a
record from one console does not decrypt on another.

The system package record is the first consumer at boot. `SceSblUpdateMgr` calls the
`update_service` secure module (loaded by the scheduler) function 0xB0002, first with operation 0
and then with operation 1, for record 3; the service reads the record through Ernie 0x00D2 and
returns it. SceShell compares its version against the one it was built for and, on a mismatch or a
read failure (for example 0x800F0027), shows the serious system error C0-4728-1. The full
first-boot path is in [First boot](../boot/first-boot.md#the-system-package-record).

## Product mode and QA flags

`SceSblSsMgr` also exposes product mode and QA-flag queries, which it answers through the Cmep's
`pm` and `qaf` secure modules over [the scheduler](smsched.md). The QA flags the non-secure kernel
reads from the KBL parameters are described in [Console types](../console-types.md#qa-flags); the
ones checked inside the secure world go through these modules instead.
