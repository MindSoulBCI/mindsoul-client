"""Independent USB serial acquisition and sequential current-injection impedance."""
from __future__ import annotations
from collections import deque
import math,threading,time,logging,json

logger=logging.getLogger(__name__)
import numpy as np
from scipy.signal import butter,sosfilt
from bci_py.huiren_protocol import HRCX_ID,HRCX_POSITIONS,HuirenFrameParser,HuirenProtocolError,HuirenDataGap,normalize_huiren_config


def serial_ports():
    from serial.tools.list_ports import comports
    return [dict(port=p.device,description=p.description,hardwareId=p.hwid) for p in comports()]

class HuirenSerialAdapter:
    CONNECT_TIMEOUT_SEC=6
    BOOT_SETTLE_SEC=.5
    def __init__(self,config,log_fn=None,serial_factory=None):
        self.config=normalize_huiren_config(config)
        self.hardware_labels=list(self.config['channelLabels'])
        self.active_indices=[i for i,p in enumerate(self.config['channelMap']) if p]
        # Keep a valid idle profile, but never acquire with an empty mapping.
        self.channel_labels=[self.hardware_labels[i] for i in self.active_indices] or list(self.hardware_labels)
        self.channel_count=len(self.channel_labels)
        self.sampling_rate=self.config['samplingRate'];self.chunk_samples=max(1,self.sampling_rate//4)
        self._log=log_fn or (lambda *a:None);self._factory=serial_factory;self._serial=None;self._reader=None
        self._cv=threading.Condition();self._write_lock=threading.Lock();self._op=threading.Lock();self._cancel=threading.Event();self._measure_cancel=threading.Event()
        self._queue=deque();self._capture=False;self._streaming=False;self._fault=None;self._dirty=False;self._measuring=False
        self._capture_epoch=0;self._generation=0;self._received=0;self._battery=None;self._samples=0;self._rows={};self._active_channel=None;self._started_by_command=False
        self._rx_bytes=0;self._rx_reads=0;self._raw_logs=0;self._last_rx=None;self._last_valid=None;self._valid_seen=0;self._diag_at=time.monotonic();self._diag_frames=0;self._observed_rate=None;self._window_resets=0;self._rate_mismatch_windows=0;self._rate_fault=None;self._max_rx_gap=0.;self._read_latency_ms=0.;self._last_drain=None;self._queue_peak=0
        self._parser=HuirenFrameParser(self.config['firmware'],self.config['crcByteOrder']);self.client_ip=None
    @property
    def streaming(self):return self._streaming
    @property
    def pending_io(self):return self._measuring
    @property
    def supports_impedance(self):return self.config['firmware']=='eegpro_sum' or bool(self.config['gainCommand'] and self.config['impedanceOff'])
    def is_connected(self):return self._serial is not None and bool(getattr(self._serial,'is_open',True))
    def _send(self,cmd,ser=None):
        if not cmd:return
        ser=ser or self._serial
        if ser is None:raise HuirenProtocolError('慧仁创欣串口已断开')
        with self._write_lock:
            packet=(cmd+'\n').encode('ascii');logger.info('HUIREN_TX port=%s channel=%s command=%r hex=%s', self.config['serialPort'],self._active_channel,cmd,packet.hex());n=ser.write(packet)
            logger.info('HUIREN_TX_RESULT bytes=%s expected=%s',n,len(packet))
            if n!=len(packet):raise HuirenProtocolError('慧仁创欣控制命令未完整发送')
        self._log('info','慧仁创欣命令：'+cmd)
    def _gain_cmd(self,gain):return f'gain {gain}' if self.config['firmware']=='eegpro_sum' else self.config['gainCommand'].format(gain=gain) if self.config['gainCommand'] else ''
    def _off_cmd(self):return 'imp off' if self.config['firmware']=='eegpro_sum' else self.config['impedanceOff']
    def connect(self):
        if self.is_connected():return
        if self._measuring or (self._reader and self._reader.is_alive()):raise RuntimeError('旧串口操作尚未结束')
        if not self.config['serialPort']:raise ValueError('请选择慧仁创欣设备的实际 COM 串口')
        factory=self._factory
        if factory is None:
            from serial import Serial
            factory=Serial
        ser=factory(port=None,baudrate=self.config['baudRate'],bytesize=8,parity='N',stopbits=1,timeout=.05,write_timeout=1,xonxoff=False,rtscts=False,dsrdtr=False)
        try:
            # Set line states BEFORE open: pyserial otherwise asserts both by default.
            ser.dtr=self.config['serialDtr'];ser.rts=self.config['serialRts']
            ser.port=self.config['serialPort']
            if not ser.is_open:ser.open()
            self._serial=ser;self._generation+=1;self._cancel.clear();self._fault=None;self._dirty=False;self._rows={};self._received=0;self._samples=0;self._started_by_command=False
            self._rx_bytes=0;self._rx_reads=0;self._raw_logs=0;self._last_rx=None;self._last_valid=None;self._valid_seen=0;self._diag_at=time.monotonic();self._diag_frames=0;self._observed_rate=None;self._window_resets=0;self._rate_mismatch_windows=0;self._rate_fault=None;self._max_rx_gap=0.;self._read_latency_ms=0.;self._last_drain=None;self._queue_peak=0
            logger.info('HUIREN_CONNECT port=%s firmware=%s baud=%s rate=%s gain=%s dtr=%s rts=%s framing=8N1 flow=none',self.config['serialPort'],self.config['firmware'],self.config['baudRate'],self.sampling_rate,self.config['gain'],ser.dtr,ser.rts)
            time.sleep(self.BOOT_SETTLE_SEC)
            self._send('ss',ser) if self.config['firmware']=='vendor_crc' else None
            self._send(self._off_cmd(),ser);self._send(self._gain_cmd(self.config['gain']),ser)
            if self.config['firmware']=='eegpro_sum' and self.config['rateControl']=='set':self._send({250:'~6',500:'~5',1000:'~4'}[self.sampling_rate],ser)
            elif self.config['rateControl']=='set' and self.config['rateCommand']:self._send(self.config['rateCommand'].format(code={250:3,500:2,1000:1}[self.sampling_rate]),ser)
            # Preserve startup replies/data for parsing and diagnostics. Never purge after commands.
            time.sleep(.1)
            self._queue.clear();self._parser=HuirenFrameParser(self.config['firmware'],self.config['crcByteOrder'])
            generation=self._generation
            self._reader=threading.Thread(target=self._pump,args=(ser,generation),daemon=True,name='huiren-usb-reader');self._reader.start()
            if self.config['firmware']=='eegpro_sum':self._ensure_output()
        except Exception as error:
            self._fault=error
            logger.error('HUIREN_CONNECT_FAILED error=%s diagnostics=%s',error,json.dumps(self._diagnostics(),ensure_ascii=False))
            self._cancel.set();self._generation+=1;self._serial=None;ser.close()
            if self._reader:self._reader.join(1)
            raise
    def mapping_snapshot(self):
        return dict(hardwareChannelCount=32, channelMap=list(self.config['channelMap']),
            activeHardwareChannels=[i+1 for i in self.active_indices],
            signalLabels=[self.hardware_labels[i] for i in self.active_indices],
            unmappedHardwareChannels=[i+1 for i,p in enumerate(self.config['channelMap']) if not p],
            unconnectedPositions=[p for p in HRCX_POSITIONS if p not in self.config['channelMap']])

    def _ensure_output(self):
        """Probe fresh valid data; only documented bs is used, never guess a command."""
        if self.config['firmware']=='vendor_crc':return
        if not self._reader or not self._reader.is_alive():raise HuirenProtocolError('串口读取线程已停止，请重新连接')
        initial=self._received;mode=self.config['startMode'];sent=False
        deadline=time.monotonic()+self.CONNECT_TIMEOUT_SEC
        if mode=='bs':self._send('bs');self._started_by_command=True;sent=True
        with self._cv:
            while self._received-initial<3:
                if self._cancel.is_set() or self._measure_cancel.is_set() and self._measuring:raise HuirenProtocolError('数据输出检查已取消')
                if self._fault:raise self._fault
                left=deadline-time.monotonic()
                if left<=0:
                    detail=('未收到任何串口字节；请检查设备供电、USB链路、波特率及DTR/RTS设置' if self._rx_bytes==0 else
                        '已收到串口字节但帧校验失败；请核对固件协议及波特率' if self._parser.crc_errors else
                        '已收到串口字节但未建立连续有效帧；请核对104字节协议和启动方式')
                    raise HuirenProtocolError(f'慧仁创欣 {self.config["serialPort"]}：{detail}（接收 {self._rx_bytes} 字节，有效帧 {self._received}，校验失败 {self._parser.crc_errors}）')
                if mode=='auto' and not sent and left<self.CONNECT_TIMEOUT_SEC-.5:
                    # No concurrent acquisition/recording reaches this probe.
                    self._send('bs');self._started_by_command=True;sent=True
                    logger.info('HUIREN_OUTPUT_RESTART no fresh frames; documented bs sent')
                self._cv.wait(min(.1,left))
        logger.info('HUIREN_OUTPUT_READY newFrames=%s startSent=%s',self._received-initial,sent)

    def _capture_fault(self,message):
        # Data-integrity faults stop the current capture, not the serial reader.
        self._fault=HuirenProtocolError(message);self._capture=False;self._streaming=False
        self._queue.clear();self._cv.notify_all()
        logger.error('HUIREN_CAPTURE_FAULT %s',message)

    def _diagnose_rx(self,raw,bad_before):
        now=time.monotonic();self._max_rx_gap=max(self._max_rx_gap,now-self._last_rx) if self._last_rx is not None else self._max_rx_gap;self._rx_reads+=1;self._rx_bytes+=len(raw);self._last_rx=now
        if self._parser.frames_ok!=self._valid_seen:
            self._last_valid=now;self._valid_seen=self._parser.frames_ok
        changed=self._parser.crc_errors!=bad_before
        if self._raw_logs<20 and (self._raw_logs<3 or changed):
            logger.info('HUIREN_RX_SAMPLE read=%s bytes=%s measuring=%s channel=%s prefix128=%s bad_frame=%s',
                self._rx_reads,len(raw),self._measuring,self._active_channel,raw[:128].hex(),self._parser.last_bad_frame)
            self._raw_logs+=1
        if now-self._diag_at>=2:
            self._observed_rate=(self._parser.frames_ok-self._diag_frames)/(now-self._diag_at)
            self._rate_mismatch_windows=self._rate_mismatch_windows+1 if self._observed_rate>self.sampling_rate*1.6 else 0
            if self._rate_mismatch_windows>=2:
                self._rate_fault=f'实际有效帧速率约 {self._observed_rate:.0f}/秒，高于配置 {self.sampling_rate} Hz；请确认固件采样率命令后重新连接'
                self._rows.clear()
                if self._capture:self._capture_fault(self._rate_fault)
            logger.info('HUIREN_RX_SUMMARY %s',json.dumps(self._diagnostics(),ensure_ascii=False))
            self._diag_at=now;self._diag_frames=self._parser.frames_ok

    def _diagnostics(self):
        return dict(port=self.config['serialPort'],firmware=self.config['firmware'],baudRate=self.config['baudRate'],gain=self.config['gain'],channelMap=self.config['channelMap'],crcByteOrder=self._parser.selected,lastBadFrameHex=self._parser.last_bad_frame,lastValidFrameHex=self._parser.last_valid_frame.hex() if self._parser.last_valid_frame else None,
            serialDtr=self.config['serialDtr'],serialRts=self.config['serialRts'],rateControl=self.config['rateControl'],startMode=self.config['startMode'],validatedRows=self._received,
            configuredRate=self.sampling_rate,observedFramesPerSecond=round(self._observed_rate,1) if self._observed_rate is not None else None,
            rxBytes=self._rx_bytes,rxReads=self._rx_reads,queueSamples=len(self._queue),readerAlive=bool(self._reader and self._reader.is_alive()),rateMismatch=self._rate_fault,
            lastRxAgeSeconds=round(time.monotonic()-self._last_rx,2) if self._last_rx is not None else None,
            lastValidFrameAgeSeconds=round(time.monotonic()-self._last_valid,2) if self._last_valid is not None else None,
            validFrames=self._parser.frames_ok,checksumErrors=self._parser.crc_errors,lostFrames=self._parser.dropped,
            maxRxGapSeconds=round(self._max_rx_gap,3),readLatencyMs=round(self._read_latency_ms,1),queuePeakSamples=self._queue_peak,lastDrainAgeSeconds=round(time.monotonic()-self._last_drain,2) if self._last_drain is not None else None,discardedBytes=self._parser.discarded_bytes,windowResets=self._window_resets,channel=self._active_channel)

    def _pump(self,ser,generation):
        try:
            while generation==self._generation and not self._cancel.is_set():
                epoch=self._capture_epoch
                read_started=time.monotonic()
                raw=ser.read(min(max(1,getattr(ser,'in_waiting',0)),16384))
                self._read_latency_ms=(time.monotonic()-read_started)*1000
                if not raw:continue
                with self._cv:
                    if epoch!=self._capture_epoch:continue
                    bad_before=self._parser.crc_errors
                    rows=self._parser.feed(raw)
                    self._diagnose_rx(raw,bad_before)
                    for row in rows:
                        self._battery=row['battery'];self._received+=1
                        if not self._capture:continue
                        if self.config['firmware']=='vendor_crc' and row['cnt']!=self.sampling_rate:
                            self._capture_fault('CNT 采样率与配置不符；请核对固件版本及采样率，未自动改写时间轴');continue
                        if row['gap']:
                            if self._measuring:
                                # Require a new contiguous window. Never stitch across gaps.
                                self._queue.clear();self._window_resets+=1
                            else:
                                self._queue.append(HuirenDataGap(row['gap']))
                                logger.warning('HUIREN_DATA_GAP missing=%s seq=%s; link retained',row['gap'],row['seq'])
                        if len(self._queue)>=self.sampling_rate*5:
                            if self._measuring:
                                self._queue.clear();self._window_resets+=1
                            else:
                                self._capture_fault('慧仁创欣接收积压溢出，当前连续采集已中止');continue
                        self._queue.append(row['raw']);self._queue_peak=max(self._queue_peak,len(self._queue))
                    self._cv.notify_all()
        except Exception as error:
            logger.exception('HUIREN_READER_EXIT port=%s',self.config['serialPort'])
            with self._cv:self._capture_fault(str(error))

    def _take(self,count,timeout=4):
        deadline=time.monotonic()+timeout
        with self._cv:
            while True:
                # Return the valid prefix before a gap; the next read reports the boundary.
                gap_at=next((i for i,v in enumerate(self._queue) if isinstance(v,HuirenDataGap)),None)
                if gap_at==0:raise self._queue.popleft()
                if gap_at is not None:count=min(count,gap_at)
                if len(self._queue)>=count:break
                if self._fault:raise self._fault
                if self._measuring and self._measure_cancel.is_set():raise RuntimeError('阻抗检测已取消')
                if self._cancel.is_set() or not self.is_connected() or not self._capture:raise HuirenProtocolError('慧仁创欣数据读取已停止')
                left=deadline-time.monotonic()
                if left<=0:
                    logger.warning('HUIREN_WINDOW_TIMEOUT required=%s diagnostics=%s',count,json.dumps(self._diagnostics(),ensure_ascii=False))
                    raise HuirenProtocolError('慧仁创欣未收到足够的有效帧；请检查串口、固件协议、校验与启动命令')
                self._cv.wait(min(.1,left))
            if self._fault:raise self._fault
            return np.asarray([self._queue.popleft() for _ in range(count)],dtype=np.float64)
    def _begin(self):
        if self._dirty:raise HuirenProtocolError('阻抗关闭/增益恢复未确认，请重新连接')
        if not self.is_connected():raise HuirenProtocolError('慧仁创欣设备未连接')
        if self._fault:raise self._fault
        self._ensure_output()
        if self._rate_fault:raise HuirenProtocolError(self._rate_fault)
        with self._cv:
            self._capture_epoch+=1;self._queue.clear();self._parser.buffer.clear();self._parser.pending.clear();self._parser.last_seq=None;self._capture=True
        if self.config['firmware']=='vendor_crc':self._send('bs')
    def start_stream(self):
        if not self.active_indices:raise ValueError('请先绑定至少一个电极位置，再开始采集')
        if self._dirty:raise HuirenProtocolError('阻抗关闭/增益恢复未确认，请重新连接')
        if self._measuring:raise RuntimeError('慧仁创欣阻抗检测尚未结束')
        if not self._capture:
            self._begin()
            try:
                for attempt in range(4):
                    try:self._take(3);break
                    except HuirenDataGap:
                        if attempt==3:raise HuirenProtocolError('启动时连续数据不足，请检查USB链路')
            except Exception:self.stop_stream();raise
        self._streaming=True
    def prepare_collection(self):self.start_stream();self._streaming=False
    def resume_preview(self):self._streaming=True
    def pause_preview(self):self._streaming=False
    def read_chunk(self,point_num=None):
        if self._measuring:raise HuirenProtocolError('阻抗数据不能用于正式采集')
        count=int(point_num or self.chunk_samples);raw=self._take(count)
        if self._dirty:raise HuirenProtocolError('硬件增益未恢复')
        count=len(raw);self._samples+=count;self._last_drain=time.monotonic()
        return (raw[:,self.active_indices]*(4.5/self.config['gain']/(8388608-1)*1e6)).T,np.arange(count)/self.sampling_rate
    def stop_stream(self):
        was=self._capture;self._streaming=False
        with self._cv:self._capture_epoch+=1;self._capture=False;self._queue.clear();self._cv.notify_all()
        if self.is_connected() and (self.config['firmware']=='vendor_crc' or self._started_by_command):
            try:self._send('ss');self._started_by_command=False
            except Exception as error:
                self._dirty=True;self._log('warning','停止串口流失败：'+str(error));return False
        return True
    def get_impedance(self,channel):
        if self._capture:raise RuntimeError('请先停止正式采集，再测阻抗')
        if not self.supports_impedance:raise ValueError('当前固件缺少厂家确认的阻抗关闭和增益命令，未启动电流注入')
        if not 1<=int(channel)<=32:raise ValueError('阻抗通道必须为 1–32 硬件序号')
        if int(channel)-1 not in self.active_indices:raise ValueError('该硬件CH尚未绑定电极位置，未启动阻抗检测')
        if not self._op.acquire(blocking=False):raise RuntimeError('已有慧仁创欣阻抗操作')
        ser=self._serial;generation=self._generation;self._measure_cancel.clear();self._measuring=True;self._active_channel=int(channel)
        self._rows.pop(int(channel),None) # A failed retest must not retain a previous green result.
        try:
            if self._capture:raise RuntimeError('请先停止正式采集，再测阻抗')
            if self._dirty:raise HuirenProtocolError('阻抗关闭/增益恢复未确认，请重新连接')
            if self._rate_fault:raise HuirenProtocolError(self._rate_fault)
            if not self.is_connected() or not self._reader or not self._reader.is_alive():
                raise HuirenProtocolError('串口读取线程已停止，请重新连接')
            with self._cv:
                self._fault=None;self._queue.clear();self._parser.last_seq=None
            self._ensure_output()
            self._dirty=True
            logger.info('HUIREN_MEASURE_START channel=%s diagnostics=%s',channel,json.dumps(self._diagnostics(),ensure_ascii=False))
            self._send(self._off_cmd(),ser)
            on=f'imp {channel}' if self.config['firmware']=='eegpro_sum' else f'z{channel}'
            if self.config['firmware']=='eegpro_sum':
                self._send(on,ser);self._send(self._gain_cmd(1),ser)
            else:
                self._send(self._gain_cmd(1),ser);self._send(on,ser)
            time.sleep(.1)
            # Start only a measurement stream; do not expose it to recorder or MI/SSVEP.
            with self._cv:
                self._capture_epoch+=1;self._queue.clear();self._parser.buffer.clear();self._parser.pending.clear();self._parser.last_seq=None;self._capture=True
            if self.config['firmware']=='vendor_crc':self._send('bs',ser)
            else:self._ensure_output()
            raw=self._take(self.sampling_rate*3,timeout=6)[:,int(channel)-1]
            if generation!=self._generation or self._measure_cancel.is_set():raise RuntimeError('阻抗检测已取消')
            row=impedance_row(raw,self.sampling_rate,self.hardware_labels[int(channel)-1],int(channel));self._rows[int(channel)]=row
            logger.info('HUIREN_MEASURE_RESULT channel=%s result=%s',channel,json.dumps(row,ensure_ascii=False))
        finally:
            try:
                if generation==self._generation and self._serial is ser:
                    errors=[]
                    for command in (self._off_cmd(),self._gain_cmd(self.config['gain'])):
                        try:self._send(command,ser)
                        except Exception as error:errors.append(error)
                    try:
                        if self.stop_stream() is False:errors.append(HuirenProtocolError('停止阻抗数据流未确认'))
                    except Exception as error:errors.append(error)
                    if errors:
                        logger.error('HUIREN_RESTORE_FAILED channel=%s error=%s',channel,errors[0]);raise errors[0]
                    logger.info('HUIREN_RESTORE_SENT channel=%s gain=%s (write completed; firmware ACK unavailable)',channel,self.config['gain'])
                    self._dirty=False
                    # Discard settling data at normal gain before allowing collection.
                    time.sleep(.15)
                    with self._cv:self._queue.clear()
            finally:self._measuring=False;self._active_channel=None;self._op.release()
        return self.contact_snapshot()
    def cancel_impedance(self):self._measure_cancel.set()
    def contact_snapshot(self):
        now=time.time()*1000;rows=[]
        for index in self.active_indices:
            i=index+1;label=self.hardware_labels[index]
            r=dict(self._rows.get(i) or dict(channel=label,hardwareChannel=i,value=None,level='unknown',unit='kΩ',required=True))
            if now-r.get('measuredAt',0)>300000:r.update(value=None,level='unknown')
            rows.append(r)
        counts={k:sum(r['level']==k for r in rows) for k in ('good','acceptable','poor','unknown')}
        passed=counts['good']+counts['acceptable']==len(self.active_indices) and bool(self.active_indices) and not self._dirty and not self._measuring
        return dict(channels=rows,summary=dict(total=len(rows),requiredTotal=len(rows),**counts,requiredGood=counts['good'],requiredAcceptable=counts['acceptable'],requiredPoor=counts['poor'],requiredUnknown=counts['unknown'],levelsPassed=passed,passed=passed),
          mapping=self.mapping_snapshot(),updatedAt=int(now),source=HRCX_ID,metric='lead_off_impedance',unit='kΩ',stableReadings=1 if passed else 0,stableRequired=1,
          rule='6 nA / 31.25 Hz；小于300 kΩ绿，300–750黄，大于750红',simulated=False)
    def disconnect(self):
        self._generation+=1;self._cancel.set();self._streaming=False;self._capture=False
        ser=self._serial;self._serial=None;errors=[]
        if ser:
            commands=([self._off_cmd()] if self.supports_impedance else [])+[self._gain_cmd(self.config['gain'])]
            if self.config['firmware']=='vendor_crc' or self._started_by_command:commands.append('ss')
            for command in commands:
                try:self._send(command,ser)
                except Exception as error:errors.append(error)
            try:ser.close()
            except Exception as error:errors.append(error)
        with self._cv:self._queue.clear();self._cv.notify_all()
        if self._reader and self._reader is not threading.current_thread():self._reader.join(1)
        self._rows={}
        if errors:
            self._dirty=True
            self._log('warning','串口已释放；硬件停止/增益恢复未确认：'+str(errors[0]))
    def close(self):self.disconnect()
    def status_snapshot(self):
        return dict(status='connected' if self.is_connected() else 'disconnected',streaming=self._streaming,
          deviceProfileId=HRCX_ID,deviceName='慧仁创欣 EEGPro 32',samplingRate=self.sampling_rate,channelCount=self.channel_count,channelLabels=list(self.channel_labels),streamChannelCount=32,channelMapping=self.mapping_snapshot(),
          streamFormat=('CRC16/CCITT-FALSE' if self.config['firmware']=='vendor_crc' else 'Checksum16')+' / '+str(self._parser.selected or '待验证'),
          dataValidated=self._samples>0 and self._fault is None,sdkVersion='Huiren USB serial 104B',sdkPath=self.config['serialPort'],
          sdkPendingOperation=self._measuring,contactReadFaulted=self._dirty and not self._measuring,impedanceActiveChannel=self._active_channel,
          huiren=dict(firmware=self.config['firmware'],validFrames=self._parser.frames_ok,checksumErrors=self._parser.crc_errors,lostFrames=self._parser.dropped,duplicateFrames=self._parser.duplicates,batteryPercent=self._battery,fault=str(self._fault) if self._fault else None,diagnostics=self._diagnostics()),
          capabilities=dict(rawEeg=True,softwareMarkers=True,hardwareTrigger=False,impedance=self.supports_impedance,vendorAlgorithms=False))

def impedance_row(raw,rate,label,channel):
    raw=np.asarray(raw,dtype=float);uv=raw*4.5/(8388608-1)*1e6
    sos=np.vstack((butter(4,28.25,btype='highpass',fs=rate,output='sos'),butter(4,34.25,btype='lowpass',fs=rate,output='sos')))
    filtered=sosfilt(sos,uv);rms=float(np.std(filtered[-min(rate,2000):]));reasons=[]
    if not math.isfinite(rms) or rms<1e-6:level='unknown';value=None;reasons=['未检出有效注入分量']
    else:
        value=max(0,math.sqrt(2)*rms*1e-6/6e-9-4700)/1000
        level='good' if value<300 else 'acceptable' if value<=750 else 'poor'
    if np.any(np.abs(raw)>=8388607*.99):level='poor';reasons.append('ADC 接近饱和')
    return dict(channel=label,hardwareChannel=channel,value=value,unit='kΩ',level=level,required=True,measuredAt=int(time.time()*1000),rmsUv=rms,failureReasons=reasons)
