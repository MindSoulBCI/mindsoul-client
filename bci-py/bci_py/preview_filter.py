"""Stateful display-only EEG filters applied before preview downsampling.

The acquisition thread sends the unmodified matrix to recorders and algorithms
before calling this module.  This keeps BDF, MI and SSVEP inputs raw while the
operator can still inspect a correctly filtered low-bandwidth preview.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np
from scipy.signal import butter, iirnotch, sosfilt, tf2sos


DISPLAY_BANDS = {
    "raw": None,
    "0.5-40": (0.5, 40.0),
    "8-30": (8.0, 30.0),
}
NOTCH_FREQUENCIES = (0, 50, 60)


class PreviewFilter:
    """Causal per-channel filter whose state survives consecutive chunks."""

    def __init__(self) -> None:
        self.band = "raw"
        self.notch = 0
        self._signature: Tuple[Any, ...] | None = None
        self._stages = []

    def configure(self, band: Any = "raw", notch: Any = 0, sampling_rate: Any = None) -> Dict[str, Any]:
        band = str(band or "raw")
        if band not in DISPLAY_BANDS:
            raise ValueError("显示滤波仅支持 raw、0.5-40、8-30")
        try:
            notch = int(notch or 0)
        except (TypeError, ValueError) as error:
            raise ValueError("工频陷波仅支持关闭、50 Hz 或 60 Hz") from error
        if notch not in NOTCH_FREQUENCIES:
            raise ValueError("工频陷波仅支持关闭、50 Hz 或 60 Hz")
        if sampling_rate is not None:
            rate = float(sampling_rate)
            if rate <= 0:
                raise ValueError("采样率无效")
            upper = DISPLAY_BANDS[band][1] if DISPLAY_BANDS[band] else 0
            if upper and upper >= rate / 2:
                raise ValueError(f"{band} Hz 显示滤波不适用于 {rate:g} Hz 采样率")
            if notch and notch >= rate / 2:
                raise ValueError(f"{notch} Hz 陷波不适用于 {rate:g} Hz 采样率")
        if (band, notch) != (self.band, self.notch):
            self.band, self.notch = band, notch
            self.reset()
        return self.status(sampling_rate)

    def reset(self) -> None:
        self._signature = None
        self._stages = []

    def reset_configuration(self) -> None:
        self.band = "raw"
        self.notch = 0
        self.reset()

    def status(self, sampling_rate: Any = None) -> Dict[str, Any]:
        return {
            "band": self.band,
            "notch": self.notch,
            "samplingRate": int(sampling_rate) if sampling_rate else None,
            "displayOnly": True,
            "rawRecordingUnchanged": True,
        }

    def _build(self, channel_count: int, rate: float) -> None:
        filters = []
        band = DISPLAY_BANDS[self.band]
        if band:
            filters.append(butter(4, band, fs=rate, btype="bandpass", output="sos"))
        if self.notch:
            b, a = iirnotch(self.notch, 30, fs=rate)
            filters.append(tf2sos(b, a))
        self._stages = [
            [sos, np.zeros((sos.shape[0], channel_count, 2), dtype=float)]
            for sos in filters
        ]
        self._signature = (channel_count, float(rate), self.band, self.notch)

    def process(self, matrix: Any, sampling_rate: Any) -> np.ndarray:
        data = np.asarray(matrix, dtype=float)
        if data.ndim != 2 or data.shape[0] == 0 or data.shape[1] == 0:
            raise ValueError("预览 EEG 必须为非空的二维通道矩阵")
        rate = float(sampling_rate)
        self.configure(self.band, self.notch, rate)
        signature = (data.shape[0], rate, self.band, self.notch)
        if signature != self._signature:
            self._build(data.shape[0], rate)
        output = data
        for stage in self._stages:
            output, stage[1] = sosfilt(stage[0], output, axis=1, zi=stage[1])
        return output
