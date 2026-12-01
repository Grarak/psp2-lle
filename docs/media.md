# Media processors

The PS Vita's two media engines: Venezia, the eight-core MeP cluster that runs the codec engine
for audio and other media work, and the VIP (Venezia Image Processing), two MeP processing units
in front of the video decode accelerators. Both run firmware that ships in the system update in
the clear, loaded by the ARM side's `SceCodecEngineWrapper` (`vnz_wrapper.skprx`).

## Summary

- **Venezia is eight MeP-c5 cores (MPEs) with IVC2 VLIW coprocessors.** Its firmware,
  `os0:kd/vnzimg.skprx`, is an unencrypted MeP image of 0x126B14 bytes that the ARM loads into
  main memory and releases from reset.
- **The ARM talks to Venezia through a mailbox block in Pervasive** at 0xE3106000: eight
  request slots in Venezia's scratch memory, a doorbell per slot, and a reply word per slot that
  raises an ARM interrupt.
- **Venezia sees memory through windows** that the ARM programs in ScePervasive2 before the
  release.
- **The VIP is two big-endian MeP processing units** with firmware `os0:kd/vipimg.skprx`; the
  ARM waits for both to report a ready state before it uses them.

## Venezia

**The cores.** Each MPE is a MeP-c5 core with an IVC2 coprocessor, a 16 KB instruction cache, a
16 KB data cache, 64 KB of data RAM in four banks, a DMA controller and two timer channels, at
266.7 MHz; four MPEs share a 256 KB L2. Their `$id` (control register 17) values are 0x00300500,
0x00310500 … 0x00370500, MeP-c5 cores 48 to 55; the firmware tells them apart by bits 16–18.
IVC2 is a 3-way VLIW: one MeP instruction plus up to two coprocessor instructions in a 64-bit
bundle, SIMD over 8 × 8, 4 × 16 or 2 × 32-bit lanes with 256-bit accumulators. `bsrv` and `jsrv`
enter bundle mode (PSW.OM, bit 12); the image uses 112 coprocessor mnemonics in about 1810 VLIW
subroutines. Four opcodes in the image (0x28–0x2B, between `cpxor3` and `cppacku.b`) are absent
from binutils; each follows a write to ccr 8–11 and, by their use, permute bytes: byte i of the
result is byte (ccr >> 4i) & 15 of the two 64-bit sources.

**The image.** The second load segment of `vnzimg.skprx` (`SceVeneziaImage`) is MeP code and
data for address 0x00800000: a vector table of `jmp`s (reset at 0x80063C), a textbook startup
that clears the registers and probes `$opt`, and a 2 MB runtime footprint in the 8 MB local
window. Each core writes its `$id` into scratch memory at 4 + ($id >> 14).

**Address map** (Venezia's view, after the developer wiki):

| Range | Cache | Contents |
|---|---|---|
| 0x00800000, 8 MB | | the local window: the image and its data |
| 0x004F0000– | | MPE-internal registers: the per-MPE block and the semaphore bank |
| 0x18000000–0xBFFFFFFF | L1, L2 | private, the physical region |
| 0xC0000000–0xDFFFFFFF | L2 | public memory, in four 128 MB windows |
| 0xE0000000–0xEFFFFFFF | uncached | the physical region again (the ARM's peripherals) |
| 0xF0000000–0xF7FFFFFF | uncached | four 32 MB windows; 0xF1840000 is the scratch memory |

**Windows.** ScePervasive2 +0x3A0 + n × 4 is the physical address behind 0xC0000000 + n × 128 MB,
and +0x390 + n × 4 the address behind 0xF0000000 + n × 32 MB; the ARM rounds them to the window
size. A 3.65 boot writes:

| Register | Values |
|---|---|
| +0x300, +0x304, +0x308, +0x30C, +0x310 | 0x1D001000, 0x40200000, 0x40800000, 0x40C00000, 0x42600000 |
| +0x380, +0x400 | 0x40800000 (the local window's base) |
| +0x390–+0x39C (and again +0x3B0–+0x3BC) | 0x1E000000, 0x20000000, 0x22000000, 0x40000000 |
| +0x3A0–+0x3AC | 0x18000000, 0x20000000, 0x40000000, 0x48000000 |

So 0xC0000000 is physical 0x18000000, 0xC8000000 CDRAM, 0xD0000000 main memory (0xD0800000 the
image) and 0xF1840000 the scratch memory at 0x1F840000. The image hardcodes the same
translations. The other registers' roles are unknown.

**Start.** `SceAvcodec`'s `module_start` runs its initialisers and registers with
`SceCodecEngineWrapper`, which locks and loads `vnzimg.skprx` through `ksceSblFwLoader`, writes 1
to the first word of `SceVeneziaSpram` (physical 0x1F840000, 0x20000 bytes), cleans the data
cache, programs the windows, releases Venezia (ScePervasiveReset +0x30, through
`ScePervasiveForDriver_A7E64C6F`) and waits in 100 µs sleeps for the word to become 8. The
firmware writes the 8 once it is up. SMC 0x110 (bus 1, start) precedes the release. The same
scratch memory holds the encrypted secure kernel during boot, and the wrapper uses it across
suspend and resume.

**MPE-internal registers.**

| Address | Use |
|---|---|
| 0x004F1000 + n × 0x20 + 0x00 | MPE n's pending word: an inter-core interrupt for n |
| + 0x08 | written 0xFF at each core's start; polled by the start-up rendezvous |
| + 0x10 | send: writing 1 << target raises target's reschedule interrupt (MeP channel 17) |
| 0x004F1800 + n × 0x20 + 0x08 | a second bank, initialised the same way |
| 0x004FD000–0x004FD030 | the semaphore bank: test-and-set locks, 0 free; 0x004FD024 and 0x004FD028 are the MPE heaps' locks, acquired by reading |

The ScePervasive test-and-set blocks at +0x8000–+0xF000 are not used by Venezia.

### The mailbox

The block at 0xE3106000 (`ScePervasiveMailboxReg`):

| Offset | Use |
|---|---|
| +0x010 + slot × 4 | reply status: Venezia ORs bits in, the ARM writes back to clear; raises ARM interrupt 0x50 + slot |
| +0x110 + slot × 4 | doorbell: the ARM writes 0x12345678 |
| +0x130 | checked first by Venezia's doorbell handler |

`SceCodecEngineWrapper` registers sixteen handlers, `SceVeneziaMailbox00`–`15`, on interrupts 80
to 95. A request takes one of eight slots: the command block is at scratch memory + (slot + 4) ×
0x100 (Venezia's 0xF1840400 + slot × 0x100), the doorbell is rung after a cache flush, and the
caller waits on an event flag bit without a timeout.

| Command block offset | Field |
|---|---|
| +0x00 | command word: bits 8:0 the command, the bits above flags (0x10000 asks for a reply) |
| +0x04 | sequence number |
| +0x08–+0x14 | four arguments (typically a buffer in scratch memory) |
| +0x18 | result |
| +0x1C | state: \| 1 when taken, \| 2 when done |

**On the Venezia side** the doorbells raise MeP interrupt source 15, enabled only on MPE 7. Its
handler checks +0x130, walks the doorbells from the slot after the last one served, acknowledges
one set word by writing it back and clears the interrupt — one slot per interrupt. Eight RPC
tasks, one per slot, all on MPE 7, wait for it, look the command up in a 512-entry handler table
(103 entries filled) and run it; with the reply flag set they write the result's low 16 bits to
the slot's reply word. On the ARM side a reply's low half releases the waiting caller and its
high half marks the slot pending.

| Command | Use |
|---|---|
| 0x1F0, 0x1F1 | `SceCodecEngineWrapperForDriver_2DD83BB0`, `_3C5E9CC3` |
| 0x1F2 | allocate codec engine memory |
| 0x1F7 | performance monitor initialisation, the first request of a boot |
| 0x1F9 | work spread over six cores |
| 0x140, 0x141 | audio, during playback |
| 0x100 | an Avcodec request |

The wrapper holds the eight permits of `SceCodecEngineDsp0Rpc` until start-up command 0x1F7 is
answered, so every later request waits for it.

**Audio decoders.** `SceAvcodec`'s audio decoder sends each codec's requests from a family of six
consecutive commands, picked by the decoder type in six wrappers (avcodec.skprx 3.65
0x81004DD0–0x8100505C): ATRAC9 (type 0x1003) from 0x80, MP3 (0x1004) 0xB0–0xB5, AAC (0x1005,
and 0x1008 with an argument of 1) 0xC0–0xC5, 0x1006 from 0x100 and 0x1007 from 0x110. The 0x100
above is the first of type 0x1006's.

What the family's first four do, from a DevKit trace of Sony's own MP3 and AAC decodes (a kernel
plugin hooking `SceAvcodec`'s import of the wrapper's request function while an app drove
`sceAudiodec`):

| Offset | Request | Block in, block out |
|---|---|---|
| +0 | the decoder's memory size (`sceAudiodecInitLibrary`) | the handle's codec; word 9 the size (MP3 0x5BC0, AAC-LC 0x15BC0) |
| +1 | create | handle, memory, the stream's info |
| +2 | delete | as create |
| +3 | decode one frame | ES and PCM addresses and room; words 2 and 4 the bytes consumed and decoded |

Each takes a 0x80-byte block as its first argument, which the wrapper copies into scratch memory
(0x1F85FC00 here) and back after the reply. Its words: 0 the handle ((codec & 0x3FFF) << 16 |
the stream's index), 1 the ES buffer, 2 the ES bytes, 3 the PCM buffer, 4 the PCM bytes, 5 the
word length (16), 8 and 9 the decoder's memory and size, from 12 `SceAudiodecInfo` (its size
first). For a decode the ES buffer goes by its physical address (the wrapper cleans the ARM's
cache) and the PCM to a bounce area in scratch memory just below the block (0x1F85E800 for MP3,
0x1F85DC00 for AAC), copied out after; the kernel puts its own sizes in words 2 and 4 whatever the
caller passed: MP3 0x5A1 and 0x1200, AAC 0x700 and 0x1000. Decode's other arguments are 1, 0 and
1 (frames, and blocks); the reply's result is the slot's word 6, 0 on success. Create's second
argument is the word 0x1F7's reply filled in (`SceCodecEngineWrapperForDriver_6A1184EA(0)`);
with 0 there the firmware answers 0x807F0008. During these decodes Venezia's clock
(ScePervasiveBaseClk +0x20) read 1, 41 MHz. The decoder's
memory is a 0x1F2 kind 1 request (0xD0A45700, in the 2 MiB heap seen through the public window);
`sceAudiodecTermLibrary` sends no codec request, only the memory's 0x1F3. Sony's MP3 output
matched ffmpeg's to one least significant bit (10 s, 192 kbps); its AAC-LC differs from
ffmpeg's by a mean of 22 against an RMS of 987, two decoders' rounding.

**Venezia's own memory table.** The image carries its heaps at local 0x800340: a count (7), then
{key, base, size}: 0x1000 at 0x40A00000 (2 MiB), 0x3000 at 0x20000000 (128 MiB of CDRAM),
0x1000000 at 0x40960000, 0x1000001 at 0x40958000, 0x2001000 at 0x40810800, 0xFFFFFFFE at
0x40957000 and 0xFFFFFFFF at 0x4E0000 (MPE-internal). All but the CDRAM heap lie in the 4 MiB
from 0x40800000, which is why the image has to be loaded there. The CDRAM heap may shrink and move
within CDRAM, but not out of it: pointed at main memory, the cores never get past the boot
word's 1.

**Memory.** Command 0x1F2 kind 1 allocates from a heap looked up by key in a table of {key,
base, size}: key 0x1000 is 2 MB at physical 0x40A00000, key 0x3000 128 MB at 0x20000000 (CDRAM),
each with a first-fit allocator whose free list starts at the heap's top.

### The firmware's own scheduler

All ten tasks of the codec engine's start-up (the eight RPC tasks, a runner and one more) are
created on MPE 7. A task block holds list links, its own physical address, a row, a state byte
(4 created, 1 ready, 3 running), a queue column and the saved PC; ready lists are a
two-dimensional array of {head, tail} pairs. Tasks wait with a wait-for-events(mask) call; idle
cores execute `ei; halt` and are woken by interrupts. A phase barrier over one byte per core
(advancing 0 to 5 at start-up, MPE 6 the master) synchronises the cores before the split into
master and slaves.

## VIP

The VIP's firmware, `os0:kd/vipimg.skprx`, is a second load segment of 0xA3FC8 bytes for a
big-endian MeP on a 64-bit bus, stored as byte-reversed 64-bit units: the ARM addresses it as
offset ^ 4. The driver copies it into `SceVipLpddrCode`, a 1 MiB block of main memory, which the
VIP sees at 0x800000.

**Bring-up** (`SceCodecEngineWrapper`, on the first video decoder query): power and clock the VIP
(`kscePowerSetVipClockFrequency`), clear `SceVipLpddrCode` +0xBF000–+0xD88B0, write the
configuration words (the test-and-set lock addresses 0xE3108004, 0xE310A004 and 0xE310D004 among
them), release ScePervasiveReset +0x34, then poll every millisecond, without a timeout, until
the two processing units' state words at +0xC3580 and +0xC35A0 both read 1 or both read 2.

**The power-on in detail** (`FUN_8100d184`): gate +0x34 on, ScePervasiveReset +0x180 released
through SMC 0x111 (only the secure world writes it; the normal world reads it as 0), then
ScePervasive2 +0x100 = the block's physical address (the units' window at 0x800000, read back
whole), +0x110 or +0x114 = a decoder instance's memory (CDRAM or main memory) and +0x118 or
+0x11C = 0, +0xF68 = +0xF6C = 0, +0x120 = +0xF70 = 0x1D000000, +0x200 = 0x1D001100, +0x204–+0x210
= sysmem region 1's start, region 9's start and end (the block at its top), region 1's end,
and last the clock, BaseClk +0x30 (1–6 for 41, 55, 83, 111, 166, 222 MHz). For 166 MHz and up
ScePower first raises voltage domain 3 (Venezia and the VIP) through Syscon's CtrlVoltage.

**The media bus.** Venezia and the VIP sit on bus 1 of SMC 0x110 (the GPU is bus 0). In the Vita
OS, Venezia's start brings it up at boot, so the VIP's power-on never does. While it is down,
ScePervasive2 +0x100–+0x210 ignore writes and read 0 (+0xF70 does not), and the units never
start: a payload that takes over through a power change must issue SMC 0x110(1, 1) first (DevKit,
Linux 2026-12-01). The secure world's sequence for it, from a QEMU trace of 3.65's boot: resets
+0x34, +0x180, +0x30 and +0x17C set and gates +0x34 and +0x30 cleared; BaseClk +0x30 and +0x20 =
1; gate +0x34 = 1, gate +0x30 = 1, then 3; Misc +0x38 = 0, +0x58 = 1, +0xC0 = 4; gate +0x34 = 0,
gate +0x30 = 2, then 0; resets +0x180 and +0x17C released. Venezia's start follows: BaseClk +0x20
= 5, gate +0x30 = 1, ScePervasive2 +0xE08 = 0xFFFF0000 and +0xE44 = 1, the windows, and its
reset released. The VIP starts without +0xE08 and +0xE44 and with Venezia held in reset.

**A player's start, traced** (QEMU, 3.65, SceAvPlayer opening an H.264 MP4): gate +0x34 = 1, reset
+0x180 released, ScePervasive2 +0x100 = 0x40C00000, +0x114 = +0x11C = 0 (no instance memory yet),
+0xF6C = +0xF68 = 0, +0x120 = +0xF70 = 0x1D000000, +0x200 = 0x1D001100, +0x204–+0x210 =
0x40200000, 0x40C00000, 0x40D00000, 0x42600000 (region 9 is the block itself), BaseClk +0x30 = 6
(222 MHz), reset +0x34 released. Once both state words read 1 the ARM writes command 4 into each
unit's +8 (and 2 into unit 1's +0xC) and rings both doorbells, +0x150 first; each unit clears its
doorbell word to acknowledge.

**Modes.** Sony's mode switch writes the mode + 1 into both units' command words (+8 and +0x28),
then the doorbells, unit 0's (+0x150) and unit 1's (+0x154); the units clear the command word.
Mode 3 is a suspend: both state words go to 5 (the player suspends the VIP right after starting
it and waits for 5 and 5). Mode 4 resumes: Sony first copies back the areas it saved, then waits
for both states to read 1 or both 2. On the DevKit under Linux both take well under a second.

**Decoding an access unit** (`SceCodecEngineWrapper`, 3.65, the VIP's family of its per-codec
tables at 0x81017CC4 and 0x81017D34; `SceAvcodec`'s `sceAvcdecDecodeAu` reaches it through the
wrapper's export 0xB420ABAC):

- The units take H.264 as an MPEG-2 PES stream. Each access unit goes in behind a 32-byte PES
  header (00 00 01 E0, packet length 0, flags 0x85, PTS/DTS flags 0x80 or 0xC0, header length
  0x16, the PTS and DTS in PES form, 0xFF stuffing), the two as one gather list.
- The bitstream is a ring in the decoder instance's own memory (the second of the three regions
  each instance gets). The ARM asks the library for the stream's write position, copies the
  header and the unit there (wrapping at the ring's end) and publishes the new position.
- The library's words live in the block: +0xBF000 (cleared at start), the lock words at +0xC3500,
  the state words at +0xC3580, the configuration at +0xC3800, and two stream areas, +0xC4000 and
  +0xC8000, used in turn. In a stream area +4 and +8 are the ring's start and size and +0x14 the
  write position, all as unit addresses (the library adds a fixed offset to reach them); +0x704 to
  +0x71C are the output queue's base, size, write and read words, +0x718 its lock bits.
- After the submission the ARM sleeps on the VIP's event flag (bits 0x3B04, set from the units'
  interrupts) and then reads the decoded pictures off the output queue.

**What the units can reach.** ScePervasive2 +0x204–+0x210 fence a range of main memory off from
the units, the block inside it excepted. The Vita OS fences its kernel, sysmem region 1
(0x40200000–0x42600000, the block at 0x40C00000), and `SceAvcodec` gives each decoder instance
memory outside it (`SceVideocodecHwMemBuf_Phycont`: work at 0x42700000, the ring at 0x42B00000
for a 480×272 stream). A buffer inside the fence reads as nothing to the decoder engines: the
bitstream engine still moves its read position up to the write position, but takes no packet
(Linux on the DevKit, 2026-12-01: a fence over all of main memory gave no pictures).

**Sizes.** The library sizes an instance's work memory and ring by the reference pictures'
bytes (width × height × 1.5 × references) and one picture's: up to 0x1BD800 and 0x4A400, 1.25 MiB
of work and a 512 KiB ring; up to 0x697800 and 0x151800, 4 MiB and 1 MiB; up to 0xC00000, 7 MiB
and 2 MiB. 480×272 with 16 references is the middle tier. The work memory is split into two
halves (stream buffers 4 and 8); a configuration word (+0x72C) follows the ring's size.

**Byte order.** The ring holds the PES stream as plain bytes (Sony's DMA copies it as is). What
the units write is in their own order, each 64-bit unit byte-reversed for the ARM: the
bitstream engine's output in work memory, the SEI data the library reads back (byte i at i ^ 7),
and the pictures. A 480×272 picture fills 0x3F000 bytes of a 256 KiB slot in the frame memory
(from +0x800): 512×336 samples in 4:2:0, the picture with a 16- and 32-sample border, in a tiled
layout of the VIP's own that IFTU2 reads directly (source formats 0x80140000 and 0x80180000).

**Pictures out.** `SceAvcodec` converts each picture with IFTU2 (`ksceIftuCsc`): source format
0x80140000, the picture's width and height, and one address, the luma as the units address it,
which the wrapper derives from the picture description's +8 (a = +8 + 0x400010, then
(a >> 4 & 0x1FF8000) | (a << 10 & 0x1E000000) | (a & 0xE0007FFF)): 0x20040010 for the first
picture, wherever the frame memory lies. IFTU2 reaches the frame memory through a window of its
own, ScePervasive2 +0xF60 (CDRAM) or +0xF64 (main memory), the frame memory's address in 1 MiB
steps, which the wrapper's export 0x18197103 sets before the first conversion; without it IFTU2
reads nothing. The destination may be RGB or YCbCr (4:2:0 planar, NV12): the 4:2:0 output is
byte for byte the decoded picture.

**Output order.** The units put each picture on the output queue as they finish it. They order
pictures by display time only when every PES header carries a DTS that is the container's: the
first unit's PTS less the reordering delay, then one frame duration a unit. With a PTS alone they
come out in decoding order, and a DTS off by a whole step or by half of one gave no pictures or
stalled (DevKit, 2026-12-01). Taking a picture off the queue (its read word) and releasing its
frame (the picture description's state word set to 1) are separate steps, so a decoder can keep
frames while later pictures come and put them out in PTS order itself, as H.264's output process
bumps them (the SPS's `max_num_reorder_frames`); Linux's driver does that.

**End and close.** The end of a stream is a byte in the ring's descriptor (stream buffer 0, +0xC
bits 16–23) set to 1 under lock 3 (`0x81005f3c`): the units put out the pictures they hold, then
clear the byte and send status 15. Closing the stream (`0x81005308`) gives engines 0, 1 and 0x20
of the query slot the command pair {0x84000, 0x2010000}, retires the stream's task, points the
configuration's +0xC at the close task and waits for each engine's low byte to read 1; then the
configuration's +0x114 is cleared and the units are suspended. Without the close, the next
stream's start fails.

**Under Linux** (DevKit, 2026-12-01) the units decode the same test clip to the same frame memory,
byte for byte, as Sony's decoder under the Vita OS. The comparison was taken live: an app driving
`sceAvcdecDecode` step by step and a kernel plugin copying the block, the ring and the work memory
(the wrapper's instance through its process-local storage) to the host.

**The processing units.** Both leave reset at address 0; the reset code reads `ID` bits 16–17
and jumps through a table at 0x200 to PU0 (0x804438) or PU1 (0x8248B8). Each has private local
memory at 0x200000 (8 KB of code, data from 0x202000, stack at 0x202400) that a local DMA fills
from the image. The firmware sets PSW bit 8 and cfg bit 4, which puts the interrupt vectors in
local RAM at 0x200030 + 4n.

| Control bus line | Use |
|---|---|
| 0–5 | interrupt controller: IVR, ISR, IER, IET (all edge), ILR0, ILR1 |
| 0x1000–0x1006 | local DMA: start and busy, done-interrupt enable, mode, external address, local offset and length (chunks within 0x800-byte boundaries, rounded to 16) |
| 0x4000–0x4004 | a timer; 0x4004 counts down from 0xFFFFFFFF |
| 0x6800, 0x6801 | clock and power gates of sub-units |
| 0x9000–0x9011 | an engine on PU0's local buffer at 0x202000 (mode, pointers, state, result; 0x9001 start and busy), by its use the bitstream decoder |
| 0x5001, 0x7001–0x7401 | per-unit status on PU1 |

**State word.** Each processing unit's state word goes from 0 to 1 (idle and ready) at the end
of its start-up, 2 when work is registered, 8 on suspend, 9 and 10 on other transitions; +4 is
a bit mask, +8 a command, +0x10 and +0x14 the requested and current modes, +0x18 the current
task.

**Mailbox.** The ARM signals a processing unit through ScePervasiveMailboxReg +0x154 (PU0) and
+0x150 (PU1): the unit's channel 1 interrupt acknowledges by writing the value back. The units
answer through +0x054, shared by both, under the test-and-set lock at 0xE310D004: they OR their
bits into a pending word, send the bits not masked (the ARM starts with the mask 0xFFFFFFFF) and
release the lock. The ARM sees +0x050 and +0x054 as interrupts 0x38 and 0x39. A unit's NMI
handler writes 0xFFFFFFFF to +0x054 as a crash signal.

**Behind it** are the video decode blocks the developer wiki names on the VIP crossbar at
0xEC400000: "vdpd", "vdpm" and "bap" (pixel and motion decode, bitstream analysis). Their register
interfaces are undocumented.
