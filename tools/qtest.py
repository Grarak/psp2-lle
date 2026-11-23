"""Helpers for driving a paused psp2 machine through QEMU's qtest and QMP sockets."""
import json
import socket
import time


class QTestConnection:
    def __init__(self, stream):
        self.stream = stream
        self.levels = {}

    def command(self, command):
        self.stream.write((command + '\n').encode())
        while True:
            line = self.stream.readline()
            if not line:
                raise ConnectionError('QEMU closed the qtest connection')
            response = line.decode().strip()
            parts = response.split()
            if parts and parts[0] == 'IRQ':
                if len(parts) != 3 or parts[1] not in ('raise', 'lower'):
                    raise RuntimeError(f'invalid qtest IRQ notification: {response}')
                self.levels[int(parts[2])] = parts[1] == 'raise'
                continue
            if response == 'OK' or response.startswith('OK '):
                return response
            raise RuntimeError(response)

    def read(self, address, size):
        response = self.command(f'read {address:#x} {size}')
        if not response.startswith('OK 0x'):
            raise RuntimeError(response)
        data = bytes.fromhex(response[5:])
        if len(data) != size:
            raise RuntimeError('qtest returned an unexpected read size')
        return data

    def pin(self, path, index, level):
        self.command(f'set_irq_in {path} input {index} {int(level)}')


def connect(path, process):
    """Connect to a Unix socket QEMU creates, waiting up to 10 s for it."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f'QEMU exited with {process.returncode}')
        connection = socket.socket(socket.AF_UNIX)
        connection.settimeout(5)
        try:
            connection.connect(str(path))
            return connection
        except (FileNotFoundError, ConnectionRefusedError):
            connection.close()
            time.sleep(.05)
    raise TimeoutError(f'QEMU did not create {path}')


def qmp(stream, command, arguments=None):
    stream.write((json.dumps({'execute': command, 'arguments': arguments or {}}) + '\n').encode())
    while True:
        reply = json.loads(stream.readline())
        if 'error' in reply:
            raise RuntimeError(reply['error'])
        if 'return' in reply:
            return reply['return']
