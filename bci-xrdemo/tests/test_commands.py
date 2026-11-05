import unittest

from bci_xrdemo.commands import (
    CommandExecutor,
    create_mi_classify_message,
    create_mi_prepare_message,
    create_marker_message,
    create_ssvep_classify_message,
)
from bci_xrdemo.protocol import Message, request_message


class CommandExecutorTests(unittest.IsolatedAsyncioTestCase):
    async def test_ping_emits_response(self):
        sent: list[Message] = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = request_message(
            message_id="req-1",
            source="core",
            target="xr",
            path="/sys/ping",
            payload={},
        )

        result = await executor.execute(request)

        self.assertEqual(result.kind, "response")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].kind, "response")
        self.assertEqual(sent[0].path, "/sys/ping")

    async def test_result_set_emits_response(self):
        sent: list[Message] = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = request_message(
            message_id="req-2",
            source="core",
            target="xr",
            path="/xr/result/set",
            payload={"label": "left", "score": 0.93},
        )

        result = await executor.execute(request)

        self.assertEqual(result.kind, "response")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].path, "/xr/result/set")

    async def test_eeg_preview_emits_response(self):
        sent: list[Message] = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = request_message(
            message_id="req-3",
            source="core",
            target="xr",
            path="/bci/eeg/preview",
            payload={
                "samplingRate": 100,
                "channelCount": 32,
                "sampleCount": 50,
                "shape": [32, 50],
                "data": [[1, 2], [3, 4]],
                "channelLabels": ["FP2", "AF2"],
            },
        )

        result = await executor.execute(request)

        self.assertEqual(result.kind, "response")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].path, "/bci/eeg/preview")

    async def test_eeg_to_text_start_emits_response(self):
        sent: list[Message] = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = request_message(
            message_id="req-4",
            source="core",
            target="xr",
            path="/xr/eeg-to-text/start",
            payload={
                "sessionId": "eeg-1",
                "trainingName": "eeg-to-text",
            },
        )

        result = await executor.execute(request)

        self.assertEqual(result.kind, "response")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].path, "/xr/eeg-to-text/start")
        self.assertEqual(sent[0].payload["sessionId"], "eeg-1")
        self.assertIn("startedAt", sent[0].payload)

    async def test_eeg_to_text_stop_emits_response(self):
        sent: list[Message] = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = request_message(
            message_id="req-5",
            source="core",
            target="xr",
            path="/xr/eeg-to-text/stop",
            payload={"sessionId": "eeg-1"},
        )

        result = await executor.execute(request)

        self.assertEqual(result.kind, "response")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].path, "/xr/eeg-to-text/stop")
        self.assertEqual(sent[0].payload["sessionId"], "eeg-1")
        self.assertEqual(sent[0].payload["trainingName"], "eeg-to-text")
        self.assertIn("result", sent[0].payload)

    def test_create_marker_message_supports_extra_fields(self):
        marker = create_marker_message(
            "char_highlight",
            "xr",
            {
                "paradigm": "eeg_to_text",
                "char": "你",
                "index": 0,
                "phase": "start",
                "text": "你好",
                "trialId": "trial-1",
            },
        )

        self.assertEqual(marker.path, "/xr/marker/report")
        self.assertEqual(marker.payload["markerType"], "char_highlight")
        self.assertEqual(marker.payload["paradigm"], "eeg_to_text")
        self.assertEqual(marker.payload["char"], "你")
        self.assertEqual(marker.payload["phase"], "start")
        self.assertEqual(marker.payload["text"], "你好")

    def test_create_ssvep_classify_message_uses_dedicated_path(self):
        message = create_ssvep_classify_message(
            marker_type="STIM_ONSET",
            freqs=[8.6, 9.6],
            window_time=3.0,
            extra_payload={"markerId": "m-1"},
        )

        self.assertEqual(message.path, "/xr/ssvep/classify")
        self.assertEqual(message.payload["markerType"], "STIM_ONSET")
        self.assertEqual(message.payload["freqs"], [8.6, 9.6])
        self.assertEqual(message.payload["window_time"], 3.0)
        self.assertEqual(message.payload["actualTarget"], 0)
        self.assertEqual(message.payload["markerId"], "m-1")

    def test_create_mi_prepare_message_uses_dedicated_path(self):
        message = create_mi_prepare_message("mi-predict-1")

        self.assertEqual(message.path, "/xr/mi/prepare")
        self.assertEqual(message.payload["sessionId"], "mi-predict-1")

    def test_create_mi_classify_message_uses_dedicated_path(self):
        message = create_mi_classify_message("mi-predict-1", window_time=4.0, actual_target=1)

        self.assertEqual(message.path, "/xr/mi/classify")
        self.assertEqual(message.payload["sessionId"], "mi-predict-1")
        self.assertEqual(message.payload["windowTime"], 4.0)
        self.assertEqual(message.payload["actualTarget"], 1)


if __name__ == "__main__":
    unittest.main()
