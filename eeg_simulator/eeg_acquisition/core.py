"""模拟 EEG 数据采集 SDK - 与真实 SDK 完全一致."""
import socket
import time
from typing import Optional

import numpy as np


class DataAcquisition:
    """EEG 数据采集 SDK 模拟器.
    
    接口与真实 eeg_acquisition.pyd 完全一致。
    """

    def __init__(self, tcp_port: int = 5001, sampling_rate: int = 2000):
        self.tcp_port: int = tcp_port
        self.sampling_rate: int = sampling_rate
        self.n_channels: int = 32
        self.is_streaming: bool = False
        self.tcp_sock: Optional[socket.socket] = None
        self.client_ip: Optional[str] = None

        self._connected = False
        self._seq = 0
        self._next_read_at: Optional[float] = None

    def connect(self) -> None:
        """阻塞式连接，等待硬件放大器连入."""
        # 模拟 TCP Server 监听
        self.tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp_sock.bind(("0.0.0.0", self.tcp_port))
        self.tcp_sock.listen(1)
        self.tcp_sock.settimeout(1.0)

        # 模拟等待硬件连接（1秒后自动返回）
        try:
            conn, addr = self.tcp_sock.accept()
            conn.close()
            self.client_ip = addr[0]
        except socket.timeout:
            # 模拟器：超时后自动模拟连接
            self.client_ip = "127.0.0.1"

        self._connected = True
        self._next_read_at = None

    def disconnect(self) -> None:
        """断开连接，释放端口."""
        if self.tcp_sock:
            try:
                self.tcp_sock.close()
            except Exception:
                pass
            self.tcp_sock = None
        self._connected = False
        self.is_streaming = False
        self.client_ip = None
        self._next_read_at = None

    def is_connected(self) -> bool:
        """检查设备是否已连接."""
        return self._connected

    def start_stream(self) -> None:
        """开始接收数据流."""
        if not self._connected:
            raise RuntimeError("device not connected")
        self.is_streaming = True

    def stop_stream(self) -> None:
        """停止数据流."""
        self.is_streaming = False
        self._next_read_at = None

    def read_chunk(self, n_samples: int) -> np.ndarray:
        """阻塞读取指定长度的脑电数据.
        
        Returns:
            (32, n_samples) 无符号整数矩阵
        """
        if not self._connected:
            raise RuntimeError("device not connected")

        # 模拟阻塞读取的时间
        sample_interval = n_samples / float(self.sampling_rate)
        now = time.time()
        if self._next_read_at is None:
            self._next_read_at = now + sample_interval
        sleep_for = self._next_read_at - now
        if sleep_for > 0:
            time.sleep(sleep_for)
        self._next_read_at = self._next_read_at + sample_interval

        self._seq += 1

        # 生成模拟 EEG 数据
        data = np.random.randint(
            8000000, 9000000,
            size=(self.n_channels, n_samples),
            dtype=np.uint32
        )
        return data
