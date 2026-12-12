"""Independent multi-peer Boruien TCP receiver; never decode a sync box as EEG."""
from __future__ import annotations
from collections import deque
from datetime import datetime
from pathlib import Path
import json
import logging
import os
import socket
import threading
import time
import uuid
import numpy as np
from bci_py.boruien_protocol import FrameParser,BoruienDataGap,WAKE_PACKET
from bci_py.logging_config import _get_default_log_dir

class BoruienTcpAdapter:
    chunk_samples=250
    sampling_rate=2000
    channel_count=32
    device_profile_id='boruien_eeg32pro'
    def __init__(self,config,log_fn=None):
        self.config=dict(config);self.channel_labels=list(config['channelLabels']);self._log_fn=log_fn or (lambda *_:None)
        self._cv=threading.Condition(threading.RLock());self._stop=threading.Event();self._stop.set()
        self._listener=None;self._sockets=set();self._workers=[];self._peers={};self._generation=0
        self._connected=False;self._streaming=False;self.client_ip=None;self._active_eeg=None
        self._queue=deque();self._staging=[];self._contact=deque(maxlen=6000);self._markers=deque(maxlen=4096)
        self._stats={};self._fault=None;self._last_eeg=0;self._sample=0;self._diag=None
        self._reset_stats()
    def _reset_stats(self):
        self._stats=dict(eegFrames=0,syncFrames=0,missingSamples=0,duplicateEegFrames=0,sequenceResets=0,resyncBytes=0,
                         queueOverruns=0,markerOverruns=0,batteryRaw=None,leadOffHex=None)
    @property
    def streaming(self):return self._streaming
    @property
    def pending_io(self):return False
    def _log(self,level,text):self._log_fn(level,text)
    def _wake(self,hosts):
        # Bind each local interface before limited broadcast: no hard-coded /24 mask.
        sources={self.config['listenHost']} if self.config['listenHost']!='0.0.0.0' else {None}
        if sources=={None}:
            try:sources.update(a[4][0] for a in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET,socket.SOCK_DGRAM))
            except OSError:pass
        for source in sources:
            try:
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
                    s.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
                    if source:s.bind((source,0))
                    for host in hosts:
                        if host:
                            try:s.sendto(WAKE_PACKET,(host,self.config['udpPort']))
                            except OSError:pass
            except OSError:pass
    def connect(self):
        if self._listener is not None and self._fault:
            self.disconnect()
        with self._cv:
            if self._connected:return
            if self._listener is not None:raise RuntimeError('博瑞恩连接正在进行')
            self._generation+=1;gen=self._generation;self._stop.clear();self._fault=None
            self._queue.clear();self._staging.clear();self._contact.clear();self._markers.clear();self._peers.clear();self._reset_stats();self._sample=0
            self._diag=None
            if self.config['captureRaw']:
                try:
                    self._diag=Path(_get_default_log_dir())/('boruien-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]);self._diag.mkdir(parents=True)
                    (self._diag/'settings.json').write_text(json.dumps(self.config,ensure_ascii=False,indent=2),encoding='utf-8')
                except OSError as e:self._diag=None;self._log('warning','无法保存博瑞恩原始诊断：'+str(e))
            listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            try:
                if os.name=='nt':listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                else:listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                listener.bind((self.config['listenHost'],self.config['tcpPort']));listener.listen(8);listener.settimeout(.2)
            except OSError as e:
                listener.close();self._stop.set();raise ConnectionError('博瑞恩监听失败，请关闭占用端口的采集软件：'+str(e))
            self._listener=listener
            t=threading.Thread(target=self._accept,args=(listener,gen),daemon=True,name='boruien-listener');self._workers=[t];t.start()
        deadline=time.monotonic()+self.config['connectTimeout'];wake_at=0
        try:
            while time.monotonic()<deadline:
                with self._cv:
                    if self._generation!=gen or self._stop.is_set():raise ConnectionError('博瑞恩连接已取消')
                    if self._connected:return
                    if self._fault:raise ConnectionError(self._fault)
                    hosts={'255.255.255.255',self.config['amplifierIP'],self.config['syncIP']}
                    hosts.update(p['ip'] for p in self._peers.values())
                if time.monotonic()>=wake_at:self._wake(hosts);wake_at=time.monotonic()+2
                with self._cv:self._cv.wait(.1)
            seen=self._stats['syncFrames']
            raise TimeoutError(('已识别同步盒 29 字节数据，但未收到放大器 A1 05 / 108 字节脑电；请确认放大器开启并重连' if seen else '未收到放大器 108 字节脑电，请确认网络、防火墙和放大器电源'))
        except Exception:
            self.disconnect();raise
    def _accept(self,listener,gen):
        while not self._stop.is_set() and gen==self._generation:
            try:s,addr=listener.accept()
            except socket.timeout:continue
            except OSError:break
            with self._cv:
                if len(self._sockets)>=8 or len(self._peers)>=32 or gen!=self._generation:s.close();continue
                s.settimeout(.2);self._sockets.add(s)
                key=uuid.uuid4().hex[:10];self._peers[key]=dict(ip=addr[0],port=addr[1],kind='identifying',frames=0,bytes=0,sequence=None)
                t=threading.Thread(target=self._receive,args=(s,key,gen),daemon=True,name='boruien-peer');self._workers.append(t);t.start()
            self._wake({addr[0]})
    def _receive(self,s,key,gen):
        parser=FrameParser();last={};pending_marker=None;raw=None;saved=0;start=time.monotonic();closed_reason='peer_closed'
        try:
            if self._diag:
                try:raw=(self._diag/(key+'.bin')).open('wb')
                except OSError as e:self._log('warning','无法写入博瑞恩原始字节：'+str(e))
            while not self._stop.is_set() and gen==self._generation:
                try:b=s.recv(65536)
                except socket.timeout:continue
                if not b:break
                if raw and saved<4194304 and time.monotonic()-start<15:
                    part=b[:4194304-saved];raw.write(part);raw.flush();saved+=len(part)
                skipped=parser.skipped;packets=parser.feed(b)
                with self._cv:
                    if gen!=self._generation:break
                    p=self._peers[key];p['bytes']+=len(b);self._stats['resyncBytes']+=parser.skipped-skipped
                    for frame in packets:
                        if frame.kind=='gap':
                            if self._active_eeg==key:self._gap(0,'脑电帧重新同步')
                            continue
                        p['frames']+=1;p['kind']=frame.kind
                        expected=self.config['amplifierIP'] if frame.kind=='eeg' else self.config['syncIP']
                        if expected and p['ip']!=expected:p['ignored']='address_filter';continue
                        if frame.kind=='sync' and not self.config['syncEnabled']:p['ignored']='sync_disabled';continue
                        if frame.kind=='eeg':
                            if self._fault:continue
                            if self._active_eeg not in (None,key):p['ignored']='another_amplifier_selected';continue
                            if self._active_eeg is None:
                                self._active_eeg=key;self.client_ip=p['ip'];self._connected=True
                                self._log('info','已确认博瑞恩放大器：'+p['ip']+'，A1 05 / 108 字节 / 32 通道')
                            q=frame.sequence(self.config['sequenceByteOrder']);p['sequence']=q
                            if 'eeg' in last:
                                delta=(q-last['eeg'])&0xffffffff
                                if delta==0:self._stats['duplicateEegFrames']+=1;continue
                                if delta!=1:
                                    missing=delta-1 if 1<delta<2000000 else 0
                                    if not missing:self._stats['sequenceResets']+=1
                                    self._stats['missingSamples']+=missing;self._gap(missing,'脑电包序号不连续')
                            last['eeg']=q;self._last_eeg=time.monotonic();self._stats['eegFrames']+=1
                            self._stats['batteryRaw']=frame.raw[2];self._stats['leadOffHex']=frame.raw[3:8].hex()
                            scale=self.config['adcReferenceVolts']*1e6/(self.config['adcGain']*((1<<23)-1))
                            row=frame.adc(self.config['eegByteOrder'],self.config['adcEncoding']).astype(np.float64)*scale
                            self._contact.append(row)
                            if self._streaming:
                                self._staging.append(row)
                                if len(self._staging)>=self.chunk_samples:
                                    x=np.stack(self._staging,axis=1);self._staging.clear()
                                    if len(self._queue)>=32:
                                        self._queue.clear();self._stats['queueOverruns']+=1;self._queue.append(BoruienDataGap(0,'脑电处理队列超时'))
                                    self._queue.append(x)
                        else:
                            if p['frames']==1:self._log('info','已识别博瑞恩同步盒：'+p['ip']+'，AA 56 / 29 字节')
                            self._stats['syncFrames']+=1;p['sequence']=frame.sequence('big')
                            # Sync byte order is validated on the supplied real capture.
                            new=frame.raw[2];old=frame.raw[25];new_count=int.from_bytes(frame.raw[7:10],'big');old_count=int.from_bytes(frame.raw[26:29],'big')
                            mark=(new,new_count,old,old_count)
                            if mark!=pending_marker and (new or old or (pending_marker is not None and any(pending_marker))):
                                if len(self._markers)==self._markers.maxlen:self._stats['markerOverruns']+=1
                                self._markers.append(dict(value=new or old,markerAt=int(time.time()*1000),source='boruien_syncbox',timingBasis='software_receive_time',
                                    meta=dict(syncSequence=p['sequence'],markerNew=new,markerOld=old,newCount=new_count,oldCount=old_count,peer=p['ip'],rawHex=frame.raw.hex(),clockAlignedToEeg=False)))
                            pending_marker=mark
                    self._cv.notify_all()
        except Exception as e:
            closed_reason=str(e)
            if not self._stop.is_set():self._log('warning','博瑞恩接收连接结束：'+str(e))
        finally:
            if raw:raw.close()
            s.close()
            with self._cv:
                if gen==self._generation:
                    p=self._peers.get(key,{})
                    p.update(closed=True,savedRawBytes=saved,trailingBytes=len(parser.buffer),reason=closed_reason)
                    if self._active_eeg==key:
                        self._connected=False;self._fault='博瑞恩放大器连接已断开';self._streaming=False;self._staging.clear();self._queue.clear();self._queue.append(ConnectionError(self._fault));self._active_eeg=None
                    self._cv.notify_all()
                    if self._diag:
                        try:(self._diag/(key+'.json')).write_text(json.dumps(p,ensure_ascii=False,indent=2),encoding='utf-8')
                        except OSError:pass
                self._sockets.discard(s)
    def _gap(self,missing,reason):
        missing += len(self._staging)
        self._staging.clear();self._contact.clear()
        if self._streaming:self._queue.append(BoruienDataGap(missing,reason))
    def is_connected(self):
        with self._cv:return self._connected and not self._stop.is_set()
    def ensure_ready(self):
        if not self.is_connected():raise ConnectionError('博瑞恩放大器未连接')
    def prepare_collection(self):self.start_stream()
    def start_stream(self):
        with self._cv:
            self.ensure_ready()
            if not self._streaming:self._queue.clear();self._staging.clear();self._markers.clear();self._streaming=True
            self._cv.notify_all()
    def stop_stream(self):
        with self._cv:self._streaming=False;self._staging.clear();self._queue.clear();self._cv.notify_all()
    def pause_preview(self):
        pass  # Recording/MI consumers continue; only the UI preview is paused.
    def read_chunk(self,point_num=None):
        deadline=time.monotonic()+5
        with self._cv:
            while not self._queue:
                if not self._streaming:raise ConnectionError('脑电读取已停止')
                if self._fault:raise ConnectionError(self._fault)
                if time.monotonic()>deadline:raise ConnectionError('博瑞恩放大器超过 5 秒无完整脑电块')
                self._cv.wait(.1)
            item=self._queue.popleft()
            if isinstance(item,Exception):raise item
            t=np.arange(self._sample,self._sample+item.shape[1])/self.sampling_rate;self._sample+=item.shape[1]
            return item,t
    def get_impedance(self):
        self.ensure_ready()
        with self._cv:
            if len(self._contact)<self.sampling_rate:raise RuntimeError('请等待至少 1 秒真实脑电后再检查')
            x=np.stack(list(self._contact)[-self.sampling_rate:],axis=1)
        return np.ptp(x,axis=1).tolist()
    def drain_hardware_markers(self):
        with self._cv:items=list(self._markers);self._markers.clear();return items
    def set_marker(self,marker_time):pass
    def status_snapshot(self):
        with self._cv:
            return dict(status='connected' if self._connected else 'disconnected',clientIp=self.client_ip,
                streaming=self._streaming,ready=self._connected,sdkPendingOperation=False,sdkVersion=None,
                deviceProfileId='boruien_eeg32pro',deviceName='博瑞恩 WEEGO32-D',samplingRate=2000,channelCount=32,channelLabels=self.channel_labels,
                streamChannelCount=32,streamFormat='boruien108',dataValidated=self._connected,boruien=dict(protocol='tcp108',stats=dict(self._stats),peers=[dict(v) for v in self._peers.values()],diagnosticDirectory=str(self._diag or ''),
                    decodeParameters={k:self.config[k] for k in ('eegByteOrder','sequenceByteOrder','adcEncoding','adcReferenceVolts','adcGain')}),
                capabilities=dict(rawEeg=True,softwareMarkers=True,hardwareTrigger=bool(self.config['syncEnabled']),impedance=True,vendorAlgorithms=False))
    def disconnect(self):
        with self._cv:
            self._generation+=1;self._stop.set();self._connected=False;self._streaming=False;self._active_eeg=None;self.client_ip=None
            sockets=list(self._sockets);listener=self._listener;self._listener=None
            self._queue.clear();self._staging.clear();self._cv.notify_all()
            diag=self._diag;state=dict(stats=dict(self._stats),peers=[dict(v) for v in self._peers.values()])
        if listener:
            try:listener.close()
            except OSError:pass
        for s in sockets:
            try:s.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            s.close()
        for t in self._workers:
            if t is not threading.current_thread():t.join(.5)
        self._sockets.clear()
        if diag:
            try:(diag/'summary.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
            except OSError:pass
    close=disconnect
    def configure_ssvep(self,*a,**k):raise RuntimeError('108 字节模式请使用本地 SSVEP 算法')
    def configure_mi(self,*a,**k):raise RuntimeError('108 字节模式请使用本地 MI 模型')
    def set_algorithm(self,*a,**k):raise RuntimeError('厂家算法仅在厂家模块兼容模式可用')
    def start_classify(self):raise RuntimeError('厂家算法仅在厂家模块兼容模式可用')
    def is_classify_finished(self):return False
    def get_classify_result(self):return 0
