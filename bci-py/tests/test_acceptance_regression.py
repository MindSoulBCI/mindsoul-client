import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
import numpy as np
from bci_py.stream import eeg_chunk_from_matrix
from bci_py.local_ssvep import LocalSSVEP
from bci_py.neuracle_adapter import NeuracleTcpAdapter
from bci_py.service import RealSidecarService


class AcceptanceRegressionTests(unittest.TestCase):
    def test_preview_reduces_ipc_without_changing_raw_matrix(self):
        x=np.arange(32000,dtype=float).reshape(32,1000)
        before=x.copy()
        f=eeg_chunk_from_matrix(5,x,sampling_rate=2000,max_preview_samples=50)['payload']
        self.assertEqual(f['samplingRate'],100)
        self.assertEqual(f['sourceSamplingRate'],2000)
        self.assertEqual(f['shape'],[32,50])
        self.assertEqual(f['sourceEndSample'],6000)
        np.testing.assert_array_equal(x,before)
        np.testing.assert_allclose(f['data'], x.reshape(32,50,20).mean(axis=2))

    def test_boruien_rejects_wrong_shape_and_nonfinite_eeg(self):
        from bci_py.device_adapter import DeviceAdapter
        a=DeviceAdapter()
        for data in (np.zeros((31,1000)), np.full((32,1000),np.nan)):
            with self.assertRaises(ValueError):a._normalize_read_result(data,1000)

    def test_preview_queue_keeps_latest_and_preserves_control_messages(self):
        s=RealSidecarService(adapter=object())
        s._messages.put({'path':'control', 'payload':{'saved':True}})
        for seq in range(500):
            with s._preview_lock:s._latest_preview={'path':'/bci/eeg/push','payload':{'seq':seq}}
        out=s.drain_messages()
        self.assertEqual(len(out),2)
        self.assertEqual(out[-1]['payload']['seq'],499)
        self.assertEqual(s.drain_messages(),[])
        s._mi_workbench.shutdown.set()

    def test_old_reader_cannot_spawn_a_second_reader(self):
        s=RealSidecarService(adapter=object())
        class Pending:
            def is_alive(self):return True
            def join(self,timeout):pass
        old=s._stream_thread=Pending()
        s._stream_stop.set()
        with self.assertRaisesRegex(RuntimeError,'第二个'):
            s._ensure_stream_thread()
        self.assertIs(s._stream_thread,old)
        self.assertTrue(s._stream_stop.is_set())
        s._mi_workbench.shutdown.set()

    def test_neuracle_backlog_discard_preserves_partial_frame_alignment(self):
        old=np.array([[9,10,0]],dtype='<f4').tobytes()
        fresh=np.array([[1,2,7],[3,4,0]],dtype='<f4')
        class Socket:
            def __init__(self):self.mode=5;self.initial=True;self.payload=old[5:]+fresh.tobytes()
            def connect(self,address):pass
            def settimeout(self,t):self.mode=t
            def recv(self,n):
                if self.mode==0:
                    if self.initial:self.initial=False;return old[:5]
                    raise BlockingIOError()
                result=self.payload[:n];self.payload=self.payload[n:];return result
        fake=Socket()
        a=NeuracleTcpAdapter(channel_labels=['C3','C4'],socket_factory=lambda *x:fake)
        a.connect();a.start_stream();x,_=a.read_chunk(2)
        np.testing.assert_array_equal(x,fresh[:,:2].T)
        self.assertEqual(a.drain_hardware_markers()[0]['value'],7)

    def test_neuracle_rejects_nonfinite_transferred_samples(self):
        from test_neuracle_adapter import FakeSocket
        fake=FakeSocket(np.array([[np.nan,2,0]],dtype='<f4').tobytes())
        a=NeuracleTcpAdapter(channel_labels=['C3','C4'],socket_factory=lambda *x:fake)
        a.connect()
        with self.assertRaisesRegex(ValueError,'非有限'):a.read_chunk(1)

    def test_physical_disconnect_finalizes_manual_bdf(self):
        from test_service import FakeAdapter
        with tempfile.TemporaryDirectory() as folder:
            a=FakeAdapter();s=RealSidecarService(adapter=a,recording_base_dir=folder)
            a.connect()
            f=s._recording_manager.start_manual()['filePath']
            s._recording_manager.write_eeg(np.ones((32,1000)))
            s._disconnect_device()
            self.assertFalse(s._recording_manager.status()['recording'])
            import pyedflib
            with pyedflib.EdfReader(f) as reader:self.assertEqual(reader.signals_in_file,32)
            self.assertTrue(any(m['path']=='/bci/recording/stopped' for m in s.drain_messages()))
            s._mi_workbench.shutdown.set()

    def test_ssvep_calibration_persists_restores_and_rejects_other_device(self):
        with tempfile.TemporaryDirectory() as folder:
            e=LocalSSVEP(folder);e.source='boruien_device_sdk'
            rng=np.random.default_rng(7);labels=['O1','OZ','O2'];fs=500
            e.push(rng.normal(size=(3,125)),labels,fs)
            def feed():
                for k in range(8):
                    time.sleep(.02);t=(np.arange(125)+k*125)/fs
                    sig=np.sin(2*np.pi*12*t)+.6*np.sin(2*np.pi*24*t)
                    e.push(np.array([sig+.08*rng.normal(size=125) for _ in labels]),labels,fs)
            worker=threading.Thread(target=feed);worker.start()
            payload={'freqs':[12,15],'window_time':1,'calibrationLabel':'A','channels':labels,'stimulusLayout':{'screenWidthCm':53.1,'viewingDistanceCm':60,'targetAngle':4,'separationAngle':20}}
            result=e.classify(payload,threading.Event());worker.join()
            self.assertTrue(result['updated'])
            sessions=e.list_calibrations();self.assertEqual(sessions[0]['counts'],{'A':1,'B':0})
            saved=Path(sessions[0]['path'])
            with np.load(saved/json.loads((saved/'session.json').read_text())['trials'][0]['file'],allow_pickle=False) as x:self.assertEqual(x['eeg'].shape,(3,570))
            e.reset_model()
            r=e.restore(sessions[0]['id'],payload,e.source)
            self.assertEqual(r['adaptationTrials'],1)
            self.assertEqual(sessions[0]['stimulusLayout'],payload['stimulusLayout'])
            wrong={**payload,'stimulusLayout':{**payload['stimulusLayout'],'separationAngle':16}}
            with self.assertRaisesRegex(ValueError,'刺激布局'):e.restore(sessions[0]['id'],wrong,e.source)
            with self.assertRaisesRegex(ValueError,'设备来源'):e.restore(sessions[0]['id'],payload,'neuracle_tcp')

    def test_refresh_rate_rejects_unrenderable_frequencies(self):
        with self.assertRaisesRegex(ValueError,'刷新率'):
            LocalSSVEP().classify({'freqs':[12,40],'refreshRate':60},threading.Event())

if __name__=='__main__':unittest.main()
