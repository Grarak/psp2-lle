# PlayStation Vita hardware and firmware

What is known about the PS Vita's hardware and how firmware 3.60 and 3.65 drive it, from reverse
engineering the firmware and from measurements on a DevKit (PDEL) and a retail PCH-1000. The
pages describe the hardware and the firmware, not the emulator; [The emulator](emulator.md) says
what the `psp2` machine models.

## The system

| Page | Content |
|---|---|
| [Physical memory map](memory-map.md) | RAM, scratch memories, CDRAM, the peripheral blocks, the CPU |
| [Console types](console-types.md) | DevKit, TestKit and retail: identity, DIP switches, QA flags, what differs |
| [Interrupts](interrupts.md) | the GIC, secure interrupts, the dispatcher, SGIs between cores, the interrupt IDs |
| [Kernel exceptions and syscalls](kernel.md) | handler chains, the SVC path, per-thread performance counters |
| [Timers](timers.md) | long-range and word timers, the system time |
| [DMA controllers](dmac.md) | DMAC0–6, tags, the command word, DMAC5's key ring |
| [Clocks, resets and voltages](clocks-power.md) | Pervasive, the clock domains, the clock generator, the voltage rails |
| [Syscon (Ernie)](syscon.md) | the system controller: transport, packets, commands, NVS, power-off |
| [Peripherals](peripherals.md) | GPIO, UART, I2C, the SD hosts, the eMMC layout, IdStorage |

## Boot and security

| Page | Content |
|---|---|
| [Boot](boot/README.md) | from reset to the home screen, resume, how a boot stops |
| [KBL parameters](boot/kbl-param.md) | the block the secure loaders leave for the kernel |
| [Corelock](boot/corelock.md), [First boot](boot/first-boot.md), [Retail](boot/retail.md), [Ensō](boot/enso.md) | |
| [Security](security/README.md) | the secure world, the secure monitor and its SMCs |
| [Cmep / F00D](security/cmep.md), [Secure module scheduler](security/smsched.md), [SceSblSsMgr](security/ssmgr.md), [NPDRM](security/npdrm.md), [Core dumps](security/coredump.md) | |

## Graphics, display and media

| Page | Content |
|---|---|
| [SGX543MP4+](sgx/README.md) | the GPU, unit by unit, with the evidence behind each claim |
| [Display](display.md) | the IFTU plane engines, the DSI heads, the OLED panel, HDMI |
| [Audio](audio.md) | I2S, SrcMix, the codec, the sample DMA |
| [Media processors](media.md) | Venezia and the VIP |
| [Cameras](cameras.md) | sensors, receivers and the capture engines |

## I/O

| Page | Content |
|---|---|
| [USB](usb.md) | the device controllers and SceUdcd |
| [Memory card](memory-card.md) | the controller, its micro-sequencer, authentication |
| [WLAN and Bluetooth](wlan-bluetooth.md) | the Marvell 88W8787 |
| [Motion sensors](motion.md) | the Barkley microcontroller and the sensors behind it |

## DevKit

| Page | Content |
|---|---|
| [DECI4p](deci4p/README.md) | the debug protocol and its managers |
| [Transports](deci4p/transports.md), [DRFP](deci4p/drfp.md), [CTRLP](deci4p/ctrlp.md), [LOADP](deci4p/loadp.md), [DTRACEP](deci4p/dtracep.md), [DBGP](deci4p/dbgp.md), [VCP](deci4p/vcp.md) | |
| [CP board](devkit/cp-board.md), [CP relay](devkit/cp-relay.md) | the communication processor board and how it relays the PC |
| [Performance analyser](devkit/pa.md) | ScePfmReg and its traces |
