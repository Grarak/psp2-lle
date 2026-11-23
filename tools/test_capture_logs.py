import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from capture_logs import CaptureLogs
from boot_capture import renderer_environment


class Logs(unittest.TestCase):
    def test_renderer_environment_records_only_relevant_settings(self):
        settings = {
            'VK_ICD_FILENAMES': '/owned/lvp.json', 'LP_NUM_THREADS': '4',
            'GALLIUM_DRIVER': 'llvmpipe', 'MESA_LOADER_DRIVER_OVERRIDE': 'swrast',
            'PERF_BUILDID_DIR': '/owned/perf', 'GALLIVM_DEBUG': 'perf',
            'LP_NATIVE_VECTOR_WIDTH': '128',
        }
        environment = dict(settings, PRIVATE_TOKEN='do-not-record',
                           SYSCON_NVS='/owned/private-nvs')
        self.assertEqual(renderer_environment(environment), settings)
        self.assertEqual(environment['PRIVATE_TOKEN'], 'do-not-record')

    def test_renderer_environment_does_not_invent_defaults(self):
        self.assertEqual(renderer_environment({}), {})

    def test_raw_streams_partial_lines_and_combined_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with CaptureLogs(root) as logs:
                # Wait for each receipt to establish an actual cross-stream order.
                for index, (source, data) in enumerate([
                    ('uart', b'kernel start\r\n'), ('stderr', b'SGX fra'),
                    ('stdout', b'hello\n'), ('stderr', b'me\nIFTU scanout\n')], 1):
                    os.write(logs.writers[source], data)
                    deadline = time.monotonic() + 3
                    while len((root / 'combined.jsonl').read_text().splitlines()) < index:
                        if time.monotonic() > deadline:
                            self.fail('collector did not drain pipe')
                        time.sleep(.01)
            self.assertEqual((root / 'uart.log').read_bytes(), b'kernel start\r\n')
            self.assertEqual((root / 'stdout.log').read_bytes(), b'hello\n')
            self.assertEqual((root / 'stderr.log').read_bytes(), b'SGX frame\nIFTU scanout\n')
            self.assertEqual((root / 'sgx.log').read_bytes(), b'SGX frame\n')
            self.assertEqual((root / 'iftu.log').read_bytes(), b'IFTU scanout\n')
            events = [json.loads(line) for line in (root / 'combined.jsonl').read_text().splitlines()]
            self.assertEqual([event['source'] for event in events], ['uart', 'stderr', 'stdout', 'stderr'])
            self.assertEqual([event['sequence'] for event in events], [1, 2, 3, 4])
            self.assertEqual(b''.join(event['text'].encode() for event in events if event['source'] == 'stderr'),
                             (root / 'stderr.log').read_bytes())


if __name__ == '__main__':
    unittest.main()
