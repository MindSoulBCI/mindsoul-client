"""
SSVEP 二分类调用模块。

输入：预处理后的多子带 EEG、目标频率和当前在线模型状态。
输出：A/B 分类结果、分数、置信度和在线更新后的模型状态。
third_party 中的原作者代码保持不变，本模块只保留现有适配和调用逻辑。
"""

from __future__ import annotations

import importlib.util
import pickle
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Literal

import numpy as np
from scipy import signal

from .preprocessing import (
    ProcessedSSVEPData,
    TARGET_SAMPLING_RATE,
    original_filterbank_weights,
)


BinaryLabel = Literal["A", "B"]


@dataclass(frozen=True)
class BinarySSVEPResult:
    label: BinaryLabel
    frequency: float
    score_a: float
    score_b: float
    confidence: float
    updated: bool
    adaptation_trials: int


# 原作者 Python Toolbox：MATLAB-compatible canoncorr


def _load_original_algorithm_utils() -> ModuleType:
    """加载原作者算法工具模块，原文件保持不变。"""

    path = (
        Path(__file__).resolve().parent
        / "third_party"
        / "ssvep_analysis_toolbox"
        / "SSVEPAnalysisToolbox"
        / "algorithms"
        / "utils.py"
    )

    if not path.exists():
        raise FileNotFoundError(
            "Missing original SSVEP Analysis Toolbox algorithm utils: "
            f"{path}"
        )

    spec = importlib.util.spec_from_file_location(
        "_original_ssvep_algorithm_utils",
        path,
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load algorithm utils: {path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_ORIGINAL_ALG_UTILS = _load_original_algorithm_utils()
_CANONCORR = _ORIGINAL_ALG_UTILS.canoncorr


"""
Online TDCA 保持当前适配实现。
对应原作者文件：third_party/online_adaptation_framework/online_tdca.m。
"""


def _signed_square(x: np.ndarray) -> np.ndarray:
    return np.sign(x) * np.square(x)


def _corr_flat(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=np.float64).reshape(-1)
    b = np.asarray(b, dtype=np.float64).reshape(-1)

    if a.size != b.size or a.size < 2:
        return 0.0

    if np.std(a) == 0 or np.std(b) == 0:
        return 0.0

    value = float(np.corrcoef(a, b)[0, 1])
    return 0.0 if not np.isfinite(value) else value


def _cca_first(x: np.ndarray, y: np.ndarray) -> float:
    """调用原作者兼容 MATLAB 的典型相关分析，返回第一相关系数。"""

    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)

    try:
        r = np.asarray(_CANONCORR(x, y), dtype=np.float64).reshape(-1)
    except Exception:
        return 0.0

    if r.size == 0 or not np.isfinite(r[0]):
        return 0.0

    return float(r[0])


def _cca_uv(x: np.ndarray, y: np.ndarray):
    try:
        u, v, r = _CANONCORR(
            np.asarray(x, dtype=np.float64),
            np.asarray(y, dtype=np.float64),
            force_output_UV=True,
        )
    except Exception:
        return None, None, np.zeros(1, dtype=np.float64)

    return u, v, np.asarray(r, dtype=np.float64).reshape(-1)


def _matlab_round_positive(x: np.ndarray) -> np.ndarray:
    return np.floor(np.asarray(x, dtype=np.float64) + 0.5).astype(int)


def _conv_h(
    frequency: float,
    phase: float,
    fs: float,
    time_window: float,
    refresh_rate: float = 60.0,
) -> np.ndarray:
    """保持现有逻辑，对应原作者 conv_H_0725.m。"""

    erp_period = 1.05 * (1.0 / 8.0)
    sig_len = int(np.floor(time_window * fs))
    t = np.arange(sig_len, dtype=np.float64) / fs

    h0 = np.cos(2 * np.pi * frequency * t + phase) + 1.0

    frame_count = int(np.floor(refresh_rate * time_window))
    sel_idx = _matlab_round_positive(
        (fs / refresh_rate) * np.arange(frame_count)
    )
    sel_idx = np.clip(sel_idx, 0, max(0, sig_len - 1))

    h = np.empty(sig_len, dtype=np.float64)
    h_value = float(h0[0])
    cursor = 0

    for m in range(sig_len):
        if cursor < len(sel_idx) and m == int(sel_idx[cursor]):
            h_value = float(h0[m])
            if cursor < len(sel_idx) - 1:
                cursor += 1
        h[m] = h_value

    hs = signal.square(
        2 * np.pi * frequency * t + phase,
        duty=0.20,
    ) + 1.0

    count_threshold = int(np.floor(0.9 * fs / frequency))
    count = count_threshold + 1

    for m in range(sig_len):
        if hs[m] == 0:
            count = count_threshold + 1
        elif count >= count_threshold:
            hs[m] = h[m]
            count = 1
        else:
            count += 1
            hs[m] = 0.0

    hs[hs > 1.0] = 2.0

    erp_len = int(np.floor(erp_period * fs + 0.5))
    h_matrix = np.zeros(
        (erp_len, sig_len + erp_len - 1),
        dtype=np.float64,
    )

    for k in range(erp_len):
        h_matrix[k, k : k + sig_len] = hs

    return h_matrix[:, :sig_len]


def _common_h(h_matrix: np.ndarray, frequency: float) -> np.ndarray:
    """保持现有逻辑，对应原作者 common_H.m。"""

    rows, cols = h_matrix.shape
    out = np.zeros_like(h_matrix, dtype=np.float64)
    trans = 8.0 / frequency

    for i in range(rows):
        source_row = int(np.ceil(trans * (i + 1))) - 1
        source_row = min(max(source_row, 0), rows - 1)

        for j in range(i, cols):
            if i == 0 or out[i - 1, j] == 0:
                out[i, j] = h_matrix[source_row, j]

    return out


def _gen_common_h(
    frequency: float,
    phase: float,
    fs: float,
    signal_len: int,
    refresh_rate: float = 60.0,
) -> np.ndarray:
    h_matrix = _conv_h(
        frequency=frequency,
        phase=phase,
        fs=fs,
        time_window=signal_len / fs,
        refresh_rate=refresh_rate,
    )
    return _common_h(h_matrix, frequency)


def _regmat(n: int, method: str) -> np.ndarray:
    """保持现有逻辑，对应原作者 regmat.m。"""

    method_lower = method.lower()

    if method_lower == "ridge":
        matrix = np.eye(n, dtype=np.float64)
        matrix[0, 0] = 0.0
        return matrix

    if method_lower == "tikhonov":
        matrix = np.eye(n, dtype=np.float64)
        matrix -= 0.5 * (
            np.diag(np.ones(n - 1), 1)
            + np.diag(np.ones(n - 1), -1)
        )
        if n >= 2:
            matrix[1, 1] = 0.5
            matrix[-1, -1] = 0.5
            matrix[0, 0] = 1.0
            matrix[-1, -1] = 1.0
            matrix[0, 1] = 0.0
            matrix[1, 0] = 0.0
        return matrix

    if method_lower in {"ols", "none"}:
        return np.zeros((n, n), dtype=np.float64)

    raise ValueError(f"Unknown regularization method: {method}")


def _inverse_or_pinv(matrix: np.ndarray) -> np.ndarray:
    try:
        return np.linalg.inv(matrix)
    except np.linalg.LinAlgError:
        return np.linalg.pinv(matrix)


def _cal_ir(
    ssvep: np.ndarray,
    common_h: np.ndarray,
    init_w: np.ndarray | None,
    reg_method: str,
    lambda_value: float,
    fs: float,
    rng: np.random.Generator,
    iter_err_threshold: float = 1e-4,
    max_iter: int = 200,
):
    """保持现有逻辑，对应原作者 cal_ir.m。"""

    ssvep = np.asarray(ssvep, dtype=np.float64)
    common_h = np.asarray(common_h, dtype=np.float64)
    channel_num = int(ssvep.shape[0])

    if reg_method.lower() == "none":
        m_h0 = np.zeros(
            (common_h.shape[0], common_h.shape[0]),
            dtype=np.float64,
        )
        m_ssvep = np.zeros(
            (ssvep.shape[0], ssvep.shape[0]),
            dtype=np.float64,
        )
    else:
        m_h0 = (
            _regmat(common_h.shape[0], reg_method)
            * lambda_value
            * fs
        )
        m_ssvep = (
            _regmat(ssvep.shape[0], reg_method)
            * lambda_value
            * fs
        )

    if init_w is None:
        init_w = rng.standard_normal((1, channel_num))

    inv_h = _inverse_or_pinv(common_h @ common_h.T + m_h0)

    if channel_num == 1:
        impulse = ssvep @ common_h.T @ inv_h
        return impulse, np.ones((1, 1), dtype=np.float64), 0.0

    w_old = np.asarray(init_w, dtype=np.float64)
    x_old = w_old @ ssvep @ common_h.T @ inv_h
    e_old = np.linalg.norm(w_old @ ssvep - x_old @ common_h)

    w_new = w_old.copy()
    x_new = x_old.copy()
    last_error = np.inf

    inv_ssvep = _inverse_or_pinv(ssvep @ ssvep.T + m_ssvep)

    for _ in range(max_iter - 1):
        w_new = x_old @ common_h @ ssvep.T @ inv_ssvep
        x_new = w_new @ ssvep @ common_h.T @ inv_h
        e_new = np.linalg.norm(w_new @ ssvep - x_new @ common_h)
        last_error = abs(e_old - e_new)

        w_std = float(np.std(w_new))
        x_std = float(np.std(x_new))

        w_old = w_new / w_std if w_std > 0 else w_new
        x_old = x_new / x_std if x_std > 0 else x_new
        e_old = e_new

        if last_error <= iter_err_threshold:
            break

    return x_new, w_new, float(last_error)


def _solve_lsframe(
    f_matrix: np.ndarray,
    k_cov: np.ndarray,
) -> np.ndarray:
    """保持现有逻辑，对应原作者 solve_lsframe.m，返回最终空间滤波矩阵。"""

    k_sym = (k_cov + k_cov.T) * 0.5
    eigenvalues, eigenvectors = np.linalg.eigh(k_sym)
    order = np.argsort(eigenvalues)[::-1]
    eigenvalues = np.real(eigenvalues[order])
    eigenvectors = np.real(eigenvectors[:, order])

    eps = np.finfo(np.float64).eps
    eigenvalues = np.maximum(eigenvalues, eps)

    r_matrix = (
        eigenvectors
        @ np.diag(1.0 / np.sqrt(eigenvalues))
        @ eigenvectors.T
    )

    initial = r_matrix.T @ f_matrix @ r_matrix
    _, m_vectors = np.linalg.eig(initial)
    # 按原 MATLAB 实现的特征值顺序显式排序。
    eig_values_m, eig_vectors_m = np.linalg.eig(initial)
    order_m = np.argsort(np.real(eig_values_m))[::-1]
    m_old = np.real(eig_vectors_m[:, order_m])

    f_inv = _inverse_or_pinv(f_matrix)
    w_final = r_matrix @ m_old

    for _ in range(100):
        w = f_inv @ f_matrix @ r_matrix @ m_old
        p_matrix = r_matrix.T @ f_matrix @ w
        u, _, vt = np.linalg.svd(p_matrix, full_matrices=False)
        m_new = u @ vt

        diff = float(np.mean(np.square(m_new - m_old)))
        w_final = w
        m_old = m_new

        if diff < 1e-10:
            break

    return np.real(w_final)


class _OnlineTDCA:
    """
    作用：保持当前 Online TDCA 的现有实现逻辑。
    输入：时间在前、通道在后的 EEG，即 [时间, 通道]。
    输出：用于当前二分类流程的 Online TDCA 模型状态和分数。
    """

    def __init__(
        self,
        frequencies: tuple[float, float],
        phases: tuple[float, float],
        harmonic_num: int,
        fs: float,
        channel_num: int,
        signal_len: int,
        d: int,
        nt: int,
        n_component: int,
        refresh_rate: float,
        rng: np.random.Generator,
    ) -> None:
        self.frequencies = np.asarray(frequencies, dtype=np.float64)
        self.phases = np.asarray(phases, dtype=np.float64)
        self.harmonic_num = int(harmonic_num)
        self.fs = float(fs)
        self.original_channel_num = int(channel_num)
        self.signal_len_original = int(signal_len)
        self.d = int(d)
        self.nt = int(nt)
        self.n_component = int(n_component)
        self.refresh_rate = float(refresh_rate)
        self.rng = rng

        t = np.arange(signal_len, dtype=np.float64) / self.fs
        ref = []

        for frequency, phase in zip(self.frequencies, self.phases):
            rows = []
            for harmonic in range(1, self.harmonic_num + 1):
                rows.append(
                    np.sin(
                        2 * np.pi * harmonic * frequency * t
                        + harmonic * phase
                    )
                )
                rows.append(
                    np.cos(
                        2 * np.pi * harmonic * frequency * t
                        + harmonic * phase
                    )
                )
            ref.append(np.asarray(rows, dtype=np.float64).T)

        self.ref_sig = ref
        self.stimulus_num = 2

        self.common_h: list[np.ndarray] = []
        self.common_h_ext: list[np.ndarray] = []
        self.remove_points: list[int] = []

        for frequency, phase in zip(self.frequencies, self.phases):
            remove_points = int(np.floor(self.fs / frequency))
            self.remove_points.append(remove_points)
            self.common_h.append(
                _gen_common_h(
                    frequency,
                    phase,
                    self.fs,
                    signal_len,
                    refresh_rate=self.refresh_rate,
                )
            )
            self.common_h_ext.append(
                _gen_common_h(
                    frequency,
                    phase,
                    self.fs,
                    signal_len + remove_points,
                    refresh_rate=self.refresh_rate,
                )
            )

        self.gen_omega_x = np.zeros(
            (2, signal_len, channel_num),
            dtype=np.float64,
        )
        self.ori_omega_x = np.zeros_like(self.gen_omega_x)

        extended_channel_num = channel_num * (d + 1)
        extended_signal_len = signal_len * 2

        self.extended_channel_num = int(extended_channel_num)
        self.omega_x = np.zeros(
            (2, extended_signal_len, extended_channel_num),
            dtype=np.float64,
        )
        self.omega_all = np.zeros(
            (extended_signal_len, extended_channel_num),
            dtype=np.float64,
        )
        self.f_matrix = np.zeros(
            (extended_channel_num, extended_channel_num),
            dtype=np.float64,
        )
        self.k_cov = np.zeros_like(self.f_matrix)

        # Block products are evaluated directly; no dense 6N x 6N matrix.
        self.w_tdca: np.ndarray | None = None
        self.w_tlcca: np.ndarray | None = None
        self.ir_diffch: np.ndarray | None = None
        self.ir_filtered: np.ndarray | None = None
        self.gen_template: np.ndarray | None = None

    def _delay_x(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        delayed = [x]

        for delay in range(1, self.d + 1):
            shifted = np.vstack(
                [
                    x[delay:, :],
                    np.zeros((delay, x.shape[1]), dtype=np.float64),
                ]
            )
            delayed.append(shifted)

        return np.concatenate(delayed, axis=1)

    def _extend_x(self, x_delay: np.ndarray, class_index: int) -> np.ndarray:
        ref = self.ref_sig[class_index]
        projected = (
            ref @ (ref.T @ x_delay)
            / (x_delay.shape[0] / 2.0)
        )
        return np.vstack([x_delay, projected])

    def update_parameters(self, x_new: np.ndarray, class_index: int) -> None:
        class_index = int(class_index)
        self.ori_omega_x[class_index] += x_new

        x_delay = self._delay_x(x_new)
        x_ext = self._extend_x(x_delay, class_index)

        omega_before = self.omega_x[class_index].copy()
        a, b, c = self.omega_all, omega_before, x_ext
        s = float(self.stimulus_num)
        ac, bc = a.T @ c, b.T @ c
        self.f_matrix += -s * (ac + ac.T) + s**2 * (bc + bc.T) + (s - 1) * s * (c.T @ c)

        self.omega_x[class_index] = omega_before + x_ext

        residual = (
            self.nt * x_ext
            - self.omega_x[class_index]
        )
        self.k_cov += residual.T @ residual
        self.omega_all += x_ext

        if np.allclose(self.k_cov, 0.0):
            self.w_tdca = None
        else:
            self.w_tdca = _solve_lsframe(
                self.f_matrix,
                self.k_cov,
            )

    def update_ir(
        self,
        reg_method: str = "none",
        lambda_value: float = 0.2,
    ) -> None:
        ssvep_parts = []
        h_parts = []

        for class_index in range(2):
            x = self.ori_omega_x[class_index]
            if np.allclose(x, 0.0):
                continue
            ssvep_parts.append(x.T)
            h_parts.append(self.common_h[class_index])

        if not ssvep_parts:
            return

        combined_ssvep = np.concatenate(ssvep_parts, axis=1)
        combined_h = np.concatenate(h_parts, axis=1)

        self.ir_filtered, w, _ = _cal_ir(
            combined_ssvep,
            combined_h,
            None,
            reg_method,
            lambda_value,
            self.fs,
            self.rng,
        )
        self.w_tlcca = w.T

        channel_ir = []
        for channel_index in range(self.original_channel_num):
            impulse, _, _ = _cal_ir(
                combined_ssvep[channel_index : channel_index + 1, :],
                combined_h,
                None,
                reg_method,
                lambda_value,
                self.fs,
                self.rng,
            )
            channel_ir.append(impulse.reshape(-1))

        self.ir_diffch = np.asarray(channel_ir, dtype=np.float64)

    def update_gen_ssvep(self) -> None:
        if self.ir_diffch is None or self.ir_filtered is None:
            return

        generated = []
        generated_template = []

        for class_index in range(2):
            remove = self.remove_points[class_index]
            common_ext = self.common_h_ext[class_index]

            x_channels = self.ir_diffch @ common_ext
            x_channels = x_channels[:, remove:].T
            generated.append(x_channels)

            template = self.ir_filtered @ common_ext
            generated_template.append(template.reshape(-1)[remove:])

        self.gen_omega_x = np.asarray(generated, dtype=np.float64)
        self.gen_template = np.asarray(generated_template, dtype=np.float64)

    def evaluate(self, x: np.ndarray) -> tuple[np.ndarray, ...]:
        x = np.asarray(x, dtype=np.float64)

        r1 = np.zeros(2, dtype=np.float64)
        r2 = np.zeros(2, dtype=np.float64)
        r3 = np.zeros(2, dtype=np.float64)
        r4 = np.zeros(2, dtype=np.float64)
        r5 = np.zeros(2, dtype=np.float64)
        r6 = np.zeros(2, dtype=np.float64)

        x_delay = self._delay_x(x)

        for class_index in range(2):
            r1[class_index] = _cca_first(
                x,
                self.ref_sig[class_index],
            )

        if self.w_tdca is not None:
            component_count = min(
                self.n_component,
                self.w_tdca.shape[1],
            )
            w = self.w_tdca[:, :component_count]

            for class_index in range(2):
                x_i = self._extend_x(x_delay, class_index)
                generated_delay = self._delay_x(
                    self.gen_omega_x[class_index]
                )
                template_i = (
                    self.omega_x[class_index]
                    + self._extend_x(generated_delay, class_index)
                )

                r3[class_index] = _corr_flat(
                    x_i @ w,
                    template_i @ w,
                )

                b = template_i
                v_total = []
                for component in range(component_count):
                    a = x_i @ w[:, component : component + 1]
                    u_a, v_b, r = _cca_uv(a, b)
                    if (
                        u_a is not None
                        and v_b is not None
                        and r.size > 0
                    ):
                        scale = float(u_a.reshape(-1)[0])
                        if abs(scale) > 1e-12:
                            v_total.append(v_b / scale)

                if v_total:
                    v_matrix = np.concatenate(v_total, axis=1)
                    r2[class_index] = _cca_first(
                        x_i @ w,
                        b @ v_matrix,
                    )

                ref = self.ref_sig[class_index]
                v_total = []
                for component in range(component_count):
                    a = x_delay @ w[:, component : component + 1]
                    u_a, v_b, r = _cca_uv(a, ref)
                    if (
                        u_a is not None
                        and v_b is not None
                        and r.size > 0
                    ):
                        scale = float(u_a.reshape(-1)[0])
                        if abs(scale) > 1e-12:
                            v_total.append(v_b / scale)

                if v_total:
                    v_matrix = np.concatenate(v_total, axis=1)
                    r4[class_index] = _cca_first(
                        x_delay @ w,
                        ref @ v_matrix,
                    )

        if self.w_tlcca is not None and self.gen_template is not None:
            projected = x @ self.w_tlcca[:, :1]

            for class_index in range(2):
                r5[class_index] = _corr_flat(
                    projected,
                    self.gen_template[class_index],
                )
                r6[class_index] = _cca_first(
                    projected,
                    self.ref_sig[class_index],
                )

        return r1, r2, r3, r4, r5, r6


# 我们的二分类调用层


class BinarySSVEPClassifier:
    """
    二分类 Online TDCA。

    A/B 只是两个类别名；频率可配置。
    默认 A=12 Hz, B=15 Hz。

    初始没有个人数据时，r1 等价于 CCA 冷启动；
    每次 update 后，Online TDCA/CIR 按原论文逻辑成长。
    """

    def __init__(
        self,
        frequency_a: float = 12.0,
        frequency_b: float = 15.0,
        phase_a: float = 0.0,
        phase_b: float = 0.0,
        harmonic_num: int = 5,
        n_delay: int = 5,
        nt: int = 5,
        n_component: int = 8,
        refresh_rate: float = 60.0,
        random_state: int = 42,
    ) -> None:
        if frequency_a <= 0 or frequency_b <= 0:
            raise ValueError("SSVEP frequencies must be > 0")
        if np.isclose(frequency_a, frequency_b):
            raise ValueError("A and B frequencies must be different")

        self.frequencies = (
            float(frequency_a),
            float(frequency_b),
        )
        self.phases = (
            float(phase_a),
            float(phase_b),
        )
        self.harmonic_num = int(harmonic_num)
        self.n_delay = int(n_delay)
        self.nt = int(nt)
        self.n_component = int(n_component)
        self.refresh_rate = float(refresh_rate)
        self.random_state = int(random_state)

        self._models: list[_OnlineTDCA] | None = None
        self._electrode_names: tuple[str, ...] | None = None
        self._signal_len: int | None = None
        self._subband_count: int | None = None
        self._adaptation_trials = 0
        self._class_counts = [0, 0]

    @staticmethod
    def _label_to_index(label: str | int) -> int:
        if isinstance(label, int):
            if label in (0, 1):
                return label
            raise ValueError("Integer label must be 0(A) or 1(B)")

        text = str(label).strip().upper()
        if text == "A":
            return 0
        if text == "B":
            return 1
        raise ValueError("Label must be 'A' or 'B'")

    def _ensure_models(self, trial: ProcessedSSVEPData) -> None:
        if not np.isclose(
            trial.sampling_rate,
            TARGET_SAMPLING_RATE,
        ):
            raise ValueError(
                "BinarySSVEPClassifier expects 250 Hz processed data"
            )

        if trial.data.ndim != 3:
            raise ValueError(
                "Processed data must have shape "
                "[filterbank, channels, samples]"
            )

        signature = tuple(trial.electrode_names)

        if self._models is not None:
            if signature != self._electrode_names:
                raise RuntimeError(
                    "Electrode set/order changed. "
                    "Online TDCA personal model cannot reuse a different "
                    "channel layout. Create/load the matching classifier."
                )
            if trial.sample_count != self._signal_len:
                raise RuntimeError(
                    "Signal window length changed. "
                    "This Online TDCA model is bound to one window length."
                )
            if trial.subband_count != self._subband_count:
                raise RuntimeError("Filter-bank count changed")
            return

        if trial.channel_count < 1:
            raise ValueError("At least one SSVEP channel is required")

        rng_master = np.random.default_rng(self.random_state)
        models = []

        for _ in range(trial.subband_count):
            child_seed = int(
                rng_master.integers(0, np.iinfo(np.int32).max)
            )
            models.append(
                _OnlineTDCA(
                    frequencies=self.frequencies,
                    phases=self.phases,
                    harmonic_num=self.harmonic_num,
                    fs=trial.sampling_rate,
                    channel_num=trial.channel_count,
                    signal_len=trial.sample_count,
                    d=self.n_delay,
                    nt=self.nt,
                    n_component=self.n_component,
                    refresh_rate=self.refresh_rate,
                    rng=np.random.default_rng(child_seed),
                )
            )

        self._models = models
        self._electrode_names = signature
        self._signal_len = trial.sample_count
        self._subband_count = trial.subband_count

    def _score(self, trial: ProcessedSSVEPData, method="adaptive") -> np.ndarray:
        self._ensure_models(trial)
        assert self._models is not None

        weights = original_filterbank_weights(
            trial.subband_count
        )
        subband_scores = np.zeros(
            (trial.subband_count, 2),
            dtype=np.float64,
        )

        for subband_index, model in enumerate(self._models):
            # 按原 MATLAB 输入顺序将“通道×时间”转为“时间×通道”。
            x = trial.data[subband_index].T
            if method=='fbcca':
                r1=np.array([_cca_first(x,ref) for ref in model.ref_sig])
                subband_scores[subband_index]=_signed_square(r1)
                continue
            r1, _, r3, r4, r5, r6 = model.evaluate(x)

            """
            使用原测试代码中的 r_7 融合方式，
            对 r1、r3、r4、r5、r6 做带符号平方融合。
            """
            if min(self._class_counts) < 2:
                subband_scores[subband_index] = _signed_square(r1)
                continue
            subband_scores[subband_index] = (
                _signed_square(r1)
                + _signed_square(r3)
                + _signed_square(r4)
                + _signed_square(r5)
                + _signed_square(r6)
            )

        return weights @ subband_scores

    def predict(
        self,
        trial: ProcessedSSVEPData,
        method: str = "adaptive",
    ) -> BinarySSVEPResult:
        """只分类，不更新个人模型。"""
        if method not in ("adaptive","fbcca"):raise ValueError("Unknown decoder")

        scores = np.asarray(self._score(trial,method), dtype=np.float64)
        predicted = int(np.argmax(scores))

        denominator = (
            abs(float(scores[0]))
            + abs(float(scores[1]))
            + 1e-12
        )
        confidence = abs(
            float(scores[0] - scores[1])
        ) / denominator

        return BinarySSVEPResult(
            label="A" if predicted == 0 else "B",
            frequency=self.frequencies[predicted],
            score_a=float(scores[0]),
            score_b=float(scores[1]),
            confidence=float(confidence),
            updated=False,
            adaptation_trials=self._adaptation_trials,
        )

    def update(
        self,
        trial: ProcessedSSVEPData,
        label: str | int,
    ) -> None:
        """
        用明确标签更新个人模型。

        label='A'/'B'；如果调用方没有真实标签，
        可以把 predict() 的结果作为 pseudo-label 传入，
        即与原论文 online adaptation 一致。
        """

        self._ensure_models(trial)
        assert self._models is not None

        class_index = self._label_to_index(label)

        for subband_index, model in enumerate(self._models):
            x = trial.data[subband_index].T
            model.update_parameters(x, class_index)
            model.update_ir(
                reg_method="none",
                lambda_value=0.2,
            )
            model.update_gen_ssvep()

        self._adaptation_trials += 1
        self._class_counts[class_index] += 1

    def predict_and_update(
        self,
        trial: ProcessedSSVEPData,
        true_label: str | int | None = None,
    ) -> BinarySSVEPResult:
        """
        在线使用入口。

        true_label 给出时：用真实标签更新。
        true_label=None 时：按原论文使用预测 pseudo-label 更新。
        """

        result = self.predict(trial)
        update_label = result.label if true_label is None else true_label
        self.update(trial, update_label)

        return BinarySSVEPResult(
            label=result.label,
            frequency=result.frequency,
            score_a=result.score_a,
            score_b=result.score_b,
            confidence=result.confidence,
            updated=True,
            adaptation_trials=self._adaptation_trials,
        )

    def save(self, path: str | Path) -> None:
        """保存当前用户已经成长的 Online TDCA 状态。"""

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as file:
            pickle.dump(self, file)

    @classmethod
    def load(cls, path: str | Path) -> "BinarySSVEPClassifier":
        """恢复同一电极集合/窗口长度的个人模型。"""

        with Path(path).open("rb") as file:
            model = pickle.load(file)

        if not isinstance(model, cls):
            raise TypeError("Saved file is not BinarySSVEPClassifier")

        return model