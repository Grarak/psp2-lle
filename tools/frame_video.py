#!/usr/bin/env python3
"""Encode the QEMU frame stream into videos on the guest clock.

QEMU writes records to the machine's frame-stream:
the IFTU0 scanout whenever it changes, at most once per sampling period, and every
completed SGX render. Output frame k of each video shows the last record at or
before guest time k / fps, so video time equals guest virtual time and a log
timestamp can be looked up directly. Pixels arrive top-down exactly as the guest
framebuffer holds them; nothing is flipped here.
"""
import fcntl
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import threading

HEADER = struct.Struct('<IHHIIqIIII')
MAGIC = 0x52463250
SOURCES = {0: 'display', 1: 'sgx'}
F_SETPIPE_SZ = 1031
NS = 1_000_000_000

# audio-stream records (layout in qemu/hw/arm/psp2-audio.c): the PCM written
# to the SrcMix data ports and the I2S/SPDIF outputs, 16-bit signed stereo at 48 kHz.
AUDIO_HEADER = struct.Struct('<IHHHHIq')
AUDIO_MAGIC = 0x55413250
AUDIO_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_SAMPLE_BYTES = 2
# Which port the samples arrived at; the driver picks one of three.
AUDIO_KINDS = {0: 'i2s', 1: 'srcmix', 2: 'plain', 3: 'spdif-dma'}


def find_ffmpeg():
    """First ffmpeg with libx264: FFMPEG, then PATH, then the imageio-ffmpeg wheel."""
    candidates = [os.environ.get('FFMPEG'), shutil.which('ffmpeg')]
    try:
        import imageio_ffmpeg
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError):
        pass
    for candidate in filter(None, candidates):
        try:
            probe = subprocess.run([candidate, '-hide_banner', '-encoders'],
                                   capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        # A confined snap can exit 0 without running; require the encoder list.
        if probe.returncode == 0 and b'libx264' in probe.stdout:
            return candidate
    return None


class Encoder:
    """One constant-rate H.264 video that repeats the last record until the next one."""

    def __init__(self, directory, name, width, height, fps, ffmpeg):
        self.name, self.width, self.height = name, width, height
        self.fps, self.ffmpeg = fps, ffmpeg
        self.partial = directory / f'{name}.mkv'
        self.output = directory / f'{name}.mp4'
        self.log_path = directory / f'{name}-ffmpeg.log'
        self.log = self.log_path.open('wb')
        self.last = bytes(width * height * 3)
        self.frames = self.records = 0
        self.first_ns = self.last_ns = None
        # Matroska stays playable if the capture is interrupted; finish() remuxes to MP4.
        self.process = subprocess.Popen(
            [ffmpeg, '-hide_banner', '-loglevel', 'warning', '-y',
             '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-video_size', f'{width}x{height}',
             '-framerate', str(fps), '-i', 'pipe:0', '-an',
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p',
             str(self.partial)],
            stdin=subprocess.PIPE, stdout=self.log, stderr=self.log)

    def _repeat_until(self, guest_ns, inclusive):
        while True:
            time_ns = self.frames * NS // self.fps
            if time_ns > guest_ns or (time_ns == guest_ns and not inclusive):
                return
            self.process.stdin.write(self.last)
            self.frames += 1

    def add(self, guest_ns, pixels):
        self._repeat_until(guest_ns, False)
        self.last = pixels
        self.records += 1
        if self.first_ns is None:
            self.first_ns = guest_ns
        self.last_ns = guest_ns

    def finish(self, final_ns, audio=None):
        error = None
        try:
            self._repeat_until(max(final_ns or 0, self.last_ns or 0), True)
            self.process.stdin.close()
        except BrokenPipeError as exc:
            error = exc
        status = self.process.wait()
        self.log.close()
        result = {'records': self.records, 'frames': self.frames,
                  'seconds': self.frames / self.fps,
                  'first_record_guest_ns': self.first_ns,
                  'last_record_guest_ns': self.last_ns, 'encoder_status': status}
        if status == 0 and error is None:
            # The video was encoded without sound; the audio timeline is built
            # after the run, so it joins here rather than through a live pipe.
            inputs, codec = ['-i', str(self.partial)], ['-c', 'copy']
            if audio is not None:
                inputs += ['-i', str(audio)]
                codec = ['-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-shortest']
                result['audio'] = Path(audio).name
            remux = subprocess.run([self.ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
                                    *inputs, *codec,
                                    '-movflags', '+faststart', str(self.output)],
                                   capture_output=True)
            if remux.returncode == 0:
                self.partial.unlink()
                result['video'] = self.output.name
            else:
                result['video'] = self.partial.name
                result['remux_error'] = remux.stderr.decode(errors='replace')[-2000:]
        else:
            result['video'] = self.partial.name if self.partial.exists() else None
            result['error'] = f'ffmpeg exited {status}; see {self.log_path.name}'
        return result


class AudioTrack:
    """Rebuild a continuous PCM timeline from the records QEMU appended.

    SceAudio sends nothing while it has nothing to play - its DMA destination
    becomes the 0x1D000000 null page instead - so the records are islands of
    sound on the guest clock rather than a stream. Each one carries the guest
    time of its first sample, which is what puts it back in the right place,
    and the silence between them is padded here.
    """

    frame_bytes = AUDIO_CHANNELS * AUDIO_SAMPLE_BYTES

    def __init__(self, path):
        self.path = Path(path)
        self.summary = None

    def _offset(self, guest_ns):
        return max(0, guest_ns) * AUDIO_RATE // NS * self.frame_bytes

    def build(self, final_ns):
        """Write a WAV beside the record file and return its path, or None."""
        if not self.path.exists() or self.path.stat().st_size == 0:
            return None
        streams, truncated = {}, False
        with self.path.open('rb') as stream:
            while True:
                header = stream.read(AUDIO_HEADER.size)
                if len(header) < AUDIO_HEADER.size:
                    truncated = bool(header)
                    break
                magic, version, unit, port, kind, length, guest_ns = \
                    AUDIO_HEADER.unpack(header)
                if magic != AUDIO_MAGIC or version != 1:
                    raise ValueError('malformed audio stream record')
                payload = stream.read(length)
                if len(payload) < length:
                    truncated = True
                    break
                streams.setdefault((kind, unit, port), []).append((guest_ns, payload))
        if not streams:
            return None
        # Several ports carry sound at once. What reaches the codec (I2S or the SPDIF
        # port, after SrcMix has mixed in every stream) wins; otherwise the busiest.
        outputs = [k for k in streams if AUDIO_KINDS.get(k[0]) in ('i2s', 'spdif-dma')]
        key = max(outputs or streams, key=lambda k: sum(len(p) for _, p in streams[k]))
        records = streams[key]
        timeline = bytearray()
        for guest_ns, payload in records:
            offset = self._offset(guest_ns)
            if offset > len(timeline):
                timeline.extend(bytes(offset - len(timeline)))
            timeline[offset:offset + len(payload)] = payload
        end = self._offset(final_ns or 0)
        if end > len(timeline):
            timeline.extend(bytes(end - len(timeline)))
        wav = self.path.with_suffix('.wav')
        wav.write_bytes(
            b'RIFF' + struct.pack('<I', 36 + len(timeline)) + b'WAVEfmt ' +
            struct.pack('<IHHIIHH', 16, 1, AUDIO_CHANNELS, AUDIO_RATE,
                        AUDIO_RATE * self.frame_bytes, self.frame_bytes,
                        AUDIO_SAMPLE_BYTES * 8) +
            b'data' + struct.pack('<I', len(timeline)) + bytes(timeline))
        self.summary = {
            'wav': wav.name, 'rate': AUDIO_RATE, 'channels': AUDIO_CHANNELS,
            'kind': AUDIO_KINDS.get(key[0], key[0]),
            'unit': key[1], 'port': hex(key[2]),
            'records': len(records),
            'pcm_bytes': sum(len(p) for _, p in records),
            'seconds': len(timeline) / (AUDIO_RATE * self.frame_bytes),
            'first_record_guest_ns': records[0][0],
            'last_record_guest_ns': records[-1][0],
            'other_ports': {
                f'{AUDIO_KINDS.get(k, k)}{u}:{hex(p)}': sum(len(b) for _, b in r)
                for (k, u, p), r in streams.items() if (k, u, p) != key},
        }
        if truncated:
            self.summary['error'] = 'audio stream ended inside a record'
        return wav


class FrameVideo:
    """Read the stream QEMU writes into a pipe and feed one encoder per source."""

    def __init__(self, directory, fps, ffmpeg):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.fps, self.ffmpeg = fps, ffmpeg
        self.read_fd, self.write_fd = os.pipe()
        try:
            # One 2 MiB frame otherwise crosses the 64 KiB default in tiny writes.
            fcntl.fcntl(self.read_fd, F_SETPIPE_SZ, 1 << 20)
        except OSError:
            pass
        self.encoders = {}
        self.error = None
        # QEMU appends to this file directly: it is not a pipe, because these
        # writes happen on the vCPU thread and a full pipe would stall the guest.
        self.audio = AudioTrack(self.directory / 'audio.stream')
        self.index = (self.directory / 'frames.jsonl').open('w')
        self.thread = threading.Thread(target=self._run, name='frame-video', daemon=True)

    @property
    def path(self):
        return f'/dev/fd/{self.write_fd}'

    def start(self):
        self.thread.start()

    def launched(self):
        """QEMU holds the write end now, so EOF means it exited."""
        if self.write_fd is not None:
            os.close(self.write_fd)
            self.write_fd = None

    @staticmethod
    def _read(stream, size):
        data = bytearray()
        while len(data) < size:
            chunk = stream.read(size - len(data))
            if not chunk:
                if data:
                    raise EOFError('frame stream ended inside a record')
                return None
            data += chunk
        return bytes(data)

    def _run(self):
        with os.fdopen(self.read_fd, 'rb', buffering=0) as stream:
            try:
                while True:
                    header = self._read(stream, HEADER.size)
                    if header is None:
                        break
                    (magic, version, source, width, height, guest_ns, address, flags,
                     meta_len, pixel_len) = HEADER.unpack(header)
                    if magic != MAGIC or version != 1 or pixel_len != width * height * 3:
                        raise ValueError('malformed frame stream record')
                    meta = self._read(stream, meta_len) if meta_len else b''
                    pixels = self._read(stream, pixel_len)
                    if meta is None or pixels is None:
                        raise EOFError('frame stream ended inside a record')
                    name = SOURCES.get(source, f'source{source}')
                    encoder = self.encoders.get(name)
                    if encoder is not None and (width, height) != (encoder.width, encoder.height):
                        # Another render target size, such as an offscreen SGX
                        # texture, gets its own video.
                        name = f'{name}-{width}x{height}'
                        encoder = self.encoders.get(name)
                    if encoder is None:
                        encoder = self.encoders[name] = Encoder(
                            self.directory, name, width, height, self.fps, self.ffmpeg)
                    encoder.add(guest_ns, pixels)
                    if source == 0:
                        latest = self.directory / 'display-latest.ppm'
                        temporary = latest.with_suffix('.tmp')
                        temporary.write_bytes(f'P6\n{width} {height}\n255\n'.encode() + pixels)
                        temporary.replace(latest)
                    try:
                        metadata = json.loads(meta) if meta else None
                    except ValueError:
                        metadata = meta.decode(errors='replace')
                    self.index.write(json.dumps({
                        'source': name, 'guest_ns': guest_ns, 'address': address,
                        'supported': bool(flags & 1), 'metadata': metadata}) + '\n')
            except Exception as exc:
                self.error = exc
                # Keep draining: a recording failure must never stall the guest.
                while stream.read(1 << 20):
                    pass

    def finish(self, final_ns, timeout=120):
        """After QEMU exits: pad every video to final_ns and close the encoders."""
        self.launched()
        if self.thread.ident is None:
            os.close(self.read_fd)
        else:
            self.thread.join(timeout)
        summary = {'fps': self.fps, 'ffmpeg': self.ffmpeg,
                   'clock': 'video time equals guest virtual time',
                   'final_guest_ns': final_ns, 'sources': {}}
        if self.thread.is_alive():
            summary['error'] = 'frame stream still open; encoders left unfinished'
        else:
            try:
                audio = self.audio.build(final_ns)
            except Exception as exc:
                audio, summary['audio_error'] = None, repr(exc)
            summary['audio'] = self.audio.summary
            for name, encoder in self.encoders.items():
                # The screen capture carries the sound; the SGX videos do not.
                summary['sources'][name] = encoder.finish(
                    final_ns, audio if name == 'display' else None)
            if self.error is not None:
                summary['error'] = repr(self.error)
        self.index.close()
        (self.directory / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        return summary
