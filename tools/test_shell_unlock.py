import unittest
from pathlib import Path
import subprocess
import sys

from shell_unlock import ShellUnlock, button, pointer


class ShellUnlockTests(unittest.TestCase):
    def test_waits_for_genuine_readiness_and_delay(self):
        unlock = ShellUnlock(5)
        self.assertIsNone(unlock.advance('other module Starting OK', 90))
        self.assertIsNone(unlock.advance('vshbridge : shell ready', 100))
        self.assertIsNone(unlock.advance('vshbridge : shell ready', 104.9))
        self.assertEqual(unlock.advance('', 105), pointer(910, 60) + [button(True)])
        self.assertEqual(unlock.ready_at, 100)

    def test_full_gesture_and_tap_do_not_claim_visual_success(self):
        unlock = ShellUnlock(0)
        unlock.advance('vshbridge : shell ready', 1)
        while unlock.next_at is not None:
            unlock.advance('', unlock.next_at)
        report = unlock.report()
        self.assertEqual(len(report['inputs']), 27)
        self.assertEqual(report['inputs'][23]['events'], pointer(50, 500))
        self.assertEqual(report['inputs'][24]['events'], [button(False)])
        self.assertEqual(report['inputs'][25]['events'], pointer(480, 438) + [button(True)])
        self.assertEqual(report['inputs'][26]['events'], [button(False)])
        self.assertAlmostEqual(report['inputs'][-1]['guest_seconds'], 9.5)
        self.assertTrue(report['input_sequence_completed'])
        self.assertFalse(report['homescreen_verified'])
        self.assertIsNone(unlock.advance('vshbridge : shell ready', 100))

    def test_host_delay_does_not_compress_pending_moves(self):
        unlock = ShellUnlock(0)
        unlock.advance('vshbridge : shell ready', 1)
        self.assertEqual(unlock.advance('', 20), pointer(910 - 860 / 23, 60 + 440 / 23))
        self.assertIsNone(unlock.advance('', 20))
        self.assertGreater(unlock.next_at, 20)
        self.assertFalse(unlock.report()['input_sequence_completed'])

    def test_invalid_time_and_delay_are_rejected(self):
        for delay in (-1, 61, float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                ShellUnlock(delay)
        for timestamp in (-1, float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                ShellUnlock(5).advance('', timestamp)

    def test_capture_rejects_conflicting_input_and_invalid_delay(self):
        runner = Path(__file__).with_name('boot_capture.py')
        for arguments, message in (
                (['--unlock-after-shell', 'nan'], 'unlock delay must be finite'),
                (['--unlock-after-shell', '5', '--touch', '10,10@5'], 'cannot be combined'),
                (['--unlock-after-shell', '5', '--input-at', '5:untouch'], 'cannot be combined')):
            result = subprocess.run([sys.executable, str(runner), '--seconds', '1', *arguments],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(message, result.stderr)


if __name__ == '__main__':
    unittest.main()
