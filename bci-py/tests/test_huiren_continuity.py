import os,subprocess,sys,time,json
from pathlib import Path
import numpy as np
from bci_py.huiren_protocol import HRCX_ID,HuirenDataGap
from bci_py.service import RealSidecarService
from test_service import FakeAdapter


def test_gap_saves_recording_boundary_keeps_preview_and_excludes_cross_gap_model_window(tmp_path):
    class GapAdapter(FakeAdapter):
        sampling_rate=1000
        def mapping_snapshot(self):return {}
        def read_chunk(self,*args):
            self.reads+=1
            if self.reads==2:raise HuirenDataGap(7)
            if self.reads==4:service._stream_stop.set()
            return np.ones((32,250)),np.arange(250)/1000
    a=GapAdapter();a.connected=True;a.streaming=True
    service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));service._device_profile_id=HRCX_ID
    service._status='streaming';service._broadcast_eeg=True
    service._sync_recording_profile();service._recording_manager.start_manual()
    service._stream_loop()
    messages=service.drain_messages();gaps=[m for m in messages if m['path']=='/bci/eeg/gap']
    assert len(gaps)==1 and gaps[0]['payload']['missingSamples']==7
    assert service._source_samples==757
    assert a.is_connected() and service._status=='connected'
    assert not service._recording_manager.status()['recording']
    artifacts=[m['payload']['artifact'] for m in messages if m['path']=='/bci/recording/stopped']
    assert artifacts
    meta=json.loads(Path(artifacts[0]['filePath']).with_suffix('.segment.json').read_text())
    assert meta['sampleCount']==250
    assert all(m['path']!='/bci/device/error' for m in messages)


def test_real_sidecar_exits_on_parent_eof_without_requiring_stop_request(tmp_path):
    root=Path(__file__).resolve().parents[1]
    env={**os.environ,'PYTHONPATH':str(root),'BCI_SDK_MODE':'replay','BCI_LOG_DIR':str(tmp_path)}
    result=subprocess.run([sys.executable,str(root/'python_demo.py'),'stream'],input='',capture_output=True,text=True,env=env,timeout=10)
    assert result.returncode==0,result.stderr
    logs='\n'.join(p.read_text(errors='replace') for p in tmp_path.glob('*.log'))
    assert 'stdin EOF reached' in logs and 'BCI Python sidecar stopped' in logs
