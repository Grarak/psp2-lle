import struct
import io
import unittest

from camera_frame import wrap_frame, write_stream


class CameraFrame(unittest.TestCase):
    def test_valid_frame(self):
        pixels = bytes(range(32))
        self.assertEqual(wrap_frame(pixels, 4, 4),
                         struct.pack('<4sIII', b'P2CF', 4, 4, 32) + pixels)

    def test_invalid_dimensions(self):
        for width, height in [(0, 1), (3, 1), (2, 0), (4098, 1), (2, 4097)]:
            with self.subTest(width=width, height=height), self.assertRaises(ValueError):
                wrap_frame(b'', width, height)

    def test_incomplete_or_multiple_frames(self):
        for count in [0, 1, 31, 33, 64]:
            with self.subTest(count=count), self.assertRaises(ValueError):
                wrap_frame(bytes(count), 4, 4)

    def test_stream(self):
        pixels = bytes(range(32))
        destination = io.BytesIO()
        self.assertEqual(write_stream(io.BytesIO(pixels * 2), destination, 4, 4), 2)
        self.assertEqual(destination.getvalue(), wrap_frame(pixels, 4, 4) * 2)

    def test_stream_rejects_partial_last_frame(self):
        destination = io.BytesIO()
        with self.assertRaises(ValueError):
            write_stream(io.BytesIO(bytes(33)), destination, 4, 4)
        self.assertEqual(len(destination.getvalue()), 48)


if __name__ == '__main__':
    unittest.main()
