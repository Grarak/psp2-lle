"""Collect a run's output streams (UART, QEMU, the stand-ins) into per-stream logs and one combined log.

combined.jsonl keeps every chunk, partial lines included, with its host receive time; the order
across separate streams is the order they arrived in, not necessarily guest order.
"""
import json
import os
from pathlib import Path
import selectors
import threading
import time


class CaptureLogs:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.selector = selectors.DefaultSelector()
        self.outputs = {}
        self.writers = {}
        self.started = time.monotonic_ns()
        self.error = None
        for source in ('uart', 'stdout', 'stderr', 'qemu'):
            read, write = os.pipe()
            self.selector.register(read, selectors.EVENT_READ, source)
            self.writers[source] = write
            self.outputs[source] = (self.directory / f'{source}.log').open('wb', buffering=0)
        self.categories = {name: (self.directory / f'{name}.log').open('wb', buffering=0)
                           for name in ('sgx', 'iftu', 'kernel')}
        self.pending = {'stdout': b'', 'stderr': b'', 'qemu': b''}
        self.combined = (self.directory / 'combined.log').open('w', buffering=1)
        self.events = (self.directory / 'combined.jsonl').open('w', buffering=1)
        self.thread = threading.Thread(target=self._run, name='boot-log-capture', daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def launched(self):
        # Popen inherited/duplicated these ends. EOF now means QEMU closed them.
        for fd in self.writers.values():
            os.close(fd)
        self.writers.clear()

    def _run(self):
        sequence = 0
        try:
            while self.selector.get_map():
                for key, _ in self.selector.select(timeout=.25):
                    data = os.read(key.fd, 65536)
                    if not data:
                        self.selector.unregister(key.fd)
                        os.close(key.fd)
                        continue
                    source = key.data
                    self.outputs[source].write(data)
                    if source == "uart":
                        self.categories["kernel"].write(data)
                    if source in self.pending:
                        pending = self.pending[source] + data
                        lines = pending.split(b'\n')
                        self.pending[source] = lines.pop()
                        for line in lines:
                            self._category(line + b'\n')
                    elapsed = time.monotonic_ns() - self.started
                    text = data.decode('utf-8', errors='backslashreplace')
                    sequence += 1
                    self.events.write(json.dumps({'sequence': sequence,
                        'host_elapsed_ns': elapsed, 'source': source, 'text': text}) + '\n')
                    for line in text.splitlines(keepends=True):
                        self.combined.write(f'{elapsed / 1e9:013.6f} [{sequence:08d}] [{source}] '
                                            + line.rstrip('\r\n')
                                            + ('' if line.endswith(('\r', '\n')) else ' [partial]') + '\n')
        except Exception as exc:
            self.error = exc

    def _category(self, line):
        for name, stream in self.categories.items():
            if name != "kernel" and name.encode() in line.lower():
                stream.write(line)

    def __exit__(self, exc_type, exc, traceback):
        if self.writers:
            self.launched()
        self.thread.join(timeout=10)
        if self.thread.is_alive():
            # A failed child can leave an inherited pipe open. Force the
            # collector out, but preserve the exception that caused cleanup.
            for key in list(self.selector.get_map().values()):
                try:
                    self.selector.unregister(key.fd)
                    os.close(key.fd)
                except (KeyError, OSError):
                    pass
            self.thread.join(timeout=1)
            if self.thread.is_alive() and exc_type is None:
                raise RuntimeError('QEMU log streams did not close')
        self.selector.close()
        for line in self.pending.values():
            if line:
                self._category(line)
        for stream in (*self.outputs.values(), *self.categories.values(), self.combined, self.events):
            stream.close()
        if self.error and exc_type is None:
            raise RuntimeError('QEMU log capture failed') from self.error
        return False
