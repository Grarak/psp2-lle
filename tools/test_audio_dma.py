"""Synthetic DMA timing checks, and the functional SrcMix conversion and mixing."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from qtest import QTestConnection, connect, qmp


ROOT = Path(__file__).resolve().parent.parent
QEMU = os.environ.get('QEMU', str(ROOT / 'qemu/build/qemu-system-arm'))
DMA = 0xe0400000
CLOCK = 0xe04dc000
SOURCE = 0xe04a0200
DESTINATION = 0x50002000
SRCMIX_RESET = 0xe31010e0
SRCMIX_GATE = 0xe31020e0


class AudioConnection(QTestConnection):
    def __init__(self, stream):
        super().__init__(stream)
        self.records = []

    def command(self, command):
        result = super().command(command)
        self.records.append(dict(command=command, reply=result))
        return result

    def word(self, address):
        return struct.unpack('<I', self.read(address, 4))[0]

    def put(self, address, value):
        self.command(f'writel {address:#x} {value:#x}')

    def step(self, nanoseconds):
        self.command(f'clock_step {nanoseconds}')

    def divider(self, divisor):
        for offset in (0x18, 0x1c):
            self.put(CLOCK + offset, 0x10000 | divisor)

    def start(self, length=16, destination=DESTINATION, channel=0):
        self.command(f'memset {destination:#x} {length} 0x5a')
        for offset, value in ((0, SOURCE), (4, destination), (8, 0x06000000 | length),
                              (12, 0x1000), (0x1c, 1)):
            self.put(DMA + channel * 0x80 + offset, value)


@contextmanager
def machine(name):
    with tempfile.TemporaryDirectory(prefix='audio-dma-') as temporary:
        work = Path(temporary)
        bios = work / 'loop.bin'
        bios.write_bytes(struct.pack('<I', 0xeafffffe))
        disk = work / 'state.qcow2'
        subprocess.run([str(Path(QEMU).with_name('qemu-img')), 'create', '-f',
                        'qcow2', str(disk), '8M'], check=True, stdout=subprocess.DEVNULL)
        command = [QEMU, '-M', f'psp2-pch1000,audio-stream={work / "ports.bin"}', '-smp', '4', '-bios', str(bios),
                   '-accel', 'qtest', '-display', 'none', '-serial', 'null',
                   '-drive', f'if=sd,index=2,file={disk},format=qcow2',
                   '-qmp', f'unix:{work}/qmp,server=on,wait=off',
                   '-qtest', f'unix:{work}/qtest,server=on,wait=off']
        connection = None
        with (work / 'qemu.log').open('w+') as log:
            process = subprocess.Popen(command, stdout=log, stderr=log)
            try:
                with connect(work / 'qmp', process) as monitor, \
                     connect(work / 'qtest', process) as debugger, \
                     monitor.makefile('rwb', buffering=0) as stream, \
                     debugger.makefile('rwb', buffering=0) as debug_stream:
                    json.loads(stream.readline())
                    qmp(stream, 'qmp_capabilities')
                    connection = AudioConnection(debug_stream)
                    connection.tap = work / 'ports.bin'
                    for unit in range(3):
                        connection.put(SRCMIX_GATE + unit * 4, 1)
                    connection.divider(24576)
                    connection.put(DMA + 0x904, 0xffff)
                    yield connection, stream
                    qmp(stream, 'quit')
                if process.wait(timeout=5) != 0:
                    raise RuntimeError('audio DMA QEMU failed')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                artifacts = os.environ.get('AUDIO_DMA_ARTIFACTS')
                if artifacts:
                    destination = Path(artifacts) / name
                    destination.mkdir(parents=True, exist_ok=False)
                    log.flush()
                    shutil.copyfile(work / 'qemu.log', destination / 'qemu.log')
                    if (work / 'ports.bin').is_file():
                        shutil.copyfile(work / 'ports.bin', destination / 'ports.bin')
                    (destination / 'commands.json').write_text(json.dumps(dict(
                        command=command, exit_code=process.returncode,
                        records=connection.records if connection else [],
                        firmware_executed=False, dsp_executed=False), indent=2) + '\n')


SRCMIX0 = 0xe04a0000
PCM_IN = 0x50010000
PCM_OUT = 0x50020000
PRIME = 512     # frames an input queues before it feeds the output (psp2-audio.c)


def pcm(frames):
    return b''.join(struct.pack('<hh', left, right) for left, right in frames)


def frames_of(data):
    return [struct.unpack_from('<hh', data, offset) for offset in range(0, len(data), 4)]


def srcmix_clock(connection, clock, divisor):
    """Clock `clock` (0 = stream A, 1 = stream B, 2 = output) of SrcMix0 at 24.576 MHz / divisor."""
    for word in range(2):
        connection.put(CLOCK + 8 + clock * 8 + word * 4, 0x10000 | divisor)


def srcmix_stream(connection, frames, output_frames, port=0x100):
    """DMA `frames` into a SrcMix0 input on channel 1 and its output into RAM on channel 0."""
    data = pcm(frames)
    connection.command(f'write {PCM_IN:#x} {len(data)} 0x{data.hex()}')
    for offset, value in ((0, PCM_IN), (4, SRCMIX0 + port), (8, 0x60000000 | len(data)),
                          (12, 0x1000), (0x1c, 1)):
        connection.put(DMA + 0x80 + offset, value)
    for offset, value in ((0, SRCMIX0 + 0x200), (4, PCM_OUT),
                          (8, 0x06000000 | output_frames * 4), (12, 0x1000), (0x1c, 1)):
        connection.put(DMA + offset, value)


class AudioDma(unittest.TestCase):
    def test_pervasive_gate_holds_dma_and_resumes_partial_phase(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(1500000)
            connection.put(SRCMIX_GATE, 0)
            connection.step(10000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            self.assertEqual(connection.word(DMA + 0x24) & 1, 1)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.put(SRCMIX_GATE, 1)
            connection.step(499999)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            connection.step(2500001)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_pervasive_reset_blocks_started_dma_until_release(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.put(SRCMIX_RESET, 1)
            connection.start()
            connection.step(10000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\x5a' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.put(SRCMIX_RESET, 0)
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_pervasive_controls_are_per_unit_and_only_bit_zero_enables(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.put(SRCMIX_GATE + 4, 0)
            connection.put(SRCMIX_RESET + 8, 1)
            connection.start()
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            connection.put(DMA + 0x28, 1)
            connection.put(SRCMIX_GATE, 2)
            connection.put(SRCMIX_RESET, 2)
            connection.start()
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\x5a' * 16)
            connection.put(SRCMIX_GATE, 3)
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_machine_reset_clears_pervasive_audio_controls(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(SRCMIX_RESET + 4, 1)
            qmp(monitor, 'system_reset')
            for unit in range(3):
                self.assertEqual(connection.word(SRCMIX_RESET + unit * 4), 0)
                self.assertEqual(connection.word(SRCMIX_GATE + unit * 4), 0)
            connection.divider(24576)
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\x5a' * 16)
            connection.put(SRCMIX_GATE, 1)
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)

    def test_pervasive_gate_state_and_pending_dma_survive_snapshot(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(1500000)
            connection.put(SRCMIX_GATE, 0)
            self.assertEqual(qmp(monitor, 'human-monitor-command',
                                 {'command-line': 'savevm audio-gated'}), '')
            connection.put(SRCMIX_GATE, 1)
            connection.step(2500000)
            self.assertEqual(connection.word(DMA + 0x28), 1)
            self.assertEqual(qmp(monitor, 'human-monitor-command',
                                 {'command-line': 'loadvm audio-gated'}), '')
            self.assertEqual(connection.word(SRCMIX_GATE), 0)
            connection.step(10000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.put(SRCMIX_GATE, 1)
            connection.step(2500000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_output_reads_source_memory_when_each_beat_occurs(self):
        with machine(self._testMethodName) as (connection, monitor):
            for offset in (8, 12):
                connection.put(CLOCK + offset, 0x10000 | 24576)
            connection.put(CLOCK, 1)
            connection.command(f'memset {DESTINATION:#x} 16 0x11')
            for offset, value in ((0, DESTINATION), (4, 0xe04a0100),
                                  (8, 0x60000010), (12, 0x1000), (0x1c, 1)):
                connection.put(DMA + offset, value)
            connection.step(1000000)
            connection.command(f'memset {DESTINATION:#x} 16 0x22')
            connection.step(3000000)
            connection.put(0xe04a0140, 0)
            record = connection.tap.read_bytes()
            self.assertEqual(len(record), 40)
            self.assertEqual(struct.unpack_from('<HHI', record, 8), (0x100, 1, 16))
            self.assertEqual(struct.unpack_from('<Q', record, 16)[0], 1000000)
            self.assertEqual(record[24:], b'\x11' * 4 + b'\x22' * 12)

    def test_non_audio_copy_keeps_existing_completion_contract(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(DESTINATION, 0x12345678)
            for offset, value in ((0, DESTINATION), (4, DESTINATION + 16),
                                  (8, 4), (12, 0x1000), (0x1c, 1)):
                connection.put(DMA + offset, value)
            self.assertEqual(connection.word(DESTINATION + 16), 0x12345678)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.step(10000)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_multiple_channels_and_restart_do_not_share_progress(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.start(destination=DESTINATION + 32, channel=1)
            connection.step(1500000)
            connection.put(DMA + 0x1c, 0)
            connection.step(2500000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            self.assertEqual(connection.read(DESTINATION + 32, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x900), 2)
            connection.start(destination=DESTINATION + 64, length=6)
            connection.step(2000000)
            self.assertEqual(connection.read(DESTINATION + 64, 6), b'\0' * 6)
            self.assertEqual(connection.word(DMA + 0x900), 3)

    def test_data_moves_at_sample_edges_not_at_start(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            self.assertEqual(connection.read(DESTINATION, 16), b'\x5a' * 16)
            self.assertEqual(connection.word(DMA + 0x24) & 1, 1)
            connection.step(999999)
            self.assertEqual(connection.read(DESTINATION, 16), b'\x5a' * 16)
            connection.step(1)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            connection.step(2000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 12 + b'\x5a' * 4)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.step(1000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x24) & 1, 0)
            self.assertEqual(connection.word(DMA + 0x28), 1)
            self.assertEqual(connection.word(DMA + 0x900), 1)

    def test_disabled_sample_clock_holds_data_and_completion(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.start()
            connection.step(100000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\x5a' * 16)
            self.assertEqual(connection.word(DMA + 0x24) & 1, 1)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.put(CLOCK, 4)
            connection.step(4000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_pause_retains_partial_sample_phase(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(1500000)
            connection.put(CLOCK, 0)
            connection.step(100000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            connection.put(CLOCK, 4)
            connection.step(499999)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            connection.step(1)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 8 + b'\x5a' * 8)

    def test_stop_does_not_copy_the_unfinished_tail(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(1500000)
            connection.put(DMA + 0x1c, 0)
            connection.step(100000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            self.assertEqual(connection.word(DMA + 0x24) & 1, 0)
            self.assertEqual(connection.word(DMA + 0x28), 0)

    def test_rate_change_retains_phase_without_backdating_transfers(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(1500000)
            connection.divider(49152)
            connection.step(999999)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            connection.step(1)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 8 + b'\x5a' * 8)

    def test_chain_reaches_each_descriptor_in_order(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.command(f'memset {DESTINATION:#x} 16 0x5a')
            for index in range(2):
                address = 0x50001000 + index * 32
                values = (SOURCE, DESTINATION + index * 8, 0x06000008,
                          0x1000 if index else 0, 0, 0, 0,
                          0xffffffff if index else 0x50001021)
                for offset, value in enumerate(values):
                    connection.put(address + offset * 4, value)
            connection.put(DMA + 0x20, 0x50001001)
            self.assertEqual(connection.word(DMA + 0x4c), 0x50001001)
            connection.step(2000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 8 + b'\x5a' * 8)
            self.assertEqual(connection.word(DMA + 0x4c), 0x50001021)
            self.assertEqual(connection.word(DMA + 0x28), 0)
            connection.step(2000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 16)
            self.assertEqual(connection.word(DMA + 0x28), 1)

    def test_pending_transfer_survives_snapshot_and_reset_cancels_it(self):
        with machine(self._testMethodName) as (connection, monitor):
            connection.put(CLOCK, 4)
            connection.start()
            connection.step(1500000)
            connection.put(CLOCK, 0)
            self.assertEqual(qmp(monitor, 'human-monitor-command',
                                 {'command-line': 'savevm audio-wait'}), '')
            qmp(monitor, 'system_reset')
            connection.put(CLOCK, 4)
            connection.step(100000000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 4 + b'\x5a' * 12)
            self.assertEqual(connection.word(DMA + 0x24) & 1, 0)
            self.assertEqual(qmp(monitor, 'human-monitor-command',
                                 {'command-line': 'loadvm audio-wait'}), '')
            connection.put(CLOCK, 4)
            connection.step(500000)
            self.assertEqual(connection.read(DESTINATION, 16), b'\0' * 8 + b'\x5a' * 8)

    def test_srcmix_passes_a_stream_through_after_priming(self):
        with machine(self._testMethodName) as (connection, monitor):
            for clock in (0, 2):
                srcmix_clock(connection, clock, 4096)       # 6 kHz in and out
            connection.put(CLOCK, 5)
            frames = [(i + 1, -(i + 1)) for i in range(1024)]
            srcmix_stream(connection, frames, 1600)
            connection.step(400000000)
            output = frames_of(connection.read(PCM_OUT, 1600 * 4))
            start = output.index(frames[0])
            self.assertGreaterEqual(start, PRIME - 1)       # the writer's edge can come first
            self.assertEqual(output[:start], [(0, 0)] * start)
            self.assertEqual(output[start:start + 1022], frames[:1022])

    def test_srcmix_mixes_both_inputs(self):
        with machine(self._testMethodName) as (connection, monitor):
            for clock in range(3):
                srcmix_clock(connection, clock, 4096)
            connection.put(CLOCK, 7)
            data = pcm([(1000, 2000)] * 1024)
            connection.command(f'write {PCM_IN:#x} {len(data)} 0x{data.hex()}')
            connection.command(f'write {PCM_IN + 0x2000:#x} {len(data)} 0x{data.hex()}')
            for channel, source, port in ((1, PCM_IN, 0x100), (2, PCM_IN + 0x2000, 0x140)):
                for offset, value in ((0, source), (4, SRCMIX0 + port),
                                      (8, 0x60000000 | len(data)), (12, 0x1000), (0x1c, 1)):
                    connection.put(DMA + channel * 0x80 + offset, value)
            for offset, value in ((0, SRCMIX0 + 0x200), (4, PCM_OUT),
                                  (8, 0x06000000 | 1200 * 4), (12, 0x1000), (0x1c, 1)):
                connection.put(DMA + offset, value)
            connection.step(400000000)
            output = frames_of(connection.read(PCM_OUT, 1200 * 4))
            self.assertIn((2000, 4000), output)
            self.assertNotIn((1000, 2000), output[PRIME + 8:1000])

    def test_srcmix_converts_the_input_rate_to_the_output_rate(self):
        with machine(self._testMethodName) as (connection, monitor):
            srcmix_clock(connection, 0, 8192)               # 3 kHz in
            srcmix_clock(connection, 2, 4096)               # 6 kHz out
            connection.put(CLOCK, 5)
            frames = [(i * 20, i * 20) for i in range(1024)]
            srcmix_stream(connection, frames, 2400)
            connection.step(800000000)
            output = [left for left, _ in frames_of(connection.read(PCM_OUT, 2400 * 4))]
            start = output.index(20)
            # Two output frames per input frame, the second halfway between.
            self.assertEqual(output[start:start + 200], list(range(20, 2020, 10)))

    def test_srcmix_outputs_both_carry_the_whole_mix(self):
        with machine(self._testMethodName) as (connection, monitor):
            for clock in (0, 2):
                srcmix_clock(connection, clock, 4096)
            connection.put(CLOCK, 5)
            frames = [(i + 1, i + 1) for i in range(1024)]
            srcmix_stream(connection, frames, 1600)
            for offset, value in ((0, SRCMIX0 + 0x240), (4, PCM_OUT + 0x4000),
                                  (8, 0x06000000 | 1600 * 4), (12, 0x1000), (0x1c, 1)):
                connection.put(DMA + 3 * 0x80 + offset, value)
            connection.step(400000000)
            for base in (PCM_OUT, PCM_OUT + 0x4000):
                output = frames_of(connection.read(base, 1600 * 4))
                start = output.index(frames[0])
                self.assertEqual(output[start:start + 1022], frames[:1022])

    def test_srcmix_volume_command_scales_the_output(self):
        with machine(self._testMethodName) as (connection, monitor):
            for clock in (0, 2):
                srcmix_clock(connection, clock, 4096)
            connection.put(CLOCK, 5)
            connection.put(SRCMIX0 + 0x80, 0)
            for word in (0x201206, 0x4000 << 7, 0x2000 << 7, 0x4a4d, 0x2526, 0x80000,
                         0x2526, 0x1293):
                connection.put(SRCMIX0, word)
            connection.put(SRCMIX0 + 0x80, 1)
            srcmix_stream(connection, [(1000, 1000)] * 1024, 1200)
            connection.step(400000000)
            output = frames_of(connection.read(PCM_OUT, 1200 * 4))
            self.assertEqual(set(output), {(0, 0), (500, 250)})

if __name__ == '__main__':
    unittest.main()
