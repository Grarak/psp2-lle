#!/usr/bin/env python3

from pathlib import Path
import struct
import tempfile
import unittest

from extract_hencore_tai import extract
from prepare_enso import (boot_config, install_boot_area, partitions,
                          select_partition, unsafe_homebrew_config,
                          config_segment_from_elf, firmware_profile,
                          CONFIG_PROFILES, NSBL_SHA256, PROFILE_ENSO)


class EnsoPreparationTests(unittest.TestCase):
    def test_pinned_firmware_pairs(self):
        for segment, (profile, image) in CONFIG_PROFILES.items():
            nsbl = PROFILE_ENSO[profile]['nsbl']
            self.assertEqual(firmware_profile(segment, image, nsbl), profile)
            for wrong in ('0' * 64, next(value[1] for value in CONFIG_PROFILES.values()
                                         if value[1] != image)):
                with self.assertRaises(ValueError):
                    firmware_profile(segment, wrong, nsbl)
            with self.assertRaises(ValueError):
                firmware_profile(segment, image, '0' * 64)
        with self.assertRaises(ValueError):
            firmware_profile('0' * 64, '0' * 64, NSBL_SHA256)

    def config_elf(self):
        raw = bytearray(100)
        raw[:7] = b'\x7fELF\x01\x01\x01'
        struct.pack_into('<HH', raw, 16, 0xfe04, 40)
        struct.pack_into('<I', raw, 28, 52)
        struct.pack_into('<HH', raw, 42, 32, 1)
        struct.pack_into('<8I', raw, 52, 1, 84, 0x81000000, 0, 16, 16, 5, 16)
        raw[84:] = bytes(range(16))
        return raw

    def test_config_elf_first_segment(self):
        self.assertEqual(config_segment_from_elf(self.config_elf()), bytes(range(16)))

    def test_config_elf_rejects_bad_headers(self):
        for offset, layout, value in ((0, '<I', 0), (4, '<B', 2), (5, '<B', 2),
                                      (16, '<H', 2), (18, '<H', 62), (28, '<I', 0),
                                      (28, '<I', 100), (42, '<H', 16),
                                      (44, '<H', 0), (44, '<H', 65),
                                      (52, '<I', 2), (56, '<I', 100),
                                      (68, '<I', 0), (68, '<I', 17)):
            raw = self.config_elf()
            struct.pack_into(layout, raw, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                config_segment_from_elf(raw)
        with self.assertRaises(ValueError):
            config_segment_from_elf(bytes(51))

    def test_unsafe_homebrew_default_config(self):
        fields = struct.unpack('<6I', unsafe_homebrew_config())
        self.assertEqual(fields, (0x4c434c4d, 8, 1, 1, 1, 0x03650000))

    def test_unsafe_homebrew_preserves_other_settings(self):
        original = struct.pack('<6I', 0x4c434c4d, 11, 0, 0, 0, 0x03740000)
        updated = unsafe_homebrew_config(original)
        self.assertEqual(updated[:12], original[:12])
        self.assertEqual(updated[16:], original[16:])
        self.assertEqual(struct.unpack_from('<I', updated, 12)[0], 1)
        self.assertEqual(unsafe_homebrew_config(updated), updated)

    def test_unsafe_homebrew_rejects_unknown_configs(self):
        for data in (b'', bytes(24), struct.pack('<6I', 0x4c434c4d, 7, 1, 0, 1, 0)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                unsafe_homebrew_config(data)

    def header(self):
        header = bytearray(512)
        magic = b'Sony Computer Entertainment Inc.'
        header[:len(magic)] = magic
        header[510:] = b'\x55\xaa'
        struct.pack_into('<IIBBB', header, 0x50, 64, 128, 3, 6, 1)
        return bytes(header)

    def test_boot_config_preserves_hardware_order(self):
        segment = (b'prefix\0#\n# PSP2 System Configuration for Release\n'
                   b'load os0:kd/gpu_es4.skprx\nload os0:kd/gpuinit_es4.skprx\n'
                   b'- appspawn vs0:vsh/shell/shell.self SHELL_BUDGET_ID\n\0tail')
        config = boot_config(segment, 'ux0:app/PSP2TEST0/eboot.bin')
        self.assertLess(config.index(b'gpuinit_es4'), config.index(b'ur0:tai/taihen.skprx'))
        self.assertLess(config.index(b'taihen.skprx'), config.index(b'henkaku.skprx'))
        self.assertLess(config.index(b'henkaku.skprx'), config.index(b'- spawnwait'))
        self.assertLess(config.index(b'- spawnwait'), config.index(b'- appspawn'))
        self.assertNotIn(b'tail', config)

    def test_boot_config_default_starts_shell_without_spawnwait(self):
        segment = (b'#\n# PSP2 System Configuration for Release\n'
                   b'- appspawn vs0:vsh/shell/shell.self SHELL_BUDGET_ID\n\0')
        config = boot_config(segment)
        self.assertNotIn(b'- spawnwait', config)
        self.assertLess(config.index(b'henkaku.skprx'), config.index(b'- appspawn'))

    def test_rejects_unknown_config(self):
        with self.assertRaises(ValueError):
            boot_config(b'unknown')

    def test_partition_validation(self):
        table = partitions(self.header(), 192 * 512)
        self.assertEqual(select_partition(table, 3, 6, 1)['offset'], 64 * 512)
        with self.assertRaises(ValueError):
            partitions(self.header(), 191 * 512)
        with self.assertRaises(ValueError):
            select_partition(table, 7, 7)
        with self.assertRaises(ValueError):
            select_partition(table * 2, 3, 6, 1)
        modified = bytearray(self.header())
        struct.pack_into('<I', modified, 0x50, 2)
        with self.assertRaises(ValueError):
            partitions(modified, 192 * 512)

    def test_installer_boot_area_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'emmc.img'
            header = self.header()
            original = header + bytes(64 * 512 - 512) + b'partition sentinel'
            image.write_bytes(original)
            payload = bytes([0x42]) * 0x6000
            install_boot_area(image, header, {'index': 0}, payload)
            installed = image.read_bytes()
            self.assertEqual(installed[512:1024], header)
            self.assertEqual(struct.unpack_from('<I', installed, 0x50)[0], 2)
            self.assertEqual(installed[1024:0x6000], payload[1024:])
            self.assertEqual(installed[0x6000:], original[0x6000:])
            with self.assertRaises(ValueError):
                install_boot_area(image, header, {'index': 0}, payload)

    def test_unknown_hencore_rejected(self):
        with self.assertRaisesRegex(ValueError, 'official h-encore'):
            extract(b'unknown')


if __name__ == '__main__':
    unittest.main()
