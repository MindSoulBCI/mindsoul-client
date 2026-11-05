import unittest

import numpy as np

from bci_py.neuracle_adapter import NeuracleTcpAdapter


class FakeSocket:
    def __init__(self, payload: bytes):
        self.payload = bytearray(payload)
        self.connected_to = None
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def connect(self, address):
        self.connected_to = address

    def recv(self, size):
        chunk = bytes(self.payload[:size])
        del self.payload[:size]
        return chunk

    def shutdown(self, how):
        _ = how

    def close(self):
        self.closed = True


class NeuracleTcpAdapterTests(unittest.TestCase):
    def test_parses_interleaved_float32_and_trigger(self):
        frames = np.array(
            [
                [1.0, 2.0, 0.0],
                [3.0, 4.0, 7.0],
                [5.0, 6.0, 7.0],
                [7.0, 8.0, 0.0],
            ],
            dtype='<f4',
        )
        fake = FakeSocket(frames.tobytes())
        adapter = NeuracleTcpAdapter(
            host='127.0.0.1',
            port=8712,
            sampling_rate=1000,
            channel_labels=['C3', 'C4'],
            socket_factory=lambda *args: fake,
        )

        adapter.connect()
        data, timestamps = adapter.read_chunk(4)

        np.testing.assert_array_equal(data, frames[:, :2].T)
        np.testing.assert_allclose(timestamps, [0.0, 0.001, 0.002, 0.003])
        self.assertEqual(fake.connected_to, ('127.0.0.1', 8712))
        self.assertEqual(adapter.drain_hardware_markers()[0]['value'], 7)

    def test_status_reports_eeg_plus_trigger_stream_channels(self):
        fake = FakeSocket(b'')
        adapter = NeuracleTcpAdapter(
            channel_labels=['C3', 'C4'],
            socket_factory=lambda *args: fake,
        )
        adapter.connect()

        status = adapter.status_snapshot()

        self.assertEqual(status['channelCount'], 2)
        self.assertEqual(status['streamChannelCount'], 3)
        self.assertTrue(status['capabilities']['hardwareTrigger'])


if __name__ == '__main__':
    unittest.main()
