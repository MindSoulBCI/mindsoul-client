import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from bci_py.collection_archive import CollectionArchive


class FakeRecorder:
    """Archive contract fixture; does not pretend to write real BDF signal bytes."""
    def __init__(self, folder):
        self.base_dir = str(folder)
        self.path = None
        self.starts = self.stops = 0
        self.training = []
        self.training_paths = {}

    def status(self):
        return {'manualRecording': self.path is not None, 'manualFilePath': self.path,
                'recording': self.path is not None, 'activeTrainingSessions': self.training}

    def start_manual(self, **kwargs):
        self.starts += 1
        folder = Path(kwargs.get("folder") or self.base_dir)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = str(folder / f'manual-{self.starts}.bdf')
        p = Path(self.path)
        p.write_bytes(b'archive-fixture-not-real-bdf')
        p.with_suffix('.jsonl').write_text('{"onset_seconds":0,"payload":{"markerType":"STIM_ONSET"}}\n')
        p.with_suffix('.mapping.json').write_text('{"channelNames":["C3","CZ","C4"]}')
        p.with_suffix('.segment.json').write_text('{"closed":true,"sampleCount":100}')
        return {'filePath': self.path}

    def start_training(self, ident, paradigm, subject, **kwargs):
        folder=Path(kwargs['folder']);folder.mkdir(parents=True,exist_ok=True)
        target=folder/'task.bdf';target.write_bytes(b'fixture')
        target.with_suffix('.jsonl').write_text('')
        self.training.append(ident);self.training_paths[ident]=str(target)
        return {'filePath':str(target)}

    def stop_training(self, ident):
        self.training.remove(ident);self.training_paths.pop(ident,None)

    def stop_manual(self):
        self.stops += 1
        self.path = None

    def _active_handles(self):
        return ([SimpleNamespace(file_path=self.path)] if self.path else [])+[SimpleNamespace(file_path=p) for p in self.training_paths.values()]


class CollectionArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.recorder = FakeRecorder(Path(self.tmp.name) / 'recordings')
        self.archive = CollectionArchive(self.recorder)

    def test_owned_recording_is_started_closed_and_exported_with_metadata(self):
        session = self.archive.start({'task': 'image-rsvp', 'schedule': [{'stimulus_id': 1}], 'metadata': {'subject': 'sub-001'}})
        self.assertEqual(self.recorder.starts, 1)
        with self.assertRaises(ValueError):
            self.archive.export(session['id'])
        self.archive.record({'markerType': 'STIM_ONSET', 'meta': {'stimulus_id': 1}}, True)
        result = self.archive.finish({'sessionId': session['id'], 'events': [{'valid': True}]})
        self.assertEqual(self.recorder.stops, 1)
        self.assertEqual(result['eventCount'], 1)
        output = self.archive.export(session['id'])
        with zipfile.ZipFile(output['path']) as z:
            for name in ['events.csv', 'events.jsonl', 'final_events.csv', 'session.json', 'schedule.csv', 'sha256.json']:
                self.assertIn(name, z.namelist())
            self.assertTrue(any(n.endswith('.bdf') for n in z.namelist()))
            self.assertTrue(any(n.endswith('.mapping.json') for n in z.namelist()))
            self.assertEqual(json.loads(z.read('session.json'))['status'], 'completed')
            self.assertEqual(json.loads(z.read('events.jsonl'))['meta']['stimulus_id'], 1)

    def test_operator_recording_is_preserved_and_task_gets_own_file(self):
        operator=self.recorder.start_manual()['filePath']
        s=self.archive.start({'task':'chinese-text'})
        self.assertTrue(s['ownedRecording']);self.assertTrue(s['dedicatedTraining'])
        self.assertNotEqual(s['recordingFiles'][0],operator)
        result=self.archive.finish({'sessionId':s['id']})
        self.assertEqual(self.recorder.path,operator)
        self.assertEqual(self.recorder.stops,0)
        self.assertEqual(Path(result['sessionPath']),Path(s['recordingFiles'][0]).parent)
        self.assertTrue(Path(self.archive.export(s['id'])['path']).exists())

    def test_failed_markers_are_preserved_and_recoverable_after_restart(self):
        s = self.archive.start({'task': 'chinese-text'})
        self.archive.record({'markerType': 'cue_onset'}, False)
        self.recorder.stop_manual()
        recovered = CollectionArchive(self.recorder)
        self.assertEqual(recovered.listing()[0]['status'], 'interrupted')
        result = recovered.export(s['id'])
        with zipfile.ZipFile(result['path']) as z:
            self.assertFalse(json.loads(z.read('events.jsonl'))['recordingWritten'])

    def test_no_overlapping_sessions_and_no_mi_recorder_conflict(self):
        self.recorder.training = ['mi-active']
        with self.assertRaises(ValueError):
            self.archive.start({'task': 'chinese-text'})
        self.recorder.training = []
        self.archive.start({'task': 'chinese-text'})
        with self.assertRaises(ValueError):
            self.archive.start({'task': 'image-rsvp'})

    def test_export_rejects_missing_raw_and_untrusted_identifiers(self):
        s = self.archive.start({'task': 'image-rsvp'})
        self.archive.finish({'sessionId': s['id']})
        Path(s['recordingFiles'][0]).unlink()
        with self.assertRaises(ValueError):
            self.archive.export(s['id'])
        with self.assertRaises(ValueError):
            self.archive.export('../../escape')

    def test_retry_start_and_finish_are_idempotent(self):
        a = self.archive.start({'task': 'chinese-text', 'requestId': 'req1'})
        b = self.archive.start({'task': 'chinese-text', 'requestId': 'req1'})
        self.assertEqual(a['id'], b['id'])
        self.assertEqual(self.recorder.starts, 1)
        self.archive.finish({'sessionId': a['id']})
        self.archive.finish({'sessionId': a['id']})
        self.assertEqual(self.recorder.stops, 1)

    def test_replacement_operator_recording_after_gap_is_not_closed(self):
        s = self.archive.start({'task': 'image-rsvp'})
        self.recorder.stop_manual()
        self.recorder.start_manual()
        self.archive.record({'markerType': 'RESUME'}, True)
        self.archive.finish({'sessionId': s['id']})
        self.assertIsNotNone(self.recorder.path)
        self.assertEqual(self.recorder.stops, 1)


if __name__ == '__main__':
    unittest.main()
