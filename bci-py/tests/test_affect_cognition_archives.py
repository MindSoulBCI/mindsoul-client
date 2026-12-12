import csv
import io
import json
from pathlib import Path
import zipfile
import numpy as np
import pyedflib
import pytest
from bci_py.bdf_recorder import RecordingManager
from bci_py.collection_archive import CollectionArchive


@pytest.mark.parametrize('task,label,rows',[
    ('cognitive-nback','认知N-back采集',[{'type':'DIGIT_ONSET','digit':5,'n':0,'expected_key':'f'}, {'type':'RESPONSE','key':'f','rt_ms':300,'accepted':True}, {'type':'RATING_RESPONSE','effort':6,'complete':True}]),
    ('emotion-video','情绪视频采集',[{'type':'VIDEO_ONSET','stimulus_id':'VID_508'}, {'type':'VIDEO_COMPLETE','duration_s':44.3}, {'type':'RATING_RESPONSE','valence':8,'arousal':6,'complete':True}]),
])
def test_new_protocol_raw_eeg_and_events_export_together(tmp_path,task,label,rows):
    manager=RecordingManager(str(tmp_path),channel_names=['C3','CZ','C4'],sample_rate=128,samples_per_chunk=128)
    archive=CollectionArchive(manager)
    session=archive.start({'task':task,'metadata':{'subject_id':'S001','taskName':label,'mode':'formal'},'schedule':[{'trial_id':1,'condition':task}]})
    manager.write_eeg(np.ones((3,128))*12.5)
    for i,row in enumerate(rows):
        marker={'markerId':'event-'+str(i),'markerType':row['type'],'trialId':1,'meta':{'collectionSessionId':session['id'],**row}}
        manager.write_marker(session['startedAt']+200+i*200,json.dumps(marker,ensure_ascii=False),marker)
        archive.record(marker,True)
    archive.finish({'sessionId':session['id'],'status':'completed','summary':{'task':task},'events':rows})
    raw=Path(session['recordingFiles'][0])
    with pyedflib.EdfReader(str(raw)) as reader:
        assert reader.signals_in_file==3
        assert np.allclose(reader.readSignal(0)[:128],12.5,atol=.2)
        assert len(reader.readAnnotations()[0])==3
    with zipfile.ZipFile(archive.export(session['id'])['path']) as z:
        final=list(csv.DictReader(io.StringIO(z.read('final_events.csv').decode('utf-8-sig'))))
        assert len(final)==3
        assert final[-1]['type']=='RATING_RESPONSE'
        if task=='cognitive-nback':
            assert final[1]['rt_ms']=='300' and final[-1]['effort']=='6'
        else:
            assert final[0]['stimulus_id']=='VID_508' and final[-1]['valence']=='8'
        assert any(n.endswith('.bdf') for n in z.namelist())
