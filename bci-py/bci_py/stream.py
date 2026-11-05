import math
import random
import time
from typing import Any, Callable, Dict

from bci_py.protocol import envelope

EEG_CHANNEL_LABELS = (
    "FP2", "AFZ", "F4", "F8", "FCZ", "FC4", "FT8", "CZ",
    "T7", "C3", "FT7", "FC3", "F7", "F3", "FZ", "FP1",
    "O2", "A2", "P8", "P4", "TP8", "CP4", "T8", "C4",
    "CP3", "TP7", "PZ", "P3", "P7", "A1", "OZ", "O1",
)

SAMPLING_RATE = 2000
CHANNEL_COUNT = 32
SAMPLE_COUNT = 1000


def next_eeg_chunk(index: int, random_fn: Callable[[], float] = random.random) -> Dict[str, Any]:
    data = []
    received_at = int(index * 500)
    for channel_index in range(CHANNEL_COUNT):
        channel_values = []
        # Use channel_index to vary frequency and amplitude
        freq_factor = 0.02 + (channel_index % 8) * 0.005
        amp_factor = 10 + (channel_index % 4) * 5
        harmonic_freq = 0.35 + (channel_index % 3) * 0.1
        
        for sample_index in range(SAMPLE_COUNT):
            phase = index * 0.6 + channel_index * 0.18 + sample_index * freq_factor
            baseline = channel_index * 0.35
            oscillation = math.sin(phase) * amp_factor
            harmonic = math.cos(phase * harmonic_freq) * (amp_factor * 0.3)
            jitter = (random_fn() - 0.5) * 2.0
            channel_values.append(round(baseline + oscillation + harmonic + jitter, 3))
        data.append(channel_values)

    return envelope(
        f"py-stream-{index}",
        None,
        "request",
        "/bci/eeg/push",
        {
            "seq": index,
            "receivedAt": received_at,
            "samplingRate": SAMPLING_RATE,
            "channelCount": CHANNEL_COUNT,
            "sampleCount": SAMPLE_COUNT,
            "shape": [CHANNEL_COUNT, SAMPLE_COUNT],
            "data": data,
            "channelLabels": list(EEG_CHANNEL_LABELS),
        },
    )


def eeg_chunk_from_matrix(
    index: int,
    matrix: Any,
    *,
    sampling_rate: int = SAMPLING_RATE,
    channel_labels: Any = EEG_CHANNEL_LABELS,
    max_preview_samples: Any = None,
) -> Dict[str, Any]:
    source_rate = int(sampling_rate)
    source_count = int(matrix.shape[1])
    if max_preview_samples and source_count > max_preview_samples:
        # Display-only box averaging BEFORE JSON/IPC. BDF and algorithms use the
        # original matrix in the acquisition thread, never this preview.
        import numpy as np
        count = int(max_preview_samples)
        edges = np.linspace(0, source_count, count + 1, dtype=int)
        matrix = np.stack([matrix[:, a:b].mean(axis=1) for a, b in zip(edges[:-1], edges[1:])], axis=1)
        sampling_rate = max(1, round(source_rate * count / source_count))
    rows = matrix.tolist()
    channel_count = int(matrix.shape[0]) if len(matrix.shape) > 0 else 0
    sample_count = int(matrix.shape[1]) if len(matrix.shape) > 1 else 0

    return envelope(
        f"py-stream-{index}",
        None,
        "request",
        "/bci/eeg/push",
        {
            "seq": index,
            "receivedAt": int(time.time() * 1000),
            "samplingRate": int(sampling_rate),
            "sourceSamplingRate": source_rate,
            "sourceSampleCount": source_count,
            "sourceEndSample": (index + 1) * source_count,
            "displayOnly": bool(max_preview_samples),
            "channelCount": channel_count,
            "sampleCount": sample_count,
            "shape": [channel_count, sample_count],
            "data": rows,
            "channelLabels": list(channel_labels)[:channel_count],
        },
    )


def eeg_display_frame(index, matrix, *, sampling_rate, channel_labels, source_end_sample, data_source, band='raw', notch=0):
    """Lossless SDK-value display transport, independent of the averaged XR preview."""
    import base64
    import numpy as np
    x = np.asarray(matrix, dtype='<f8', order='C')
    if x.ndim != 2 or not x.size or not np.isfinite(x).all():
        raise ValueError('显示流包含空数据或无效数值')
    payload = dict(seq=int(index), receivedAt=int(time.time()*1000), samplingRate=int(sampling_rate),
        sourceSamplingRate=int(sampling_rate), sourceSampleCount=int(x.shape[1]), sourceEndSample=int(source_end_sample),
        channelCount=int(x.shape[0]), sampleCount=int(x.shape[1]), shape=list(x.shape), channelLabels=list(channel_labels),
        dataSource=data_source, encoding='float64-le-base64', dataB64=base64.b64encode(x.tobytes(order='C')).decode('ascii'),
        displayOnly=True, displayReduction='none', displayFilterApplied=band, displayNotchApplied=int(notch), rawRecordingUnchanged=True)
    return envelope(f'py-display-{index}', None, 'announce', '/bci/eeg/raw', payload)
