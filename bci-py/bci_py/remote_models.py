"""Call the existing platform models with a real, bounded raw EEG window."""
import json
import os
import tempfile
import time
import uuid
import urllib.request
import urllib.error
from pathlib import Path
import numpy as np
from scipy.signal import resample_poly
from fractions import Fraction
from .bdf_recorder import BdfWriter
from .model_usage import input_usage
from . import image32

TEXT_CHANNELS = ['Fp1','Fp2','AFz','F7','F3','Fz','F4','F8','FT7','FC3','FCz','FC4','FT8','T7','C3','Cz','C4','T8','TP7','CP3','CP4','TP8','P7','P3','Pz','P4','P8','PO3','PO4','O1','Oz','O2']

FACED_CHANNELS = (
    "Fp1 Fp2 Fz F3 F4 F7 F8 FC1 FC2 FC5 FC6 Cz C3 C4 T7 T8 "
    "CP1 CP2 CP5 CP6 Pz P3 P4 P7 P8 PO3 PO4 Oz O1 O2"
).split()

ENDPOINTS = {'EEG_TEXT':'text/predict-32ch', 'EEG_IMAGE':'image/predict', 'EMOTION':'emotion/predict'}

def predict_window(service, request):
    p = request.get('payload') or {}
    task = p.get('taskType')
    if task not in ENDPOINTS: raise ValueError('不支持的模型任务')
    image_variant = p.get('imageVariant', 'remote63')
    if task == 'EEG_IMAGE' and image_variant not in ('remote63', 'local32'):
        raise ValueError('未识别的图像模型规格')
    if task == 'EEG_IMAGE' and image_variant == 'local32':
        result = image32.predict(service)
        window = result['imageWindow']
        result['model_input_usage'] = input_usage(request['id'], task,
            window['physicalChannelCount'], window['rawSamplingRate'],
            window['sampleEnd'] - window['sampleStart'], service._data_source())
        return result
    image_channels = 63
    seconds = int(p.get('windowSeconds', 30 if task=='EMOTION' else 10))
    if not (1 if task=='EEG_IMAGE' else 2) <= seconds <= 60: raise ValueError('分析窗需为 2–60 秒整数')
    w = service._mi_workbench
    with w.lock:
        if not w.rate or not w.ring or time.monotonic()-w.last_data_at > 2:
            raise ValueError('实时 EEG 已中断，请重新采集')
        x = np.concatenate(list(w.ring), axis=1)
        count = round((1 if task=='EEG_IMAGE' else 3.302 if task=='EEG_TEXT' else seconds) * w.rate)
        if x.shape[1] < count: raise ValueError('连续 EEG 不足，请等待分析窗采满')
        x, labels, rate = x[:, -count:].copy(), list(w.labels), w.rate
    if task == 'EMOTION':
        if seconds < 30:
            raise ValueError('FACED 情绪模型需要至少 30 秒连续 EEG，请将分析窗设为 30 秒')
        normalized = [str(name).strip().casefold() for name in labels]
        missing = [name for name in FACED_CHANNELS if name.casefold() not in normalized]
        if missing:
            raise ValueError('FACED 情绪模型缺少实际电极：' + '、'.join(missing))
        ambiguous = [name for name in FACED_CHANNELS if normalized.count(name.casefold()) > 1]
        if ambiguous:
            raise ValueError('FACED 情绪模型电极名称重复：' + '、'.join(ambiguous))
        order = [normalized.index(name.casefold()) for name in FACED_CHANNELS]
        x = x[order]
        labels = FACED_CHANNELS.copy()
    if not np.isfinite(x).all():raise ValueError('输入含 NaN/Inf，不能送入模型')
    flat=[l for l,row in zip(labels,x) if np.std(row)<.01]
    if flat:raise ValueError('以下实际输入通道为平线：'+','.join(flat)+'；请检查电极绑定与接触')
    if task == 'EEG_IMAGE' and len(labels) != image_channels:
        raise ValueError(f'当前图像模型要求 {image_channels} 通道，设备提供 {len(labels)} 通道')
    if task=='EEG_TEXT' and len(labels)!=32:raise ValueError(f'当前文字模型要求 32 通道，设备提供 {len(labels)} 通道')
    if task=='EEG_TEXT':
        normalized=[name.casefold() for name in labels]
        if len(set(normalized))!=len(normalized):raise ValueError('文字模型输入电极名称重复')
        missing=[name for name in TEXT_CHANNELS if name.casefold() not in normalized]
        if missing:raise ValueError('文字模型缺少实际电极：'+','.join(missing)+'；请正确绑定，未补零或重命名冒充')
        order=[normalized.index(name.casefold()) for name in TEXT_CHANNELS]
        x=x[order];labels=[labels[i] for i in order]
    # BDF carries real channel labels, microvolt units and the source sampling rate.
    with tempfile.TemporaryDirectory(prefix='mindsoul-model-') as folder:
        path = Path(folder)/('input.npy' if task=='EEG_IMAGE' else 'input.npz' if task=='EEG_TEXT' else 'input.bdf')
        if task=='EEG_IMAGE':
            ratio=Fraction(250/rate).limit_denominator(10000)
            image_input=resample_poly(x,ratio.numerator,ratio.denominator,axis=-1)[:,:250].astype(np.float32)
            if image_input.shape!=(image_channels,250):raise ValueError('图像模型输入规格错误')
            np.save(path,image_input,allow_pickle=False)
        elif task=='EEG_TEXT':
            np.savez(path,eeg=x.astype(np.float32),channel_names=np.asarray(labels,dtype='U16'),sample_rate_hz=np.asarray(rate))
        else:
            writer = BdfWriter(str(path))
            try:
                writer.open(labels, rate, rate)
                writer.write_data(x)
            finally:writer.close()
        boundary = 'mindsoul-'+uuid.uuid4().hex
        fields = {'sample_rate_hz':str(rate)} if task == 'EEG_TEXT' else {'trial_index':'1'} if task == 'EMOTION' else {}
        parts = []
        for name, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(), path.read_bytes(), f'\r\n--{boundary}--\r\n'.encode()])
        base = os.environ.get('MINDSOUL_MODEL_API_BASE', 'http://182.150.59.12:8502/model-api').rstrip('/')
        url = base+'/'+ENDPOINTS[task]
        req = urllib.request.Request(url, data=b''.join(parts), headers={'Content-Type':f'multipart/form-data; boundary={boundary}'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=180) as response: result = json.load(response)
        except urllib.error.HTTPError as e:
            try: detail = json.loads(e.read()).get('detail', '模型输入不兼容')
            except Exception: detail = '模型服务请求失败'
            raise ValueError(f'模型接口 HTTP {e.code}: {str(detail)[:500]}') from e
    if not isinstance(result, dict): raise ValueError('模型服务未返回有效对象')
    if result.get('status') in ('error','failed') or result.get('error'): raise ValueError(str(result.get('message') or result.get('error')))
    result['model_input_usage'] = input_usage(request['id'], task, len(labels), rate, count, service._data_source())
    result['input_source'] = 'current_device'
    result['input_channel_labels'] = labels
    return result


def model_status(task, image_variant=None):
    if task == 'EEG_IMAGE' and image_variant == 'local32':
        return image32.status()
    contracts={'EEG_TEXT':dict(path='text/health-32ch',channels=32,windowSeconds=3.302,description='32 通道文字模型'),
        'EEG_IMAGE':dict(path='image/health',channels=63,windowSeconds=1,description='63 通道图像模型'),
        'EMOTION':dict(path='emotion/health',channels=30,windowSeconds=30,description='FACED 情绪模型：30 EEG 通道，30 秒窗口')}
    if task not in contracts:return dict(connected=False,message='该任务使用本地 MI 或专注力算法')
    contract=contracts[task];base=os.environ.get('MINDSOUL_MODEL_API_BASE','http://182.150.59.12:8502/model-api').rstrip('/')
    try:
        with urllib.request.urlopen(base+'/'+contract['path'],timeout=8) as response:data=json.load(response)
        return dict(connected=bool(data.get('model_loaded')),contract=contract,health=data,message='模型服务已加载' if data.get('model_loaded') else '模型服务未加载')
    except Exception as error:return dict(connected=False,contract=contract,message='模型服务连接失败：'+str(error)[:160])
