#!/usr/bin/env python3
"""Paused-machine checks for PSP2 PHY/SPI/SGX behavior and diagnostic clocks.

Uses the built QEMU and BIOS (BIOS env override). No disk is attached and no
firmware instructions execute. The SGX task test runs a synthetic ARM branch
loop to advance virtual time. Run: python3 tools/test_boot_devices.py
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

    def test_sgx_dpm_free_list_load_latches_pointers(self):
        base = 0xe8400000
        self.qmp('system_reset')
        for config, previous, task, status1, status2, event in [
                (0x61c, 0x648, 0x684, 0x700, 0x710, 1),
                (0x604, 0x64c, 0x680, 0x70c, 0x71c, 2)]:
            with self.subTest(task=task):
                self.write(base + config, 0x34561234)
                self.write(base + previous, 0xabcdf00d)
                self.write(base + task, 0)
                self.assertEqual(self.read(base + status1), 0)
                self.assertEqual(self.read(base + 0x118) & event, 0)
                self.write(base + task, 1)
                self.assertEqual(self.read(base + status1), 0x34561234)
                self.assertEqual(self.read(base + status2), 0xabcd)
                self.assertEqual(self.read(base + 0x118) & event, event)
                self.write(base + 0x114, event)
                self.write(base + config, 0x67895678)
                self.assertEqual(self.read(base + status1), 0x34561234)
                self.assertEqual(self.read(base + 0x118) & event, 0)
                self.write(base + task, 1)
                self.assertEqual(self.read(base + status1), 0x67895678)
        self.qmp('system_reset')
        for status in (0x700, 0x710, 0x70c, 0x71c):
            self.assertEqual(self.read(base + status), 0)

    def test_sgx_globcom_reversible_write_isolation(self):
        base = 0xe8400000
        offsets = [
            base + 0x8000 + core * 0x4000 + register
            for register in (0xb44, 0xb7c) for core in range(4)
        ]
        before = [self.read(address) for address in offsets]
        patterns = [0x5a, 0xa5, 0x3c, 0xc3, 0x69, 0x96, 0x55, 0xaa]
        for target, address in enumerate(offsets):
            with self.subTest(target=target):
                expected = before[target] ^ patterns[target]
                self.write(address, expected)
                values = [self.read(candidate) for candidate in offsets]
                self.assertEqual(values[target], expected)
                self.assertEqual(values[:target] + values[target + 1:],
                                 before[:target] + before[target + 1:])
                self.write(address, before[target])
                self.assertEqual([self.read(candidate) for candidate in offsets],
                                 before)
        self.qmp('system_reset')
        self.assertEqual([self.read(address) for address in offsets], [0] * 8)

    def test_sgx_master_clear_completion_and_acknowledgement(self):
        # The microkernel's task at A:0x6c2 requests both clears, then polls
        # MASTER_VDM_PIM_STATUS and MASTER_DPM_DPLIST_EVENT_STATUS bit 0.
        base = 0xe8400000
        self.assertEqual(self.read(base + 0x4360), 0)
        self.assertEqual(self.read(base + 0x436c), 0)
        self.write(base + 0x435c, 0)
        self.write(base + 0x4368, 0)
        self.assertEqual(self.read(base + 0x4360), 0)
        self.assertEqual(self.read(base + 0x436c), 0)
        self.write(base + 0x435c, 1)
        self.assertEqual(self.read(base + 0x4360) & 1, 1)
        self.assertEqual(self.read(base + 0x436c), 0)
        self.write(base + 0x4368, 1)
        self.assertEqual(self.read(base + 0x436c) & 1, 1)
        self.write(base + 0x4370, 2)  # unrelated W1C bit cannot clear CLEAR
        self.assertEqual(self.read(base + 0x436c) & 1, 1)
        self.write(base + 0x4370, 1)
        self.assertEqual(self.read(base + 0x436c) & 1, 0)
        self.write(base + 0x4368, 1)
        self.assertEqual(self.read(base + 0x436c) & 1, 1)
        self.qmp('system_reset')
        self.assertEqual(self.read(base + 0x4360), 0)
        self.assertEqual(self.read(base + 0x436c), 0)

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

    def test_sgx_host_irq_masks_acknowledgement_and_reset(self):
        self.qmp('system_reset')
        base, irq = 0xe8400000, 0x34 - 32
        self.write(base + 0x12c, 0x4000)
        self.assertFalse(self.irqs.get(irq, False))
        self.write(base + 0x130, 0x4000)
        self.assertTrue(self.irqs[irq])
        self.write(base + 0x130, 0)
        self.assertFalse(self.irqs[irq])
        self.assertEqual(self.read(base + 0x12c), 0x4000)
        self.write(base + 0x130, 0x4000)
        self.write(base + 0x412c, 0x2000)
        self.write(base + 0x4130, 0x2000)
        self.write(base + 0x134, 0x4000)
        self.assertTrue(self.irqs[irq])  # master source remains pending
        self.write(base + 0x4134, 0x2000)
        self.assertFalse(self.irqs[irq])
        self.write(base + 0x110, 1)
        self.write(base + 0x684, 1)  # free-list load raises STATUS2 bit 0
        self.assertTrue(self.irqs[irq])
        self.write(base + 0x114, 2)
        self.assertTrue(self.irqs[irq])  # unrelated acknowledgement
        self.write(base + 0x114, 1)
        self.assertFalse(self.irqs[irq])
        self.write(base + 0x1412c, 0x4000)
        self.write(base + 0x14130, 0x4000)
        self.assertTrue(self.irqs[irq])
        self.qmp('system_reset')
        # Drain IRQ notifications on the qtest channel after the QMP reset.
        self.assertEqual(self.read(base + 0x14130), 0)
        self.assertFalse(self.irqs[irq])

    def test_sgx_invalid_directory_cannot_alias_another_register(self):
        self.qmp('system_reset')
        base = 0xe8400000
        # Before the bounds check, selector 15 read c70 as a directory base.
        # Give that unrelated register a valid mapping so accepting it is observable.
        self.write(0x40000000, 0x40001001)
        self.write(0x40001000, 0x40002001)
        self.write(0x40002000, 0xaf000000)  # otherwise valid PDS HALT
        self.write(base + 0xc70, 0x40000000)
        self.write(base + 0xc78, 15)
        self.write(base + 0x8a68, 0)
        self.write(base + 0x8a6c, 0)
        self.write(base + 0x8ac8, 1)
        self.write(0x51000000, 0xeafffffe)
        clock = {'path': '/machine', 'property': 'virtual-time-ns'}
        start = self.qmp('qom-get', clock)['return']
        self.qmp('cont')
        try:
            deadline = time.monotonic() + 10
            while self.qmp('qom-get', clock)['return'] - start < 200000:
                if time.monotonic() >= deadline:
                    self.fail('synthetic ARM loop did not advance virtual time')
                time.sleep(.01)
        finally:
            self.qmp('stop')
        self.log.flush()
        self.log.seek(0)
        self.assertIn('invalid EDM directory index 15', self.log.read())
        self.assertEqual(self.read(base + 0x12c), 0)
        self.qmp('system_reset')

    def test_sgx_fetch_copy_through_pds_and_mmu(self):
        # A tiny synthetic USSE task, launched by the real PDS scheduler.
        # Map code, PDS and data to separate physical pages.
        base = 0xe8400000
        self.write(0x40000400, 0x40001001)
        for page in range(3):
            self.write(0x40001000 + page * 4, 0x40002001 + page * 0x1000)
        self.write(base + 0xc84, 0x40000000)
        self.write(base + 0xa0c, 0x40000000 >> 6)

        def limm(register, value):
            hi = 0xfc200000 | ((value >> 14) & 0x3f000) | ((value >> 17) & 0x1f0)
            return (hi << 32) | (register << 21) | (value & 0x1fffff)

        program = [limm(3, 0x40002000), limm(1, 0x40002100),
                   0xe8031200a0a0c000, 0xf002120280006f85,
                   0xe8031200a0a0c000, 0xf002120280006f85,
                   limm(0, 0x40002300),
                   0xf022000280000003, 0xf022000280000081,
                   limm(0, 0x40002400), limm(1, 0x40002500),
                   0xe8032000a0600080, 0xf002200280006b03,
                   *[limm(n, value) for n, value in enumerate(
                       [0x10000, 0x6063e000, 0x1df, 0, 0x55000000, 0x21f3bf])],
                   0xfb20000001200082,  # emitpix.freep, END clear
                   limm(6, 0x40002308), limm(7, 0x12345678),
                   0xf022000280018007,  # proves FREEP did not terminate the task
                   0xf804014000000000]  # nop.end
        for n, word in enumerate(program):
            self.write(0x40002000 + n * 8, word & 0xffffffff)
            self.write(0x40002004 + n * 8, word >> 32)
        # One data row, movs DOUTU (base 0, PC 0), halt.
        for n, word in enumerate([0, 0, 0, 0, 0x07000005, 0xaf000000]):
            self.write(0x40003000 + n * 4, word)
        values = [0x0c001008, 0x138, 0x0c00100c, 0xb0]
        for n, value in enumerate(values):
            self.write(0x40004000 + n * 4, value)
            self.write(0x4000427c + n * 4, 0)
        self.write(0x40004100, 0xdeadbeef)
        self.write(0x40004300, 0)
        self.write(0x40004304, 0)
        for n, value in enumerate([0, 0x10000073, 0x111, 0x222, 0x333]):
            self.write(0x40004400 + n * 4, value)
        self.write(0x40004658, 0xdeadbeef)  # scene next-pointer sentinel
        self.write(base + 0x8a68, 0x40001000)
        self.write(base + 0x8a6c, 1)
        self.write(base + 0x8ac8, 1)
        # This build has TCG but no qtest accelerator/clock_step. Replace the
        # in-memory reset instruction with a debug-only branch to itself and
        # run until the SGX timer has fired. The BIOS file remains untouched.
        self.write(0x51000000, 0xeafffffe)
        clock = {'path': '/machine', 'property': 'virtual-time-ns'}
        start = self.qmp('qom-get', clock)['return']
        self.qmp('cont')
        try:
            deadline = time.monotonic() + 10
            while self.qmp('qom-get', clock)['return'] - start < 200000:
                if time.monotonic() >= deadline:
                    self.fail('synthetic ARM loop did not advance virtual time')
                time.sleep(.01)
        finally:
            self.qmp('stop')
        self.assertEqual([self.read(0x4000427c + n * 4) for n in range(4)], values)
        self.assertEqual(self.read(0x40004100), 0xdeadbeef)
        self.assertEqual(self.read(0x40004300), 0x40002010)
        self.assertEqual(self.read(0x40004304), 0x40002110)
        self.assertEqual(self.read(0x40004658), 0xdeadbeef)
        self.assertEqual([self.read(0x4000465c + n * 4) for n in range(3)],
                         [0x111, 0x222, 0x333])
        self.assertEqual(self.read(0x40004308), 0x12345678)
        self.log.flush()
        self.log.seek(0)
        self.assertIn('SGX PBE pending words=00010000/6063e000/000001df/00000000/'
                      '55000000/0021f3bf sideband=4 flags=1', self.log.read())
        self.assertEqual(self.read(base + 0x12c) & 0x3009, 0)
        self.qmp('system_reset')

    def test_sgx_event_timer_dispatches_firmware_and_counts_service(self):
        base = 0xe8400000
        core = base + 0x8000

        # Hardware reset exposes each event service pipe as empty.  Map a
        # one-instruction USSE task and a PDS program that dispatches it.
        for offset in (0xb10, 0xb1c, 0xb90, 0xb9c):
            self.assertEqual(self.read(core + offset), 0x10000)
        self.write(0x40000400, 0x40001001)
        self.write(0x40001000, 0x40002001)
        self.write(0x40001004, 0x40003001)
        self.write(base + 0xc84, 0x40000000)
        self.write(base + 0xa0c, 0x40000000 >> 6)
        self.write(0x40002000, 0x00000000)
        self.write(0x40002004, 0xf8040140)  # nop.end
        for n, word in enumerate((0, 0, 0, 0, 0x07000005, 0xaf000000)):
            self.write(0x40003000 + n * 4, word)
        self.write(core + 0xa68, 0x40001000)
        self.write(core + 0xa6c, 1)
        self.write(core + 0xa58, 0x20000000)

        # 111,000 SGX clocks at the boot frequency of 111 MHz is 1 ms.
        self.write(core + 0xacc, 0x0101b198)
        self.advance_display(3500000)
        service = self.read(core + 0xb10)
        self.assertGreater(service & 0xffff, 0)
        self.assertEqual(service & 0x10000, 0x10000)
        self.assertEqual(self.read(base + 0xb10), service)
        self.assertEqual(self.read(base + 0x12c) & 0x20000000, 0x20000000)

        # Disable is immediate: neither the PDS dispatch counter nor the
        # latched status changes after another two periods.
        self.write(core + 0xacc, 0)
        count = self.read(core + 0xb10)
        self.write(base + 0x134, 0x20000000)
        self.advance_display(2000000)
        self.assertEqual(self.read(core + 0xb10), count)
        self.assertEqual(self.read(base + 0x12c) & 0x20000000, 0)
        self.qmp('system_reset')


if __name__ == '__main__':
    unittest.main(verbosity=2)
