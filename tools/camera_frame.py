#!/usr/bin/env python3
"""Wrap one raw YUV422 planar frame for the psp2 machine's camera-front and camera-back."""
import argparse
from pathlib import Path
import struct
import sys


def validate_dimensions(width, height):
    if not 0 < width <= 4096 or width & 1 or not 0 < height <= 4096:
        raise ValueError('width must be positive/even and both dimensions at most 4096')


def wrap_frame(data, width, height):
    validate_dimensions(width, height)
    if len(data) != width * height * 2:
        raise ValueError('expected exactly one YUV422p frame (Y, then U, then V)')
    return struct.pack('<4sIII', b'P2CF', width, height, len(data)) + data


def write_stream(source, destination, width, height):
    validate_dimensions(width, height)
    frame_size = width * height * 2
    count = 0
    while True:
        frame = bytearray()
        while len(frame) < frame_size:
            chunk = source.read(frame_size - len(frame))
            if not chunk:
                break
            frame.extend(chunk)
        if not frame:
            return count
        destination.write(wrap_frame(frame, width, height))
        destination.flush()
        count += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--stream', action='store_true',
                        help='frame a raw video stream; input - reads stdin; output may be a FIFO')
    args = parser.parse_args()
    try:
        if args.stream:
            if str(args.input) == '-':
                with args.output.open('wb') as destination:
                    write_stream(sys.stdin.buffer, destination, args.width, args.height)
            else:
                with args.input.open('rb') as source, args.output.open('wb') as destination:
                    write_stream(source, destination, args.width, args.height)
        else:
            args.output.write_bytes(wrap_frame(args.input.read_bytes(), args.width, args.height))
    except (ValueError, OSError) as error:
        parser.exit(1, f'error: {error}\n')


if __name__ == '__main__':
    main()
