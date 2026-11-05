"""Incremental readers for the two vendor MATLAB DataParser APIs supplied by the user.

HEEG: 26-byte header, channel-major float32 EEG, 30-byte trigger area,
A5 5A trailer. 2024 uses a byte trigger; 2021 uses decimal text.
This is the external DataService protocol, NOT Pony's internal TCP4097.
"""
from collections import deque
import re
import struct

import numpy as np

FORMATS = ('auto', 'raw_float32', 'heeg_2024', 'heeg_2021')


class NeuracleProtocolError(ValueError):
    pass


class NeuracleStreamParser:
    def __init__(self, channels, rate, trigger=True, stream_format='auto', auto_channels=False):
        if stream_format not in FORMATS:
            raise ValueError('不支持的数据转发格式')
        self.channels, self.rate, self.trigger = int(channels), int(rate), bool(trigger)
        self.auto_channels = bool(auto_channels)
        if self.auto_channels and stream_format in ('raw_float32', 'heeg_2021'):
            raise ValueError('无参数包头的转发格式不能自动识别通道数；请关闭自动参数并填写实际通道数/采样率')
        self.requested = stream_format
        self.selected = None if stream_format == 'auto' else stream_format
        self.buffer = bytearray()
        self.blocks = deque()
        self.ready_samples = 0
        self.packets = 0
        self.initial_discarded_bytes = 0
        self.header = None
        self._has_parsed_packet = False

    @property
    def packet_points(self):
        if self.rate <= 1000:
            return 1
        if self.rate % 1000:
            raise NeuracleProtocolError('HEEG 高采样率必须是 1000 Hz 的整数倍')
        return self.rate // 1000

    def feed(self, chunk):
        self.buffer.extend(chunk)
        if len(self.buffer) > 8 * 1024 * 1024:
            raise NeuracleProtocolError('转发数据积压或协议错误，请停止采集并核对转发格式')
        if self.selected is None and not self._detect():
            return
        if self.selected == 'raw_float32':
            self._raw()
        else:
            self._heeg()

    def _detect(self):
        # Probe complete HEEG packets before interpreting bytes as float32.
        size = 26 + self.packet_points * self.channels * 4 + 30 + 2
        pos = self.buffer.find(b'\x5a\xa5')
        if pos >= 0:
            if len(self.buffer) < pos + 26:
                return False
            channels, rate = struct.unpack_from('<II', self.buffer, pos + 14)
            points = 1 if rate <= 1000 else max(1, rate // 1000)
            valid_metadata = 1 <= channels <= 1024 and rate in (250, 500, 1000, 2000, 4000, 8000, 16000)
            detected_size = 26 + points * channels * 4 + 32 if valid_metadata else size
            if len(self.buffer) < pos + detected_size:
                return False
            if self.buffer[pos + detected_size - 2:pos + detected_size] == b'\xa5\x5a':
                if valid_metadata and (channels != self.channels or rate != self.rate):
                    if not self.auto_channels:
                        raise NeuracleProtocolError(f'HEEG 实际包头为 {channels} 通道/{rate} Hz，配置为 {self.channels} 通道/{self.rate} Hz')
                    self.channels, self.rate = channels, rate
                if pos:
                    self.initial_discarded_bytes += pos
                    del self.buffer[:pos]
                if valid_metadata:
                    self.selected = 'heeg_2024'
                else:
                    if self.auto_channels:
                        raise NeuracleProtocolError('旧版 HEEG 缺少通道参数包头；请关闭自动参数并填写实际通道数/采样率')
                    trigger = bytes(self.buffer[26 + self.packet_points*self.channels*4:detected_size-2]).strip(b'\x00 \r\n\t')
                    if trigger and re.fullmatch(rb'[+-]?\d+(?:\.0+)?', trigger):
                        self.selected = 'heeg_2021'
                    else:
                        raise NeuracleProtocolError('已识别 HEEG 包头，但版本/Trigger 无法自动判定；请选择厂家 2024 或 2021 格式')
                return True
        # A short partial header must not become fake EEG. No fixed montage or
        # sample-rate can be discovered from headerless float32.
        if len(self.buffer) < max(size, (self.channels + int(self.trigger))*4*2):
            return False
        if self.buffer[:2] == b'\x5a\xa5':
            raise NeuracleProtocolError('HEEG 包结构与配置不符，请选择正确版本并核对通道数')
        if self.auto_channels:
            raise NeuracleProtocolError('转发流没有可识别的参数包头；不能猜测通道数，请关闭自动参数并填写实际转发配置')
        self.selected = 'raw_float32'
        return True

    def _append(self, block):
        if not np.isfinite(block).all():
            raise NeuracleProtocolError('转发 EEG 含非有限数值，不能录制或送入模型')
        self.blocks.append(block)
        self.ready_samples += block.shape[0]

    def _raw(self):
        width = self.channels + int(self.trigger)
        count = len(self.buffer) // (width*4)
        if not count:
            return
        size = count*width*4
        frames = np.frombuffer(bytes(self.buffer[:size]), dtype='<f4').reshape(count, width).astype(float)
        del self.buffer[:size]
        self._append(frames)
        self.packets += count

    def _heeg(self):
        if self.selected == 'heeg_2024' and self.auto_channels and not self._has_parsed_packet:
            pos = self.buffer.find(b'\x5a\xa5')
            if pos < 0 or len(self.buffer) < pos + 26:
                return
            channels, rate = struct.unpack_from('<II', self.buffer, pos + 14)
            if not 1 <= channels <= 1024 or rate not in (250, 500, 1000, 2000, 4000, 8000, 16000):
                raise NeuracleProtocolError('HEEG 参数包头无效，不能自动配置')
            self.channels, self.rate = channels, rate
        points = self.packet_points
        payload_size = points*self.channels*4
        size = 26 + payload_size + 30 + 2
        while True:
            if len(self.buffer) < 2:
                return
            if self.buffer[:2] != b'\x5a\xa5':
                if self._has_parsed_packet:
                    raise NeuracleProtocolError('HEEG 采集中包头错位，录制必须停止以免时间轴被拼接')
                pos = self.buffer.find(b'\x5a\xa5')
                if pos < 0:
                    keep = 1 if self.buffer[-1:] == b'\x5a' else 0
                    discard = len(self.buffer)-keep
                    self.initial_discarded_bytes += discard
                    del self.buffer[:discard]
                    return
                self.initial_discarded_bytes += pos
                del self.buffer[:pos]
            if self.selected == 'heeg_2024' and len(self.buffer) >= 26:
                channels, rate = struct.unpack_from('<II', self.buffer, 14)
                if channels != self.channels or rate != self.rate:
                    raise NeuracleProtocolError(f'HEEG 包头 {channels} 通道/{rate} Hz 与当前配置不一致；请重连后重新识别')
            if len(self.buffer) < size:
                return
            if self.buffer[size-2:size] != b'\xa5\x5a':
                raise NeuracleProtocolError('HEEG 包尾错误，请核对通道数、采样率和转发版本')
            if self.selected == 'heeg_2024':
                channels, rate = struct.unpack_from('<II', self.buffer, 14)
                if channels != self.channels or rate != self.rate:
                    raise NeuracleProtocolError(f'HEEG 包头 {channels} 通道/{rate} Hz 与当前配置不一致')
                self.header = {'channelCount': channels, 'samplingRate': rate}
            eeg = np.frombuffer(bytes(self.buffer[26:26+payload_size]), dtype='<f4').reshape(self.channels, points).T.astype(float)
            zone = bytes(self.buffer[26+payload_size:size-2])
            if self.selected == 'heeg_2021':
                token = zone.strip(b'\x00 \r\n\t')
                if token and not re.fullmatch(rb'[+-]?\d+(?:\.0+)?', token):
                    raise NeuracleProtocolError('HEEG 2021 Trigger 不是十进制文本，请核对版本')
                event = int(float(token)) if token else 0
            else:
                event = zone[0]
            if self.trigger:
                events = np.zeros((points, 1))
                events[0, 0] = event
                eeg = np.concatenate((eeg, events), axis=1)
            self._append(eeg)
            self._has_parsed_packet = True
            self.packets += 1
            del self.buffer[:size]

    def take(self, count):
        if self.ready_samples < count:
            raise ValueError('数据不足')
        parts = []
        remaining = count
        while remaining:
            block = self.blocks.popleft()
            used = min(remaining, block.shape[0])
            parts.append(block[:used])
            if used < block.shape[0]:
                self.blocks.appendleft(block[used:])
            remaining -= used
        self.ready_samples -= count
        return np.concatenate(parts, axis=0)

    def discard_ready(self):
        self.blocks.clear()
        self.ready_samples = 0
