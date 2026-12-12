"""Bounded passive acquisition telemetry; never reads the serial port or edits EEG."""
from collections import deque
import threading,time,logging
import numpy as np
logger=logging.getLogger(__name__)
class AcquisitionMonitor:
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.lock=threading.RLock();self.reset()
    def reset(self):
        with self.lock:
            self.started=self.clock();self.last_data=None;self.last_emit=0;self.last_log=0;self.samples=0;self.chunks=0;self.gaps=0;self.missing=0;self.rate=0;self.labels=[]
            self.history=deque(maxlen=3600);self.events=deque(maxlen=120);self.current=[];self.raw_tail=[];self.baselines=deque(maxlen=60);self.baseline=None;self.previous_means=None;self.last_sample=None;self.current_anomaly=False
    def push(self,data,labels,rate,serial=None):
        now=self.clock();x=np.asarray(data,dtype=float)
        if x.ndim!=2 or x.shape[1]==0:return
        with self.lock:
            if self.labels and (self.labels!=list(labels) or self.rate!=rate):self.reset()
            self.labels=list(labels);self.rate=float(rate);self.samples+=x.shape[1];self.chunks+=1;self.last_data=now
            emit=now-self.last_emit>=1
            if emit:self.last_emit=now
            rows=[]
            for label,row in zip(labels,x):
                finite=row[np.isfinite(row)]
                rows.append(dict(channel=label,finite=bool(np.isfinite(row).all()),std=float(finite.std()) if finite.size else None,peakToPeak=float(np.ptp(finite)) if finite.size else None,maxStep=float(np.max(np.abs(np.diff(finite)))) if finite.size>1 else 0,mean=float(finite.mean()) if finite.size else None))
            self.current=rows;self.raw_tail=np.where(np.isfinite(x[:,-32:]),x[:,-32:],0).tolist()
            rms=np.array([r['std'] or 0 for r in rows]);ptp=max((r['peakToPeak'] or 0 for r in rows),default=0)
            if emit and self.baseline is None and np.all(rms>.01) and ptp<500:
                self.baselines.append(rms)
                if len(self.baselines)>=30:self.baseline=np.median(np.stack(self.baselines),axis=0)
            ratio=float(np.max(rms/np.maximum(self.baseline,.01))) if self.baseline is not None else None
            means=np.array([r['mean'] or 0 for r in rows]);mean_shift=float(np.max(np.abs(means-self.previous_means))) if self.previous_means is not None else 0.;self.previous_means=means
            boundary=float(np.nanmax(np.abs(x[:,0]-self.last_sample))) if self.last_sample is not None and np.isfinite(x[:,0]-self.last_sample).any() else 0.;self.last_sample=x[:,-1].copy()
            anomaly=mean_shift>500 or boundary>1000 or not all(r['finite'] for r in rows) or ptp>1500 or (ratio is not None and ratio>10)
            serial=serial or {};previous=self.history[-1].get('serial',{}) if self.history else {};serial_window={k:serial.get(k) for k in ('rxBytes','validFrames','checksumErrors','lostFrames','queueSamples','observedFramesPerSecond','lastRxAgeSeconds','lastValidFrameAgeSeconds','readerAlive')}
            serial_window['checksumDelta']=max(0,(serial.get('checksumErrors') or 0)-(previous.get('checksumErrors') or 0));serial_window['lostDelta']=max(0,(serial.get('lostFrames') or 0)-(previous.get('lostFrames') or 0))
            self.current_anomaly=bool(anomaly)
            record=dict(meanShiftMax=mean_shift,boundaryStepMax=boundary,serial=serial_window,at=int(time.time()*1000),elapsedSeconds=round(now-self.started,2),samples=self.samples,chunks=self.chunks,peakToPeakMax=ptp,stdMax=float(max(rms,default=0)),baselineRatio=ratio,rawAnomaly=anomaly)
            if emit:self.history.append(record)
            if anomaly and (not self.events or record['elapsedSeconds']-self.events[-1].get('elapsedSeconds',0)>=5):
                self.events.append(dict(type='raw_amplitude_change',**record,channels=rows,rawTailUv=self.raw_tail,serialSnapshot=serial))
            if now-self.last_log>=5:logger.info('ACQUISITION_HEALTH %s',record);self.last_log=now
    def gap(self,missing):
        with self.lock:
            self.gaps+=1;self.missing+=int(missing);self.events.append(dict(type='sequence_gap',elapsedSeconds=round(self.clock()-self.started,2),missingSamples=int(missing)))
    def status(self,adapter=None,include_history=True):
        with self.lock:
            adapter=adapter or {};diag=adapter.get('huiren',{}).get('diagnostics',{});age=None if self.last_data is None else self.clock()-self.last_data;findings=[]
            if self.last_data is None:findings.append('等待开始采集')
            if diag.get('readerAlive') is False:findings.append('串口接收线程未运行')
            if (diag.get('lastRxAgeSeconds') or 0)>2:findings.append('串口输入停滞：设备、USB 或驱动链路待排查')
            elif (diag.get('lastValidFrameAgeSeconds') or 0)>2 and (diag.get('rxBytes') or 0)>0:findings.append('仍有串口字节，但无有效帧：请检查校验、协议或传输')
            if diag.get('queueSamples',0)>self.rate*2 and self.rate:findings.append('客户端接收队列积压超过 2 秒')
            if self.history and self.history[-1].get('serial',{}).get('checksumDelta',0)>0:findings.append('最近监测窗口发生帧校验异常，请对比原始帧与序号记录')
            if self.current_anomaly:findings.append('解码后的原始幅度异常；仅凭此项不能确定电极、硬件或解析原因')
            if age is not None and age>2 and not findings:findings.append('有效数据未进入算法/录制管线，请对比串口有效帧与队列')
            return dict(startedAtElapsedSeconds=round(self.clock()-self.started,2),lastDataAgeSeconds=None if age is None else round(age,2),samples=self.samples,chunks=self.chunks,gaps=self.gaps,missingSamples=self.missing,samplingRate=self.rate,channelLabels=self.labels,channels=self.current,rawTailUv=self.raw_tail if include_history else [],baselineReady=self.baseline is not None,findings=findings or ['监测中：未发现以上链路异常'],history=list(self.history) if include_history else [],events=list(self.events) if include_history else [],serial=diag,notes='本监测不另开串口、不改写数据；串口停滞不能单独证明硬件故障。显示跳帧与采集缺口分开统计。')
