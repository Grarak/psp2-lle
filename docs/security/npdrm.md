# NPDRM

Sony's content protection for the PlayStation Vita, and how the kernel module `SceNpDrm`
(`npdrm.skprx`) implements it: the licence file (rif), the activation file (act.dat), the
signature and binding checks, and how a licence's key reaches the file system that mounts a game.
The cryptographic engines and the secure modules this builds on are in [Cmep](cmep.md) and
[Secure module scheduler](smsched.md).

## Summary

- **A licence is a rif.** A 0x200-byte record identifies the content, carries an encrypted content
  key (the klicensee), a validity window, and a signature. `SceNpDrm` verifies the signature and
  then derives the klicensee.
- **The content key is console- or account-bound.** For an ordinary installed title the genuine
  klicensee is derived through a per-console secret or the activation file, so a licence is tied to
  the console and account it was issued to.
- **The klicensee mounts the game.** `SceAppMgr` resolves the rif, recovers the klicensee and
  hands it to the PFS file system, which uses it to mount and authenticate the title's container.

## The rif

`SceNpDrm` reads a licence as a 0x200-byte structure. Multi-byte scalar fields are big-endian.

| Offset | Size | Field |
|---|---|---|
| 0x00 | 2 | version |
| 0x02 | 2 | version flag / minor; the key path errors if it is above 1 |
| 0x04 | 2 | licence type; selects the signature path and the time source |
| 0x06 | 2 | licence flags: bit 0x400 cartridge, bit 0x100 account-bound; the low byte is the licence kind |
| 0x08 | 8 | an account / content tag |
| 0x10 | 0x30 | the content id, used verbatim as the install name |
| 0x40 | 0x10 | an encrypted auxiliary block; part of it selects the key that decrypts the klicensee |
| 0x50 | 0x10 | the encrypted klicensee (the content key) |
| 0x60 | 8 | start time; 0 means no start |
| 0x68 | 8 | end time; 0 means unlimited |
| 0x70 | — | the ECDSA signature over the first 0x70 bytes |
| 0x9c | 4 | a secondary flags word |
| 0xa0 | 0x10 | key-derivation material staged for the bind-data step |
| 0xc0 | 0x10 | an account-bind id, compared with the console's OpenPsId when the account-bound flag is set |
| 0xe0 | 0x14 | a cartridge hash, checked when the cartridge flag is set |
| 0x100 | 0x100 | an RSA-2048 signature block over the first 0x100 bytes |

## Signature verification

`SceNpDrm` checks the rif's signature on one of two paths, chosen from the licence type and flags.
When the cartridge flag is clear and the caller asks for the signature-only path, it verifies the
ECDSA signature at offset 0x70 over the SHA-1 of the first 0x70 bytes; otherwise it verifies the
RSA-2048 block at offset 0x100 over the first 0x100 bytes, selecting one of several moduli from the
licence type. An account-bound licence is always forced onto the RSA path.

The verification (public) keys live in the module. The RSA moduli are plaintext in its read-only
data. The ECDSA public keys are plaintext in its read-only data, but the curve's own domain
parameters are stored encrypted and are decrypted at run time by the `kprx_auth` secure module's
GetEKc command, so the curve is not available without running the secure world. The signing keys
are Sony's and are not present.

## The content key and its binding

A passing signature is not enough to produce a usable content key. After the signature check,
`SceNpDrm` derives the klicensee according to the licence kind:

- For an account-bound or activation-backed licence the key is derived through the secure module's
  `sceSblAuthMgrDecBindData`, a per-console secret, or through the key table inside the activation
  file. Either path binds the key to the console and account.
- When the account-bound flag is set, the rif's account-bind id at 0xc0 must equal the console's
  OpenPsId.
- When the cartridge flag is set, the cartridge hash at 0xe0 and the game-card authenticity checks
  must pass ([Secure module scheduler](smsched.md#the-other-modules)).
- The validity window at 0x60 and 0x68 must be current, or zero.

Because the genuine klicensee derivation is bound to the per-console secret or to the console's own
activation file, a licence is specific to the console and account it was issued for; a rif copied
from another console does not yield a usable key.

## The activation file

The activation file is `tm0:/npdrm/act.dat`, a 0x1038-byte record. `SceNpDrm` reads it, decrypts
its 0x800-byte key table, and keeps the account's stored account id and key table. The
klicensee-decrypt key for an activation-backed licence is indexed into this table, so a title is
playable only on a console whose act.dat was issued to the same account. The console's own
identity, its OpenPsId, comes from the `aimgr` secure module.

## The rif file name

`SceNpDrm` builds a licence's file name from the account id. `ksceNpDrmGetRifName` and
`ksceNpDrmGetFixedRifName` AES-encrypt a block built from a fixed / per-account flag and the
account id with a fixed name key held in the module's read-only data, and format the result as a
hex string with a `.rif` suffix; the fixed name is account-independent and the account name uses
the real account id. `GetRifNameForInstall` instead names the file after the content id at offset
0x10. `ksceNpDrmVerifyRif` runs only the signature check, with no key derivation.

## The caller side

`SceAppMgr` resolves a licence when a title launches. For an installed title it derives the two
candidate names (fixed, then account) and looks them up under the licence directory
`ux0:license/app/<title id>`; a packaged licence is instead taken directly from the package's
`sce_sys/package/work.bin`. It reads the rif, calls `ksceNpDrmGetRifInfo` and then
`ksceNpDrmGetRifVitaKey`, which returns the klicensee. The klicensee is handed to the PFS file
system, which uses it to mount the title's `pfs` / `sce_pfs` container.

PFS authenticates the container before the title runs: it opens `sce_pfs/files.db`, verifies the
0x160-byte header with HMAC-SHA1 under a key derived from the klicensee, and only then derives and
checks the database's root digest. A failure at either comparison stops the mount, and `SceAppMgr`
aborts the launch before any process exists.
