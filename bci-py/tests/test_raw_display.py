import base64
import tempfile
import unittest
import numpy as np
from bci_py.stream import eeg_display_frame
from bci_py.service import RealSidecarService

class RawDisplayTests(unittest.TestCase):
    def test_exact_full_rate_values_and_metadata(self):
        rng=np.random.default_rng(42)
        x=rng.normal(size=(32,1000))*100000
        x[0,0]=-119562.44;x[1,501]=1e6
        original=x.copy()
        message=eeg_display_frame(7,x,sampling_rate=2000,channel_labels=[f'C{i}' for i in range(32)],source_end_sample=8000,data_source='boruien_eeg32pro')
        p=message['payload'];decoded=np.frombuffer(base64.b64decode(p['dataB64']),dtype='<f8').reshape(p['shape'])
        self.assertEqual(message['path'],'/bci/eeg/raw')
        self.assertEqual(p['samplingRate'],2000);self.assertEqual(p['sampleCount'],1000)
        np.testing.assert_array_equal(decoded,original);np.testing.assert_array_equal(x,original)
        self.assertEqual(p['displayReduction'],'none')

    def test_diagnostic_reads_existing_samples_before_display_processing(self):
        with tempfile.TemporaryDirectory() as folder:
            s=RealSidecarService(adapter=object(),recording_base_dir=folder)
            try:
                data=np.array([[10000.,-20000.,30000.],[0.,1.,2.]])
                s._mi_workbench.push(data,['C3','C4'],2000)
                s._preview_filter.configure('8-30',50,2000)
                result=s._signal_diagnostic()
                row=result['channels'][0]
                self.assertEqual(row['firstSamples'],data[0].tolist())
                self.assertEqual(row['peakToPeak'],50000.)
                self.assertIn('before all MindSoul',result['processing'])
                np.testing.assert_array_equal(s._mi_workbench.ring[0],data)
            finally:s._mi_workbench.shutdown.set()

    def test_full_rate_message_is_drained_before_legacy_compact_preview(self):
        s=RealSidecarService(adapter=object())
        try:
            s._latest_raw_display={'path':'/bci/eeg/raw'}
            s._latest_preview={'path':'/bci/eeg/push'}
            messages=s.drain_messages()
            self.assertEqual([m['path'] for m in messages],['/bci/eeg/raw','/bci/eeg/push'])
        finally:s._mi_workbench.shutdown.set()
