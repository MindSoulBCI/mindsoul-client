

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class MIChannelData:
    data: np.ndarray
    hardware_channels: list[str]
    electrode_names: list[str]
    sampling_rate: float

    @property
    def channel_count(self) -> int:
        return int(self.data.shape[0])

    @property
    def sample_count(self) -> int:
        return int(self.data.shape[1])


class MIChannelSelector:
    """
    作用：按照 MI 模型规定的电极顺序选择 EEGPro32 通道。
    输入：通道映射配置和原始多通道 EEG。
    输出：MIChannelData，不负责滤波、分类或在线更新。
    """

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.channels = list(payload.get("channels", []))
        mi_cfg = dict(payload.get("mi", {}))
        self.model_channel_order = [str(x) for x in mi_cfg.get("model_channel_order", [])]
        self.minimum_channels = int(mi_cfg.get("minimum_channels", len(self.model_channel_order)))
        self._validate()

    @classmethod
    def from_json(cls, path: str | Path) -> "MIChannelSelector":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(payload)

    def _validate(self) -> None:
        if not self.channels:
            raise ValueError("channel mapping is empty")
        if not self.model_channel_order:
            raise ValueError("mi.model_channel_order is empty")

        hardware = [str(x.get("hardware", "")).strip() for x in self.channels]
        electrodes = [str(x.get("electrode", "")).strip() for x in self.channels]
        if len(hardware) != len(set(hardware)):
            raise ValueError("duplicate hardware channel")
        if len(electrodes) != len(set(electrodes)):
            raise ValueError("duplicate electrode name")

    def model_mapping(self, input_channel_names: list[str]) -> list[tuple[str, str]]:
        input_set = set(map(str, input_channel_names))
        e2h: dict[str, str] = {}
        for item in self.channels:
            if not bool(item.get("enabled", True)):
                continue
            h = str(item.get("hardware", "")).strip()
            e = str(item.get("electrode", "")).strip()
            if h in input_set and e:
                e2h[e] = h

        missing = [e for e in self.model_channel_order if e not in e2h]
        if missing:
            raise RuntimeError(
                "MI model channel mapping is incomplete. "
                f"Missing electrodes: {missing}"
            )

        mapping = [(e2h[e], e) for e in self.model_channel_order]
        if len(mapping) < self.minimum_channels:
            raise RuntimeError(
                f"Need >= {self.minimum_channels} MI channels, got {len(mapping)}"
            )
        return mapping

    def select(
        self,
        eeg_data: np.ndarray,
        input_channel_names: list[str],
        sampling_rate: float,
    ) -> MIChannelData:
        eeg_data = np.asarray(eeg_data)
        if eeg_data.ndim != 2:
            raise ValueError("eeg_data must be [channels, samples]")
        if eeg_data.shape[0] != len(input_channel_names):
            raise ValueError("channel dimension does not match input_channel_names")

        mapping = self.model_mapping(input_channel_names)
        idx = {name: i for i, name in enumerate(input_channel_names)}
        hardware = [h for h, _ in mapping]
        electrodes = [e for _, e in mapping]
        indices = [idx[h] for h in hardware]
        selected = np.asarray(eeg_data[indices, :], dtype=np.float64)

        return MIChannelData(
            data=selected,
            hardware_channels=hardware,
            electrode_names=electrodes,
            sampling_rate=float(sampling_rate),
        )
