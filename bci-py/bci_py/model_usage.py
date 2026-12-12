"""Input accounting metadata. No prices or locally fabricated token amounts."""
import math

def source_kind(source):
    text = str(source).lower()
    return 'simulator' if 'simulat' in text or 'synthetic' in text else 'offline_replay' if 'replay' in text else 'live_eeg'

def input_usage(request_id, task, channels, rate, samples, source):
    if not request_id or not 0 < int(channels) <= 1024 or not math.isfinite(float(rate)) or not 1 <= float(rate) <= 100000 or not 0 < int(samples) <= 1000000000:
        raise ValueError('模型输入计量元数据无效')
    return dict(requestId=str(request_id)[:128], taskType=task, channelCount=int(channels),
                samplingRateHz=float(rate), validSamples=int(samples), sourceType=source_kind(source))
