from bci_py.boruien_protocol import BoruienDataGap
from bci_py.huiren_protocol import HRCX_ID,HuirenDataGap
from bci_py.huiren_adapter import serial_ports
import logging
import base64
import uuid
import re
import os
import queue
import threading
import time
import json
import numpy as np
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bci_py.bdf_recorder import RecordingManager
from bci_py.model_usage import input_usage
from bci_py.recording_catalog import RecordingCatalog
from bci_py.collection_archive import CollectionArchive
from bci_py.device_profiles import create_adapter, normalize_profile_config, public_profiles
from bci_py.handlers import build_classification_payload
from bci_py.logging_config import truncate_payload
from bci_py.protocol import emit, envelope, error_for, log_message, response_for
from bci_py.stream import eeg_display_frame, eeg_chunk_from_matrix
from bci_py.local_ssvep import LocalSSVEP
from bci_py.neuracle_stream import NeuracleProtocolError
from bci_py.mi_workbench import MIWorkbench
from bci_py.contact_quality import normalize_boruien, required_labels
from bci_py.preview_filter import PreviewFilter
from bci_py.acquisition_monitor import AcquisitionMonitor

logger = logging.getLogger(__name__)


def build_marker_annotation(payload: Dict[str, Any]) -> str:
    """构建完整的 marker annotation JSON 字符串。"""
    marker_type = payload.get('markerType', '')
    if not marker_type:
        return ''
    if marker_type == 'MANUAL':
        return str(payload.get('markerLabel') or '事件')[:38]
    if marker_type in ('left', 'right', 'foot'):
        return marker_type

    annotation: Dict[str, Any] = {
        'type': marker_type,
    }

    optional_fields = {
        'id': payload.get('markerId'),
        'at': payload.get('markerAt'),
        'trigger': payload.get('trigger'),
        'paradigm': payload.get('paradigm'),
        'char': payload.get('char'),
        'index': payload.get('index'),
        'phase': payload.get('phase'),
        'durationMs': payload.get('durationMs'),
        'text': payload.get('text'),
        'trialId': payload.get('trialId'),
    }
    for key, value in optional_fields.items():
        if value is not None and value != '':
            annotation[key] = value

    extras = payload.get('meta')
    if isinstance(extras, dict) and extras:
        annotation['meta'] = extras

    return json.dumps(annotation, ensure_ascii=False, separators=(',', ':'))

    # Last resort: truncate
    return str(payload.get('markerLabel') or marker_type)[:38]


class RealSidecarService:
    def __init__(self, *, adapter: Optional[Any] = None, recording_base_dir: Optional[str] = None) -> None:
        self._messages: 'queue.Queue[Dict[str, Any]]' = queue.Queue()
        self._preview_lock = threading.Lock()
        self._latest_preview = None
        self._latest_raw_display = None
        self._device_profile_id = ('offline_replay' if os.environ.get('BCI_SDK_MODE', '').lower() == 'replay' else 'boruien_eeg32pro') if adapter is None else 'custom_test_adapter'
        self._device_config: Dict[str, Any] = {}
        if adapter is None:
            self._device_config = normalize_profile_config(self._device_profile_id, {})
            self.adapter = create_adapter(self._device_profile_id, self._device_config, self._on_log)
        else:
            self.adapter = adapter
        self._reset_contact_quality()
        self._contact_io_lock = threading.Lock()
        self._status = 'disconnected'
        self._error: Optional[str] = None
        self._stream_thread: Optional[threading.Thread] = None
        self._connect_thread: Optional[threading.Thread] = None
        self._stream_stop = threading.Event()
        self._local_ssvep = LocalSSVEP()
        self._preview_filter = PreviewFilter()
        self._acquisition_monitor = AcquisitionMonitor()
        self._seq = 0
        self._source_samples = 0
        self._log_seq = 0
        self._lock = threading.Lock()
        self._broadcast_eeg = False
        self._recording_manager = RecordingManager(base_dir=recording_base_dir)
        self._recording_manager.sample_clock_markers = self._device_profile_id == 'offline_replay'
        self._physical_recording_base = self._recording_manager.base_dir
        self._local_ssvep.base = Path(self._physical_recording_base) / 'ssvep-calibration'
        self._recording_catalog = RecordingCatalog(self._physical_recording_base)
        self._collection_archive = CollectionArchive(self._recording_manager)
        if self._device_profile_id == 'offline_replay':
            self._recording_manager.base_dir = str(Path(self._physical_recording_base) / 'virtual-replay-tests')
        self._replay_upload = None
        self._sync_recording_profile()
        self._mi_workbench = MIWorkbench(self._recording_manager.base_dir, self._recording_manager)
        from .intent_gallery import IntentGallery
        self._intent_gallery = IntentGallery(self)

    def _adapter_signal_profile(self) -> Tuple[List[str], int, int]:
        labels = list(getattr(self.adapter, 'channel_labels', []))
        if not labels:
            count = int(getattr(self.adapter, 'channel_count', 32)) or 32
            labels = [f'CH{index + 1:02d}' for index in range(count)]
        rate = int(getattr(self.adapter, 'sampling_rate', 2000))
        chunk_samples = int(getattr(self.adapter, 'chunk_samples', max(1, rate // 2)))
        return labels, rate, chunk_samples

    def _sync_recording_profile(self) -> None:
        labels, rate, chunk_samples = self._adapter_signal_profile()
        self._recording_manager.configure_signal(labels, rate, chunk_samples)
        self._recording_manager.signal_metadata=({'channelMapping':self.adapter.mapping_snapshot()} if self._contact_profile()==HRCX_ID else {})
        if getattr(self.adapter,'status_snapshot',lambda:{})().get('boruien'):
            self._recording_manager.signal_metadata={'boruienProtocol':dict(self._device_config), 'adcConversion':'configured referenceVolts / gain / (2^23 - 1) * 1e6', 'hardwareMarkerTiming':'software_receive_time; sync and EEG clocks not aligned'}
        self._recording_manager.signal_metadata['dataSource'] = self._data_source()

    def _on_log(self, level: str, message: str, **extra: Any) -> None:
        """接收日志并放入消息队列备份."""
        self._log_seq += 1
        msg = log_message(f"py-log-{self._log_seq}", level, message, **extra)
        
        try:
            self._messages.put_nowait(msg)
        except queue.Full:
            pass
        # 直接发送到 stdout，确保 core 能收到
        emit(msg)
        # 同时写入 Python 本地日志文件
        logger_level = 'warning' if level == 'warn' else level
        log_func = getattr(logger, logger_level, logger.info)
        log_func(message)

    def handle_request(self, request: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], bool]:
        response, events, shutdown = self._handle_request(request)
        try:
            if response.get('kind') == 'response':
                out = response.get('payload') or {}
                path = str(request.get('path', ''))
                p = request.get('payload') or {}
                if p.get('usageMode') == 'test' and out.get('job', {}).get('state') != 'done':
                    return response, events, shutdown
                labels, rate, _ = self._adapter_signal_profile()
                usage = None
                if path == '/bci/mi/workbench/predict' and out.get('modelId'):
                    meta = self._mi_workbench.model_meta
                    usage = input_usage(request['id'], p.get('usageTask') if p.get('usageTask') in ('EXOSKELETON','HUMANOID') else 'MI', len(meta['channels']), rate,
                        round(float(out['windowSeconds'])*rate), self._data_source())
                elif path in ('/xr/ssvep/classify', '/bci/classification/run') and out.get('channels'):
                    usage = input_usage(request['id'], 'SSVEP', len(out['channels']), out['samplingRate'],
                        round(out['windowTime']*out['samplingRate']), self._data_source())
                elif request.get('_computedInputUsage'):
                    usage = request['_computedInputUsage']
                if usage:
                    usage['usageMode'] = p.get('usageMode', 'test')
                    out['model_input_usage'] = usage
                if path.startswith('/bci/mi/workbench/') and out.get('job', {}).get('state') == 'done':
                    if out['job'].get('model_input_usage'): out['model_input_usage'] = out['job']['model_input_usage']
        except Exception as error:
            # Bookkeeping cannot replace a successful algorithm response with an error.
            p = request.get('payload') or {}
            response['payload']['model_input_usage'] = dict(requestId=request.get('id'),
                taskType=p.get('usageTask') or p.get('taskType') or ('SSVEP' if 'ssvep' in str(request.get('path')) else 'MI'),
                usageMode=p.get('usageMode', 'test'))
            response['payload']['model_usage_warning'] = str(error)
        return response, events, shutdown

    def _handle_request(self, request: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], bool]:
        path = request.get('path')
        if self._diagnostic_preview and (path in (
                '/bci/recording/start', '/bci/collection/start', '/bci/recording/training/start', '/bci/mi/model/train',
                '/bci/classification/run', '/bci/model/predict', '/bci/attention/predict', '/xr/ssvep/classify') or
                (str(path).startswith('/bci/mi/workbench/') and str(path).rsplit('/', 1)[-1] in
                 ('start', 'supplement', 'resume', 'next', 'phase', 'train', 'predict'))):
            return error_for(request, 'DIAGNOSTIC_PREVIEW_ONLY', '当前仅验证实时连接，接触质量尚未确认；请停止诊断并完成接触检测后再录制或训练'), [], False
        if str(path).startswith('/bci/mi/workbench/'):
            return self._handle_mi_workbench(request), [], False
        if str(path).startswith('/bci/intent/'):
            try:
                self._require_contact_ready()
                return response_for(request, self._intent_gallery.handle(path.rsplit('/', 1)[-1], request.get('payload') or {}, request['id'])), [], False
            except Exception as e:
                return error_for(request, 'INTENT_FAILED', str(e)), [], False
        if path in ('/bci/attention/predict','/bci/attention/window'):
            try:
                from bci_py.attention_inference import predict_window, raw_window
                self._require_contact_ready()
                result=raw_window(self,request.get('payload') or {}) if path.endswith('/window') else predict_window(self,request)
                return response_for(request, result), [], False
            except Exception as e:
                return error_for(request, 'ATTENTION_PREDICTION_FAILED', str(e)), [], False
        if path == '/bci/model/image32/sample':
            try:
                from bci_py.image32 import sample
                result = sample()
                if (request.get('payload') or {}).get('usageMode') == 'meter':
                    shape = result.get('input_shape')
                    if not isinstance(shape, list) or len(shape) not in (2, 3) or shape[-2:] != [32, 250] or any(type(n) is not int or n <= 0 for n in shape):
                        raise ValueError('服务样例缺少有效 input_shape，无法确认 Token 用量')
                    usage = input_usage(request['id'], 'EEG_IMAGE', 32, 250, 250 * (shape[0] if len(shape) == 3 else 1), 'official_sample')
                    usage['sourceType'] = 'official_sample'
                    result['model_input_usage'] = usage
                return response_for(request, result), [], False
            except Exception as error:
                return error_for(request, 'MODEL_PREDICTION_FAILED', str(error)), [], False
        if path == '/bci/model/predict':
            try:
                from bci_py.remote_models import predict_window
                self._require_contact_ready()
                return response_for(request, predict_window(self, request)), [], False
            except Exception as e:
                return error_for(request, 'MODEL_PREDICTION_FAILED', str(e)), [], False
        if path == '/sys/ping':
            return response_for(request, {'pong': True}), [], False
        if str(path).startswith('/bci/replay/'):
            return self._handle_replay(request), [], False
        if path == '/bci/device/profiles':
            return response_for(request, {
                'profiles': public_profiles(),
                'activeProfileId': self._device_profile_id,
                'activeConfig': self._device_config,
            }), [], False
        if path == '/bci/huiren/impedance/stop':
            if self._contact_profile()!=HRCX_ID:return error_for(request,'WRONG_DEVICE','当前设备不是慧仁创欣'), [], False
            self.adapter.cancel_impedance()
            return response_for(request,{'stopping':True}), [], False
        if path == '/bci/huiren/ports':
            try:return response_for(request, {'ports':serial_ports()}), [], False
            except Exception as error:return error_for(request,'HUIREN_PORTS_FAILED',str(error)), [], False
        if path == '/bci/device/configure':
            return self._handle_device_configure(request), [], False
        if path == '/bci/device/connect':
            return self._handle_connect(request), [], False
        if path == '/bci/device/disconnect':
            return self._handle_disconnect(request), self._device_events('/bci/device/disconnected'), False
        if path == '/bci/device/acquisition-health':
            return response_for(request,self._acquisition_monitor.status(self.adapter.status_snapshot(),include_history=(request.get("payload") or {}).get("includeHistory") is True)),[],False
        if path == '/bci/device/signal-diagnostic':
            try:
                return response_for(request, self._signal_diagnostic()), [], False
            except Exception as error:
                return error_for(request, 'SIGNAL_DIAGNOSTIC_FAILED', str(error)), [], False
        if path == '/bci/ssvep/calibration/rename':
            try:
                p=request.get('payload') or {}
                return response_for(request,self._local_ssvep.rename_calibration(p.get('sessionId'),p.get('name'))),[],False
            except Exception as error:return error_for(request,'SSVEP_RENAME_FAILED',str(error)),[],False
        if path == '/bci/model/status':
            from .remote_models import model_status
            payload=request.get('payload') or {}
            return response_for(request,model_status(payload.get('taskType'),payload.get('imageVariant'))),[],False
        if path == '/bci/device/status':
            return response_for(request, self._status_payload()), [], False
        if path == '/bci/device/contact-policy':
            return self._handle_contact_policy(request), [], False
        if path == '/bci/device/contact-override':
            return self._handle_contact_override(request), [], False
        if path == '/bci/device/impedance':
            return self._handle_impedance(request), [], False
        if path == '/bci/ssvep/calibration/list':
            return response_for(request, {'sessions': self._local_ssvep.list_calibrations()}), [], False
        if path in ('/bci/ssvep/calibration/restore', '/bci/ssvep/calibration/reset', '/bci/ssvep/calibration/undo', '/bci/ssvep/calibration/exclude'):
            try:
                p = request.get('payload') or {}
                result = self._local_ssvep.restore(p.get('sessionId'), {**p, 'undoLast':path.endswith('/undo')}, self._data_source()) if not path.endswith('/reset') else self._local_ssvep.reset_model(p.get('name'))
                return response_for(request, result or {'reset': True}), [], False
            except Exception as error:
                return error_for(request, 'SSVEP_CALIBRATION_FAILED', str(error)), [], False
        if path == '/bci/ssvep/calibration/trials':
            try:
                return response_for(request, self._local_ssvep.calibration_trials((request.get('payload') or {}).get('sessionId'))), [], False
            except Exception as error:
                return error_for(request,'SSVEP_CALIBRATION_FAILED',str(error)), [], False
        if path == '/bci/ssvep/calibration/state':
            with self._local_ssvep.condition:
                e=self._local_ssvep
                state=dict(name=e.session_name,hasModel=e.model is not None,counts=dict(zip(('A','B'),e.model._class_counts)) if e.model else {'A':0,'B':0},sessionId=e.archive.name if e.archive else None)
            return response_for(request,state), [], False
        if path == '/bci/ssvep/calibration/export':
            try:
                return response_for(request,self._local_ssvep.export_calibration((request.get('payload') or {}).get('sessionId'))), [], False
            except Exception as error:return error_for(request,'SSVEP_EXPORT_FAILED',str(error)), [], False
        if path == '/bci/ssvep/calibration/cancel':
            self._local_ssvep.interrupt()
            return response_for(request, {'cancelled': True}), [], False
        if path == '/bci/device/reconnect':
            self._disconnect_device()
            return self._handle_connect(request), [], False
        if path == '/bci/stream/start':
            return self._handle_stream_start(request), [], False
        if path == '/bci/stream/display-filter':
            return self._handle_display_filter(request), [], False
        if path == '/bci/stream/stop':
            return self._handle_stream_stop(request), self._device_events('/bci/device/status_changed'), False
        # DEPRECATED: /bci/classification/run 已废弃，请使用 /xr/ssvep/classify 触发 SSVEP 分类
        if path == '/bci/classification/run':
            return self._handle_classification_run(request), [], False
        if path.startswith('/bci/collection/'):
            try:
                action = path.rsplit('/', 1)[-1]
                p = request.get('payload', {})
                if action == 'start':
                    self._ensure_collection()
                    if not self._broadcast_eeg:
                        raise ValueError('请先连接设备并开始脑电采集')
                    out = self._collection_archive.start(p)
                    out['metadata']['contactQualityAudit'] = self._write_contact_audit_marker('task_collection_start')
                elif action == 'finish':
                    out = self._collection_archive.finish(p)
                    self._stop_collection_if_idle()
                elif action == 'list':
                    out = {'sessions': self._collection_archive.listing()}
                elif action == 'export':
                    out = self._collection_archive.export(p.get('sessionId'))
                else:
                    raise ValueError('未知采集会话操作')
                return response_for(request, out), [], False
            except Exception as exc:
                return error_for(request, 'COLLECTION_ERROR', str(exc)), [], False
        if path == '/xr/marker/report':
            payload = request.get('payload', {})
            if self._collection_archive.active:
                payload['meta'] = {**(payload.get('meta') or {}), 'collectionSessionId': self._collection_archive.active['id']}
            marker_at = payload.get('markerAt')
            # 所有 marker 都打标（BDF annotation 有 40 字节限制，
            # 完整 marker 信息同时写入 marker.json）
            if marker_at and isinstance(marker_at, (int, float)):
                if self._collection_archive.active:
                    meta = payload.get('meta') or {}
                    label = meta.get('class_id') or meta.get('stimulus_id') or meta.get('label') or ''
                    text = f"{payload.get('markerType','event')}:{meta.get('event_code','')}:{label}"
                    description = text.encode('utf-8')[:38].decode('utf-8', errors='ignore')
                else:
                    description = build_marker_annotation(payload)
                self._recording_manager.write_marker(int(marker_at), description, payload)
            written = bool(self._recording_manager.status().get('recording')) and isinstance(marker_at, (int, float)) and marker_at > 0
            self._collection_archive.record(payload, written)
            return response_for(request, {'recordingWritten': written}), [], False
        if path == '/xr/ssvep/classify':
            return self._handle_xr_ssvep_classify(request), [], False
        if path in ('/bci/recording/list', '/bci/recording/export'):
            try:
                active = [h.file_path for h in self._recording_manager._active_handles()]
                if path.endswith('/list'):
                    payload = {'segments': self._recording_catalog.list(active)}
                else:
                    payload = self._recording_catalog.export(request.get('payload', {}).get('recordingIds'), active)
                return response_for(request, payload), [], False
            except Exception as exc:
                return error_for(request, 'RECORDING_CATALOG_ERROR', str(exc)), [], False
        if path == '/bci/recording/start':
            try:
                self._ensure_collection()
                manager = self._recording_manager
                already_recording = manager.is_manual_recording()
                params=request.get('payload') or {}
                payload = manager._start_payload(manager._manual) if already_recording else manager.start_manual(recording_name=params.get('recordingName'),subject_id=params.get('subjectId') or 'P001',task_name=params.get('taskName') or '手动录制')
                if self._device_profile_id == 'offline_replay' and not already_recording:
                    self._recording_manager.write_marker(int(time.time()*1000), 'REPLAY_TEST', {'markerType':'REPLAY_TEST', 'source':self._data_source(), 'replay':self.adapter.status_snapshot()['replay']})
                if not already_recording:
                    payload['contactQualityAudit'] = self._write_contact_audit_marker('manual_recording_start')
                payload['manualRecording'] = True
                logger.info(f"Manual recording started: {payload['filePath']}")
                return response_for(request, payload), self._device_events('/bci/recording/started'), False
            except Exception as e:
                logger.error(f"Failed to start recording: {e}")
                return error_for(request, 'RECORDING_START_FAILED', str(e)), [], False
        if path == '/bci/recording/stop':
            try:
                if not self._recording_manager.is_manual_recording():
                    return response_for(request, self._recording_manager.status()), [], False
                artifact = self._recording_manager.stop_manual()
                self._stop_collection_if_idle()
                logger.info(f"Manual recording stopped, file_path={artifact['filePath']}")
                status = self._recording_manager.status()
                return response_for(request, {
                    'recording': status['recording'],
                    'manualRecording': status['manualRecording'],
                    'filePath': artifact['filePath'],
                    'artifact': artifact,
                }), self._device_events('/bci/recording/stopped'), False
            except Exception as e:
                logger.error(f"Failed to stop recording: {e}")
                return error_for(request, 'RECORDING_STOP_FAILED', str(e)), [], False
        if path == '/bci/recording/training/start':
            payload = request.get('payload', {})
            session_id = payload.get('sessionId')
            paradigm = payload.get('paradigm')
            training_name = payload.get('trainingName')
            if not session_id or not paradigm:
                return error_for(request, 'INVALID_RECORDING_REQUEST', 'sessionId and paradigm are required'), [], False
            try:
                self._ensure_collection()
                start_payload = self._recording_manager.start_training(session_id, paradigm, training_name)
                start_payload['contactQualityAudit'] = self._write_contact_audit_marker('training_recording_start')
                return response_for(request, start_payload), [], False
            except Exception as e:
                logger.error(f"Failed to start training recording: {e}")
                return error_for(request, 'TRAINING_RECORDING_START_FAILED', str(e)), [], False
        if path == '/bci/recording/training/stop':
            payload = request.get('payload', {})
            session_id = payload.get('sessionId')
            if not session_id:
                return error_for(request, 'INVALID_RECORDING_REQUEST', 'sessionId is required'), [], False
            try:
                artifact = self._recording_manager.stop_training(session_id)
                self._stop_collection_if_idle()
                status = self._recording_manager.status()
                return response_for(request, {
                    'recording': status['recording'],
                    'artifact': artifact,
                }), [], False
            except Exception as e:
                logger.error(f"Failed to stop training recording: {e}")
                return error_for(request, 'TRAINING_RECORDING_STOP_FAILED', str(e)), [], False
        if path == '/bci/mi/model/train':
            payload = request.get('payload', {})
            data_path = payload.get('dataPath')
            save_path = payload.get('savePath')
            if not data_path or not save_path:
                return error_for(request, 'INVALID_MI_TRAIN_REQUEST', 'dataPath and savePath are required'), [], False
            try:
                Path(save_path).parent.mkdir(parents=True, exist_ok=True)
                import pyedflib
                with pyedflib.EdfReader(str(data_path)) as reader:
                    rates = reader.getSampleFrequencies()
                    counts = reader.getNSamples()
                    if len(set(rates)) != 1 or len(set(counts)) != 1:
                        raise ValueError('训练输入具有混合采样率，无法可靠计量')
                    train_usage = input_usage(request['id'], 'MI', reader.signals_in_file, rates[0], counts[0], self._data_source())
                self.adapter.train_model(data_path, save_path)
                return response_for(request, {
                    'dataPath': data_path,
                    'savePath': save_path,
                    'model_input_usage': train_usage,
                }), [], False
            except Exception as e:
                logger.error(f"Failed to train MI model: {e}")
                return error_for(request, 'MI_MODEL_TRAIN_FAILED', str(e)), [], False
        if path == '/bci/mi/model/load':
            payload = request.get('payload', {})
            model_path = payload.get('modelPath')
            window_time = payload.get('windowTime', 4.0)
            if not model_path:
                return error_for(request, 'INVALID_MI_LOAD_REQUEST', 'modelPath is required'), [], False
            try:
                self.adapter.configure_mi(model_path, window_time)
                self.adapter.set_algorithm("MI", [])
                return response_for(request, {
                    'modelPath': model_path,
                    'windowTime': window_time,
                    'loaded': True,
                }), [], False
            except Exception as e:
                logger.error(f"Failed to load MI model: {e}")
                return error_for(request, 'MI_MODEL_LOAD_FAILED', str(e)), [], False
        if path == '/bci/mi/classify':
            return self._handle_xr_mi_classify(request), [], False
        if path == '/bci/recording/status':
            return response_for(request, self._recording_manager.status()), [], False
        if path == '/bci/recording/flush':
            return response_for(request, {}), [], False
        return error_for(request, 'UNSUPPORTED_PY_PATH', f'unsupported path: {path}'), [], False

    def _data_source(self):
        if self._device_profile_id == 'offline_replay':
            return self.adapter.status_snapshot()['dataSource']
        if self._device_profile_id=='boruien_eeg32pro' and getattr(self.adapter,'status_snapshot',lambda:{})().get('boruien'):
            c=self._device_config
            return 'boruien108:' + ':'.join(str(c.get(k,'')) for k in ('eegByteOrder','sequenceByteOrder','adcEncoding','adcReferenceVolts','adcGain'))
        return 'simulator' if os.environ.get('BCI_SDK_MODE', '').lower() == 'simulator' else ('neuracle_nsm2_transferred_eeg' if self._device_profile_id == 'neuracle_w3_parrot32' else self._device_profile_id)

    def _handle_replay_upload(self, action, p):
        if self._collection_active():raise ValueError('请先停止采集再导入文件')
        if action == 'upload-start':
            if self._replay_upload:
                self._replay_upload['path'].unlink(missing_ok=True)
                self._replay_upload = None
            name = Path(str(p.get('name', '')).replace('\\', '/')).name
            suffix = Path(name).suffix.lower()
            size = int(p.get('size', 0))
            if suffix not in ('.edf','.bdf','.csv','.tsv','.txt'):raise ValueError('支持 EDF / BDF / CSV / TSV')
            limit = 50*1024*1024 if suffix in ('.csv','.tsv','.txt') else 500*1024*1024
            if not 0 < size <= limit:raise ValueError('EDF/BDF 选择导入上限 500 MiB，CSV 上限 50 MiB；大 EDF/BDF 可直接输入本地路径')
            folder = Path(self._physical_recording_base) / 'virtual-replay-inputs'
            folder.mkdir(parents=True, exist_ok=True)
            ident = uuid.uuid4().hex
            stem = re.sub(r'[^\w. -]', '_', Path(name).stem)[:80] or 'EEG'
            file = folder / (ident + '-' + stem + suffix)
            temp = file.with_suffix(suffix + '.part')
            temp.touch(exist_ok=False)
            self._replay_upload = dict(id=ident, path=temp, destination=file, size=size, received=0)
            return {'uploadId':ident}
        upload = self._replay_upload
        if not upload or p.get('uploadId') != upload['id']:raise ValueError('文件导入已取消或过期')
        if action == 'upload-chunk':
            if int(p.get('offset', -1)) != upload['received']:raise ValueError('导入分块顺序不正确')
            encoded = p.get('data') or ''
            if len(encoded)>300000:raise ValueError('导入分块过大')
            data = base64.b64decode(encoded, validate=True)
            if not data or len(data)>192*1024 or upload['received']+len(data)>upload['size']:raise ValueError('导入分块大小不正确')
            with upload['path'].open('ab') as f:f.write(data)
            upload['received'] += len(data)
            return {'received':upload['received']}
        if action == 'upload-finish':
            if upload['received'] != upload['size']:raise ValueError('文件尚未完整导入')
            upload['path'].replace(upload['destination'])
            self._replay_upload = None
            return {'filePath':str(upload['destination']), 'size':upload['size']}
        if action == 'upload-cancel':
            upload['path'].unlink(missing_ok=True)
            self._replay_upload = None
            return {'cancelled':True}
        raise ValueError('未知文件导入操作')

    def _handle_replay(self, request):
        p = request.get('payload') or {}
        action = str(request['path']).rsplit('/', 1)[-1]
        try:
            if action.startswith('upload-'):
                return response_for(request, self._handle_replay_upload(action, p))
            if self._device_profile_id != 'offline_replay':
                raise ValueError('请先选择并应用离线回放虚拟设备')
            if action == 'status': pass
            elif action == 'pause':
                self.adapter.set_paused(True)
                if self._mi_workbench.active:self._mi_workbench.pause('操作者暂停回放；本试次重做')
            elif action == 'resume':self.adapter.set_paused(False)
            elif action == 'seek':
                if self._collection_active():raise ValueError('请先停止采集和录制再定位')
                self.adapter.seek(p.get('seconds', 0))
                self._mi_workbench.clear_signal('回放位置已改变')
                self._reset_contact_quality()
            elif action == 'contact':
                if self._collection_active():raise ValueError('请先停止采集和全部录制，再设置模拟接触质量')
                self.adapter.set_contact(p.get('values') or {})
                self._reset_contact_quality()
            else:raise ValueError('未知回放操作')
            return response_for(request, self._status_payload())
        except Exception as e:
            return error_for(request, 'REPLAY_REQUEST_FAILED', str(e))

    def _handle_mi_workbench(self, request):
        p = request.get('payload') or {}
        action = str(request['path']).rsplit('/', 1)[-1]
        w = self._mi_workbench
        try:
            if action in ('start', 'supplement'):
                if self._collection_archive.active:
                    raise ValueError('请先结束当前采集任务并保存')
                self._require_contact_ready()
                if not self._broadcast_eeg or self._stream_stop.is_set():
                    raise ValueError('请先启动实时 EEG 采集')
                source = self._data_source()
                out = w.start(p, source, supplement=action == 'supplement')
                audit = self._contact_quality_audit()
                w.session.setdefault('contactQualityRuns', []).append({
                    **audit, 'operation': 'mi_workbench_supplement' if action == 'supplement' else 'mi_workbench_start'
                })
                self._write_contact_audit_marker('mi_workbench_start')
                w._save()
                if self._device_profile_id == 'offline_replay':
                    w.session['replay'] = self.adapter.status_snapshot()['replay']
                    w.session['labelWarning'] = '自动校准提示标签不等于文件原始任务标签；此回放仅用于流程测试'
                    w._save()
                    out = w.status()
            elif action == 'heartbeat':
                with w.lock:
                    w.last_command = time.monotonic()
                out = w.status()
            elif action == 'status': out = w.status()
            elif action == 'next': out = w.next_trial()
            elif action == 'mark': out = w.mark(p.get('event'), p.get('block'))
            elif action == 'phase': out = w.present(p.get('phase'), p.get('displayedAt'))
            elif action == 'pause': out = w.pause(p.get('reason') or '操作者暂停')
            elif action == 'resume': out = w.resume()
            elif action == 'stop': out = w.stop()
            elif action == 'review': out = w.review(p.get('trialId'), p.get('accepted'), p.get('reason'))
            elif action == 'train': out = w.train(usage_mode=p.get('usageMode', 'test'), name=p.get('name'))
            elif action == 'models': out = {'models': [m for m in w.models() if m['source'] == self._data_source() and m['samplingRate'] == w.rate and all(ch in w.labels for ch in m['channels'])]}
            elif action == 'clear-model':
                if w.active or w.job['state']=='running':raise ValueError('请先结束当前任务')
                with w.lock:w.model=w.model_meta=None;w.job={'state':'idle'}
                out=w.status()
            elif action == 'rename-model': out = w.rename_model(p.get('modelId'),p.get('name'))
            elif action == 'select-model': out = w.select_model(p.get('modelId'))
            elif action == 'load-model': out = w.load_model(p.get('modelPath'))
            elif action == 'v26-prepare': out = w.prepare_v26(self._data_source(), usage_mode=p.get('usageMode', 'test'),engine=p.get('engine','v26'))
            elif action == 'predict':
                source = self._data_source()
                if w.model_meta and w.model_meta.get('source') != source:
                    raise ValueError('模型的数据来源与当前设备不同，请使用当前设备重新校准；模拟器模型不能用于真实设备')
                out = w.predict(p.get('minScore', .65))
            elif action == 'trial': out = w.trial_preview(p.get('trialId'), p.get('displayBand', '0.5-40'), p.get('notch', 50))
            elif action == 'list': out = {'sessions': w.sessions()}
            elif action == 'load-session': out = w.load_session(p.get('sessionId'))
            elif action == 'export': out = w.start_export()
            else: raise ValueError('未知 MI 工作台操作')
            return response_for(request, out)
        except Exception as e:
            logger.error('MI workbench %s failed: %s', action, e)
            return error_for(request, 'MI_WORKBENCH_FAILED', str(e))

    def _handle_device_configure(self, request: Dict[str, Any]) -> Dict[str, Any]:
        payload = request.get('payload', {})
        profile_id = str(payload.get('profileId') or '')
        config = payload.get('config') or {}
        if self._recording_manager.status().get('recording'):
            return error_for(request, 'DEVICE_CONFIG_BUSY', '录制期间不能切换设备')
        if self._status in ('connecting', 'connected', 'streaming'):
            return error_for(request, 'DEVICE_CONFIG_BUSY', '请先停止采集并断开设备，再切换配置')
        if ((self._connect_thread and self._connect_thread.is_alive()) or
                (self._stream_thread and self._stream_thread.is_alive()) or
                getattr(self.adapter, 'pending_io', False)):
            return error_for(request, 'DEVICE_CONFIG_BUSY', '旧设备线程尚未结束，请稍后再切换设备')
        try:
            normalized = normalize_profile_config(profile_id, config)
            try:
                self.adapter.close()
            except Exception:
                pass
            self._local_ssvep.clear()
            self._mi_workbench.clear_signal('设备配置已改变')
            self.adapter = create_adapter(profile_id, normalized, self._on_log)
            self._device_profile_id = profile_id
            self._device_config = normalized
            self._recording_manager.sample_clock_markers = profile_id == 'offline_replay'
            self._recording_manager.base_dir = str(Path(self._physical_recording_base) / 'virtual-replay-tests') if profile_id == 'offline_replay' else self._physical_recording_base
            self._local_ssvep.base = Path(self._recording_manager.base_dir) / 'ssvep-calibration'
            self._mi_workbench.base = Path(self._recording_manager.base_dir) / 'mi-workbench'
            self._preview_filter.reset_configuration()
            self._reset_contact_quality()
            self._status = 'disconnected'
            self._error = None
            self._seq = 0
            self._source_samples = 0
            self._sync_recording_profile()
            return response_for(request, {
                **self._status_payload(),
                'profileId': profile_id,
                'config': normalized,
            })
        except Exception as error:
            self._error = str(error)
            return error_for(request, 'DEVICE_CONFIG_INVALID', str(error))

    def drain_messages(self) -> List[Dict[str, Any]]:
        drained: List[Dict[str, Any]] = []
        while True:
            try:
                drained.append(self._messages.get_nowait())
            except queue.Empty:
                with self._preview_lock:
                    if self._latest_raw_display is not None:
                        drained.append(self._latest_raw_display)
                        self._latest_raw_display = None
                    if self._latest_preview is not None:
                        drained.append(self._latest_preview)
                        self._latest_preview = None
                return drained

    def _ensure_connected(self) -> None:
        """幂等确保设备已连接，供录制和分类等操作复用。"""
        self._on_log("info", "确保设备连接就绪")
        self.adapter.connect()
        with self._lock:
            self._status = 'connected'
            self._error = None

    def _effective_status(self, snapshot: Optional[Dict[str, Any]] = None) -> str:
        if snapshot is None:
            snapshot = self.adapter.status_snapshot()

        with self._lock:
            if self._status == 'connecting':
                return 'connecting'
            if self._status == 'error':
                return 'error'

        if snapshot.get('streaming') and self._broadcast_eeg:
            return 'streaming'
        if snapshot.get('status') == 'connected':
            return 'connected'
        return 'disconnected'

    def _should_collect(self) -> bool:
        return self._broadcast_eeg or bool(self._recording_manager.status().get('recording'))

    def _ensure_collection(self) -> None:
        self._require_contact_ready()
        # A running acquisition already owns the connection; never reconnect it to start a file.
        if self._stream_thread is not None and self._stream_thread.is_alive():
            if self._stream_stop.is_set():
                raise RuntimeError('旧采集线程尚未退出，请断开设备后重连')
            return
        self._ensure_connected()
        prepare = getattr(self.adapter, 'prepare_collection', None)
        if callable(prepare):
            prepare()
            self._sync_recording_profile()
        elif self._device_profile_id == 'offline_replay':
            self.adapter.start_stream()
        self._ensure_stream_thread()

    def _stop_collection_if_idle(self) -> None:
        if self._should_collect():
            return
        self._stream_stop.set()
        self.adapter.stop_stream()
        self._join_stream_thread(timeout=2.0)
        snapshot = self.adapter.status_snapshot()
        with self._lock:
            if self._status != 'error':
                self._status = 'connected' if snapshot.get('status') == 'connected' else 'disconnected'

    def _ensure_streaming(self) -> None:
        """幂等确保设备已连接、正在采集并对外广播 EEG。"""
        if self._broadcast_eeg and self._stream_thread is not None and self._stream_thread.is_alive():
            return

        self._ensure_collection()

        if getattr(self.adapter, 'streaming', False):
            self._broadcast_eeg = True
            with self._lock:
                self._status = 'streaming'
                self._error = None
            return

        self.adapter.start_stream()
        self._broadcast_eeg = True
        with self._lock:
            self._status = 'streaming'
            self._error = None

    def _handle_connect(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self._on_log("info", "处理 /bci/device/connect 请求 (异步模式)")
        should_return = False
        with self._lock:
            if self._status in ('connected', 'streaming'):
                should_return = True
            
            elif self._connect_thread and self._connect_thread.is_alive():
                should_return = True

            else:
                self._status = 'connecting'
                self._connect_thread = threading.Thread(target=self._connect_loop, daemon=True)
                self._connect_thread.start()
        if should_return:
            return response_for(request, self._status_payload())
        
        return response_for(request, self._status_payload())

    def _connect_loop(self) -> None:
        """异步连接循环."""
        try:
            self.adapter.connect()
            with self._lock:
                if self._status != 'connecting':
                    self.adapter.close()
                    return
                self._status = 'connected'
                self._error = None
            self._on_log("info", "异步连接成功")
        except Exception as e:
            self._on_log("error", f"异步连接失败: {e}")
            with self._lock:
                self._status = 'error'
                self._error = str(e)
        finally:
            # 发送状态变更通知
            self._messages.put(
                envelope(
                    f"py-device-status-{int(time.time() * 1000)}",
                    None,
                    'announce',
                    '/bci/device/status_changed',
                    self._status_payload(),
                )
            )

    def _handle_disconnect(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self._on_log("info", "处理 /bci/device/disconnect 请求")
        self._disconnect_device()
        return response_for(request, self._status_payload())

    def _reset_contact_quality(self) -> None:
        self._contact_generation = getattr(self, '_contact_generation', 0) + 1
        self._contact_policy = {'requiredChannels': None, 'earReference': False, 'quietConfirmed': False}
        self._contact_snapshot = None
        self._contact_streak = 0
        self._contact_last_pass_at = None
        self._external_contact_verified = False
        self._external_contact_mode_exited = False
        self._diagnostic_preview = False
        self._contact_override = {'enabled': False, 'confirmedAt': None, 'deviceProfileId': None}

    def _collection_active(self) -> bool:
        return bool(self._broadcast_eeg or self._recording_manager.status().get('recording') or
                    (self._stream_thread and self._stream_thread.is_alive()))

    def _contact_profile(self) -> str:
        status_snapshot = getattr(self.adapter, 'status_snapshot', None)
        if callable(status_snapshot):
            return status_snapshot().get('deviceProfileId', self._device_profile_id)
        return self._device_profile_id

    def _require_contact_ready(self) -> None:
        if self._diagnostic_preview:
            raise RuntimeError('实时连接诊断不能用于正式录制或训练；请停止诊断并完成接触检测')
        # Contact checks are optional. Hardware operating-state interlocks remain
        # in each adapter (measurement active, unresolved gain restore, stale link).
        snapshot = self.adapter.status_snapshot()
        if snapshot.get('sdkPendingOperation') or snapshot.get('contactReadFaulted') or snapshot.get('disconnectFailed'):
            raise RuntimeError('设备接口未就绪，请重新连接')

    def _contact_quality_audit(self) -> Dict[str, Any]:
        summary = dict((self._contact_snapshot or {}).get('summary') or {})
        passed = bool(summary.get('passed')) or (
            self._contact_profile() in ('neuracle_w3_parrot32', 'neuracle_neusenw') and self._external_contact_verified
        )
        return {
            'mode': 'operator_override' if self._contact_override.get('enabled') else ('passed' if passed else 'not_passed' if self._contact_snapshot else 'not_measured'),
            'requiredBeforeAcquisition': False,
            'qualityPassed': passed,
            'overrideEnabled': bool(self._contact_override.get('enabled')),
            'overrideConfirmedAt': self._contact_override.get('confirmedAt'),
            'deviceProfileId': self._contact_profile(),
            'channelMapping': self.adapter.mapping_snapshot() if self._contact_profile()==HRCX_ID else None,
            'measurementUpdatedAt': (self._contact_snapshot or {}).get('updatedAt'),
            'requiredGood': summary.get('requiredGood'),
            'requiredAcceptable': summary.get('requiredAcceptable'),
            'requiredPoor': summary.get('requiredPoor'),
            'requiredUnknown': summary.get('requiredUnknown'),
        }

    def _write_contact_audit_marker(self, operation: str) -> Dict[str, Any]:
        audit = {**self._contact_quality_audit(), 'operation': operation}
        if self._recording_manager.status().get('recording'):
            self._recording_manager.write_marker(int(time.time() * 1000), 'CONTACT_OVERRIDE' if audit['overrideEnabled'] else 'CONTACT_CHECK', {
                'markerType': 'CONTACT_QUALITY_AUDIT',
                'markerLabel': '接触质量风险确认' if audit['overrideEnabled'] else '接触检查通过' if audit['qualityPassed'] else '接触检查未通过' if audit['mode']=='not_passed' else '接触未检测',
                'meta': audit,
            })
        return audit

    def _signal_diagnostic(self):
        w = self._mi_workbench
        with w.lock:
            if not w.ring or not w.rate or time.monotonic() - w.last_data_at > 2:
                raise ValueError('请先开始采集并等待设备数据')
            x = np.concatenate(list(w.ring), axis=1)[:, -2*w.rate:].copy()
            labels, rate = list(w.labels), w.rate
        rows = []
        for label, values in zip(labels, x):
            finite=values[np.isfinite(values)]
            clean=lambda n:float(n) if np.isfinite(n) else None
            rows.append(dict(channel=label,sampleCount=len(values),invalidSamples=int(len(values)-len(finite)),
                min=clean(finite.min()) if len(finite) else None,max=clean(finite.max()) if len(finite) else None,
                peakToPeak=clean(np.ptp(finite)) if len(finite)==len(values) else None,mean=clean(finite.mean()) if len(finite) else None,std=clean(finite.std()) if len(finite)==len(values) else None,
                firstSamples=[clean(v) for v in values[:16]],lastSamples=[clean(v) for v in values[-16:]]))
        return dict(capturedAt=int(time.time()*1000), dataSource=self._data_source(), samplingRate=rate,
            windowSeconds=x.shape[1]/rate, representation=('Boruien 108-byte ADC converted with selected parameters' if getattr(self.adapter,'status_snapshot',lambda:{})().get('boruien') else 'SDK decoded values; claimed microvolts, not ADC packet bytes'),
            processing='before all MindSoul display filters, averaging, centering or drawing',
            channels=rows, contactSnapshot=self._contact_snapshot, contactAudit=self._contact_quality_audit(),
            displayFilter=self._preview_filter.status(rate))

    def _handle_contact_override(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if self._collection_active():
            return error_for(request, 'CONTACT_OVERRIDE_BUSY', '采集或录制期间不能改变质量风险确认状态')
        payload = request.get('payload') or {}
        enabled = payload.get('enabled') is True
        if enabled:
            if (payload.get('requireHardware') is True and (self._device_profile_id == 'offline_replay' or self._data_source() == 'simulator')):
                return error_for(request, 'REAL_DEVICE_REQUIRED', '请切换真实设备模式；风险继续不会启用回放或模拟数据')
            snapshot = self.adapter.status_snapshot()
            if self._status not in ('connected',) and snapshot.get('status') != 'connected':
                return error_for(request, 'DEVICE_NOT_CONNECTED', '请先连接设备再确认跳过接触质量检查')
            if snapshot.get('sdkPendingOperation') or snapshot.get('contactReadFaulted') or snapshot.get('disconnectFailed'):
                return error_for(request, 'SDK_NOT_READY', '厂家接口仍在处理或已超时；为避免并发访问设备，请先断开并重新连接，再直接选择跳过检测')
            if self._contact_profile() in ('neuracle_w3_parrot32', 'neuracle_neusenw') and payload.get('vendorModeExited') is not True:
                return error_for(request, 'VENDOR_MODE_CONFIRMATION_REQUIRED', '博睿康必须先退出厂家软件阻抗模式，正常 EEG 才会恢复输出')
            self._contact_override = {
                'enabled': True,
                'confirmedAt': int(time.time() * 1000),
                'deviceProfileId': self._contact_profile(),
            }
            self._on_log('warn', '操作者已确认跳过阻抗/接触质量准入；后续数据保留未通过风险标记')
        else:
            self._contact_override = {'enabled': False, 'confirmedAt': None, 'deviceProfileId': None}
        return response_for(request, self._status_payload())

    def _handle_display_filter(self, request: Dict[str, Any]) -> Dict[str, Any]:
        try:
            payload = request.get('payload') or {}
            _, rate, _ = self._adapter_signal_profile()
            status = self._preview_filter.configure(payload.get('band', 'raw'), payload.get('notch', 0), rate)
            return response_for(request, {'displayFilter': status})
        except Exception as error:
            return error_for(request, 'DISPLAY_FILTER_INVALID', str(error))

    def _handle_contact_policy(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if self._collection_active():
            return error_for(request, 'CONTACT_POLICY_BUSY', '请先停止采集和全部录制，再调整检测范围')
        try:
            payload = request.get('payload') or {}
            profile = self._contact_profile()
            if profile in ('neuracle_w3_parrot32', 'neuracle_neusenw'):
                self._contact_generation += 1
                verified = payload.get('externalVerified') is True
                # Older clients used one checkbox for both facts.
                self._external_contact_mode_exited = payload.get('vendorModeExited') is True or (
                    'vendorModeExited' not in payload and verified
                )
                self._external_contact_verified = verified and self._external_contact_mode_exited
                return response_for(request, self._status_payload())
            if profile not in ('boruien_eeg32pro', 'offline_replay'):
                return error_for(request, 'IMPEDANCE_UNSUPPORTED', '当前设备不使用博瑞恩检测规则')
            labels, _, _ = self._adapter_signal_profile()
            selected = payload.get('requiredChannels')
            if selected is not None and not isinstance(selected, list):
                raise ValueError('requiredChannels 必须为列表')
            ear = payload.get('earReference') is True
            required_labels(labels, selected, ear)
            self._contact_generation += 1
            self._contact_policy = {'requiredChannels': selected, 'earReference': ear,
                                    'quietConfirmed': payload.get('quietConfirmed') is True}
            self._contact_snapshot = None
            self._contact_streak = 0
            self._contact_last_pass_at = None
            return response_for(request, self._status_payload())
        except Exception as error:
            return error_for(request, 'CONTACT_POLICY_INVALID', str(error))

    def _handle_impedance(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if not self._contact_io_lock.acquire(blocking=False):
            return error_for(request, 'IMPEDANCE_BUSY', '检测或采集启动正在进行，请等待完成')
        try:
            return self._read_impedance(request)
        finally:
            self._contact_io_lock.release()

    def _read_impedance(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if self._collection_active():
            return error_for(request, 'IMPEDANCE_BUSY', '采集/录制期间不开启检测；窗口仅显示采集前快照')
        generation = self._contact_generation
        try:
            if self._contact_profile() == HRCX_ID:
                p=request.get('payload') or {}
                if p.get('quietConfirmed') is not True:raise ValueError('请先确认被试已就绪')
                snap=self.adapter.get_impedance(int(p.get('channel',1)))
                if generation!=self._contact_generation:raise RuntimeError('设备已改变，检测结果已丢弃')
                self._contact_snapshot=snap
                return response_for(request,{**self._status_payload(),'impedance':snap})
            snapshot = self.adapter.status_snapshot()
            capabilities = snapshot.get('capabilities', {})
            if capabilities and not capabilities.get('impedance', False):
                return error_for(request, 'IMPEDANCE_UNSUPPORTED', '博睿康请在 Neuracle.EEGRecorder 查看阻抗/质量')
            if self._contact_profile() == 'boruien_eeg32pro':
                if snapshot.get('status') != 'connected':
                    raise RuntimeError('请先连接博瑞恩设备，再开始接触检测')
            else:
                self._ensure_connected()
            labels, sampling_rate, _ = self._adapter_signal_profile()
            snap = normalize_boruien(self.adapter.get_impedance(), labels,
                                     self._contact_policy['requiredChannels'], self._contact_policy['earReference'],sampling_rate=sampling_rate)
            if snapshot.get('boruien'):
                snap.update(source='boruien_raw_peak_to_peak', metric='peak_to_peak_uv')
            if generation != self._contact_generation:
                return error_for(request, 'IMPEDANCE_CANCELLED', '设备或检测设置已改变，忽略旧检测结果')
            if self._device_profile_id == 'offline_replay':
                snap.update(source='virtual_replay_test', metric='simulated_contact_quality', rule='模拟峰峰值：绿 10–100 µV；黄 >100–150；红 <10 或 >150；仅测试界面与准入', simulated=True)
                for channel in snap['channels']:
                    channel['physicalLocation'] = channel['channel']
                snap['electrodeLocations'] = {}
            now = time.time()
            # Three readings spaced at least 3 seconds apart. This is an app stability
            # guard, not an additional manufacturer threshold.
            if not snap['summary']['levelsPassed'] or not self._contact_policy['quietConfirmed']:
                self._contact_streak = 0
                self._contact_last_pass_at = None
            elif self._contact_last_pass_at is None or now - self._contact_last_pass_at > 15:
                self._contact_streak = 1
                self._contact_last_pass_at = now
            elif now - self._contact_last_pass_at >= 3:
                self._contact_streak = min(3, self._contact_streak + 1)
                self._contact_last_pass_at = now
            snap['summary']['passed'] = self._contact_streak >= 3
            snap.update(updatedAt=int(now * 1000), stableReadings=self._contact_streak, stableRequired=3,
                        policy=dict(self._contact_policy))
            self._contact_snapshot = snap
            return response_for(request, {**self._status_payload(), 'impedance': snap})
        except Exception as error:
            if generation == self._contact_generation:
                self._contact_snapshot = None
                self._contact_streak = 0
                self._contact_last_pass_at = None
            logger.error(f"Failed to read contact quality: {error}")
            result=error_for(request, 'IMPEDANCE_READ_FAILED', str(error))
            if self._contact_profile()==HRCX_ID:
                snapshot=self.adapter.status_snapshot()
                # Preserve completed channels while exposing the failed retest as unknown.
                self._contact_snapshot=self.adapter.contact_snapshot()
                result['payload'].update(channel=int((request.get('payload') or {}).get('channel',1)),
                    retryable=bool(self.adapter.is_connected() and not snapshot.get('contactReadFaulted') and
                        snapshot.get('huiren',{}).get('diagnostics',{}).get('readerAlive') and
                        not snapshot.get('huiren',{}).get('diagnostics',{}).get('rateMismatch') and
                        not self.adapter._measure_cancel.is_set() and
                        (snapshot.get('huiren',{}).get('diagnostics',{}).get('lastValidFrameAgeSeconds') is not None) and
                        snapshot['huiren']['diagnostics']['lastValidFrameAgeSeconds']<3),
                    impedance=self._contact_snapshot,huiren=snapshot.get('huiren'))
            return result

    def _handle_stream_start(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if ((request.get('payload') or {}).get('requireHardware') is True and
                (self._device_profile_id == 'offline_replay' or self._data_source() == 'simulator')):
            return error_for(request, 'REAL_DEVICE_REQUIRED', '当前不是设备真实数据模式，请用真实设备启动并重新连接')
        if not self._contact_io_lock.acquire(blocking=False):
            return error_for(request, 'IMPEDANCE_BUSY', '厂家检测尚未结束，不能同时启动 EEG')
        try:
            snapshot = self.adapter.status_snapshot()
            if snapshot.get('sdkPendingOperation') or snapshot.get('contactReadFaulted') or snapshot.get('disconnectFailed'):
                return error_for(request, 'SDK_NOT_READY', '厂家接口仍在处理或已超时，请断开后重新连接；持续无响应时重启客户端')
            requested = (request.get('payload') or {}).get('diagnosticPreview') is True
            if requested:
                if self._diagnostic_preview and self._broadcast_eeg:
                    return response_for(request, self._status_payload())
                summary = (self._contact_snapshot or {}).get('summary', {})
                if (self._contact_profile() != 'boruien_eeg32pro' or snapshot.get('status') != 'connected' or
                        self._collection_active() or not self._contact_policy['quietConfirmed'] or
                        not summary.get('requiredTotal') or summary.get('requiredPoor', 0) != 0 or
                        summary.get('unknown') != summary.get('total') or
                        summary.get('requiredUnknown') != summary.get('requiredTotal')):
                    return error_for(request, 'DIAGNOSTIC_PREVIEW_DENIED', '此入口仅用于博瑞恩接口返回但全部通道未知的连接诊断；不能跳过已知红色或未完成的检测')
                self._diagnostic_preview = True
                self._on_log('warn', '开始实时连接诊断：接触质量未知，禁止正式录制和模型训练')
            elif self._diagnostic_preview:
                return error_for(request, 'DIAGNOSTIC_PREVIEW_ONLY', '请先停止实时连接诊断，完成接触检测后再正式采集')
            try:
                result = self._start_stream_checked(request)
            except Exception as error:
                self._diagnostic_preview = False
                return error_for(request, 'STREAM_START_FAILED', str(error))
            if requested and (result.get('kind') == 'error' or not self._broadcast_eeg):
                self._diagnostic_preview = False
            return result
        finally:
            self._contact_io_lock.release()

    def _start_stream_checked(self, request: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if not self._diagnostic_preview:
                self._require_contact_ready()
        except RuntimeError as error:
            return error_for(request, 'CONTACT_QUALITY_REQUIRED', str(error))
        self._on_log("info", "处理 /bci/stream/start 请求")
        if self._contact_override.get('enabled'):
            self._on_log('warn', '本次采集在接触质量未通过/未确认的风险确认下启动')
        if self._stream_thread is not None and self._stream_thread.is_alive():
            if self._stream_stop.is_set():
                return error_for(request, 'STREAM_STOPPING', '旧采集线程尚未退出，请断开设备后重连')
            if self._broadcast_eeg:
                self._on_log("info", "已在采集中，跳过")
                return response_for(request, self._status_payload())
            getattr(self.adapter, 'resume_preview', self.adapter.start_stream)()
            self._broadcast_eeg = True
            with self._lock:
                self._status = 'streaming'
                self._error = None
            self._on_log("info", f"推流已启动, status={self._status}")
            return response_for(request, self._status_payload())

        connect_thread = None
        early_payload: Optional[Dict[str, Any]] = None
        with self._lock:
            if self._status == 'disconnected':
                self._on_log("info", "设备未连接，等待连接完成后再启动推流...")
                self._status = 'connecting'
                connect_thread = threading.Thread(target=self._connect_loop, daemon=True)
                self._connect_thread = connect_thread
                connect_thread.start()
            elif self._status == 'connecting':
                self._on_log("info", "设备正在连接中，等待连接完成后继续启动推流...")
                connect_thread = self._connect_thread
            elif self._status == 'streaming':
                self._on_log("info", "已在采集中，跳过")
                early_payload = self._status_payload()
            elif self._status == 'error':
                self._on_log("error", "设备连接失败，无法开始推流")
                early_payload = self._status_payload()
        if early_payload is not None:
            return response_for(request, early_payload)

        if connect_thread is not None:
            wait_result = self._wait_for_connect_thread(connect_thread)
            if wait_result is not None:
                return response_for(request, wait_result)
            status_ready = False
            with self._lock:
                status_ready = self._status == 'connected'
            if not status_ready:
                return response_for(request, self._status_payload())
            self._on_log("info", "连接已就绪，启动推流")

        self.adapter.start_stream()
        self._sync_recording_profile()
        self._broadcast_eeg = True
        with self._lock:
            self._status = 'streaming'
            self._error = None
        self._ensure_stream_thread()
        self._on_log("info", f"推流已启动, status={self._status}")
        return response_for(request, self._status_payload())

    def _wait_for_connect_thread(self, connect_thread: Optional[threading.Thread]) -> Optional[Dict[str, Any]]:
        if connect_thread is None:
            return None

        connect_thread.join(timeout=getattr(self.adapter, 'CONNECT_TIMEOUT_SEC', 2.0))
        timed_out = False
        with self._lock:
            if connect_thread.is_alive():
                self._on_log("error", "连接超时，设备无响应")
                self._status = 'error'
                self._error = 'connection timeout'
                timed_out = True
        if timed_out:
            return self._status_payload()
        return None

    def _finish_replay_recordings(self, reason):
        """Close all test writers before EOF, stop, disconnect or replay failure."""
        self._mi_workbench.clear_signal(reason)
        state = self._recording_manager.status()
        artifacts = []
        if state.get('manualRecording'):
            artifacts.append(self._recording_manager.stop_manual())
        for session_id in state.get('activeTrainingSessions', []):
            artifacts.append(self._recording_manager.stop_training(session_id))
        for artifact in artifacts:
            self._messages.put(envelope('replay-recording-stopped', None, 'announce', '/bci/recording/stopped',
                {**self._recording_manager.status(), 'filePath': artifact['filePath'], 'artifact': artifact, 'reason': reason}))

    def _handle_stream_stop(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self._on_log("info", "处理 /bci/stream/stop 请求")
        self._mi_workbench.clear_signal('采集已停止')
        self._broadcast_eeg = False
        self._local_ssvep.clear()
        if not self._should_collect():
            self._stream_stop.set()
        if self._should_collect() and hasattr(self.adapter, 'pause_preview'):
            self.adapter.pause_preview()
        else:self.adapter.stop_stream()
        if self._device_profile_id == 'offline_replay':
            self._stream_stop.set()
            self._join_stream_thread(timeout=2.0)
            self._finish_replay_recordings('回放采集已停止')
        if not self._should_collect():
            self._stream_stop.set()
            self._join_stream_thread(timeout=2.0)
        snapshot = self.adapter.status_snapshot()
        effective_status = self._effective_status(snapshot)
        with self._lock:
            self._status = effective_status
        self._on_log("info", f"推流已停止, status={self._status}")
        return response_for(request, self._status_payload())

    def _disconnect_device(self) -> None:
        self._on_log("info", "断开设备连接...")
        with self._lock:
            self._status = 'disconnected'
        self._mi_workbench.clear_signal('设备已断开')
        self._reset_contact_quality()
        self._broadcast_eeg = False
        self._stream_stop.set()
        self._local_ssvep.clear()
        self.adapter.close()
        self._join_stream_thread(timeout=2.0)
        self._finish_replay_recordings('设备已断开，录制已结束')
        with self._lock:
            self._status = 'disconnected'
            self._error = None

    def _join_stream_thread(self, timeout: float) -> None:
        thread = self._stream_thread
        if thread is None:
            return
        if thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                self._on_log("warn", f"推流线程未在 {timeout} 秒内退出")
                return
        self._stream_thread = None

    def _ensure_stream_thread(self) -> None:
        if self._stream_thread is not None and self._stream_thread.is_alive():
            self._on_log("info", "推流线程已在运行，等待其结束...")
            self._stream_thread.join(timeout=2.0)
            if self._stream_thread.is_alive():
                raise RuntimeError('旧采集线程仍在等待设备，不能创建第二个读取线程；请断开设备后重连')
            else:
                self._on_log("info", "旧推流线程已结束")
        self._stream_stop.clear()
        self._stream_thread = threading.Thread(target=self._stream_loop, daemon=True)
        self._stream_thread.start()
        self._on_log("info", "推流线程已启动")

    # 不可恢复的错误关键字，遇到这些错误直接终止推流
    _FATAL_ERROR_KEYWORDS = ('device is not connected', 'RuntimeError')

    # 可恢复错误的最大连续重试次数
    _MAX_CONSECUTIVE_ERRORS = 10

    # 连接重置错误（Windows WSAECONNRESET = 10054）
    _CONNRESET_ERRORS = ('10054', 'Connection reset', '远程主机强迫关闭')

    def _is_fatal_error(self, error: Exception) -> bool:
        """判断异常是否为不可恢复的致命错误."""
        msg = str(error)
        return isinstance(error, (ConnectionError, NeuracleProtocolError)) or any(kw in msg for kw in self._FATAL_ERROR_KEYWORDS)

    def _is_connreset_error(self, error: Exception) -> bool:
        """判断是否为连接重置错误，需要重新建立连接."""
        msg = str(error)
        return any(kw in msg for kw in self._CONNRESET_ERRORS)

    def _stream_loop(self) -> None:
        self._on_log("info", "推流循环开始")
        try:
            status_info = self.adapter.status_snapshot()
            self._on_log("info", f"DEBUG: adapter status={status_info}")
        except Exception as e:
            self._on_log("warn", f"DEBUG: 获取状态失败: {e}")
        self._acquisition_monitor.reset()
        chunk_count = 0
        none_count = 0
        consecutive_errors = 0
        first_chunk_ready_retry_used = False
        while not self._stream_stop.is_set():
            try:
                # 提示：SDK 的 read_chunk 在没有数据时是阻塞的
                if chunk_count % 10 == 0:
                    self._on_log("debug", f"准备调用 SDK read_chunk, 已累计读取 {chunk_count} 个块")

                previous_loops = self.adapter.status_snapshot().get('replay', {}).get('loops', 0) if self._device_profile_id == 'offline_replay' else 0
                data, timestamp = self.adapter.read_chunk()
                if self._device_profile_id == 'offline_replay' and self.adapter.loops != previous_loops and self._mi_workbench.active:
                    self._mi_workbench.pause('回放跨越文件循环边界，试次中断；恢复后重做，避免拼接污染')

                if data is None:
                    none_count += 1
                    if none_count <= 5:
                        self._on_log("warn", f"read_chunk 返回 None，第 {none_count} 次")
                    time.sleep(0.01)
                    continue
                none_count = 0
                consecutive_errors = 0
                labels, rate, _ = self._adapter_signal_profile()
                if self._device_profile_id==HRCX_ID:
                    serial=self.adapter.status_snapshot().get('huiren',{}).get('diagnostics',{})
                    self._acquisition_monitor.push(data,labels,rate,serial)
                self._local_ssvep.push(data, labels, rate)
                self._mi_workbench.push(data, labels, rate)
                self._recording_manager.write_eeg(data)
                self._persist_hardware_markers()
                self._source_samples += int(data.shape[1])
                if self._broadcast_eeg:
                    labels, rate, _ = self._adapter_signal_profile()
                    preview_data = self._preview_filter.process(data, rate)
                    frame = eeg_chunk_from_matrix(
                        self._seq,
                        preview_data,
                        sampling_rate=rate,
                        channel_labels=labels,
                        max_preview_samples=50,
                    )
                    frame['payload']['dataSource'] = self._data_source()
                    frame['payload']['sourceEndSample'] = self._source_samples
                    frame['payload']['displayFilterApplied'] = self._preview_filter.band
                    frame['payload']['displayNotchApplied'] = self._preview_filter.notch
                    frame['payload']['rawRecordingUnchanged'] = True
                    raw_display = eeg_display_frame(self._seq, preview_data, sampling_rate=rate, channel_labels=labels,
                        source_end_sample=self._source_samples, data_source=self._data_source(),
                        band=self._preview_filter.band, notch=self._preview_filter.notch)
                    with self._preview_lock:
                        self._latest_raw_display = raw_display
                        self._latest_preview = frame
                self._seq += 1
                chunk_count += 1
                if chunk_count == 1:
                    self._on_log("info", f"推流成功：读取到第 1 个数据块, seq={self._seq}, data.shape={data.shape if hasattr(data, 'shape') else 'N/A'}")
                if chunk_count % 10 == 0:
                    self._on_log("debug", f"已读取 {chunk_count} 个数据块, seq={self._seq}")
            except (HuirenDataGap, BoruienDataGap) as gap:
                if self._device_profile_id not in (HRCX_ID,'boruien_eeg32pro'):raise
                # Preview clock includes absent positions; neither records nor models cross them.
                interrupted=bool(self._recording_manager.status().get('recording') or self._mi_workbench.active)
                self._acquisition_monitor.gap(gap.missing)
                self._source_samples+=gap.missing
                self._local_ssvep.interrupt(gap.missing)
                self._preview_filter.reset()
                if self._mi_workbench.active:
                    self._mi_workbench.data_gap(gap.missing)
                    state = self._recording_manager.status()
                    if state.get('manualRecording'):
                        self._recording_manager.stop_manual()
                    for session_id in state.get('activeTrainingSessions', []):
                        if session_id != self._mi_workbench.recording_session:
                            self._recording_manager.stop_training(session_id)
                else:
                    self._mi_workbench.data_gap(gap.missing)
                    self._finish_replay_recordings('数据中断：已保存中断前录制；实时监看继续')
                self._messages.put(envelope(f'signal-gap-{self._source_samples}',None,'announce','/bci/eeg/gap',
                    dict(missingSamples=gap.missing,sourceEndSample=self._source_samples,samplingRate=self.adapter.sampling_rate,
                         reason='数据缺口，监看继续',recordingInterrupted=interrupted,recordingStatus=self._recording_manager.status(),
                         miTaskContinues=self._mi_workbench.active,miStatus=self._mi_workbench.status() if self._mi_workbench.active else None)))
                self._on_log('warning',f'脑电数据不连续，缺失 {gap.missing} 点；MI 分段录制，当前试次重做：{gap}')
                continue
            except EOFError:
                self._finish_replay_recordings('离线回放已结束，训练录制已保存')
                self._broadcast_eeg = False
                self.adapter.stop_stream()
                with self._lock:
                    self._status = 'connected'
                    self._error = None
                self._on_log('info', '离线回放到达文件末尾，录制已安全停止')
                break
            except Exception as error:
                # A commanded stop wakes blocked readers; it is not a device fault.
                if self._stream_stop.is_set():
                    break
                if self._device_profile_id == 'neuracle_neusenw':
                    self._broadcast_eeg = False
                    self._mi_workbench.clear_signal('Collect 已断开')
                    self._local_ssvep.clear()
                    self.adapter.disconnect()
                    with self._lock:
                        self._status = 'error'
                        self._error = str(error)
                    self._on_log('error', 'Collect 断流，已结束本次连续采集：' + str(error))
                    break
                if self._device_profile_id == 'offline_replay':
                    self._broadcast_eeg = False
                    self.adapter.stop_stream()
                    self._finish_replay_recordings('回放异常：' + str(error))
                    with self._lock:
                        self._status = 'error'
                        self._error = str(error)
                    self._on_log('error', '回放异常，测试录制已停止：' + str(error))
                    break
                consecutive_errors += 1
                error_msg = str(error)

                # 致命错误：直接终止推流
                if self._is_fatal_error(error):
                    self._on_log("error", f"推流循环遇到致命错误: {error}")
                    with self._lock:
                        self._status = 'error'
                        self._error = error_msg
                    self._messages.put(
                        envelope(
                            f'py-device-error-{int(time.time() * 1000)}',
                            None,
                            'announce',
                            '/bci/device/error',
                            self._status_payload(),
                        )
                    )
                    self._messages.put(
                        envelope(
                            f'py-device-status-{int(time.time() * 1000)}',
                            None,
                            'announce',
                            '/bci/device/status_changed',
                            self._status_payload(),
                        )
                    )
                    break

                # 连接重置错误（10054）：首次读取失败时，等待后重试
                if self._is_connreset_error(error) and chunk_count == 0:
                    self._on_log("warn", f"推流首次读取遭遇连接重置，等待后重试...")
                    time.sleep(0.1)

                if chunk_count == 0 and not first_chunk_ready_retry_used:
                    first_chunk_ready_retry_used = True
                    ensure_ready = getattr(self.adapter, 'ensure_ready', None)
                    if callable(ensure_ready):
                        self._on_log("warn", "推流首帧读取失败，重新唤醒设备后重试一次")
                        try:
                            ensure_ready()
                            time.sleep(0.1)
                            continue
                        except Exception as ready_error:
                            self._on_log("error", f"设备重新唤醒失败: {ready_error}")

                # 可恢复错误：重试而非直接退出
                if consecutive_errors <= 3:
                    self._on_log("warn", f"推流读取异常 (第 {consecutive_errors} 次)，将重试: {error}")
                elif consecutive_errors % 10 == 0:
                    self._on_log("error", f"推流持续异常 (已连续 {consecutive_errors} 次): {error}")

                if consecutive_errors >= self._MAX_CONSECUTIVE_ERRORS:
                    self._on_log("error", f"连续 {consecutive_errors} 次可恢复异常，终止推流")
                    with self._lock:
                        self._status = 'error'
                        self._error = error_msg
                    break

                time.sleep(0.1)
        self._broadcast_eeg = False
        self._local_ssvep.clear()
        self.adapter.stop_stream()
        with self._lock:
            if self._status not in ('disconnected', 'connecting', 'error'):
                self._status = 'connected' if self.adapter.status_snapshot().get('status') == 'connected' else 'disconnected'
        try:
            self._finish_replay_recordings('采集线程已结束，录制已结束')
        except Exception as error:
            with self._lock:
                self._status = 'error'
                self._error = '录制收尾失败：' + str(error)
            self._on_log('error', self._error)
        self._contact_snapshot = None
        self._contact_streak = 0
        self._contact_last_pass_at = None
        self._external_contact_verified = False
        self._diagnostic_preview = False
        self._on_log("info", f"推流循环结束, 共读取 {chunk_count} 个数据块")
        self._messages.put(envelope('py-stream-ended', None, 'announce', '/bci/device/status_changed', self._status_payload()))

    def _persist_hardware_markers(self) -> None:
        drain = getattr(self.adapter, 'drain_hardware_markers', None)
        if not callable(drain):
            return
        now_ms = int(time.time() * 1000)
        for marker in drain():
            rate = int(marker.get('samplingRate') or 1)
            chunk_samples = int(marker.get('chunkSamples') or 0)
            offset_samples = int(marker.get('offsetSamples') or 0)
            marker_at = int(marker.get('markerAt') or (now_ms - int((chunk_samples - offset_samples) * 1000 / rate)))
            value = int(marker.get('value') or 0)
            payload = {
                'markerType': 'HARDWARE_TRIGGER',
                'markerLabel': f'TRG:{value}',
                'markerAt': marker_at,
                'trigger': value,
                'timingBasis': marker.get('timingBasis','received_sample_clock'),
                'source': marker.get('source','neuracle_trigger_channel'),
                'meta': marker.get('meta',{}),
            }
            self._recording_manager.write_marker(marker_at, f'TRG:{value}', payload)
            self._messages.put(envelope(
                f'py-hardware-marker-{marker_at}-{value}',
                None,
                'announce',
                '/bci/marker/hardware',
                payload,
            ))

    def _device_events(self, path: str) -> List[Dict[str, Any]]:
        payload = self._status_payload()
        return [
            envelope(
                f"py-{path.split('/')[-1]}-{int(time.time() * 1000)}",
                None,
                'announce',
                path,
                payload,
            )
        ]

    def _handle_classification_run(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """处理 SSVEP 分类请求."""
        self._on_log("info", "处理 /bci/classification/run 请求")
        result = self._run_ssvep_classification(request)
        if result is None:
            return error_for(request, 'CLASSIFICATION_NOT_FINISHED', '分类未完成')
        return response_for(request, {'result': result})

    def _handle_xr_ssvep_classify(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if request.get('payload', {}).get('engine') == 'project1_online_tdca':
            try:
                if self._stream_thread is None or not self._stream_thread.is_alive():
                    raise RuntimeError('请先开始实时 EEG 采集；当前没有活动数据流')
                self._local_ssvep.source = self._data_source()
                self._local_ssvep.quality_audit = self._contact_quality_audit()
                return response_for(request, self._local_ssvep.classify(request.get('payload', {}), self._stream_stop))
            except Exception as error:
                self._on_log('error', f'项目1 SSVEP 分类失败: {error}')
                return error_for(request, 'LOCAL_SSVEP_FAILED', str(error))
        result = self._run_ssvep_classification(request)
        self._on_log("info", f"/xr/ssvep/classify 响应 result={0 if result is None else result}")
        if result is None:
            return response_for(request, {'result': 0})
        return response_for(request, {'result': result})

    def _handle_xr_mi_classify(self, request: Dict[str, Any]) -> Dict[str, Any]:
        result = self._run_mi_classification(request)
        if result is None:
            return response_for(request, {'result': 0})
        return response_for(request, {'result': result})

    def _run_ssvep_classification(self, request: Dict[str, Any]) -> Optional[int]:
        try:
            self._require_contact_ready()
        except RuntimeError:
            return 0
        payload = request.get('payload', {})
        freqs = payload.get('freqs', [8.0, 9.0])
        window_time = payload.get('window_time', 3.0)

        for attempt in range(2):
            try:
                self.adapter.configure_ssvep(freqs, window_time)
                self._ensure_connected()
                self.adapter.set_algorithm("SSVEP", [])
                self._on_log("info", f"启动 SSVEP 分类, freqs={freqs}, window_time={window_time}")
                self.adapter.start_classify()
                if self.adapter.is_classify_finished():
                    result = self.adapter.get_classify_result()
                    if result is not None:
                        labels, rate, _ = self._adapter_signal_profile()
                        request['_computedInputUsage'] = input_usage(request['id'], 'SSVEP', len(labels), rate, round(window_time*rate), self._data_source())
                    self._on_log("info", f"分类完成, result={result}")
                    return result
                return None
            except Exception as e:
                if attempt == 0 and self._is_connreset_error(e):
                    self._on_log("warn", f"SSVEP 分类遇到连接重置，准备重连后重试: {e}")
                    self._disconnect_device()
                    continue
                self._on_log("error", f"SSVEP 分类失败: {e}")
                return 0
        return 0

    def _run_mi_classification(self, request: Dict[str, Any]) -> Optional[int]:
        payload = request.get('payload', {})
        window_time = payload.get('windowTime', 4.0)
        try:
            self._require_contact_ready()
            if model_path := payload.get('modelPath'):
                self.adapter.configure_mi(model_path, window_time)
                self.adapter.set_algorithm("MI", [])
            self._ensure_connected()
            self._on_log("info", f"启动 MI 分类, window_time={window_time}")
            self.adapter.start_classify()
            if self.adapter.is_classify_finished():
                result = self.adapter.get_classify_result()
                if result is not None:
                    labels, rate, _ = self._adapter_signal_profile()
                    request['_computedInputUsage'] = input_usage(request['id'], 'MI', len(labels), rate, round(window_time*rate), self._data_source())
                self._on_log("info", f"MI 分类完成, result={result}")
                return result
            return None
        except Exception as e:
            self._on_log("error", f"MI 分类失败: {e}")
            return 0

    def _status_payload(self) -> Dict[str, Any]:
        snapshot = self.adapter.status_snapshot()
        if self._contact_profile()==HRCX_ID and self._contact_snapshot:
            self._contact_snapshot=self.adapter.contact_snapshot()
        status = self._effective_status(snapshot)
        return {
            'huiren': snapshot.get('huiren'),
            'boruien': snapshot.get('boruien'),
            'channelMapping':snapshot.get('channelMapping'),
            'status': status,
            'connected': status in {'connected', 'streaming'},
            'streaming': status == 'streaming',
            'error': self._error,
            'clientIp': snapshot.get('clientIp'),
            'sdkVersion': snapshot.get('sdkVersion'),
            'streamFormat': snapshot.get('streamFormat'),
            'dataValidated': snapshot.get('dataValidated'),
            'streamHeader': snapshot.get('streamHeader'),
            'receivedSamples': snapshot.get('receivedSamples'),
            'sdkPendingOperation': snapshot.get('sdkPendingOperation', False),
            'contactReadFaulted': snapshot.get('contactReadFaulted', False),
            'diagnosticPreview': self._diagnostic_preview,
            'contactOverride': dict(self._contact_override),
            'displayFilter': self._preview_filter.status(self._adapter_signal_profile()[1]),
            'sdkUpdatedAt': snapshot.get('sdkUpdatedAt'),
            'sdkPath': snapshot.get('sdkPath'),
            'deviceProfileId': snapshot.get('deviceProfileId', self._device_profile_id),
            'deviceName': snapshot.get('deviceName'),
            'deviceConfig': dict(self._device_config),
            'samplingRate': snapshot.get('samplingRate', self._adapter_signal_profile()[1]),
            'channelCount': snapshot.get('channelCount', len(self._adapter_signal_profile()[0])),
            'channelLabels': snapshot.get('channelLabels', self._adapter_signal_profile()[0]),
            'streamChannelCount': snapshot.get('streamChannelCount', len(self._adapter_signal_profile()[0])),
            'capabilities': snapshot.get('capabilities', {}),
            'contactQuality': self._contact_snapshot,
            'contactPolicy': self._contact_policy,
            'externalContactVerified': self._external_contact_verified,
            'externalContactModeExited': self._external_contact_mode_exited,
            'dataSource': self._data_source(),
            'replay': snapshot.get('replay'),
            'recordingStatus': self._recording_manager.status(),
        }
