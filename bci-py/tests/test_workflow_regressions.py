import csv
import io
import json
import time
import zipfile
import numpy as np
import pyedflib
from bci_py.mi_workbench import MIWorkbench
from bci_py.bdf_recorder import RecordingManager


def test_pause_keeps_actual_bdf_recording_and_events_aligned(tmp_path):
    manager=RecordingManager(str(tmp_path/'recordings'),channel_names=['C3','CZ','C4'],sample_rate=300,samples_per_chunk=75)
    w=MIWorkbench(str(tmp_path),manager)
    x=np.tile(np.sin(np.arange(75)/300*2*np.pi*10)*10,(3,1))
    w.push(x,['C3','CZ','C4'],300)
    try:
        w.start(dict(subject='P001',blocks=3,perClass=3,channels=['C3','CZ','C4']),'huiren')
        w.next_trial();w.present('imagery');label=w.current['label']
        w.push(x,['C3','CZ','C4'],300);manager.write_eeg(x)
        w.pause()
        for _ in range(4):
            w.push(x,['C3','CZ','C4'],300);manager.write_eeg(x)
        assert manager.is_training_recording(w.recording_session)
        w.resume();w.stop()
        a=w.session['artifacts'][0]
        with pyedflib.EdfReader(a['filePath']) as reader:
            assert reader.getNSamples()[0]==375
            onset,_,annotations=reader.readAnnotations()
            assert 'MI:task:'+label in annotations
            pause=annotations.tolist().index('MI:pause')
            assert abs(onset[pause]-.25)<1e-4
        rows=list(csv.DictReader(io.StringIO(w.events_tsv()),delimiter='\t'))
        pauses=[r for r in rows if r['trial_type']=='pause']
        assert float(pauses[0]['duration'])==1.
        assert any(r['trial_type']=='task' and r['value']==label for r in rows)
        with zipfile.ZipFile(w.export()['filePath']) as z:
            assert 'session/events.tsv' in z.namelist()
    finally:
        w.shutdown.set()
        if w.active:w.stop()


def test_data_gap_splits_files_and_requeues_trial_without_ending_task(tmp_path):
    manager=RecordingManager(str(tmp_path/'recordings'),channel_names=['C3','CZ','C4'],sample_rate=300,samples_per_chunk=75)
    w=MIWorkbench(str(tmp_path),manager)
    x=np.tile(np.sin(np.arange(75)/300*2*np.pi*10)*10,(3,1))
    w.push(x,['C3','CZ','C4'],300)
    try:
        w.start(dict(subject='P001',blocks=3,perClass=3,channels=['C3','CZ','C4']),'huiren')
        w.next_trial();w.present('imagery');ident=w.current['id'];label=w.current['label']
        w.push(x,['C3','CZ','C4'],300);manager.write_eeg(x)
        before=w.total
        w.data_gap(7)
        assert w.active and w.paused and w.total==before+7
        assert len(w.session['artifacts'])==1
        assert w.session['artifacts'][0]['missingSamplesAfter']==7
        assert manager.is_training_recording(w.recording_session)
        assert not next(t for t in w.session['trials'] if t['id']==ident)['accepted']
        for _ in range(2):w.push(x,['C3','CZ','C4'],300);manager.write_eeg(x)
        w.resume();assert w.next_trial()['current']['label']==label
        w.stop()
        assert len(w.session['artifacts'])==2
        lengths=[]
        for a in w.session['artifacts']:
            with pyedflib.EdfReader(a['filePath']) as r:lengths.append(r.getNSamples()[0])
        assert lengths==[75,150]
        rows=[json.loads(r) for r in (w.folder/'events.jsonl').read_text().splitlines()]
        assert next(r for r in rows if r['type']=='data_gap')['missingSamples']==7
    finally:
        w.shutdown.set()
        if w.active:w.stop()


def test_ssvep_rejects_single_target_supervised_updates():
    from bci_py.local_ssvep import LocalSSVEP
    import threading
    import pytest
    with pytest.raises(ValueError,match='单目标'):
        LocalSSVEP().classify({'calibrationLabel':'A','presentationMode':'single_check'},threading.Event())


def test_ssvep_undo_rebuilds_model_and_preserves_rejected_raw(tmp_path):
    from bci_py.local_ssvep import LocalSSVEP
    import threading
    e=LocalSSVEP(tmp_path);e.source='huiren'
    labels=['O1','OZ','O2'];rate=500
    t=np.arange(570)/rate
    raw=np.array([np.sin(2*np.pi*12*t+i*.1) for i in range(3)])
    layout={'screenWidthCm':53.1,'viewingDistanceCm':60.,'targetAngle':4.,'separationAngle':20.}
    e._save_trial(raw,labels,[0,1,2],labels,rate,(12.,15.),1.,60.,'A',[1.,0.],layout)
    saved=e.archive;old_manifest=json.loads((saved/'session.json').read_text());old_file=saved/old_manifest['trials'][0]['file']
    e.push(raw[:,:125],labels,rate)
    payload={'freqs':[12,15],'window_time':1,'channels':labels,'refreshRate':60,'stimulusLayout':layout,'undoLast':True}
    r=e.restore(saved.name,payload,e.source)
    assert r['counts']=={'A':0,'B':0} and r['adaptationTrials']==0
    manifest=json.loads((saved/'session.json').read_text())
    assert manifest['trials']==[] and len(manifest['excludedTrials'])==1 and old_file.exists()
    # Adding the next trial cannot overwrite the rejected raw evidence.
    e._save_trial(raw*2,labels,[0,1,2],labels,rate,(12.,15.),1.,60.,'B',[0.,1.],layout)
    manifest=json.loads((saved/'session.json').read_text())
    assert manifest['trials'][0]['file']!=old_file.name
    with np.load(old_file) as r:np.testing.assert_array_equal(r['eeg'],raw)


def test_service_keeps_mi_session_alive_across_huiren_gap(tmp_path):
    from bci_py.service import RealSidecarService
    from bci_py.huiren_protocol import HRCX_ID,HuirenDataGap
    from test_service import FakeAdapter
    class Adapter(FakeAdapter):
        sampling_rate=1000
        channel_labels=['C3','CZ','C4']+[f'CH{i:02d}' for i in range(4,33)]
        def mapping_snapshot(self):return {}
        def read_chunk(self,*args):
            self.reads+=1
            if self.reads==2:
                w=service._mi_workbench
                w.start(dict(subject='P001',blocks=3,perClass=3,channels=['C3','CZ','C4']),'huiren')
                w.next_trial();w.present('imagery')
            if self.reads==3:raise HuirenDataGap(7)
            if self.reads==5:service._stream_stop.set()
            return np.ones((32,250)),np.arange(250)/1000
    a=Adapter();a.connected=True;a.streaming=True
    service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));service._device_profile_id=HRCX_ID
    service._status='streaming';service._broadcast_eeg=True;service._sync_recording_profile()
    try:
        service._stream_loop()
        gap=next(m['payload'] for m in service.drain_messages() if m['path']=='/bci/eeg/gap')
        assert gap['miTaskContinues'] and gap['miStatus']['active'] and gap['miStatus']['paused']
        assert gap['recordingStatus']['recording']
        assert len(service._mi_workbench.session['artifacts'])==2
    finally:
        service._mi_workbench.shutdown.set()
        if service._mi_workbench.active:service._mi_workbench.stop()
