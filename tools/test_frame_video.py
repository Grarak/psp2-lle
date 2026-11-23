#!/usr/bin/env python3
"""Frame-stream decoding and guest-clock frame repetition, without QEMU."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import frame_video

W, H = 32, 16


def record(source, guest_ns, red, meta=b'{"plane":0}'):
    pixels = bytes([red, 255 - red, 7]) * (W * H)
    return frame_video.HEADER.pack(frame_video.MAGIC, 1, source, W, H, guest_ns, 0x1000, 1,
                                   len(meta), len(pixels)) + meta + pixels


class FrameVideoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ffmpeg = frame_video.find_ffmpeg()
        if cls.ffmpeg is None:
            raise unittest.SkipTest('no ffmpeg with libx264')

    def red_levels(self, path):
        raw = subprocess.run([self.ffmpeg, '-v', 'error', '-i', str(path), '-f', 'rawvideo',
                              '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
        size = W * H * 3
        return [sum(raw[i:i + size:3]) / (W * H) for i in range(0, len(raw), size)]

    def assertLevels(self, observed, expected):
        self.assertEqual(len(observed), len(expected))
        for value, level in zip(observed, expected):
            self.assertAlmostEqual(value, level, delta=12)

    def test_guest_clock_repetition(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = frame_video.FrameVideo(Path(tmp), 10, self.ffmpeg)
            video.start()
            with os.fdopen(os.dup(video.write_fd), 'wb') as qemu:
                video.launched()
                qemu.write(record(0, 250_000_000, 200))
                qemu.write(record(1, 100_000_000, 40))
                qemu.write(record(0, 500_000_000, 90))
            summary = video.finish(700_000_000)
            self.assertNotIn('error', summary)
            self.assertEqual((Path(tmp) / 'display-latest.ppm').read_bytes(),
                             f'P6\n{W} {H}\n255\n'.encode() + bytes([90, 165, 7]) * (W * H))
            display, sgx = summary['sources']['display'], summary['sources']['sgx']
            self.assertEqual((display['video'], display['frames'], display['records']),
                             ('display.mp4', 8, 2))
            # Frame k shows the last record at or before k * 100 ms.
            self.assertLevels(self.red_levels(Path(tmp) / 'display.mp4'),
                              [0, 0, 0, 200, 200, 90, 90, 90])
            self.assertLevels(self.red_levels(Path(tmp) / 'sgx.mp4'), [0] + [40] * 7)
            index = [json.loads(line)
                     for line in (Path(tmp) / 'frames.jsonl').read_text().splitlines()]
            self.assertEqual([(item['source'], item['guest_ns']) for item in index],
                             [('display', 250_000_000), ('sgx', 100_000_000),
                              ('display', 500_000_000)])
            self.assertEqual(index[0]['metadata'], {'plane': 0})
            self.assertFalse((Path(tmp) / 'display.mkv').exists())

    def test_truncated_stream_keeps_finished_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = frame_video.FrameVideo(Path(tmp), 10, self.ffmpeg)
            video.start()
            with os.fdopen(os.dup(video.write_fd), 'wb') as qemu:
                video.launched()
                qemu.write(record(0, 0, 120))
                qemu.write(record(0, 300_000_000, 60)[:100])
            summary = video.finish(200_000_000)
            self.assertIn('EOFError', summary['error'])
            self.assertLevels(self.red_levels(Path(tmp) / 'display.mp4'), [120, 120, 120])


if __name__ == '__main__':
    unittest.main()
