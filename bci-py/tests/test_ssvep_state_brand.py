import json
import threading
import time
import zipfile
from pathlib import Path
import numpy as np
import pytest
from bci_py.local_ssvep import LocalSSVEP
from bci_py.project1_ssvep.classifier import BinarySSVEPClassifier


def acquire(e, frequency=12, **extra):
    fs=500;labels=['O1','OZ','O2'];rng=np.random.default_rng(11)
    if not e.signature or not e.last_received:e.push(rng.normal(size=(3,125)),labels,fs)
    def feed():
        for k in range(7):
            time.sleep(.02);t=(np.arange(125)+k*125)/fs
            sig=np.sin(2*np.pi*frequency*t)+.6*np.sin(2*np.pi*frequency*2*t)
            e.push(np.array([sig+.06*rng.normal(size=125) for _ in labels]),labels,fs)
    worker=threading.Thread(target=feed);worker.start()
    try:return e.classify(dict(freqs=[12,15],window_time=1,channels=labels,**extra),threading.Event())
    finally:worker.join()


def test_interrupt_keeps_committed_calibration_and_continues_same_archive(tmp_path):
    e=LocalSSVEP(tmp_path);e.source='huiren'
    acquire(e,calibrationLabel='A');model=e.model;archive=e.archive;generation=e.generation
    e.interrupt(7)
    assert e.model is model and e.archive==archive and not e.chunks
    assert e.model_key[5]==generation+1
    out=acquire(e,15,calibrationLabel='B')
    assert out['calibrationCounts']=={'A':1,'B':1} and e.archive==archive
    m=json.loads((archive/'session.json').read_text());assert [t['label'] for t in m['trials']]==['A','B']


def test_cancelled_update_does_not_mutate_committed_model_or_append_bad_trial(tmp_path,monkeypatch):
    e=LocalSSVEP(tmp_path);e.source='huiren';acquire(e,calibrationLabel='A')
    committed=e.model;old=BinarySSVEPClassifier.update
    def interrupted_update(candidate,trial,label):
        old(candidate,trial,label);e.interrupt()
    monkeypatch.setattr(BinarySSVEPClassifier,'update',interrupted_update)
    with pytest.raises(RuntimeError,match='取消'):acquire(e,15,calibrationLabel='B')
    assert e.model is committed and committed._class_counts==[1,0]
    m=json.loads((e.archive/'session.json').read_text());assert len(m['trials'])==1


def test_device_reset_still_discards_model(tmp_path):
    e=LocalSSVEP(tmp_path);acquire(e,calibrationLabel='A');e.clear()
    assert e.model is None and e.archive is None and e.signature is None


def test_test_target_never_changes_prediction_or_updates_calibration():
    a=acquire(LocalSSVEP(),decoder='fbcca',evaluationTarget='A')
    b=acquire(LocalSSVEP(),decoder='fbcca',evaluationTarget='B')
    np.testing.assert_allclose(a['scores'],b['scores'])
    assert a['label']==b['label']=='A'
    assert a['evaluationCorrect'] is True and b['evaluationCorrect'] is False
    assert not a['updated'] and a['adaptationTrials']==0


def test_export_contains_retained_calibration_and_unlabelled_recognition_raw(tmp_path):
    e=LocalSSVEP(tmp_path);e.source='huiren'
    acquire(e,calibrationLabel='A');acquire(e,15,calibrationLabel='B')
    before=e.model._class_counts.copy()
    result=acquire(e,15,decoder='fbcca',evaluationTarget='B')
    assert result['label']=='B' and result['evaluationCorrect'] and not result['updated']
    assert e.model._class_counts==before
    records=json.loads((e.archive/'recognition/windows.json').read_text())
    assert len(records)==1 and records[0]['result']['frequencyScores']
    file=e.export_calibration(e.archive.name)['filePath']
    with zipfile.ZipFile(file) as z:
        assert z.testzip() is None
        assert any(n.endswith('recognition/windows.json') for n in z.namelist())
        assert len([n for n in z.namelist() if n.endswith('.npz')])==3


def test_original_brand_asset_is_reused_and_windows_icon_is_regenerated():
    from PIL import Image
    root=Path(__file__).resolve().parents[2]
    assert (root/'public/bci-web/mindsoul-logo.png').read_bytes()==(root/'src/assets/mindsoul-logo.png').read_bytes()
    html=(root/'public/bci-web/index.html').read_text()
    assert 'src="./mindsoul-logo.png"' in html and 'brand-mark">M</span>' not in html
    with Image.open(root/'src-tauri/icons/icon.ico') as icon:
        assert (256,256) in icon.ico.sizes()
        x=np.array(icon.convert('RGBA'));visible=x[:,:,3]>128
        assert np.median(x[:,:,2][visible])>np.median(x[:,:,0][visible])
