"""Explicit single-channel V1 inference; all values come from the raw device ring."""
import time
from fractions import Fraction
import numpy as np
from scipy.signal import resample_poly
from .attention_v1 import AttentionModel
from .model_usage import input_usage, source_kind

_model = AttentionModel()

def raw_window(service, payload):
    channel = str(payload.get('channel', '')).strip()
    if not channel: raise ValueError('请选择实际连接的一个 EEG 通道')
    w = service._mi_workbench
    with w.lock:
        if not w.rate or not w.ring or time.monotonic()-w.last_data_at > 2:
            raise ValueError('实时 EEG 已中断，请重新采集')
        labels = list(w.labels)
        indices = [i for i, name in enumerate(labels) if name.casefold() == channel.casefold()]
        if len(indices) != 1: raise ValueError('所选通道未连接或名称重复，请检查实际电极绑定')
        rate = float(w.rate)
        if not rate.is_integer() or not 128 <= rate <= 4096: raise ValueError('单通道 V1 支持 128–4096 Hz 整数采样率的原始信号')
        count = int(rate * 4)
        x = np.concatenate(list(w.ring), axis=1)
        if x.shape[1] < count: raise ValueError('请等待至少 4 秒连续原始 EEG')
        row = x[indices[0], -count:].copy()
    if not np.isfinite(row).all(): raise ValueError('原始 EEG 包含非有限数值')
    return dict(samples=row.tolist(), samplingRateHz=int(rate),channel=channel,
                sourceType=source_kind(service._data_source()),contactOk=True,
                representation='raw_before_display_filters')

def predict_window(service, request):
    source=raw_window(service,request.get('payload') or {})
    rate=source['samplingRateHz'];row=np.asarray(source['samples']);channel=source['channel']
    ratio = Fraction(512, rate)
    samples = resample_poly(row, ratio.numerator, ratio.denominator) if rate != 512 else row
    if samples.shape != (2048,): raise ValueError('重采样结果长度错误')
    result = dict(model='Mindsoul-Attention-V1', channel=channel, sourceSamplingRateHz=rate,
                  modelSamplingRateHz=512, sourceSampleCount=len(row),
                  resampled=rate != 512, transferValidationRequired=True,
                  **_model.score(samples, contact_ok=True))
    if result['valid']:
        result['model_input_usage'] = input_usage(request['id'], 'ATTENTION', 1, 512, 2048, source['sourceType'])
    return result
