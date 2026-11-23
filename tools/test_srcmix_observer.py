"""Passive SrcMix command hashes on a paused machine, with no Sony firmware."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

from test_boot_devices import BootDevices


RECORD = re.compile(r'psp2_srcmix_command unit=(\d+) command=0x([\da-f]+) '
                    r'bytes=(\d+) commit=0x([\da-f]+) valid=([01]) sha256=([\da-f]{64})')


class SrcMixObserver(BootDevices):
    machine = 'psp2-pch1000'

    @classmethod
    def setUpClass(cls):
        cls.observer_tmp = tempfile.TemporaryDirectory(prefix='srcmix-observer-')
        cls.addClassCleanup(cls.observer_tmp.cleanup)
        bios = Path(cls.observer_tmp.name) / 'loop.bin'
        bios.write_bytes(struct.pack('<I', 0xeafffffe))
        cls.extra_qemu_args = ['-trace', 'psp2_srcmix_command']
        with patch.dict(os.environ, {'BIOS': str(bios)}):
            super().setUpClass()

    @classmethod
    def shutdown(cls):
        super().shutdown()
        artifacts = os.environ.get('SRCMIX_OBSERVER_ARTIFACTS')
        if artifacts:
            destination = Path(artifacts)
            destination.mkdir(parents=True, exist_ok=False)
            shutil.copyfile(cls.log.name, destination / 'qemu.log')

    def records(self):
        self.log.seek(0)
        return [dict(unit=int(unit), command=int(command, 16), bytes=int(count),
                     commit=int(commit, 16), valid=bool(int(valid)), sha256=digest)
                for unit, command, count, commit, valid, digest
                in RECORD.findall(self.log.read())]

    def upload(self, base, command, values, commit=1):
        self.write(base + 0x80, 0)
        self.write(base, command)
        for value in values:
            self.write(base, value)
        self.write(base + 0x80, commit)

    def test_observer_payload_hashes_exclude_header_and_do_not_execute(self):
        self.qmp('system_reset')
        previous = len(self.records())
        values = (0x12345678, 0xdeadbeef, 0x00123456)
        for unit in range(3):
            base = 0xe04a0000 + unit * 0x10000
            self.upload(base, 0x60, values)
            self.assertEqual(self.read(base + 0x84), 0)
            self.assertEqual(self.read(base + 0x200), 0)
        records = self.records()[previous:]
        self.assertEqual(len(records), 3)
        for unit, record in enumerate(records):
            self.assertEqual(record, dict(unit=unit, command=0x60, bytes=12,
                commit=1, valid=True, sha256=hashlib.sha256(struct.pack('<3I', *values)).hexdigest()))

    def test_observer_open_replacement_abort_and_reset_do_not_cross_commands(self):
        self.qmp('system_reset')
        previous = len(self.records())
        base = 0xe04a0000
        self.write(base + 0x80, 0)
        self.write(base, 0x60)
        self.write(base, 0x12345678)
        self.upload(base, 0x20, (), commit=0x100)
        self.write(base + 0x80, 1)
        self.write(base + 0x80, 0)
        self.write(base, 0x120060)
        self.qmp('system_reset')
        self.write(base + 0x80, 1)
        self.upload(base, 0, ())
        records = self.records()[previous:]
        self.assertEqual(len(records), 2)
        self.assertEqual([record['command'] for record in records], [0x20, 0])
        self.assertEqual([record['commit'] for record in records], [0x100, 1])
        self.assertTrue(all(record['valid'] for record in records))
        self.assertTrue(all(record['sha256'] == hashlib.sha256(b'').hexdigest()
                            for record in records))

    def test_observer_partial_words_are_not_claimed_as_complete_uploads(self):
        self.qmp('system_reset')
        previous = len(self.records())
        base = 0xe04a0000
        self.write(base + 0x80, 0)
        self.write(base, 0x60)
        self.writeb(base, 0x5a)
        self.write(base + 0x80, 1)
        self.write(base + 0x80, 0)
        self.writeb(base, 0x60)
        self.writeb(base + 0x80, 1)
        records = self.records()[previous:]
        self.assertEqual(len(records), 2)
        self.assertTrue(all(not record['valid'] for record in records))
        self.assertEqual(records[0]['bytes'], 1)
        self.assertEqual(records[0]['sha256'], hashlib.sha256(b'\x5a').hexdigest())

    def test_observer_enabled_mid_command_does_not_claim_an_unseen_payload(self):
        self.qmp('system_reset')
        previous = len(self.records())
        base = 0xe04a0000
        self.qmp('human-monitor-command', {'command-line': 'trace-event psp2_srcmix_command off'})
        self.write(base + 0x80, 0)
        self.write(base, 0x60)
        self.write(base, 0x12345678)
        self.qmp('human-monitor-command', {'command-line': 'trace-event psp2_srcmix_command on'})
        self.write(base + 0x80, 1)
        self.assertEqual(len(self.records()), previous)
        self.upload(base, 0x60, (0x12345678,))
        self.assertEqual(len(self.records()), previous + 1)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(SrcMixObserver(name) for name in SrcMixObserver.__dict__
                              if name.startswith('test_observer_'))


if __name__ == '__main__':
    unittest.main()
