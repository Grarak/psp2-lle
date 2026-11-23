#!/usr/bin/env python3
"""Paused-machine checks for PSP2 PHY/SPI behavior and read-only diagnostic clocks.

Uses the built QEMU and BIOS (BIOS env override). No disk is attached and no
firmware instructions execute. Run: python3 tools/test_boot_devices.py
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
# NSKBL is only loaded, never run: the machine stays paused.
BIOS = os.environ.get('BIOS') or os.path.join(os.environ.get('FW_ROOT', '/nonexistent'),
                                              'SLB2_dec/nsbl.bin')


@unittest.skipUnless(os.path.isfile(BIOS), 'set FW_ROOT to a decrypted firmware tree')
class BootDevices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='psp2-device-test-')
        cls.addClassCleanup(cls.tmp.cleanup)
        work = Path(cls.tmp.name)
        cls.log = (work / 'qemu.log').open('w+')
        cls.addClassCleanup(cls.log.close)
        cls.proc = subprocess.Popen([
            str(ROOT / 'qemu/build/qemu-system-arm'), '-M', 'psp2', '-smp', '4',
            '-bios', os.environ.get('BIOS', str(Path.home() / 'psvita-devkit-3.65/SLB2_dec/nsbl.bin')),
            '-S', '-display', 'none', '-serial', 'null', '-accel', 'tcg,thread=single',
            '-icount', 'shift=0,sleep=off', '-d', 'guest_errors',
            '-qmp', f'unix:{work}/qmp,server=on,wait=off',
            '-qtest', f'unix:{work}/qtest,server=on,wait=off',
        ], cwd=ROOT, stdout=cls.log, stderr=cls.log)
        cls.addClassCleanup(cls.shutdown)
        for name in ('qmp', 'qtest'):
            deadline = time.monotonic() + 15
            while not (work / name).exists():
                if cls.proc.poll() is not None or time.monotonic() >= deadline:
                    cls.log.seek(0)
                    raise RuntimeError(cls.log.read())
                time.sleep(.05)
            sock = socket.socket(socket.AF_UNIX)
            sock.settimeout(10)
            sock.connect(str(work / name))
            cls.addClassCleanup(sock.close)
            stream = sock.makefile('rwb', buffering=0)
            cls.addClassCleanup(stream.close)
            setattr(cls, name + '_stream', stream)
        cls.qmp_stream.readline()
        cls.qmp('qmp_capabilities')
        children = cls.qmp('qom-list', {'path': '/machine/unattached'})['return']
        mpcore = next(child['name'] for child in children if child['type'] == 'child<a9mpcore_priv>')
        cls.irqs = {}
        cls.qtest(f'irq_intercept_in /machine/unattached/{mpcore}')

    @classmethod
    def shutdown(cls):
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait()

    @classmethod
    def qmp(cls, name, arguments=None):
        cls.qmp_stream.write((json.dumps({'execute': name, 'arguments': arguments or {}}) + '\n').encode())
        while True:
            line = cls.qmp_stream.readline()
            if not line:
                raise RuntimeError('QMP disconnected')
            reply = json.loads(line)
            if 'return' in reply or 'error' in reply:
                return reply

    @classmethod
    def qtest(cls, command):
        cls.qtest_stream.write((command + '\n').encode())
        while True:
            line = cls.qtest_stream.readline().decode().strip()
            if not line:
                raise RuntimeError('qtest disconnected')
            if line.startswith('IRQ '):
                _, action, number = line.split()
                cls.irqs[int(number)] = action == 'raise'
                continue
            if not line.startswith('OK'):
                raise RuntimeError(line)
            return line[2:].strip()

    def read(self, addr):
        return int(self.qtest(f'readl {addr:#x}'), 0)

    def write(self, addr, value):
        self.qtest(f'writel {addr:#x} {value:#x}')

    def setUp(self):
        self.assertIn('return', self.qmp('system_reset'))
        self.assertEqual(self.read(0xe3110f30), 0)
        self.assertEqual(self.read(0xe3110f34), 0)

    def initialize(self, port, mode):
        # usbserv/lowio sequence: reset and gate both controllers, select one,
        # enable its clocks, and only then release its reset.
        self.write(0xe3101090 + port * 4, 0xb)
        self.write(0xe3102090 + port * 4, 0)
        self.write(0xe3100084 + port * 4, mode)
        mask = 9 if mode == 0 else 10
        self.write(0xe3102090 + port * 4, mask)
        self.assertEqual(self.read(0xe3110f30) & (1 << port), 0)
        self.write(0xe3101090 + port * 4, 0xb & ~mask)

    def test_firmware_sequences_and_dedicated_interrupts(self):
        for mode in (0, 1):
            for port, irq in enumerate((0xbe, 0xa4, 0xaa)):
                with self.subTest(mode=mode, port=port):
                    self.qmp('system_reset')
                    self.initialize(port, mode)
                    self.assertEqual(self.read(0xe3110f30), 1 << port)
                    self.assertEqual(self.read(0xe3110f34), 1 << port)
                    self.assertTrue(self.irqs[irq - 32])
                    self.write(0xe3110f34, 1 << port)
                    self.assertEqual(self.read(0xe3110f34), 0)
                    self.assertEqual(self.read(0xe3110f30), 1 << port)
                    self.assertFalse(self.irqs[irq - 32])
                    # Unrelated writes must not reassert an acknowledged edge.
                    self.write(0xe3102090 + port * 4, 9 if mode == 0 else 10)
                    self.assertEqual(self.read(0xe3110f34), 0)

    def test_ready_revocation_and_mode_selection(self):
        self.initialize(1, 1)
        self.write(0xe3110f34, 2)
        self.write(0xe3102094, 2)  # missing the shared PHY clock
        self.assertEqual(self.read(0xe3110f30), 0)
        self.write(0xe3102094, 10)
        self.assertEqual(self.read(0xe3110f30), 2)
        self.write(0xe3101094, 0xb)  # reset asserted
        self.assertEqual(self.read(0xe3110f30), 0)
        self.write(0xe3101094, 1)
        self.assertEqual(self.read(0xe3110f30), 2)
        self.write(0xe310017c, 8)  # firmware's port-1 power-down field
        self.assertEqual(self.read(0xe3110f30), 0)
        self.write(0xe310017c, 0)
        self.assertEqual(self.read(0xe3110f30), 2)
        self.write(0xe3100088, 0)  # host selected, but device clocks/reset remain
        self.assertEqual(self.read(0xe3110f30), 0)
        self.write(0xe3110f30, 7)  # status is read-only
        self.assertEqual(self.read(0xe3110f30), 0)

    def test_port_isolation_reset_and_disconnected_inputs(self):
        self.initialize(1, 1)
        self.initialize(2, 1)
        self.assertEqual(self.read(0xe3110f30), 6)
        self.assertEqual(self.read(0xe3110f34), 6)
        self.write(0xe3110f34, 2)
        self.assertEqual(self.read(0xe3110f34), 4)
        self.write(0xe310017c, 8)
        self.assertEqual(self.read(0xe3110f30), 4)
        self.assertEqual(self.read(0xe3110f50), 0)  # no VBUS/cable fabricated
        self.assertEqual(self.read(0xe3110f40), 0)  # no memory card fabricated
        self.qmp('system_reset')
        self.assertEqual(self.read(0xe3110f30), 0)
        self.assertEqual(self.read(0xe3110f34), 0)
        self.assertFalse(self.irqs[0xaa - 32])

    def test_spi_preload_start_ack_stop_and_fifo_lifetime(self):
        spi = 0xe0a10000
        # MotionDev's path queues TX while stopped, then waits for start ack.
        for word in range(59):
            self.write(spi + 4, word)
        self.assertEqual(self.read(spi + 0x2c), 59)
        self.assertEqual(self.read(spi + 0x28), 0)
        self.write(spi + 0x10, 1)
        self.assertEqual(self.read(spi + 0x10) & 1, 1)
        self.assertEqual(self.read(spi + 0x2c), 0)
        self.assertEqual(self.read(spi + 0x28), 59)
        # Stop and restart must not erase already received frames.
        self.write(spi + 0x10, 0)
        self.assertEqual(self.read(spi + 0x10) & 1, 0)
        self.write(spi + 0x10, 1)
        self.assertEqual(self.read(spi + 0x28), 59)
        for _ in range(59):
            self.assertEqual(self.read(spi), 0)  # no fabricated sensor reply
        self.assertEqual(self.read(spi + 0x28), 0)
        # OLED's path starts before transmitting, so each write shifts now.
        oled = 0xe0a20000
        self.write(oled + 0x10, 1)
        self.write(oled + 4, 0x10a)
        self.assertEqual(self.read(oled + 0x2c), 0)
        self.assertEqual(self.read(oled + 0x28), 1)
        self.qmp('system_reset')
        for base in (spi, oled):
            self.assertEqual(self.read(base + 0x10), 0)
            self.assertEqual(self.read(base + 0x28), 0)
            self.assertEqual(self.read(base + 0x2c), 0)

    def test_diagnostic_clocks_are_read_only_and_pause_with_guest(self):
        arguments = {'path': '/machine', 'property': 'virtual-time-ns'}
        before = self.qmp('qom-get', arguments)['return']
        time.sleep(.05)
        after = self.qmp('qom-get', arguments)['return']
        self.assertEqual(before, after)
        self.assertIn('error', self.qmp('qom-set', {**arguments, 'value': 123}))
        reply = self.qmp('qom-get', {'path': '/machine', 'property': 'next-virtual-event-delay-ns'})
        counter = {'path': '/machine', 'property': 'arm-instruction-count'}
        self.assertEqual(self.qmp('qom-get', counter)['return'], 0)
        self.assertIn('error', self.qmp('qom-set', {**counter, 'value': 123}))
        self.assertIsInstance(reply['return'], int)
        self.assertGreaterEqual(reply['return'], -1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
