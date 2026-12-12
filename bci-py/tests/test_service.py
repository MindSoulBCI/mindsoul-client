import time
import tempfile
import unittest
import json
import os
import threading
from typing import List, Optional, Tuple

import numpy as np

from bci_py.service import RealSidecarService, build_marker_annotation
from bci_py.bdf_recorder import BdfWriter
from pathlib import Path


class FakeAdapter:
    """模拟设备适配器."""
    CONNECT_TIMEOUT_SEC = 0.2
    
    def __init__(self) -> None:
        self.connected = False
        self.streaming = False
        self.client_ip = '127.0.0.1'
        self.reads = 0
        self.classify_calls = 0
        self._algorithm_set = False
        self._ssvep_config = {}

    def configure_ssvep(self, freqs: List[float], window_time: float) -> None:
        self._ssvep_config = {"freqs": freqs, "window_time": window_time}

    def configure_mi(self, model_path: str, window_time: float) -> None:
        self._mi_config = {"model_path": model_path, "window_time": window_time}

    def set_algorithm(self, algorithm: str, channels: List[str]) -> None:
        self._algorithm_set = True

    def connect(self) -> None:
        time.sleep(0.02)
        self.connected = True

    def is_connected(self) -> bool:
        return self.connected

    def start_stream(self) -> None:
        self.streaming = True

    def read_chunk(self, point_num: int = 1000) -> Tuple[np.ndarray, np.ndarray]:
        self.reads += 1
        data = np.tile(np.arange(point_num, dtype=np.float32), (32, 1))
        timestamp = np.linspace(0.0, point_num / 2000.0, point_num, endpoint=False)
        return data, timestamp

    def stop_stream(self) -> None:
        self.streaming = False

    def disconnect(self) -> None:
        self.connected = False
        self.streaming = False

    def close(self) -> None:
        self.disconnect()

    def set_marker(self, marker_time: int) -> None:
        pass

    def start_classify(self) -> None:
        self.classify_calls += 1

    def is_classify_finished(self) -> bool:
        return True

    def get_classify_result(self) -> int:
        return 0

    def train_model(self, data_path: str, save_path: Optional[str] = None) -> None:
        self.last_train_args = (data_path, save_path)

    def get_impedance(self):
        return {f'CH{i + 1:02d}': '好' for i in range(32)}

    def status_snapshot(self):
        return {
            'status': 'connected' if self.connected else 'disconnected',
            'clientIp': self.client_ip if self.connected else None,
            'streaming': self.streaming,
            'sdkVersion': 'sim-1.0.0',
            'sdkUpdatedAt': '2026-03-27 02:30:00',
            'sdkPath': '/tmp/eeg_acquisition.cpython-39-darwin.so',
            'capabilities': {'impedance': True},
            'channelLabels': [f'CH{i + 1:02d}' for i in range(32)],
            'channelCount': 32,
            'samplingRate': 2000,
        }


class RealSidecarServiceTests(unittest.TestCase):
    def _make_service(
        self,
        *,
        adapter: Optional[FakeAdapter] = None,
        recording_base_dir: Optional[str] = None,
    ) -> RealSidecarService:
        service = RealSidecarService(adapter=adapter or FakeAdapter(), recording_base_dir=recording_base_dir)
        self.addCleanup(service._disconnect_device)
        return service

    def _wait_until(self, predicate, timeout: float = 1.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail('condition not met before timeout')


    def test_impedance_endpoint_normalizes_levels_without_bypassing_stability(self) -> None:
        service = self._make_service(adapter=FakeAdapter())
        response, _, _ = service.handle_request({'id': 'req-imp', 'path': '/bci/device/impedance'})
        self.assertEqual(response['kind'], 'response')
        summary = response['payload']['impedance']['summary']
        self.assertTrue(summary['levelsPassed'])
        self.assertFalse(summary['passed'])  # Quiet confirmation and stability are required.
        self.assertEqual(summary['good'], 32)
        self.assertEqual(summary['poor'], 0)

    def test_impedance_endpoint_blocks_when_any_channel_is_poor(self) -> None:
        adapter = FakeAdapter()
        adapter.get_impedance = lambda: {**{f'CH{i + 1:02d}': '好' for i in range(32)}, 'CH10': '差'}
        service = self._make_service(adapter=adapter)
        response, _, _ = service.handle_request({'id': 'req-imp-poor', 'path': '/bci/device/impedance'})
        summary = response['payload']['impedance']['summary']
        self.assertFalse(summary['passed'])
        self.assertEqual(summary['poor'], 1)

    def test_device_profiles_and_neuracle_configuration(self) -> None:
        service = RealSidecarService()
        self.addCleanup(service._disconnect_device)

        profiles_response, _, _ = service.handle_request(
            {'id': 'req-profiles', 'path': '/bci/device/profiles'}
        )
        configure_response, _, _ = service.handle_request(
            {
                'id': 'req-neuracle-config',
                'path': '/bci/device/configure',
                'payload': {
                    'profileId': 'neuracle_w3_parrot32',
                    'config': {
                        'host': '127.0.0.1',
                        'port': 8712,
                        'samplingRate': 2000,
                        'channelCount': 2,
                        'channelLabels': ['C3', 'C4'],
                        'triggerChannel': True,
                    },
                },
            }
        )

        self.assertEqual(len(profiles_response['payload']['profiles']), 5)
        self.assertEqual(configure_response['kind'], 'response')
        self.assertEqual(configure_response['payload']['deviceProfileId'], 'neuracle_w3_parrot32')
        self.assertEqual(configure_response['payload']['channelCount'], 2)
        self.assertEqual(configure_response['payload']['streamChannelCount'], 3)

    def test_training_recording_stop_returns_artifact_without_stopping_manual(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            service = self._make_service(adapter=FakeAdapter(), recording_base_dir=tmp_dir)

            manual_start, _, _ = service.handle_request(
                {'id': 'req-manual-start', 'path': '/bci/recording/start'}
            )
            training_start, _, _ = service.handle_request(
                {
                    'id': 'req-training-start',
                    'path': '/bci/recording/training/start',
                    'payload': {
                        'sessionId': 'train-100',
                        'paradigm': 'ssvep',
                        'trainingName': 'ssvep-calibration',
                    },
                }
            )

            data, _ = service.adapter.read_chunk()
            service._recording_manager.write_eeg(data)

            training_stop, _, _ = service.handle_request(
                {
                    'id': 'req-training-stop',
                    'path': '/bci/recording/training/stop',
                    'payload': {'sessionId': 'train-100'},
                }
            )

            self.assertTrue(manual_start['payload']['recording'])
            self.assertEqual(training_start['payload']['sessionId'], 'train-100')
            self.assertTrue(service._recording_manager.is_manual_recording())
            self.assertFalse(service._recording_manager.is_training_recording('train-100'))
            self.assertTrue(training_stop['payload']['recording'])
            self.assertEqual(training_stop['payload']['artifact']['sessionId'], 'train-100')
            self.assertEqual(training_stop['payload']['artifact']['paradigm'], 'ssvep')
            service.handle_request({'id': 'req-manual-stop', 'path': '/bci/recording/stop'})

    def test_manual_recording_start_ensures_device_connected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            response, _, _ = service.handle_request(
                {'id': 'req-manual-start-connect', 'path': '/bci/recording/start'}
            )

            self.assertEqual(response['kind'], 'response')
            self.assertTrue(adapter.connected)
            service.handle_request({'id': 'req-manual-stop-connect', 'path': '/bci/recording/stop'})

    def test_training_recording_start_ensures_device_connected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            response, _, _ = service.handle_request(
                {
                    'id': 'req-training-start-connect',
                    'path': '/bci/recording/training/start',
                    'payload': {
                        'sessionId': 'train-connect-1',
                        'paradigm': 'ssvep',
                    },
                }
            )

            self.assertEqual(response['kind'], 'response')
            self.assertTrue(adapter.connected)
            service.handle_request(
                {
                    'id': 'req-training-stop-connect',
                    'path': '/bci/recording/training/stop',
                    'payload': {'sessionId': 'train-connect-1'},
                }
            )

    def test_training_recording_start_ensures_streaming_and_writes_eeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            start_response, _, _ = service.handle_request(
                {
                    'id': 'req-training-start-streaming',
                    'path': '/bci/recording/training/start',
                    'payload': {
                        'sessionId': 'train-stream-1',
                        'paradigm': 'eeg_to_image',
                        'trainingName': 'eeg-to-image',
                    },
                }
            )

            artifact_path = start_response['payload']['filePath']
            self._wait_until(lambda: adapter.reads > 0)
            self._wait_until(lambda: os.path.getsize(artifact_path) > 8704)

            stop_response, _, _ = service.handle_request(
                {
                    'id': 'req-training-stop-streaming',
                    'path': '/bci/recording/training/stop',
                    'payload': {'sessionId': 'train-stream-1'},
                }
            )

            self.assertTrue(adapter.connected)
            self.assertFalse(adapter.streaming)
            self.assertEqual(service._status, 'connected')
            self.assertGreater(adapter.reads, 0)
            self.assertGreater(stop_response['payload']['artifact']['fileSizeBytes'], 8704)
            self.assertEqual(stop_response['payload']['artifact']['filePath'], artifact_path)
            self.assertFalse(any(message['path'] == '/bci/eeg/push' for message in service.drain_messages()))

    def test_training_recording_can_collect_without_broadcasting_eeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            start_response, _, _ = service.handle_request(
                {
                    'id': 'req-training-start-quiet',
                    'path': '/bci/recording/training/start',
                    'payload': {
                        'sessionId': 'train-quiet-1',
                        'paradigm': 'mi',
                        'trainingName': 'mi-training',
                    },
                }
            )

            artifact_path = start_response['payload']['filePath']
            self._wait_until(lambda: adapter.reads > 0)
            self._wait_until(lambda: os.path.getsize(artifact_path) > 8704)

            self.assertTrue(adapter.connected)
            self.assertFalse(adapter.streaming)
            self.assertEqual(service._status, 'connected')
            self.assertFalse(any(message['path'] == '/bci/eeg/push' for message in service.drain_messages()))
            # Windows cannot remove a temporary directory containing open BDFs.
            service._disconnect_device()

    def test_stream_stop_during_training_keeps_recording_alive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            start_response, _, _ = service.handle_request(
                {
                    'id': 'req-training-start-with-preview',
                    'path': '/bci/recording/training/start',
                    'payload': {
                        'sessionId': 'train-preview-1',
                        'paradigm': 'mi',
                    },
                }
            )

            artifact_path = start_response['payload']['filePath']
            self._wait_until(lambda: adapter.reads > 0)
            reads_before_stream = adapter.reads

            stream_response, _, _ = service.handle_request(
                {'id': 'req-stream-start-during-training', 'path': '/bci/stream/start'}
            )
            self.assertEqual(stream_response['payload']['status'], 'streaming')
            self.assertTrue(adapter.streaming)

            stop_response, _, _ = service.handle_request(
                {'id': 'req-stream-stop-during-training', 'path': '/bci/stream/stop'}
            )
            self.assertEqual(stop_response['payload']['status'], 'connected')
            self.assertFalse(adapter.streaming)

            self._wait_until(lambda: adapter.reads > reads_before_stream)
            self._wait_until(lambda: os.path.getsize(artifact_path) > 8704)

            training_stop_response, _, _ = service.handle_request(
                {
                    'id': 'req-training-stop-with-preview',
                    'path': '/bci/recording/training/stop',
                    'payload': {'sessionId': 'train-preview-1'},
                }
            )
            self.assertGreater(training_stop_response['payload']['artifact']['fileSizeBytes'], 8704)

    def test_training_recording_stop_is_idempotent_for_same_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            service.handle_request(
                {
                    'id': 'req-training-start-idempotent',
                    'path': '/bci/recording/training/start',
                    'payload': {
                        'sessionId': 'train-idempotent-1',
                        'paradigm': 'eeg_to_image',
                        'trainingName': 'eeg-to-image',
                    },
                }
            )

            first_stop, _, _ = service.handle_request(
                {
                    'id': 'req-training-stop-idempotent-1',
                    'path': '/bci/recording/training/stop',
                    'payload': {'sessionId': 'train-idempotent-1'},
                }
            )
            second_stop, _, _ = service.handle_request(
                {
                    'id': 'req-training-stop-idempotent-2',
                    'path': '/bci/recording/training/stop',
                    'payload': {'sessionId': 'train-idempotent-1'},
                }
            )

            self.assertEqual(first_stop['kind'], 'response')
            self.assertEqual(second_stop['kind'], 'response')
            self.assertEqual(
                first_stop['payload']['artifact']['filePath'],
                second_stop['payload']['artifact']['filePath'],
            )
            self.assertEqual(
                first_stop['payload']['artifact']['sessionId'],
                second_stop['payload']['artifact']['sessionId'],
            )

    def test_build_marker_annotation_keeps_structured_fields(self) -> None:
        annotation = build_marker_annotation(
            {
                'markerId': 'm-1',
                'markerType': 'char_highlight',
                'markerAt': 1000,
                'trigger': 'xr',
                'paradigm': 'eeg_to_text',
                'char': '你',
                'index': 0,
                'phase': 'start',
                'durationMs': 120,
            }
        )

        parsed = json.loads(annotation)
        self.assertEqual(parsed['type'], 'char_highlight')
        self.assertEqual(parsed['id'], 'm-1')
        self.assertEqual(parsed['char'], '你')
        self.assertEqual(parsed['index'], 0)
        self.assertEqual(parsed['phase'], 'start')
        self.assertEqual(parsed['durationMs'], 120)

    def test_build_marker_annotation_returns_plain_marker_type_for_mi_markers(self) -> None:
        annotation = build_marker_annotation(
            {
                'markerType': 'left',
                'markerAt': 1000,
            }
        )

        self.assertEqual(annotation, 'left')

    def test_mi_model_train_request_forwards_save_path(self) -> None:
        service = self._make_service(adapter=FakeAdapter())
        service.adapter.connect()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data_path = Path(directory.name) / 'train.bdf'
        writer = BdfWriter(str(data_path))
        writer.open(['C3','C4'], 1000, 1000)
        writer.write_data(np.ones((2,4000)))
        writer.close()

        response, outgoing, should_stop = service.handle_request(
            {
                'id': 'req-mi-train',
                'path': '/bci/mi/model/train',
                'payload': {
                    'dataPath': str(data_path),
                    'savePath': '/tmp/models/user01_mi',
                },
            }
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response['kind'], 'response')
        self.assertEqual(response['payload']['model_input_usage']['validSamples'],4000)
        self.assertEqual(response['payload']['model_input_usage']['channelCount'],2)
        self.assertEqual(
            service.adapter.last_train_args,
            (str(data_path), '/tmp/models/user01_mi'),
        )

    def test_device_connect_and_status_report_connected(self) -> None:
        service = self._make_service(adapter=FakeAdapter())

        response, outgoing, should_stop = service.handle_request(
            {'id': 'req-1', 'path': '/bci/device/connect'}
        )

        self._wait_until(lambda: service._status == 'connected')

        self.assertFalse(should_stop)
        self.assertEqual(response['payload']['status'], 'connecting')
        self.assertEqual(outgoing, [])

        status_response, _, _ = service.handle_request(
            {'id': 'req-2', 'path': '/bci/device/status'}
        )
        self.assertEqual(status_response['payload']['status'], 'connected')
        self.assertEqual(status_response['payload']['sdkVersion'], 'sim-1.0.0')
        self.assertEqual(status_response['payload']['sdkUpdatedAt'], '2026-03-27 02:30:00')
        self.assertEqual(
            status_response['payload']['sdkPath'],
            '/tmp/eeg_acquisition.cpython-39-darwin.so',
        )

    def test_device_connect_is_idempotent_when_already_connected(self) -> None:
        service = self._make_service(adapter=FakeAdapter())
        service.handle_request({'id': 'req-connect-first', 'path': '/bci/device/connect'})
        self._wait_until(lambda: service._status == 'connected')

        result: dict[str, object] = {}

        def run_connect_again() -> None:
            response, outgoing, should_stop = service.handle_request(
                {'id': 'req-connect-again', 'path': '/bci/device/connect'}
            )
            result['response'] = response
            result['outgoing'] = outgoing
            result['should_stop'] = should_stop

        thread = threading.Thread(target=run_connect_again)
        thread.start()
        thread.join(timeout=1.0)

        self.assertFalse(thread.is_alive(), 'connect should return immediately when already connected')
        self.assertEqual(result['response']['payload']['status'], 'connected')
        self.assertEqual(result['outgoing'], [])

    def test_stream_start_emits_real_eeg_messages_and_stop_restores_connected_status(self) -> None:
        service = self._make_service(adapter=FakeAdapter())

        response, outgoing, should_stop = service.handle_request(
            {'id': 'req-3', 'path': '/bci/stream/start'}
        )

        self.assertFalse(should_stop)
        self.assertEqual(response['payload']['status'], 'streaming')
        self.assertEqual(outgoing, [])
        self.assertTrue(service.adapter.streaming)

        self._wait_until(lambda: service._seq > 0)
        drained = service.drain_messages()
        self.assertTrue(any(message['path'] == '/bci/eeg/push' for message in drained))

        stop_response, stop_outgoing, stop_flag = service.handle_request(
            {'id': 'req-4', 'path': '/bci/stream/stop'}
        )
        self.assertFalse(stop_flag)
        self.assertEqual(stop_response['payload']['status'], 'connected')
        self.assertEqual(stop_outgoing[0]['path'], '/bci/device/status_changed')

    def test_stream_start_waits_for_inflight_connect_and_enters_streaming(self) -> None:
        class SlowConnectAdapter(FakeAdapter):
            def connect(self) -> None:
                time.sleep(0.05)
                super().connect()

        service = self._make_service(adapter=SlowConnectAdapter())

        connect_response, _, _ = service.handle_request(
            {'id': 'req-connect-slow', 'path': '/bci/device/connect'}
        )
        self.assertEqual(connect_response['payload']['status'], 'connecting')

        stream_response, _, _ = service.handle_request(
            {'id': 'req-stream-after-connect', 'path': '/bci/stream/start'}
        )

        self.assertEqual(stream_response['payload']['status'], 'streaming')
        self.assertTrue(stream_response['payload']['connected'])
        self.assertTrue(stream_response['payload']['streaming'])

        service.handle_request({'id': 'req-stream-stop-after-connect', 'path': '/bci/stream/stop'})

    def test_stream_loop_retries_on_recoverable_error(self) -> None:
        """推流循环遇到可恢复错误时应重试而非直接退出."""
        adapter = FakeAdapter()
        original_read = adapter.read_chunk
        call_count = 0

        def read_with_transient_error(point_num=1000):
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                raise RuntimeError('帧头校验失败')
            return original_read(point_num)

        adapter.read_chunk = read_with_transient_error
        service = self._make_service(adapter=adapter)
        service.handle_request({'id': 'req-retry', 'path': '/bci/stream/start'})

        self._wait_until(lambda: service._seq > 0, timeout=2.0)

        service.handle_request({'id': 'req-stop', 'path': '/bci/stream/stop'})
        self.assertGreater(service._seq, 0, "推流应在可恢复错误后继续工作")

    def test_stream_loop_stops_on_fatal_error(self) -> None:
        """推流循环遇到致命错误时应直接终止."""
        adapter = FakeAdapter()

        def read_with_fatal_error(point_num=1000):
            raise RuntimeError('device is not connected')

        adapter.read_chunk = read_with_fatal_error
        service = self._make_service(adapter=adapter)
        service.handle_request({'id': 'req-fatal', 'path': '/bci/stream/start'})

        deadline = time.time() + 2.0
        while time.time() < deadline:
            drained = service.drain_messages()
            if any(m.get('path') == '/bci/device/error' for m in drained):
                break
            time.sleep(0.05)

        self.assertEqual(service._status, 'error')

    def test_xr_marker_report_only_records_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            adapter = FakeAdapter()
            service = self._make_service(adapter=adapter, recording_base_dir=tmp_dir)

            response, outgoing, should_stop = service.handle_request(
                {
                    'id': 'req-marker',
                    'path': '/xr/marker/report',
                    'payload': {
                        'markerId': 'm-1',
                        'markerType': 'STIM_ONSET',
                        'markerAt': 123,
                    },
                }
            )

            self.assertFalse(should_stop)
            self.assertEqual(response['path'], '/xr/marker/report')
            self.assertEqual(outgoing, [])
            self.assertEqual(adapter.classify_calls, 0)

    def test_xr_ssvep_classify_returns_result_with_input_usage(self) -> None:
        adapter = FakeAdapter()
        service = self._make_service(adapter=adapter)

        response, outgoing, should_stop = service.handle_request(
            {
                'id': 'req-ssvep',
                'path': '/xr/ssvep/classify',
                'payload': {
                    'markerId': 'm-1',
                    'markerType': 'STIM_ONSET',
                    'markerAt': 123,
                    'freqs': [8.6, 9.6],
                    'window_time': 3.0,
                },
            }
        )

        self.assertFalse(should_stop)
        self.assertEqual(response['path'], '/xr/ssvep/classify')
        self.assertEqual(outgoing, [])
        self.assertEqual(response['payload']['result'], 0)
        self.assertGreater(response['payload']['model_input_usage']['validSamples'],0)
        self.assertEqual(response['payload']['model_input_usage']['requestId'],response['replyTo'])
        self.assertEqual(adapter.classify_calls, 1)

    def test_xr_ssvep_classify_retries_once_after_connection_reset(self) -> None:
        class ResetOnFirstClassifyAdapter(FakeAdapter):
            def __init__(self) -> None:
                super().__init__()
                self.connect_calls = 0

            def connect(self) -> None:
                self.connect_calls += 1
                super().connect()

            def start_classify(self) -> None:
                self.classify_calls += 1
                if self.classify_calls == 1:
                    self.connected = False
                    raise OSError('[WinError 10054] 远程主机强迫关闭了一个现有的连接。')

        adapter = ResetOnFirstClassifyAdapter()
        service = self._make_service(adapter=adapter)

        response, outgoing, should_stop = service.handle_request(
            {
                'id': 'req-ssvep-retry',
                'path': '/xr/ssvep/classify',
                'payload': {
                    'freqs': [8.6, 9.6],
                    'window_time': 3.0,
                },
            }
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response['payload']['result'], 0)
        self.assertGreater(response['payload']['model_input_usage']['validSamples'],0)
        self.assertEqual(response['payload']['model_input_usage']['requestId'],response['replyTo'])
        self.assertEqual(adapter.classify_calls, 2)
        self.assertEqual(adapter.connect_calls, 2)

    def test_mi_model_load_configures_algorithm(self) -> None:
        adapter = FakeAdapter()
        service = self._make_service(adapter=adapter)

        response, outgoing, should_stop = service.handle_request(
            {
                'id': 'req-mi-load',
                'path': '/bci/mi/model/load',
                'payload': {
                    'modelPath': '/tmp/models/user01_mi',
                    'windowTime': 4.0,
                },
            }
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response['payload']['modelPath'], '/tmp/models/user01_mi')
        self.assertEqual(response['payload']['loaded'], True)
        self.assertTrue(adapter._algorithm_set)

    def test_mi_classify_returns_result_with_input_usage(self) -> None:
        adapter = FakeAdapter()
        service = self._make_service(adapter=adapter)

        response, outgoing, should_stop = service.handle_request(
            {
                'id': 'req-mi-classify',
                'path': '/bci/mi/classify',
                'payload': {
                    'windowTime': 4.0,
                },
            }
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response['payload']['result'], 0)
        self.assertGreater(response['payload']['model_input_usage']['validSamples'],0)
        self.assertEqual(response['payload']['model_input_usage']['requestId'],response['replyTo'])
        self.assertEqual(adapter.classify_calls, 1)

    def test_device_disconnect_reports_disconnected(self) -> None:
        service = self._make_service(adapter=FakeAdapter())
        service.handle_request({'id': 'req-5', 'path': '/bci/device/connect'})

        response, outgoing, should_stop = service.handle_request(
            {'id': 'req-6', 'path': '/bci/device/disconnect'}
        )

        self.assertFalse(should_stop)
        self.assertEqual(response['payload']['status'], 'disconnected')
        self.assertEqual(outgoing[0]['path'], '/bci/device/disconnected')

    def test_device_disconnect_unblocks_blocked_collection_thread(self) -> None:
        class BlockingReadAdapter(FakeAdapter):
            def __init__(self) -> None:
                super().__init__()
                self._release = threading.Event()

            def read_chunk(self, point_num: int = 1000) -> Tuple[np.ndarray, np.ndarray]:
                self.reads += 1
                self._release.wait(timeout=5.0)
                if not self.connected:
                    raise RuntimeError('device is not connected')
                return super().read_chunk(point_num)

            def close(self) -> None:
                self.connected = False
                self.streaming = False
                self._release.set()

        service = self._make_service(adapter=BlockingReadAdapter())
        service.handle_request({'id': 'req-stream-block', 'path': '/bci/stream/start'})
        self._wait_until(lambda: service._stream_thread is not None)

        result: dict[str, object] = {}

        def run_disconnect() -> None:
            response, outgoing, should_stop = service.handle_request(
                {'id': 'req-disconnect-block', 'path': '/bci/device/disconnect'}
            )
            result['response'] = response
            result['outgoing'] = outgoing
            result['should_stop'] = should_stop

        thread = threading.Thread(target=run_disconnect)
        thread.start()
        thread.join(timeout=1.0)

        self.assertFalse(thread.is_alive(), 'disconnect should not block on a stuck read_chunk')
        self.assertEqual(result['response']['payload']['status'], 'disconnected')


if __name__ == '__main__':
    unittest.main()
