"""Unlock the home screen: a corner drag and a tap, sent as touch input once the shell is ready."""
from collections import deque
import math


def pointer(horizontal, vertical):
    return [{'type': 'abs', 'data': {'axis': axis, 'value': round(value * 32767 / limit)}}
            for axis, value, limit in (('x', horizontal, 959), ('y', vertical, 543))]


def button(down):
    return {'type': 'btn', 'data': {'button': 'left', 'down': down}}


class ShellUnlock:
    def __init__(self, delay):
        if not math.isfinite(delay) or not 0 <= delay <= 60:
            raise ValueError('unlock delay must be finite and within 0..60 seconds')
        self.ready_at = None
        self.next_at = None
        self.records = []
        self.pending = deque([(delay, 'drag-start', pointer(910, 60) + [button(True)])])
        for step in range(1, 24):
            self.pending.append((2 / 23, 'drag-move',
                                 pointer(910 - 860 * step / 23, 60 + 440 * step / 23)))
        self.pending.extend([(0.1, 'drag-release', [button(False)]),
                             (5.9, 'notice-press', pointer(480, 438) + [button(True)]),
                             (0.5, 'notice-release', [button(False)])])

    def advance(self, uart, guest_seconds):
        if not math.isfinite(guest_seconds) or guest_seconds < 0:
            raise ValueError('guest time must be finite and nonnegative')
        if self.ready_at is None:
            if 'vshbridge : shell ready' not in uart:
                return None
            self.ready_at = guest_seconds
            self.next_at = guest_seconds + self.pending[0][0]
        if self.next_at is None or guest_seconds < self.next_at:
            return None
        delay, action, events = self.pending.popleft()
        self.records.append(dict(guest_seconds=guest_seconds, action=action, events=events))
        self.next_at = guest_seconds + self.pending[0][0] if self.pending else None
        return events

    def report(self):
        return dict(ready_at_guest_seconds=self.ready_at, inputs=self.records,
                    input_sequence_completed=self.ready_at is not None and not self.pending,
                    homescreen_verified=False)
