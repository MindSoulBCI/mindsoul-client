"""
MI 单次实验会话模块。

输入：完整 32 通道 trial、硬件通道名称和真实提示标签。
输出：通道选择、预处理、EDAPT 预测和持续微调后的 trial 结果。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..eeg.channel import MIChannelSelector
from .edapt import EDAPTOnlineMI, MIPrediction
from .preprocessing import MIPreprocessConfig, MIPreprocessor


@dataclass(frozen=True)
class MITrialResult:
    prediction: MIPrediction
    hardware_channels: list[str]
    electrode_names: list[str]
    prepared_shape: tuple[int, int]


class EEGPro32MISession:
    """
    作用：串联 MI 通道选择、预处理和 EDAPT 在线分类。
    输入：项目路径、预训练检查点和运行设备。
    输出：可逐 trial 调用的 MI 算法会话。
    """

    def __init__(self, project_root: str | Path, checkpoint_path: str | Path, device: str = "auto"):
        self.root = Path(project_root).resolve()
        self.selector = MIChannelSelector.from_json(self.root / "config" / "channel.json")
        self.runtime = EDAPTOnlineMI(self.root, checkpoint_path, device=device)
        self.preprocessor = MIPreprocessor(
            MIPreprocessConfig(
                source_rate_hz=1000.0,
                target_rate_hz=float(self.runtime.metadata["target_rate_hz"]),
                fmin_hz=float(self.runtime.metadata["fmin_hz"]),
                fmax_hz=float(self.runtime.metadata["fmax_hz"]),
                mi_start_s=4.0,
                mi_end_s=8.0,
            )
        )

    def process_full_trial(
        self,
        eeg_uv_32: np.ndarray,
        input_channel_names: list[str],
        sampling_rate: float,
        true_label: int | str,
    ) -> MITrialResult:
        """
        作用：处理一个完整约 10 秒的 trial，模型只使用 4～8 秒运动想象段。
        输入：32 通道 EEG、硬件通道名、采样率和真实提示标签。
        输出：MITrialResult。
        """
        selected = self.selector.select(eeg_uv_32, input_channel_names, sampling_rate)
        if selected.electrode_names != self.runtime.channel_names:
            raise RuntimeError(
                "Live MI channel order differs from pretrained checkpoint.\n"
                f"live={selected.electrode_names}\ncheckpoint={self.runtime.channel_names}"
            )

        epoch_v = self.preprocessor.from_full_trial(
            selected_trial_uv=selected.data,
            channel_names=selected.electrode_names,
            source_rate_hz=selected.sampling_rate,
            expected_n_times=self.runtime.n_times,
        )
        pred = self.runtime.process_labeled_trial(epoch_v, true_label)
        return MITrialResult(
            prediction=pred,
            hardware_channels=selected.hardware_channels,
            electrode_names=selected.electrode_names,
            prepared_shape=tuple(map(int, epoch_v.shape)),
        )
