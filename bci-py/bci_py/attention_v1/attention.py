"""Mindsoul single-channel task-engagement inference from 512 Hz raw EEG."""
from pathlib import Path
import json

import numpy as np
from scipy.signal import welch
from scipy.special import expit

SAMPLE_RATE = 512
WINDOW_SAMPLES = 4 * SAMPLE_RATE
BANDS = ((4, 8), (8, 10), (10, 13), (13, 20), (20, 30))


def features(samples):
    """Compute log-relative band powers. Return None for an unusable window."""
    window = np.asarray(samples, dtype=float)
    if window.shape != (WINDOW_SAMPLES,):
        raise ValueError(f"Expected {WINDOW_SAMPLES} consecutive scalar samples")
    if not np.isfinite(window).all() or np.ptp(window) == 0:
        return None
    # Ignore a DC offset and reject windows dominated by a sharp transient.
    centered = window - np.median(window)
    mad = np.median(np.abs(centered))
    if mad <= 0 or np.max(np.abs(centered)) > 35 * mad:
        return None
    freq, density = welch(
        centered, fs=SAMPLE_RATE, nperseg=512, noverlap=256, average="median"
    )
    powers = np.array([density[(freq >= low) & (freq < high)].sum()
                       for low, high in BANDS])
    total = powers.sum()
    if total <= 0 or not np.isfinite(total):
        return None
    return np.log(np.maximum(powers / total, 1e-8))


class AttentionModel:
    def __init__(self, path=None):
        path = Path(path) if path else Path(__file__).with_name("weights.json")
        params = json.loads(path.read_text(encoding="utf-8"))
        if params["feature_version"] != 1:
            raise ValueError("Unsupported feature version")
        self.mean = np.asarray(params["mean"])
        self.scale = np.asarray(params["scale"])
        self.coefficients = np.asarray(params["coefficients"])
        self.intercept = float(params["intercept"])

    def score(self, samples, *, contact_ok=True):
        """Score a trailing 4 s window as a relative 0–100 game input."""
        if not contact_ok:
            return {"score": None, "valid": False, "reason": "contact"}
        values = features(samples)
        if values is None:
            return {"score": None, "valid": False, "reason": "signal"}
        logit = ((values - self.mean) / self.scale) @ self.coefficients + self.intercept
        return {"score": round(float(100 * expit(logit)), 2), "valid": True,
                "reason": None}
