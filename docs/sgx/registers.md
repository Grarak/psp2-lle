# Register space, banks, power-up and resets

## The register space

The SGX's registers are a 0x20000-byte block at physical 0xE8400000 (SceGpuEs4 maps it as
`SceSGX543Reg`) [fw: SceGpuEs4 `SGXConfigureSystem`].

| Offsets | Bank |
|---|---|
| 0x0000-0x3FFF | bank 0 |
| 0x4000-0x7FFF | the master: what the cores share (core count, vertex data master, system-level cache, 2D unit, master events) |
| 0x8000-0xBFFF | core 0 |
| 0xC000-0xFFFF | core 1 |
| 0x10000-0x13FFF | core 2 |
| 0x14000-0x17FFF | core 3 |

A core bank holds the same register layout as bank 0, so `0x0A0C` (USE_CODE_BASE_0) is
`0x8A0C` in core 0 and `0x14A0C` in core 3.

A mapping that ends at 0xE840FFFF reaches bank 0, the master and cores 0 and 1 only: writes
meant for cores 2 and 3 through it go nowhere [dk: resident]. Map all 0x20000 bytes.

### What bank 0 is

- **A write to bank 0 reaches all four cores.** USE_CODE_BASE_n, EVENT_OTHER_PDS_EXEC and
  GLOBCOM written in bank 0 read back in every core bank [dk: baremetal]; so do
  the BIF directory, BIF_CTRL_INVAL and the TE and ISP state in register dumps
  [dk: linux-sgx], and SOFT_RESET written in bank 0 resets all four cores
  [dk: sgx-mark].
- **Most bank-0 reads return core 0's value.** A register that differs per core reads core 0's
  there [dk: baremetal].
- **The event registers are the exception.** EVENT_STATUS (0x012C), EVENT_STATUS2 (0x0118),
  their host clears and host enables exist separately in bank 0, the master and each core.
  Bank 0's EVENT_STATUS and EVENT_HOST_ENABLE read as the master's: the CPU read 0x80004000
  from both 0x012C and 0x412C, and the host enable written last wins [dk: mk-jobs].
  Which events latch where is in [events.md](events.md).
- **Registers that are only per core** read individually in their banks:
  PDS_PDM_PC_BASE (0x0B38), EVENT_PDS_ENABLE (0x0A58, 0x22008000 on core 0 under Sony's
  set-up and 0 on cores 1-3), CLKGATESTATUS (0x0008), BIF_INT_STAT and BIF_FAULT
  (0x0C04, 0x0C08) [dk: linux-sgx].
- **The ISP's region bases are split:** core 0's is ISP_RGN_BASE (0x0408), cores 1-3's are
  MASTER_ISP_RGN_BASE1-3 (0x4510, 0x4514, 0x4518) in the master
  [fw trace: ta-overlap].
- **A KICK2 written to bank 0** ran core 0's event program in one probe run and nothing in
  another [dk: baremetal]. Kick core 0's own bank (0x8AC0).

## Identity

| Register | Value on the DevKit |
|---|---|
| CORE_ID (0x0020) | 0x01174403 |
| CORE_REVISION (0x0024) | 0x00020106: revision 2.1.6 |

Read on bare metal and after a takeover under the Vita OS alike [dk: takeover]. A
USSE `ldr` of 0x0020 returns the same value [dk: baremetal]. Sony's driver
refuses to start unless its microkernel reports the core revision its build expects
([sony-driver.md](sony-driver.md)).

## Power and the start sequence

**The GPU's power domain** is switched by the secure monitor (SMC 0x110), which the kernel
reaches through ScePervasive: `ScePervasiveForDriver_84EAB5BC` powers the GPU up and
`ScePervasiveForDriver_E8656ADF` powers it down [fw: SceGpuEs4's power callbacks]. A payload
with no OS calls the SMC itself [dk: baremetal].

**Nothing reads the SGX before the start sequence.** An MMIO read of a powered-up but unstarted
GPU hangs the bus [dk: baremetal]. Sony's start writes, in this order
[fw trace: takeover]:

| Register | Value | |
|---|---|---|
| 0x4000 MASTER_CORE | 3 | ENABLE = core count − 1 [hdr]; written only here, before the master reset |
| 0x4020 MASTER_CLKGATECTL2 | 0x2A9 | the 2D unit's clock on automatic gating |
| 0x4004 MASTER_CLKGATECTL | 0xAA | |
| 0x4080 MASTER_SOFT_RESET | 0x7FF | |
| 0x4C00 | 0 | |
| 0x4D00 | 0x4C800 | |
| 0x4D04 MASTER_SLC_CTRL_BYPASS | 0x04000000 | BYP_CC: cache-consistent pages bypass the system-level cache ([memory.md](memory.md)) |
| 0x4080 MASTER_SOFT_RESET | 0 | |
| 0x0000 CLKGATECTL | 0x2AAAAA | every core (bank 0) |
| 0x0004 CLKGATECTL2 | 0x0A8A8AAA | |

Sony's driver then runs its init script, 72 writes on 3.65: the MMU directory for its own
requestor (BIF_DIR_LIST_BASE7, 0x0C50), the host interrupt enables (0x0130 = 0x4000, the
software event; 0x0110 = 0xC00), the event data mover program (0x0A68-0x0A70 in bank 0 and
core 0), each core's supervisor vector (USE_SPRV, 0x0BA0 + core bank), the kick counter
(EVENT_KICKER, 0x0AC4), and finally core 0's EVENT_KICK2 = 1, which starts its microkernel
[fw trace: takeover; fw: SceGpuEs4Init]. None of the script reads a register.

The same sequence works on bare metal and from a driver of our own after a takeover
[dk: baremetal, takeover].

**One register of SceGpuEs4's own dump list hangs the bus** when read right after the start
sequence; the driver reads the list only from a GPU it has fully initialised
[dk: baremetal]. Which register it is was not narrowed down [open].

## Soft resets

SOFT_RESET (0x0080) holds a unit's reset while its bit is set; a reset is a pulse (write the
bits, then 0).

| Bits | Units [hdr] | Measured |
|---|---|---|
| 6 (0x40) | ISP2 | Sony pulses it between a TA and its 3D and between macrotile kicks [fw trace: ta-overlap, mtsync] |
| 8 (0x100) | PDS | clears PDS_EVDM_PC_BASE, PDS_PDM_PC_BASE and PDS_STATUS bit 2, nothing else of 458 per-core registers; **alone it leaves the next TA hung** [dk: sgx-mark] |
| 0x000C8D00 | PDS, TCU_L2, UCACHEL2, USE, DCU_L2, DCU_L0L1 | drops every cached PDS program, code and data line; leaves code bases, PDS, DMS and BIF settings; the next kicks run normally [dk: resident, sgx-mark] |

- **Reset the PDS only together with the USE.** After bit 8 alone the cores' USE service
  counters still count tasks the PDS forgot (USE0_SERV_VERTEX not EMPTY), and the next TA's
  first vertex task is never served; 0x000C8D00 resets those counters too (USEn_SERV_PIXEL and
  _SERV_VERTEX read 0x00010000, EMPTY with count 0) [dk: sgx-mark].
- Reset with the GPU idle. Why the PDS needs a reset at all is in [pds.md](pds.md).
- **From the GPU:** a USSE program may write SOFT_RESET only through the supervisor call
  ([microkernel.md](microkernel.md)); Sony's microkernel never writes it otherwise
  [fw: program A]. A soft reset written from core 0's USSE reached cores 0 and 1 only
  [dk: mk-jobs]: a reset of all four cores comes from the CPU.

## Clocks

- **The core clock** is the system's GPU clock, which ScePower sets from 41 to 222 MHz
  [fw: ScePower]. Measured during a render: 5,681,102 FINAL_3D_CYCLE cycles in 25.59 ms, 222
  MHz; the clock is not lowered while the USSE is busy [dk: usse-rate].
- **EUR_CR_TIMER (0x0144)** counts at 6.88-6.93 MHz (145 ns a tick) while the clocks are forced
  on; with them gated it advances 5 per register access. It does not count while only the 2D
  unit works. A USSE `ldr` reads it [dk: eot-task]. Read through a busy OS it
  disagreed with the CPU's clock by a factor of almost 3 [dk: mk-probe]: time things
  on the CPU.
- **The event timer** (EVENT_TIMER, 0x0ACC in core 0) is what Sony's microkernel runs its
  watchdog on: 0x0101B198, enable (bit 24) plus 111000, which the driver treats as 1 ms
  (`uKernelTimerClock` 111000) [fw: SceGpuEs4, SceGpuEs4Init]. Its input clock was not
  measured [open].

### Clock gating

| Register | Values | |
|---|---|---|
| CLKGATECTL2 (0x0004) | 0x0A8A4A6A during a TA or 3D, 0x0A8A8AAA between | Sony forces the USE0 and USE1 clocks on for each run [fw trace: ta-overlap; dk: usse-rate] |
| MASTER_CLKGATECTL2 (0x4020) | bits 9:8 = 1 (on) for a 2D operation, 2 (automatic) otherwise | Sony sets 0x1A9 from before a 2D operation's commands to its completion [fw: program A 0x1E8A, 0x1DC6]; the 2D unit also runs under automatic gating [dk: ptla] |
| TA_CLK_GATE (0x0310) | 1 in all four core banks | Sony's start-up [fw trace: ta-overlap] |

**CLKGATESTATUS (0x0008)** shows, per core, which units are clocked, and is how a core's work
is seen to end:
- idle: 0x01008801; tiling: 0x011089CF. A core still tiling keeps its TA (bit 20), TE (bit 3)
  and VDM (bit 6) clocks on [dk: linux-sgx];
- a core still shading keeps ISP2, TSP, PDS or PBE (mask 0x186) on [dk: linux-sgx];
- a TA stalled on parameter memory keeps TA, TE and MTE on (0x00188838) [dk: renders-h]; so
  does a core waiting for an incomplete line's second vertex (0x00188878), with pages to spare
  [dk: baremetal-lines]: the DPM's page status and the requestors' PIM statuses tell them apart;
- core 0's PDS and USE0/USE1 read busy (0x8880) while a program on core 0 polls
  [dk: mk-jobs]: a microkernel cannot wait for core 0's clocks to stop by polling
  them.

## Register state that survives

- **TE_STATE (0x0274)** of a core that has run a TA keeps 0x00010000 through a write of 0; only
  a power cycle clears it [dk: renders-h, ctxsw-wrap].
- Registers the driver programs (DMS, ISP, PDS and BIF set-up) read 0 or their reset values
  after a power cycle of the domain [dk: takeover].

## The registers these files use

| Offset | Name [hdr] | File |
|---|---|---|
| 0x0000, 0x0004, 0x0008 | CLKGATECTL, CLKGATECTL2, CLKGATESTATUS | this file |
| 0x0020, 0x0024 | CORE_ID, CORE_REVISION | this file |
| 0x0040, 0x0078, 0x0090-0x009C, 0x0E80 | performance counter controls | [hangs.md](hangs.md), [sony-driver.md](sony-driver.md) |
| 0x0070, 0x0078, 0x0090, 0x0094 | debug bus read-out | [hangs.md](hangs.md) |
| 0x0080 | SOFT_RESET | this file |
| 0x0110-0x0140 | EVENT_HOST_ENABLE2, _CLEAR2, EVENT_STATUS2, EVENT_STATUS, _HOST_ENABLE, _HOST_CLEAR, PDS_CACHE_STATUS, _HOST_CLEAR | [events.md](events.md) |
| 0x0144 | TIMER | this file |
| 0x0148 | DOUBLE_PIXEL_PARTITIONS | [pbe.md](pbe.md) |
| 0x0200-0x0388 | VDM, TE and MTE | [ta.md](ta.md) |
| 0x0400-0x0544 | ISP and PIXELBE | [isp.md](isp.md) |
| 0x0600-0x0760 | DPM | [dpm.md](dpm.md) |
| 0x0800-0x0844 | TSP, TCU, DCU | [memory.md](memory.md), [tsp.md](tsp.md) |
| 0x0900-0x0924 | MTE, ISP and PBE checksums | [hangs.md](hangs.md) |
| 0x0A00-0x0B98 | USE: code bases, DMS, event PDS, kicks, service counters, slots, GLOBCOM, SPRV, PDS caches | [usse.md](usse.md), [pds.md](pds.md), [events.md](events.md) |
| 0x0C04-0x0CB0 | BIF: MMU, faults, requestor bases | [memory.md](memory.md) |
| 0x0E80-0x0EC8 | EMU counters | [performance.md](performance.md) |
| 0x4000-0x4080 | MASTER_CORE, clock gates, soft reset | this file |
| 0x412C-0x4134 | MASTER_EVENT_STATUS, _HOST_ENABLE, _HOST_CLEAR | [events.md](events.md) |
| 0x4144 | MASTER_MP_PRIMITIVE | [ta.md](ta.md) |
| 0x4180 | MASTER_PTLA_SLAVE_CMD_0 | [ptla.md](ptla.md) |
| 0x4334-0x4370 | master VDM batch and PIM state | [ta.md](ta.md) |
| 0x4510-0x451C | MASTER_ISP_RGN_BASE1-3, MASTER_ISP_RGN | [isp.md](isp.md) |
| 0x4750-0x47AC, 0x4800, 0x480C | master DPM | [dpm.md](dpm.md) |
| 0x4D04-0x4D34 | MASTER_SLC_CTRL_BYPASS, _EVENT_STATUS, _EVENT_CLEAR, _CTRL_INVAL, _CTRL_FLUSH | [memory.md](memory.md) |
