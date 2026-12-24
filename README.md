# psp2-lle

A low-level PlayStation Vita emulator: a QEMU machine (`psp2`) that boots Sony's firmware 3.60 and
3.65 unmodified, secure world included, to the home screen. It runs the firmware's own boot loaders,
the F00D secure kernel on an emulated MeP core, the kernel, the shell and the GPU microkernel, and
renders the SGX's work itself.

Four consoles are modelled: the DevKit (`psp2`, 1 GiB, with its CP board), the retail PCH-1000
(`psp2-pch1000`, 512 MiB, OLED), the retail PCH-2000 (`psp2-pch2000`, 512 MiB, LCD), and the
PlayStation TV (`psp2-vte1000`, 512 MiB, HDMI).

`docs/` describes the hardware and firmware as far as they are known; `docs/emulator.md` lists
what the machine models and how.

## Screenshots

Captured from unmodified DevKit firmware 3.65 running under the software SGX renderer:

| Boot logo | Initial Setup |
|---|---|
| ![PlayStation boot logo](docs/images/boot-logo.png) | ![Initial Setup globe and date picker](docs/images/initial-setup.png) |

| Home screen (LiveArea) | Photos LiveArea card |
|---|---|
| ![LiveArea home screen](docs/images/home-screen.png) | ![Photos LiveArea card](docs/images/livearea-photos.png) |

## Features

### Implemented

- **Full OS boot and secure world:** boots decrypted firmware 3.60 and 3.65 unmodified from Second
  Loader's hand-off and ARM SKBL (with its secure monitor) through the Cmep/F00D secure kernel and
  secure modules (interpreted MeP-c5 core), NSKBL, kernel, modules, and SceShell to Initial Setup
  and the LiveArea home screen. Supports suspend/resume and Ensō / taiHEN / HENkaku.
- **Four console profiles:** DevKit (`psp2`, 1 GiB + 512 MiB LPDDR2SUB, Tool identity), retail
  PCH-1000 (`psp2-pch1000`, 512 MiB, OLED), retail PCH-2000 (`psp2-pch2000`, 512 MiB, LCD), and
  PlayStation TV (`psp2-vte1000`, 512 MiB, HDMI head as display 0).
- **CPU, memory, and SoC:** four Cortex-A9 cores on MTTCG with SCU, GIC, and PL310 L2 controller;
  SRAM, scratchpads (and alias at 0), CDRAM, main RAM, and LPDDR2SUB; timers, Pervasive
  clocks/resets/gates, GPIO0–1, I2C0–1, SPI0–2, UART0–6; DMAC0–6 (copy, fill, RNG, AES/DES/SHA/HMAC,
  tag chains, DMAC5 key ring); Cmep mailbox, reset, keyring, Bigmac/MAIKA, and eMMC crypto.
- **Graphics and display:** SGX543MP4+ (master and four core banks, microkernel, TA, ISP, SLC) with
  a software renderer (USSE interpreter, PDS, PBE, BC1–3 and PVRTC textures) and an optional Vulkan
  back end; IFTU0–2 (including silicon-verified Plane B per-pixel/constant alpha blending and
  IFTU2 scaling/CSC), DSI0/DSI1, OLED/LCD panel models, and the ADV7533 HDMI bridge.
- **Storage and titles:** SD hosts (eMMC, game card, WLAN/BT SDIO); Memory Stick PRO controller
  (`MSIF`) with micro-sequencer, linked DMA, and machine-owned card authentication; NPDRM/PFS
  installed-title launch with machine-owned RIF signing (`tools/mkrif.py`); `host0:` and debug link
  through `psp2-tooling`'s Target Manager stand-in.
- **Audio, input, and capture:** I2S, functional SrcMix mixer, Aclkgen, 48 kHz-paced SPDIF,
  sample-clocked DMA, and WM1803 codec (headphone jack and headset-mic detection); Syscon (Ernie)
  HLE with NVS, battery gauge, AC power, RTC/alarms, buttons, and front touch panel; CSI/CIF
  cameras fed from external YUV 4:2:2 files/FIFOs; UDC2 USB device controllers (HLE host and
  USB/IP); guest-clock video and audio capture (`boot_capture.py`).
- **Media processors and DevKit CP board:** Venezia (eight interpreted MeP-c5 cores with IVC2),
  VIP (two big-endian MeP cores), debug SDIO, and the DevKit CP board running its own boot loaders
  and Linux on a fifth ARM core.

### Missing and limited

- **Motion sensors:** the Barkley microcontroller (gyroscope, accelerometer, compass) is not
  modelled; SPI1 answers nothing.
- **Hardware video decoding:** the VIP bitstream engine's behaviour is unknown, so starts complete
  immediately and no video picture is decoded.
- **Undumped ROMs and keys (handled via HLE / owned roots):**
  - First Loader, the Cmep boot ROM, fuse secrets, and the DevKit CP board's boot ROM are seeded
    rather than executed.
  - Second Loader's QA flag token, secure NVS keys, memory card ECDSA root, and optional NPDRM RIF
    signatures use machine-generated roots/keys instead of Sony's private keys.
  - Syscon (Ernie) firmware key blocks are answered by HLE commands.
  - The Marvell 88W8787 WLAN/BT mask ROM is HLE'd; Bluetooth has no radio unless `robin-bt` is
    attached to an external H4 peer chardev.
- **Graphics gaps:** the Vulkan SGX back end is faster than software but not yet pixel-equivalent;
  the software renderer fails closed and logs a guest error on unsupported features. Some SGX/USSE
  features remain unmodelled (for example 2× MSAA / sample-rate stores, DSX/DSY, and certain
  texture, pack, and vector/FX8/SOP2 encodings).
- **Other hardware gaps:** VFP exception banks capture registers only (no exceptions are raised);
  MAIKA's bignum unit (`0xE0040000`) is not modelled; camera clock gating is not modelled and frames
  come from external input; MeP caches and DSP/UCI instructions are not modelled; unmodelled blocks
  in `0xE0000000–0xEFFFFFFF` read as 0 (`-d unimp`).
- **Host requirements:** the guest clock follows the host's, requiring about six free cores on
  Linux.

## What you need

**Your own decrypted firmware.** This repository contains no firmware, no keys and nothing that
downloads them. You need a decrypted 3.65 firmware tree for the console you want to emulate:

| Directory | Contents |
|---|---|
| `PUP_dec/` | the update package's decrypted payloads, among them `os0.bin`, `vs0.bin` and `sa0.bin` |
| `SLB2/`, `SLB2_dec/` | the boot loaders as shipped and decrypted (`nsbl.bin`, `second_loader.bin`, `secure_kernel.bin`, ...) |
| `fs/`, `fs_dec/` | the partitions' files as shipped and decrypted |

The tree is only read. Below, `FW_ROOT` is its path.

**A Linux host** with about six free cores (the guest clock follows the host's) and these packages
(Debian/Ubuntu names):

    sudo apt install build-essential git meson ninja-build pkg-config python3-venv \
        libglib2.0-dev libpixman-1-dev zlib1g-dev libslirp-dev libgcrypt20-dev \
        libsdl2-dev libpipewire-0.3-dev libvulkan-dev mesa-vulkan-drivers

## Build

    git clone --recurse-submodules https://github.com/Grarak/psp2-lle.git && cd psp2-lle
    python3 -m venv .venv && .venv/bin/pip install pyfatfs "setuptools<81" imageio-ffmpeg cryptography
    mkdir qemu/build && cd qemu/build
    ../configure --target-list=arm-softmmu --enable-sdl --disable-gtk --disable-werror --disable-docs
    ninja qemu-system-arm qemu-img && cd ../..

## Make a disk image

The eMMC image is a separate, writable file built from the firmware tree.

    export FW_ROOT=/path/to/decrypted-3.65
    .venv/bin/python tools/mkemmc.py --firmware "$FW_ROOT" --out build/emmc.img

For a retail tree add `--size-mb 4096 --ux0-mb 0 --sa0-image SA0`: a retail console has no
internal `ux0:`, and the retail update package has no factory `sa0`, so `SA0` is a factory `sa0`
image (font and dictionary data), for example a DevKit tree's `PUP_dec/sa0.bin`.

## Boot

    .venv/bin/python tools/boot_capture.py --firmware "$FW_ROOT" --emmc build/emmc.img

Add `--model pch1000`, `pch2000`, or `vte1000` for a retail tree. The window shows the PlayStation logo, the health warning
and then the home screen; sound plays on the host's default output. The run ends with Ctrl+C or
after `--seconds N`.

The window is the pad and the front touch panel: arrows, X cross, Z circle, S square, A triangle,
Q/W L/R, Return start, Backspace select, Home PS, End power, and the mouse for touch.

Each run writes its logs to `build/runs/run-*/` (`build/runs/last-run` is the newest):
`uart.log` is the Vita's console, `stderr.log` QEMU's messages, `deci4p.log` the Target Manager
traffic, `video/display.mp4` the screen with its sound. `tools/boot_report.py RUN` summarises a
run.

## Options

- **Ensō, taiHEN and HENkaku.** `tools/prepare_enso.py` copies the image with Ensō ex v5.0's
  boot payloads and taiHEN installed; boot it with `--taihen DIR` instead of `--emmc`. It needs the
  official `enso_ex.vpk` and `taihen.skprx`, `henkaku.skprx` and `henkaku.suprx`, which
  `tools/extract_hencore_tai.py` takes out of h-encore v2.0's `system.dat`.

      .venv/bin/python tools/prepare_enso.py --firmware "$FW_ROOT" --emmc build/emmc.img \
          --enso-vpk enso_ex.vpk --tai-dir TAI_DIR --unsafe-homebrew --out build/enso

  For the PS TV machine (`--model vte1000`) add `--model dolce`: like Ensō's installer on a PS TV,
  it writes `psp2config_dolce`'s modules to `ur0:tai/boot_config.txt`, which Ensō boots instead of
  the console's own script.

- **host0: and launching.** `--host0 DIR` serves `DIR` as `host0:` through
  [psp2-tooling](https://github.com/Grarak/psp2-tooling)'s Target Manager stand-in, and
  `--launch host0:/app/eboot.bin` or `--launch TITLEID` starts an application. While a run is up,
  `psp2-tooling/devkit/psp2_input.py RUN/deci4p-input.sock press cross` sends input.
- **Installing a VPK.** psp2-tooling's `devkit/vpk_promoter` installs a VPK through the firmware's
  own promoter: stage it into the `host0:` directory, then `--launch host0:/promoter.bin
  --launch-titleid VPKINST01`.
- **Memory card.** `tools/mkmsif.py --firmware "$FW_ROOT" --out build/msif-root` makes an
  authentication root, `tools/mkmsif_image.py --out build/msif.img` a card; attach them with
  `--msif build/msif.img --msif-auth build/msif-root`.
- **DevKit CP board.** `tools/mkcpemmc.py --out build/cp-emmc.img` builds its eMMC from a DevKit
  tree; `--cp-emmc build/cp-emmc.img` adds the board.
- **Home screen music.** The music is on the factory `pd0` partition, which the update package
  does not contain. `tools/add_pd0.py IMAGE PD0_DIR OUT` adds a pd0 holding
  `data/systembgm/home.at9` to an image.
- **Input from the command line.** `--press BUTTON@SECONDS`, `--touch X,Y@SECONDS` and
  `--unlock-after-shell SECONDS` schedule input in guest time.
- **Cameras.** `tools/camera_frame.py` wraps a raw YUV422 frame; `--camera-front FILE` and
  `--camera-back FILE` feed it to the cameras.
- **Renderer.** The default software renderer is the accurate one. `--sgx-renderer vulkan`
  selects a faster Vulkan back end that is not yet pixel-equivalent, and `--no-slc` skips the
  model of the GPU's system-level cache.

`tools/boot_capture.py --help` lists the rest.

## Two boundaries owned by the emulator

Second Loader's Qaf token and the memory card's ECDSA authentication are signed with private keys
nobody has. The machine replaces those roots with its own: `tools/mkqaf.py` and `tools/mkmsif.py`
generate them, and the launcher creates the Qaf token under `build/` on first use. `--no-qaf` boots
without it, and the secure kernel then refuses seven SELFs, as on a stock DevKit.

## Tests

    cd tools && FW_ROOT=/path/to/decrypted-3.65 ../.venv/bin/python -m unittest

The machine-level tests start the built `qemu-system-arm` with the firmware's NSKBL loaded but
never run; without `FW_ROOT` they are skipped.

## License

GPL-3.0 (`LICENSE`). The `qemu` submodule is QEMU's own licensing, GPL-2.0 for the machine's
files.
