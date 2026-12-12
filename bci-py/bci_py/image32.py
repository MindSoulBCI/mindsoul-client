"""Closed-set live image retrieval via the November 30 JSON API."""

import json
import os
import time
from fractions import Fraction
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import numpy as np
from scipy.signal import butter, iirnotch, filtfilt, resample_poly, sosfiltfilt

CHANNELS = "Fp1 Fp2 AFz F7 F3 Fz F4 F8 FT7 FC3 FCz FC4 FT8 T7 C3 Cz C4 T8 TP7 CP3 CP4 TP8 P7 P3 Pz P4 P8 PO3 PO4 O1 Oz O2".split()
DEFAULT_BASE = "http://182.150.59.12:8502/model-api/image32"
DEFAULT_GALLERY = "https://mindsoul.cn"
RATE = 250
AFZ_FALLBACKS = ("Fpz", "AF3", "AF4", "Fz", "F3", "F4")



class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NETWORK = build_opener(_NoRedirect())
_TUNNEL = build_opener(ProxyHandler({}), _NoRedirect())

def channel_order(labels):
    normalized = [str(label).strip().casefold() for label in labels]
    if len(set(normalized)) != len(normalized):
        raise ValueError("图像模型输入存在重复导联")
    indices = {name: index for index, name in enumerate(normalized)}
    missing = [name for name in CHANNELS if name not in ("AFz", "Fz") and name.casefold() not in indices]
    if missing:
        raise ValueError("32 通道图像缺少实际导联：" + "、".join(missing))
    order = [indices.get(name.casefold()) if name != "Fz" else None for name in CHANNELS]
    afz_fallbacks = [indices[name.casefold()] for name in AFZ_FALLBACKS if name.casefold() in indices]
    return order, afz_fallbacks


def _endpoint():
    base = os.getenv("EEG_IMAGE32_BASE_URL", DEFAULT_BASE).strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("图像模型服务地址须为 HTTP(S) 的 image32 基础地址")
    return base, parsed.hostname in ("localhost", "127.0.0.1", "::1")


def _call(path, payload=None, timeout=6, *, post=False):
    base, local = _endpoint()
    headers = {"Accept": "application/json"}
    key = os.getenv("EEG_IMAGE32_API_KEY", "").strip()
    if not local and not key:
        raise ValueError("图像网关需要管理员分配的 EEG_IMAGE32_API_KEY，填写后重启客户端")
    if key and not local:
        headers["X-API-Key"] = key
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    request = Request(base + path, data=body, headers=headers, method="POST" if post or body is not None else "GET")
    try:
        with (_TUNNEL if local else _NETWORK).open(request, timeout=timeout) as response:
            raw = response.read(512 * 1024 + 1)
            if len(raw) > 512 * 1024:
                raise ValueError("图像接口返回的数据过大")
            result = json.loads(raw)
    except HTTPError as error:
        if error.code in (401, 403):
            raise ValueError(f"图像网关 HTTP {error.code}：请核对 X-API-Key 和访问权限") from error
        try:
            detail = json.loads(error.read(4096)).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        raise ValueError(f"图像模型 HTTP {error.code}：{str(detail)[:350]}") from error
    except (URLError, TimeoutError) as error:
        raise ValueError("图像模型服务连接失败或超时，请检查当前网络或 SSH 隧道") from error
    if not isinstance(result, dict) or result.get("status") in ("error", "failed"):
        raise ValueError("图像服务未返回有效响应")
    return result


def status():
    contract = dict(channels=32, windowSeconds=1, description="ATMS32 · 固定图库候选")
    try:
        health = _call("/health")
        ready = health.get("model_loaded", health.get("ready",
                            str(health.get("status", "")).lower() in ("ok", "ready", "healthy")))
        return dict(connected=ready is True, contract=contract, health=health,
                    message="图像网关已连接，模型健康检查通过" if ready is True else "图像网关已连接，请检查模型服务的健康状态")
    except ValueError as error:
        return dict(connected=False, contract=contract, message=str(error))


def _gallery_origin():
    base = os.getenv("EEG_IMAGE32_STIMULUS_BASE_URL", DEFAULT_GALLERY).strip().rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or parts.path:
        raise ValueError("图像资源地址须为官网 HTTP(S) 源站")
    return base


def _prediction(result, source):
    candidates = result.get("candidates")
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 5:
        raise ValueError("图像模型未返回候选图")
    for item in candidates:
        if not isinstance(item, dict) or type(item.get("sample_index")) is not int or not 0 <= item["sample_index"] <= 199:
            raise ValueError("图像候选编号无效")
        score = item.get("score")
        if type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError("图像候选分数无效")
        path = item.get("stimulus_image_url")
        parts = urlsplit(path) if isinstance(path, str) else None
        if not parts or parts.scheme or parts.netloc or not parts.path.startswith("/eeg-image/stimulus/"):
            raise ValueError("图像候选路径不符合接口约定")
    return {**result, "image_variant": "local32", "imageInputMode": source, "imageGalleryOrigin": _gallery_origin()}


def sample():
    return _prediction(_call("/predict/sample/0", timeout=25, post=True), "server_sample")


def _capture(workbench):
    with workbench.lock:
        rate = workbench.rate
        if not rate or not workbench.ring or time.monotonic() - workbench.last_data_at > 1:
            raise ValueError("请先启动实时 EEG 并等待连续数据")
        labels = list(workbench.labels)
        order, afz_fallbacks = channel_order(labels)
        onset, generation = workbench.total, workbench.intent_generation
        history = round(rate * 2)
        if sum(block.shape[1] for block in workbench.ring) < history:
            raise ValueError("请等待至少 2 秒连续 EEG 用于滤波和基线")
    end = time.monotonic() + 4
    while time.monotonic() < end:
        with workbench.lock:
            if generation != workbench.intent_generation or not workbench.ring:
                raise ValueError("图像截窗遇到断流或通道变更，请重试")
            if workbench.total >= onset + rate:
                ring = np.concatenate(list(workbench.ring), axis=1)
                start = onset - history - (workbench.total - ring.shape[1])
                if start < 0:
                    raise ValueError("连续 EEG 基线已失效，请重试")
                window = ring[:, start:start+history+rate]
                substitution = None
                afz_slot = CHANNELS.index("AFz")
                if order[afz_slot] is None:
                    for index in afz_fallbacks:
                        row = window[index]
                        if np.isfinite(row).all() and np.std(row[-rate:]) >= .01:
                            order[afz_slot] = index
                            substitution = {"target": "AFz", "source": str(labels[index]).strip()}
                            break
                    if substitution is None:
                        raise ValueError("未采集 AFz，且备选前额导联无有效信号")
                selected = [i for i in order if i is not None]
                return window[selected, :].copy(), rate, onset, substitution, len(set(selected))
        time.sleep(.02)
    raise ValueError("等待实时 EEG 窗口超时，请检查设备数据是否持续到达")


def _preprocess(data_uv, rate):
    if not np.isfinite(data_uv).all():
        raise ValueError("实时 EEG 包含无效数值")
    flat = [n for n, row in zip((n for n in CHANNELS if n != "Fz"), data_uv)
            if np.std(row[-rate:]) < .01]
    if flat:
        raise ValueError("图像窗口存在平线导联：" + "、".join(flat))
    high = min(100., rate * .4)
    context = sosfiltfilt(butter(4, (1., high), btype="bandpass", fs=rate, output="sos"), data_uv, axis=-1)
    if high > 50:
        b, a = iirnotch(50., 30., fs=rate)
        context = filtfilt(b, a, context, axis=-1)
    ratio = Fraction(RATE, rate)
    context = resample_poly(context, ratio.numerator, ratio.denominator, axis=-1)
    baseline = context[:, 2*RATE-50:2*RATE].mean(axis=1, keepdims=True)
    output = context[:, 2*RATE:3*RATE] - baseline
    unit = os.getenv("EEG_IMAGE32_INPUT_UNIT", "V").strip().lower()
    if unit not in ("v", "uv"):
        raise ValueError("EEG_IMAGE32_INPUT_UNIT 可设置为 V 或 uV")
    if unit == "v":
        output *= 1e-6
    # The API masks Fz itself. Use only this documented placeholder.
    return np.insert(output, CHANNELS.index("Fz"), 0, axis=0).astype(np.float32), unit


def predict(service):
    base, local = _endpoint()
    if not local and urlsplit(base).scheme == "http" and os.getenv("EEG_IMAGE32_TRUSTED_VPN") != "1":
        raise ValueError("实时 EEG 请通过 SSH 隧道，或连接可信 VPN 后使用图像网关启动模式")
    _gallery_origin()
    data, rate, onset, substitution, physical_count = _capture(service._mi_workbench)
    eeg, unit = _preprocess(data, rate)
    if eeg.shape != (32, 250) or not np.isfinite(eeg).all():
        raise ValueError("图像演示预处理未得到有效的 32×250 窗口")
    result = _prediction(_call("/predict", {"eeg": eeg.tolist(), "channel_names": CHANNELS,
                          "sampling_rate_hz": RATE, "preprocessed": True}, timeout=25), "live_window")
    result["imageWindow"] = dict(sampleStart=onset, sampleEnd=onset + rate, rawSamplingRate=rate,
                                 submittedSamplingRate=RATE, inputUnit=unit, experimental=True, physicalChannelCount=physical_count)
    if substitution is not None:
        result["imageWindow"]["channelSubstitution"] = substitution
    result["eegSource"] = service._data_source()
    return result
