"""Huiren Chuangxin 104-byte EEGPro frames. Never used by the other vendors."""
from __future__ import annotations
from collections import deque
import re

HRCX_ID = 'huiren_eegpro32'
HRCX_LABELS = 'Fp1,Fp2,F7,F3,Fz,F4,F8,FC5,FC1,FC2,FC6,T7,C3,Cz,C4,T8,CP5,CP1,CP2,CP6,P7,P3,Pz,P4,P8,PO3,PO4,O1,Oz,O2,A1,A2'.split(',')

HRCX_POSITIONS = 'Fp1 Fp2 Fpz AF3 AF4 AFz F7 F3 Fz F4 F8 FT7 FC5 FC3 FC1 FCz FC2 FC4 FC6 FT8 T7 C3 Cz C4 T8 TP7 CP5 CP3 CP1 CPz CP2 CP4 CP6 TP8 P7 P3 Pz P4 P8 PO7 PO3 POz PO4 PO8 O1 Oz O2 A1 A2'.split()

class HuirenDataGap(Exception):
    """Known missing sequence positions; keep the physical link and never fabricate samples."""
    def __init__(self,missing):
        self.missing=int(missing)
        super().__init__(f'慧仁创欣数据缺口：至少 {self.missing} 个采样点')

class HuirenProtocolError(ConnectionError):
    pass

def defaults():
    return dict(serialPort='', baudRate=2000000, firmware='vendor_crc', samplingRate=250, gain=24,
        channelCount=32, channelLabels=[f'CH{i:02d}' for i in range(1,33)], channelMap=[None]*32, rateControl='keep',startMode='auto',crcByteOrder='auto',
        gainCommand='', rateCommand='', impedanceOff='', serialDtr=False, serialRts=False)

def normalize_huiren_config(config):
    unknown=set(config or {})-set(defaults())
    if unknown: raise ValueError('慧仁创欣配置包含其它设备或未知参数：'+','.join(sorted(unknown)))
    c={**defaults(),**(config or {})}
    if c['firmware'] not in ('vendor_crc','eegpro_sum'): raise ValueError('慧仁创欣固件协议无效')
    for key in ('serialDtr','serialRts'):
        if type(c[key]) is not bool:raise ValueError('串口控制线必须为布尔值')
    c['serialPort']=str(c['serialPort']).strip()
    if len(c['serialPort'])>128 or any(ch in c['serialPort'] for ch in '\r\n\x00'): raise ValueError('串口名称无效')
    for k in ('samplingRate','gain','baudRate','channelCount'):c[k]=int(c[k])
    if c['samplingRate'] not in (250,500,1000): raise ValueError('当前接入仅支持 250/500/1000 Hz')
    if c['gain'] not in (1,2,4,6,8,12,24): raise ValueError('增益无效')
    if c['baudRate'] not in (460800,921600,1000000,2000000): raise ValueError('波特率无效')
    if c['samplingRate']*104>c['baudRate']/10*.9: raise ValueError('串口带宽不足，请降低采样率或提高波特率')
    if c['channelCount']!=32:raise ValueError('慧仁创欣硬件流必须为32通道')
    mapping=c['channelMap']
    if not isinstance(mapping,list) or len(mapping)!=32:raise ValueError('channelMap 必须按CH01到CH32提供32项')
    canonical={p.upper():p for p in HRCX_POSITIONS};normalized=[]
    for position in mapping:
        if position is None or position=='':normalized.append(None)
        elif isinstance(position,str) and position.upper() in canonical:normalized.append(canonical[position.upper()])
        else:raise ValueError('不支持的慧仁电极位置')
    used=[p for p in normalized if p]
    if len(set(used))!=len(used):raise ValueError('一个电极位置只能绑定一个硬件CH')
    c['channelMap']=normalized
    c['channelLabels']=[position or f'CH{i+1:02d}' for i,position in enumerate(normalized)]
    if c['rateControl'] not in ('keep','set'):raise ValueError('采样率控制模式无效')
    if c['startMode'] not in ('auto','continuous','bs'):raise ValueError('数据输出模式无效')
    if c['crcByteOrder'] not in ('auto','big','little'):raise ValueError('CRC 字节序无效')
    for key,pattern in [('gainCommand',r'sg\s?\{gain\}'),('rateCommand',r'ssr\s?\{code\}')]:
        c[key]=str(c[key]).strip()
        if c[key] and not re.fullmatch(pattern,c[key]):raise ValueError(key+' 必须使用该固件的单条命令模板')
    c['impedanceOff']=str(c['impedanceOff']).strip()
    if c['impedanceOff'] and (len(c['impedanceOff'])>40 or not re.fullmatch(r'[A-Za-z0-9 _-]+',c['impedanceOff'])):raise ValueError('阻抗关闭命令必须是厂家确认的单条 ASCII 命令')
    if c['firmware']=='eegpro_sum' and any(c[k] for k in ('gainCommand','rateCommand','impedanceOff')):raise ValueError('EEGPro 累加协议使用固定 gain/~ /imp 命令，不能套用 Word 固件命令')
    if c['firmware']=='vendor_crc':
        if c['samplingRate']!=250 and c['rateControl']=='set' and not c['rateCommand']:raise ValueError('非默认采样率需要先填写厂家确认的 ssr 命令模板')
        if c['gain']!=24 and not c['gainCommand']:raise ValueError('非默认增益需要先填写厂家确认的 sg 命令模板')
    return c

def crc16_ccitt_false(data):
    crc=0xffff
    for b in data:
        crc^=b<<8
        for _ in range(8):crc=((crc<<1)^0x1021)&0xffff if crc&0x8000 else (crc<<1)&0xffff
    return crc

class HuirenFrameParser:
    def __init__(self,firmware='vendor_crc',byte_order='auto'):
        self.firmware=firmware;self.byte_order=byte_order;self.buffer=bytearray();self.frames_ok=0;self.crc_errors=0
        self.dropped=0;self.duplicates=0;self.last_seq=None;self.selected=None;self.candidate=None;self.pending=[];self.last_bad_frame=None;self.last_valid_frame=None;self.discarded_bytes=0
    def feed(self,data):
        # Drain complete frames before bounding leftovers; high throughput reads are not truncated.
        self.buffer.extend(data);out=[]
        while True:
            at=self.buffer.find(b'\xa5\x5a')
            if at<0:
                tail=self.buffer[-1:] if self.buffer.endswith(b'\xa5') else b''
                self.discarded_bytes+=len(self.buffer)-len(tail);self.buffer[:]=tail;break
            if at:self.discarded_bytes+=at;del self.buffer[:at]
            if len(self.buffer)<104:break
            f=bytes(self.buffer[:104]);calc=sum(f[:102])&0xffff if self.firmware=='eegpro_sum' else crc16_ccitt_false(f[:102])
            orders=['big'] if self.firmware=='eegpro_sum' else ([self.byte_order] if self.byte_order!='auto' else ['big','little'])
            if self.selected:orders=[self.selected]
            matches=[o for o in orders if int.from_bytes(f[102:104],o)==calc]
            if not matches:
                self.last_bad_frame=f.hex();self.discarded_bytes+=1
                self.crc_errors+=1;self.pending=[];self.candidate=None;del self.buffer[:1];continue
            order=matches[0];self.last_valid_frame=f;del self.buffer[:104];self.frames_ok+=1
            raw=[int.from_bytes(f[5+i*3:8+i*3],'big',signed=True) for i in range(32)]
            row=dict(seq=f[2],cnt=int.from_bytes(f[3:5],'big'),raw=raw,battery=f[101])
            if not self.selected:
                # Symmetric check bytes cannot establish CRC endianness on their own.
                candidate=self.candidate if len(matches)>1 else order
                if candidate is None:continue
                if candidate!=self.candidate:self.pending=[];self.candidate=candidate
                self.pending.append(row)
                if len(self.pending)<3:continue
                self.selected=candidate;rows=self.pending;self.pending=[]
            else:rows=[row]
            for r in rows:
                delta=(r['seq']-self.last_seq)&255 if self.last_seq is not None else 1
                if delta==0:self.duplicates+=1;continue
                r['gap']=max(0,delta-1);self.dropped+=r['gap'];self.last_seq=r['seq'];out.append(r)
        return out
