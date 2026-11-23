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
        card = work / 'memory-card.img'
        with card.open('wb') as stream:
            stream.truncate(8 * 1024 * 1024)
        cls.log = (work / 'qemu.log').open('w+')
        cls.addClassCleanup(cls.log.close)
        cls.proc = subprocess.Popen([
            str(ROOT / 'qemu/build/qemu-system-arm'), '-M', 'psp2', '-smp', '4',
            '-bios', os.environ.get('BIOS', str(Path(os.environ.get('FW_ROOT', Path.home() / 'psvita-devkit-3.65')) / 'SLB2_dec/nsbl.bin')),
            '-S', '-display', 'none', '-serial', 'null', '-accel', 'tcg,thread=single',
            '-icount', 'shift=0,sleep=off', '-d', 'guest_errors',
            '-drive', f'if=sd,index=2,format=raw,file={card}',
            '-qmp', f'unix:{work}/qmp,server=on,wait=off',
            '-qtest', f'unix:{work}/qtest,server=on,wait=off',
        ], cwd=ROOT, stdout=cls.log, stderr=cls.log,
           env=dict(os.environ, PSP2_SGX_TRACE="1", PSP2_SGX_REGION_INIT="1"))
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

    def writeb(self, addr, value):
        self.qtest(f'writeb {addr:#x} {value:#x}')

    def test_devkit_hardware_identity(self):
        self.assertEqual(self.read(0x402001a0), 0x01010100)
        self.assertEqual(self.read(0x402001d4), 0x00416000)

    def test_devkit_physical_memory_boundaries_and_aliases(self):
        self.write(0x00000000, 0x11223344)
        self.assertEqual(self.read(0x1f000000), 0x11223344)
        self.write(0x1f000004, 0xa5a55a5a)
        self.assertEqual(self.read(0x00000004), 0xa5a55a5a)
        self.write(0x00008000, 0xdeadbeef)
        self.write(0x1f008000, 0x55667788)
        self.assertEqual(self.read(0x00008000), 0xdeadbeef)
        self.assertEqual(self.read(0x1f008000), 0)

        for first, last, outside in (
            (0x1c000000, 0x1c1ffffc, 0x1c200000),
            (0x1f840000, 0x1f85fffc, 0x1f860000),
        ):
            self.write(first, 0xcafebabe)
            self.write(last, 0x0badf00d)
            self.write(outside, 0x55667788)
            self.assertEqual(self.read(first), 0xcafebabe)
            self.assertEqual(self.read(last), 0x0badf00d)
            self.assertEqual(self.read(outside), 0)

    def test_pervasive_secure_command_completion(self):
        status = 0xe31000c0
        pending = 0
        for offset, bit in ((0x54, 1), (0x58, 2), (0x5c, 3), (0x60, 4)):
            command = 0xe3100000 + offset
            self.write(command, 0)
            self.assertEqual(self.read(status), pending)
            self.write(command, 1)
            pending |= 1 << bit
            self.assertEqual(self.read(command), 0)
            self.assertEqual(self.read(status), pending)
        # Acknowledging one completion must preserve other pending commands.
        self.write(status, 4)
        self.assertEqual(self.read(status), pending & ~4)
        self.write(status, pending)
        self.assertEqual(self.read(status), 0)

    def test_word_timer_absolute_deadline_preserves_counter(self):
        absolute, periodic = 0xe20be000, 0xe20bd000
        for base, control in ((absolute, 0x2f30000d), (periodic, 0x2f30001d)):
            self.write(base + 8, 0)
            self.write(base + 4, 0)
            self.write(base, 1000)
            self.write(base + 0x14, 3)
            self.write(base + 8, control)  # 1 MHz, differing only in reload bit
        self.advance_display(2000000)
        # The secure IRQ handler compares the live counter with its deadline.
        self.assertGreaterEqual(self.read(absolute + 4), 2000)
        self.assertEqual(self.read(absolute + 0x14) & 2, 2)
        self.assertLess(self.read(periodic + 4), 1000)
        self.assertEqual(self.read(periodic + 0x14) & 2, 2)
        self.write(absolute + 0x14, 2)
        self.advance_display(1000000)
        self.assertEqual(self.read(absolute + 0x14) & 2, 0)
        deadline = self.read(absolute + 4) + 1000
        self.write(absolute, deadline)
        self.advance_display(2000000)
        self.assertGreaterEqual(self.read(absolute + 4), deadline)
        self.assertEqual(self.read(absolute + 0x14) & 2, 2)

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

    def test_debug_sdio_consumes_tx_and_isolates_completion(self):
        base = 0xe5800000
        hdr = base + 0xc00
        for i, value in enumerate((0xc20, 4, 2, 0x100)):
            self.write(hdr + i * 4, value)
        self.write(base + 0xc20, 0x12345678)
        self.write(base + 0x108, 0xffffffff)
        self.write(base + 0x118, 0xffffffff)
        self.write(base + 0x100, 2)
        self.assertEqual(self.read(base + 0x108), 0x40000)
        self.assertEqual(self.read(base + 0x118), 0)
        self.assertEqual(self.read(base + 0x10000 + 0x108), 0)
        self.write(base + 0x108, 0x20000)
        self.assertEqual(self.read(base + 0x108), 0x40000)
        self.write(base + 0x108, 0x40000)
        self.assertEqual(self.read(base + 0x108), 0)
        self.write(hdr, 0xffff)
        self.write(base + 0x100, 2)
        self.assertEqual(self.read(base + 0x108), 0)
        for i, value in enumerate((0xc20, 6, 0, 4)):
            self.write(hdr + i * 4, value)
        self.write(base + 0x100, 2)
        self.assertEqual(self.read(base + 0x108), 0x20000)
        self.write(base + 0x108, 0x20000)
        for payload in (0xabcdef01, 0x2345):
            self.write(base + 0xc20, payload)
            self.write(base + 0x100, 4)
            self.assertEqual(self.read(base + 0x108), 0x40000)
            self.write(base + 0x108, 0x40000)
        self.write(base + 0x100, 4)
        self.assertEqual(self.read(base + 0x108), 0)

    def test_lpddr_sub_boot_resume_and_memory_isolation(self):
        base = 0xe5880000
        self.write(base + 0x8000, 0)
        self.write(base + 0x8008, 0)
        self.assertEqual(self.read(base + 0x8020), 0)
        self.write(base + 0x8020, 0x11)
        self.assertEqual(self.read(base + 0x8020), 0)
        self.write(base + 0x8000, 1)
        self.assertNotEqual(self.read(base + 0x8020), 0x11)
        self.write(base + 0x8008, 1)
        self.assertEqual(self.read(base + 0x8020), 0x11)
        self.write(0x60000000, 0x12345678)
        self.write(0x80000000, 0xdeadcafe)
        self.assertEqual(self.read(0x60000000), 0x12345678)
        self.assertEqual(self.read(0x80000000), 0xdeadcafe)
        self.write(base + 0x8000, 5)
        self.write(base + 0x8008, 5)
        self.assertEqual(self.read(base + 0x8020), 0x44)
        self.write(base + 0x8000, 1)
        self.write(base + 0x8008, 1)
        self.assertEqual(self.read(0x80000000), 0xdeadcafe)
        self.write(base + 0x8008, 0xff)
        self.assertNotEqual(self.read(base + 0x8020), 0x11)
        self.write(base + 0x8000, 0)
        self.write(base + 0x8008, 0)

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
        self.assertEqual(self.read(0xe3110f40), 1)  # explicit MSIF card backing
        self.qmp('system_reset')
        self.assertEqual(self.read(0xe3110f30), 0)
        self.assertEqual(self.read(0xe3110f34), 0)
        self.assertFalse(self.irqs[0xaa - 32])

    def test_msif_card_completion_contract(self):
        msif = 0xe0900000
        self.write(0xe31020b0, 1)  # ScePervasiveMsifClkGateEnableForDriver
        self.write(0xe31010b0, 0)  # ScePervasiveMsifResetDisableForDriver
        # The card-presence pin and idle status come from the attached MSIF
        # device. SceMsif's handler ORs this status into its event flag.
        self.assertEqual(self.read(0xe3110f40), 1)
        self.assertEqual(self.read(msif + 0x38), 0x5000)
        # A microcode command starts with bit 0 at +0x00. At completion the controller
        # clears it, sets bit 2 there, leaves bit 6 of +0x08 over a zero exit code, which
        # is what SceMsif's 0x810008cc wants, and raises SMSHC (INTID 61) as a level.
        self.write(msif, 0xe1)
        self.assertEqual(self.read(msif) & 5, 4)
        self.assertEqual(self.read(msif + 0x08), 0x40)
        self.assertEqual(self.read(msif + 0x38), 0x5000)
        self.assertTrue(self.irqs[61 - 32])
        # The handler acknowledges with bit 3, which takes bit 2 and the line down.
        self.write(msif, 0xe8)
        self.assertEqual(self.read(msif) & 0xc, 0)
        self.assertFalse(self.irqs[61 - 32])

    def test_msif_devnull_dma_source_is_zero_and_stateless(self):
        # SceMsif uses 0x1d000000 as the DMA source for its card-format
        # zero-fill helper. Lowio gates this 4 KiB aperture separately from
        # the MSIF controller clock.
        devnull = 0x1d000000
        self.write(0xe3102178, 0x10)
        for offset in (0, 0x40, 0xffc):
            self.assertEqual(self.read(devnull + offset), 0)
            self.write(devnull + offset, 0xa5a55a5a)
            self.assertEqual(self.read(devnull + offset), 0)

    def test_msif_firmware_writable_probe(self):
        msif = 0xe0900000
        self.write(0xe31020b0, 1)
        self.write(0xe31010b0, 0)
        program = [
            0xa282, 0xe000, 0x4700, 0x0000, 0x4400, 0x03e8, 0x0204,
            0x24a1, 0x7001, 0x8ab4, 0x8000, 0x7fff, 0xa085,
            0x8460, 0x0000, 0xa094, 0xa2f6, 0x24a1, 0x7001,
            0x8ab4, 0x4000, 0xbfff, 0xa085, 0x4600, 0x0100,
            0x62a9, 0x0000, 0x8a00, 0x0100, 0xfeff, 0xa185,
            0x4600, 0x0000, 0x62a9, 0xa2f8, 0x0005,
        ]
        self.write(msif + 0x02, 0)
        for instruction in program:
            self.qtest(f'writew {msif + 0x20:#x} {instruction:#x}')
        self.write(msif + 0x02, 0)
        self.write(msif, 0x61)
        self.assertEqual(self.read(msif + 0x08), 0x40)
        self.assertEqual(self.read(msif + 0x28) & 0xff, 1)
        self.qtest(f'writew {msif + 0x30:#x} 0xc020')
        for offset in range(0, 32, 4):
            self.write(msif + 0x34, 0)
        self.write(msif + 0x28, 0)
        self.write(msif + 0x02, 0)
        self.write(msif, 0x61)
        self.assertEqual(self.read(msif + 0x28) & 0xff, 0)
        self.qmp('system_reset')

    def test_msif_sector_dma_round_trip(self):
        msif, guest, sector = 0xe0900000, 0x40004000, 0x20
        self.write(0xe31020b0, 1)
        self.write(0xe31010b0, 0)

        def command(opcode):
            self.write(msif + 0x02, 0)  # reset command FIFO cursor
            for byte in (opcode, 0, 1, 0, 0, 0, sector):
                self.writeb(msif + 0x24, byte)
            self.write(msif + 0x90, guest)  # SceMsifIoReq.addr, port 1
            self.write(msif + 0x94, 0)
            self.write(msif + 0x98, 0x80070080)
            self.write(msif, 0xe1)
            self.assertEqual(self.read(msif + 0x08), 0x40)  # ended, exit code 0
            self.write(msif, 0xe8)

        # Read and write block commands reach a card backing file through the
        # physical descriptor port, never through host-only test plumbing.
        for index in range(0, 0x200, 4):
            self.write(guest + index, 0xa5000000 | index)
        command(0x21)  # WRITE_DATA
        for index in range(0, 0x200, 4):
            self.write(guest + index, 0)
        command(0x20)  # READ_DATA
        for index in range(0, 0x200, 4):
            self.assertEqual(self.read(guest + index), 0xa5000000 | index)

    def test_msif_firmware_program_dma_chain(self):
        msif, first, second, request = 0xe0900000, 0x40004000, 0x40006000, 0x40008000
        program = [
            0xa282, 0x0301, 0x2721, 0x9807, 0x030b, 0x89b8,
            0xffbe, 0xffbe, 0xa194, 0x8900, 0xff5f, 0xff5f,
            0xa0a5, 0x27a4, 0xda00, 0x030b, 0x8460, 0x0000,
            0xa1f3, 0x89b8, 0xffbe, 0xffbe, 0xa186, 0x8900,
            0xff5f, 0xff5f, 0xa097, 0x0000, 0x8900, 0x0040,
            0xffbe, 0xa184, 0x4700, 0x0003, 0xa2df, 0x8900,
            0x0041, 0xffbe, 0xa184, 0x4700, 0x000a, 0xa2d8,
            0x8900, 0x0000, 0xfffe, 0xa084, 0x4700, 0x0001,
            0xa2d1, 0x4700, 0x0004, 0xa2ce,
        ]
        self.write(0xe31020b0, 1)
        self.write(0xe31010b0, 0)
        for address, value in ((first, 0x11223344), (second, 0x55667788)):
            for offset in range(0, 256, 4):
                self.write(address + offset, value)
        self.write(request, second)
        self.write(request + 4, 0)
        self.write(request + 8, 0x80070040)
        self.write(msif + 0x02, 0)
        for instruction in program:
            self.qtest(f'writew {msif + 0x20:#x} {instruction:#x}')
        for byte in (0x21, 0, 1, 0, 0, 0, 0x30):
            self.writeb(msif + 0x24, byte)
        self.write(msif + 0x90, first)
        self.write(msif + 0x94, request)
        self.write(msif + 0x98, 0xc0070040)
        self.write(msif + 0x10, 1)
        self.write(msif + 0x02, 0)
        self.write(msif, 0x91)
        self.assertEqual(self.read(msif + 0x08), 0x40)
        self.assertEqual(self.read(msif + 0x10) & 0xffff, 0)
        card = Path(self.tmp.name) / 'memory-card.img'
        with card.open('rb') as stream:
            stream.seek(0x30 * 512)
            self.assertEqual(stream.read(512), bytes.fromhex('44332211') * 64 +
                             bytes.fromhex('88776655') * 64)
        self.qmp('system_reset')

    def test_toshiba_udc2_endpoint_commands_and_pervasive_reset(self):
        for base in (0xe40c0000, 0xe40d0000):
            self.assertEqual(self.read(base + 0x200), 0x1000)
            self.assertEqual(self.read(base + 0x230), 0x40)
            self.assertEqual(self.read(base + 0x244) & 0xe00, 0xe00)

        base = 0xe40d0000
        self.initialize(2, 1)
        self.write(base + 0x240, 512)
        self.write(base + 0x244, 0x88)  # IN, bulk
        self.write(base + 0x20c, 0x13)  # EP1 Reset
        self.assertEqual(self.read(base + 0x244), 0x88)
        self.write(base + 0x20c, 0x14)  # EP1 Stall
        self.assertEqual(self.read(base + 0x244) & 0xe00, 0x600)
        self.write(base + 0x20c, 0x17)  # EP1 Disable
        self.assertEqual(self.read(base + 0x244) & 0x100, 0x100)
        self.write(base + 0x20c, 0x18)  # EP1 Enable
        self.assertEqual(self.read(base + 0x244) & 0x100, 0)

        # UDC2 FIFO registers are 16-bit even when reached with an AHB word
        # access. EOP publishes a short packet and FIFO_Clear removes it.
        self.write(base + 0x24c, 0x44332211)
        self.assertEqual(self.read(base + 0x248), 2)
        self.write(base + 0x20c, 0x1c)
        self.assertEqual(self.read(base + 0x240) & 0x1000, 0x1000)
        self.write(base + 0x20c, 0x1d)
        self.assertEqual(self.read(base + 0x248), 0)
        self.assertEqual(self.read(base + 0x240) & 0x9000, 0)

        # udcd submits endpoint N through the Kermit DMA window at
        # 0x400 + N*0x100.  A valid descriptor makes the channel busy until a
        # host transaction or the driver's synchronous cancel sequence.
        self.write(base + 0x518, 0x51001000)
        self.write(base + 0x508, 1)
        self.assertEqual(self.read(base + 0x504) & 1, 1)
        self.write(base + 0x508, 2)
        self.assertEqual(self.read(base + 0x504) & 1, 0)
        self.assertEqual(self.read(base + 0x508), 2)

        # Reasserting Kermit's device-controller reset restores UDC2 state.
        self.write(0xe3101098, 0xb)
        self.assertEqual(self.read(base + 0x240), 0)
        self.assertEqual(self.read(base + 0x244) & 0xe00, 0xe00)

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

    def advance_display(self, nanoseconds=18000000):
        self.write(0x51000000, 0xeafffffe)
        clock = {'path': '/machine', 'property': 'virtual-time-ns'}
        start = self.qmp('qom-get', clock)['return']
        self.qmp('cont')
        try:
            deadline = time.monotonic() + 20
            while self.qmp('qom-get', clock)['return'] - start < nanoseconds:
                if time.monotonic() >= deadline:
                    self.fail('display virtual clock failed to advance')
                time.sleep(.01)
        finally:
            self.qmp('stop')

    def test_oled_ddb_is_command_dependent(self):
        spi = 0xe0a20000
        for command in (0xa1, 0x29):
            while self.read(spi + 0x28):
                self.read(spi)
            self.write(spi + 0x10, 0)
            self.write(spi + 0x10, 1)
            self.write(spi + 4, int(f'{command:08b}'[::-1], 2) << 1)
            for _ in range(4):
                self.write(spi + 4, 0)
            bits = sum(self.read(spi) << (16 * n) for n in range(5))
            expected = (0x1fe << (18 + 4 * 9)) if command == 0xa1 else 0
            self.assertEqual(bits, expected)

    def test_iftu_headless_scanout_and_oled(self):
        # Distinct RGB bars and nonzero row padding detect channel/stride errors.
        row = b''.join(bytes(color) * 320 for color in
                       [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)])
        for y in range(544):
            self.qtest(f'write {0x40000000 + y * 3904:#x} {len(row)} 0x{row.hex()}')
        base = 0xe5020200
        for off, value in {0: 0x40000000, 0x40: 0x10, 0x44: 960,
                           0x48: 544, 0x54: 64, 0xa0: 0x2000,
                           0xa4: 960, 0xa8: 544,
                           0xc0: 0x10000, 0xc4: 0x10000}.items():
            self.write(base + off, value)
        self.write(0xe5022000, 1)
        self.write(0xe5050000, 1)
        self.oled_command(0x11)
        self.oled_command(0x29)
        self.assertIsNone(self.display_frame('panel-waking').getbbox())
        self.advance_display(260000000)
        im = self.display_frame('synthetic-rgb-bars')
        self.assertEqual(im.size, (960, 544))
        for x, color in [(0, (255, 0, 0)), (400, (0, 255, 0)), (959, (0, 0, 255))]:
            self.assertEqual(im.getpixel((x, 543)), color)
        # Flip with interrupts masked: hardware selection must still advance.
        self.write(0xe502034c, 1)
        self.write(0xe5022010, 1)
        self.advance_display()
        self.assertEqual(self.read(0xe5020004), 3)
        self.assertIsNone(self.display_frame('blank-bank').getbbox())
        self.write(0xe5022010, 0)
        self.advance_display()
        self.oled_command(0x28)
        self.assertIsNone(self.display_frame('panel-off').getbbox())
        self.oled_command(0x29)
        self.assertEqual(self.display_frame('panel-on').getpixel((0, 0)), (255, 0, 0))
        self.oled_command(0x10)
        self.assertIsNone(self.display_frame('panel-sleep').getbbox())
        self.oled_command(0x11)
        self.advance_display(260000000)
        self.assertEqual(self.display_frame('panel-awake').getpixel((0, 0)), (255, 0, 0))
        # Never turn an invalid framebuffer address into peripheral reads.
        self.write(base, 0xe0000000)
        self.assertIsNone(self.display_frame('invalid-address').getbbox())
        self.qmp('system_reset')
        self.assertIsNone(self.display_frame('reset').getbbox())

    def test_ta_state_export_uses_ta_directory_and_does_not_complete_draw(self):
        sgx = 0xe8400000
        # TA directory 1 maps GPU VA 0..0x3fff; EDM directory 0 is invalid.
        self.write(0x40000000, 0x40001001)
        for page in range(4):
            self.write(0x40001000 + page * 4, 0x40002001 + page * 0x1000)
        self.write(sgx + 0xc78, 0x10)
        self.write(sgx + 0xc38, 0x40000000)
        self.write(sgx + 0xc84, 0)
        self.write(sgx + 0xa0c, 0x40)  # USSE VA 0x1000
        # State task then index command. Vertex processing stays pending.
        stream = [0x40000200, 0x10020001, 0x81400004, 0x3100, 0, 0x210, 1]
        for n, word in enumerate(stream):
            self.write(0x40002000 + n * 4, word)
        pds = [0x3000, 3, 0, 0, 0, 0, 0, 0,
               0x07000103, 0x07040b25, 0xaf000000]
        for n, word in enumerate(pds):
            self.write(0x40004000 + n * 4, word)
        for n, word in enumerate([0, 0, 0, 0, 0x07000185, 0xaf000000]):
            self.write(0x40004100 + n * 4, word)
        self.write(0x40005100, 0x00010000)
        self.write(0x40005104, 0x00030002)
        # OR o0..o3 = pa0..pa3; EMITST.freep. This actually exports output
        # registers, instead of assuming DMA input is already emitted state.
        for n, insn in enumerate([0x50a13009a0000000, 0xfb274000a0200000]):
            self.write(0x40003000 + n * 8, insn & 0xffffffff)
            self.write(0x40003004 + n * 8, insn >> 32)
        for n, word in enumerate([0x2000, 0x11223344, 0x55667788, 0xabcdef01]):
            self.write(0x40005000 + n * 4, word)
        self.write(sgx + 0x238, 0)
        self.log.seek(0, 2)
        start = self.log.tell()
        self.write(sgx + 0x200, 1)
        self.advance_display()
        self.log.seek(start)
        trace = self.log.read()
        self.assertIn('SGX TA EMITST words=4 header=00002000', trace)
        self.assertIn('SGX TA state[3]=abcdef01', trace)
        self.assertIn('SGX TA vertex pending at 00000008', trace)
        self.assertIn('SGX TA vertex[3] index=3', trace)
        self.assertEqual(self.read(sgx + 0x12c), 0)
        self.assertEqual(self.read(sgx + 0x412c), 0)
        self.qmp('system_reset')
        self.write(sgx + 0xc78, 0x10)
        self.write(sgx + 0xc38, 0x40000000)
        self.write(sgx + 0xa0c, 0x40)
        # Two independent state exports: the PDS-only update must retain ISP
        # state from the preceding packet, even though it is absent in packet 2.
        stream = [0x40000200, 0x10020001, 0x40000204, 0x10020001,
                  0x81400004, 0x3100, 0, 0x210, 1]
        for n, word in enumerate(stream):
            self.write(0x40002000 + n * 4, word)
        for n, word in enumerate(pds):
            self.write(0x40004040 + n * 4, 0x3040 if n == 0 else word)
        for n, word in enumerate([1, 0x11223344, 0, 0]):
            self.write(0x40005000 + n * 4, word)
        for n, word in enumerate([0x40, 0x55667788, 0xabcdef01, 0x12345678]):
            self.write(0x40005040 + n * 4, word)
        self.log.seek(0, 2)
        start = self.log.tell()
        self.write(sgx + 0x200, 1)
        self.advance_display()
        self.log.seek(start)
        trace = self.log.read()
        self.assertIn('material mask=00000041 isp=11223344 pds=55667788/abcdef01/12345678', trace)
        self.assertIn('SGX TA vertex pending at 00000010', trace)
        self.assertEqual(self.read(sgx + 0x12c), 0)

    def test_sgx_experimental_region_init_uses_ta_mmu(self):
        self.qmp('system_reset')
        sgx = 0xe8400000
        # TA directory 0 is valid; EDM directory 7 deliberately has no mapping.
        self.write(sgx + 0xc78, 7)
        self.write(sgx + 0xc84, 0x41000000)
        self.write(0x41000010, 0x41001001)  # GPU VA 0x01000000
        for core in range(4):
            self.write(sgx + 0x821c + core * 0x4000, 0x01000000 + core * 0x10000)
            for page in range(3):
                # Noncontiguous physical pages expose linear-PA write mistakes.
                self.write(0x41001000 + (core * 16 + page) * 4,
                           0x41100001 + core * 0x10000 + page * 0x2000)
        self.write(sgx + 0x208, 0x82010018)
        self.write(sgx + 0x20c, 0x02010018)
        self.write(sgx + 0x210, 0x1001d)
        self.write(sgx + 0x214, 0x40)
        self.write(sgx + 0x380, 1)
        self.assertEqual(self.read(sgx + 0x118) & 0x20, 0x20)
        for core in range(4):
            base = 0x41100000 + core * 0x10000
            self.assertEqual(self.read(base), 0x400)
            # Driver LUT oracle: final valid header at byte offset 0x2acc.
            self.assertEqual(self.read(base + 0x4000 + 0xacc), 0x9074e440)
            self.assertEqual(self.read(base + 0x4000 + 0xad0), 0)
        self.assertEqual(self.read(sgx + 0x12c), 0)  # no TA/3D completion
        self.write(sgx + 0x114, 0x20)
        self.write(0x41001000 + (3 * 16 + 2) * 4, 0)
        self.write(0x41100000, 0xabcdef01)
        self.write(sgx + 0x380, 1)
        self.assertEqual(self.read(sgx + 0x118) & 0x20, 0)
        self.assertEqual(self.read(0x41100000), 0xabcdef01)  # preflight prevented writes
        self.write(0x41001000 + (3 * 16 + 2) * 4, 0x41134001)
        # Firmware bootstrap uses two macrotiles per axis, boundary X2/Y2.
        self.write(sgx + 0x208, 0x10010010)
        self.write(sgx + 0x20c, 0x10010010)
        self.write(sgx + 0x210, 0x1001)
        self.write(sgx + 0x214, 0x100)
        self.write(sgx + 0x380, 1)
        self.assertEqual(self.read(sgx + 0x118) & 0x20, 0x20)
        self.assertEqual(self.read(0x41100000 + 5 * 12), 0x90040404)
        self.qmp('system_reset')

    def test_sgx_dpm_free_list_load_latches_pointers(self):
        base = 0xe8400000
        self.qmp('system_reset')
        # DPM_CONTEXT_PB_BASE CMP bit 1: the TA and 3D lists are in different parameter
        # buffers, so each load latches its own record.
        self.write(base + 0x664, 2)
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
        # With CMP bit 1 clear both lists are in one buffer and are one list: a TA load
        # continues the live 3D list instead of adopting its own stored record.
        self.write(base + 0x664, 0)
        self.write(base + 0x61c, 0x11112222)
        self.write(base + 0x684, 1)
        self.assertEqual(self.read(base + 0x700), self.read(base + 0x70c))
        self.assertEqual(self.read(base + 0x710), self.read(base + 0x71c))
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

if __name__ == '__main__':
    unittest.main(verbosity=2)
