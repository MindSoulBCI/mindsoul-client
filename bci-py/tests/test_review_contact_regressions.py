import json
import threading
import time
from pathlib import Path
import numpy as np
import pytest
from bci_py.service import RealSidecarService
from bci_py.huiren_protocol import HRCX_ID,HuirenProtocolError
from bci_py.mi_workbench import MIWorkbench
from test_service import FakeAdapter
from test_mi_workbench import Recorder


def test_commanded_huiren_stop_does_not_emit_device_error(tmp_path):
    class StopAdapter(FakeAdapter):
        sampling_rate=1000
        def __init__(self):
            super().__init__();self.entered=threading.Event();self.release=threading.Event()
            self.connected=True;self.streaming=True
        def mapping_snapshot(self):return {}
        def read_chunk(self,*args):
            self.entered.set();assert self.release.wait(3)
            raise HuirenProtocolError('慧仁创欣数据读取已停止')
        def stop_stream(self):
            self.streaming=False;self.release.set()
    a=StopAdapter();s=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));s._device_profile_id=HRCX_ID
    s._status='streaming';s._broadcast_eeg=True;s._stream_stop.clear()
    s._stream_thread=threading.Thread(target=s._stream_loop);s._stream_thread.start();worker=s._stream_thread
    assert a.entered.wait(2)
    try:
        r=s._handle_stream_stop({'id':'stop','path':'/bci/stream/stop'})
        assert not worker.is_alive()
        assert r['payload']['connected'] and not r['payload']['streaming']
        assert s._status=='connected' and not s._error
        assert not any(m['path']=='/bci/device/error' for m in s.drain_messages())
    finally:
        s._stream_stop.set();a.release.set();worker.join(3);s._mi_workbench.shutdown.set()


def test_review_preserves_raw_and_removes_only_display_offset_and_noise(tmp_path):
    w=MIWorkbench(str(tmp_path),Recorder());rate=1000;t=np.arange(5000)/rate
    raw=np.array([-20000+10*np.sin(2*np.pi*10*t+i*.2)+100*np.sin(2*np.pi*50*t) for i in range(3)])
    w.folder=tmp_path;file=tmp_path/'trial.npz';np.savez_compressed(file,eeg=raw)
    original=file.read_bytes()
    w.session={'config':{'channels':['C3','CZ','C4']},'channelLabels':['C3','CZ','C4'],'samplingRate':rate,'trials':[{'id':'x','file':file.name}]}
    try:
        preview=w.trial_preview('x');x=np.array(preview['data']);fs=preview['samplingRate']
        middle=x[:,int(fs):int(4*fs)]
        assert np.max(np.abs(np.median(middle,axis=1)))<2
        assert 12<np.ptp(middle[0])<30
        assert file.read_bytes()==original
        r=w.trial_preview('x','raw',0)
        np.testing.assert_array_equal(r['data'],raw)
        assert r['samplingRate']==1000
    finally:w.shutdown.set()


def test_exclude_specific_nonlast_ssvep_trial_rebuilds_using_retained_labels(tmp_path):
    from bci_py.local_ssvep import LocalSSVEP
    e=LocalSSVEP(tmp_path);e.source='huiren';labels=['O1','OZ','O2'];rate=500;t=np.arange(570)/rate
    layout={'screenWidthCm':53.1,'viewingDistanceCm':60.,'targetAngle':4.,'separationAngle':20.}
    for target,freq in [('A',12),('B',15),('A',12)]:
        raw=np.array([np.sin(2*np.pi*freq*t+i*.1) for i in range(3)])
        e._save_trial(raw,labels,[0,1,2],labels,rate,(12.,15.),1.,60.,target,[1.,0.],layout)
    folder=e.archive;manifest=json.loads((folder/'session.json').read_text());selected=manifest['trials'][0]['file']
    e.push(raw[:,:125],labels,rate)
    p={'freqs':[12,15],'window_time':1,'channels':labels,'refreshRate':60,'stimulusLayout':layout,'excludeTrialId':selected}
    result=e.restore(folder.name,p,e.source)
    assert result['counts']=={'A':1,'B':1}
    m=json.loads((folder/'session.json').read_text())
    assert [t['label'] for t in m['trials']]==['B','A']
    assert m['excludedTrials'][0]['file']==selected and (folder/selected).exists()
    assert [t['label'] for t in e.calibration_trials(folder.name)['trials']]==['A','B']
    with pytest.raises(ValueError,match='不存在|已经排除'):e.restore(folder.name,p,e.source)


def test_prediction_mismatch_still_updates_with_explicit_calibration_target():
    from test_local_ssvep import TestLocalSSVEP
    result,engine=TestLocalSSVEP().predict(12,extra={'calibrationLabel':'B'})
    assert result['label']=='A'
    assert result['updated'] and result['calibrationTarget']=='B'
    assert engine.model._class_counts==[0,1]
