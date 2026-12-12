"""EEG device profiles and adapter construction."""

from __future__ import annotations

from typing import Any, Callable, Dict, List
import os

from bci_py.replay_adapter import ReplayAdapter, REPLAY_ID, normalize_replay_config
from bci_py.device_adapter import DeviceAdapter
from bci_py.boruien_protocol import normalize_config as normalize_boruien_config
from bci_py.boruien_adapter import BoruienTcpAdapter
from bci_py.neuracle_adapter import NeuracleTcpAdapter
from bci_py.neusenw_adapter import NEUSENW_ID, NeusenWAdapter
from bci_py.huiren_adapter import HuirenSerialAdapter
from bci_py.huiren_protocol import HRCX_ID, defaults as huiren_defaults, normalize_huiren_config


BORUIEN_CHANNEL_LABELS = [
    "FP2", "AFZ", "F4", "F8", "FCZ", "FC4", "FT8", "CZ",
    "T7", "C3", "FT7", "FC3", "F7", "F3", "FZ", "FP1",
    "O2", "A2", "P8", "P4", "TP8", "CP4", "T8", "C4",
    "CP3", "TP7", "PZ", "P3", "P7", "A1", "OZ", "O1",
]

# Pony's manual gives a 32ch/1000Hz device-mode example. Actual channel
# mapping is not included; neutral names prevent silently using a Parrot cap.
NEURACLE_PONY_32_LABELS = [f"CH{i:02d}" for i in range(1, 33)]


def public_profiles() -> List[Dict[str, Any]]:
    """Return three physical device profiles and a separate virtual test device."""
    return [
        {"id": REPLAY_ID, "vendor": "流程测试", "model": "离线回放虚拟设备", "transport": "local_file",
         "description": "本地 EEG 文件按原采样率回放；模拟接触检查，不连接硬件。",
         "defaults": normalize_replay_config({}),
         "capabilities": {"rawEeg": True, "softwareMarkers": True, "hardwareTrigger": False, "impedance": True, "vendorAlgorithms": False}},
        {
            "id": "boruien_eeg32pro",
            "vendor": "博瑞恩",
            "model": "WEEGO32-D",
            "transport": "boruien_tcp108",
            "description": "108 字节放大器脑电与 29 字节同步盒分流；TCP 监听、UDP 唤醒。",
            "defaults": {
                "samplingRate": 2000,
                "channelCount": 32,
                "channelLabels": BORUIEN_CHANNEL_LABELS,
                "tcpPort": 5001,
                "udpPort": 8080,
                "protocolMode": "tcp108", "listenHost": "0.0.0.0", "amplifierIP": "", "syncIP": "",
                "eegByteOrder": "big", "sequenceByteOrder": "big", "adcEncoding": "signed",
                "adcReferenceVolts": 5.0, "adcGain": 24, "syncEnabled": True, "connectTimeout": 30, "captureRaw": True,
            },
            "capabilities": {
                "rawEeg": True,
                "softwareMarkers": True,
                "hardwareTrigger": True,
                "impedance": True,
                "vendorAlgorithms": False,
            },
        },
        {
            "id": "neuracle_w3_parrot32",
            "vendor": "博睿康（Neuracle）",
            "model": "NSM2 / Pony",
            "transport": "eegrecorder_tcp",
            "description": "Pony 厂家软件负责连接和真实阻抗；支持官方 HEEG/float32 DataService 转发。4097 是内部自定义协议，不能套用。",
            "defaults": {
                "host": "127.0.0.1",
                "port": 8712,
                "samplingRate": 1000,
                "channelCount": 32,
                "channelLabels": NEURACLE_PONY_32_LABELS,
                "triggerChannel": True,
                "streamFormat": "auto",
                "autoDetectChannels": True,
            },
            "capabilities": {
                "rawEeg": True,
                "softwareMarkers": True,
                "hardwareTrigger": True,
                "impedance": False,
                "vendorAlgorithms": False,
            },
        },
        {"id": NEUSENW_ID, "vendor": "博睿康（Neuracle）", "model": "NeuSen W · Collect",
         "transport": "jellyfish_tcp", "description": "Collect 整体数据转发，读取实际 EEG 通道 Meta。",
         "defaults": {"host": "127.0.0.1", "port": 8712},
         "capabilities": {"rawEeg": True, "softwareMarkers": True, "impedance": False, "vendorAlgorithms": False}},
        {"id":HRCX_ID,"vendor":"慧仁创欣","model":"EEGPro 32 · USB","transport":"usb_serial",
         "description":"独立 104 字节串口协议；按固件选择 CRC16 或累加校验。",
         "defaults":huiren_defaults(),"capabilities":{"rawEeg":True,"softwareMarkers":True,"hardwareTrigger":False,"impedance":False,"vendorAlgorithms":False}},
    ]


def normalize_profile_config(profile_id: str, config: Dict[str, Any]) -> Dict[str, Any]:
    if profile_id == HRCX_ID:
        return normalize_huiren_config(config)
    if profile_id == REPLAY_ID:
        return normalize_replay_config(config)
    if any(k in (config or {}) for k in ('serialPort','baudRate','firmware','gainCommand','impedanceOff')):
        raise ValueError('串口/固件参数仅适用于慧仁创欣，不能写入其它设备配置')
    profiles = {profile["id"]: profile for profile in public_profiles()}
    if profile_id not in profiles:
        raise ValueError(f"不支持的设备配置: {profile_id}")

    defaults = dict(profiles[profile_id]["defaults"])
    merged = {**defaults, **(config or {})}

    if profile_id == NEUSENW_ID:
        host, port = str(merged["host"]).strip(), int(merged["port"])
        if not host or not 1 <= port <= 65535:
            raise ValueError("请填写 Collect 的地址和实际转发端口")
        return {"host": host, "port": port}

    rate = int(merged.get("samplingRate", 0))
    channel_count = int(merged.get("channelCount", 0))
    if rate not in (250, 500, 1000, 2000, 4000, 8000, 16000):
        raise ValueError("采样率必须是 250/500/1000/2000/4000/8000/16000 Hz 之一")
    if channel_count < 1 or channel_count > 1024:
        raise ValueError("EEG 通道数必须在 1 到 1024 之间")

    labels = merged.get("channelLabels")
    if isinstance(labels, str):
        labels = [item.strip() for item in labels.replace("，", ",").split(",") if item.strip()]
    if not isinstance(labels, list):
        raise ValueError("通道标签必须是列表或逗号分隔文本")
    labels = [str(item).strip() for item in labels]
    if profile_id == 'neuracle_w3_parrot32' and merged.get('autoDetectChannels', True):
        # Before the first header, this is only a placeholder/mapping candidate.
        channel_count = len(labels)
        if not 1 <= channel_count <= 1024:
            raise ValueError('候选通道标签数量必须在 1 到 1024 之间')
    if len(labels) != channel_count:
        raise ValueError(f"通道标签数量 {len(labels)} 与 EEG 通道数 {channel_count} 不一致")

    merged["samplingRate"] = rate
    merged["channelCount"] = channel_count
    merged["channelLabels"] = labels

    if len({label.upper() for label in labels}) != len(labels) or any(not label for label in labels):
        raise ValueError("通道标签不能为空或重复")
    if profile_id == "boruien_eeg32pro":
        merged = normalize_boruien_config(merged)
        if merged['protocolMode']=='sdk_compat':
            for field in ('samplingRate','channelCount','channelLabels','tcpPort','udpPort'):
                if merged[field] != defaults[field]:
                    raise ValueError('厂家模块兼容模式使用固定通道顺序与端口；可切换 108 字节模式设置参数')

    if profile_id == "neuracle_w3_parrot32":
        host = str(merged.get("host", "")).strip()
        port = int(merged.get("port", 0))
        if not host:
            raise ValueError("EEGRecorder 主机地址不能为空")
        if port < 1 or port > 65535:
            raise ValueError("DataService 端口必须在 1 到 65535 之间")
        merged["host"] = host
        if port == 4097:
            raise ValueError("Pony 4097 是厂家内部自定义协议端口，请填写厂家 DataService 的实际转发端口")
        merged["port"] = port
        merged["triggerChannel"] = bool(merged.get("triggerChannel", True))
        stream_format = str(merged.get("streamFormat", "auto"))
        if stream_format not in ('auto', 'raw_float32', 'heeg_2024', 'heeg_2021'):
            raise ValueError('不支持的转发格式')
        merged["streamFormat"] = stream_format
        merged['autoDetectChannels'] = bool(merged.get('autoDetectChannels', True))
        if merged['autoDetectChannels'] and stream_format in ('raw_float32', 'heeg_2021'):
            raise ValueError('该转发格式无参数包头；请关闭自动识别通道数并填写实际参数')

    return merged


def create_adapter(
    profile_id: str,
    config: Dict[str, Any],
    log_fn: Callable[[str, str], None],
) -> Any:
    if profile_id == HRCX_ID:
        return HuirenSerialAdapter(config,log_fn)
    if profile_id == REPLAY_ID:
        return ReplayAdapter(config, log_fn)
    normalized = normalize_profile_config(profile_id, config)
    if profile_id == NEUSENW_ID:
        return NeusenWAdapter(normalized, log_fn)
    if profile_id == "boruien_eeg32pro":
        if normalized['protocolMode']=='tcp108' and os.environ.get('BCI_SDK_MODE','').lower()!='simulator':
            return BoruienTcpAdapter(normalized,log_fn)
        return DeviceAdapter(
            tcp_port=int(normalized["tcpPort"]),
            udp_port=int(normalized["udpPort"]),
            sampling_rate=int(normalized["samplingRate"]),
            channel_labels=list(normalized["channelLabels"]),
            log_fn=log_fn,
        )
    return NeuracleTcpAdapter(
        host=str(normalized["host"]),
        port=int(normalized["port"]),
        sampling_rate=int(normalized["samplingRate"]),
        channel_labels=list(normalized["channelLabels"]),
        trigger_channel=bool(normalized["triggerChannel"]),
        stream_format=normalized["streamFormat"],
        auto_detect_channels=normalized['autoDetectChannels'],
        log_fn=log_fn,
    )
