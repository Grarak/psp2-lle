# The emulator

What the `psp2` QEMU machine runs, what it models, what it models at a high level and why, and
the machine's properties. The hardware itself is described in the other documents here.

## What runs

The machine boots a decrypted 3.65 firmware tree unmodified, on four Cortex-A9 cores:

- Second Loader's hand-off and Sony's ARM secure kernel boot loader (SKBL) from its reset
  vector, with its own secure monitor;
- the Cmep's secure kernel and the secure modules it loads, on an interpreted MeP-c5 core;
- NSKBL, the kernel, its modules and the shell;
- Venezia's firmware on eight interpreted MeP cores with the IVC2 coprocessor, and the VIP's on
  two big-endian MeP cores;
- the SGX microkernel and every shader program, interpreted, with the draws rendered by the
  machine;
- on a DevKit with its CP board, the board's own boot loaders and Linux on a fifth ARM core.

Three machine types exist: `psp2`, the DevKit (1 GiB, the 512 MiB LPDDR2SUB, Tool identity),
`psp2-pch1000`, the retail PCH-1000 (512 MiB, retail identity), and `psp2-pch2000`, the retail
PCH-2000: the PCH-1000 with hardware information 0x00805038 (USS-1001) and hardware information
2 = 7, an LCD on SPI2 that answers SceLcd's identification, and its backlight on I2C bus 1. The
firmware then loads SceLcd instead of SceOled; the picture shows while the panel is on and the
backlight lit.

## Devices

| Block | Address | Modelled |
|---|---|---|
| Cortex-A9 MPCore, PL310 | 0x1A000000, 0x1A002000 | SCU, GIC with 256 lines, timers; the L2 controller |
| RAM and scratch | see [Memory map](memory-map.md) | SRAM, the scratchpads and their alias at 0, CDRAM, main RAM, LPDDR2SUB |
| Cmep register file | 0xE0000000 | mailbox, reset controller, keyring controller and its 0x800 slots, Bigmac, eMMC crypto |
| UART0–6 | 0xE2030000 + n × 0x10000 | the register file; receive is wired to a character device |
| SD hosts | 0xE0B00000, 0xE0C00000, 0xE0C10000, 0xE0C20000 | eMMC, game card, the WLAN/Bluetooth SDIO card, an empty fourth host |
| Timers | 0xE20B1000, 0xE20B7000 | the long-range and word timers, the system time |
| SPI0–2, GPIO0–1 | | Syscon on SPI0 with the GPIO handshake, the motion port, the OLED or LCD panel; GPIO interrupt gates |
| DSI0, DSI1, IFTU0–2 | 0xE5050000, 0xE5060000, 0xE5020000– | the vertical blank, plane scan-out with banks and blending, IFTU2 jobs |
| DMAC0–6 | | copy, fill, random numbers, AES, DES, SHA and HMAC, tag chains, completion interrupts, DMAC5's key ring |
| Pervasive | 0xE3100000 | reset, gate and clock registers, the SoC revision, the Venezia windows and mailboxes |
| I2C0, I2C1 | 0xE0500000, 0xE0510000 | the transfer engine; the clock generator, the audio codec, both camera sensors, the HDMI bridge and the PCH-2000's backlight answer |
| Cameras | CSI and CIF | the capture engine writing frames at the sensor's programmed rate |
| Memory card | 0xE0900000 | the controller and its micro-sequencer, linked DMA, authentication |
| Audio | 0xE0420000– | I2S, SrcMix as a functional mixer, Aclkgen, SPDIF, sample-clocked DMA |
| SGX543MP4+ | 0xE8400000 | the master and four core banks, the microkernel, the TA, the ISP, the system-level cache |
| USB device controllers | | the UDC2 core behind its bridge |
| VFP exception banks | 0xE3320000 | the per-CPU capture banks (no exception is ever raised) |
| debug SDIO | 0xE5800000, 0xE5810000 | the channels, shared with the CP board |
| CDRAM and LPDDR2 controllers | 0xE8200000, 0xE6000000, 0xE5880000 | the command and status registers the secure world polls |
| Venezia, VIP | | the MeP clusters, their mailboxes and windows |
| DevKit CP board | its own address space | interrupt controller, timers, GIO, UARTs, SD hosts, DMA, USB device controller; its serial link to Syscon and its control of the Vita's reset, power sense and power key |
| everything else in 0xE0000000–0xEFFFFFFF | | reads 0; logged with `-d unimp` |

## The renderer

The machine renders the SGX's work itself. The default back end is software: the ISP rasterises
each 32 × 32 tile and shades the visible samples by running the PDS and pixel programs on an
USSE interpreter, and the end-of-tile program's PBE packet stores the tile with the pack modes,
dithering, gamma and resolves measured on a DevKit. The textures' layouts and formats, including
BC1–3 and PVRTC, are decoded in software. Anything unsupported fails closed and logs a guest
error.

`sgx-renderer=vulkan` selects a Vulkan back end instead: it translates vertex and fragment tasks
to SPIR-V and draws a scene in one render pass on any Vulkan device. It is faster and not
pixel-equivalent.

The system-level cache is modelled with write-back lines, flush and invalidate requests and their
bypass rules; `sgx-slc=off` makes GPU stores visible at once.

## Modelled at a high level

| Part | Why |
|---|---|
| First Loader and the fuse secrets | the Cmep's boot ROM and its key material are not in any dump; the machine seeds what First Loader leaves for Second Loader |
| Second Loader's QA flag token check | signed with Sony's private key; the check runs under the machine's own RSA modulus (`qaf-root`, made by `tools/mkqaf.py`) |
| the console's secure NVS keys | console-unique; the machine provisions its own XTS keys in keyrings 0x502 and 0x503 (`secure-nvs-keys`), with matching encrypted records |
| the memory card's authentication root | signed with Sony's private key; the machine substitutes its own public root in SceMsif's table (`msif-ecdsa-root`, `tools/mkmsif.py`) |
| licence signatures (optional) | signed with Sony's private key; `npdrm-rsa-root` replaces SceNpDrm's moduli with the machine's own (`tools/mkrif.py`) |
| Syscon (Ernie) | its firmware's key blocks are not in the update; the machine answers the commands itself |
| the WLAN/Bluetooth chip | its operating system is in an undumped mask ROM; the machine answers the host commands. Its Bluetooth function has no radio unless `robin-bt` names a chardev, in which case standard HCI goes over it as H4 |
| the ADV7533 HDMI bridge, the OLED panel, the camera sensors, the clock generator, the audio codec | separate chips without firmware; register-level models |
| the VIP's bitstream engine | its behaviour is not known; a start completes at once, so no video picture is decoded |
| DMAC5's key ring contents | loaded by the secure world from keys derived in hardware |
| the CP board's boot ROM | not in any dump; the machine leaves what the board's first loader takes from it |
| the PC at the far end of a USB cable | not part of the console; an HLE USB host enumerates the device and carries its bulk endpoints to a character device, or USB/IP hands the device to the host's kernel |
| the motion controller | not modelled; SPI1 answers nothing |

The Target Manager stand-in on the PC side is psp2-tooling's `deci4p_host.py`, which the capture
tool starts with `--host0`.

## Machine properties

| Property | Meaning |
|---|---|
| `kit` | the console type reported in the KBL parameters: devkit (default), testkit, cex or test |
| `fw-version` | the booted firmware's version, for keyring 0x50E and the KBL parameters |
| `skbl`, `skbl-self`, `skbl-auth-self`, `skbl-prog-rvk` | the decrypted SKBL segments and the original SLB2 files Second Loader places |
| `second-loader` | the decrypted Second Loader; only the QA flag token's key and IV are read from it |
| `cmep`, `cmep-auth` | the secure kernel image to start on the Cmep, and `kprx_auth_sm` left resident |
| `syscon-nvs` | a Syscon NVS image (0x400 or 0xB60 bytes); writes stay with the running machine |
| `qaf-root`, `secure-nvs-keys`, `npdrm-rsa-root`, `msif-ecdsa-root`, `msif-media-key`, `msif-auth-key`, `msif-card-certificate` | the machine-owned roots and keys above |
| `syscon-input`, `syscon-touch` | scheduled buttons and front-panel contacts, in guest seconds; the headphone jack is SceCtrl's button bit 0x80000 (`boot_capture.py --press headphone@SECONDS:HOLD`) |
| `headset-mic` | the jack's plug is a headset: the codec's microphone detection (R0x30 MICDET_STS with the bias up) finds a microphone (`-machine headset-mic=on` after `boot_capture.py`'s `--`) |
| `robin-bt` | the id of a chardev the WLAN/Bluetooth chip's Bluetooth function talks H4 over (`boot_capture.py --bt-hci SOCKET`) |
| `syscon-rtc-lost` | power on with the battery-backed date lost, so the firmware runs its first-boot setup |
| `hdmi` | a TV on the HDMI port |
| `ac-power`, `battery-level` | an AC adapter on the multi connector (Syscon's power-online bit, default on) and the battery's charge in percent (default 100); the gauge otherwise answers what the DevKit's full battery does ([Syscon](syscon.md#commands)) |
| `frame-stream`, `frame-stream-fps` | record the display and every SGX render to a file, on the guest clock |
| `audio-stream` | record the PCM written to the audio ports, with guest timestamps |
| `camera-front`, `camera-back` | framed YUV 4:2:2 input for the cameras, a file or a FIFO (`tools/camera_frame.py`) |
| `sgx-renderer`, `sgx-slc` | the renderer and the cache model, above |
| `usb-host`, `usb-ip`, `usb-bus`, `usb-ip-bus` | a PC on the Vita's USB port: a character device or USB/IP, and which port |
| `cp-usb` | the PC at the far end of the CP board's USB cable |
| `virtual-time-ns`, `next-virtual-event-delay-ns`, `arm-instruction-count` | read-only clocks for tools |

Two environment variables print what a driver does, on the guest clock, to stderr:
`PSP2_CAMERA_TRACE=1` the camera sensors' I2C transfers and the CSI and CIF register writes, and
`PSP2_IFTU2_TRACE=1` the first four IFTU2 jobs' registers. Running the Vita OS's Camera
application (`--launch NPXS10004`) under both gives SceCamera's start sequence and its conversion
job.
