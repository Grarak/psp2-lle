#!/usr/bin/env python3
"""Boot the psp2 machine and collect everything a run produces.

Example: python3 tools/boot_capture.py --firmware "$FW_ROOT" --taihen build/enso
Each run gets its own directory under build/runs/ with its command, the UART and QEMU logs,
the Target Manager traffic, video of the display and the SGX renders, the audio, progress
samples and the registers at the end. No firmware is changed.

Snapshots: --snapshot-disk PATH puts a qcow2 overlay over EMMC (the base image is only
opened read-only, as its backing file); --save-at-uart REGEX --snapshot NAME saves one the
first time the regex matches, and --loadvm NAME starts from it.
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

from capture_logs import CaptureLogs
from frame_video import FrameVideo, find_ffmpeg
from shell_unlock import ShellUnlock

# psp2-tooling's Target Manager stand-in serves host0:, input and launches on the DECI4p links.
DECI4P_HOST = Path(__file__).resolve().parent.parent / 'psp2-tooling/devkit/deci4p_host.py'


class QMPStream:
    """Keep partial replies across host pauses, bounded by the capture deadline.

    socket.makefile cannot resume readline after a timeout. A short socket
    timeout here is only a polling interval, never a guest-stall verdict.
    """
    def __init__(self, sock, proc, deadline):
        self.sock, self.proc, self.deadline = sock, proc, deadline
        self.pending = bytearray()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def write(self, data):
        self.sock.sendall(data)

    def readline(self):
        while b'\n' not in self.pending:
            if time.monotonic() >= self.deadline:
                raise TimeoutError('host observation budget exhausted while waiting for QMP')
            try:
                data = self.sock.recv(65536)
            except socket.timeout:
                if self.proc.poll() is not None:
                    raise RuntimeError('QEMU exited while waiting for a monitor reply')
                continue
            if not data:
                raise RuntimeError('QMP connection closed')
            self.pending.extend(data)
        line, _, remainder = self.pending.partition(b'\n')
        self.pending = bytearray(remainder)
        return bytes(line) + b'\n'


def write_json(path, value):
    # Readers can inspect an active capture without seeing a truncated JSON file.
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def file_identity(path):
    path = Path(path).resolve()
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return {'path': str(path), 'size': path.stat().st_size,
            'sha256': digest.hexdigest()}


def renderer_environment(environment):
    names = ('VK_ICD_FILENAMES', 'LP_NUM_THREADS',
             'GALLIUM_DRIVER', 'MESA_LOADER_DRIVER_OVERRIDE',
             'PERF_BUILDID_DIR', 'GALLIVM_DEBUG', 'LP_NATIVE_VECTOR_WIDTH')
    return {name: environment[name] for name in names if name in environment}


def full_secure_machine(parser, firmware):
    """Build the normal devkit machine argument from one firmware directory."""
    files = {
        'skbl': firmware / 'SLB2_dec/kernel_boot_loader.self',
        'skbl-auth-self': firmware / 'SLB2/kprx_auth_sm.self',
        'skbl-prog-rvk': firmware / 'SLB2/prog_rvk.srvk',
        'cmep': firmware / 'SLB2_dec/secure_kernel.bin',
        'cmep-auth': firmware / 'SLB2_dec/kprx_auth_sm.elf',
    }
    resolved = {name: require_firmware(parser, path, name)
                for name, path in files.items()}
    if any(',' in path for path in resolved.values()):
        parser.error('firmware paths must not contain commas')
    return 'psp2,' + ','.join(f'{name}={path}' for name, path in resolved.items())


def firmware_from_machine(machine):
    """Recover FW_ROOT when a shell expanded it in MACH without exporting it."""
    match = re.search(r'(?:^|,)skbl=([^,]+)', machine)
    if not match:
        return None
    skbl = Path(match.group(1)).expanduser()
    return skbl.parent.parent if skbl.parent.name == 'SLB2_dec' else None


def require_file(parser, value, description, hint=''):
    path = Path(value).expanduser()
    if not path.is_file():
        suffix = f'; {hint}' if hint else ''
        parser.error(f'{description} not found: {path}{suffix}')
    return str(path.resolve())


def require_removable_card_nvs(parser, path):
    try:
        nvs = Path(path).read_bytes()
    except OSError as exc:
        parser.error(f'cannot read Syscon NVS {path}: {exc}')
    if len(nvs) <= 0x486:
        parser.error(f'{path}: Syscon NVS is too short to contain memory-card mode byte 0x486')
    if not nvs[0x486] & 1:
        parser.error(f'{path}: memory-card emulation is enabled; --msif must mount ux0: from '
                     'the removable card (use a QAF directory generated without '
                     '--internal-storage)')


def require_firmware(parser, value, description):
    """Firmware loaders accept either one image or its extracted .segNN files."""
    path = Path(value).expanduser()
    if not path.is_file() and not any(path.parent.glob(path.name + '.seg[0-9][0-9]')):
        parser.error(f'{description} firmware not found: {path}; check --firmware')
    return str(path.resolve())


def stop_process(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def source_identity(root):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args],
                                       stderr=subprocess.DEVNULL)
    return {'head': git('rev-parse', 'HEAD').decode().strip(),
            'status': git('status', '--porcelain').decode(),
            # Untracked source is listed in status, not covered by this digest.
            'tracked_diff_sha256': hashlib.sha256(git('diff', 'HEAD')).hexdigest()}


def module_milestones(uart):
    result = []
    for line_number, line in enumerate(uart.splitlines(keepends=True), 1):
        # UART is written incrementally. A partial status line is not yet a
        # module result; keep it in the raw log and wait for its terminator.
        if not line.endswith(('\n', '\r')):
            continue
        match = re.match(r'\[(Sce\w+)\s*\]:(text=|Starting.*)', line)
        if match:
            result.append({'module': match[1], 'line': line_number,
                           'event': 'loaded' if match[2] == 'text=' else 'start-result',
                           'message': line.strip()})
    return result


def snapshot_metadata_path(disk, name):
    """A snapshot's metadata lives beside the overlay that holds the snapshot."""
    return disk.with_name(f'{disk.name}.{name}.json')


# Options that only change what QEMU logs or how its threads are named, never the machine.
DEBUG_ONLY_OPTIONS = {'-d', '-D', '-dfilter', '-trace', '--trace', '-name'}


def machine_args(extra):
    """The QEMU arguments that define the machine: everything but debug-only options."""
    kept, skip = [], False
    for arg in extra:
        if skip:
            skip = False
        elif arg in DEBUG_ONLY_OPTIONS:
            skip = True
        else:
            kept.append(arg)
    return kept


def snapshot_identity(qemu, bios, base_disk, machine, extra):
    """What must be unchanged for a restore to mean anything. Another build can load the
    same device sections and still behave differently, so any difference is refused.
    Debug-only options (-d, -D, -dfilter, -trace, -name) may differ, so a restore can
    add an execution trace."""
    result = {
        'qemu_binary_sha256': file_identity(qemu)['sha256'],
        'bios_sha256': file_identity(bios)['sha256'],
        'base_disk_sha256': file_identity(base_disk)['sha256'],
        'machine': machine,
        'qemu_args': machine_args(extra),
    }
    nvs = os.environ.get('SYSCON_NVS')
    if nvs:
        result['syscon_nvs'] = file_identity(Path(nvs))
    return result


# SceCtrl button bits the psp2 machine's Syscon controls replies can report (--press).
PRESS_BUTTONS = {
    'select': 0x1, 'start': 0x8, 'up': 0x10, 'right': 0x20, 'down': 0x40, 'left': 0x80,
    'l': 0x400, 'r': 0x800, 'triangle': 0x1000, 'circle': 0x2000, 'cross': 0x4000,
    'square': 0x8000, 'ps': 0x10000, 'volup': 0x100000, 'voldown': 0x200000,
    'power': 0x40000000,
}


# deci4p_host.py's line for a LOADP create-process (0x00) or launch-title (0x06) reply that
# carries an error.
LAUNCH_FAILED = re.compile(r'LOADP reply 0x0[17] to 0x0[06] result (0x(?!0 )[0-9a-f]+ \([^)]*\))')


def installed_title_launch(args):
    return bool(args.launch and re.fullmatch(r'[A-Z0-9]{9}', args.launch[0]))


def shell_gated_launch(args):
    return installed_title_launch(args) or bool(args.launch_titleid)


def launch_command(args):
    command = list(args.launch)
    if args.launch_titleid:
        command.extend(['-titleid', args.launch_titleid])
    return command


def launch_args(args, chardev):
    """deci4p_host.py's eager launch options; AppMgr launches wait for the shell."""
    if not args.launch or chardev != 'usb-host' or shell_gated_launch(args):
        return []
    return ['--launch-after', str(args.launch_after), '--launch', *launch_command(args)]


def press_schedule(presses, parser):
    """The machine's syscon-input schedule for --press BUTTON@SECONDS[:HOLD] options."""
    events = []
    for press in presses:
        match = re.fullmatch(r'([a-z]+)@(\d+(?:\.\d+)?)(?::(\d+(?:\.\d+)?))?', press)
        if not match or match.group(1) not in PRESS_BUTTONS:
            parser.error(f'invalid --press {press!r}: expected BUTTON@SECONDS[:HOLD], BUTTON one of '
                         + ', '.join(PRESS_BUTTONS))
        bit = PRESS_BUTTONS[match.group(1)]
        start = float(match.group(2))
        hold = float(match.group(3) or 0.5)
        if hold <= 0:
            parser.error(f'--press {press!r}: HOLD must be positive')
        events += [(start, False, bit), (start + hold, True, bit)]
    held, steps = {}, {}
    # At equal times releases apply before presses.
    for when, release, bit in sorted(events, key=lambda event: (event[0], not event[1])):
        held[bit] = held.get(bit, 0) + (-1 if release else 1)
        steps[when] = sum(b for b, count in held.items() if count > 0)
    return ';'.join(f'{when:.9g}:{mask:#x}' for when, mask in steps.items())


def input_at_schedule(specs, parser):
    """Timed Target Manager input for --input-at SECONDS:COMMAND options.

    COMMAND is a psp2-tooling/devkit/psp2_input.py line (touch X Y, untouch, press BUTTONS [HOLD] ...),
    sent over the Vita USB link's control socket, so it reaches SceCtrl and SceTouch as
    CTRLP packets. SECONDS is guest time; commands sharing a second keep their order.
    """
    commands = []
    for spec in specs:
        when, _, command_line = spec.partition(':')
        if not command_line.strip() or not re.fullmatch(r'\d+(?:\.\d+)?', when):
            parser.error(f'invalid --input-at {spec!r}: expected SECONDS:COMMAND')
        commands.append((float(when), command_line.strip()))
    return sorted(commands, key=lambda item: item[0])


def touch_schedule(touches, drags, parser):
    """The machine's syscon-touch schedule for --touch and --drag options.

    Coordinates are screen pixels, 0..959 by 0..543.  The front panel's active area is
    exactly twice that, the units SceTouch's report decoder clamps a Syscon report to,
    so each coordinate is doubled on the way out.
    """
    steps = []
    for touch in touches:
        match = re.fullmatch(r'(\d+),(\d+)@(\d+(?:\.\d+)?)(?::(\d+(?:\.\d+)?))?', touch)
        if not match:
            parser.error(f'invalid --touch {touch!r}: expected X,Y@SECONDS[:HOLD]')
        x, y = int(match.group(1)), int(match.group(2))
        if x >= 960 or y >= 544:
            parser.error(f'--touch {touch!r}: X must be under 960 and Y under 544')
        start = float(match.group(3))
        hold = float(match.group(4) or 0.5)
        if hold <= 0:
            parser.error(f'--touch {touch!r}: HOLD must be positive')
        # '/' separates the coordinates because -M keeps the comma for its parameters.
        steps += [(start, f'{x * 2}/{y * 2}'), (start + hold, 'none')]
    for drag in drags:
        match = re.fullmatch(r'(\d+),(\d+):(\d+),(\d+)@(\d+(?:\.\d+)?)(?::(\d+(?:\.\d+)?))?', drag)
        if not match:
            parser.error(f'invalid --drag {drag!r}: expected X1,Y1:X2,Y2@SECONDS[:DURATION]')
        x1, y1, x2, y2 = (int(match.group(index)) for index in range(1, 5))
        if max(x1, x2) >= 960 or max(y1, y2) >= 544:
            parser.error(f'--drag {drag!r}: X must be under 960 and Y under 544')
        start = float(match.group(5))
        duration = float(match.group(6) or 0.5)
        if duration <= 0:
            parser.error(f'--drag {drag!r}: DURATION must be positive')
        # A finger sliding across the glass: one contact that moves, lifted at the end.
        points = 24
        for point in range(points):
            fraction = point / (points - 1)
            steps.append((start + duration * fraction,
                          f'{round(x1 + (x2 - x1) * fraction) * 2}/'
                          f'{round(y1 + (y2 - y1) * fraction) * 2}'))
        steps.append((start + duration + 0.001, 'none'))
    # At equal times a lift applies before the next contact.
    steps.sort(key=lambda step: (step[0], step[1] != 'none'))
    for (_, point), (_, following) in zip(steps, steps[1:]):
        if point == 'none' and following == 'none':
            parser.error('--touch and --drag must not overlap: a report carries one contact')
    return ';'.join(f'{time:.9g}:{point}' for time, point in steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attempts', type=int, default=1)
    parser.add_argument('--seconds', type=float,
                        help='host observation budget; default is unlimited (Ctrl+C stops cleanly)')
    parser.add_argument('--interval', type=float, default=2)
    parser.add_argument('--progress-seconds', type=float, default=10,
                        help='report UART length and guest system-timer ticks at this host interval')
    parser.add_argument('--until-uart', help='capture once this regex matches UART output')
    parser.add_argument('--after-uart-seconds', type=float, default=0,
                        help='continue this many host seconds after the first UART match')
    parser.add_argument('--guest-seconds', type=float,
                        help='sampled virtual-time budget; may overshoot between polls (requires clock properties)')
    parser.add_argument('--firmware', type=Path,
                        help='firmware root containing SLB2 and SLB2_dec (default: FW_ROOT)')
    parser.add_argument('--emmc', type=Path,
                        help='generated eMMC image (default: EMMC or build/emmc.img)')
    parser.add_argument('--bios', type=Path,
                        help='NSKBL image override (default: FIRMWARE/SLB2_dec/nsbl.bin)')
    parser.add_argument('--machine',
                        help='QEMU machine override (default: full secure machine from FIRMWARE)')
    parser.add_argument('--qemu', type=Path,
                        help='qemu-system-arm executable (default: QEMU or local build)')
    parser.add_argument('--msif', type=Path,
                        help='optional memory-card image (default: MSIF)')
    parser.add_argument('--uart1-socket', metavar='PATH',
                        help='with --cp-emmc, also serve the Vita\'s UART1 on this Unix socket '
                             'for input; uart1.log still gets the output')
    parser.add_argument('--cp-emmc', type=Path,
                        help='DevKit CP board eMMC from tools/mkcpemmc.py (default: CP_EMMC); adds '
                             'the CP board, logging its UART0-2 to cp-uart0.log..cp-uart2.log. Runs '
                             'do not write to the image')
    parser.add_argument('--cp-usb-socket', type=Path, metavar='PATH',
                        help="connect the CP board's USB link to a DECI4p listener at PATH "
                             'instead of the Target Manager stand-in; QEMU reconnects until one '
                             'listens')
    parser.add_argument('--usb-host-socket', type=Path, metavar='PATH',
                        help="connect the Vita's own USB link (host0:'s) to a DECI4p listener at "
                             'PATH instead of the Target Manager stand-in; QEMU reconnects until '
                             'one listens')
    parser.add_argument('--host0', type=Path, metavar='DIR',
                        help='serve DIR as host0:. QEMU\'s HLE USB host on the Vita\'s own USB port '
                             'carries SceDbgUsb\'s DECI4p stream to psp2-tooling\'s deci4p_host.py, a stand-in '
                             'for the PC\'s Target Manager (packets in deci4p.log). With --cp-emmc a '
                             'second stand-in answers the CP board\'s USB port (deci4p-cp.log)')
    parser.add_argument('--deci-wait-ready', action='store_true',
                        help='wait for genuine Vita USB manager readiness before sending startup DCMP')
    parser.add_argument('--launch', nargs='+', metavar=('PATH_OR_TITLEID', 'ARG'),
                        help='with --host0: have the Target Manager stand-in start this through '
                             'LOADP, DECI4p\'s process loader, as psp2run does: a SELF path such as '
                             'host0:/app/eboot.bin with its arguments, or an installed title ID')
    parser.add_argument('--launch-after', type=float, default=0.0, metavar='SECONDS',
                        help='wait this long before --launch; path launches count from LOADP opening, while '
                             'installed-title and --launch-titleid launches count from the shell-ready UART milestone')
    parser.add_argument('--launch-titleid', metavar='TITLEID',
                        help='append LOADP -titleid TITLEID to a path launch, selecting AppMgr-managed '
                             'process creation without relying on the shell application database')
    parser.add_argument('--host0-usb-ip', metavar='ADDR',
                        help="offer the Vita's own USB port over USB/IP at ADDR, such as "
                             'tcp:127.0.0.1:3240, instead of carrying it on a chardev. QEMU '
                             "exports the enumerated device, this machine's kernel imports it "
                             "with 'usbip attach', and psp2-tooling's deci4p_host.py --usb then drives it "
                             'through the host USB stack, as a PC drives a real DevKit. Needs '
                             '--host0, and starts no stand-in for that link')
    parser.add_argument('--multi-usb-ip', metavar='ADDR',
                        help="offer the multi-connector's USB port (bus 2, where Linux's vita-udc "
                             'runs its adb and MTP gadget) over USB/IP at ADDR, such as '
                             "tcp:127.0.0.1:3240, while --host0's DECI link stays on the DevKit "
                             "port; attach it with 'sudo usbip attach -r 127.0.0.1 -b 1-2'")
    renderer_group = parser.add_mutually_exclusive_group()
    renderer_group.add_argument('--renderer', dest='renderer_mode', action='store_const',
                                const='window', help='show the display in an SDL window (default)')
    renderer_group.add_argument('--headless', dest='renderer_mode', action='store_const',
                                const='headless', help='render and capture without a window')
    parser.set_defaults(renderer_mode='window')
    parser.add_argument('--sgx-renderer', choices=('software', 'vulkan'), default='software',
                        help='the SGX back end: software (default, accurate) or vulkan (faster, '
                             'not pixel-equivalent)')
    parser.add_argument('--no-slc', action='store_true',
                        help='make GPU stores visible at once instead of modelling the SGX '
                             "system-level cache: faster, less accurate")
    parser.add_argument('--camera-front', type=Path, metavar='FILE',
                        help='framed YUV422 input for the front camera (tools/camera_frame.py)')
    parser.add_argument('--camera-back', type=Path, metavar='FILE',
                        help='framed YUV422 input for the back camera (tools/camera_frame.py)')
    parser.add_argument('--audio', metavar='DRIVER',
                        help='QEMU audiodev driver that plays the Vita speaker output (I2S7/SPDIF) on '
                             'the host: pipewire, pa, alsa, sdl, ... or none; default pipewire with '
                             'a window, none otherwise')
    parser.add_argument('--video-fps', type=int, default=30, choices=range(1, 61), metavar='FPS',
                        help='frame rate of video/display.mp4 and video/sgx.mp4 on the guest clock '
                             '(1..60, default 30)')
    parser.add_argument('--no-video', action='store_true',
                        help='do not record the display and SGX videos')
    parser.add_argument('--snapshot-disk', type=Path,
                        help='qcow2 overlay over EMMC for snapshots; created if missing')
    parser.add_argument('--save-at-uart',
                        help='savevm the first time this regex matches UART output')
    parser.add_argument('--snapshot', help='name to save under, with --save-at-uart')
    parser.add_argument('--loadvm', metavar='NAME',
                        help='start from this snapshot instead of from reset')
    parser.add_argument('--allow-incompatible-snapshot', action='store_true',
                        help='restore even if binary, bios, base disk or arguments changed')
    parser.add_argument('--final-monitor', action='append', default=[], metavar='COMMAND',
                        help='HMP command to run once the VM is stopped at the end (repeatable; '
                             'output in final-monitor.txt). Debugging only: avoid device reads')
    parser.add_argument('--final-memory', action='append', default=[], metavar='CPU:REG:WORDS',
                        help='at the end, dump WORDS words of guest virtual memory at register REG '
                             '(R00..R15) of CPU, e.g. 3:R13:128 for a kernel stack (final-monitor.txt)')
    parser.add_argument('--press', action='append', default=[], metavar='BUTTON@SECONDS[:HOLD]',
                        help='hold a button from this guest second for HOLD seconds (default 0.5) '
                             'through the Syscon HLE controls (repeatable); BUTTON is one of '
                             + ', '.join(PRESS_BUTTONS))
    parser.add_argument('--unlock-after-shell', type=float,
                        help='send an ordinary corner drag and notice tap after Shell-ready plus '
                             'this many guest seconds; uses QMP touch, not a firmware patch')
    parser.add_argument('--qaf', type=Path, metavar='DIR',
                        help='a tools/mkqaf.py directory (default build/qaf for eMMC ux0:, or '
                             'build/qaf-msif with --msif so ux0: stays on the removable card; '
                             'with --launch the corresponding -launch directory adds system-debug '
                             'so that secure_kernel loads a user SELF from host0:): its nvs.bin is the '
                             'Syscon NVS and its root.bin the key the Qaf token in it is verified '
                             "under, so the console has that token's QA flags. SYSCON_NVS overrides it")
    parser.add_argument('--no-qaf', action='store_true',
                        help='boot as a stock DevKit with no QA flags: secure_kernel then refuses '
                             'the system debugger and MagicGate SELFs with 0x800f0b33')
    parser.add_argument('--npdrm-rsa-root', type=Path, metavar='FILE',
                        help='0x100-byte RSA modulus file (tools/mkrif.py rif_rsa_root.bin) '
                             'standing in for Sony rif signing key; SceNpDrm\'s rif moduli '
                             'are replaced with it as the module loads')
    parser.add_argument("--secure-nvs-keys", type=Path, metavar="FILE",
                        help="32-byte AES-XTS key pair from tools/mkqaf.py; normally selected "
                             "automatically with the Qaf directory")
    parser.add_argument('--msif-ecdsa-root', type=Path, metavar='FILE',
                        help='0xe0-byte encrypted ECDSA table (tools/mkmsif.py root_table.bin) '
                             'that replaces SceMsif\'s memory-card root as the module loads')
    parser.add_argument('--msif-auth', type=Path, metavar='DIR',
                        help='tools/mkmsif.py output directory; configures root_table.bin, '
                             'media_key.bin, card_auth_key.bin and card_certificate.bin as one set')
    parser.add_argument('--pristine', action='store_true',
                        help="keep the eMMC image unchanged: the guest's writes go to a temporary "
                             'overlay (snapshot=on) that is discarded when QEMU exits')
    parser.add_argument('--first-boot', action='store_true',
                        help="power on with the Syscon's stored date lost (syscon-rtc-lost=on), "
                             'so the firmware runs its first-boot setup instead of the home screen')
    parser.add_argument('--touch', action='append', default=[], metavar='X,Y@SECONDS[:HOLD]',
                        help='place a front panel contact at screen pixel X,Y from this guest '
                             'second for HOLD seconds (default 0.5) through the Syscon HLE '
                             'front panel reports (repeatable, one contact at a time)')
    parser.add_argument('--drag', action='append', default=[], metavar='X1,Y1:X2,Y2@SECONDS[:DURATION]',
                        help='slide one contact from X1,Y1 to X2,Y2 over DURATION seconds '
                             '(default 0.5) from this guest second, then lift (repeatable)')
    parser.add_argument('--input-at', action='append', default=[], metavar='SECONDS:COMMAND',
                        help='send this Target Manager input command (psp2-tooling/devkit/psp2_input.py syntax, '
                             'e.g. "170:touch 480 400", "171:untouch", "180:press cross 1") once '
                             'this guest second is reached, into input-at.txt (repeatable)')
    parser.add_argument('qemu_args', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.attempts < 1 or any(not math.isfinite(value) or value <= 0
                                for value in (args.interval, args.progress_seconds)):
        parser.error('attempts and time intervals must be positive')
    if args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0):
        parser.error('seconds must be positive')
    if not math.isfinite(args.after_uart_seconds) or args.after_uart_seconds < 0 or (args.after_uart_seconds and not args.until_uart):
        parser.error('after-uart-seconds requires until-uart and must be nonnegative')
    if args.guest_seconds is not None and (not math.isfinite(args.guest_seconds) or args.guest_seconds <= 0):
        parser.error('guest-seconds must be positive')
    input_schedule = press_schedule(args.press, parser)
    if args.unlock_after_shell is not None:
        if args.touch or args.drag or args.input_at:
            parser.error('--unlock-after-shell cannot be combined with scheduled touch/drag/input-at')
        try:
            ShellUnlock(args.unlock_after_shell)
        except ValueError as error:
            parser.error(str(error))
    contact_schedule = touch_schedule(args.touch, args.drag, parser)
    input_commands = input_at_schedule(args.input_at, parser)
    try:
        until = re.compile(args.until_uart) if args.until_uart else None
    except re.error as exc:
        parser.error(f'invalid until-uart regex: {exc}')
    root = Path(__file__).resolve().parent.parent
    if os.environ.get('SYSCON_NVS'):
        nvs = Path(os.environ['SYSCON_NVS'])
        if not nvs.is_absolute():
            nvs = root / nvs
        os.environ['SYSCON_NVS'] = str(nvs.resolve())
    base = root / 'build/runs'
    base.mkdir(parents=True, exist_ok=True)
    extra = args.qemu_args
    if extra[:1] == ['--']:
        extra = extra[1:]
    # A host thread per Vita core; explicit -accel/-icount arguments replace it.
    if not any(arg in ('-accel', '-icount') or arg.startswith(('-accel=', '-icount='))
               for arg in extra):
        extra = ['-accel', 'tcg,thread=multi', *extra]
    explicit_machine = args.machine or os.environ.get('MACH')
    firmware = args.firmware
    if firmware is None and os.environ.get('FW_ROOT'):
        firmware = Path(os.environ['FW_ROOT'])
    if firmware is None and explicit_machine:
        firmware = firmware_from_machine(explicit_machine)
    if firmware is None:
        parser.error('give --firmware or set FW_ROOT to your decrypted firmware tree')
    firmware = firmware.expanduser().resolve()
    machine_base = explicit_machine or full_secure_machine(parser, firmware)
    qemu_path = require_file(parser,
        args.qemu or os.environ.get('QEMU', root / 'qemu/build/qemu-system-arm'),
        'QEMU executable', 'use --qemu or build qemu-system-arm')
    bios_path = require_file(parser,
        args.bios or os.environ.get('BIOS', firmware / 'SLB2_dec/nsbl.bin'),
        'NSKBL BIOS', 'use --firmware or --bios')
    emmc = args.emmc or Path(os.environ.get('EMMC', 'build/emmc.img'))
    base_disk = emmc if emmc.is_absolute() else root / emmc
    base_disk = Path(require_file(parser, base_disk, 'eMMC image',
                                  'use --emmc or run tools/mkemmc.py'))
    drive = 'if=sd,format=raw,file=' + str(base_disk) + (',snapshot=on' if args.pristine else '')
    msif_drive = []
    msif = args.msif or (Path(os.environ['MSIF']) if os.environ.get('MSIF') else None)
    if msif:
        msif = msif if msif.is_absolute() else root / msif
        msif = require_file(parser, msif, 'memory-card image', 'use --msif')
        # A .qcow2 card is an overlay (qemu-img create -b card.img -F raw), so that
        # runs to compare can start from the same card contents.
        msif_format = 'qcow2' if str(msif).endswith('.qcow2') else 'raw'
        msif_drive = ['-drive', f'if=sd,index=2,format={msif_format},file=' + str(msif)]
    cp_emmc = args.cp_emmc or (Path(os.environ['CP_EMMC']) if os.environ.get('CP_EMMC') else None)
    if cp_emmc:
        cp_emmc = cp_emmc if cp_emmc.is_absolute() else root / cp_emmc
        cp_emmc = require_file(parser, cp_emmc, 'CP eMMC image', 'run tools/mkcpemmc.py')
        if ',' in cp_emmc:
            parser.error('the CP eMMC path must not contain commas')
    host0 = None
    if args.host0:
        host0 = (args.host0 if args.host0.is_absolute() else Path.cwd() / args.host0).resolve()
        if not host0.is_dir():
            parser.error(f'{host0} is not a directory')
    if args.launch and not host0:
        parser.error('--launch needs --host0')
    if args.launch_titleid:
        if not args.launch or installed_title_launch(args):
            parser.error('--launch-titleid needs a path-form --launch')
        if not re.fullmatch(r'[A-Z0-9]{9}', args.launch_titleid):
            parser.error('--launch-titleid must be a nine-character title ID')
    if args.multi_usb_ip:
        if args.host0_usb_ip:
            parser.error('--multi-usb-ip and --host0-usb-ip both need the one USB/IP export')
        if ',' in args.multi_usb_ip:
            parser.error('--multi-usb-ip must not contain a comma')
    if args.host0_usb_ip:
        if not host0:
            parser.error('--host0-usb-ip needs --host0')
        if ',' in args.host0_usb_ip:
            parser.error('--host0-usb-ip must not contain a comma')
    if (args.save_at_uart or args.loadvm) and not args.snapshot_disk:
        parser.error('--save-at-uart and --loadvm need --snapshot-disk')
    if bool(args.save_at_uart) != bool(args.snapshot):
        parser.error('--save-at-uart and --snapshot go together')
    try:
        save_at = re.compile(args.save_at_uart) if args.save_at_uart else None
    except re.error as exc:
        parser.error(f'invalid save-at-uart regex: {exc}')
    disk = identity = loadvm_meta = None
    if args.snapshot_disk:
        disk = args.snapshot_disk if args.snapshot_disk.is_absolute() else root / args.snapshot_disk
        identity = snapshot_identity(qemu_path, bios_path, base_disk, machine_base, extra)
        if not disk.exists():
            if args.loadvm:
                parser.error(f'{disk} does not exist')
            disk.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([str(Path(qemu_path).with_name('qemu-img')), 'create', '-q',
                            '-f', 'qcow2', '-F', 'raw', '-b', str(base_disk.resolve()), str(disk)],
                           check=True)
        drive = 'if=sd,format=qcow2,file=' + str(disk)
        if args.loadvm:
            meta_path = snapshot_metadata_path(disk, args.loadvm)
            if not meta_path.exists():
                parser.error(f'no metadata for snapshot {args.loadvm!r} ({meta_path})')
            loadvm_meta = json.loads(meta_path.read_text())
            mismatch = {key: {'snapshot': loadvm_meta['identity'].get(key), 'now': value}
                        for key, value in identity.items()
                        if loadvm_meta['identity'].get(key) != value}
            if mismatch and not args.allow_incompatible_snapshot:
                parser.error('the snapshot was taken with a different setup; refusing to '
                             'restore it:\n' + json.dumps(mismatch, indent=2))

    for _ in range(args.attempts):
        dest = Path(tempfile.mkdtemp(prefix=time.strftime('run-%Y%m%d-%H%M%S-'), dir=base))
        # Keep a stable inspection path for the newest capture. Use a relative
        # target so the capture tree remains relocatable, and replace it
        # atomically so readers never observe a half-created link.
        last_run = base / 'last-run'
        temporary_link = base / f'.last-run.{os.getpid()}.tmp'
        try:
            temporary_link.unlink()
        except FileNotFoundError:
            pass
        temporary_link.symlink_to(dest.name)
        os.replace(temporary_link, last_run)
        # Keep the socket path short regardless of checkout location.
        with tempfile.TemporaryDirectory(prefix='psp2-qmp-') as tmp, CaptureLogs(dest) as logs:
            endpoint = str(Path(tmp) / 'monitor.sock')
            run_extra = list(extra)
            inherited = [logs.writers['uart']]
            # A user-supplied -D would otherwise bypass the combined collector.
            # Keep the original destination as a copy after QEMU closes its log.
            diagnostic_copy = None
            if '-D' in run_extra:
                option = run_extra.index('-D')
                diagnostic_copy = Path(run_extra[option + 1])
                run_extra[option + 1] = f'/dev/fd/{logs.writers["qemu"]}'
                inherited.append(logs.writers['qemu'])
            machine = machine_base
            nvs = os.environ.get('SYSCON_NVS')
            if not args.no_qaf and not nvs:
                flags = 'allow-magicgate,kernel-debug' + (',system-debug' if args.launch else '')
                if args.qaf:
                    qaf = args.qaf
                else:
                    qaf_name = 'qaf-msif' if msif else 'qaf'
                    if args.launch:
                        qaf_name += '-launch'
                    qaf = Path('build') / qaf_name
                qaf = (qaf if qaf.is_absolute() else root / qaf).resolve()
                if not (qaf / "nvs.bin").exists() or not (qaf / "secure_nvs_keys.bin").exists():
                    command = [sys.executable, str(root / 'tools' / 'mkqaf.py'),
                               '--firmware', str(firmware), '--out', str(qaf),
                               '--flags', flags]
                    if not msif:
                        command.append('--internal-storage')
                    subprocess.run(command, check=True)
                nvs = str(qaf / 'nvs.bin')
                machine += (',qaf-root=' + str(qaf / 'root.bin') + ',second-loader=' +
                            str(firmware / 'SLB2_dec' / 'second_loader.bin') +
                            ',secure-nvs-keys=' + str(qaf / 'secure_nvs_keys.bin'))
            if nvs:
                if ',' in nvs:
                    parser.error('SYSCON_NVS path must not contain a comma')
                if msif:
                    require_removable_card_nvs(parser, nvs)
                machine += ',syscon-nvs=' + nvs
            if args.secure_nvs_keys:
                secure_nvs_keys = (args.secure_nvs_keys if args.secure_nvs_keys.is_absolute()
                                   else root / args.secure_nvs_keys).resolve()
                if not secure_nvs_keys.is_file():
                    parser.error(f"--secure-nvs-keys {secure_nvs_keys} does not exist")
                machine += ",secure-nvs-keys=" + str(secure_nvs_keys)
            if args.npdrm_rsa_root:
                rsa_root = (args.npdrm_rsa_root if args.npdrm_rsa_root.is_absolute()
                            else root / args.npdrm_rsa_root).resolve()
                if not rsa_root.exists():
                    parser.error(f'--npdrm-rsa-root {rsa_root} does not exist '
                                 '(tools/mkrif.py writes build/npdrm-root/rif_rsa_root.bin)')
                machine += ',npdrm-rsa-root=' + str(rsa_root)
            if args.msif_ecdsa_root:
                msif_root = (args.msif_ecdsa_root if args.msif_ecdsa_root.is_absolute()
                             else root / args.msif_ecdsa_root).resolve()
                if not msif_root.exists():
                    parser.error(f'--msif-ecdsa-root {msif_root} does not exist '
                                 '(tools/mkmsif.py writes build/msif-root/root_table.bin)')
                machine += ',msif-ecdsa-root=' + str(msif_root)
            if args.msif_auth:
                if args.msif_ecdsa_root:
                    parser.error('--msif-auth and --msif-ecdsa-root are mutually exclusive')
                auth_dir = (args.msif_auth if args.msif_auth.is_absolute()
                            else root / args.msif_auth).resolve()
                auth_files = {
                    'msif-ecdsa-root': auth_dir / 'root_table.bin',
                    'msif-media-key': auth_dir / 'media_key.bin',
                    'msif-auth-key': auth_dir / 'card_auth_key.bin',
                    'msif-card-certificate': auth_dir / 'card_certificate.bin',
                }
                for prop, path in auth_files.items():
                    if not path.is_file():
                        parser.error(f'--msif-auth requires {path}')
                    if ',' in str(path):
                        parser.error(f'--msif-auth path must not contain commas: {path}')
                    machine += f',{prop}={path}'
            if input_schedule:
                machine += ',syscon-input=' + input_schedule
            if contact_schedule:
                machine += ',syscon-touch=' + contact_schedule
            if args.first_boot:
                machine += ',syscon-rtc-lost=on'
            cp_args = []
            if cp_emmc:
                # The CP board's UARTs take the serial ports after the Vita's seven.
                # snapshot=on keeps the CP's writes out of the built image.  The
                # Vita's UART1 (a DevKit's line to the CP, Linux's console=ttyS1)
                # goes to uart1.log.
                uart1 = ['-serial', f'file:{dest / "uart1.log"}']
                if args.uart1_socket:
                    # Also a socket to type into.
                    uart1 = ['-chardev', f'socket,id=uart1,path={args.uart1_socket},server=on,'
                                         f'wait=off,logfile={dest / "uart1.log"}',
                             '-serial', 'chardev:uart1']
                cp_args = ['-drive', f'if=sd,index=3,format=raw,snapshot=on,file={cp_emmc}',
                           *uart1, *(['-serial', 'null'] * 5)]
                for index in range(3):
                    cp_args += ['-serial', f'file:{dest / f"cp-uart{index}.log"}']
            target_managers = []
            vita_control_path = None
            if args.multi_usb_ip:
                machine += ',usb-ip=' + args.multi_usb_ip + ',usb-ip-bus=2'
                host = args.multi_usb_ip.rpartition(':')[0].removeprefix('tcp:')
                print(f'{dest.name}: once the gadget is up on bus 2, run\n'
                      f'    sudo usbip attach -r {host or "127.0.0.1"} -b 1-2', flush=True)
            if host0:
                # The PC's cables: the Vita's own USB port, which carries host0:, and the CP
                # board's USB port when the board runs.  Each stand-in listens first; QEMU
                # connects to it as a client.
                links = [] if args.usb_host_socket else [('usb-host', 'deci4p.log', '0xa100')]
                if cp_emmc and not args.cp_usb_socket:
                    links.append(('cp-usb', 'deci4p-cp.log', '0xa000'))
                if args.host0_usb_ip:
                    # The Vita's own port goes to this machine's kernel instead of a
                    # chardev, so its Target Manager is started by hand once the device
                    # has enumerated and usbip attach has imported it.
                    machine += ',usb-ip=' + args.host0_usb_ip
                    links = links[1:]
                    host, _, port = args.host0_usb_ip.rpartition(':')
                    print(f'{dest.name}: once the UART shows the USB port up, run\n'
                          f'    sudo usbip attach -r {host.removeprefix("tcp:") or "127.0.0.1"} '
                          f'-b 1-2\n'
                          f'    {sys.executable} {DECI4P_HOST} --usb '
                          f'--log-dir {dest} --host0 {host0} '
                          f'--control {dest / "deci4p-input.sock"}', flush=True)
                for chardev, log_name, vita_node in links:
                    socket_path = Path(tmp) / f'{chardev}.sock'
                    host_log_path = dest / f'{Path(log_name).stem}-host.log'
                    # Only the Vita USB link accepts interactive controls. The CP link merely
                    # relays DECI4p and does not need another Unix socket (whose path can also
                    # exceed Linux's AF_UNIX limit inside a timestamped capture directory).
                    control_path = (dest / f'{Path(log_name).stem}-input.sock'
                                    if chardev == 'usb-host' else None)
                    if control_path is not None:
                        vita_control_path = control_path
                    with open(host_log_path, 'w') as host_log:
                        target_managers.append(subprocess.Popen(
                            [sys.executable, str(DECI4P_HOST), '--socket', str(socket_path),
                             '--log-dir', str(dest), '--log-name', log_name, '--vita-node', vita_node,
                             *(['--wait-for-ready'] if args.deci_wait_ready and chardev == 'usb-host' else []),
                             *(['--control', str(control_path)] if control_path is not None else []),
                             '--host0', str(host0), *launch_args(args, chardev)],
                            stdout=host_log, stderr=subprocess.STDOUT))
                    deadline = time.monotonic() + 10
                    while not socket_path.exists():
                        if target_managers[-1].poll() is not None or time.monotonic() >= deadline:
                            for manager in target_managers:
                                stop_process(manager)
                            raise RuntimeError(f'deci4p_host.py did not start; see {host_log_path}')
                        time.sleep(0.05)
                    cp_args += ['-chardev', f'socket,id={chardev},path={socket_path},reconnect-ms=100']
                    machine += f',{chardev}={chardev}'
            if args.usb_host_socket:
                cp_args += ['-chardev', f'socket,id=usb-host,path={args.usb_host_socket.resolve()},'
                                        'reconnect-ms=100']
                machine += ',usb-host=usb-host'
            if cp_emmc and args.cp_usb_socket:
                cp_args += ['-chardev', f'socket,id=cp-usb,path={args.cp_usb_socket.resolve()},'
                                        'reconnect-ms=100']
                machine += ',cp-usb=cp-usb'
            if args.sgx_renderer == 'vulkan':
                machine += ',sgx-renderer=vulkan'
            if args.no_slc:
                machine += ',sgx-slc=off'
            for prop, path in (('camera-front', args.camera_front),
                               ('camera-back', args.camera_back)):
                if path:
                    path = path.resolve()
                    if ',' in str(path):
                        parser.error(f'--{prop} path must not contain commas')
                    machine += f',{prop}={path}'
            video = None
            ffmpeg = None if args.no_video else find_ffmpeg()
            if not args.no_video and ffmpeg is None:
                print('warning: no ffmpeg with libx264 (install imageio-ffmpeg into .venv); '
                      'recording no video', flush=True)
            if ffmpeg is not None:
                # QEMU streams the IFTU0 scanout and every SGX render; the encoder
                # thread turns them into constant-rate videos on the guest clock.
                video = FrameVideo(dest / 'video', args.video_fps, ffmpeg)
                # SceAudio's mixer reaches the SrcMix data ports as DMAC4 writes;
                # QEMU appends that PCM to the audio stream and finish() muxes it in.
                machine += (f',frame-stream={video.path},frame-stream-fps={args.video_fps}'
                            f',audio-stream={video.audio.path}')
                inherited.append(video.write_fd)
            audio = args.audio or ('pipewire' if args.renderer_mode == 'window' else 'none')
            audio_args = []
            if audio != 'none' and '-audiodev' not in run_extra:
                audio_args = ['-audiodev', f'{audio},id=psp2-speaker',
                              '-global', 'psp2-audio.audiodev=psp2-speaker']
            command = [
                qemu_path,
                # The CP board's CPU needs a TCG thread beside the Vita's four.
                '-M', machine, '-smp', '4,maxcpus=5' if cp_emmc else '4',
                '-bios', bios_path,
                '-serial', f'file:/dev/fd/{logs.writers["uart"]}', *cp_args,
                '-display', 'sdl' if args.renderer_mode == 'window' else 'none',
                *audio_args,
                '-drive', drive, *msif_drive,
                '-qmp', 'unix:' + endpoint + ',server=on,wait=off', *run_extra,
                # Restore paused, so the clocks can be checked against the snapshot first.
                *(['-S', '-loadvm', args.loadvm] if args.loadvm else []),
            ]
            (dest / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
            run_env = dict(os.environ)
            configuration = {
                'seconds': args.seconds, 'interval': args.interval,
                'until_uart': args.until_uart,
                'after_uart_seconds': args.after_uart_seconds,
                'guest_seconds': args.guest_seconds,
                'progress_seconds': args.progress_seconds,
                'renderer_mode': args.renderer_mode,
                'sgx_renderer': args.sgx_renderer,
                'sgx_slc': not args.no_slc,
                'cp_emmc': cp_emmc,
                'host0': str(host0) if host0 else None,
                'title_launch_gate': ('vshbridge : shell ready'
                                      if shell_gated_launch(args) else None),
                'snapshot_disk': str(disk) if disk else None,
                'save_at_uart': args.save_at_uart,
                'snapshot': args.snapshot,
                'loadvm': args.loadvm,
                'renderer_environment': renderer_environment(run_env),
                'log_order': 'host receive order; independent stream buffering may reorder guest events',
                'kernel_log': 'kernel.log mirrors uart.log; kernel printf has no independent channel',
                'video': {
                    'directory': 'video' if video else None,
                    'fps': args.video_fps if video else None,
                    'ffmpeg': ffmpeg,
                    'display': 'IFTU0 scanout, recorded when changed, at most once per frame',
                    'sgx': 'each completed SGX render target',
                    'clock': 'video time equals guest virtual time',
                },
                'affinity': sorted(os.sched_getaffinity(0)),
            }
            (dest / 'configuration.json').write_text(json.dumps(configuration, indent=2) + '\n')
            manifest = {
                'qemu_binary': file_identity(command[0]),
                'bios': file_identity(command[command.index('-bios') + 1]),
                'source': source_identity(root),
                'qemu_source': source_identity(root / 'qemu'),
                'snapshot_scope': 'ARM samples; MeP threads park only while the VM is stopped',
                'restored_from': loadvm_meta,
            }
            (dest / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
            try:
                if video is not None:
                    video.start()
                proc = subprocess.Popen(command, cwd=root, stdout=logs.writers['stdout'],
                    stderr=logs.writers['stderr'], pass_fds=tuple(inherited), env=run_env)
            except BaseException:
                if video is not None:
                    video.finish(None)
                for manager in target_managers:
                    stop_process(manager)
                raise
            logs.launched()
            if video is not None:
                video.launched()
            proc_started = time.monotonic()
            final_virtual_ns = None
            # Allow monitor cleanup after the host capture budget, without
            # a separate short watchdog that mistakes host pauses for hangs.
            monitor_deadline = (float('inf') if args.seconds is None else
                                proc_started + args.seconds + args.interval + 30)
            try:
                deadline = monitor_deadline
                while not Path(endpoint).exists():
                    if proc.poll() is not None:
                        raise RuntimeError(f'QEMU exited; see {dest / "stderr.log"}')
                    if time.monotonic() >= deadline:
                        raise TimeoutError('host observation budget exhausted before QMP startup')
                    time.sleep(0.1)
                # QEMU creates the Unix socket node before listen() has
                # necessarily completed.  A loaded host can therefore expose
                # the path while connect() still returns ECONNREFUSED.  Treat
                # that interval like the preceding path wait instead of
                # aborting an otherwise valid long capture.
                while True:
                    sock = socket.socket(socket.AF_UNIX)
                    sock.settimeout(1)
                    try:
                        sock.connect(endpoint)
                        break
                    except (ConnectionRefusedError, FileNotFoundError):
                        sock.close()
                        if proc.poll() is not None:
                            raise RuntimeError(f'QEMU exited before QMP accepted a connection; '
                                               f'see {dest / "stderr.log"}')
                        if time.monotonic() >= monitor_deadline:
                            raise TimeoutError('host observation budget exhausted before QMP accepted a connection')
                        time.sleep(0.05)
                with sock:
                    with QMPStream(sock, proc, monitor_deadline) as stream:
                        stream.readline()  # QMP greeting

                        def qmp(name, arguments=None):
                            stream.write((json.dumps({'execute': name, 'arguments': arguments or {}}) + '\n').encode())
                            while True:
                                line = stream.readline()
                                if not line:
                                    raise RuntimeError('QMP connection closed')
                                reply = json.loads(line)
                                if 'error' in reply:
                                    raise RuntimeError(reply['error'])
                                if 'return' in reply:
                                    return reply['return']

                        def monitor(command):
                            return qmp('human-monitor-command', {'command-line': command})

                        qmp('qmp_capabilities')
                        properties = {item['name'] for item in qmp('qom-list', {'path': '/machine'})}
                        clocks = {'virtual-time-ns', 'next-virtual-event-delay-ns'} <= properties
                        if args.guest_seconds is not None and not clocks:
                            raise RuntimeError('guest-seconds requires the PSP2 diagnostic clock properties')
                        def clock_value(name):
                            return qmp('qom-get', {'path': '/machine', 'property': name})
                        instruction_counter = 'arm-instruction-count' in properties
                        restored = saved = None
                        if args.loadvm:
                            restored = {
                                'name': args.loadvm,
                                'virtual_time_ns': clock_value('virtual-time-ns') if clocks else None,
                                'arm_instruction_count':
                                    clock_value('arm-instruction-count') if instruction_counter else None,
                            }
                            restored['matches_snapshot'] = all(
                                restored[key] == loadvm_meta.get(key)
                                for key in ('virtual_time_ns', 'arm_instruction_count'))
                            qmp('cont')

                        def take_snapshot():
                            """Stop, record exactly where, savevm, resume."""
                            error = None
                            for attempt in range(10):
                                qmp('stop')
                                uart_now = (dest / 'uart.log').read_bytes()
                                point = {
                                    'name': args.snapshot,
                                    'uart_bytes': len(uart_now),
                                    'uart_lines': uart_now.count(b'\n'),
                                    'virtual_time_ns': clock_value('virtual-time-ns') if clocks else None,
                                    'arm_instruction_count':
                                        clock_value('arm-instruction-count') if instruction_counter else None,
                                    'host_seconds': round(time.monotonic() - started, 3),
                                    'attempt': attempt + 1,
                                }
                                error = monitor('savevm ' + args.snapshot).strip()
                                if not error:
                                    path = snapshot_metadata_path(disk, args.snapshot)
                                    write_json(path, {**point, 'disk': str(disk), 'identity': identity,
                                                      'created_by': str(dest.relative_to(root))})
                                    qmp('cont')
                                    return {**point, 'metadata': str(path)}
                                # A device refuses while non-serialisable work is in flight
                                # (an open DMAC hash): let the guest run on briefly, retry.
                                qmp('cont')
                                time.sleep(0.05)
                            raise RuntimeError('savevm failed: ' + error)

                        initial_virtual = clock_value('virtual-time-ns') if clocks else None
                        started = proc_started
                        observations = []
                        next_report = 0.0
                        matched = False
                        matched_at = None
                        virtual_elapsed = None
                        stop_reason = None
                        try:
                            pending_inputs, input_outputs = list(input_commands), []
                            title_ready_at = None
                            title_launch_sent = False
                            shell_unlock = (ShellUnlock(args.unlock_after_shell)
                                            if args.unlock_after_shell is not None else None)
                            while True:
                                iteration_started = time.monotonic()
                                elapsed = iteration_started - started
                                uart = (dest / 'uart.log').read_text(errors='replace')
                                if (shell_gated_launch(args) and title_ready_at is None and
                                        'vshbridge : shell ready' in uart):
                                    title_ready_at = elapsed
                                if (title_ready_at is not None and not title_launch_sent and
                                        elapsed - title_ready_at >= args.launch_after):
                                    if vita_control_path is None:
                                        raise RuntimeError('AppMgr launch needs the Vita USB control socket')
                                    with socket.socket(socket.AF_UNIX) as control:
                                        control.connect(str(vita_control_path))
                                        command_line = 'launch ' + ' '.join(launch_command(args)) + '\n'
                                        control.sendall(command_line.encode())
                                        reply = control.recv(0x1000).decode('utf-8', 'replace').strip()
                                    (dest / 'launch-control.log').write_text(
                                        f'host {elapsed:.3f}s after shell-ready: {command_line}{reply}\n')
                                    title_launch_sent = True
                                # A launch LOADP answered with an error ends the run: nothing
                                # more will happen that the budget is waiting for.
                                launch_failure = None
                                if args.launch and (dest / 'deci4p.log').exists():
                                    launch_failure = LAUNCH_FAILED.search(
                                        (dest / 'deci4p.log').read_text(errors='replace'))
                                matched = bool(until and until.search(uart))
                                if matched and matched_at is None:
                                    matched_at = elapsed
                                if save_at and saved is None and save_at.search(uart):
                                    saved = take_snapshot()
                                virtual_ns = clock_value('virtual-time-ns') if clocks else None
                                if virtual_ns is not None:
                                    virtual_elapsed = (virtual_ns - initial_virtual) / 1e9
                                if launch_failure:
                                    stop_reason = 'launch-failed ' + launch_failure.group(1)
                                elif args.seconds is not None and elapsed >= args.seconds:
                                    stop_reason = 'host-budget-exhausted'
                                elif args.guest_seconds is not None and virtual_elapsed >= args.guest_seconds:
                                    stop_reason = 'guest-budget-reached'
                                elif matched_at is not None and elapsed - matched_at >= args.after_uart_seconds:
                                    stop_reason = 'uart-milestone-reached'
                                done = stop_reason is not None
                                if shell_unlock is not None and not done:
                                    if virtual_elapsed is None:
                                        raise RuntimeError('Shell input requires the virtual clock')
                                    events = shell_unlock.advance(uart, virtual_elapsed)
                                    if events is not None:
                                        qmp('input-send-event', {'events': events})
                                    write_json(dest / 'shell-unlock.json', shell_unlock.report())
                                input_clock = virtual_elapsed if virtual_elapsed is not None else elapsed
                                while pending_inputs and not done and input_clock >= pending_inputs[0][0]:
                                    when, command_line = pending_inputs.pop(0)
                                    if vita_control_path is None:
                                        raise RuntimeError('--input-at needs the Vita USB control socket')
                                    try:
                                        with socket.socket(socket.AF_UNIX) as control:
                                            control.connect(str(vita_control_path))
                                            control.sendall((command_line + '\n').encode())
                                            reply = control.recv(0x1000).decode('utf-8', 'replace').strip()
                                    except OSError as error:
                                        reply = f'failed: {error}'
                                    input_outputs.append(f'guest {input_clock:.1f}s host {elapsed:.1f}s '
                                                         f'(scheduled {when:g}s) {command_line} -> {reply}')
                                    (dest / 'input-at.txt').write_text('\n'.join(input_outputs) + '\n')
                                if elapsed >= next_report or done:
                                    # LRT5 is the firmware's system timer. Reads are
                                    # non-destructive; unlike GIC MMIO, safe via HMP.
                                    timer = monitor('xp/8wx 0xe20b6000')
                                    words = [int(x, 16) for x in re.findall(
                                        r'0x([0-9a-fA-F]{8})', timer)]
                                    ticks = (words[0] | (words[1] << 32)
                                             if len(words) == 8 else None)
                                    observation = {
                                        'host_seconds': round(elapsed, 3),
                                        'virtual_time_ns': virtual_ns,
                                        'arm_instruction_count': clock_value('arm-instruction-count') if 'arm-instruction-count' in properties else None,
                                        'host_load_average': list(os.getloadavg()),
                                        'virtual_elapsed_seconds': virtual_elapsed,
                                        'next_virtual_event_delay_ns': clock_value('next-virtual-event-delay-ns') if clocks else None,
                                        'qemu_status': qmp('query-status'),
                                        'uart_lines': len(uart.splitlines()),
                                        'system_timer_ticks': ticks,
                                        'timer_control': words[7] if len(words) == 8 else None,
                                        'until_uart_matched': matched,
                                    }
                                    milestones = module_milestones(uart)
                                    observation['last_module_milestone'] = (milestones[-1]
                                                                              if milestones else None)
                                    observation['host_seconds'] = round(
                                        time.monotonic() - started, 3)
                                    observation['sample_duration_host_seconds'] = round(
                                        time.monotonic() - iteration_started, 3)
                                    observations.append(observation)
                                    write_json(dest / 'milestones.json', milestones)
                                    write_json(dest / 'progress.json', observations)
                                    print(f'{dest.name}: host {observation["host_seconds"]:.1f}s, '
                                          f'{observation["uart_lines"]} UART lines, '
                                          f'guest system-timer ticks={ticks}, '
                                          f'virtual elapsed={virtual_elapsed}', flush=True)
                                    next_report = time.monotonic() - started + args.progress_seconds
                                if done:
                                    break
                                delay = 0.5
                                if shell_unlock is not None and shell_unlock.next_at is not None:
                                    delay = min(delay, max(0.01, shell_unlock.next_at - virtual_elapsed))
                                if args.seconds is not None:
                                    delay = min(delay, max(0.01, args.seconds - elapsed))
                                time.sleep(delay)
                        except KeyboardInterrupt:
                            stop_reason = 'user-interrupt'
                            print(f'{dest.name}: stopping at user request', flush=True)
                        result = {'stop_reason': stop_reason,
                                  'host_seconds': round(time.monotonic() - started, 3),
                                  'virtual_elapsed_seconds': virtual_elapsed,
                                  'uart_milestone_first_seen_host_seconds': matched_at,
                                  'boot_complete': None,
                                  'snapshot': {'saved': saved, 'restored': restored}}
                        write_json(dest / 'result.json', result)
                        first = monitor('info registers -a')
                        (dest / 'registers-first.txt').write_text(first)
                        time.sleep(args.interval)
                        qmp('stop')
                        final_virtual_ns = clock_value('virtual-time-ns') if clocks else None
                        second = monitor('info registers -a')
                        (dest / 'registers-stopped.txt').write_text(second)
                        uart = (dest / 'uart.log').read_text(errors='replace')
                        sysmem = re.search(r'\[SceSysmem\s*\]:text=0x([0-9a-fA-F]+)', uart)
                        barriers = [(0x51014a7c, 0x51014ab0, 0x51014b10)]
                        if sysmem:
                            text_base = int(sysmem[1], 16)
                            barriers.append((text_base + 0x22b80, text_base + 0x22bb4, text_base + 0x22c20))
                        for cpu, registers in re.findall(r'CPU#(\d+)(.*?)(?=CPU#|\Z)', second, re.S):
                            monitor('cpu ' + cpu)
                            # Acquire keeps lock in R04; release keeps it in R05.
                            # Only follow pointers inside decoded barriers; arbitrary
                            # registers may point at unsafe MMIO such as the GIC.
                            pc = int(re.search(r'R15=([0-9a-fA-F]+)', registers)[1], 16)
                            names = set()
                            for acquire, release, end in barriers:
                                if acquire <= pc < end:
                                    names.add('R04' if pc < release else 'R05')
                            for name in sorted(names):
                                match = re.search(name + r'=([0-9a-fA-F]+)', registers)
                                if match:
                                    addr = int(match[1], 16)
                                    # Avoid unaligned garbage and device space (GIC
                                    # debug reads can crash QEMU). Normal RAM only.
                                    if 0x1000 <= addr < 0x60000000 and addr % 4 == 0:
                                        memory.append(f'CPU {cpu} {name} {addr:#x}\n' + monitor(f'x/4wx {addr:#x}'))
                        memory.append('NSKBL physical lock\n' + monitor('xp/4wx 0x51028008'))
                        (dest / 'memory.txt').write_text('\n'.join(memory))
                        final = []
                        cpu_registers = dict(re.findall(r'CPU#(\d+)(.*?)(?=CPU#|\Z)', second, re.S))
                        for spec in args.final_memory:
                            cpu, name, words = spec.split(':')
                            match = re.search(name + r'=([0-9a-fA-F]+)', cpu_registers.get(cpu, ''))
                            if not match:
                                final.append(f'{spec}: no such register sample')
                                continue
                            addr = int(match[1], 16)
                            # Guest RAM only; device space (GIC and friends) is not safe to read here.
                            if not (0x1000 <= addr < 0xE0000000):
                                final.append(f'{spec}: {addr:#x} is outside guest RAM, skipped')
                                continue
                            final.append(f'CPU {cpu} {name}={addr:#x}\n' + monitor(f'x/{int(words)}wx {addr:#x}'))
                        for command_line in args.final_monitor:
                            final.append(f'(monitor) {command_line}\n' + monitor(command_line))
                        if final:
                            (dest / 'final-monitor.txt').write_text('\n'.join(final))
                        result['final_uart_lines'] = len(uart.splitlines())
                        write_json(dest / 'result.json', result)
                        write_json(dest / 'milestones.json', module_milestones(uart))
                        qmp('quit')
                proc.wait(timeout=10)
            except Exception as exc:
                write_json(dest / 'result.json', {
                    'stop_reason': 'observation-error',
                    'host_seconds': round(time.monotonic() - proc_started, 3),
                    'error': str(exc), 'boot_complete': None,
                })
                raise
            finally:
                stop_process(proc)
                for manager in target_managers:
                    stop_process(manager)
                if video is not None:
                    summary = video.finish(final_virtual_ns)
                    result_path = dest / 'result.json'
                    if result_path.exists():
                        stored = json.loads(result_path.read_text())
                        stored['video'] = summary
                        write_json(result_path, stored)
                    for name, item in summary['sources'].items():
                        print(f'{dest.relative_to(root)}/video/{item["video"]}: '
                              f'{item["records"]} {name} records, {item["seconds"]:.1f} s',
                              flush=True)
                    if summary.get('error'):
                        print(f'video recording error: {summary["error"]}', flush=True)
            logs.thread.join(timeout=10)
            if diagnostic_copy is not None:
                import shutil
                shutil.copyfile(dest / 'qemu.log', diagnostic_copy)
            lines = len((dest / 'uart.log').read_text(errors='replace').splitlines())
            print(f'{dest.relative_to(root)}: {lines} UART lines', flush=True)


if __name__ == '__main__':
    # A SIGTERM (timeout, kill PID) would end Python without its finally blocks and leave
    # QEMU's deci4p_host.py helpers running; as SystemExit it stops them first.
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(128 + signum))
    main()
