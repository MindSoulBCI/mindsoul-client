import socket
import threading
import time
from pathlib import Path
import numpy as np
import pytest
from bci_py.boruien_protocol import FrameParser, BoruienDataGap, normalize_config
from bci_py.boruien_adapter import BoruienTcpAdapter
from bci_py.device_profiles import normalize_profile_config, create_adapter


def eeg(seq,counts=None,order='big'):
    values=list(counts if counts is not None else range(-16,16))
    return b'\xa1\x05'+bytes([40])+bytes.fromhex('0102030405')+seq.to_bytes(4,order)+b''.join((n&0xffffff).to_bytes(3,order) for n in values)

def sync(seq,mark=0,count=0):
    return b'\xaa\x56'+bytes([mark])+seq.to_bytes(4,'big')+count.to_bytes(3,'big')+bytes(9)+bytes(6)+bytes(1)+bytes(3)

def test_fragmented_mixed_packets_keep_fields_and_adc_boundaries():
    values=[-8388608,-1,0,8388607]+list(range(28))
    raw=b'noise'+eeg(0xffffffff,values)+sync(1,4,2)+eeg(0,values)+sync(2)
    p=FrameParser();frames=[]
    for i in range(0,len(raw),7):frames+=p.feed(raw[i:i+7])
    frames+=p.finish()
    assert [f.kind for f in frames]==['eeg','sync','eeg','sync']
    assert len(frames[0].raw)==108 and frames[0].raw[3:8]==bytes.fromhex('0102030405')
    np.testing.assert_array_equal(frames[0].adc(),values)
    assert frames[0].sequence()==0xffffffff and frames[2].sequence()==0
    assert len(frames[1].adc())==3 and frames[1].sequence()==1
    assert p.skipped==5 and not p.buffer

def test_little_endian_and_offset_binary_are_explicit():
    p=FrameParser();f=p.feed(eeg(1,order='little')+eeg(2,order='little'))[0]
    assert f.sequence('little')==1
    np.testing.assert_array_equal(f.adc('little'),np.arange(-16,16))
    assert f.adc('little','offset_binary')[16]==-8388608

def test_sync_only_stream_is_never_eeg_even_with_embedded_eeg_header():
    raw=bytearray(sync(1)+sync(2)+sync(3));raw[10:12]=b'\xa1\x05'
    p=FrameParser();frames=p.feed(raw)+p.finish()
    assert len(frames)==3 and all(f.kind=='sync' for f in frames)

def test_corrupt_bytes_resynchronize_without_filling_signal():
    p=FrameParser();frames=p.feed(eeg(1)+eeg(2)+b'broken'+eeg(4)+eeg(5))+p.finish()
    assert [f.sequence() for f in frames if f.kind!='gap']==[1,4,5]
    assert p.skipped==114 and p.resyncs==1

def wait_for(fn,seconds=3):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if fn():return
        time.sleep(.005)
    raise AssertionError('timed out')

@pytest.fixture
def receiver(tmp_path,monkeypatch):
    monkeypatch.setenv('BCI_LOG_DIR',str(tmp_path))
    with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    c=normalize_profile_config('boruien_eeg32pro',dict(tcpPort=port,listenHost='127.0.0.1',connectTimeout=5))
    a=BoruienTcpAdapter(c);a._wake=lambda *_:None
    errors=[]
    def connect():
        try:a.connect()
        except Exception as e:errors.append(e)
    t=threading.Thread(target=connect);t.start();wait_for(lambda:a._listener is not None)
    yield a,port,t,errors
    a.close();t.join(2)
    assert not t.is_alive()

def peer(port):
    s=socket.create_connection(('127.0.0.1',port));return s

def test_sync_first_and_amplifier_second_record_only_32ch_and_keep_markers(receiver):
    a,port,t,errors=receiver
    with peer(port) as box,peer(port) as amp:
        box.sendall(sync(1)+sync(2)+sync(3));wait_for(lambda:a.status_snapshot()['boruien']['stats']['syncFrames']==2)
        assert not a.is_connected() and t.is_alive()
        amp.sendall(eeg(1)+eeg(2));t.join(2);assert not errors and a.is_connected()
        a.start_stream()
        box.sendall(sync(3,4,1)+sync(4,4,1))
        wait_for(lambda:a.status_snapshot()['boruien']['stats']['syncFrames']==4)
        amp.sendall(b''.join(eeg(q) for q in range(3,254)))
        x,ts=a.read_chunk();assert x.shape==(32,250) and ts.shape==(250,)
        scale=5e6/(24*((1<<23)-1));np.testing.assert_allclose(x[:,0],np.arange(-16,16)*scale)
        markers=a.drain_hardware_markers();assert len(markers)==1 and markers[0]['value']==4
        assert markers[0]['timingBasis']=='software_receive_time'
        assert not markers[0]['meta']['clockAlignedToEeg']
        a.stop_stream();start=time.monotonic()
        with pytest.raises(ConnectionError):a.read_chunk()
        assert time.monotonic()-start<.1

def test_packet_gap_does_not_concatenate_epochs_or_duplicate_samples(receiver):
    a,port,t,errors=receiver
    with peer(port) as amp:
        amp.sendall(eeg(1)+eeg(2));t.join(2);assert not errors
        a.start_stream();amp.sendall(eeg(3)+eeg(3)+b''.join(eeg(q) for q in range(5,256)))
        with pytest.raises(BoruienDataGap) as err:a.read_chunk()
        assert err.value.missing==3 # one absent hardware point plus two discarded partial points
        x,_=a.read_chunk();assert x.shape==(32,250)
        stats=a.status_snapshot()['boruien']['stats'];assert stats['missingSamples']==1 and stats['duplicateEegFrames']==1

def test_no_data_stop_unblocks_a_waiting_consumer(receiver):
    a,port,t,errors=receiver
    with peer(port) as amp:
        amp.sendall(eeg(1)+eeg(2));t.join(2);a.start_stream()
        stopped=[]
        def read():
            try:a.read_chunk()
            except ConnectionError:stopped.append(True)
        r=threading.Thread(target=read);r.start();time.sleep(.03);a.stop_stream();r.join(.5)
        assert stopped and not r.is_alive()

def test_legacy_mode_is_separate_and_native_parameters_validate():
    a=create_adapter('boruien_eeg32pro',{},lambda *_:None)
    assert isinstance(a,BoruienTcpAdapter)
    for c in [{'samplingRate':1000},{'channelCount':3},{'listenHost':'not-ip'},{'eegByteOrder':'auto'},{'adcGain':7},{'adcReferenceVolts':float('nan')}]:
        with pytest.raises(ValueError):normalize_profile_config('boruien_eeg32pro',c)
    old=create_adapter('boruien_eeg32pro',{'protocolMode':'sdk_compat'},lambda *_:None)
    assert not isinstance(old,BoruienTcpAdapter)

def test_service_sync_marker_keeps_source_and_receive_time(tmp_path):
    from bci_py.service import RealSidecarService
    class A:
        sampling_rate=2000;channel_count=32;channel_labels=['C'+str(i) for i in range(32)]
        def drain_hardware_markers(self):return [dict(value=4,markerAt=1000,source='boruien_syncbox',timingBasis='software_receive_time',meta={'clockAlignedToEeg':False})]
    service=RealSidecarService(adapter=A(),recording_base_dir=str(tmp_path))
    service._persist_hardware_markers();m=service._messages.get_nowait()
    assert m['payload']['markerAt']==1000 and m['payload']['source']=='boruien_syncbox'
    assert not m['payload']['meta']['clockAlignedToEeg']


def test_manual_recording_survives_preview_stop_and_ends_with_valid_bdf(receiver,tmp_path):
    from bci_py.service import RealSidecarService
    import pyedflib
    a,port,t,errors=receiver
    with peer(port) as amp:
        amp.sendall(eeg(1)+eeg(2));t.join(2);assert not errors
        service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path/'recordings'))
        try:
            service._broadcast_eeg=True
            response,_,_=service.handle_request({'id':'rec','path':'/bci/recording/start','payload':{}})
            assert response['kind']=='response'
            amp.sendall(b''.join(eeg(q) for q in range(3,504)))
            wait_for(lambda:service._source_samples>=500)
            service.handle_request({'id':'preview-stop','path':'/bci/stream/stop','payload':{}})
            before=service._source_samples
            assert a.streaming and service._recording_manager.is_manual_recording()
            amp.sendall(b''.join(eeg(q) for q in range(504,1005)))
            wait_for(lambda:service._source_samples>=before+500)
            service.handle_request({'id':'stop','path':'/bci/recording/stop','payload':{}})
            path=next((tmp_path/'recordings').rglob('*.bdf'))
            with pyedflib.EdfReader(str(path)) as f:
                assert f.signals_in_file==32 and f.getSampleFrequency(0)==2000
                assert f.getNSamples()[0]>=1000
        finally:service._disconnect_device()


def test_wake_uses_documented_command_and_local_interface_broadcast(monkeypatch):
    import bci_py.boruien_adapter as module
    sent=[]
    class Udp:
        source=None
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def setsockopt(self,*a):pass
        def bind(self,address):self.source=address
        def sendto(self,data,address):sent.append((self.source,data,address))
    monkeypatch.setattr(module.socket,'socket',lambda *a:Udp())
    monkeypatch.setattr(module.socket,'getaddrinfo',lambda *a:[(None,None,None,None,('192.168.1.101',0))])
    a=BoruienTcpAdapter(normalize_profile_config('boruien_eeg32pro',{}))
    a._wake({'255.255.255.255','192.168.1.24',''})
    assert all(data==b'\xbb\x66\x01' and address[1]==8080 for _,data,address in sent)
    assert any(source==('192.168.1.101',0) and address==('255.255.255.255',8080) for source,_,address in sent)
