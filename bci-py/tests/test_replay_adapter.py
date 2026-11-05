"""Virtual-device tests including real EEG file -> paced stream -> recorded BDF."""
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pyedflib

from bci_py.replay_adapter import ReplayAdapter, normalize_replay_config
from bci_py.service import RealSidecarService


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def csv(self, seconds=2, unit=1., bad_time=False):
        n = int(seconds * 100)
        t = np.arange(n) / 100
        if bad_time: t[30] += .005
        x = np.vstack([12*np.sin(2*np.pi*10*np.arange(n)/100+i)/unit for i in range(3)])
        p = self.root / 'test.csv'
        np.savetxt(p, np.column_stack([t, x.T]), delimiter=',', header='time,C3,CZ,C4', comments='')
        return p, x

    def adapter(self, config):
        a = ReplayAdapter(config)
        self.addCleanup(a.close)
        return a

    def service(self, config=None):
        with patch.dict('os.environ', {'BCI_SDK_MODE':'replay'}), patch.object(RealSidecarService, '_on_log'):
            s = RealSidecarService(recording_base_dir=str(self.root / 'recordings'))
        s._on_log = lambda *a, **kw: None
        self.addCleanup(s._disconnect_device)
        if config:
            r = self.call(s, '/bci/device/configure', {'profileId':'offline_replay', 'config':config})
            self.assertEqual(r['kind'], 'response', r)
        self.call(s, '/bci/device/connect')
        self.wait(lambda: s._status == 'connected')
        return s

    def call(self, s, path, payload=None):
        return s.handle_request({'id':'test', 'path':path, 'payload':payload or {}})[0]

    def wait(self, predicate, timeout=5):
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            if predicate(): return
            time.sleep(.01)
        self.fail('condition timed out')

    def pass_contact(self, s):
        self.call(s, '/bci/device/contact-policy', {'quietConfirmed':True, 'requiredChannels':['C3','CZ','C4']})
        for _ in range(3):
            if s._contact_last_pass_at is not None: s._contact_last_pass_at -= 3.1
            r = self.call(s, '/bci/device/impedance')
        self.assertTrue(r['payload']['impedance']['summary']['passed'], r)
        return r

    def test_32_channel_recording_does_not_reconnect_and_supports_recovery(self):
        s = self.service({'samplingRate': 500, 'chunkMs': 100})
        self.pass_contact(s)
        self.call(s, '/bci/stream/start')
        self.wait(lambda: s._seq >= 2)
        with patch.object(s.adapter, 'connect', side_effect=AssertionError('reconnect during collection')):
            start = self.call(s, '/bci/recording/start')
            self.assertEqual(start['kind'], 'response', start)
            duplicate = self.call(s, '/bci/recording/start')
            self.assertEqual(duplicate['payload']['filePath'], start['payload']['filePath'])
            state = self.call(s, '/bci/recording/status')['payload']
            self.assertTrue(state['manualRecording'])
            self.assertEqual(state['manualFilePath'], start['payload']['filePath'])
            self.wait(lambda: s._recording_manager._manual.recorder._written_samples >= 200)
            stop = self.call(s, '/bci/recording/stop')
            self.assertEqual(stop['kind'], 'response', stop)
            repeated = self.call(s, '/bci/recording/stop')
            self.assertFalse(repeated['payload']['manualRecording'])
        self.assertTrue(s.adapter.streaming)
        with pyedflib.EdfReader(start['payload']['filePath']) as reader:
            self.assertEqual(reader.signals_in_file, 32)
            self.assertEqual(reader.getSampleFrequency(0), 500)
            self.assertGreater(np.std(reader.readSignal(12)), 1)
        segments = self.call(s, '/bci/recording/list')['payload']['segments']
        self.assertEqual(len(segments), 1)

    def test_demo_is_paced_and_pausing_does_not_advance(self):
        a = self.adapter({'samplingRate':100, 'loop':False})
        a.connect(); a.start_stream()
        start = time.monotonic(); x, _ = a.read_chunk()
        self.assertGreaterEqual(time.monotonic()-start, .08)
        self.assertEqual(x.shape, (32, 10))
        self.assertIn('C3', a.channel_labels)
        a.set_paused(True); before = a.cursor
        self.assertEqual(a.read_chunk(), (None,None))
        self.assertEqual(a.cursor, before)
        a.stop_stream(); a.seek(2)
        self.assertEqual(a.cursor, 200)
        self.assertTrue(a.status_snapshot()['replay']['testOnly'])
        with self.assertRaises(ValueError): a.configure_mi('model')

    def test_csv_time_units_rename_and_loop(self):
        p, x = self.csv(seconds=1, unit=1000)
        a = self.adapter({'sourceMode':'file','filePath':str(p),'csvUnit':'mV','channelLabels':'C3,CZ,C4','loop':True})
        self.assertEqual(a.sampling_rate, 100)
        a.connect(); a.seek(.95); a.start_stream()
        chunk, _ = a.read_chunk()
        np.testing.assert_allclose(chunk, np.concatenate([x[:,95:],x[:,:5]],axis=1)*1000)
        self.assertEqual(a.loops, 1)

    def test_csv_bad_timing_and_nan_are_rejected(self):
        p, _ = self.csv(bad_time=True)
        with self.assertRaisesRegex(ValueError, '等间隔'): ReplayAdapter({'sourceMode':'file','filePath':str(p)})
        p, _ = self.csv()
        text = p.read_text(encoding='utf-8'); p.write_text(text.replace('0.000000000000000000e+00','nan',1), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'NaN'): ReplayAdapter({'sourceMode':'file','filePath':str(p)})
        with self.assertRaises(ValueError): normalize_replay_config({'channelLabels':'C3,c3'})

    def test_edf_and_bdf_headers_units_annotations_and_reconnect(self):
        for ext, ft in [('edf',pyedflib.FILETYPE_EDFPLUS),('bdf',pyedflib.FILETYPE_BDFPLUS)]:
            p = self.root / ('source.'+ext)
            with pyedflib.EdfWriter(str(p),3,file_type=ft) as w:
                w.setSignalHeaders([{'label':l,'sample_frequency':100,'dimension':'mV','physical_min':-1,'physical_max':1,'digital_min':-32768 if ext=='edf' else -8388608,'digital_max':32767 if ext=='edf' else 8388607} for l in ['C3','CZ','C4']])
                w.writeSamples(np.ones((3,100))*.012)
                w.writeAnnotation(.2,.1,'original-left')
            a = self.adapter({'sourceMode':'file','filePath':str(p),'loop':False})
            a.connect(); a.start_stream(); chunk,_ = a.read_chunk()
            np.testing.assert_allclose(chunk,12,atol=.04)
            self.assertEqual(a.channel_labels,['C3','CZ','C4'])
            self.assertEqual(len(a.annotations),1)
            a.close(); a.connect(); a.start_stream()
            self.assertEqual(a.read_chunk()[0].shape,(3,10))

    def test_final_short_chunk_then_eof(self):
        p, x = self.csv(seconds=1.03)
        a = self.adapter({'sourceMode':'file','filePath':str(p),'loop':False})
        a.connect(); a.seek(.9); a.start_stream()
        np.testing.assert_allclose(a.read_chunk()[0],x[:,90:100])
        np.testing.assert_allclose(a.read_chunk()[0],x[:,100:103])
        with self.assertRaises(EOFError): a.read_chunk()

    def test_optional_red_does_not_block_monitor_and_yellow_stability_is_preserved(self):
        s = self.service()
        self.call(s, '/bci/replay/contact', {'values':{'C3':200}})
        self.call(s, '/bci/device/contact-policy', {'quietConfirmed':True,'requiredChannels':['C3','CZ','C4']})
        r = self.call(s, '/bci/device/impedance')
        self.assertFalse(r['payload']['impedance']['summary']['levelsPassed'])
        self.assertTrue(r['payload']['impedance']['simulated'])
        self.assertEqual(self.call(s,'/bci/stream/start')['kind'],'response')
        self.call(s,'/bci/stream/stop')
        self.call(s, '/bci/replay/contact', {'values':{'C3':120}})
        r = self.pass_contact(s)
        self.assertEqual(r['payload']['impedance']['stableReadings'],3)
        self.assertEqual(self.call(s, '/bci/stream/start')['kind'],'response')
        self.assertEqual(self.call(s, '/bci/replay/contact', {'values':{'C3':50}})['kind'],'error')
        self.call(s,'/bci/stream/stop')
        self.assertEqual(self.call(s,'/bci/stream/start')['kind'],'response')

    def test_actual_csv_to_bdf_recording_eof_closes_all_writers(self):
        p, source = self.csv()
        s = self.service({'sourceMode':'file','filePath':str(p),'loop':False})
        self.pass_contact(s)
        self.call(s,'/bci/stream/start')
        r = self.call(s,'/bci/recording/start')
        self.assertEqual(r['kind'],'response',r)
        file = Path(r['payload']['filePath'])
        self.assertIn('virtual-replay-tests',str(file))
        s._recording_manager.start_training('old-debug','MI')
        self.wait(lambda:s._stream_thread and not s._stream_thread.is_alive())
        self.assertFalse(s._recording_manager.status()['recording'])
        self.assertEqual(s._status,'connected')
        with pyedflib.EdfReader(str(file)) as reader:
            self.assertEqual(reader.getSignalLabels(),['C3','CZ','C4'])
            self.assertEqual(reader.getSampleFrequency(0),100)
            recorded = np.array([reader.readSignal(i) for i in range(3)])
            np.testing.assert_allclose(recorded,source,atol=.11)
            self.assertIn('REPLAY_TEST',list(reader.readAnnotations()[2]))
        messages=s.drain_messages()
        frames=[m for m in messages if m['path']=='/bci/eeg/push']
        self.assertTrue(frames)
        self.assertTrue(all(m['payload']['dataSource']=='offline_replay' for m in frames))
        meta = Path(str(file).replace('.bdf','.jsonl')).read_text(encoding='utf-8')
        self.assertEqual(json.loads(meta.splitlines()[0])['payload']['source'],'offline_replay')

    def test_direct_stop_disconnect_and_error_finalize_manual_recording(self):
        for action in ('stop','disconnect','error'):
            s = self.service()
            self.pass_contact(s)
            self.call(s,'/bci/stream/start')
            r=self.call(s,'/bci/recording/start');self.assertEqual(r['kind'],'response')
            if action=='error':
                s.adapter.read_chunk=lambda: (_ for _ in ()).throw(RuntimeError('broken file'))
                self.wait(lambda:not s._stream_thread.is_alive())
                self.assertEqual(s._status,'error')
            else:self.call(s,'/bci/stream/stop' if action=='stop' else '/bci/device/disconnect')
            self.assertFalse(s._recording_manager.status()['recording'])
            with pyedflib.EdfReader(r['payload']['filePath']) as reader:self.assertEqual(reader.signals_in_file,32)

    def test_recording_markers_use_written_samples_despite_pause_wall_time(self):
        s = self.service()
        self.pass_contact(s); self.call(s, '/bci/stream/start')
        r = self.call(s, '/bci/recording/start')
        self.wait(lambda:s._recording_manager._manual.recorder._written_samples >= s.adapter.chunk_samples * 6)
        self.call(s, '/bci/replay/pause')
        time.sleep(.12)
        rec = s._recording_manager._manual.recorder
        expected = rec._written_samples / rec.sample_rate
        future_time = rec._start_timestamp_ms + 100000
        s._recording_manager.write_marker(future_time,'AFTER_PAUSE',{'markerType':'MANUAL'})
        self.call(s, '/bci/stream/stop')
        file = Path(r['payload']['filePath'])
        lines = [json.loads(l) for l in file.with_suffix('.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(lines[-1]['timing_basis'],'replay_sample_clock')
        self.assertAlmostEqual(lines[-1]['onset_seconds'],expected)
        self.assertLess(expected,1)
        with pyedflib.EdfReader(str(file)) as reader:
            starts, _, texts = reader.readAnnotations()
            self.assertAlmostEqual(float(starts[list(texts).index('AFTER_PAUSE')]),expected,places=4)

    def start_mi(self, s):
        self.wait(lambda: s._mi_workbench.rate > 0)
        r = self.call(s, '/bci/mi/workbench/start', {'subject':'replay-test', 'blocks':3, 'perClass':3, 'channels':['C3','CZ','C4']})
        self.assertEqual(r['kind'], 'response', r)
        self.call(s, '/bci/mi/workbench/next')

    def test_replay_pause_invalidates_mi_trial_and_source_is_persisted(self):
        s = self.service()
        self.pass_contact(s); self.call(s, '/bci/stream/start'); self.start_mi(s)
        r = self.call(s, '/bci/replay/pause')
        self.assertEqual(r['kind'], 'response')
        w = s._mi_workbench
        self.assertTrue(w.paused)
        self.assertFalse(w.session['trials'][-1]['accepted'])
        self.assertEqual(w.session['source'], 'synthetic_demo')
        self.assertIn('原始任务标签',w.session['labelWarning'])
        saved = json.loads((w.folder / 'session.json').read_text(encoding='utf-8'))
        self.assertTrue(saved['replay']['testOnly'])
        self.call(s, '/bci/replay/resume')
        self.assertTrue(w.paused)  # User must explicitly resume the MI trial.
        w.model_meta = {'source':'boruien_eeg32pro'}
        self.assertEqual(self.call(s, '/bci/mi/workbench/predict')['kind'],'error')
        self.call(s, '/bci/stream/stop')
        self.assertFalse(w.active)
        self.assertFalse(s._recording_manager.status()['recording'])

    def test_loop_boundary_pauses_and_invalidates_current_mi_trial(self):
        p, _ = self.csv(seconds=1)
        s = self.service({'sourceMode':'file','filePath':str(p),'loop':True})
        self.pass_contact(s); self.call(s, '/bci/stream/start'); self.start_mi(s)
        self.wait(lambda:s._mi_workbench.paused)
        self.assertGreaterEqual(s.adapter.loops,1)
        self.assertIn('循环边界',s._mi_workbench.session['trials'][-1]['quality']['reasons'][0])
        self.assertFalse(s._mi_workbench.session['trials'][-1]['accepted'])
        self.call(s, '/bci/stream/stop')

    def test_upload_exact_bytes_offset_validation_and_cancel(self):
        s=self.service();data=b'x'*(128*1024)+b'end'
        r=self.call(s,'/bci/replay/upload-start',{'name':'../test.bdf','size':len(data)})
        ident=r['payload']['uploadId']
        self.assertEqual(self.call(s,'/bci/replay/upload-chunk',{'uploadId':ident,'offset':1,'data':'eA=='})['kind'],'error')
        for offset in (0,128*1024):
            r=self.call(s,'/bci/replay/upload-chunk',{'uploadId':ident,'offset':offset,'data':base64.b64encode(data[offset:offset+128*1024]).decode()})
            self.assertEqual(r['kind'],'response',r)
        r=self.call(s,'/bci/replay/upload-finish',{'uploadId':ident})
        p=Path(r['payload']['filePath']);self.assertEqual(p.read_bytes(),data)
        self.assertEqual(p.parent.name,'virtual-replay-inputs')
        r=self.call(s,'/bci/replay/upload-start',{'name':'cancel.csv','size':100})
        part=s._replay_upload['path'];self.assertTrue(part.exists())
        self.call(s,'/bci/replay/upload-cancel',{'uploadId':r['payload']['uploadId']})
        self.assertFalse(part.exists())


if __name__ == '__main__': unittest.main()
