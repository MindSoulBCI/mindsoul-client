import os
import tempfile
import unittest

import numpy as np

from bci_py.bdf_recorder import BdfRecorder, BdfWriter, RecordingManager


class BdfWriterTests(unittest.TestCase):
    def test_write_eeg_data_and_marker(self) -> None:
        with tempfile.NamedTemporaryFile(suffix='.bdf', delete=False) as tmp:
            tmp_path = tmp.name

        try:
            writer = BdfWriter(tmp_path)
            writer.open(['C3', 'C4'], sample_rate=2000)

            # 写入 EEG 数据
            data = np.random.randn(2, 1000).astype(np.float32)
            writer.write_data(data)

            # 写入 marker
            writer.write_marker(0.5, 'STIM_ONSET')

            writer.close()

            self.assertTrue(os.path.exists(tmp_path))
            self.assertGreater(os.path.getsize(tmp_path), 0)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)


class BdfRecorderTests(unittest.TestCase):
    def test_start_stop_recording(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            recorder = BdfRecorder(base_dir=tmp_dir)

            # 开始录制
            file_path, start_ts = recorder.start()
            self.assertTrue(recorder.is_recording())
            self.assertTrue(file_path.endswith('.bdf'))

            # 停止录制
            result_path, marker_path = recorder.stop()
            self.assertFalse(recorder.is_recording())
            self.assertEqual(file_path, result_path)
            self.assertTrue(os.path.exists(result_path))

    def test_add_eeg_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            recorder = BdfRecorder(base_dir=tmp_dir)
            file_path, _ = recorder.start()

            data = np.random.randn(32, 1000).astype(np.float32)
            recorder.add_eeg(data)

            recorder.stop()
            self.assertGreater(os.path.getsize(file_path), 0)

    def test_add_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            recorder = BdfRecorder(base_dir=tmp_dir)
            file_path, start_ts = recorder.start()

            data = np.random.randn(32, 1000).astype(np.float32)
            recorder.add_eeg(data)

            # 添加 marker
            recorder.add_marker(start_ts + 500, 'STIM_ONSET')

            recorder.stop()
            self.assertGreater(os.path.getsize(file_path), 0)


class RecordingManagerTests(unittest.TestCase):
    def test_manual_and_training_recordings_can_run_in_parallel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            manager = RecordingManager(base_dir=tmp_dir)

            manager.start_manual()
            manager.start_training('train-1', 'ssvep', 'ssvep-calibration')

            data = np.random.randn(32, 1000).astype(np.float32)
            marker_at = int(manager.manual_started_at_ms or 0) + 500
            manager.write_eeg(data)
            manager.write_marker(marker_at, 'STIM_ONSET')

            training_artifact = manager.stop_training('train-1')
            manual_artifact = manager.stop_manual()

            self.assertEqual(training_artifact['kind'], 'training')
            self.assertEqual(training_artifact['sessionId'], 'train-1')
            self.assertEqual(training_artifact['paradigm'], 'ssvep')
            self.assertTrue(os.path.exists(training_artifact['filePath']))
            self.assertGreater(training_artifact['fileSizeBytes'], 0)

            self.assertEqual(manual_artifact['kind'], 'manual')
            self.assertTrue(os.path.exists(manual_artifact['filePath']))
            self.assertGreater(manual_artifact['fileSizeBytes'], 0)

    def test_stop_training_returns_upload_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            manager = RecordingManager(base_dir=tmp_dir)

            start_payload = manager.start_training('train-2', 'mi', 'mi-drill')
            data = np.random.randn(32, 1000).astype(np.float32)
            manager.write_eeg(data)
            manager.write_marker(start_payload['startedAt'] + 250, 'left')

            artifact = manager.stop_training('train-2')

            self.assertEqual(start_payload['sessionId'], 'train-2')
            self.assertEqual(artifact['kind'], 'training')
            self.assertEqual(artifact['trainingName'], 'mi-drill')
            self.assertEqual(artifact['paradigm'], 'mi')
            self.assertGreaterEqual(artifact['endedAt'], artifact['startedAt'])
            self.assertEqual(
                artifact['durationMs'],
                artifact['endedAt'] - artifact['startedAt'],
            )
            self.assertEqual(
                artifact['fileName'],
                os.path.basename(artifact['filePath']),
            )


if __name__ == '__main__':
    unittest.main()
