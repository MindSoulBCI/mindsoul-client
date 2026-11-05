"""Interface SDK 模拟器 - 与最新公开文档一致."""
import logging
import json
import os
import time
from typing import Any, Dict, Optional

import numpy as np

# 配置日志
logger = logging.getLogger(__name__)


class _DataAcquisition:
    """内部 DataAcquisition 实例."""

    def __init__(self) -> None:
        self.client_ip: Optional[str] = None


class Interface:
    """EEG-SSVEP 在线解码系统 Interface 模拟器.

    接口与真实 interface.pyd 完全一致。
    """

    def __init__(self) -> None:
        """创建接口实例，初始化默认算法参数."""
        self.daq: Optional[_DataAcquisition] = None
        self._algorithm_config: Dict[str, Any] = {}
        self._connected: bool = False
        self._classify_started: bool = False
        self._classify_finished: bool = False
        self._classify_result: int = 0
        self._sampling_rate: int = 2000
        self._seq: int = 0
        self._classify_start_time: float = 0.0
        self._window_time: float = 3.0
        self._waveform_mode: str = os.getenv("EEG_SIM_WAVEFORM", "legacy").strip().lower() or "legacy"

    def set_algorithm(self, param: Dict[str, Any]) -> None:
        """设置算法类型及参数.

        Args:
            param: 算法配置字典，例如:
                {"algorithm": "SSVEP", "freqs": [8.6, 9.6], "window_time": 3.0, "sampling_rate": 2000}
                {"algorithm": "CSP_LDA", "channels": ["C3", "Cz", "C4"]}
        """
        self._algorithm_config = param
        if "sampling_rate" in param:
            self._sampling_rate = param["sampling_rate"]
        if "window_time" in param:
            self._window_time = param["window_time"]
        logger.info(f"算法已配置: {param}")

    def connect_device(self) -> None:
        """连接 EEG 设备.

        模拟设备连接过程。
        """
        # 如果已连接，先断开再重新连接（支持重连场景）
        if self._connected:
            self._connected = False
            self.daq = None
            logger.info("设备已断开，准备重新连接")

        # 模拟设备连接
        self.daq = _DataAcquisition()
        self.daq.client_ip = "127.0.0.1"
        self._connected = True
        # 重置分类状态
        self._classify_started = False
        self._classify_finished = False
        self._classify_result = 0
        self._seq = 0
        logger.info("设备连接成功")

    def disconnect_device(self) -> None:
        """断开 EEG 设备连接."""
        self._connected = False
        self.daq = None
        # 重置分类状态
        self._classify_started = False
        self._classify_finished = False
        self._classify_result = 0
        self._seq = 0
        logger.info("设备已断开")

    def is_device_connect(self) -> bool:
        """检查设备是否连接.

        Returns:
            True / False
        """
        return self._connected

    def read_device_data(self, point_num: int) -> np.ndarray:
        """从设备读取指定点数的实时数据 (BDF 格式存储).

        Args:
            point_num: 要读取的采样点数量

        Returns:
            data: (channel_num, point_num) 多通道 EEG 数据（单位：μV）
        """
        if not self._connected:
            raise RuntimeError("device is not connected")

        if self._waveform_mode == "ramp":
            data = self._generate_ramp_data(point_num)
        else:
            data = self._generate_legacy_data(point_num)

        # 模拟阻塞读取的时间
        read_time = point_num / float(self._sampling_rate)
        time.sleep(read_time)

        self._seq += 1
        return data

    def _generate_legacy_data(self, point_num: int) -> np.ndarray:
        n_channels = 32
        # The web monitor expects calibrated microvolts. Earlier simulator
        # builds emitted ADC-like values around 135000, which saturated every
        # trace and appeared as a flat line.
        base_offset = 0.0

        t = np.arange(point_num) / float(self._sampling_rate)
        t += self._seq * point_num / float(self._sampling_rate)

        data = np.zeros((n_channels, point_num), dtype=np.float64)
        for ch in range(n_channels):
            np.random.seed(42 + ch)

            alpha_freq = 10.0 + 0.5 * np.sin(2.0 * np.pi * 0.1 * t)
            alpha = 20.0 * np.sin(2.0 * np.pi * alpha_freq * t + np.random.uniform(0, 2 * np.pi))

            drift = 10.0 * np.sin(2.0 * np.pi * 0.8 * t + np.random.uniform(0, 2 * np.pi))
            blink_prob = 0.001
            blink_mask = np.random.rand(point_num) < blink_prob
            blink_times = np.where(blink_mask)[0]
            for bt in blink_times:
                if bt + 50 < point_num:
                    blink = 50.0 * np.exp(-((np.arange(50) - 25) ** 2) / 100)
                    drift[bt:bt + 50] += blink

            emg = np.zeros(point_num)
            if point_num > 100 and np.random.rand() < 0.1:
                emg_onset = np.random.randint(0, max(1, point_num - 100))
                emg[emg_onset:emg_onset + 100] = 15.0 * np.random.randn(100)

            pink_noise = np.zeros(point_num)
            for freq in [1, 2, 4, 8, 16]:
                pink_noise += np.random.randn(point_num) * (1.0 / freq)
            pink_noise *= 3.0

            powerline = 3.0 * np.sin(2.0 * np.pi * 50.0 * t + np.random.uniform(0, 2 * np.pi))

            if ch > 0:
                common_signal = 5.0 * np.sin(2.0 * np.pi * 9.5 * (t + ch * 0.001))
            else:
                common_signal = 0.0

            signal = alpha + drift + emg + pink_noise + powerline + common_signal
            signal += 2.0 * np.random.randn(point_num)
            data[ch, :] = base_offset + signal

        return data

    def _generate_ramp_data(self, point_num: int) -> np.ndarray:
        n_channels = 32
        base_offset = 135000.0
        slope = 20.0
        chunk_offset = self._seq * point_num * slope
        line = base_offset + chunk_offset + np.arange(point_num, dtype=np.float64) * slope
        return np.tile(line, (n_channels, 1))

    def start_classify(self) -> None:
        """启动在线脑信号分类（如 SSVEP 类别预测）.

        阻塞式调用，等待 window_time 秒数据收集完毕并自动完成推理。
        """
        if not self._connected:
            raise RuntimeError("device is not connected")

        logger.info(f"开始分类, window_time={self._window_time} 秒")

        # 模拟阻塞等待数据收集
        self._classify_start_time = time.time()
        time.sleep(self._window_time)

        # 模拟分类完成
        self._classify_started = True
        self._classify_finished = True

        # 随机生成分类结果 (0=无目标, 1, 2, ...)
        freqs = self._algorithm_config.get("freqs", [])
        if freqs:
            # 有 freqs 配置时，随机选择一个目标
            self._classify_result = np.random.randint(0, len(freqs) + 1)
        else:
            # 无 freqs 配置时，随机选择 0-2
            self._classify_result = np.random.randint(0, 3)

        logger.info(f"分类完成, result={self._classify_result}")

    def is_algorithm_finished(self) -> bool:
        """查询当前算法处理是否完成.

        Returns:
            True（已完成） / False（处理中）
        """
        return self._classify_finished

    def get_algorithm_output(self) -> int:
        """获取算法处理结果（如分类标签）.

        Returns:
            int（例如：0=无目标，1=目标1，2=目标2）
        """
        return self._classify_result

    def train_mi_model(self, data_path: str, save_path: Optional[str] = None) -> None:
        """训练运动想象分类模型.

        Args:
            data_path: 训练数据集路径（.bdf 格式）
            save_path: 模型的权重参数保存路径
        """
        logger.info(f"训练模型: {data_path}, 保存到: {save_path}")
        # 模拟训练时间
        time.sleep(1.0)
        if not save_path:
            return

        os.makedirs(os.path.dirname(save_path) or ".", exist_ok=True)
        channels = self._algorithm_config.get("channels", ["C3", "Cz", "C4"])
        metadata = {
            "algorithm": self._algorithm_config.get("algorithm", "CSP_LDA"),
            "channels": channels,
            "sampling_rate": self._sampling_rate,
            "window_time": self._window_time,
            "data_path": data_path,
        }
        weights = np.linspace(0.05, 2.5, 512, dtype=np.float32)
        projection = np.random.default_rng(42).normal(0.0, 1.0, size=(16, 16)).astype(np.float32)

        with open(f"{save_path}_meta.json", "w", encoding="utf-8") as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)

        with open(f"{save_path}_weights.bin", "wb") as f:
            f.write(weights.tobytes())

        with open(f"{save_path}_projection.npy", "wb") as f:
            np.save(f, projection)

    def get_device_impedance(self) -> Dict[str, str]:
        """获取各通道电极阻抗等级.

        Returns:
            Dict[str, str]，键为通道名称（如 'FP1'），值为接触等级（"好"，"较好"，"差"）
        """
        if not self._connected:
            raise RuntimeError("device is not connected")
        # 返回模拟阻抗等级
        channels = ['FP1', 'FP2', 'F7', 'F3', 'Fz', 'F4', 'F8', 'T3', 'C3', 'Cz',
                    'C4', 'T4', 'T5', 'P3', 'Pz', 'P4', 'T6', 'O1', 'O2', 'PO3',
                    'PO4', 'POz', 'Oz', 'Fp1', 'Fp2', 'AF3', 'AF4', 'FC1', 'FC2',
                    'FC5', 'FC6', 'CP5']
        levels = ["好", "较好", "差"]
        return {channels[i]: levels[i % 3] for i in range(32)}
