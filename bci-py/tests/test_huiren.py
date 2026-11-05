import math, threading, time
import numpy as np
import pytest
from scipy.signal import butter, sosfreqz
from bci_py.huiren_protocol import HRCX_ID,HRCX_LABELS,HuirenFrameParser,HuirenDataGap,crc16_ccitt_false,normalize_huiren_config
from bci_py.huiren_adapter import HuirenSerialAdapter,impedance_row
from bci_py.device_profiles import normalize_profile_config,create_adapter,public_profiles
from bci_py.service import RealSidecarService


def frame(seq,raw=None,firmware='vendor_crc',endian='big',cnt=250):
    f=bytearray(b'\xa5\x5a'+bytes([seq])+cnt.to_bytes(2,'big'))
    for v in (raw or [1000]*32):f.extend(int(v).to_bytes(3,'big',signed=True))
    f.append(75);crc=sum(f)&65535 if firmware=='eegpro_sum' else crc16_ccitt_false(f);f.extend(crc.to_bytes(2,endian));return bytes(f)


def test_crc_known_vector_and_split_signed_24bit():
    assert crc16_ccitt_false(b'123456789')==0x29b1
    p=HuirenFrameParser();raw=[-8388608,-1,0,8388607]+[42]*28
    data=b'noise'+b''.join(frame(i,raw) for i in range(6));rows=[]
    for i in range(0,len(data),19):rows+=p.feed(data[i:i+19])
    assert len(rows)==6 and rows[0]['raw']==raw and p.selected=='big'

@pytest.mark.parametrize('endian',['big','little'])
def test_crc_endianness_locks_only_after_three_valid_frames(endian):
    p=HuirenFrameParser();assert not p.feed(frame(1,endian=endian)+frame(2,endian=endian));assert p.selected is None
    assert len(p.feed(frame(3,endian=endian)))==3;assert p.selected==endian


def test_checksum_variant_does_not_accept_crc_and_recovers_from_corruption():
    p=HuirenFrameParser('eegpro_sum');broken=bytearray(frame(1,firmware='eegpro_sum'));broken[10]^=1
    rows=p.feed(frame(1)+bytes(broken)+b''.join(frame(i,firmware='eegpro_sum') for i in range(4,7)))
    assert len(rows)==3 and p.crc_errors>=2


def test_sequence_wrap_duplicates_and_loss_counters():
    p=HuirenFrameParser();rows=p.feed(b''.join(frame(i) for i in [254,255,0,0,3]));assert len(rows)==4
    assert p.dropped==2 and p.duplicates==1


def test_protocol_buffer_is_bounded_without_dropping_complete_read_bursts():
    p=HuirenFrameParser();p.feed(b'x'*50000+b'\xa5');assert p.buffer==b'\xa5'
    rows=p.feed(frame(0)[1:]+b''.join(frame(i%256) for i in range(1,500)));assert len(rows)==500


def test_three_vendors_have_separate_normalizers_defaults_and_adapter_routes():
    h=normalize_profile_config(HRCX_ID,{});assert h['samplingRate']==250 and h['gain']==24 and h['channelLabels']==[f'CH{i:02d}' for i in range(1,33)] and h['channelMap']==[None]*32
    assert public_profiles()[1]['defaults']['channelLabels'][0]=='FP2'
    assert create_adapter(HRCX_ID,{},lambda *_:None).__class__ is HuirenSerialAdapter
    for p in ['boruien_eeg32pro','neuracle_w3_parrot32']:
        with pytest.raises(ValueError):normalize_profile_config(p,{'serialPort':'COM3'})
    with pytest.raises(ValueError):normalize_profile_config(HRCX_ID,{'host':'127.0.0.1'})
    with pytest.raises(ValueError):normalize_profile_config(HRCX_ID,{'tcpPort':5001})


def test_unknown_firmware_commands_and_inadequate_bandwidth_rejected():
    for c in [{'samplingRate':1000,'rateControl':'set'},{'gain':1},{'gainCommand':'imp off\ngain {gain}'},{'firmware':'cyton'},{'samplingRate':1000,'rateCommand':'ssr{code}','baudRate':921600}]:
        with pytest.raises(ValueError):normalize_huiren_config(c)

class FakeSerial:
    def __init__(self,**kw):self.kw=kw;self.is_open=True;self.commands=[];self.seq=0;self.n=0;self.dropped=False;self.fail_restore=False
    @property
    def in_waiting(self):return 3328
    def read(self,n):
        time.sleep(.004)
        if not self.is_open:return b''
        rows=[]
        for _ in range(32):
            adc=round(math.sin(2*math.pi*31.25*self.n/250)*((100000+4700)*6e-9)/(4.5/8388607));self.n+=1
            rows.append(frame(self.seq%256,[adc]*32));self.seq+=1
        return b''.join(rows)
    def write(self,data):
        if self.fail_restore and data==b'sg24\n':raise OSError('restore failed')
        self.commands.append(data);return len(data)
    def reset_input_buffer(self):pass
    def close(self):self.is_open=False

def adapter(imp=False):
    s=FakeSerial();c={'serialPort':'COM_HRCX','channelMap':HRCX_LABELS}
    if imp:c.update(gainCommand='sg{gain}',impedanceOff='zoff') # Test-only fixture; NOT a default firmware command.
    a=HuirenSerialAdapter(c,serial_factory=lambda **kw:s);return a,s


def test_missing_off_command_never_starts_injection():
    a,s=adapter();a.connect()
    try:
        with pytest.raises(ValueError,match='缺少'):a.get_impedance(1)
        assert not any(cmd.startswith(b'z') for cmd in s.commands)
    finally:a.close()


def test_usb_acquisition_microvolt_scaling_and_preview_pause_do_not_stop_recording():
    a,s=adapter();a.connect()
    try:
        a.start_stream();data,_=a.read_chunk(10);assert data.shape==(32,10) and np.isfinite(data).all()
        a.pause_preview();assert a._capture and not a.streaming
        assert a.read_chunk(10)[0].shape==(32,10)
        a.stop_stream();assert not a._capture and b'ss\n' in s.commands
    finally:a.close()


def test_impedance_is_in_kohms_and_restores_gain_even_when_stopped():
    a,s=adapter(True);a.connect()
    try:
        snap=a.get_impedance(1);row=snap['channels'][0]
        assert row['unit']=='kΩ' and row['hardwareChannel']==1 and row['level']=='good'
        assert snap['summary']['unknown']==31 and not snap['summary']['passed']
        assert s.commands[-3:]==[b'zoff\n',b'sg24\n',b'ss\n'] and not a._dirty and not a.pending_io
        a._take=lambda *_,**__: (_ for _ in ()).throw(RuntimeError('cancelled'))
        with pytest.raises(RuntimeError):a.get_impedance(2)
        assert s.commands[-3:]==[b'zoff\n',b'sg24\n',b'ss\n'] and not a.pending_io
    finally:a.close()


def test_gain_restore_failure_blocks_acquisition_and_is_not_a_green_pass():
    a,s=adapter(True);a.connect();s.fail_restore=True
    try:
        with pytest.raises(OSError):a.get_impedance(1)
        assert a.status_snapshot()['contactReadFaulted']
        with pytest.raises(ConnectionError):a.start_stream()
    finally:s.fail_restore=False;a.close()


def test_disconnect_closes_port_and_new_adapter_can_reconnect():
    a,s=adapter();a.connect();a.start_stream();a.close();assert not s.is_open and not a.is_connected()
    b,t=adapter();b.connect();b.start_stream();assert b.read_chunk(5)[0].shape==(32,5);b.close()


def test_zero_or_saturated_impedance_does_not_turn_green_and_phantom_matches_document_filter():
    assert impedance_row(np.zeros(750),250,'Fp1',1)['level']=='unknown'
    assert impedance_row(np.full(750,8388607),250,'Fp1',1)['level']=='poor'
    rate=250;t=np.arange(750)/rate;raw=np.sin(2*np.pi*31.25*t)*(104700*6e-9)/(4.5/8388607)
    row=impedance_row(raw,rate,'Fp1',1)
    sos=np.vstack([butter(4,28.25,btype='highpass',fs=rate,output='sos'),butter(4,34.25,btype='lowpass',fs=rate,output='sos')])
    _,gain=sosfreqz(sos,worN=[31.25],fs=rate);expected=max(0,104700*abs(gain[0])-4700)/1000
    assert row['value']==pytest.approx(expected,rel=.03)


def test_huiren_service_does_not_use_boruien_normalization_or_pony_confirmation(tmp_path):
    a,s=adapter(True);a.connect();service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));service._device_profile_id=HRCX_ID;service._status='connected'
    try:
        r,_,_=service.handle_request({'id':'h','path':'/bci/device/impedance','payload':{'channel':3,'quietConfirmed':True}})
        assert r['kind']=='response' and r['payload']['impedance']['source']==HRCX_ID
        assert r['payload']['impedance']['channels'][2]['unit']=='kΩ'
        service._broadcast_eeg=True
        denied,_,_=service.handle_request({'id':'h2','path':'/bci/device/impedance','payload':{'channel':1,'quietConfirmed':True}})
        assert denied['payload']['code']=='IMPEDANCE_BUSY'
    finally:service._broadcast_eeg=False;a.close()


def test_failed_first_connection_can_retry_without_restart():
    serial=FakeSerial();attempts=[]
    def connect(**kw):
        attempts.append(kw)
        if len(attempts)==1:raise OSError('busy port')
        return serial
    a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_RETRY'},serial_factory=connect)
    with pytest.raises(OSError):a.connect()
    a.connect();a.start_stream();assert a.read_chunk(5)[0].shape==(32,5);a.close()


def test_cancelled_measurement_restores_hardware_without_marking_a_channel_good():
    class Silent(FakeSerial):
        def read(self,n):time.sleep(.01);return b''
    s=Silent();a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_STOP','gainCommand':'sg{gain}','impedanceOff':'zoff'},serial_factory=lambda **kw:s);a.connect();errors=[]
    def measure():
        try:a.get_impedance(1)
        except Exception as e:errors.append(e)
    t=threading.Thread(target=measure);t.start()
    deadline=time.monotonic()+1
    while not a.pending_io and time.monotonic()<deadline:time.sleep(.005)
    a.cancel_impedance();t.join(2)
    assert not t.is_alive() and errors and not a._dirty
    assert a.contact_snapshot()['channels'][0]['value'] is None
    assert s.commands[-3:]==[b'zoff\n',b'sg24\n',b'ss\n'];a.close()


def test_no_data_or_rate_mismatch_is_not_reported_as_a_valid_stream():
    class WrongRate(FakeSerial):
        def read(self,n):time.sleep(.004);out=b''.join(frame(i%256,cnt=1000) for i in range(self.seq,self.seq+32));self.seq+=32;return out
    a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_BAD'},serial_factory=lambda **kw:WrongRate())
    a.connect()
    try:
        with pytest.raises(ConnectionError,match='采样率'):a.start_stream()
        assert not a.status_snapshot()['dataValidated']
    finally:a.close()


def test_cable_failure_still_finishes_recording_and_releases_serial(tmp_path):
    class Unplugged(FakeSerial):
        fail=False
        def read(self,n):
            if self.fail:raise OSError('USB removed')
            return super().read(n)
        def write(self,data):
            if self.fail:raise OSError('USB removed')
            return super().write(data)
    ser=Unplugged();a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_UNPLUG'},serial_factory=lambda **kw:ser);a.connect();a.start_stream()
    service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));service._device_profile_id=HRCX_ID;service._status='streaming';service._broadcast_eeg=True
    service._sync_recording_profile();service._recording_manager.start_manual();service._ensure_stream_thread()
    time.sleep(.02);ser.fail=True
    service._stream_thread.join(3)
    assert not service._stream_thread.is_alive()
    assert not service._recording_manager.status()['recording']
    a.close();assert not ser.is_open


def test_capture_gap_preserves_link_and_reports_boundary_before_next_measurement():
    class GapSerial(FakeSerial):
        gap=False
        def read(self,n):
            if self.gap:self.seq+=1;self.gap=False
            return super().read(n)
    s=GapSerial();a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_GAP','gainCommand':'sg{gain}','impedanceOff':'zoff'},serial_factory=lambda **kw:s)
    a.connect()
    try:
        a.start_stream();s.gap=True
        deadline=time.monotonic()+1;seen=False
        while time.monotonic()<deadline:
            try:a.read_chunk(32)
            except HuirenDataGap as gap:
                assert gap.missing==1;seen=True;break
        assert seen and a._capture and not a._fault and a._reader.is_alive()
        assert a.read_chunk(10)[0].shape==(32,10)
        a.stop_stream()
        snap=a.get_impedance(19)
        assert snap['channels'][18]['value'] is not None and a._reader.is_alive()
    finally:a.close()


def test_impedance_gap_discards_partial_window_and_recovers_without_stitching():
    class OnceGap(FakeSerial):
        injected=False
        def read(self,n):
            if a.pending_io and a._capture and not self.injected and len(a._queue)>200:
                self.seq+=5;self.injected=True
            return super().read(n)
    s=OnceGap();a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_WINDOW','gainCommand':'sg{gain}','impedanceOff':'zoff'},serial_factory=lambda **kw:s)
    a.connect()
    try:
        snap=a.get_impedance(3)
        assert s.injected and a._window_resets==1 and snap['channels'][2]['value'] is not None
        assert not a._fault and a._reader.is_alive()
    finally:a.close()


def test_failed_retest_clears_only_current_channel_and_service_returns_retry_hint(tmp_path):
    a,s=adapter(True);a.connect();service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));service._device_profile_id=HRCX_ID;service._status='connected'
    try:
        a.get_impedance(1);a.get_impedance(2)
        def timeout(*args,**kwargs):raise ConnectionError('test window timeout')
        a._take=timeout
        r,_,_=service.handle_request({'id':'retry','path':'/bci/device/impedance','payload':{'channel':2,'quietConfirmed':True}})
        assert r['kind']=='error' and r['payload']['retryable']
        assert r['payload']['impedance']['channels'][0]['value'] is not None
        assert r['payload']['impedance']['channels'][1]['value'] is None
        assert not a._dirty and a._reader.is_alive()
    finally:a.close()


def test_serial_diagnostics_include_command_bytes_and_bounded_samples(caplog):
    import logging
    a,s=adapter(True)
    with caplog.at_level(logging.INFO,logger='bci_py.huiren_adapter'):
        a.connect()
        try:
            a.get_impedance(1)
            assert any('HUIREN_TX ' in r.message and 'hex=' in r.message for r in caplog.records)
            assert any('HUIREN_RX_SAMPLE' in r.message for r in caplog.records)
            assert any('HUIREN_RESTORE_SENT' in r.message for r in caplog.records)
            assert a.status_snapshot()['huiren']['diagnostics']['rxBytes']>0
            assert a._raw_logs<=20
        finally:a.close()
    p=HuirenFrameParser('eegpro_sum');bad=bytearray(frame(1,firmware='eegpro_sum'));bad[12]^=1;p.feed(bytes(bad))
    assert p.last_bad_frame==bytes(bad).hex() and p.discarded_bytes>0


def test_persistent_rate_mismatch_blocks_mis_scaled_capture():
    a,s=adapter(True);a._parser.frames_ok=2000;a._diag_at=time.monotonic()-2
    with a._cv:a._diagnose_rx(b'x',0)
    a._parser.frames_ok+=2000;a._diag_at=time.monotonic()-2
    with a._cv:a._diagnose_rx(b'x',0)
    assert a._rate_fault and a._diagnostics()['rateMismatch']


def test_sum_firmware_injection_precedes_gain_and_restores_documented_commands():
    class SumSerial(FakeSerial):
        def read(self,n):
            data=bytearray(super().read(n))
            for i in range(0,len(data),104):data[i+102:i+104]=(sum(data[i:i+102])&65535).to_bytes(2,'big')
            return bytes(data)
    s=SumSerial();a=HuirenSerialAdapter({'channelMap':HRCX_LABELS,'serialPort':'COM_SUM','firmware':'eegpro_sum'},serial_factory=lambda **kw:s)
    a.connect()
    try:
        snap=a.get_impedance(19)
        assert snap['channels'][18]['value'] is not None
        on=s.commands.index(b'imp 19\n');assert s.commands[on+1]==b'gain 1\n'
        assert s.commands[-2:]==[b'imp off\n',b'gain 24\n']
        assert b'bs\n' not in s.commands and b'ss\n' not in s.commands
    finally:a.close()


def test_mapping_filters_hardware_rows_once_for_waveform_recording_and_training(tmp_path):
    import json
    from pathlib import Path
    import pyedflib
    class Identified(FakeSerial):
        def read(self,n):
            time.sleep(.005)
            if not self.is_open:return b''
            data=b''.join(frame((self.seq+i)%256,list(range(1,33))) for i in range(32));self.seq+=32;return data
    mapping=[None]*32;mapping[18]='Fp2';mapping[6]='Oz'
    ser=Identified();a=HuirenSerialAdapter({'serialPort':'COM_MAP','channelMap':mapping},serial_factory=lambda **kw:ser)
    a.connect();service=RealSidecarService(adapter=a,recording_base_dir=str(tmp_path));service._device_profile_id=HRCX_ID;service._sync_recording_profile()
    try:
        assert a.channel_labels==['Oz','Fp2'] and a.channel_count==2
        a.start_stream();data,_=a.read_chunk(250)
        scale=4.5/24/8388607*1e6
        assert data.shape==(2,250) and data[0,0]==pytest.approx(7*scale) and data[1,0]==pytest.approx(19*scale)
        manager=service._recording_manager;manager.start_manual();manager.write_eeg(data);artifact=manager.stop_manual()
        with pyedflib.EdfReader(artifact['filePath']) as reader:
            assert reader.getSignalLabels()==['Oz','Fp2']
            assert reader.getSampleFrequencies().tolist()==[250,250]
            assert reader.readSignal(1)[0]==pytest.approx(19*scale,abs=.05)
        meta=json.loads(Path(artifact['filePath']).with_suffix('.segment.json').read_text())
        assert meta['channelMapping']['activeHardwareChannels']==[7,19]
        assert meta['channelMapping']['channelMap'][18]=='Fp2' and 'Fp1' not in meta['channelLabels']
        manager.start_training('mapped-test','mi');manager.write_eeg(data);training=manager.stop_training('mapped-test')
        with pyedflib.EdfReader(training['filePath']) as reader:assert reader.getSignalLabels()==['Oz','Fp2']
        assert Path(training['filePath']).with_suffix('.mapping.json').is_file()
        audit=service._contact_quality_audit();assert audit['channelMapping']['activeHardwareChannels']==[7,19]
    finally:a.close()


def test_unconnected_locations_not_measured_or_counted_as_required():
    mapping=[None]*32;mapping[18]='Fp2';ser=FakeSerial()
    a=HuirenSerialAdapter({'serialPort':'COM_SINGLE','channelMap':mapping,'gainCommand':'sg{gain}','impedanceOff':'zoff'},serial_factory=lambda **kw:ser)
    a.connect()
    try:
        with pytest.raises(ValueError,match='尚未绑定'):a.get_impedance(1)
        snap=a.get_impedance(19)
        assert len(snap['channels'])==1 and snap['channels'][0]['channel']=='Fp2'
        assert snap['channels'][0]['hardwareChannel']==19 and snap['summary']['requiredTotal']==1
        assert snap['mapping']['channelMap'][0] is None and snap['summary']['passed']
    finally:a.close()


def test_empty_map_blocks_acquisition_and_duplicate_mapping_is_rejected():
    a=HuirenSerialAdapter({'serialPort':'COM_EMPTY'},serial_factory=lambda **kw:FakeSerial());a.connect()
    try:
        with pytest.raises(ValueError,match='绑定'):a.start_stream()
    finally:a.close()
    mapping=[None]*32;mapping[0]='Fp2';mapping[18]='Fp2'
    with pytest.raises(ValueError,match='只能绑定'):normalize_huiren_config({'channelMap':mapping})


def test_keep_rate_sends_no_rate_command_and_restarts_silent_sum_output():
    class NeedsStart(FakeSerial):
        running=False
        def write(self,data):
            if data==b'bs\n':self.running=True
            if data==b'imp off\n':self.running=False
            return super().write(data)
        def read(self,n):
            if not self.running:time.sleep(.005);return b''
            data=bytearray(super().read(n))
            for i in range(0,len(data),104):data[i+102:i+104]=(sum(data[i:i+102])&65535).to_bytes(2,'big')
            return bytes(data)
    mapping=[None]*32;mapping[18]='Fp2';s=NeedsStart()
    a=HuirenSerialAdapter({'serialPort':'COM_NEEDS_BS','firmware':'eegpro_sum','rateControl':'keep','channelMap':mapping},serial_factory=lambda **kw:s)
    a.connect()
    try:
        assert b'bs\n' in s.commands and not any(c.startswith(b'~') for c in s.commands)
        assert a.get_impedance(19)['channels'][0]['value'] is not None
        # Cleanup imp off stopped output, next measurement probes and restarts it.
        assert a.get_impedance(19)['channels'][0]['value'] is not None
        assert s.commands.count(b'bs\n')>=2
    finally:a.close()


def test_actual_logged_frames_confirm_checksum_format_and_cnt_1000():
    import json
    from pathlib import Path
    fixture=json.loads((Path(__file__).parent/'fixtures/huiren-log5-frames.json').read_text())
    parser=HuirenFrameParser('eegpro_sum')
    rows=parser.feed(b''.join(bytes.fromhex(h) for h in fixture['valid']))
    assert rows and all(row['cnt']==1000 and len(row['raw'])==32 for row in rows)
    parser=HuirenFrameParser('eegpro_sum')
    assert not parser.feed(b''.join(bytes.fromhex(h) for h in fixture['invalid']))
    assert parser.crc_errors>=len(fixture['invalid'])


def test_huiren_ssvep_cannot_override_physical_mapping_with_training_alias():
    from bci_py.local_ssvep import LocalSSVEP
    engine=LocalSSVEP();engine.push(np.ones((1,250)),['Fp2'],250)
    engine.quality_audit={'deviceProfileId':HRCX_ID,'channelMapping':{'activeHardwareChannels':[19]}}
    with pytest.raises(ValueError,match='不能再次重命名'):
        engine.classify({'channels':['FP2=OZ']},threading.Event())


def test_serial_lines_are_set_before_open_and_startup_bytes_are_not_purged():
    class Deferred(FakeSerial):
        def __init__(self,**kw):
            super().__init__(**kw);self.is_open=False;self.dtr=True;self.rts=True;self.open_states=[]
        def open(self):
            self.open_states.append((self.port,self.dtr,self.rts));self.is_open=True
        def reset_input_buffer(self):raise AssertionError('startup replies must not be purged')
    s=Deferred();a=HuirenSerialAdapter({'serialPort':'COM5','serialDtr':False,'serialRts':True},serial_factory=lambda **kw:s)
    a.connect()
    try:
        assert s.open_states==[('COM5',False,True)]
        assert a.status_snapshot()['huiren']['diagnostics']['serialRts'] is True
    finally:a.close()


def test_slow_startup_beyond_old_timeout_is_accepted():
    class Slow(FakeSerial):
        def __init__(self):super().__init__();self.started=None
        def write(self,data):
            if data==b'bs\n' and self.started is None:self.started=time.monotonic()
            return super().write(data)
        def read(self,n):
            if self.started is None or time.monotonic()-self.started<2:
                time.sleep(.01);return b''
            data=bytearray(super().read(n))
            for i in range(0,len(data),104):data[i+102:i+104]=(sum(data[i:i+102])&65535).to_bytes(2,'big')
            return bytes(data)
    s=Slow();a=HuirenSerialAdapter({'serialPort':'COM5','firmware':'eegpro_sum'},serial_factory=lambda **kw:s)
    a.connect()
    try:assert a._received>=3 and b'bs\n' in s.commands
    finally:a.close()


@pytest.mark.parametrize('corrupted',[False,True])
def test_connect_failure_retains_zero_rx_or_checksum_diagnostics_and_releases_port(corrupted,caplog):
    import logging
    class Silent(FakeSerial):
        def read(self,n):
            time.sleep(.01)
            if not corrupted:return b''
            data=bytearray(frame(self.seq%256,firmware='eegpro_sum'));self.seq+=1;data[10]^=1
            return bytes(data)
    s=Silent();a=HuirenSerialAdapter({'serialPort':'COM5','firmware':'eegpro_sum'},serial_factory=lambda **kw:s)
    a.CONNECT_TIMEOUT_SEC=.7
    with caplog.at_level(logging.INFO,logger='bci_py.huiren_adapter'):
        with pytest.raises(ConnectionError,match='校验失败' if corrupted else '未收到任何串口字节'):a.connect()
    diag=a.status_snapshot()['huiren']['diagnostics']
    assert (diag['rxBytes']>0)==corrupted
    assert (diag['checksumErrors']>0)==corrupted
    assert not a.is_connected() and not s.is_open and not a._reader.is_alive()
    assert a.status_snapshot()['huiren']['fault']
    assert any('HUIREN_CONNECT_FAILED' in r.message for r in caplog.records)
    assert not any(c.startswith((b'sg',b'z',b'ssr')) for c in s.commands)
