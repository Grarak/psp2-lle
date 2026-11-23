# Secure module scheduler

How the non-secure kernel reaches the Cmep: the `SceSblSmschedProxy` and `SceSblSsSmComm` modules,
the shared-memory mailbox they drive, the SGI that signals a completion, and the secure modules
the scheduler loads with their command sets. The secure-module scheduler itself, `SceSblSmsched`,
runs in the TrustZone secure world and loads the Cmep's secure modules on the non-secure kernel's
behalf. NSKBL links private copies of the same two proxy modules, so NSKBL and the kernel speak one
protocol over one mailbox. The security processor behind it is described in [Cmep](cmep.md).

## Summary

- **One mailbox, registered once.** NSKBL registers a shared-memory page with the secure monitor
  (SMC 0x101). Both NSKBL and the kernel's `SceSblSmschedProxy` use that same page.
- **A request is asynchronous.** The non-secure side posts a request into the mailbox and rings a
  doorbell SMC; the secure world processes it and signals completion with software interrupt
  SGI 4, which the proxy's handler turns into an event or a callback.
- **The Cmep's secure modules do the work.** The scheduler loads modules such as `kprx_auth`
  (SELF authentication), `aimgr` (console identity) and `update_service` (packages and secure NVS);
  each exposes a set of numbered commands.

## The shared mailbox

The proxy takes the mailbox from the sysroot object, where NSKBL placed it after registering it
with SMC 0x101. All slots are 0x80 bytes.

| Offset | Content |
|---|---|
| +0x000 | the request ring, 8 slots |
| +0x400 | the response ring, 8 slots |
| +0x800 | a 0x40-byte header; its first word is the index of the response just written |

A request slot is claimed, filled, cache-cleaned and handed to the secure world by index; the
response is read back after a cache invalidate. Because the header holds a single index and the
handler acknowledges each record before the next, only one completion can be outstanding at a
time.

## The SMC mailbox functions

Every call passes r0 to r3 and the function id in r12; r0 is the secure endpoint (session) after
Invoke. The non-secure proxy exposes these as kernel functions:

| Function | Proxy export | Arguments |
|---|---|---|
| 0x12D | `ksceSblSmSchedProxyInvoke` | start a secure-module session: the module, a physical-address vector, its length, a request slot |
| 0x12E | `ksceSblSmSchedProxyWait` | wait for a session, returning two words in a slot |
| 0x12F | `ksceSblSmSchedProxyGetStatus` | read status, returning two words in a slot |
| 0x130 | `ksceSblSmSchedProxyChangeF00DStatus` | kernel only; NSKBL never issues it |
| 0x133 | `ksceSblSmSchedCallFunc` | call a module function: endpoint, channel, payload |
| 0x134 | `ksceSblSmSchedProxyGetCommandF00DRegister` | read one result word |
| 0x135 | a proxy export | endpoint, index, argument |
| 0x136 | `ksceSblSmSchedProxyWriteCry2Arm` | write a Cry2Arm word |
| 0x137 | `ksceSblSmSchedProxyReadCry2Arm` | read a Cry2Arm word back |
| 0x138 | `ksceSblSmSchedProxyEnableCry2ArmInterrupt` | enable a channel's Cry2Arm interrupt (0 to 3) |
| 0x139 | `ksceSblSmSchedProxyDisableCry2ArmInterrupt` | disable it |
| 0x13A | issued only from the SGI handler | acknowledge a completion: endpoint, channel, token |
| 0x13B | `ksceSblSmSchedProxyUninitialize` | kernel only |
| 0x13C | `ksceSblSmSchedProxyExecuteF00DCommand` | pass r0 to r3 to the secure kernel's own commands |

A request body is never copied into the SMC registers: it lives in cacheable RAM and its physical
address is handed across inside the mailbox descriptor. Cache maintenance around each call is
explicit, and the secure world writes its response into that same physical buffer, which the
non-secure side re-reads after a cache invalidate.

## Completion: the two-stage interrupt

The Cmep raises INTID 200 (`cry2arm0`) when a module changes state and INTID 201, 202, 203
(`cry2arm123`) when a module function finishes. These are secure interrupts, owned by
`SceSblSmsched`; the secure world then raises software interrupt SGI 4, named
`SceSblSmSchedProxySGI`, to the non-secure proxy on the requesting CPU. SGI 4 is the only secure
interrupt the non-secure proxy owns; every Cmep channel is multiplexed onto it by channel index
(0 to 3).

The SGI 4 handler reads the header's first word, takes that response slot, and reads a completion
record (0x80 bytes, at least 0x1C used):

| Word | Field |
|---|---|
| 0 | the Cry2Arm channel (0 to 3) |
| 1 | the request id, looked up in the session table |
| 2 | flags: bit 0 set the session's event flag, bit 1 run the callback, bit 2 run it twice / final |
| 3 | the event-flag bits, used when flags bit 0 is set |
| 4 | a token echoed back in the acknowledge |
| 5, 6 | result words handed to the callback |

The handler optionally sets the event flag (waking `ksceSblSmSchedProxyWait`), optionally runs the
registered callback, and always acknowledges with SMC 0x13A, retrying while that returns the
"busy" code 0x800F042B. Every anomaly in the handler is a kernel panic, so a malformed record
crashes the kernel rather than hanging it.

## Starting a session

`SceSblSsSmComm` is the client that actually starts secure modules (behind
`ksceSblSmCommStartSmFromFile` / `…FromData`). It allocates a memory block, maps the module image
to a physical-address vector, calls Invoke (SMC 0x12D), enables the Cry2Arm interrupts for
channels 0 and 1, and waits on an event flag. The callback branches on the channel: channel 0
carries the start result (the module is running when the result word, with one bit masked off, is
2), and channel 1 carries an F00D message whose low bit acknowledges it and whose value selects
success or an error. The error codes it maps are 0x800F0002, 0x800F0001, 0x800F0005 and 0x800F0016.

## The secure-module command buffer

Every secure module reads a common command buffer, in non-secure DRAM from 0x40200000, in the
power scratchpad, or in the Venezia SPRAM:

| Offset | Field |
|---|---|
| +0x00 | the size of the header plus data |
| +0x04 | the command id |
| +0x08 | the return value, written by the module |
| +0x0C | reserved |
| +0x10 | 0x30 bytes of padding |
| +0x40 | the data buffer, up to 0x1000 − 0x40 bytes |

The special command id 0xFFFFFFFF stops the currently loaded module. Large buffers cross to the
Cmep as a physical-address vector, an array of (physical address, size) pairs.

## The secure modules

Fourteen secure modules exist, shipped as plaintext MeP ELFs; they are loaded to Cmep SRAM at
0x0080B000 and run there one at a time. NSKBL pre-caches `gcauthmgr`, `rmauth` and
`encdec_w_portability` before loading the boot configuration, so those three are resident when the
kernel starts.

### kprx_auth — SELF and secure-module authentication

The module that authenticates and decrypts SELF executables. It is reached in three steps per
image, with a 0x130-byte context carried across in the command buffer.

| Command | Name | Data |
|---|---|---|
| 0x10001 | `sceSblAuthMgrAuthHeader` | the 0x130-byte context, then the SELF header's physical-address vector count and address |
| 0x20001 | `sceSblAuthMgrSetupAuthSegment` | the segment number; returns 1 (not compressed) or 2 (compressed) |
| 0x30001 | `sceSblAuthMgrLoadBlock` | the input and output physical-address vectors; decrypts in 0x10000-byte chunks in place |
| 0x40001 | `sceSblAuthMgrGetEKc` | decrypt a key blob a caller supplies; key id 0, 1 or 2 |
| 0x50001 | `sceSblAuthMgrSetDmac5Key` | load a key into a DMAC5 keyring slot (0 to 0x1A, 0x1C to 0x1F; 0x1B is forbidden) |
| 0x60001 | `sceSblAuthMgrClearDmac5Key` | zero that slot |
| 0x70001 | `sceSblAuthMgrDecBindData` | derive per-console bound data from a bind-data and seed range, with an HMAC-SHA256 key revision |
| 0x80001 | `sceSblAuthMgrVerifySpsfo` | verify a system param.sfo |

The SELF roots are RSA public keys in the SLSK keyring slots 0x700 to 0x7FF, seeded by First
Loader and later locked and wiped; the authentication reads a 0x130-byte authentication context
whose fields carry the SELF's self-type and authority.

### The other modules

| Module | Commands |
|---|---|
| `aimgr` | 0x1 GetConsoleId, 0x2 GetOpenPsId, 0x3 GetVisibleId, 0x4 GetPsCode, 0x5 CreatePassPhrase |
| `rmauth` | 0x1 get key-master generation, 0x2 set an index key (scrambled into DMAC5 slot 0x1C), 0x3 clear it |
| `mgkm` | 0x1 / 0x2 set key, 0x3 / 0x4 unset key (DMAC5 slots 0x1E, 0x1F) |
| `pm` | product-mode commands: get / set product mode, a hello / challenge / response sequence, run a product-mode command, and jig-message handling |
| `qaf` | 0x4 / 0x5 decrypt / encrypt QA flag values, 0x6 / 0x7 check / set a flag, 0xC / 0xD check / get the QA-flag token |
| `utoken` | 0x1 check, 0x2 decrypt the update token |
| `act` | activation-code and NVS-CMAC checks, and activation generation and verification |
| `encdec_w_portability` | 0x1000A encrypt, 0x2000A decrypt (the portability wrapping keys, also used by core dumps) |
| `gcauthmgr` | 0x1000B KIRK services for the game-card handshake, the sub-function in the request |
| `compat` | 0x10006 load the PSP-compatibility boot code, 0x20006 / 0x30006 set the shared-RAM access list |
| `applier` | 0x10001 open, 0x20001 close, 0x30001 setup segment, 0x40007 decrypt, 0x50007 encrypt, 0x60007 verify segment |
| `update_service` | 0x10002 to 0xD0002: update packages, system packages and secure NVS ([SceSblSsMgr](ssmgr.md#secure-nvs)) |
| `spkg_verifier_sm_w_key_2` | 0xE0002 authenticate a system package with the second key |

The game-card path (`SceSblGcAuthMgr`) drives it over `SceSblSsSmComm`: it exercises the SDIF1
CMD56 exchange and the `gcauthmgr` 0x1000B KIRK services. With no game card inserted the whole
path is skipped.

### The secure kernel's own commands

SMC 0x13C reaches the secure kernel directly, for commands such as the key-ring and eMMC-crypto
reset sequences, `GetSKSO` (which builds an encrypted boot-state blob), a panic, module
load / restore / suspend, the trace buffer and revoke list, and `SetCoredumpEncryptKey`, which
loads the core-dump key into DMAC5 slot 0x1B from Cmep keyring slot 0x51A
([Core-dump containers](coredump.md)).
