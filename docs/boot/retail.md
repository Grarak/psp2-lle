# Retail boot

What differs when a retail PCH-1000 boots firmware 3.60 or 3.65, compared with a DevKit. The
console identities, the hardware a DevKit adds, the DIP switches and the QA flags are described in
[Console types](../console-types.md); this page covers what the boot does differently with them.
The common sequence is in [Boot](README.md).

## Summary

- **Identity.** The secure world classifies the console from the product code in keyring slot
  0x509, 01 03 on a PCH-1000. A code it does not know stops NSKBL with 0x800F052A.
- **Memory.** 512 MiB of main DRAM, 0x1FE00000 bytes of it usable, no second LPDDR2 bank, and a
  256 MiB game partition. DIP switch 0xD2, which NSKBL reads to size the memory, is clear.
- **The same loaders.** On 3.65 NSKBL is the same image on retail and on a DevKit; the QA flags
  are all zero, and the debug modules are not in the firmware.
- **Factory data.** The retail system update contains neither sa0 nor pd0.
- **First boot.** A console with a fresh registry runs Initial Setup before the home screen
  ([First boot](first-boot.md#initial-setup)).

## Identity

| Item | DevKit | PCH-1000 |
|---|---|---|
| keyring slot 0x509, product code | 01 01 | 01 03 |
| KBL parameter +0xA2, product code ([Console types](../console-types.md#identity)) | 01 01 | 01 03 |
| KBL parameter +0xD4, hardware information | 0x00416000 | 0x00406000 |
| QA flags ([Console types](../console-types.md#qa-flags)) | a DevKit template | all zero |

The secure world takes the product code from keyring slot 0x509, big-endian. When the code is not
one it knows, the console's classification is 0, the secure check fails with 0x800F0B31, and
NSKBL stops on core 0 with 0x800F052A. A byte-swapped code (03 01) does this.

`ksceSysrootGetHardwareInfo` returns KBL parameter +0xD4, and the OLED initialisation follows its
value.

## Memory

| Item | DevKit | PCH-1000 |
|---|---|---|
| total main DRAM, keyring slot 0x513 | 0x40000000 (1 GiB) | 0x20000000 (512 MiB) |
| DIP switch 0xD2 when NSKBL reads it | set | clear |
| usable main DRAM, chosen by NSKBL from 0xD2 | 0x3FE00000 | 0x1FE00000 |
| second LPDDR2 controller (0xE5888000) and the SUB bank at 0x80000000 | initialised by the SKBL | absent |
| game partition | 512 MiB at 0x50000000–0x6FFFFFFF with DIP switch 0x80 | 256 MiB |

The SKBL clears DIP switch 0xD2 when the Pervasive revision word has bit 31 set, which marks a SoC
without the second LPDDR2 bank ([Boot](README.md#skbl)).

SceProcessmgr creates the game partition, `ScePhyMemPartGame`, as physical partition 5. With DIP
switch 0x80 it asks for 512 MiB at 0x50000000, which only a DevKit's 1 GiB holds; the request
fails with 0x80020005 when main memory ends at 0x60000000, and partition 5 is then never
installed. The SCE debugger, `SceDeci4pSDbgp`, takes its 0x485000-byte workspace from partition 5
(memory type 0x1050D006), and at each core's initialisation zeroes a 1 MiB buffer per core. Without
partition 5 its allocation fails with 0x80024A00; the per-core initialisation runs anyway, zeroes
memory from address 0 and ends in kernel data aborts. The debugger is a DevKit module
([Console types](../console-types.md#modules-only-on-the-devkit)).

## Firmware

- **NSKBL.** On 3.65 the retail and DevKit NSKBL are the same image, so Ensō ex's addresses
  apply to both ([Ensō](enso.md)).
- **Factory partitions.** The 3.60 and 3.65 retail updates contain no sa0 (fonts and
  dictionaries), and no main system update contains pd0 (preinstalled data, including the home
  screen music) ([First boot](first-boot.md#storage)).
- **Debug launches.** The retail kernel has no DECI4p process handler registered with SceSysroot,
  so SceSysroot's export 421EFC96 returns 0x80010086. A launch from kernel code through
  `ksceAppMgrLaunchAppByPath` can therefore create the process and then panic the kernel in
  SceAppMgr's debug-launch completion.

### 3.60

- The SKBL's data segment loads at 0x40057100, against 0x40057400 on 3.65; the SKBL's corelock
  moves with it.
- The SKBL SELF's application info carries the firmware version 0x0000036000000000.
- The secure kernel accepts only its own firmware version in keyring slot 0x50E
  ([Boot](README.md#the-secure-loaders)).
- The 3.60 DEX and retail firmware share NSKBL, `secure_kernel` and `kprx_auth_sm`; their SKBL
  SELFs differ.
- 3.60's SceGpuEs4 and SceAVConfig carry 3.65's code and data apart from the module NID and the SDK
  version word. SceAppMgr is a different build.
- The kernel runs with TTBCR = 2.
- The original Ensō, v1.1, works only on 3.60; Ensō ex v5.0 only on 3.65 ([Ensō](enso.md)).

## Suspend and resume

Measured on 3.60. A short press of the power button (30 ms) suspends the running system: ScePower
runs the suspend events, the SKBL's scratchpad routine sends Syscon 0x00C0 and the SoC powers off.
The next press restarts it, the Second Loader hands the SKBL a resume KBL parameter block, and the
system comes back on the lock screen. If it is not swiped within about 15 s, the shell suspends
again. A press held for 300 ms is still down when the woken system reads the buttons, and suspends
it again at once.

The kernel's suspend events, in order: 0x100, 0x102, 0x20F down to 0x200, 0x400, 0x401 (retried
about 180 times), 0x402, 0x1000, 0x400F down to 0x4000. The resume: 0x10000 to 0x1000F, 0x40000,
0x100000, 0x100001 (retried), 0x100002, 0x400000. The lock screen renders with SceGpu before the
application runs again.

**The memory card keeps a sleep session ID.** Before a suspend SceSdstor writes a random 16-byte ID
into the card's mediaid partition (code 0x0D, sector 8192), found through `mcd-lp-act-mediaid`, the
active partition of that code. After the wake it reads the master block directly, reads the ID
back, clears it and compares. A card whose mediaid entry is not active (master block byte 0x5A)
never has the ID written, so the wake takes the card for a swapped one and the system restarts
with "the memory card was removed".

**What an application's power callback sees.** The bits the SDK names APP_SUSPEND (0x00400000) and
APP_RESUMING (0x00800000) are ScePower's display state. Turning the display off (brightness 0, the
pad masked, touch off) sets 0x00400000 in the state every later callback carries; turning it on
clears it and sends 0x00800000 once.

- A press turns the display off first: 0x00400000, then 0x80400000 with POWER_PRESS, before the
  first system suspend event. SYSTEM_SUSPEND, which a DevKit passes on, never comes.
- The wake arrives as 0x00A40000 (display on, APP_RESUME, SYSTEM_RESUME).
- After the idle timeout the display goes off with no standby after it: 0x00400000 in every
  callback, about 24 a second, while the system runs on. The next press turns the display on
  (0x00800000 alone) and shows the lock screen, and nothing else follows.
- The lock screen keeps the input: the application's pad and touch reads see nothing until it is
  swiped.

## Power-on and the shell

A retail console has no CP board: it powers on from its own power button, and its DIP switch
block is empty unless something has written to it ([Console types](../console-types.md#dip-switches)).
When the shell reports ready, and how an idle retail shell suspends, is described in
[Console types](../console-types.md#the-retail-shell-when-idle).
