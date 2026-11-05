import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

spec = importlib.util.spec_from_file_location('contact_capture', Path(__file__).resolve().parents[2] / 'handoff' / 'capture-contact-raw.py')
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)


class CaptureTests(unittest.TestCase):
    def test_report_keeps_contact_returns_before_and_after_real_eeg_read_separately(self):
        class Adapter:
            channel_labels = ['C3','CZ']
            read = False
            closed = False
            def connect(self): pass
            def status_snapshot(self): return {'status':'connected','deviceProfileId':'boruien_eeg32pro'}
            def get_impedance(self): return {'C3':'好','CZ':'较好'} if self.read else {}
            def prepare_collection(self): pass
            def read_chunk(self): self.read=True; return np.ones((2,100)), np.arange(100)/2000
            def close(self): self.closed=True
        adapter = Adapter()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
                patch('bci_py.device_adapter.DeviceAdapter',return_value=adapter), patch('bci_py.logging_config.setup_logging'):
            output = Path(folder)/'contact-raw.json'
            self.assertEqual(capture.worker(output),0)
            report = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(report['mode'],'hardware')
            self.assertEqual(report['reads'][0]['rawReturn']['count'],0)
            self.assertEqual(report['reads'][1]['summary']['requiredGood'],1)
            self.assertEqual(report['reads'][1]['summary']['requiredAcceptable'],1)
            self.assertFalse(report['reads'][1]['summary']['passed'])
            self.assertEqual(report['eegRead']['shape'],[2,100])
            self.assertTrue(adapter.closed)

    def test_failed_eeg_read_retains_the_original_contact_result_and_failure_stage(self):
        class Adapter:
            channel_labels = ['C3']
            def connect(self): pass
            def status_snapshot(self): return {'status':'connected'}
            def get_impedance(self): return {'CH01':'未知'}
            def prepare_collection(self): pass
            def read_chunk(self): raise RuntimeError('no EEG')
            def close(self): pass
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
                patch('bci_py.device_adapter.DeviceAdapter',return_value=Adapter()), patch('bci_py.logging_config.setup_logging'):
            output = Path(folder)/'contact-raw.json'
            self.assertEqual(capture.worker(output),1)
            report = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(report['errorAtStage'],'reading_real_eeg')
            self.assertEqual(report['reads'][0]['rawReturn']['entries'][0]['key'],'CH01')
            self.assertEqual(report['stage'],'failed')


if __name__ == '__main__':
    unittest.main()
