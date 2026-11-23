# Ensō

How Ensō, the permanent boot hook for the PS Vita, installs into the eMMC's boot area and takes
part in the boot, as Ensō ex v5.0 (SKGleba's, for 3.65) and the original Ensō v1.1 (the HENkaku
team's, for 3.60) do it, and how taiHEN and HENkaku are then started. The firmware's own boot
sequence is in [Boot](README.md).

## Summary

- **An MBR redirect.** The installer keeps the original MBR in sector 1, writes a FAT image to
  sectors 2 to 47 and points sector 0's active os0 entry at sector 2.
- **NSKBL runs it.** NSKBL parses that image as os0, and the image takes control inside NSKBL.
  The payload then restores the real os0 view and lets the boot continue.
- **Bound to one NSKBL.** Ensō v1.1 works only with 3.60's NSKBL, Ensō ex v5.0 only with 3.65's.
  The 3.65 NSKBL is the same on retail and on a DevKit, so Ensō ex runs on both.
- **taiHEN starts just before the shell.** Ensō's boot configuration, `ur0:tai/boot_config.txt`,
  loads taiHEN and HENkaku immediately before the shell's `appspawn`.

## The boot area

| eMMC sector | Content after installation |
|---|---|
| 0 | the MBR, with its active os0 entry pointing to sector 2 |
| 1 | a copy of the original MBR |
| 2–47 | the boot payload, a FAT image |

## How the payload runs

NSKBL reads the MBR, takes the active os0 partition and parses its FAT file system to load
`os0:psp2bootconfig.skprx` ([Boot](README.md#nskbl)). Ensō's image exploits that parser to run its
own code in NSKBL. The payload's stages 1 to 3 apply Ensō's patches, restore the real os0 view
and hand the boot back to NSKBL, which goes on to load the kernel as usual.

Ensō v1.1's payload calls NSKBL's own FAT initialisation routine at its 3.60 address, which is why
it works only there. Ensō ex v5.0's addresses are those of the 3.65 NSKBL.

**Syscon.** Stage 2 sends Syscon commands itself, 0x0101 among them. It strobes the SPI request
through GPIO and waits for the reply on GPIO0 port 4, the Syscon input, by reading the status of
GPIO0's five interrupt gates masked by their mask registers: a bit counts only where status and
the inverted mask are both 1. The reply is therefore visible only if port 4 is unmasked in gate 0
when the payload runs. Second Loader polls Syscon the same way and enables a gate-0 port, so the
earlier loaders probably leave it so.

## What Ensō ex installs

- **On os0:** the custom kernel loader `e2x_ckldr.skprx`, `os0:ex/boot_list.txt`, the plugins
  `e2xhencfg` and `e2xculogo`, and a boot logo. The original Ensō v1.1 installs the
  same boot area and `ur0:tai/boot_config.txt`, but no os0 loader files.
- **Base kernel plugins.** The custom loader starts Ensō's base kernel plugins before the base
  kernel modules' `module_start` routines run, long before anything taiHEN loads. They have a
  different environment and API from taiHEN's `*KERNEL` plugins.
- **The installer** stages its copies in `ux0:eex` and also carries recovery payloads.

## The boot configuration

`ur0:tai/boot_config.txt` takes the place of the firmware's boot script. The installer writes it
for the installed firmware, in the firmware's own order, and inserts the loading of taiHEN and
HENkaku from `ur0:tai/` immediately before the shell's `appspawn`. taiHEN and its plugins
therefore start after SceGpuEs4 and GpuEs4Init, even with Ensō installed. HomeRecovery's 3.65
boot configuration adds a `spawnwait` line after taiHEN and HENkaku and before the shell, which
runs an application before SceShell starts.

## taiHEN and HENkaku

- **Configuration.** `ur0:tai/config.txt` lists the plugins taiHEN loads, kernel plugins under
  `*KERNEL`. HENkaku's usual configuration has an empty `*KERNEL` section and loads HENkakuUser
  into the shell and the Settings application.
- **Firmware versions.** taiHEN, HENkaku and HENkakuUser resolve the firmware's functions by NID,
  so the same binaries start on 3.60 and on 3.65. A kernel plugin for 3.65 has to import
  SceModulemgrForKernel through vitasdk's 3.63 stubs (`_363`); one linked against the 3.60 library
  does not load.
- **Kernel modules from applications.** taiHEN's `taiLoadStartKernelModuleForUser` checks
  `ksceSblACMgrIsShell` and, for an ordinary application, returns 0x90010009
  (`TAI_ERROR_NOT_ALLOWED`). With HENkaku's "unsafe homebrew" setting enabled, an application may
  load its kernel module.
