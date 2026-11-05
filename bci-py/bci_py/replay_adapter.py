"""Offline EEG as a paced virtual acquisition device. Never calls a hardware SDK."""
import csv
import os
import threading
import time
from pathlib import Path
import numpy as np

REPLAY_ID = 'offline_replay'
DEMO_LABELS = 'FP1,FP2,F7,F3,FZ,F4,F8,FC5,FC1,FC2,FC6,T7,C3,CZ,C4,T8,CP5,CP1,CP2,CP6,P7,P3,PZ,P4,P8,PO3,PO4,O1,OZ,O2,A1,A2'.split(',')


def normalize_replay_config(config):
    c = dict(config or {})
    c['sourceMode'] = str(c.get('sourceMode', 'demo'))
    if c['sourceMode'] not in ('demo', 'file'): raise ValueError('回放来源应为 demo 或 file')
    c['filePath'] = str(c.get('filePath', '')).strip()
    if c['sourceMode'] == 'file' and not c['filePath']: raise ValueError('请选择 EEG 文件或输入完整文件路径')
    c['loop'] = c.get('loop', True) is True
    c['chunkMs'] = int(c.get('chunkMs', 100))
    if c['chunkMs'] not in (100,250,500): raise ValueError('数据块为 100 / 250 / 500 毫秒')
    c['samplingRate'] = int(c.get('samplingRate', 500))
    if not 100 <= c['samplingRate'] <= 16000: raise ValueError('采样率范围为 100–16000 Hz')
    c['csvHasTime'] = c.get('csvHasTime', True) is True
    c['csvUnit'] = str(c.get('csvUnit', 'uV'))
    if c['csvUnit'] not in ('uV','mV','V'): raise ValueError('CSV 单位为 uV / mV / V')
    labels = c.get('channelLabels') or []
    if isinstance(labels,str): labels = [x.strip() for x in labels.replace('，',',').split(',') if x.strip()]
    if not isinstance(labels,list): raise ValueError('通道名称须为列表或逗号分隔文本')
    c['channelLabels'] = [str(x).strip().upper() for x in labels]
    if len(set(c['channelLabels'])) != len(c['channelLabels']): raise ValueError('通道名称不能重复')
    return c


class ReplayAdapter:
    def __init__(self, config=None, log_fn=None):
        self.config = normalize_replay_config(config)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.reader = None
        self.matrix = None
        self.channel_labels = []
        self.sampling_rate = self.config['samplingRate']
        self._connected = self.streaming = self.paused = False
        self.cursor = self.loops = 0
        self.file_indices = []
        self.factors = []
        self.annotations = []
        self.file_path = None
        try:
            if self.config['sourceMode'] == 'file': self._load_file()
            else:
                self.channel_labels = self.config['channelLabels'] or list(DEMO_LABELS)
                self.total_samples = self.sampling_rate * 1800
            if not 1 <= len(self.channel_labels) <= 128 or len(set(self.channel_labels)) != len(self.channel_labels):
                raise ValueError('回放需 1–128 个不重复的通道名称')
            if any(not l for l in self.channel_labels): raise ValueError('通道名称不能为空')
            self.channel_count = len(self.channel_labels)
            self.chunk_samples = max(1, round(self.sampling_rate * self.config['chunkMs'] / 1000))
            self.contact_values = {l:50. for l in self.channel_labels}
        except Exception:
            if self.reader is not None:self.reader.close()
            raise

    def _load_file(self):
        p = Path(os.path.expandvars(self.config['filePath'])).expanduser().resolve()
        if not p.is_file(): raise ValueError('找不到本地 EEG 文件：' + str(p))
        self.file_path = p
        name = p.name
        self.file_name = name[33:] if p.parent.name == 'virtual-replay-inputs' and len(name) > 33 and name[32] == '-' else name
        self.factors = []
        suffix = p.suffix.lower()
        if suffix in ('.edf','.bdf'):
            import pyedflib
            self.reader = pyedflib.EdfReader(str(p))
            original = self.reader.getSignalLabels()
            self.file_indices = [i for i,l in enumerate(original) if 'annotation' not in l.lower() and l.strip().upper() not in ('TRG','TRIGGER','STATUS','STI 014')]
            if not self.file_indices: raise ValueError('文件没有可回放 EEG 通道')
            rates = [self.reader.getSampleFrequency(i) for i in self.file_indices]
            rate = rates[0]
            if not 100 <= rate <= 16000 or abs(rate-round(rate)) > 1e-6 or any(abs(r-rate)>1e-6 for r in rates):
                raise ValueError('EDF/BDF EEG 通道需使用相同、整数的 100–16000 Hz 采样率；请先统一采样率')
            self.sampling_rate = round(rate)
            sizes = self.reader.getNSamples()
            self.total_samples = min(int(sizes[i]) for i in self.file_indices)
            self.channel_labels = [original[i].strip().upper() for i in self.file_indices]
            for i in self.file_indices:
                unit=self.reader.getPhysicalDimension(i).strip().lower().replace('μ','u').replace('µ','u')
                if unit not in ('uv','mv','v','nv'): raise ValueError('EDF/BDF EEG 单位不明确：'+repr(unit)+'，请先转换为 µV')
                self.factors.append({'uv':1.,'mv':1000.,'v':1e6,'nv':.001}[unit])
            try:
                starts,durations,texts=self.reader.readAnnotations()
                self.annotations=[dict(time=float(a),duration=float(b),text=str(t)) for a,b,t in zip(starts,durations,texts)]
            except Exception:self.annotations=[]
        elif suffix in ('.csv','.tsv','.txt'):
            if p.stat().st_size > 50*1024*1024: raise ValueError('CSV 回放上限 50 MiB；大文件请转换为 EDF/BDF')
            with p.open(encoding='utf-8-sig',newline='') as f:
                first=f.readline().strip()
            delimiter='\t' if '\t' in first else ','
            fields=next(csv.reader([first],delimiter=delimiter))
            try:[float(v) for v in fields]; header=False
            except ValueError:header=True
            x=np.loadtxt(p,delimiter=delimiter,skiprows=int(header),dtype=float,ndmin=2,encoding='utf-8-sig')
            if not np.isfinite(x).all():raise ValueError('CSV 存在空白、NaN 或无限值；不能跳过单通道样本破坏对齐')
            if self.config['csvHasTime']:
                if x.shape[1] < 2 or len(x)<3:raise ValueError('CSV 需要以秒为单位的时间列和至少一个 EEG 通道')
                d=np.diff(x[:,0]);dt=float(np.median(d))
                if np.any(d<=0) or not np.allclose(d,dt,rtol=.02,atol=1e-6):raise ValueError('CSV 时间列必须严格递增且等间隔，单位为秒')
                rate=1/dt
                if abs(rate-round(rate))>max(.02,rate*.001) or not 100<=round(rate)<=16000:raise ValueError('CSV 时间列推算的采样率不在 100–16000 Hz 整数范围')
                self.sampling_rate=round(rate);x=x[:,1:];fields=fields[1:]
            self.channel_labels=[l.strip().upper() for l in fields] if header else [f'CH{i+1}' for i in range(x.shape[1])]
            self.matrix=x.T.copy()*{'uV':1.,'mV':1000.,'V':1e6}[self.config['csvUnit']]
            self.total_samples=x.shape[0]
        else:raise ValueError('支持 EDF / BDF / CSV / TSV 文件')
        if self.total_samples < self.sampling_rate:raise ValueError('至少需要一秒 EEG 数据')
        if self.config['channelLabels']:
            if len(self.config['channelLabels'])!=len(self.channel_labels):raise ValueError('重命名通道数量须与文件实际 EEG 通道数一致')
            self.channel_labels=list(self.config['channelLabels'])

    def connect(self):
        with self.lock:
            if self.reader is None and self.file_path and self.matrix is None:self._load_file()
            self._connected=True;self.cancel.clear()
    def start_stream(self):
        with self.lock:
            if not self._connected:raise RuntimeError('device is not connected')
            if self.cursor >= self.total_samples:self.cursor=0
            self.cancel.clear();self.streaming=True;self.paused=False
    def stop_stream(self):
        self.cancel.set()
        with self.lock:self.streaming=False;self.paused=False
    def close(self):
        self.stop_stream()
        with self.lock:
            self._connected=False
            if self.reader is not None:self.reader.close();self.reader=None
    def ensure_ready(self):self.connect()
    def set_paused(self, paused):
        with self.lock:
            if not self.streaming:raise ValueError('请先开始采集再暂停/恢复回放')
            self.paused=bool(paused)
    def seek(self, seconds):
        with self.lock:
            if self.streaming:raise ValueError('请停止采集后再定位')
            seconds=float(seconds)
            if not np.isfinite(seconds) or not 0<=seconds<self.total_samples/self.sampling_rate:raise ValueError('定位时间超出文件范围')
            self.cursor=round(seconds*self.sampling_rate);self.loops=0
    def set_contact(self, values):
        with self.lock:
            if self.streaming:raise ValueError('请停止采集后再调整模拟接触质量')
            out=dict(self.contact_values)
            for label,value in values.items():
                label=str(label).upper()
                if label not in out:raise ValueError('未知通道：'+label)
                value=float(value)
                if not np.isfinite(value) or not 0<=value<=5000:raise ValueError('模拟接触值应为 0–5000 µV')
                out[label]=value
            self.contact_values=out
    def get_impedance(self):
        with self.lock:
            if not self._connected:raise RuntimeError('device is not connected')
            return dict(self.contact_values)
    def _segment(self,start,n):
        if self.matrix is not None:return self.matrix[:,start:start+n].copy()
        if self.reader is not None:return np.array([self.reader.readSignal(i,start,n)*f for i,f in zip(self.file_indices,self.factors)])
        t=np.arange(start,start+n)/self.sampling_rate
        return np.array([15*np.sin(2*np.pi*(9+i%5)*t+i)+5*np.sin(2*np.pi*20*t+i*.3)+2*np.sin(2*np.pi*.7*t) for i in range(self.channel_count)])
    def read_chunk(self):
        with self.lock:
            if not self._connected:raise RuntimeError('device is not connected')
            if not self.streaming or self.paused:
                data=None;n=0
            else:
                original_cursor, original_loops = self.cursor, self.loops
                parts=[];remaining=self.chunk_samples
                while remaining:
                    if self.cursor>=self.total_samples:
                        if not self.config['loop']:break
                        self.cursor=0;self.loops+=1
                    n=min(remaining,self.total_samples-self.cursor)
                    parts.append(self._segment(self.cursor,n));self.cursor+=n;remaining-=n
                if not parts:raise EOFError('回放文件已结束')
                data=np.concatenate(parts,axis=1);n=data.shape[1]
                if not np.isfinite(data).all():raise RuntimeError('回放 EEG 中存在非有限数据，采集已中止')
        cancelled = self.cancel.wait(n/self.sampling_rate if n else .1)
        if data is not None:
            with self.lock:
                if cancelled or self.paused:
                    self.cursor, self.loops = original_cursor, original_loops
                    return None,None
        if cancelled:return None,None
        if data is None:return None,None
        return data,np.arange(n)/self.sampling_rate
    def status_snapshot(self):
        with self.lock:
            return dict(status='connected' if self._connected else 'disconnected',streaming=self.streaming,
                        clientIp='local-replay',sdkVersion='virtual-replay-v1',sdkPath='offline_replay',
                        deviceProfileId=REPLAY_ID,deviceName='离线回放虚拟设备（测试）',samplingRate=self.sampling_rate,
                        channelCount=len(self.channel_labels),channelLabels=list(self.channel_labels),
                        capabilities=dict(rawEeg=True,softwareMarkers=True,hardwareTrigger=False,impedance=True,vendorAlgorithms=False),
                        dataSource='synthetic_demo' if self.config['sourceMode']=='demo' else 'offline_replay',
                        replay=dict(sourceMode=self.config['sourceMode'],fileName=self.file_name if self.file_path else '内置合成 EEG',
                                    positionSeconds=self.cursor/self.sampling_rate,durationSeconds=self.total_samples/self.sampling_rate,
                                    paused=self.paused,loop=self.config['loop'],loops=self.loops,channelLabels=list(self.channel_labels),
                                    samplingRate=self.sampling_rate,contactValues=dict(self.contact_values),
                                    annotationCount=len(self.annotations),testOnly=True))
    def drain_hardware_markers(self):return []
    def configure_mi(self,*args):raise ValueError('虚拟设备不提供厂家模型，请使用 MI 工作台本地模型')
    def train_model(self,*args):raise ValueError('虚拟设备不提供厂家训练，请使用 MI 工作台')
    def configure_ssvep(self,*args):raise ValueError('回放请使用项目1算法，不使用厂家 SDK')
