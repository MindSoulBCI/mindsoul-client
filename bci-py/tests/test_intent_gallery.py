import time
from collections import deque
from types import SimpleNamespace
from threading import RLock
import numpy as np
import pytest
from bci_py.intent_gallery import IntentGallery, IDS, features, fit, match


def fixture(tmp_path):
    w=SimpleNamespace(lock=RLock(), rate=128, labels=['C3','C4'], total=0, ring=deque(), last_data_at=time.monotonic(), intent_generation=0)
    service=SimpleNamespace(_mi_workbench=w, _device_profile_id='test', _device_config={}, _recording_manager=SimpleNamespace(base_dir=str(tmp_path)), _collection_archive=SimpleNamespace(active={'id':'session','task':'intent-gallery'}), _data_source=lambda:'live_eeg')
    return IntentGallery(service),w


def arm_capture(g,w,run,trial,target,action='capture'):
    p=dict(runId=run,trial=trial,target=target)
    g.handle('arm',p,'arm')
    x=np.vstack([np.sin(np.arange(128)/128*np.pi*target),np.cos(np.arange(128)/128*np.pi*target)])
    w.ring.append(x);w.total+=128;w.last_data_at=time.monotonic()
    return g.handle(action,p,'capture-'+str(trial))


def test_calibrate_independent_test_and_profile(tmp_path):
    g,w=fixture(tmp_path)
    rid=g.handle('begin',{'subject':'P001','mode':'calibrate'},'a')['runId']
    for t,k in enumerate(IDS*2):assert arm_capture(g,w,rid,t,k)['ready']
    result=g.handle('train',{'runId':rid,'name':'中文模板'},'train')
    assert result['trials']==8 and result['model_input_usage']['validSamples']==1024
    assert g.handle('list',{},'l')['profiles'][0]['name']=='中文模板'
    rid=g.handle('begin',{'subject':'P001','mode':'test','profileId':result['profileId']},'b')['runId']
    prediction=arm_capture(g,w,rid,1,26,'predict')
    assert prediction['prediction']==26 and prediction['model_input_usage']['validSamples']==128
    assert g.run['matrix']==[]
    with pytest.raises(ValueError):g.handle('begin',{'subject':'P002','mode':'test','profileId':result['profileId']},'b')


def test_window_rejects_gaps_stale_and_duplicates(tmp_path):
    g,w=fixture(tmp_path);rid=g.handle('begin',{'subject':'P001','mode':'calibrate'},'a')['runId']
    p={'runId':rid,'trial':1,'target':26};g.handle('arm',p,'a');assert g.handle('capture',p,'b')=={'ready':False}
    w.intent_generation+=1
    with pytest.raises(ValueError,match='中断'):g.handle('capture',p,'b')
    assert arm_capture(g,w,rid,2,95)['ready']
    with pytest.raises(ValueError):g.handle('arm',{'runId':rid,'trial':2,'target':95},'a')
    w.last_data_at=time.monotonic()-3
    with pytest.raises(ValueError):g.handle('arm',{'runId':rid,'trial':3,'target':95},'a')


def test_invalid_and_ambiguous_inputs():
    with pytest.raises(ValueError):features(np.full((2,128),np.nan))
    with pytest.raises(ValueError):fit([np.zeros(16)],[26],IDS)
    r=match(np.zeros(16),np.zeros(16),np.ones(16),np.zeros((4,16)),IDS)
    assert r['prediction'] is None
