"""Neuracle EEGRecorder DataService TCP adapter.

The vendor MATLAB API forwards little-endian float32 sample frames. Each frame
contains every EEG channel followed by one optional Trigger channel.
"""

from __future__ import annotations

import socket
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from bci_py.neuracle_stream import NeuracleStreamParser, NeuracleProtocolError, FORMATS


class NeuracleTcpAdapter:
    """Receive official Neuracle raw or HEEG DataService streams; internal TCP4097 is not supported."""

    CONNECT_TIMEOUT_SEC = 8

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8712,
        sampling_rate: int = 1000,
        channel_labels: Optional[List[str]] = None,
        trigger_channel: bool = True,
        stream_format: str = 'raw_float32',
        auto_detect_channels: bool = False,
        socket_factory: Callable[..., socket.socket] = socket.socket,
        log_fn: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.sampling_rate = int(sampling_rate)
        self.channel_labels = list(channel_labels or [])
        self.channel_count = len(self.channel_labels)
        self.trigger_channel = bool(trigger_channel)
        if stream_format not in FORMATS:
            raise ValueError('转发格式必须是 auto/raw_float32/heeg_2024/heeg_2021')
        self.stream_format = stream_format
        self.auto_detect_channels = bool(auto_detect_channels)
        self._configured_labels = list(self.channel_labels)
        self._parser = NeuracleStreamParser(self.channel_count, self.sampling_rate, self.trigger_channel, stream_format, self.auto_detect_channels)
        self._received_samples = 0
        self.chunk_samples = max(1, self.sampling_rate // 2)
        self.client_ip = host
        self._socket_factory = socket_factory
        self._socket: Optional[socket.socket] = None
        self._connected = False
        self._streaming = False
        self._buffer = bytearray()
        self._log_fn = log_fn or (lambda level, message: None)
        self._last_trigger = 0
        self._pending_hardware_markers: List[Dict[str, Any]] = []

    @property
    def streaming(self) -> bool:
        return self._streaming

    def connect(self) -> None:
        if self.is_connected():
            return
        self._log_fn("info", f"连接博睿康 EEGRecorder DataService {self.host}:{self.port}")
        sock = self._socket_factory(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.CONNECT_TIMEOUT_SEC)
        try:
            sock.connect((self.host, self.port))
            sock.settimeout(5.0)
        except Exception:
            sock.close()
            raise
        self._socket = sock
        self._connected = True
        self._buffer.clear()
        self._parser = NeuracleStreamParser(self.channel_count, self.sampling_rate, self.trigger_channel, self.stream_format, self.auto_detect_channels)
        self._received_samples = 0
        self._last_trigger = 0
        self._log_fn("info", "博睿康 EEGRecorder 数据转发连接成功")

    def is_connected(self) -> bool:
        return self._connected and self._socket is not None

    def _recv(self, size=65536):
        if not self.is_connected() or self._socket is None:
            raise ConnectionError('转发连接已断开，请重新连接并确认厂家检测')
        data = self._socket.recv(size)
        if not data:
            self._connected = False
            raise ConnectionError('厂家软件已关闭 EEG 数据转发')
        return data

    def start_stream(self) -> None:
        if not self.is_connected():
            self.connect()
        if not self._streaming:
            self._socket.settimeout(0.0)
            deadline = time.monotonic() + .2
            try:
                while True:
                    try:
                        data = self._recv()
                    except (BlockingIOError, socket.timeout):
                        break
                    self._parser.feed(data)
                    self._sync_stream_profile()
                    self._parser.discard_ready()
                    if time.monotonic() > deadline:
                        raise RuntimeError('转发历史积压未排空，请停止厂家转发后重连')
            finally:
                self._socket.settimeout(5.0)
            # Finish and discard only the partial old packet. Both raw and HEEG
            # retain framing; new complete samples are never silently shifted.
            while self._parser.buffer:
                if self._parser.selected is None:
                    self._parser.feed(self._recv())
                    self._parser.discard_ready()
                    continue
                if self._parser.selected == 'raw_float32':
                    size = (self.channel_count + int(self.trigger_channel))*4
                else:
                    size = 26 + self._parser.packet_points*self._parser.channels*4 + 32
                remaining = size - len(self._parser.buffer)
                if remaining <= 0:
                    raise NeuracleProtocolError('启动时无法恢复完整数据帧')
                self._parser.feed(self._recv(remaining))
                self._parser.discard_ready()
            if self.auto_detect_channels:
                while self._parser.header is None:
                    self._parser.feed(self._recv())
                self._sync_stream_profile()
                self._parser.discard_ready()
            self._pending_hardware_markers.clear()
            self._last_trigger = 0
        self._streaming = True

    def _sync_stream_profile(self) -> None:
        if not self.auto_detect_channels or self._parser.header is None:
            return
        count, rate = self._parser.channels, self._parser.rate
        if count != self.channel_count or rate != self.sampling_rate:
            self._log_fn('info', f'博睿康包头自动识别：{count} EEG 通道 / {rate} Hz')
        self.channel_count, self.sampling_rate = count, rate
        self.chunk_samples = max(1, rate // 2)
        self.channel_labels = (list(self._configured_labels) if len(self._configured_labels) == count
                               else [f'CH{i:02d}' for i in range(1, count + 1)])

    def read_chunk(self, point_num: Optional[int] = None) -> Tuple[np.ndarray, np.ndarray]:
        if not self.is_connected():
            raise ConnectionError('转发连接已断开，不能在录制中自动重连拼接数据')
        count = int(point_num or self.chunk_samples)
        if count < 1:
            raise ValueError('读取采样点数必须大于零')
        while self._parser.ready_samples < count:
            self._parser.feed(self._recv())
            self._sync_stream_profile()
        frames = self._parser.take(count)
        eeg = frames[:, :self.channel_count].T.copy()
        if self.trigger_channel:
            self._capture_trigger_edges(frames[:, -1], count)
        self._received_samples += count
        return eeg, np.arange(count, dtype=float) / self.sampling_rate

    def _capture_trigger_edges(self, trigger: np.ndarray, sample_count: int) -> None:
        for index, raw_value in enumerate(trigger):
            value = int(round(float(raw_value)))
            if value != 0 and value != self._last_trigger:
                self._pending_hardware_markers.append(
                    {
                        "value": value,
                        "offsetSamples": index,
                        "chunkSamples": sample_count,
                        "samplingRate": self.sampling_rate,
                    }
                )
            self._last_trigger = value

    def drain_hardware_markers(self) -> List[Dict[str, Any]]:
        result = list(self._pending_hardware_markers)
        self._pending_hardware_markers.clear()
        return result

    def stop_stream(self) -> None:
        self._streaming = False

    def prepare_collection(self) -> None:
        self.start_stream()
        self._streaming = False

    def resume_preview(self) -> None:
        # The single acquisition reader may still be recording. Never drain
        # its TCP bytes when merely resuming a stopped preview.
        self._streaming = True

    def disconnect(self) -> None:
        sock = self._socket
        self._socket = None
        self._connected = False
        self._streaming = False
        self._buffer.clear()
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def close(self) -> None:
        self.disconnect()

    def status_snapshot(self) -> Dict[str, Any]:
        return {
            "status": "connected" if self.is_connected() else "disconnected",
            "clientIp": self.host if self.is_connected() else None,
            "streaming": self._streaming,
            "ready": self.is_connected(),
            "sdkVersion": "Neuracle DataService TCP / HEEG 2024 + 2021 + float32",
            "sdkUpdatedAt": None,
            "sdkPath": f"tcp://{self.host}:{self.port}",
            "deviceProfileId": "neuracle_w3_parrot32",
            "deviceName": "博睿康 NSM2 / Pony",
            "requestedStreamFormat": self.stream_format,
            "streamFormat": self._parser.selected or 'waiting_for_data',
            "dataValidated": self._received_samples > 0,
            "receivedSamples": self._received_samples,
            "streamHeader": self._parser.header,
            "autoDetectChannels": self.auto_detect_channels,
            "channelMappingRequired": self.channel_labels != self._configured_labels,
            "initialDiscardedBytes": self._parser.initial_discarded_bytes,
            "samplingRate": self.sampling_rate,
            "channelCount": self.channel_count,
            "channelLabels": self.channel_labels,
            "streamChannelCount": self.channel_count + (1 if self.trigger_channel else 0),
            "capabilities": {
                "rawEeg": True,
                "softwareMarkers": True,
                "hardwareTrigger": self.trigger_channel,
                "impedance": False,
                "vendorAlgorithms": False,
            },
        }

    def set_algorithm(self, algorithm: str, channels: List[str]) -> None:
        raise RuntimeError("博睿康 TCP 模式仅提供原始采集；厂商算法需在 EEGRecorder/独立算法服务中运行")

    def configure_ssvep(self, freqs: List[float], window_time: float) -> None:
        _ = (freqs, window_time)

    def configure_mi(self, model_path: str, window_time: float) -> None:
        _ = (model_path, window_time)

    def start_classify(self) -> None:
        raise RuntimeError("博睿康 TCP 模式未提供厂商分类接口")

    def is_classify_finished(self) -> bool:
        return False

    def get_classify_result(self) -> int:
        raise RuntimeError("博睿康 TCP 模式未提供厂商分类接口")

    def train_model(self, data_path: str, save_path: Optional[str] = None) -> None:
        _ = (data_path, save_path)
        raise RuntimeError("博睿康 TCP 模式未提供厂商训练接口")

    def get_impedance(self) -> List[float]:
        raise RuntimeError("请在 Neuracle.EEGRecorder 中查看博睿康阻抗/信号质量")

    def set_marker(self, marker_time: int) -> None:
        _ = marker_time
