# KBL parameters

The 0x200-byte block the secure loaders leave at physical 0x40200100 for the non-secure kernel
loader: firmware versions, the QA flags and DIP switches, memory, the console's identity and the
Syscon state at power-on. NSKBL copies it into its boot parameters; SceSysmem's sysroot hands
fields of it to the drivers. The canonical copy in secure DRAM lives at 0x40073570, with a spare
at 0x4001FD00, and Second Loader also writes one into SPAD32K.

Layout after the PS Vita developer wiki, with values seen on a PCH-1000 cold boot and the DevKit
examined:

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0x00 | 2 | version | 1 |
| 0x02 | 2 | size | 0x100 or 0x200 |
| 0x04 | 4 | current firmware version | 0x03650000 |
| 0x08 | 4 | minimum firmware version | from IdStorage leaf 0x80 ([Peripherals](../peripherals.md#idstorage)) |
| 0x10 | 4 | kit activation | below 0x20 the kit counts as activated; below 0x30 SceKernelBusError does not register its default bus error handler |
| 0x20 | 0x10 | QA flags | all zero on retail ([Console types](../console-types.md#qa-flags)) |
| 0x30 | 0x10 | boot flags | a cold boot: FF FF 00 FF FF FF 00 … — bytes 0, 1, 3, 4, 5 come from Syscon NVS 0x4A0, 0x481, 0x483, 0x487, 0x486 |
| 0x40 | 0x20 | DIP switches | [Console types](../console-types.md#dip-switches) |
| 0x60 | 4 | DRAM base | 0x40000000 |
| 0x64 | 4 | DRAM size | 0x20000000 on retail; the non-secure kernel uses the total less the 2 MiB secure area |
| 0x6C | 4 | boot type indicator | below |
| 0x70 | 0x10 | OpenPsId | from IdStorage |
| 0x80, 0x84 | 4 + 4 | `secure_kernel.enp` address and size | |
| 0x88, 0x8C | 4 + 4 | `context_auth_sm.self` address and size | |
| 0x90, 0x94 | 4 + 4 | `kprx_auth_sm.self` address and size | 0x40000500 / 0x9500 in the 3.60 secure DRAM map |
| 0x98, 0x9C | 4 + 4 | `prog_rvk.srvk` address and size | 0x40009B00 / 0x780 on 3.60 |
| 0xA0 | 8 | PS code | below |
| 0xA8 | 4 | stack guard | a pseudo-random word from Second Loader; SceSysmem exports it as `__stack_chk_guard` |
| 0xAC | 4 | | pseudo-random |
| 0xB0 | 0x10 | session id | |
| 0xC0 | 4 | sleep factor | Syscon command 0x0003; 0x00000010 |
| 0xC4 | 4 | wakeup factor | Syscon command 0x0010; 0x0000FF14 cold, 0xFF80 after a resume. Bit 7 tells the SKBL a resume |
| 0xC8 | 4 | USB information | Syscon command 0x0800; 0x40 on a PS Vita, 0x60 on a PS TV |
| 0xCC | 4 | controls information | Syscon command 0x0100; 0x74FFBFFF |
| 0xD0 | 4 | resume context address | Syscon scratchpad +0x0C; 0 on a cold boot |
| 0xD4 | 4 | hardware information | Syscon command 0x0005 |
| 0xD8 | 4 | power information | 0 neither; 4 the power button pressed; 8 AC power; 0xC both |
| 0xE0 | 4 | | always 0 on a resume |
| 0xE8 | 0x10 | hardware information 2 | Syscon command 0x0006; zero on a PCH-1000 |
| 0xF8 | 4 | boot loader revision | |
| 0xFC | 4 | magic | 0xCBAC03AA |
| 0x100 | 0x20 | core dump session key | encrypted; firmware 2.12 and later |

**Hardware information** (+0xD4). Byte 2 is the main board: 0x40 IRS-002, 0x60 IRS-1001, 0x80
USS-1001, 0x82 USS-1002. Byte 0 holds feature flags (SD reader, 3G, micro-USB, memory card
emulation, hardware information 2 present in bit 5, show mode).

| Value | Console |
|---|---|
| 0x00406000 | PCH-10XX, PTEL-10XX (IRS-002, no 3G) |
| 0x00406002 | PCH-11XX (IRS-002 with 3G) |
| 0x00416000 | the DevKit examined (PDEL) |
| 0x00603000 | PCH-10XX, PCH-11XX (IRS-1001) |
| 0x00805038 | PCH-20XX, PTEL-20XX (USS-1001) |
| 0x00723030 | VTE-10XX, the PS TV (DOL-1002) |

Hardware information 2 bit 6 marks a Conexant audio codec; SceSysStateMgr loads `codec_cx.skprx`
instead of `codec.skprx` (the Wolfson WM1803E) when it is set.

**Boot type indicator** (+0x6C): 0x1 external boot, 0x2 the SKBL loaded from the game card slot,
0x4 product mode, 0x8 memory tests, 0x40 special media (NSKBL loading from `sd0:`), 0x10000 jig
handshake (bypasses version checks), 0x20000 resume (no boot logo), 0x40000 manufacturing mode
with the game card slot initialised, 0x80000 SD mode (SceExfatfs checks it before mounting
`sd0:`).

**PS code** (+0xA0): four 16-bit fields, company code, product code, product sub code and factory
code. The product code (+0xA2, read big-endian) is the region, or the console type for 0x100 Test,
0x101 Tool (DevKit) and 0x102 DEX ([Console types](../console-types.md#identity)); 0x103–0x111 are
retail regions. The sub code at +0xA4 is the model family (0x10 for the PCH-1000) and selects the
Tool and prototype revisions on a DevKit. Example: 00 01 01 05 00 10 00 03 is company 1, product
0x105 (Europe), sub code 0x10, factory 3. SceSysStateMgr chooses between `psp2config.skprx`,
`psp2config_vita.skprx` and `psp2config_dolce.skprx` from it.

**Magics nearby.** NSKBL's `SceKernelBootParam` lives at 0x51030100 with magic 0x7F407C30, its
sysroot information magic is 0x19442EA8; the TrustZone resume magic is 0x9E3199B7 and the secure
kernel's SKSO magic 0xACB4ACB1, copied to 0x4001FF00.
