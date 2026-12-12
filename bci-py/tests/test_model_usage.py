import io
import json
import time
from unittest.mock import patch
from types import SimpleNamespace
import threading
import numpy as np
import pyedflib
import pytest
from bci_py.model_usage import input_usage
from bci_py.remote_models import FACED_CHANNELS, predict_window

@pytest.mark.parametrize('channels,rate,samples',[(0,1000,4000),(32,float('nan'),4000),(32,0,4000),(32,1000,0)])
def test_invalid_usage_never_creates_zero_receipt(channels,rate,samples):
    with pytest.raises(ValueError):input_usage('test','MI',channels,rate,samples,'device')

def test_uses_actual_input_metadata_and_source():
    u=input_usage('window-1','MI',3,1000,3500,'huiren')
    assert u==dict(requestId='window-1',taskType='MI',channelCount=3,samplingRateHz=1000.,validSamples=3500,sourceType='live_eeg')
    assert input_usage('x','MI',3,1000,3500,'offline_replay')['sourceType']=='offline_replay'
    assert input_usage('x','MI',3,1000,3500,'synthetic_demo')['sourceType']=='simulator'

class Reply(io.BytesIO):
    def __enter__(self):return self
    def __exit__(self,*a):self.close()

def service(stale=False):
    rate=250
    w=SimpleNamespace(lock=threading.RLock(),rate=rate,ring=[np.array([np.sin(np.arange(8000)*.2)*10,np.cos(np.arange(8000)*.15)*10])],labels=['C3','C4'],last_data_at=time.monotonic()-(5 if stale else 0))
    return SimpleNamespace(_mi_workbench=w,_data_source=lambda:'huiren')

def test_remote_model_sends_raw_bdf_and_reports_actual_window(tmp_path):
    source = service()
    workbench = source._mi_workbench
    # The live device can supply a wider montage in its own order.
    workbench.labels = ['Fpz', *reversed(FACED_CHANNELS)]
    t = np.arange(8000) / workbench.rate
    workbench.ring = [np.stack([np.zeros_like(t), *(
        (index + 1) * np.sin(2 * np.pi * 10 * t) for index in range(len(FACED_CHANNELS))
    )])]
    observed = []

    def urlopen(request, **kwargs):
        observed.append(request)
        return Reply(json.dumps({'status': 'success', 'label': 'neutral'}).encode())

    with patch('urllib.request.urlopen', urlopen):
        result = predict_window(source, {'id': 'real-window', 'payload': {'taskType': 'EMOTION', 'windowSeconds': 30}})

    assert result['model_input_usage']['validSamples'] == 7500
    assert result['model_input_usage']['channelCount'] == 30
    assert result['input_channel_labels'] == FACED_CHANNELS
    assert result['input_source'] == 'current_device'

    request = observed[0]
    boundary = request.get_header('Content-type').split('boundary=', 1)[1].encode()
    file_part = request.data.split(b'filename="input.bdf"', 1)[1]
    bdf_bytes = file_part.split(b'\r\n\r\n', 1)[1].rsplit(b'\r\n--' + boundary + b'--', 1)[0]
    path = tmp_path / 'emotion.bdf'
    path.write_bytes(bdf_bytes)
    with pyedflib.EdfReader(str(path)) as reader:
        assert reader.getSignalLabels() == FACED_CHANNELS
        assert reader.getSampleFrequency(0) == 250
        assert reader.getNSamples().tolist() == [7500] * 30
        np.testing.assert_allclose(reader.readSignal(0), workbench.ring[0][-1, -7500:], atol=.11)

def test_stale_stream_never_calls_remote_model():
    with patch('urllib.request.urlopen') as call:
        with pytest.raises(ValueError,match='中断'):predict_window(service(True),{'id':'x','payload':{'taskType':'EMOTION','windowSeconds':30}})
        call.assert_not_called()

@pytest.mark.parametrize('mode', ['test', 'meter'])
def test_accounting_failure_cannot_hide_a_successful_prediction(mode):
    from bci_py.service import RealSidecarService
    fake = SimpleNamespace(
        _handle_request=lambda request: ({'kind':'response','payload':{'label':'right'}}, [], False),
        _adapter_signal_profile=lambda: (_ for _ in ()).throw(ValueError('metadata unavailable')))
    response, _, _ = RealSidecarService.handle_request(fake, {'id':'prediction', 'path':'/bci/mi/workbench/predict', 'payload':{'usageMode':mode}})
    assert response['payload']['label'] == 'right'
    if mode == 'test':
        assert 'model_input_usage' not in response['payload']
    else:
        assert response['payload']['model_input_usage']['usageMode'] == 'meter'
        assert response['payload']['model_usage_warning'] == 'metadata unavailable'

@pytest.mark.parametrize('calibration', ['A', 'B', None])
def test_ssvep_calibration_and_prediction_emit_metering_metadata(calibration):
    from bci_py.service import RealSidecarService
    fake = SimpleNamespace(
        _handle_request=lambda request: ({'kind':'response','payload':{'channels':['O1','OZ','O2'],'samplingRate':500,'windowTime':3,'calibrationTarget':calibration,'updated':bool(calibration)}},[],False),
        _adapter_signal_profile=lambda: (['O1','OZ','O2'],500,None),_data_source=lambda:'offline_replay')
    response, _, _ = RealSidecarService.handle_request(fake, {'id':'ssvep-window','path':'/xr/ssvep/classify','payload':{'usageMode':'meter'}})
    usage=response['payload']['model_input_usage']
    assert usage['taskType']=='SSVEP' and usage['channelCount']==3 and usage['validSamples']==1500
    assert usage['sourceType']=='offline_replay' and usage['usageMode']=='meter'

def test_text_npz_uses_real_electrode_order_and_training_window():
    from bci_py.remote_models import TEXT_CHANNELS
    s=service();w=s._mi_workbench;w.rate=1000;w.labels=list(reversed(TEXT_CHANNELS))
    t=np.arange(5000)/1000
    w.ring=[np.stack([np.sin(2*np.pi*10*t)*(i+1) for i in range(32)])]
    observed=[]
    def urlopen(req,**kwargs):
        observed.append(req)
        return Reply(json.dumps({'status':'success'}).encode())
    with patch('urllib.request.urlopen',urlopen):
        r=predict_window(s,{'id':'text-window','payload':{'taskType':'EEG_TEXT','windowSeconds':10}})
    body=observed[0].data
    assert b'filename="input.npz"' in body
    # ZIP ignores the short MIME trailer; decode the actual file to check orientation.
    with np.load(io.BytesIO(body[body.index(b'PK\x03\x04'):]),allow_pickle=False) as z:
        assert z['eeg'].shape==(32,3302)
        assert list(z['channel_names'])==TEXT_CHANNELS
        assert z['sample_rate_hz']==1000
        assert np.max(np.abs(z['eeg'][0]))>30
    assert r['model_input_usage']['validSamples']==3302
