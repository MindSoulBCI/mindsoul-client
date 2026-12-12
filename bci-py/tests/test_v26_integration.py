from pathlib import Path
import json, time
import numpy as np
import pytest
from bci_py import mi_v26_runtime as v26
from bci_py.mi_workbench import MIWorkbench


def test_frozen_v26_matches_original_on_real_eeg_fixture():
    f=np.load(Path(__file__).parent/'fixtures/v26_original_reference.npz')
    p=v26.base_predict(f['x'],f['ea'])
    np.testing.assert_allclose(p,f['p'],atol=2e-5,rtol=2e-5)
    assert p.shape==(4,4)


def test_preprocessing_reorders_actual_electrodes_and_uses_volts():
    rate=1000;t=np.arange(4000)/rate
    x=np.array([np.sin(2*np.pi*(9+i*.2)*t)*10+i for i in range(32)])
    out=v26.preprocess(x,v26.CHANNELS,rate)
    rev=v26.preprocess(x[::-1],v26.CHANNELS[::-1],rate)
    assert out.shape==(32,280)
    assert np.max(np.abs(out))<1e-3
    np.testing.assert_allclose(out,rev)
    with pytest.raises(ValueError,match='缺少'):v26.validate_channels(['C3','CZ','C4'])


def test_v26_adaptation_keeps_ea_and_validation_disjoint(tmp_path,monkeypatch):
    rows=[]
    for block in range(4):
        for label in v26.LABELS:
            for j in range(10):
                ident=f'{block}-{label}-{j}';np.savez(tmp_path/(ident+'.npz'),eeg=np.ones((32,400))*v26.LABELS.index(label))
                rows.append(dict(id=ident,file=ident+'.npz',block=block,label=label,accepted=True,quality={'valid':True}))
    monkeypatch.setattr(v26,'preprocess',lambda x,*a,**kw:np.full((32,280),x[0,0],np.float32))
    monkeypatch.setattr(v26,'aligned',lambda x:np.eye(32))
    def score(x,w):
        p=np.full((len(x),4),.05)
        for i,item in enumerate(x):p[i,int(item[0,0])]=.85
        return p
    monkeypatch.setattr(v26,'base_predict',score)
    manifest=dict(trials=rows,config=dict(blocks=4,subject='test',ptpLimit=200),channelLabels=v26.CHANNELS,samplingRate=100,id='unit',revision=0,source='huiren_eegpro32')
    file,meta=v26.train_dataset(tmp_path,manifest);r=meta['report']
    assert len(r['eaTrialIds'])==20
    assert not set(r['eaTrialIds'])&set(r['trainTrialIds'])
    assert not set(r['testTrialIds'])&(set(r['eaTrialIds'])|set(r['trainTrialIds']))
    assert all(s.startswith('3-') for s in r['testTrialIds'])
    assert r['accuracy']==1
    assert Path(file).is_file()


def test_named_ssvep_archive_roundtrip(tmp_path):
    from bci_py.local_ssvep import LocalSSVEP
    s=LocalSSVEP(tmp_path);s.source='huiren_eegpro32';s.reset_model('P003 晚间')
    s._save_trial(np.zeros((3,3140)),['O1','OZ','O2'],[0,1,2],['O1','OZ','O2'],1000,(12,15),3,60,'A',[0,0],{})
    assert s.list_calibrations()[0]['name']=='P003 晚间'
    with pytest.raises(ValueError):s.reset_model(' ')


def test_v26_warmup_cancels_on_gap(tmp_path):
    class Recorder:pass
    w=MIWorkbench(tmp_path,Recorder())
    w.push(np.ones((32,1000)),v26.CHANNELS,1000)
    state=w.prepare_v26('huiren_eegpro32')
    assert state['job']['state']=='running'
    w.data_gap(10)
    assert w.job['state']=='error'
    assert w.model is None
    w.shutdown.set()
