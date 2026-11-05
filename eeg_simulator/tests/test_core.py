import time
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from interface import Interface


class InterfaceTests(unittest.TestCase):
    def test_read_device_data_waits_for_chunk_interval(self) -> None:
        interface = Interface()
        interface.connect_device()

        sleep_calls: list[float] = []

        with patch('interface.time.sleep', side_effect=sleep_calls.append):
            data = interface.read_device_data(1000)

        self.assertEqual(data.shape, (32, 1000))
        self.assertEqual(sleep_calls, [0.5])

    def test_read_device_data_returns_array_only(self) -> None:
        interface = Interface()
        interface.connect_device()

        with patch('interface.time.sleep'):
            data = interface.read_device_data(128)

        self.assertEqual(data.shape, (32, 128))

    def test_train_mi_model_writes_non_empty_artifacts_with_save_path_prefix(self) -> None:
        interface = Interface()

        with tempfile.TemporaryDirectory() as tmpdir:
            save_path = os.path.join(tmpdir, 'model')
            with patch('interface.time.sleep'):
                interface.train_mi_model('/tmp/train.bdf', save_path)

            artifact_dir = Path(tmpdir)
            artifacts = sorted(artifact_dir.glob('model*'))

            self.assertGreaterEqual(len(artifacts), 2)
            self.assertTrue(all(path.is_file() for path in artifacts))
            self.assertTrue(all(path.stat().st_size > 0 for path in artifacts))

    def test_get_device_impedance_returns_channel_map(self) -> None:
        interface = Interface()
        interface.connect_device()

        impedance = interface.get_device_impedance()

        self.assertIsInstance(impedance, dict)
        self.assertEqual(len(impedance), 32)
        self.assertIn('FP1', impedance)


if __name__ == '__main__':
    unittest.main()
