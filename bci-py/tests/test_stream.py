import unittest

from bci_py.stream import EEG_CHANNEL_LABELS, eeg_chunk_from_matrix, next_eeg_chunk


class FakeMatrix:
    def __init__(self, rows: list[list[int]]) -> None:
        self._rows = rows
        self.shape = (len(rows), len(rows[0]) if rows else 0)

    def tolist(self) -> list[list[int]]:
        return self._rows


class StreamTests(unittest.TestCase):
    def test_next_eeg_chunk_builds_full_resolution_demo_payload(self) -> None:
        message = next_eeg_chunk(3)

        self.assertEqual(message["kind"], "request")
        self.assertEqual(message["path"], "/bci/eeg/push")
        self.assertEqual(message["payload"]["seq"], 3)
        self.assertEqual(message["payload"]["samplingRate"], 2000)
        self.assertEqual(message["payload"]["channelCount"], 32)
        self.assertEqual(message["payload"]["sampleCount"], 1000)
        self.assertEqual(message["payload"]["shape"], [32, 1000])
        self.assertEqual(message["payload"]["channelLabels"], list(EEG_CHANNEL_LABELS))
        self.assertEqual(len(message["payload"]["data"]), 32)
        self.assertEqual(len(message["payload"]["data"][0]), 1000)

    def test_eeg_chunk_from_matrix_builds_real_payload(self) -> None:
        matrix = FakeMatrix([[1, 2, 3], [4, 5, 6]])

        message = eeg_chunk_from_matrix(7, matrix)

        self.assertEqual(message["kind"], "request")
        self.assertEqual(message["path"], "/bci/eeg/push")
        self.assertEqual(message["payload"]["seq"], 7)
        self.assertEqual(message["payload"]["samplingRate"], 2000)
        self.assertEqual(message["payload"]["channelCount"], 2)
        self.assertEqual(message["payload"]["sampleCount"], 3)
        self.assertEqual(message["payload"]["shape"], [2, 3])
        self.assertEqual(message["payload"]["data"], [[1, 2, 3], [4, 5, 6]])
        self.assertEqual(message["payload"]["channelLabels"], list(EEG_CHANNEL_LABELS[:2]))
