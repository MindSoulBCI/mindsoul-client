"""
SSVEP 预处理适配模块。

输入：已经选出的多通道 EEG。
输出：250 Hz、按原作者流程完成陷波和滤波器组处理的数据。
原作者预处理文件保存在 third_party 中，本模块只负责数据格式和调用。
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import numpy as np
from scipy import signal


TARGET_SAMPLING_RATE = 250.0
DEFAULT_SUBBANDS = 5


@dataclass(frozen=True)
class ProcessedSSVEPData:
    """进入 SSVEP 分类器的统一数据。"""

    data: np.ndarray
    hardware_channels: list[str]
    electrode_names: list[str]
    sampling_rate: float

    @property
    def subband_count(self) -> int:
        return int(self.data.shape[0])

    @property
    def channel_count(self) -> int:
        return int(self.data.shape[1])

    @property
    def sample_count(self) -> int:
        return int(self.data.shape[2])


class _RateContext:
    """为原作者预处理函数提供采样率字段。"""

    def __init__(self, srate: float) -> None:
        self.srate = float(srate)


def _load_original_preprocess_module() -> ModuleType:
    """加载原作者的预处理模块，原文件保持不变。"""

    path = (
        Path(__file__).resolve().parent
        / "third_party"
        / "ssvep_analysis_toolbox"
        / "SSVEPAnalysisToolbox"
        / "utils"
        / "benchmarkpreprocess.py"
    )

    if not path.exists():
        raise FileNotFoundError(
            "Missing original SSVEP Analysis Toolbox preprocessing file: "
            f"{path}"
        )

    spec = importlib.util.spec_from_file_location(
        "_original_ssvep_benchmarkpreprocess",
        path,
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load preprocessing module: {path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_ORIGINAL_PREPROCESS = _load_original_preprocess_module()


def _resample_to_250(
    data: np.ndarray,
    sampling_rate: float,
) -> np.ndarray:
    """
    只做设备采样率 -> 250 Hz 的抗混叠重采样。

    原作者 Benchmark/Online-TDCA 实验使用 250 Hz；
    notch 和 filter bank 仍直接调用原作者代码。
    """

    sampling_rate = float(sampling_rate)

    if sampling_rate <= 0:
        raise ValueError("sampling_rate must be > 0")

    if np.isclose(sampling_rate, TARGET_SAMPLING_RATE):
        return np.asarray(data, dtype=np.float64)

    ratio = Fraction(
        TARGET_SAMPLING_RATE / sampling_rate
    ).limit_denominator(1000)

    return signal.resample_poly(
        np.asarray(data, dtype=np.float64),
        up=ratio.numerator,
        down=ratio.denominator,
        axis=1,
    )


def prepare_ssvep_data(
    channel_data,
    num_subbands: int = DEFAULT_SUBBANDS,
    crop_start_seconds: float = 0.0,
    crop_duration_seconds: float | None = None,
) -> ProcessedSSVEPData:
    """
    将 channel.py 输出整理成 Online TDCA 可直接使用的数据。

    输入对象需要提供：
        data                [K, samples]
        hardware_channels
        electrode_names
        sampling_rate

    输出：
        data.shape = [filterbank, K, samples_250Hz]

    处理顺序保持与原作者 Online TDCA 实验一致：
    1. 1000/500/... Hz -> 250 Hz
    2. 调用原作者 50 Hz notch
    3. 调用原作者 5 子带 Chebyshev filter bank
    4. 如指定 crop，则在滤波完成后再截取分析窗口

    原作者 filter_benchmark.m 先滤完整刺激段，
    test_online_tdca.m 再去掉视觉延迟并截取信号窗口。

    不负责通道映射，也不负责分类。
    """

    data = np.asarray(channel_data.data)

    if data.ndim != 2:
        raise ValueError(
            "channel_data.data must have shape [channels, samples]"
        )

    if data.shape[0] < 1:
        raise ValueError("At least one selected EEG channel is required")

    hardware_channels = list(channel_data.hardware_channels)
    electrode_names = list(channel_data.electrode_names)

    if len(hardware_channels) != data.shape[0]:
        raise ValueError("hardware_channels length does not match EEG data")

    if len(electrode_names) != data.shape[0]:
        raise ValueError("electrode_names length does not match EEG data")

    data_250 = _resample_to_250(
        data=data,
        sampling_rate=float(channel_data.sampling_rate),
    )

    context = _RateContext(TARGET_SAMPLING_RATE)

    # 调用原作者的 50 Hz 陷波处理。
    notched = _ORIGINAL_PREPROCESS.preprocess(
        context,
        data_250,
    )

    # 调用原作者的五子带滤波器组。
    filterbank_data = _ORIGINAL_PREPROCESS.filterbank(
        context,
        notched,
        num_subbands=int(num_subbands),
    )

    crop_start_seconds = float(crop_start_seconds)
    if crop_start_seconds < 0:
        raise ValueError("crop_start_seconds must be >= 0")

    if crop_duration_seconds is not None:
        crop_duration_seconds = float(crop_duration_seconds)
        if crop_duration_seconds <= 0:
            raise ValueError("crop_duration_seconds must be > 0")

    crop_start = int(round(crop_start_seconds * TARGET_SAMPLING_RATE))

    if crop_duration_seconds is None:
        crop_end = filterbank_data.shape[2]
    else:
        crop_end = crop_start + int(
            round(crop_duration_seconds * TARGET_SAMPLING_RATE)
        )

    if crop_start >= filterbank_data.shape[2]:
        raise ValueError(
            "crop_start_seconds is outside the processed signal"
        )

    if crop_end > filterbank_data.shape[2]:
        raise ValueError(
            "Processed stimulus segment is too short for the requested "
            f"crop: need {crop_end} samples, have "
            f"{filterbank_data.shape[2]}"
        )

    filterbank_data = filterbank_data[:, :, crop_start:crop_end]

    return ProcessedSSVEPData(
        data=np.asarray(filterbank_data, dtype=np.float64),
        hardware_channels=hardware_channels,
        electrode_names=electrode_names,
        sampling_rate=TARGET_SAMPLING_RATE,
    )


def original_filterbank_weights(
    num_subbands: int = DEFAULT_SUBBANDS,
) -> np.ndarray:
    """返回原作者定义的滤波器组权重。"""

    weights = _ORIGINAL_PREPROCESS.suggested_weights_filterbank(
        int(num_subbands)
    )
    return np.asarray(weights, dtype=np.float64)