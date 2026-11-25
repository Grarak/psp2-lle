import os
from pathlib import Path
import unittest

from test_boot_devices import BootDevices


class RetailProfile(BootDevices):
    machine = 'psp2-pch1000'

    def test_profile_identity_and_usable_ram(self):
        self.assertEqual(self.read(0x402001a0), 0x03010100)
        self.assertEqual(self.read(0x402001d4), 0x00406000)
        self.assertEqual(self.read(0x40200164), 0x1fe00000)
        self.assertEqual(self.read(0x40200140), 0)
        self.assertEqual(self.read(0x40200158) & (1 << 18), 0)
        self.assertEqual(self.qmp('qom-get', {'path': '/machine', 'property': 'kit'})['return'],
                         'cex')

    def test_profile_ram_boundary(self):
        self.write(0x5ffffffc, 0x12345678)
        self.write(0x60000000, 0xdeadbeef)
        self.assertEqual(self.read(0x5ffffffc), 0x12345678)
        self.assertEqual(self.read(0x60000000), 0)

    def test_profile_no_devkit_subram(self):
        # CH1's bank commands still complete (the SKBL's suspend routine waits for them),
        # but no memory sits behind it.
        self.write(0xe5888000, 1)
        self.write(0xe5888008, 1)
        self.assertEqual(self.read(0xe5888020), 0x11)
        self.write(0x80000000, 0xabcdef12)
        self.assertEqual(self.read(0x80000000), 0)

    def test_profile_soc_revision_matches_absent_subram(self):
        self.assertEqual(self.read(0xe3100000), 0x80000042)
        self.write(0xe3100000, 0)
        self.assertEqual(self.read(0xe3100000), 0x80000042)
        self.qmp('system_reset')
        self.assertEqual(self.read(0xe3100000), 0x80000042)


class LcdProfile(BootDevices):
    machine = 'psp2-pch2000'

    def test_lcd_identity(self):
        # Hardware info USS-1001 and hardware info 2 in the KBL parameters, retail RAM.
        self.assertEqual(self.read(0x402001d4), 0x00805038)
        self.assertEqual(self.read(0x402001e8), 7)
        self.assertEqual(self.read(0x40200164), 0x1fe00000)
        self.assertEqual(self.qmp('qom-get', {'path': '/machine', 'property': 'kit'})['return'],
                         'cex')


class RetailKeyring(BootDevices):
    profile = 'psp2-pch1000'
    identity = 0x301
    dram_size = 0x20000000

    @classmethod
    def setUpClass(cls):
        firmware = Path(os.environ['FW_ROOT'])
        cls.machine = f'{cls.profile},cmep={firmware}/SLB2_dec/secure_kernel.bin'
        super().setUpClass()

    def test_keyring_identity_and_dram_limit(self):
        self.assertEqual(self.read(0xe0062124), self.identity)
        self.assertEqual(self.read(0xe0062260), self.dram_size)
        self.assertFalse(self.qmp('query-status')['return']['running'])


class DevkitKeyring(RetailKeyring):
    profile = 'psp2'
    identity = 0x101
    dram_size = 0x40000000


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite(RetailProfile(name) for name in RetailProfile.__dict__
                               if name.startswith('test_profile_'))
    for name in ('test_devkit_hardware_identity',
                 'test_devkit_physical_memory_boundaries_and_aliases',
                 'test_lpddr_sub_boot_resume_and_memory_isolation'):
        suite.addTest(BootDevices(name))
    suite.addTest(LcdProfile('test_lcd_identity'))
    suite.addTest(RetailKeyring('test_keyring_identity_and_dram_limit'))
    suite.addTest(DevkitKeyring('test_keyring_identity_and_dram_limit'))
    return suite


if __name__ == '__main__':
    unittest.main()
