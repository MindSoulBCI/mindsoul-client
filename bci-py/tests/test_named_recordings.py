import csv
import json
from pathlib import Path
import tempfile
import numpy as np
import pyedflib
from bci_py.bdf_recorder import RecordingManager
from bci_py.collection_archive import CollectionArchive
from bci_py.recording_catalog import RecordingCatalog
from bci_py.recording_names import recording_name


def manager(root):
    return RecordingManager(str(root),channel_names=['C3','CZ','C4'],sample_rate=100,samples_per_chunk=50)


def test_task_writes_readable_name_eeg_events_and_parameters_together():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);m=manager(root);a=CollectionArchive(m)
        s=a.start({'task':'chinese-text','recordingName':'被试甲_文字识别','metadata':{'subject_id':'被试甲','taskName':'文字识别'},'schedule':[{'trial':1}]})
        m.write_eeg(np.ones((3,50))*12.5)
        event={'markerId':'stim-1','markerType':'STIM_ONSET','trialId':1,'text':'台灯','meta':{'collectionSessionId':s['id']}}
        m.write_marker(s['startedAt']+500,json.dumps(event,ensure_ascii=False),event)
        a.record(event,True)
        m.write_eeg(np.ones((3,50))*12.5)
        done=a.finish({'sessionId':s['id'],'events':[{'trial':1,'valid':True}]})
        raw=Path(s['recordingFiles'][0]);folder=raw.parent
        assert '被试甲_文字识别' in raw.name
        assert Path(done['sessionPath'])==folder
        for name in ['session.json','events.jsonl','events.csv','schedule.csv','final_events.csv']:
            assert (folder/name).is_file()
        for suffix in ['.jsonl','.events.csv','.segment.json']:
            assert raw.with_suffix(suffix).is_file()
        with pyedflib.EdfReader(str(raw)) as r:
            onset,duration,descriptions=r.readAnnotations()
            assert len(descriptions)==1
            assert descriptions[0].startswith('E000001|STIM_ONSET')
            assert '台灯' in descriptions[0]
            assert abs(onset[0]-.5)<.03
            assert np.allclose(r.readSignal(0)[:100],12.5,atol=.2)
        with raw.with_suffix('.events.csv').open(encoding='utf-8-sig') as f:
            row=next(csv.DictReader(f))
            assert row['event_id']=='stim-1' and row['recording_file']==raw.name
            assert row['annotation']==descriptions[0] and row['event_number']=='1'
            assert abs(float(row['onset_seconds'])-.5)<.03
        recovered=CollectionArchive(m)
        assert recovered.listing()[0]['recordingName']=='被试甲_文字识别'
        assert recovered.finish({'sessionId':s['id']})['status']=='completed'
        assert Path(recovered.export(s['id'])['path']).exists()
        assert RecordingCatalog(root).list()[0]['recordingName']=='被试甲_文字识别'


def test_identical_names_never_overwrite_and_paths_stay_inside_root():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);m=manager(root);paths=[]
        for _ in range(2):
            start=m.start_manual(recording_name='P001_专注力')
            m.write_eeg(np.zeros((3,50)));m.stop_manual();paths.append(Path(start['filePath']))
        assert paths[0]!=paths[1] and all(p.exists() for p in paths)
        start=m.start_manual(recording_name='../../bad:name')
        m.write_eeg(np.zeros((3,50)));m.stop_manual()
        assert Path(start['filePath']).resolve().is_relative_to(root.resolve())
        assert recording_name(None,'P002','图像识别')=='P002_图像识别'


def test_task_recording_is_independent_of_running_operator_recording():
    with tempfile.TemporaryDirectory() as tmp:
        m=manager(Path(tmp));operator=m.start_manual(recording_name='操作员连续录制')['filePath'];a=CollectionArchive(m)
        s=a.start({'task':'attention','recordingName':'P003_专注力'})
        assert s['recordingFiles'][0]!=operator
        m.write_eeg(np.zeros((3,50)))
        a.finish({'sessionId':s['id']})
        assert m.is_manual_recording()
        assert not m.status()['activeTrainingSessions']
        assert Path(a.export(s['id'])['path']).exists()
        m.stop_manual()


def test_dense_embedded_events_roundtrip_without_long_json_truncation():
    with tempfile.TemporaryDirectory() as tmp:
        m=manager(Path(tmp));started=m.start_manual(recording_name='S04_密集事件')
        m.write_eeg(np.zeros((3,50)))
        for i in range(12):
            payload={'markerType':'STIM_ONSET','markerId':'trial-'+str(i),'text':'条件甲','phase':'start','meta':{'long_parameter':'参数'*100}}
            m.write_marker(started['startedAt']+i*20,json.dumps(payload,ensure_ascii=False),payload)
        m.write_eeg(np.zeros((3,50)));artifact=m.stop_manual()
        with pyedflib.EdfReader(artifact['filePath']) as r:
            _,_,annotations=r.readAnnotations()
            assert len(annotations)==12
            assert all(len(str(a).encode('utf-8'))<=40 for a in annotations)
        with Path(artifact['filePath']).with_suffix('.events.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
        assert [r['annotation'] for r in rows]==list(annotations)
        assert json.loads(rows[0]['payload_json'])['meta']['long_parameter']=='参数'*100
