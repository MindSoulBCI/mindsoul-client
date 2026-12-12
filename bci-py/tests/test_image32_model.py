import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import numpy as np
import pytest

from bci_py import image32, remote_models


def live_source():
    labels = [n for n in image32.CHANNELS[::-1] if n != 'Fz'] + ['AUX']
    samples = np.arange(3000) / 1000
    signal = np.stack([20 * np.sin(2*np.pi*(index+4)*samples) for index in range(len(labels))])
    wb = SimpleNamespace(lock=threading.RLock(), rate=1000, ring=[signal[:,:2000]], total=2000,
                         intent_generation=1, last_data_at=time.monotonic(), labels=labels)
    service = SimpleNamespace(_mi_workbench=wb, _data_source=lambda: 'neuracle_neusenw')
    return service,signal


def test_image32_live_json_health_and_sample(monkeypatch):
    sent = []
    candidates=[{'sample_index':8,'score':.4,'stimulus_image_url':'/eeg-image/stimulus/8'}]

    class ModelHandler(BaseHTTPRequestHandler):
        def respond(self, data):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            assert self.path == '/model-api/image32/health'
            assert self.headers.get('X-API-Key') == 'fictional-test-key'
            self.respond({'status':'ok','model_loaded':True})

        def do_POST(self):
            assert self.headers.get('X-API-Key') == 'fictional-test-key'
            raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            sent.append((self.path, json.loads(raw) if raw else None))
            self.respond({'status':'ok','model':'atms32_closedset_v1','confidence_calibrated':False,'candidates':candidates})

    with ThreadingHTTPServer(('127.0.0.1', 0), ModelHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Force the gateway branch while using an isolated local test listener.
            monkeypatch.setattr(image32,'_endpoint',lambda: (f'http://127.0.0.1:{server.server_port}/model-api/image32',False))
            monkeypatch.setenv("EEG_IMAGE32_API_KEY","fictional-test-key")
            monkeypatch.setenv("EEG_IMAGE32_TRUSTED_VPN","1")
            monkeypatch.setenv("EEG_IMAGE32_INPUT_UNIT","V")
            assert remote_models.model_status('EEG_IMAGE', 'local32')['connected']
            assert image32.sample()['imageInputMode']=='server_sample'
            source, signal = live_source()
            wb = source._mi_workbench

            def supply_fresh_eeg():
                with wb.lock:
                    wb.ring.append(signal[:,2000:])
                    wb.total=3000
                    wb.last_data_at=time.monotonic()

            timer=threading.Timer(.12,supply_fresh_eeg)
            timer.start()
            try:
                result = remote_models.predict_window(source, {'id':'live', 'payload': {'taskType':'EEG_IMAGE','imageVariant':'local32'}})
            finally:
                timer.join()
        finally:
            server.shutdown()
            thread.join()

    assert result['imageInputMode']=='live_window' and result['eegSource']=='neuracle_neusenw'
    assert result['imageWindow']['sampleStart']==2000 and result['imageWindow']['sampleEnd']==3000
    assert result['candidates']==candidates
    assert sent[0]==('/model-api/image32/predict/sample/0',None)
    path,payload=sent[1]
    assert path=='/model-api/image32/predict'
    assert payload['preprocessed'] is True and payload['sampling_rate_hz']==250
    assert payload['channel_names']==image32.CHANNELS
    assert np.shape(payload['eeg'])==(32,250)
    assert payload['eeg'][5]==[0]*250
    first_peak=np.abs(np.fft.rfft(payload['eeg'][0])).argmax()
    assert first_peak==34


def test_missing_real_electrode_is_rejected(monkeypatch):
    monkeypatch.setenv("EEG_IMAGE32_BASE_URL", "http://127.0.0.1:18021/image32")
    source,_=live_source()
    source._mi_workbench.labels.remove('Oz')
    with pytest.raises(ValueError,match='Oz'):
        image32.predict(source)


def test_missing_key_blocks_public_gateway_before_request(monkeypatch):
    monkeypatch.delenv('EEG_IMAGE32_BASE_URL',raising=False)
    monkeypatch.delenv('EEG_IMAGE32_API_KEY',raising=False)
    assert "EEG_IMAGE32_API_KEY" in image32.status()["message"]
