import time,threading
from types import SimpleNamespace
import numpy as np
import pytest
from bci_py.attention_inference import predict_window

def service(rate=512,labels=('Fp1','C3')):
    t=np.arange(rate*5)/rate
    row=np.sin(2*np.pi*10*t)+.3*np.sin(2*np.pi*18*t)
    return SimpleNamespace(_mi_workbench=SimpleNamespace(lock=threading.RLock(),rate=rate,ring=[np.stack([row,row*.3])],labels=list(labels),last_data_at=time.monotonic()),_data_source=lambda:'huiren')

@pytest.mark.parametrize('rate',[250,512,1000])
def test_real_single_channel_window(rate):
    r=predict_window(service(rate),{'id':'window-1','payload':{'channel':'Fp1'}})
    assert r['valid'] and 0<=r['score']<=100
    assert r['sourceSampleCount']==rate*4
    assert r['model_input_usage']['channelCount']==1
    assert r['model_input_usage']['validSamples']==2048
    assert r['model_input_usage']['samplingRateHz']==512
    assert r['resampled']==(rate!=512)

def test_missing_electrode_is_not_substituted():
    with pytest.raises(ValueError,match='未连接'):predict_window(service(),{'id':'w','payload':{'channel':'Fz'}})

def test_flat_window_is_invalid_and_not_billed():
    s=service();s._mi_workbench.ring=[np.ones((2,512*5))]
    r=predict_window(s,{'id':'w','payload':{'channel':'Fp1'}})
    assert not r['valid'] and 'model_input_usage' not in r

def test_stale_source_rejected():
    s=service();s._mi_workbench.last_data_at-=10
    with pytest.raises(ValueError,match='中断'):predict_window(s,{'id':'w','payload':{'channel':'Fp1'}})

def test_web_window_is_unfiltered_and_has_no_consumption_metadata():
    from bci_py.attention_inference import raw_window
    s=service(1000)
    expected=s._mi_workbench.ring[0][0,-4000:].copy()
    r=raw_window(s,{'channel':'Fp1'})
    np.testing.assert_array_equal(r['samples'],expected)
    assert r['representation']=='raw_before_display_filters'
    assert 'model_input_usage' not in r
    assert r['sourceType']=='live_eeg'
