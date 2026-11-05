"""BDF recording interfaces and implementations."""

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pyedflib

logger = logging.getLogger(__name__)

# 32 channels used in the EEG system
EEG_CHANNEL_LABELS = [
    "FP2",
    "AFZ",
    "F4",
    "F8",
    "FCZ",
    "FC4",
    "FT8",
    "CZ",
    "T7",
    "C3",
    "FT7",
    "FC3",
    "F7",
    "F3",
    "FZ",
    "FP1",
    "O2",
    "A2",
    "P8",
    "P4",
    "TP8",
    "CP4",
    "T8",
    "C4",
    "CP3",
    "TP7",
    "PZ",
    "P3",
    "P7",
    "A1",
    "OZ",
    "O1",
]

SAMPLE_RATE = 2000  # Hz
SAMPLES_PER_CHUNK = 1000  # samples per 0.5 second chunk
FLUSH_INTERVAL = 10  # seconds


class BdfWriter:
    """Write EEG data and markers to a BDF file."""

    def __init__(self, filename: str):
        self.filename = filename
        self.bdf: Optional[pyedflib.EdfWriter] = None
        self._start_time = datetime.now()

    def open(
        self,
        channel_names: List[str] = EEG_CHANNEL_LABELS,
        sample_rate: int = SAMPLE_RATE,
        samples_per_chunk: Optional[int] = None,
    ):
        """Open the BDF file and configure channels."""
        n_channels = len(channel_names)
        self.bdf = pyedflib.EdfWriter(
            self.filename, n_channels, file_type=pyedflib.FILETYPE_BDFPLUS
        )
        self.bdf.start_time = self._start_time

        signal_headers = []
        for name in channel_names:
            signal_headers.append(
                {
                    "label": name,
                    "sample_frequency": sample_rate,
                    "physical_min": -838860,
                    "physical_max": 838860,
                    "digital_min": -8388600,
                    "digital_max": 8388600,
                    "dimension": "uV",
                    "transducer": "",
                    "prefilter": "",
                }
            )
        self.bdf.setSignalHeaders(signal_headers)

        # 设置 data record duration 为每个 chunk 的时长（0.5 秒），
        # 使其与 SAMPLES_PER_CHUNK (1000 samples @ 2000Hz) 匹配。
        # 否则 pyedflib 默认 record_duration=1秒(2000 samples)，
        # 每次只写 1000 samples 时，不足部分会被填 0，导致"隔一份丢一份"。
        record_duration = (samples_per_chunk or max(1, sample_rate // 2)) / sample_rate
        self.bdf.setDatarecordDuration(record_duration)

    def write_data(self, data: np.ndarray):
        """Write EEG data chunks. Shape: (n_channels, n_samples)"""
        if self.bdf is not None:
            self.bdf.writeSamples(data)

    def write_marker(self, onset_seconds: float, description: str, duration_seconds: float = 1):
        """Write a marker event."""
        if self.bdf is not None:
            self.bdf.writeAnnotation(onset_seconds, duration_seconds, description)

    def close(self):
        """Close the BDF file."""
        if self.bdf is not None:
            self.bdf.close()
            self.bdf = None


class BdfRecorder:
    """Manage BDF recording with direct writing (per demo style)."""

    def __init__(
        self,
        base_dir: str = None,
        file_stem: Optional[str] = None,
        *,
        channel_names: Optional[List[str]] = None,
        sample_rate: int = SAMPLE_RATE,
        samples_per_chunk: Optional[int] = None,
    ):
        if base_dir is None:
            base_dir = os.path.join(Path.home(), "Downloads", "BCI", "recordings")
        self.base_dir = base_dir
        self.file_stem = file_stem
        self.channel_names = list(channel_names or EEG_CHANNEL_LABELS)
        self.sample_rate = int(sample_rate)
        self.samples_per_chunk = int(samples_per_chunk or max(1, self.sample_rate // 2))
        self.sample_clock_markers = False
        self._written_samples = 0
        self._writer: Optional[BdfWriter] = None
        self._is_recording = False
        self._write_lock = threading.Lock()
        self._file_path: Optional[str] = None
        self._marker_path: Optional[str] = None
        self._marker_file: Optional[Any] = None  # open file handle for JSONL

    def is_recording(self) -> bool:
        return self._is_recording

    def start(self) -> Tuple[str, float]:
        """Start recording. Returns (file_path, start_timestamp_ms)."""
        if self._is_recording:
            raise RuntimeError("already recording")

        os.makedirs(self.base_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S-%f")
        prefix = self.file_stem or "recording"
        filename = f"{prefix}-{timestamp}.bdf"
        self._file_path = os.path.join(self.base_dir, filename)
        # marker.jsonl 与 bdf 同名，同目录
        self._marker_path = os.path.splitext(self._file_path)[0] + ".jsonl"
        logger.info(f"BdfRecorder.start: file_path={self._file_path}")

        try:
            self._writer = BdfWriter(self._file_path)
            self._writer.open(
                self.channel_names,
                sample_rate=self.sample_rate,
                samples_per_chunk=self.samples_per_chunk,
            )
        except Exception as e:
            self._writer = None
            raise RuntimeError(f"Failed to open BDF file: {e}") from e

        # 打开 JSONL 文件用于追加
        self._marker_file = open(self._marker_path, "w", encoding="utf-8")

        self._is_recording = True
        self._written_samples = 0
        self._start_timestamp_ms = int(time.time() * 1000)
        logger.info(
            f"BdfRecorder.start: _is_recording={self._is_recording}, _file_path={self._file_path}"
        )

        return self._file_path, self._start_timestamp_ms

    def stop(self) -> Tuple[str, Optional[str]]:
        """Stop recording and return (bdf_path, marker_jsonl_path)."""
        if not self._is_recording:
            raise RuntimeError("not recording")
        with self._write_lock:
            self._is_recording = False

            if self._writer:
                self._writer.close()
                self._writer = None

            marker_path: Optional[str] = None
            if self._marker_file is not None:
                self._marker_file.close()
                self._marker_file = None
                marker_path = self._marker_path
                logger.info(f"BdfRecorder.stop: markers written to {marker_path}")

            bdf_path = self._file_path or ""
            self._file_path = None
            self._marker_path = None
            return bdf_path, marker_path

    def add_eeg(self, data: np.ndarray):
        """Write EEG data chunk directly. Shape: (n_channels, n_samples)"""
        if not self._is_recording:
            return
        with self._write_lock:
            if self._writer:
                self._writer.write_data(data)
                self._written_samples += data.shape[1]

    def add_marker(self, marker_at_ms: int, description: str, payload: Optional[Dict[str, Any]] = None):
        """Write a marker event to BDF annotation and marker.jsonl sidecar."""
        if not self._is_recording:
            return
        with self._write_lock:
            if self._writer:
                onset_seconds = (self._written_samples / self.sample_rate if self.sample_clock_markers
                                 else (marker_at_ms - self._start_timestamp_ms) / 1000.0)
                sample_aligned = bool(payload and payload.get('recordingSessionId') == getattr(self, 'session_id', None) and isinstance(payload.get('recordingSample'), int))
                if sample_aligned:
                    onset_seconds = max(0, payload['recordingSample']) / self.sample_rate
                if payload and payload.get('recordingSessionId'):
                    self._writer.write_marker(onset_seconds, description, duration_seconds=0)
                else:
                    self._writer.write_marker(onset_seconds, description)
                # 立即追加到 JSONL 文件（精简字段，匹配 app.py CharEvent）
                if self._marker_file is not None and payload is not None:
                    phase = payload.get("phase", "")
                    kind = ""
                    if phase == "start":
                        kind = "start"
                    elif phase == "end":
                        kind = "end"
                    if kind:
                        marker_line = {
                            "dt": datetime.fromtimestamp(marker_at_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S.") + f"{marker_at_ms % 1000:03d}",
                            "kind": kind,
                            "char": payload.get("char", ""),
                            "idx": payload.get("index", 0),
                            "dur_ms": payload.get("durationMs"),
                        }
                        if self.sample_clock_markers:
                            marker_line.update(onset_seconds=onset_seconds, timing_basis="replay_sample_clock", wall_time_ms=marker_at_ms)
                        self._marker_file.write(json.dumps(marker_line, ensure_ascii=False) + "\n")
                        self._marker_file.flush()
                    else:
                        marker_line = {
                            "kind": "manual", "onset_seconds": onset_seconds,
                            "wall_time_ms": marker_at_ms, "sample": round(onset_seconds*self.sample_rate), "label": payload.get("markerLabel", description),
                            "timing_basis": "software_received_sample_clock" if sample_aligned else "replay_sample_clock" if self.sample_clock_markers else "software_wall_clock", "payload": payload,
                        }
                        self._marker_file.write(json.dumps(marker_line, ensure_ascii=False) + "\n")
                        self._marker_file.flush()


@dataclass
class RecorderHandle:
    recording_id: str
    kind: str
    recorder: BdfRecorder
    started_at: int
    file_path: str
    session_id: Optional[str] = None
    paradigm: Optional[str] = None
    training_name: Optional[str] = None


class RecordingManager:
    """Manage concurrent manual/training BDF recordings over one EEG stream."""

    def __init__(
        self,
        base_dir: str = None,
        *,
        channel_names: Optional[List[str]] = None,
        sample_rate: int = SAMPLE_RATE,
        samples_per_chunk: Optional[int] = None,
    ):
        if base_dir is None:
            base_dir = os.path.join(Path.home(), "Downloads", "BCI", "recordings")
        self.base_dir = base_dir
        self.channel_names = list(channel_names or EEG_CHANNEL_LABELS)
        self.sample_rate = int(sample_rate)
        self.samples_per_chunk = int(samples_per_chunk or max(1, self.sample_rate // 2))
        self.sample_clock_markers = False
        self._lock = threading.Lock()
        self._manual: Optional[RecorderHandle] = None
        self._training_recorders: Dict[str, RecorderHandle] = {}
        self._stopped_training_artifacts: Dict[str, Dict[str, object]] = {}

    def configure_signal(
        self,
        channel_names: List[str],
        sample_rate: int,
        samples_per_chunk: Optional[int] = None,
    ) -> None:
        """Set BDF signal metadata while no recording is active."""
        with self._lock:
            if self.is_manual_recording() or self._training_recorders:
                raise RuntimeError("录制期间不能修改设备通道或采样率")
            if not channel_names:
                raise ValueError("channel_names cannot be empty")
            self.channel_names = list(channel_names)
            self.sample_rate = int(sample_rate)
            self.samples_per_chunk = int(samples_per_chunk or max(1, self.sample_rate // 2))

    @property
    def manual_started_at_ms(self) -> Optional[int]:
        if self._manual is None:
            return None
        return self._manual.started_at

    def is_manual_recording(self) -> bool:
        return self._manual is not None and self._manual.recorder.is_recording()

    def is_training_recording(self, session_id: str) -> bool:
        handle = self._training_recorders.get(session_id)
        return handle is not None and handle.recorder.is_recording()

    def start_manual(self) -> Dict[str, object]:
        with self._lock:
            if self.is_manual_recording():
                raise RuntimeError("manual recording already active")
            handle = self._create_handle(kind='manual')
            self._manual = handle
            return self._start_payload(handle)

    def stop_manual(self) -> Dict[str, object]:
        with self._lock:
            if self._manual is None:
                raise RuntimeError("manual recording not active")
            handle = self._manual
            self._manual = None
        return self._stop_handle(handle)

    def start_training(
        self,
        session_id: str,
        paradigm: str,
        training_name: Optional[str] = None,
    ) -> Dict[str, object]:
        with self._lock:
            if session_id in self._training_recorders:
                raise RuntimeError(f"training recording already active: {session_id}")
            handle = self._create_handle(
                kind='training',
                session_id=session_id,
                paradigm=paradigm,
                training_name=training_name,
            )
            self._stopped_training_artifacts.pop(session_id, None)
            self._training_recorders[session_id] = handle
            return self._start_payload(handle)

    def stop_training(self, session_id: str) -> Dict[str, object]:
        with self._lock:
            handle = self._training_recorders.pop(session_id, None)
            cached = self._stopped_training_artifacts.get(session_id)
        if handle is None:
            if cached is not None:
                return dict(cached)
            raise RuntimeError(f"training recording not active: {session_id}")
        artifact = self._stop_handle(handle)
        with self._lock:
            self._stopped_training_artifacts[session_id] = dict(artifact)
        return artifact

    def status(self) -> Dict[str, object]:
        with self._lock:
            active_training = list(self._training_recorders.keys())
            return {
                'recording': self.is_manual_recording() or bool(active_training),
                'manualRecording': self.is_manual_recording(),
                'manualStartedAt': self.manual_started_at_ms,
                'manualFilePath': self._manual.file_path if self._manual else None,
                'activeTrainingSessions': active_training,
            }

    def write_eeg(self, data: np.ndarray):
        for handle in self._active_handles():
            handle.recorder.add_eeg(data)

    def write_marker(self, marker_at_ms: int, description: str, payload: Optional[Dict[str, Any]] = None):
        for handle in self._active_handles():
            handle.recorder.add_marker(marker_at_ms, description, payload)

    def _active_handles(self) -> List[RecorderHandle]:
        with self._lock:
            handles = list(self._training_recorders.values())
            if self._manual is not None:
                handles.append(self._manual)
            return handles

    def _create_handle(
        self,
        *,
        kind: str,
        session_id: Optional[str] = None,
        paradigm: Optional[str] = None,
        training_name: Optional[str] = None,
    ) -> RecorderHandle:
        file_stem = kind if session_id is None else f"{kind}-{paradigm or 'unknown'}-{session_id}"
        recorder = BdfRecorder(
            base_dir=self.base_dir,
            file_stem=file_stem,
            channel_names=self.channel_names,
            sample_rate=self.sample_rate,
            samples_per_chunk=self.samples_per_chunk,
        )
        recorder.session_id = session_id
        recorder.sample_clock_markers = self.sample_clock_markers
        file_path, started_at = recorder.start()
        return RecorderHandle(
            recording_id=self._build_recording_id(kind, session_id),
            kind=kind,
            recorder=recorder,
            started_at=int(started_at),
            file_path=file_path,
            session_id=session_id,
            paradigm=paradigm,
            training_name=training_name,
        )

    def _start_payload(self, handle: RecorderHandle) -> Dict[str, object]:
        payload = {
            'recording': True,
            'recordingId': handle.recording_id,
            'kind': handle.kind,
            'filePath': handle.file_path,
            'fileName': os.path.basename(handle.file_path),
            'startedAt': handle.started_at,
        }
        if handle.session_id is not None:
            payload['sessionId'] = handle.session_id
        if handle.paradigm is not None:
            payload['paradigm'] = handle.paradigm
        if handle.training_name is not None:
            payload['trainingName'] = handle.training_name
        return payload

    def _stop_handle(self, handle: RecorderHandle) -> Dict[str, object]:
        file_path, marker_path = handle.recorder.stop()
        ended_at = int(time.time() * 1000)
        result: Dict[str, object] = {
            'recordingId': handle.recording_id,
            'kind': handle.kind,
            'sessionId': handle.session_id,
            'paradigm': handle.paradigm,
            'trainingName': handle.training_name,
            'filePath': file_path,
            'fileName': os.path.basename(file_path),
            'fileSizeBytes': os.path.getsize(file_path),
            'startedAt': handle.started_at,
            'endedAt': ended_at,
            'durationMs': ended_at - handle.started_at,
            'createdAt': ended_at,
        }
        result.update(getattr(self,'signal_metadata',{}))
        if marker_path:
            result['markerPath'] = marker_path
            result['markerName'] = os.path.basename(marker_path)
        if getattr(self,'signal_metadata',None):
            import json
            from pathlib import Path
            try:Path(file_path).with_suffix('.mapping.json').write_text(json.dumps(self.signal_metadata,ensure_ascii=False,indent=2),encoding='utf-8')
            except OSError as error:
                logger.warning('Mapping sidecar could not be saved: %s',error);result['mappingWarning']=str(error)
        from bci_py.recording_catalog import save_segment
        try:
            save_segment(result, channel_labels=handle.recorder.channel_names,
                         sampling_rate=handle.recorder.sample_rate,
                         sample_count=handle.recorder._written_samples,
                         simulated=handle.recorder.sample_clock_markers)
        except OSError as error:
            logger.warning("Segment metadata could not be saved: %s", error)
            result["catalogWarning"] = str(error)
        return result

    def _build_recording_id(self, kind: str, session_id: Optional[str]) -> str:
        suffix = session_id or uuid.uuid4().hex[:8]
        return f"rec-{kind}-{suffix}"
