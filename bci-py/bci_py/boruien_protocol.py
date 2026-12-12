"""Documented Boruien amplifier (108 bytes) and sync-box (29 bytes) framing."""
from __future__ import annotations
from dataclasses import dataclass
import ipaddress
import math
import numpy as np

EEG_HEADER=b'\xa1\x05'
SYNC_HEADER=b'\xaa\x56'
WAKE_PACKET=b'\xbb\x66\x01'

class BoruienDataGap(Exception):
    def __init__(self,missing=0,reason='脑电硬件包序号不连续'):
        self.missing=max(0,int(missing));super().__init__(reason)

@dataclass(frozen=True)
class Packet:
    kind: str
    raw: bytes
    @property
    def sequence_bytes(self):return self.raw[8:12] if self.kind=='eeg' else self.raw[3:7]
    def sequence(self,order='big'):return int.from_bytes(self.sequence_bytes,order)
    def adc(self,order='big',encoding='signed'):
        start,end=(12,108) if self.kind=='eeg' else (10,19)
        x=np.frombuffer(self.raw[start:end],dtype=np.uint8).reshape(-1,3).astype(np.int32)
        if order=='little':x=x[:,::-1]
        counts=(x[:,0]<<16)|(x[:,1]<<8)|x[:,2]
        if encoding=='offset_binary':return counts-0x800000
        return np.where(counts>=0x800000,counts-0x1000000,counts)

class FrameParser:
    """TCP boundaries are arbitrary; headers and lengths are fixed by protocol.

    A second complete consecutive frame is required before initial/re-sync lock.
    Sync-box bytes are never padded, concatenated or reshaped to 32 EEG rows.
    """
    def __init__(self):self.buffer=bytearray();self.locked=False;self.skipped=0;self.resyncs=0
    def feed(self,data,final=False):
        self.buffer.extend(data);out=[]
        while len(self.buffer)>=2:
            kind,size=('eeg',108) if self.buffer[:2]==EEG_HEADER else ('sync',29) if self.buffer[:2]==SYNC_HEADER else (None,0)
            if kind is None:
                hits=[p for p in (self.buffer.find(EEG_HEADER,1),self.buffer.find(SYNC_HEADER,1)) if p>=0]
                n=min(hits) if hits else len(self.buffer)-1
                if self.locked:
                    self.resyncs+=1;out.append(Packet('gap',b''))
                self.locked=False;self.skipped+=n;del self.buffer[:n];continue
            if len(self.buffer)<size:break
            if not self.locked:
                if len(self.buffer)<size+2:break
                nxt=self.buffer[size:size+2]
                nextsize=108 if nxt==EEG_HEADER else 29 if nxt==SYNC_HEADER else 0
                if not nextsize:
                    self.skipped+=1;del self.buffer[0];continue
                if len(self.buffer)<size+nextsize:break
                self.locked=True
            # Verify the NEXT boundary before releasing this sample. A dropped byte
            # must never make the next header become the last ADC byte of a row.
            if len(self.buffer)<size+2:
                if not (final and len(self.buffer)==size):break
            elif self.buffer[size:size+2] not in (EEG_HEADER,SYNC_HEADER):
                self.resyncs+=1;out.append(Packet('gap',b''));self.locked=False
                self.skipped+=1;del self.buffer[0];continue
            out.append(Packet(kind,bytes(self.buffer[:size])));del self.buffer[:size]
        return out

    def finish(self):
        return self.feed(b'',final=True)

def normalize_config(config):
    c=dict(config)
    c.setdefault('protocolMode','tcp108');c.setdefault('listenHost','0.0.0.0');c.setdefault('amplifierIP','');c.setdefault('syncIP','')
    c.setdefault('eegByteOrder','big');c.setdefault('sequenceByteOrder','big');c.setdefault('adcEncoding','signed')
    c.setdefault('adcReferenceVolts',5.0);c.setdefault('adcGain',24);c.setdefault('syncEnabled',True);c.setdefault('connectTimeout',30)
    c.setdefault('captureRaw',True)
    if c['protocolMode'] not in ('tcp108','sdk_compat'):raise ValueError('不支持的博瑞恩协议模式')
    if int(c['channelCount'])!=32 or int(c['samplingRate'])!=2000:raise ValueError('博瑞恩 108 字节协议固定为 32 通道、2000 Hz')
    for field in ('listenHost','amplifierIP','syncIP'):
        c[field]=str(c[field] or '').strip()
        if field=='listenHost' and not c[field]:c[field]='0.0.0.0'
        if c[field]:
            try:ipaddress.IPv4Address(c[field])
            except ValueError:raise ValueError(field+' 必须为 IPv4 地址')
    for field in ('eegByteOrder','sequenceByteOrder'):
        if c[field] not in ('big','little'):raise ValueError('字节序必须为大端或小端')
    if c['adcEncoding'] not in ('signed','offset_binary'):raise ValueError('不支持的 24 位编码')
    if int(c['adcGain']) not in (1,2,4,6,8,12,24):raise ValueError('硬件增益设置无效')
    c['adcGain']=int(c['adcGain']);c['adcReferenceVolts']=float(c['adcReferenceVolts'])
    if not math.isfinite(c['adcReferenceVolts']) or not 0.1<=c['adcReferenceVolts']<=10:raise ValueError('ADC 参考电压必须在 0.1–10 V 之间')
    c['connectTimeout']=int(c['connectTimeout'])
    if not 5<=c['connectTimeout']<=120:raise ValueError('连接等待时间必须在 5–120 秒之间')
    for field in ('tcpPort','udpPort'):
        c[field]=int(c[field])
        if not 1<=c[field]<=65535:raise ValueError('网络端口必须在 1–65535 之间')
    for field in ('syncEnabled','captureRaw'):
        if not isinstance(c[field],bool):raise ValueError(field+' 必须为布尔值')
    return c
