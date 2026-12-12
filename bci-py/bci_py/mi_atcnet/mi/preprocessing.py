"""公共数据和客户端共享的四秒 epoch 预处理；输出单位为伏特。"""
from dataclasses import dataclass
from fractions import Fraction
import numpy as np
from scipy.signal import butter, sosfiltfilt, resample_poly

@dataclass(frozen=True)
class MIPreprocessConfig:
    source_rate_hz: float = 1000.
    target_rate_hz: float = 250.
    fmin_hz: float = 1.
    fmax_hz: float = 47.
    mi_start_s: float = 4.
    mi_end_s: float = 8.

class MIPreprocessor:
    def __init__(self, cfg=None): self.cfg = cfg or MIPreprocessConfig()
    def from_mi_window(self, selected_mi_uv, channel_names, source_rate_hz, expected_n_times=1000):
        x=np.asarray(selected_mi_uv,dtype=np.float64)
        fs=float(source_rate_hz)
        if x.ndim!=2 or x.shape[0]!=len(channel_names) or len(set(channel_names))!=len(channel_names):
            raise ValueError('Expected unique channel names and [channels,samples] data')
        if fs<=2*self.cfg.fmax_hz or not np.isfinite(x).all(): raise ValueError('Invalid sampling rate or NaN/Inf')
        if abs(x.shape[1]-4*fs)>1: raise ValueError('Exactly four seconds of MI required; no time stretching')
        if expected_n_times!=1000: raise ValueError('This pipeline requires 250 Hz x 4 s = 1000 samples')
        ratio=Fraction(self.cfg.target_rate_hz/fs).limit_denominator(10000)
        if fs!=self.cfg.target_rate_hz: x=resample_poly(x,ratio.numerator,ratio.denominator,axis=-1)
        x=x[:,:1000]
        sos=butter(4,[self.cfg.fmin_hz,self.cfg.fmax_hz],btype='bandpass',fs=self.cfg.target_rate_hz,output='sos')
        return (sosfiltfilt(sos,x,axis=-1)*1e-6).astype(np.float32)
    def from_full_trial(self, selected_trial_uv, channel_names, source_rate_hz, expected_n_times=1000):
        fs=float(source_rate_hz);a=round(self.cfg.mi_start_s*fs);b=round(self.cfg.mi_end_s*fs)
        x=np.asarray(selected_trial_uv)
        if x.ndim!=2 or x.shape[1]<b: raise ValueError('Trial must include data through t=8 seconds')
        # 先截窗再滤波，与公共数据一致，不读取 8 秒之后的休息信号。
        return self.from_mi_window(x[:,a:b],channel_names,fs,expected_n_times)
