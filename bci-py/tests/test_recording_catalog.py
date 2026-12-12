import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
import pyedflib
from bci_py.bdf_recorder import RecordingManager
from bci_py.recording_catalog import RecordingCatalog


class RecordingCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'recordings'
        self.manager = RecordingManager(str(self.root), channel_names=['C3','CZ','C4'], sample_rate=100, samples_per_chunk=10)
        self.catalog = RecordingCatalog(self.root)

    def segment(self, value):
        self.manager.start_manual()
        self.manager.write_eeg(np.full((3, 10), value, dtype=float))
        self.manager.write_marker(self.manager.manual_started_at_ms, 'left', {'markerType':'left'})
        return self.manager.stop_manual()

    def test_multiple_segments_export_all_and_selected_without_concatenating(self):
        first, second = self.segment(10), self.segment(20)
        segments = self.catalog.list()
        self.assertEqual(len(segments), 2)
        self.assertTrue(all(item['signalDurationSeconds'] == .1 for item in segments))
        result = self.catalog.export([s['recordingId'] for s in segments])
        with zipfile.ZipFile(result['path']) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['segmentCount'], 2)
            self.assertEqual(len([name for name in archive.namelist() if name.endswith('.bdf')]), 2)
            self.assertEqual(len([name for name in archive.namelist() if name.endswith('.jsonl')]), 2)
            archive.extractall(Path(self.tmp.name) / 'check')
            for entry in manifest['segments']:
                with pyedflib.EdfReader(str(Path(self.tmp.name)/'check'/entry['folder']/entry['fileName'])) as reader:
                    self.assertEqual(list(reader.getNSamples()), [10,10,10])
                    self.assertEqual(reader.getSignalLabels(), ['C3','CZ','C4'])
                    expected = 10 if entry['fileName'] == first['fileName'] else 20
                    np.testing.assert_allclose(reader.readSignal(0), np.full(10,expected), atol=.11)
        selected = self.catalog.export([segments[0]['recordingId']])
        with zipfile.ZipFile(selected['path']) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['segmentCount'], 1)
        self.assertNotEqual(first['filePath'], second['filePath'])

    def test_restart_restores_segments_and_replay_source(self):
        self.segment(10)
        self.manager.base_dir = str(self.root / 'virtual-replay-tests')
        self.manager.sample_clock_markers = True
        self.segment(20)
        restored = RecordingCatalog(self.root).list()
        self.assertEqual(len(restored), 2)
        self.assertEqual(sum(s['simulated'] for s in restored), 1)

    def test_active_writers_are_not_exportable_and_closed_named_tasks_are_listed(self):
        self.segment(10)
        active = self.manager.start_manual()
        self.manager.write_eeg(np.zeros((3,10)))
        self.manager.start_training('trial', 'mi')
        paths = [handle.file_path for handle in self.manager._active_handles()]
        self.assertEqual(len(self.catalog.list(paths)), 1)
        self.manager.stop_manual()
        self.manager.stop_training('trial')
        self.assertEqual(len(self.catalog.list()), 3)

    def test_recover_legacy_finalized_bdf_without_metadata(self):
        artifact = self.segment(10)
        Path(artifact['filePath']).with_suffix('.segment.json').unlink()
        segments = self.catalog.list()
        self.assertEqual(len(segments), 1)
        self.assertAlmostEqual(segments[0]['signalDurationSeconds'], .1)

    def test_export_rejects_unknown_ids_and_source_symlinks(self):
        self.segment(10)
        with self.assertRaises(ValueError):
            self.catalog.export(['../../outside'])
        with self.assertRaises(ValueError):
            self.catalog.export([])
        outside = Path(self.tmp.name) / 'outside.bdf'
        outside.write_bytes(b'secret')
        try:
            (self.root/'manual-symlink.bdf').symlink_to(outside)
        except OSError as error:
            if getattr(error, 'winerror', None) == 1314:
                self.skipTest('当前 Windows 用户无创建符号链接权限；前面的非法 ID 检查已执行')
            raise
        self.assertEqual(len(self.catalog.list()), 1)

    def test_invalid_bdf_is_not_reported_as_closed_segment(self):
        self.root.mkdir()
        (self.root/'manual-broken.bdf').write_bytes(b'not a BDF')
        self.assertEqual(self.catalog.list(), [])


if __name__ == '__main__':
    unittest.main()
