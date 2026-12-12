import io,json,time,threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pytest
from bci_py.mi_workbench import MIWorkbench
from bci_py import mi_nine_runtime as nine
from bci_py.acquisition_monitor import AcquisitionMonitor
from bci_py.local_ssvep import LocalSSVEP
from bci_py.display_names import display_name

class Recorder:
    def start_training(self,*a,**kwargs):return {'filePath':'test.bdf'}
    def stop_training(self,*a):return {'filePath':'','sessionId':'test'}
    def write_marker(self,*a):pass

def signal(channels,seconds=4,rate=250,seed=0):
    rng=np.random.default_rng(seed);t=np.arange(round(seconds*rate))/rate
    return np.array([8*np.sin(2*np.pi*(8+i*.3)*t)+rng.normal(0,.3,len(t)) for i in range(channels)])

@pytest.mark.parametrize('engine,expected,categories', [('nine',9,['left','right','feet','rest']),('atcnet',22,['left','right','feet'])])
def test_collection_uses_selected_model_channels_classes_and_timing(tmp_path,engine,expected,categories):
    from bci_py.mi_atcnet_runtime import CHANNELS as atc_channels
    channels=nine.CHANNELS if engine=='nine' else atc_channels
    w=MIWorkbench(tmp_path,Recorder())
    try:
        w.push(signal(expected),channels,250)
        state=w.start(dict(subject='中文被试',engine=engine,blocks=3,perClass=6), 'huiren')
        assert state['session']['classes']==categories
        assert state['session']['config']['channels']==channels
        assert state['session']['config']['durations']['imagery']==4
        assert len(w.queue)==3*6*len(categories)
        if engine=='atcnet':
            w.next_trial();w.mark('cue')
            with pytest.raises(ValueError,match='四秒'):w.present('imagery')
            w.current['cueAt']-=4;w.present('imagery')
            assert json.loads((w.folder/'events.jsonl').read_text(encoding='utf-8').splitlines()[-2])['type']=='cue'
    finally:
        if w.active:w.stop()
        w.shutdown.set()

def test_channel_requirements_never_fill_or_relabel_missing_electrodes():
    from bci_py import mi_atcnet_runtime as atc
    with pytest.raises(ValueError,match='22'):atc.validate_channels(nine.CHANNELS)
    with pytest.raises(ValueError,match='九通道'):nine.validate_channels(['C3','CZ','C4'])

def test_nine_weights_match_supplied_numerical_reference():
    from bci_py.mi_v26.predictor import Predictor
    folder=Path(__file__).parents[1]/'bci_py/mi_nine'
    with np.load(folder/'inference_reference.npz',allow_pickle=False) as f:x=f['x'];expected=f['p']
    actual=Predictor(folder).predict_aligned(x)
    np.testing.assert_allclose(actual,expected,atol=2e-5,rtol=1e-5)

def test_nine_warmup_and_online_path_use_nine_channel_input(tmp_path):
    w=MIWorkbench(tmp_path,Recorder())
    try:
        w.push(signal(9),nine.CHANNELS,250);w.prepare_v26('huiren',engine='nine')
        w.push(signal(9,70),nine.CHANNELS,250)
        end=time.monotonic()+25
        while w.job['state']=='running' and time.monotonic()<end:time.sleep(.02)
        assert w.job['state']=='done',w.job
        assert w.model_meta['engine']=='nine' and len(w.model_meta['channels'])==9
        w.push(signal(9),nine.CHANNELS,250)
        prediction=w.predict(.25)
        assert prediction['classes']==nine.LABELS and len(prediction['scores'])==4
    finally:w.shutdown.set()

def test_atcnet_exact_preprocessing_mapping_and_named_checkpoint_roundtrip(tmp_path):
    from bci_py import mi_atcnet_runtime as atc
    model=atc.client();raw=signal(22)
    first=atc.predict(model,raw,atc.CHANNELS,250)
    original=model.predict(raw,model.runtime.channel_names,250)
    assert first['probabilities']==original['probabilities']
    assert first['predicted_name'] in ['left_hand','right_hand','feet']
    assert 'rest' not in first['probabilities']
    path=tmp_path/'中文个体模型.pt';model.save_calibration(path);restored=atc.client(path)
    assert atc.predict(restored,raw,atc.CHANNELS,250)['probabilities']==first['probabilities']
    with pytest.raises(ValueError,match='four seconds'):atc.predict(model,raw[:,:900],atc.CHANNELS,250)

def test_atcnet_finetuning_saves_model_and_keeps_validation_disjoint(tmp_path):
    from bci_py import mi_atcnet_runtime as atc
    trials=[]
    for block,n in [(0,3),(1,3),(2,5)]:
        for cls,label in enumerate(atc.LABELS):
            for i in range(n):
                ident=f'{block}-{label}-{i}';np.savez_compressed(tmp_path/(ident+'.npz'),eeg=signal(22,seed=100*block+10*cls+i))
                trials.append(dict(id=ident,file=ident+'.npz',block=block,label=label,accepted=True,quality={'valid':True}))
    manifest=dict(id='test-atc',revision=0,config=dict(subject='P001中文',blocks=3,ptpLimit=200),trials=trials,channelLabels=atc.CHANNELS,samplingRate=250,source='huiren')
    file,meta=atc.train_dataset(tmp_path,manifest)
    assert set(meta['report']['trainTrialIds']).isdisjoint(meta['report']['testTrialIds'])
    assert len(meta['report']['testTrialIds'])==15 and meta['labels']==atc.LABELS
    assert Path(file).is_file() and (tmp_path/meta['checkpoint']).is_file()
    restored=atc.client(tmp_path/meta['checkpoint']);assert len(atc.predict(restored,signal(22),atc.CHANNELS,250)['probabilities'])==3

def test_names_roundtrip_utf8_on_windows_style_stdio(monkeypatch):
    from bci_py.runtime import configure_stdio
    name='校准一 · 九通道模型'
    inp=io.TextIOWrapper(io.BytesIO(json.dumps({'name':name},ensure_ascii=False).encode('utf-8')),encoding='gbk')
    output=io.BytesIO();out=io.TextIOWrapper(output,encoding='gbk');err=io.TextIOWrapper(io.BytesIO(),encoding='gbk')
    monkeypatch.setattr('sys.stdin',inp);monkeypatch.setattr('sys.stdout',out);monkeypatch.setattr('sys.stderr',err)
    configure_stdio();assert json.load(inp)['name']==name
    out.write(json.dumps({'name':name},ensure_ascii=False));out.flush();assert json.loads(output.getvalue().decode('utf-8'))['name']==name
    assert display_name('校准'.encode('utf-8').decode('gb18030'))=='校准'

def test_saved_ssvep_archive_supports_safe_unicode_rename(tmp_path):
    folder=tmp_path/'ssvep-calibration'/'ssvep-test';folder.mkdir(parents=True);manifest=dict(name='old',source='huiren',createdAt=0,trials=[],channels=['O1','OZ','O2'],freqs=[12,15],windowTime=3,refreshRate=60)
    (folder/'session.json').write_text(json.dumps(manifest),encoding='utf-8')
    s=LocalSSVEP(tmp_path);s.rename_calibration('ssvep-test','被试甲 · 校准一')
    assert s.list_calibrations()[0]['name']=='被试甲 · 校准一'
    with pytest.raises(ValueError):s.rename_calibration('../other','x')

def test_monitor_tracks_30_minutes_without_unbounded_raw_memory_or_changing_data():
    now=[0.];m=AcquisitionMonitor(clock=lambda:now[0]);x=signal(32,1);before=x.copy()
    for second in range(1800):now[0]=float(second+1);m.push(x,[str(i) for i in range(32)],250)
    np.testing.assert_array_equal(x,before)
    status=m.status({'huiren':{'diagnostics':{'readerAlive':True,'lastRxAgeSeconds':0,'lastValidFrameAgeSeconds':0}}})
    assert status['baselineReady'] and status['samples']==1800*250 and len(status['history'])==1800
    now[0]+=1;m.push(x*100,[str(i) for i in range(32)],250)
    assert any(e['type']=='raw_amplitude_change' for e in m.status()['events'])
    assert not m.status(include_history=False)['history'] and not m.status(include_history=False)['rawTailUv']

def test_monitor_distinguishes_link_stall_parser_stall_and_client_backlog():
    m=AcquisitionMonitor();m.rate=1000;m.last_data=m.clock()
    def findings(**diag):return ' '.join(m.status({'huiren':{'diagnostics':{'readerAlive':True,**diag}}})['findings'])
    assert '串口输入停滞' in findings(lastRxAgeSeconds=4)
    assert '无有效帧' in findings(rxBytes=100,lastRxAgeSeconds=.1,lastValidFrameAgeSeconds=4)
    assert '积压' in findings(queueSamples=3000)
    m.gap(7);assert m.status()['missingSamples']==7

def test_monitor_preserves_serial_evidence_at_raw_signal_change():
    now=[0.];m=AcquisitionMonitor(clock=lambda:now[0]);x=signal(9,1)
    now[0]=1;m.push(x,list(map(str,range(9))),250,dict(rxBytes=104000,validFrames=1000,checksumErrors=0,lostFrames=0,queueSamples=0))
    now[0]=2;m.push(x*200,list(map(str,range(9))),250,dict(rxBytes=208000,validFrames=1900,checksumErrors=4,lostFrames=100,queueSamples=300,lastBadFrameHex='abcd'))
    status=m.status()
    assert status['history'][-1]['serial']['checksumDelta']==4
    assert status['events'][-1]['serialSnapshot']['lastBadFrameHex']=='abcd'
    assert status['history'][-1]['serial']['lostDelta']==100


def test_monitor_captures_a_subsecond_dc_shift_between_history_samples():
    now=[1.];m=AcquisitionMonitor(clock=lambda:now[0]);raw=signal(9,1);names=list(map(str,range(9)))
    m.push(raw,names,250);now[0]=1.25;m.push(raw+3000,names,250,dict(validFrames=400,lastValidFrameHex='a55a'))
    assert len(m.status()['history'])==1
    event=m.status()['events'][-1]
    assert event['meanShiftMax']>2500 and event['serialSnapshot']['lastValidFrameHex']=='a55a'
