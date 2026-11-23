#!/usr/bin/env python3
"""Register-level PSP2 IFTU2, I2S and SPDIF tests; no Vita API substitution."""
import struct
import os
import tempfile
from pathlib import Path
import unittest

from test_boot_devices import BootDevices as _BootDevices


class MediaDevices(_BootDevices):
    @classmethod
    def setUpClass(cls):
        cls.media_tmp = tempfile.TemporaryDirectory(prefix='psp2-media-test-')
        cls.addClassCleanup(cls.media_tmp.cleanup)
        cls.media = Path(cls.media_tmp.name)
        cls.input_pcm = bytes.fromhex('12345678') * 1024
        (cls.media / 'input.pcm').write_bytes(cls.input_pcm)
        cls.camera_frame = (bytes([16, 235, 81, 145]) * 4 +
                            bytes([128, 90]) * 4 + bytes([128, 240]) * 4)
        (cls.media / 'camera.p2cf').write_bytes(
            struct.pack('<4sIII', b'P2CF', 4, 4, len(cls.camera_frame)) + cls.camera_frame)
        os.mkfifo(cls.media / 'back-camera.p2cf')
        cls.machine_props = (f',camera-front={cls.media / "camera.p2cf"}'
                             f',camera-back={cls.media / "back-camera.p2cf"}')
        cls.extra_qemu_args = [
            '-audiodev', f'wav,id=media,out.frequency=48000,path={cls.media}/output.wav',
            '-global', 'psp2-audio.audiodev=media',
            '-global', f'psp2-audio.input-file={cls.media}/input.pcm',
        ]
        super().setUpClass()
        cls.addClassCleanup(cls.stop_media)

    @classmethod
    def stop_media(cls):
        if cls.proc.poll() is None:
            cls.qmp('quit')
            cls.proc.wait(timeout=10)

    def memory_read(self, address, size):
        return bytes.fromhex(self.qtest(f'read {address:#x} {size}')[2:])

    def memory_write(self, address, data):
        self.qtest(f'write {address:#x} {len(data)} 0x{data.hex()}')

    def setup_front_capture(self):
        cif = 0xe3030000
        self.write(0xe3060000, 1)
        for offset, value in {0x0c: 0x301101, 0x24: 0xff0000,
                              0x34: 4, 0x3c: 4, 0x50: 4, 0x5c: 2}.items():
            self.write(cif + offset, value)
        for luma, chroma, last in [(0x4c, 0x54, 0x58), (0x78, 0x7c, 0x80),
                                   (0x84, 0x88, 0x8c)]:
            self.write(cif + luma, 0x40002000)
            self.write(cif + chroma, 0x40002100)
            self.write(cif + last, 0x40002200)
        self.write(cif + 4, 1)

    def stream_front_sensor(self):
        i2c = 0xe0510000
        self.write(i2c + 0x10, 0x3a)
        for value in [1, 0, 1]:
            self.write(i2c, value)
        self.write(i2c + 0x14, 0x302)

    def test_media_camera_clock_gate(self):
        self.qmp('system_reset')
        cif = 0xe3030000
        gate = 0xe3102074
        self.stream_front_sensor()
        self.setup_front_capture()
        self.memory_write(0x40002000, b'\x5a' * 16)
        for address, value in [(gate, 0), (gate - 4, 1), (gate, 2)]:
            self.write(address, value)
            self.advance_display(34000000)
            self.assertEqual(self.read(cif + 0xb4), 0)
            self.assertEqual(self.read(cif + 0xbc), 0)
            self.assertFalse(self.irqs.get(168 - 32, False))
            self.assertEqual(self.memory_read(0x40002000, 16), b'\x5a' * 16)
        self.write(gate, 1)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.assertTrue(self.irqs[168 - 32])
        self.write(gate, 0)
        self.advance_display(100000000)
        self.assertEqual(self.read(cif + 0xbc), 1 << 24)
        self.assertTrue(self.irqs[168 - 32])
        self.write(cif + 0xbc, 1 << 24)
        self.memory_write(0x40002000, b'\x5a' * 16)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.assertFalse(self.irqs[168 - 32])
        self.assertEqual(self.memory_read(0x40002000, 16), b'\x5a' * 16)
        self.write(gate, 1)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 2)
        self.assertEqual(self.memory_read(0x40002000, 16), self.camera_frame[:16])
        self.qmp('system_reset')
        self.assertEqual(self.read(gate), 0)
        self.assertEqual(self.read(gate - 4), 0)

    def test_media_camera_domain_reset(self):
        self.qmp('system_reset')
        cif = 0xe3030000
        reset = 0xe3101074
        self.stream_front_sensor()
        self.write(0xe3102074, 1)
        self.setup_front_capture()
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.assertTrue(self.irqs[168 - 32])
        self.write(reset - 4, 1)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.write(reset, 1)
        self.assertEqual(self.read(cif + 8), 0)
        self.assertEqual(self.read(cif + 0xbc), 0)
        self.assertEqual(self.read(cif + 0x34), 0)
        self.assertEqual(self.read(0xe3060000), 0)
        self.assertFalse(self.irqs[168 - 32])
        self.setup_front_capture()
        self.assertEqual(self.read(cif + 8), 0)
        self.memory_write(0x40002000, b'\x5a' * 16)
        self.advance_display(100000000)
        self.assertEqual(self.memory_read(0x40002000, 16), b'\x5a' * 16)
        self.write(reset, 0)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 0)
        self.setup_front_capture()
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.assertEqual(self.memory_read(0x40002000, 16), self.camera_frame[:16])
        self.qmp('system_reset')
        self.assertEqual(self.read(reset), 0)
        self.assertEqual(self.read(reset - 4), 0)

    def test_media_camera_gate_reset_snapshot(self):
        self.qmp('system_reset')
        self.assertEqual(self.qmp('blockdev-snapshot-sync', {
            'device': 'sd2', 'snapshot-file': str(self.media / 'card-snapshot.qcow2'),
            'format': 'qcow2'}), {'return': {}})
        cif = 0xe3030000
        self.stream_front_sensor()
        self.write(0xe3102074, 1)
        self.setup_front_capture()
        self.advance_display(34000000)
        self.write(0xe3102074, 0)
        self.assertEqual(self.qmp('human-monitor-command', {
            'command-line': 'savevm camera-gated'})['return'], '')
        self.write(0xe3101074, 1)
        self.assertFalse(self.irqs[168 - 32])
        self.assertEqual(self.qmp('human-monitor-command', {
            'command-line': 'loadvm camera-gated'})['return'], '')
        self.assertEqual(self.read(0xe3102074), 0)
        self.assertEqual(self.read(cif + 0xbc), 1 << 24)
        self.assertTrue(self.irqs[168 - 32])
        self.write(cif + 0xbc, 1 << 24)
        self.memory_write(0x40002000, b'\x5a' * 16)
        self.advance_display(34000000)
        self.assertEqual(self.memory_read(0x40002000, 16), b'\x5a' * 16)
        self.write(0xe3102074, 1)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 2)
        self.write(0xe3101074, 1)
        self.assertEqual(self.qmp('human-monitor-command', {
            'command-line': 'savevm camera-reset'})['return'], '')
        self.write(0xe3101074, 0)
        self.setup_front_capture()
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.assertEqual(self.qmp('human-monitor-command', {
            'command-line': 'loadvm camera-reset'})['return'], '')
        self.assertEqual(self.read(0xe3101074), 1)
        self.assertEqual(self.read(cif + 8), 0)
        self.assertFalse(self.irqs[168 - 32])
        self.memory_write(0x40002000, b'\x5a' * 16)
        self.advance_display(34000000)
        self.assertEqual(self.memory_read(0x40002000, 16), b'\x5a' * 16)
        self.qmp('system_reset')

    def test_media_camera_sensor_csi_cif(self):
        self.qmp('system_reset')
        i2c = 0xe0510000
        cif = 0xe3030000
        self.write(i2c + 0x10, 0x3a)
        for value in [1, 0, 1]:
            self.write(i2c, value)
        self.write(i2c + 0x14, 0x302)
        self.write(0xe3102074, 1)
        self.write(0xe3060000, 1)
        for offset, value in {
            0x0c: 0x301101, 0x24: 0xff0000,
            0x34: 4, 0x3c: 4, 0x50: 4, 0x5c: 2,
            0x4c: 0x40002000, 0x54: 0x40002100, 0x58: 0x40002200,
        }.items():
            self.write(cif + offset, value)
        self.write(cif + 4, 1)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xb4), 1)
        self.assertEqual(self.read(cif + 0xbc), 1 << 24)
        self.assertEqual(self.memory_read(0x40002000, 16), self.camera_frame[:16])
        self.assertEqual(self.memory_read(0x40002100, 8), self.camera_frame[16:24])
        self.assertEqual(self.memory_read(0x40002200, 8), self.camera_frame[24:])
        self.write(cif + 0xbc, 1 << 24)
        self.assertEqual(self.read(cif + 0xbc), 0)
        self.write(cif, 1)
        self.write(cif + 0x24, 0xff0001)
        self.write(cif + 0x50, 8)
        self.write(cif + 4, 1)
        self.advance_display(34000000)
        self.assertEqual(self.memory_read(0x40002000, 32),
                         bytes([16, 128, 235, 128, 81, 90, 145, 240]) * 4)
        self.write(cif, 1)
        self.write(cif + 0x0c, 0x301103)
        self.write(cif + 0x24, 0xff0000)
        self.write(cif + 0x50, 4)
        self.write(cif + 4, 1)
        self.advance_display(34000000)
        self.assertEqual(self.memory_read(0x40002000, 16), self.camera_frame[:16])
        self.write(cif, 1)
        self.write(cif + 0xbc, 1 << 24)
        self.write(cif + 0x4c, 0xe3020000)
        self.write(cif + 4, 1)
        self.advance_display(34000000)
        self.assertEqual(self.read(cif + 0xbc), 0)
        self.qmp('system_reset')

    def test_media_iftu2_dma_and_irq(self):
        self.qmp('system_reset')
        base = 0xe5040000
        source = 0x40000000
        destination = 0x40001000
        pixels = bytes([16, 235, 81, 145]) * 4
        self.memory_write(source, pixels)
        self.memory_write(source + 256, bytes([128, 90]) * 4)
        self.memory_write(source + 512, bytes([128, 240]) * 4)
        self.memory_write(destination, b'\x5a' * 64)
        matrix = [0x254, 0, 0x331, 0x254, 0xf38, 0xe60, 0x254, 0x408, 0]
        for offset, value in {
            0x58: 0x108, 0x8c: 255, 0x104: 64, 0x108: 514,
            0x200: source, 0x204: source + 256, 0x208: source + 512,
            0x240: 0x200000, 0x244: 4, 0x248: 4,
            0x280: destination, 0x2a0: 0x10, 0x2a4: 4, 0x2a8: 4,
            0x2c0: 0x10000, 0x2c4: 0x10000,
        }.items():
            self.write(base + offset, value)
        for coefficient, value in enumerate(matrix):
            self.write(base + 0x10c + coefficient * 4, value)
        self.write(base, 1)
        self.assertEqual(self.read(base + 0x40), 0)
        self.write(base + 0x280, destination + 128)
        self.advance_display(100000)
        self.assertEqual(self.read(base + 0x40), 0x108)
        converted = self.memory_read(destination, 64)
        self.assertEqual(converted[:8], bytes([0, 0, 0, 255, 254, 255, 253, 255]))
        self.assertEqual(converted[8:12], bytes([253, 0, 0, 255]))
        self.assertEqual(converted[12:16], bytes([255, 74, 72, 255]))
        self.write(base + 0x40, 0x108)
        self.assertEqual(self.read(base + 0x40), 0)
        self.write(base + 0x200, 0xe5040000)
        self.write(base, 1)
        self.advance_display(100000)
        self.assertEqual(self.read(base + 0x40), 0)
        self.assertEqual(self.memory_read(destination, 64), converted)
        self.qmp('system_reset')
        self.assertEqual(self.read(base + 0x58), 0)

    def test_media_camera_stream(self):
        self.qmp('system_reset')
        i2c = 0xe0500000
        cif = 0xe3020000
        self.write(i2c + 0x10, 0x3a)
        for value in [1, 0, 1]:
            self.write(i2c, value)
        self.write(i2c + 0x14, 0x302)
        self.write(0xe3102070, 1)
        self.write(0xe3050000, 1)
        for offset, value in {0x0c: 0x301101, 0x24: 0xff0000,
                              0x34: 4, 0x3c: 4, 0x50: 4, 0x5c: 2}.items():
            self.write(cif + offset, value)
        for luma, chroma, last in [(0x4c, 0x54, 0x58), (0x78, 0x7c, 0x80),
                                    (0x84, 0x88, 0x8c)]:
            self.write(cif + luma, 0x40002000)
            self.write(cif + chroma, 0x40002100)
            self.write(cif + last, 0x40002200)
        self.memory_write(0x40002000, b'\x5a' * 16)
        self.write(cif + 4, 1)
        with (self.media / 'back-camera.p2cf').open('wb', buffering=0) as source:
            packet = struct.pack('<4sIII', b'P2CF', 4, 4, 32) + self.camera_frame
            source.write(packet[:8])
            self.advance_display(34000000)
            self.assertEqual(self.read(cif + 0xbc), 0)
            self.assertEqual(self.memory_read(0x40002000, 16), b'\x5a' * 16)
            source.write(packet[8:])
            self.advance_display(34000000)
            self.assertEqual(self.memory_read(0x40002000, 16), self.camera_frame[:16])
            packet = struct.pack('<4sIII', b'P2CF', 4, 4, 32) + bytes([45]) * 16 + packet[-16:]
            source.write(packet[:20])
            self.advance_display(34000000)
            self.assertEqual(self.memory_read(0x40002000, 16), self.camera_frame[:16])
            source.write(packet[20:])
            self.advance_display(34000000)
            self.assertEqual(self.memory_read(0x40002000, 16), bytes([45]) * 16)
        self.advance_display(34000000)
        self.assertEqual(self.memory_read(0x40002000, 16), bytes([45]) * 16)
        self.qmp('system_reset')

    def test_media_microphone_fifo(self):
        self.qmp('system_reset')
        base = 0xe0430000
        self.assertEqual(self.read(base + 0x100), 0)
        self.write(base + 0x10, 0x2810)
        self.write(base + 4, 1)
        for sample in range(1024):
            self.assertEqual(self.read(base + 0x100 + (sample % 16) * 4), 0x78563412)
        self.assertEqual(self.read(base + 0x100), 0)
        self.write(base + 4, 0x100)
        self.assertEqual(self.read(base + 0x100), 0)
        self.qmp('system_reset')
        self.write(base + 0x10, 0x2810)
        self.write(base + 4, 1)
        self.assertEqual(self.read(base + 0x100), 0x78563412)

    def test_media_playback_not_srcmix_tap(self):
        self.qmp('system_reset')
        output = self.media / 'output.wav'
        silence_start = output.stat().st_size
        for sample in range(1024):
            self.write(0xe04a0100 + (sample % 16) * 4, 0x44442222)
        self.advance_display(30000000)
        self.assertEqual(output.stat().st_size, silence_start)
        self.write(0xe0490010, 0x2810)
        self.write(0xe0490004, 1)
        for sample in range(2048):
            self.write(0xe0490100 + (sample % 16) * 4, 0x44442222)
        self.advance_display(100000000)
        self.assertGreater(output.stat().st_size, silence_start)
        with output.open('rb') as stream:
            stream.seek(44)
            pcm = stream.read()
        self.assertTrue(struct.pack('<I', 0x44442222) * 16 in pcm,
                        'I2S7 samples did not reach the host DAC')
        for sample in range(2048):
            self.write(0xe04d8000 + (sample % 16) * 4, 0x33331111)
        self.advance_display(100000000)
        with output.open('rb') as stream:
            stream.seek(44)
            pcm = stream.read()
        self.assertTrue(struct.pack('<I', 0x33331111) * 16 in pcm,
                        'SPDIF samples did not reach the host sink')
        self.qmp('system_reset')


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(MediaDevices(name) for name in MediaDevices.__dict__
                              if name.startswith('test_media_'))


if __name__ == '__main__':
    unittest.main()
