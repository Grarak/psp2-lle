# Taking the GPU from Sony's driver

Two ways to own the GPU: leave the Vita OS for bare metal, or take the GPU from SceGpuEs4 while
the OS runs and give it back afterwards. Both are measured.

## On bare metal

A loader hooks the system's power-off path: the kernel's standby request runs every driver's
power-off handler (SceGpuEs4's among them, which saves its microkernel and powers the GPU down),
and at the final power-off reset the hook substitutes a soft reset into a resume context that
copies a payload to 0x40300000 and jumps to it with the MMU and caches off
[dk: baremetal]. The payload then:
- powers the GPU domain through the secure monitor (SMC 0x110) and writes the start sequence
  before any register read ([registers.md](registers.md));
- resets every core's PDS, USE and caches (SOFT_RESET 0x000C8D00): the GPU still holds the
  system's PDS programs and code lines ([pds.md](pds.md)) [dk: resident];
- maps its own memory through a page directory of its own ([memory.md](memory.md)).

The bare-metal probes in these files ran this way, driven over the DevKit's communication
processor, with no microkernel: every register written from the CPU.

## Under the Vita OS

Sony's driver already lets go of the GPU on every suspend; a driver that takes it uses that path
rather than fighting the driver [dk: takeover].

### The take

1. **Check the driver.** Its module identity, a fingerprint of its system event handler's code
   and of its register-dump lists: an unknown build is refused. The 3.60, 3.65 and 3.68 drivers
   are the same code and data under three module identities [fw: SceGpuEs4 3.60, 3.65 and 3.68].
2. **Close the gate**: call the driver's own system event handler with 0x400 (later bridge calls
   from every process wait), then 0x402 until it returns 0 (no call still inside).
3. **Power state off**: 0x4005: the driver saves its microkernel's state, disables its interrupt
   and releases its register mapping, as before a suspend.
4. **Power up for ourselves**: ScePervasive's GPU power-up, a mapping of 0xE8400000, the start
   sequence, a soft reset of every core's caches and PDS, our own page tables; then CORE_ID and
   CORE_REVISION read back as expected.

It took 4.7 ms in the kernel on the DevKit [dk: takeover].

### Giving it back

SLC flush and invalidate; reset every core's caches; unmap; power the domain down; then the
driver's own resume event (1, 0x10005): it restarts its microkernel and opens the gate, and the
calls that waited go on. Nothing of Sony's state is freed or changed during the take
[dk: takeover].

Measured [dk: takeover]:
- 100 take and hand-back cycles in a row; after each test run, a libgxm test suite passed 15 of 15
  and the home screen drew.
- A 30-minute hold: the IDs read the same after it; a libgxm call started a minute in waited at the
  gate for 29 minutes and returned 57 ms after the hand-back.
- While the GPU was owned, an emulator trace showed every SGX register access was ours: Sony's
  driver did not touch the GPU, even for a volume press.

### Living beside the system

While another driver owns the GPU, every other process's GPU call sleeps at the gate
[dk: takeover]:
- system overlays (notifications, the volume bar, the quick menu) wait until the hand-back;
  system dialogs, the on-screen keyboard and Razor cannot run;
- the shell's main thread draws, so the first overlay it starts puts the shell to sleep. The
  application manager's shell watchdog checks every 15 s and kills a shell silent for 30 s, which
  reboots the console; it runs on retail units only (on a DevKit only with a registry setting)
  [fw: SceAppMgr `SceAppMgrShellWatchDog`]. A driver that holds the GPU for long has to keep the
  shell from drawing (lock its overlays) or answer the watchdog for it.
- A driver of our own registers its own system event handler after SceGpuEs4's, so it runs second
  in every phase: it answers 0x402 busy while one of its calls is in progress and takes its side
  down at 0x4005.

### Suspend while owned

The system waits for every application's power callback before it suspends. A driver that owns
the GPU must let its work finish, give back what it borrowed, and hold its callers' later GPU
calls; on resume Sony's driver takes the GPU back first, for whatever the system shows before the
application, and the other driver takes it again. Its own GPU state survives except what the
hardware lost: the parameter buffer's page list is written afresh, and its microkernel resumes
with its counts [dk: suspend].

## Video memory

The Vita OS gives an application 112 MiB of the 128 MiB of CDRAM; the shell keeps 16 MiB at
physical 0x27000000 [fw: SceProcessmgr, 3.60 and 3.65]. A driver that owns the GPU can
borrow the shell's part while it holds it: save its contents, point the shell's view at the copy,
and put everything back before the hand-back [dk: takeover].

## Where it runs

Measured on a PDEL DevKit (3.65) and on retail 3.65 units
[dk: takeover, mmu-requestors]; 3.60's driver is taken in an emulator only
[dk: retail360].
