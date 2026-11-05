import unittest
import time
from typing import List

import numpy as np

from bci_py.device_adapter import DeviceAdapter


class FakeAcquisition:
    """模拟 SDK 接口."""

    def __init__(self) -> None:
        self.client_ip = '127.0.0.1'
        self.calls: list[tuple[str, object]] = []
        self._connected = False
        self._algorithm = None
        self._classify_started = False
        self._classify_finished = False
        self._classify_result = 0
        self.daq = type('Daq', (), {'client_ip': '127.0.0.1'})()

    def set_algorithm(self, param: dict) -> None:
        self._algorithm = param
        self.calls.append(('set_algorithm', param))

    def connect_device(self) -> None:
        self._connected = True
        self.calls.append(('connect_device', None))

    def disconnect_device(self) -> None:
        self._connected = False
        self.calls.append(('disconnect_device', None))

    def is_device_connect(self) -> bool:
        return self._connected

    def read_device_data(self, point_num: int) -> np.ndarray:
        self.calls.append(('read_device_data', point_num))
        return np.zeros((32, point_num), dtype=np.float64)

    def start_classify(self) -> None:
        self._classify_started = True
        self._classify_finished = True
        self._classify_result = 1
        self.calls.append(('start_classify', None))

    def train_mi_model(self, data_path: str, save_path: object = None) -> None:
        self.calls.append(('train_mi_model', (data_path, save_path)))

    def is_algorithm_finished(self) -> bool:
        if self._classify_started and not self._classify_finished:
            self._classify_finished = True
            self._classify_result = 1
        return self._classify_finished

    def get_algorithm_output(self) -> int:
        return self._classify_result

    def get_device_impedance(self) -> List[float]:
        return [10.0] * 32


class HangingAcquisition(FakeAcquisition):
    def connect_device(self) -> None:
        import time
        time.sleep(0.05)


class DeviceAdapterTests(unittest.TestCase):
    def test_connect_does_not_wake_device(self) -> None:
        udp_calls: list[tuple[bytes, str, int]] = []
        sleep_calls: list[float] = []
        adapter = DeviceAdapter(
            sdk=FakeAcquisition(),
            udp_sender=lambda payload, host, port: udp_calls.append((payload, host, port)),
            sleep_fn=lambda seconds: sleep_calls.append(seconds),
        )

        adapter.connect()

        self.assertEqual(udp_calls, [])
        self.assertEqual(sleep_calls, [])

    def test_connect_and_start_stream_marks_streaming(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())

        adapter.connect()
        adapter.start_stream()

        self.assertEqual(adapter.status_snapshot()['status'], 'connected')
        self.assertTrue(adapter.status_snapshot()['streaming'])

    def test_close_stops_stream_and_disconnects(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())

        adapter.connect()
        adapter.start_stream()
        adapter.close()

        self.assertEqual(adapter.status_snapshot()['status'], 'disconnected')
        self.assertIsNone(adapter.client_ip)

    def test_read_chunk_returns_data_and_generated_timestamp(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.connect()

        data, timestamp = adapter.read_chunk(100)
        self.assertEqual(data.shape, (32, 100))
        self.assertEqual(timestamp.shape, (100,))
        np.testing.assert_array_equal(timestamp, np.arange(100, dtype=np.float64))

    def test_set_marker(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.connect()

        adapter.set_marker(0)
        adapter.set_marker(1)

        self.assertEqual(len(adapter._sdk.calls), 1)  # connect_device only

    def test_read_chunk_auto_connects_when_needed(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())

        data, timestamp = adapter.read_chunk(64)

        self.assertEqual(data.shape, (32, 64))
        self.assertEqual(timestamp.shape, (64,))
        self.assertEqual(adapter._sdk.calls[0], ('connect_device', None))

    def test_start_classify_auto_connects_when_needed(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.set_algorithm("SSVEP", [])

        adapter.start_classify()

        self.assertEqual(adapter._sdk.calls[0], ('set_algorithm', {'algorithm': 'SSVEP', 'freqs': [8.0, 9.0], 'window_time': 3.0, 'sampling_rate': 2000}))
        self.assertEqual(adapter._sdk.calls[1], ('connect_device', None))
        self.assertEqual(adapter._sdk.calls[2], ('start_classify', None))

    def test_start_stream_auto_connects_when_needed(self) -> None:
        udp_calls: list[tuple[bytes, str, int]] = []
        sleep_calls: list[float] = []
        adapter = DeviceAdapter(
            sdk=FakeAcquisition(),
            udp_sender=lambda payload, host, port: udp_calls.append((payload, host, port)),
            sleep_fn=lambda seconds: sleep_calls.append(seconds),
        )

        adapter.start_stream()

        self.assertEqual(adapter._sdk.calls[0], ('connect_device', None))
        self.assertEqual(udp_calls, [(bytes([0xbb, 0x66, 0x01]), '127.0.0.1', 8080)])
        self.assertEqual(sleep_calls, [1.0])

    def test_connect_timeout_error_mentions_eight_seconds(self) -> None:
        adapter = DeviceAdapter(sdk=HangingAcquisition())
        adapter.CONNECT_TIMEOUT_SEC = 0.01

        with self.assertRaises(TimeoutError) as ctx:
            adapter.connect()

        self.assertIn('连接超时（0.01秒）', str(ctx.exception))

    def test_get_impedance_auto_connects_when_needed(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())

        impedance = adapter.get_impedance()

        self.assertEqual(len(impedance), 32)
        self.assertEqual(adapter._sdk.calls[0], ('connect_device', None))

    def test_train_model_auto_connects_when_needed(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())

        adapter.train_model("/path/to/data.bdf")

        self.assertEqual(adapter._sdk.calls[0], ('connect_device', None))
        self.assertEqual(
            adapter._sdk.calls[1],
            ('train_mi_model', ("/path/to/data.bdf", None)),
        )

    def test_classify(self) -> None:
        udp_calls: list[tuple[bytes, str, int]] = []
        sleep_calls: list[float] = []
        adapter = DeviceAdapter(
            sdk=FakeAcquisition(),
            udp_sender=lambda payload, host, port: udp_calls.append((payload, host, port)),
            sleep_fn=lambda seconds: sleep_calls.append(seconds),
        )
        adapter.set_algorithm("CSP_LDA", ["C3", "Cz", "C4"])
        adapter.connect()
        adapter.start_classify()

        self.assertTrue(adapter.is_classify_finished())
        self.assertEqual(adapter.get_classify_result(), 1)
        self.assertEqual(udp_calls, [(bytes([0xbb, 0x66, 0x01]), '127.0.0.1', 8080)])
        self.assertEqual(sleep_calls, [1.0])

    def test_read_chunk_marks_device_recently_ready(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.connect()

        adapter.read_chunk(16)

        self.assertIsNotNone(adapter._last_data_at)

    def test_start_stream_re_wakes_device_after_stale_idle_period(self) -> None:
        udp_calls: list[tuple[bytes, str, int]] = []
        sleep_calls: list[float] = []
        adapter = DeviceAdapter(
            sdk=FakeAcquisition(),
            udp_sender=lambda payload, host, port: udp_calls.append((payload, host, port)),
            sleep_fn=lambda seconds: sleep_calls.append(seconds),
        )
        adapter.connect()
        adapter.start_stream()
        adapter.read_chunk(8)
        adapter._last_data_at = time.time() - (adapter.READY_STALE_SEC + 1.0)

        adapter.start_stream()

        self.assertEqual(
            udp_calls,
            [
                (bytes([0xbb, 0x66, 0x01]), '127.0.0.1', 8080),
                (bytes([0xbb, 0x66, 0x01]), '127.0.0.1', 8080),
            ],
        )
        self.assertEqual(sleep_calls, [1.0, 1.0])

    def test_get_impedance(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.connect()

        impedance = adapter.get_impedance()
        self.assertEqual(len(impedance), 32)

    def test_train_model(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.connect()

        adapter.train_model("/path/to/data.bdf")
        self.assertEqual(len(adapter._sdk.calls), 2)  # connect_device, train_mi_model
        self.assertEqual(
            adapter._sdk.calls[1],
            ('train_mi_model', ("/path/to/data.bdf", None)),
        )

    def test_train_model_with_save_path(self) -> None:
        adapter = DeviceAdapter(sdk=FakeAcquisition())
        adapter.connect()

        adapter.train_model("/path/to/data.bdf", "/tmp/user01_mi")
        self.assertEqual(
            adapter._sdk.calls[1],
            ('train_mi_model', ("/path/to/data.bdf", "/tmp/user01_mi")),
        )

    def test_metadata_log_only_emits_once_when_sdk_version_is_none(self) -> None:
        logs: list[tuple[str, str]] = []
        adapter = DeviceAdapter(sdk=FakeAcquisition(), log_fn=lambda level, msg: logs.append((level, msg)))

        adapter._ensure_sdk_instance()
        adapter._ensure_sdk_instance()

        created_logs = [message for level, message in logs if "SDK 实例已创建" in message]
        self.assertEqual(len(created_logs), 1)


if __name__ == '__main__':
    unittest.main()
