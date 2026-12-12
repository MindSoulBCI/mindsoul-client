"""NeuSen W through Collect/Jellyfish, single EEG device with metadata from the vendor stream."""

from collections import deque
import socket
import struct
import time

import numpy as np

from .neuracle_stream import NeuracleProtocolError


NEUSENW_ID = "neuracle_neusenw"
META = b"\x5f\xf5"
DATA = b"\x5a\xa5"
META_ACK = b"\xf5\x5f\x5f\xf5"


def text_fields(body, offset, count):
    return [body[i:i+10].decode("utf-8").strip("\0 ")
            for i in range(offset, offset + count * 10, 10)]


class NeusenWAdapter:
    CONNECT_TIMEOUT_SEC = 11

    def __init__(self, config, log_fn):
        self.host, self.port = config["host"], config["port"]
        self.log = log_fn
        self.client_ip = self.host
        self.channel_labels = []
        self.channel_count = 0
        self.sampling_rate = 1000
        self.chunk_samples = 100
        self._socket = None
        self._frames = deque()
        self._markers = []
        self._next_stamp = None
        self._received = 0
        self.streaming = False

    def is_connected(self):
        return self._socket is not None

    def _read_exact(self, length, deadline):
        result = bytearray()
        sock = self._socket
        while len(result) < length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Collect 转发等待超时")
            sock.settimeout(remaining)
            chunk = sock.recv(length - len(result))
            if not chunk:
                raise ConnectionError("Collect 已关闭数据转发")
            result.extend(chunk)
        return bytes(result)

    def _packet(self, deadline):
        prefix = self._read_exact(10, deadline)
        token, header, total = struct.unpack("<2sII", prefix)
        expected = {META: 18, DATA: 30}.get(token)
        if expected != header or not header + 6 <= total <= 4 * 1024 * 1024:
            raise NeuracleProtocolError("数据包不是已支持的 Jellyfish 格式，请检查 Collect 转发")
        packet = prefix + self._read_exact(total - len(prefix), deadline)
        if packet[-2:] != token[::-1]:
            raise NeuracleProtocolError("Jellyfish 包尾错误")
        return token, packet

    def connect(self):
        if self.is_connected():
            return
        self._received = 0
        self._socket = socket.create_connection((self.host, self.port), timeout=5)
        try:
            token, packet = self._packet(time.monotonic() + 5)
            if token != META:
                raise NeuracleProtocolError("连接后未收到 Jellyfish 通道 Meta 包")
            self._parse_meta(packet)
            self._socket.sendall(META_ACK)
        except (OSError, ValueError, struct.error):
            self.disconnect()
            raise
        self.log("info", f"Collect 通道表：{self.channel_count} EEG / {self.sampling_rate} Hz")

    def _parse_meta(self, packet):
        flag, modules = struct.unpack_from("<II", packet, 10)
        if modules not in (1, 2) or len(packet) < 18+4*modules+98:
            raise NeuracleProtocolError("请在 Collect 只选择一个脑电设备转发")
        offsets = struct.unpack_from(f"<{modules}I", packet, 18)
        if offsets[0] < 18+4*modules or any(b-a < 98 for a,b in zip(offsets, (*offsets[1:],len(packet)-2))):
            raise NeuracleProtocolError("Jellyfish 探头 Meta 偏移不符")
        bodies = [packet[a:b] for a,b in zip(offsets, (*offsets[1:],len(packet)-2))]
        if len(bodies) == 2 and (flag % 2 != 1 or sum(b[90:94]==bytes(4) for b in bodies) != 1):
            raise NeuracleProtocolError("请在 Collect 只选择一个 EEG 探头，可保留独立 Trigger")
        body = next((body for body in bodies if body[90:94]!=bytes(4)), None)
        if body is None:
            raise NeuracleProtocolError("Collect Meta 未包含脑电探头")
        serial, count = struct.unpack_from("<II", body, 90)
        if not 1 <= count <= 256 or len(body) != 98 + 45 * count:
            raise NeuracleProtocolError("Jellyfish 通道 Meta 长度不符")
        labels = text_fields(body, 98, count)
        types = text_fields(body, 98 + 10 * count, count)
        rates = struct.unpack_from(f"<{count}I", body, 98 + 20 * count)
        points = struct.unpack_from(f"<{count}I", body, 98 + 24 * count)
        eeg = [i for i, kind in enumerate(types) if kind.upper() == "EEG"]
        names = [labels[i] for i in eeg]
        if len(set(n.casefold() for n in names if n)) != len(names) or not names:
            raise NeuracleProtocolError("请在 Collect 配置非空、唯一的 EEG 导联名")
        rate = rates[eeg[0]]
        if not 100 <= rate <= 16000 or not points[eeg[0]] or any(
                rates[i] != rate or points[i] != points[eeg[0]] for i in eeg):
            raise NeuracleProtocolError("EEG 导联必须使用相同采样率和每包样本数")
        self._serial, self._points, self._eeg = serial, points, eeg
        self._meta_signature = packet[10:]
        self._separate_trigger = modules == 2
        self._last_trigger = 0
        self._eeg_points = points[eeg[0]]
        self.channel_labels, self.channel_count = names, len(names)
        self.sampling_rate, self.chunk_samples = rate, rate // 10
        self._hardware_trigger = any(kind.upper() in ("TRG", "TRIGGER") for kind in types)
        self._trigger_index = next((i for i, kind in enumerate(types)
                                    if kind.upper() in ("TRG", "TRIGGER")), None)
        self._next_stamp = None

    def _decode_data(self, packet):
        stamp, duration, trigger_count, _, modules, offset = struct.unpack_from("<6I", packet, 10)
        end = len(packet) - 2 - 34 * trigger_count
        count = len(self._points)
        if modules != 1 or not 34 <= offset <= end-4:
            raise NeuracleProtocolError("Jellyfish 数据包探头偏移无效")
        serial = struct.unpack_from("<I", packet, offset)[0]
        if serial == 0 and self._separate_trigger:
            # Separate trigger packets are not used for software-timed inference.
            return None
        if end-offset != 4+count+4*sum(self._points):
            raise NeuracleProtocolError("Jellyfish 脑电包尺寸与 Meta 不一致")
        if serial != self._serial:
            raise NeuracleProtocolError("Collect 转发的探头已变更，请重连")
        if abs(duration*self.sampling_rate/1000 - self._eeg_points) > .01:
            raise NeuracleProtocolError("Collect 采样点数和设备时间戳不一致")
        if self._next_stamp is not None and stamp != self._next_stamp:
            raise NeuracleProtocolError("Collect 脑电时间戳不连续，已停止当前连续采集")
        self._next_stamp = (stamp + duration) & 0xffffffff
        flags = packet[offset+4:offset+4+count]
        if any(not flags[i] for i in self._eeg):
            raise NeuracleProtocolError("Collect 脑电包含未输出的 EEG 通道")
        values = np.frombuffer(packet, dtype="<f4", offset=offset+4+count, count=sum(self._points))
        rows = np.split(values, np.cumsum(self._points)[:-1])
        samples = np.stack([rows[i] for i in self._eeg], axis=1)
        if not np.isfinite(samples).all():
            raise NeuracleProtocolError("Collect 脑电数据包含非有限数值")
        markers = []
        if self._trigger_index is not None and self._points[self._trigger_index]:
            row = rows[self._trigger_index]
            step = self._eeg_points / row.size
            for i, value in enumerate(row):
                if np.isfinite(value) and value.is_integer():
                    if value > 0 and value != self._last_trigger:
                        markers.append((min(self._eeg_points-1, int(i*step)), int(value)))
                    self._last_trigger = value
        return samples, markers

    def start_stream(self):
        # Open a new TCP subscription to avoid replaying accumulated socket data.
        if not self.streaming:
            self.disconnect()
            self.connect()
            self._last_trigger = 0
            self.streaming = True

    def prepare_collection(self):
        if not self.is_connected():
            self.connect()

    def resume_preview(self):
        self.streaming = True

    def stop_stream(self):
        self.streaming = False

    def read_chunk(self, point_num=None):
        count = int(point_num or self.chunk_samples)
        if not self.is_connected() or count <= 0:
            raise ConnectionError("Collect 未连接或请求长度无效")
        chunks, start, remaining = [], 0, count
        deadline = time.monotonic() + 5
        while remaining:
            if not self._frames:
                token, packet = self._packet(deadline)
                if token == META:
                    if packet[10:] != self._meta_signature:
                        raise NeuracleProtocolError("Collect 通道参数发生变化，请重连")
                    continue
                decoded = self._decode_data(packet)
                if decoded is None:
                    continue
                self._frames.append(decoded)
            samples, markers = self._frames.popleft()
            length = min(remaining, len(samples))
            chunks.append(samples[:length])
            self._markers.extend(dict(value=v, offsetSamples=start+i, chunkSamples=count,
                                      samplingRate=self.sampling_rate, source="neuracle_neusenw_collect")
                                 for i, v in markers if i < length)
            if len(samples) > length:
                self._frames.appendleft((samples[length:], [(i-length,v) for i,v in markers if i >= length]))
            start += length
            remaining -= length
        self._received += count
        return np.concatenate(chunks).T, np.arange(count)/self.sampling_rate

    def drain_hardware_markers(self):
        markers, self._markers = self._markers, []
        return markers

    def disconnect(self):
        sock, self._socket = self._socket, None
        self._frames.clear()
        self._markers.clear()
        self.streaming = False
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    close = disconnect

    def status_snapshot(self):
        return dict(status="connected" if self.is_connected() else "disconnected",
                    clientIp=self.host if self.is_connected() else None,
                    deviceProfileId=NEUSENW_ID, deviceName="博睿康 NeuSen W · Collect",
                    streaming=self.streaming, streamFormat="Jellyfish" if self.is_connected() else "waiting_for_data",
                    receivedSamples=self._received, dataValidated=self._received > 0, channelCount=self.channel_count,
                    channelLabels=self.channel_labels, samplingRate=self.sampling_rate,
                    capabilities=dict(rawEeg=True, softwareMarkers=True, hardwareTrigger=getattr(self, "_hardware_trigger", False),
                                      impedance=False, vendorAlgorithms=False))
