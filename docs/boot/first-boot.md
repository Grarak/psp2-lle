# First boot

What the firmware needs on storage, in the registry and in Syscon's secure NVS to get from the
kernel to the home screen, at a console's first boot and at later ones, and the errors SceShell
shows when something is missing. Firmware 3.60 and 3.65, on a DevKit and on a retail PCH-1000.
The earlier boot stages are in [Boot](README.md).

## Summary

- **The boot reads os0 through the MBR.** NSKBL loads `os0:psp2bootconfig.skprx` from the active
  os0 partition; the kernel modules and the boot script live there too.
- **SceShell checks a system package record first.** It reads it from Syscon's secure NVS through
  the secure world. A record that is missing, unreadable or of the wrong version gives the
  serious system error C0-4728-1.
- **SceShell's resources are on vs0**, and only a process with an authenticated system image's
  credentials may open them.
- **A fresh registry starts Initial Setup.** `/CONFIG/SYSTEM/initialize` bit 0 records that setup
  has been completed.
- **Two partitions come only from the factory.** The main system update contains neither sa0 nor
  pd0.

## Storage

| Device | What the boot uses | Read by |
|---|---|---|
| eMMC sector 0 (MBR) | the partition table and its active os0 entry | NSKBL |
| os0 | `psp2bootconfig.skprx`; the kernel modules under `kd/`, including `bootimage.skprx`; the boot script `psp2config_vita.skprx` | NSKBL, the kernel |
| vs0 | the system applications and their resources, among them `data/external/common/common_resource.rco` and `vsh/shell/coldboot_plugin.rco` | SceShell |
| sa0 | fonts and dictionaries | the system software |
| pd0 | preinstalled data, among them `data/systembgm/home.at9`, the home screen music | SceShell |
| ur0 | system data; `tai/` holds taiHEN's configuration and Ensō's boot configuration | taiHEN, Ensō ([Ensō](enso.md)) |
| ux0 | the memory card on a PCH-1000; `ux0:data` receives core dumps | |

A PCH-1000 has a 4 GiB eMMC and no internal ux0. sa0 and pd0 are written at the factory; pd0
also comes with the separate "preinst" update ([Audio](../audio.md#the-sample-data-path)). Without
pd0 the home screen has no music.

## The system package record

SceShell's initialisation, once its modules have started and before it starts SceAudiocodec,
reads the information of system package type 0x17 with `sceSblUsGetSpkgInfo` and compares its
version with the one it was built for, 0x01000010 on 3.65. If they differ and
`vshSblUtMgrHasComTestFlag()` is false, SceShell fails with 0x80AF0002 and shows C0-4728-1. The
call itself returns success either way; only the version decides.

The record comes from the secure world:

| Step | What happens |
|---|---|
| 1 | SceSblUpdateMgr calls the update service secure module (image 0x500201, loaded by the secure scheduler), function 0xB0002, first with operation 0 and then with operation 1, for record 3 |
| 2 | the update service reads record 3 from Syscon's secure NVS; that encrypted transport is described in [SceSblSsMgr](../security/ssmgr.md#secure-nvs) |

When the service fails, with 0x800F0027 for example, SceSblUpdateMgr discards the record and
SceShell shows C0-4728-1. The records are bound to one console's keys: another console's record
does not decrypt.

## Resources and access rights

SceShell loads its RCO resources through ScePaf, starting with
`vs0:/data/external/common/common_resource.rco` and `vs0:/vsh/shell/coldboot_plugin.rco`. Each
open passes SceIofilemgr's access check for the vs0 root:

- SceSblACMgr receives check type 3, the root's attribute byte 0x14 and requested access 1. It
  allows the access for thread access levels 0x10, 0x20, 0x40 and 0x80.
- The level comes from `ksceKernelSysrootGetThreadAccessLevel`, which reads the current thread's
  access level from SceThreadMgr's thread structure (+0x2C).
- SceProcessmgr copies the access level of the process's authenticated image into the process,
  and new threads inherit it.

A thread with level 0 is refused. SceIofilemgr reports the refusal (0x8001000D) as "not found",
0x80010002. The RCO loader then returns 0x80AF0600, and SceShell's coldboot callback carries on
with no resource root and faults.

## Registry

| Key | Use |
|---|---|
| `/CONFIG/SYSTEM/initialize` | bit 0 is set by Initial Setup when it completes; while it is clear, SceShell runs Initial Setup |
| `/CONFIG/MTP/interface_type` | read and written by SceShell's MTP initialisation at every boot |
| `/CONFIG/COREDUMP/force_dump_on_devmode` | core dumps in development mode ([Console types](../console-types.md#firmware-behaviour)) |

A fresh registry's system language is Japanese.

## Initial Setup

With `/CONFIG/SYSTEM/initialize` bit 0 clear, SceShell runs Initial Setup (NPXS10062):

| Page | Note |
|---|---|
| a page with a folded corner | left only by a swipe from the top-right corner towards the bottom-left; buttons do not leave it |
| language | |
| time zone | |
| date and time | |
| account | may be answered with no account |
| country and date defaults | |
| setup complete | two OK confirmations |

The setup process loads SceMp4. When setup finishes, SceDbRecovery loads, the kernel console
prints `vshbridge : shell ready`, and the home screen appears.

Initial Setup is built on libpaf, which cancels a touch when successive touch samples are 200 ms
or more apart ([CTRLP](../deci4p/ctrlp.md#touch-and-libpaf)). A cancelled contact stays
cancelled: its later move reports are suppressed until the finger is released. The first page
can only be left if setup polls touch at least five times a second.

If bit 0 is set without setup having run, SceShell skips Initial Setup and rebuilds its database;
the language stays at the registry default.

## Later boots

- **After an unclean shutdown**, the next cold boot shows the home screen behind a warning about
  the previous unclean shutdown.
- **The lock screen**, left untouched after the shell is ready, soon turns the display off (OLED
  and DSI). Auto-suspend is described in
  [Console types](../console-types.md#the-retail-shell-when-idle).

## Errors

| Code | Seen as | Cause |
|---|---|---|
| C0-4728-1 (0x80AF0002) | serious system error screen | the system package record's version is not the shell's, or the record could not be read |
| 0x800F0027 | C0-4728-1 | the update service could not read record 3 from Syscon's secure NVS |
| 0x80AF0600 | SceShell faults at start | ScePaf's RCO loader could not open a resource |
| 0x80010002 | | an open on vs0 refused for the thread's access level, reported as not found |
