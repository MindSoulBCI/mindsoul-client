import unittest
from datetime import datetime
from unittest.mock import AsyncMock, Mock, patch

from bci_xrdemo.protocol import ConnectionState, Message

try:
    from bci_xrdemo.tui import XRApp
except ModuleNotFoundError as exc:  # pragma: no cover - optional UI dependency in CI
    XRApp = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


@unittest.skipIf(XRApp is None, f"textual unavailable: {_IMPORT_ERROR}")
class XRAppTests(unittest.TestCase):
    def test_broadcast_does_not_start_before_login(self):
        app = XRApp()
        try:
            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                started = app._ensure_broadcast_started()

            self.assertFalse(started)
            create_task.assert_not_called()
        finally:
            app.broadcaster.stop()

    def test_broadcast_starts_once_after_login(self):
        app = XRApp()
        app.session_mgr.auth.logged_in = True
        try:
            task = Mock()
            task.done.return_value = False
            created = []

            def fake_create_task(coro):
                created.append(coro)
                coro.close()
                return task

            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                create_task.side_effect = fake_create_task
                started = app._ensure_broadcast_started()
                started_again = app._ensure_broadcast_started()

            self.assertTrue(started)
            self.assertFalse(started_again)
            create_task.assert_called_once()
            self.assertEqual(len(created), 1)
        finally:
            app.broadcaster.stop()

    def test_record_udp_broadcast_time_updates_state(self):
        app = XRApp()
        try:
            ts = 1771000000123
            app._on_udp_broadcast_sent(ts)

            self.assertEqual(
                app.last_udp_broadcast_at,
                datetime.fromtimestamp(ts / 1000).strftime("%H:%M:%S"),
            )
        finally:
            app.broadcaster.stop()

    def test_eeg_preview_summary_updates_last_result_text(self):
        app = XRApp()
        try:
            message = Message(
                id="msg-1",
                replyTo=None,
                source="core",
                target="xr",
                kind="request",
                path="/bci/eeg/preview",
                payload={
                    "samplingRate": 100,
                    "channelCount": 32,
                    "sampleCount": 50,
                    "shape": [32, 50],
                    "data": [[1, 2, 3], [4, 5, 6]],
                    "channelLabels": ["FP2", "AF2", "F4"],
                },
            )

            app._update_last_eeg_preview(message)

            self.assertEqual(app.last_marker_result, "Preview: 100Hz | 32ch | FP2 | 50 pts | 32x50")
        finally:
            app.broadcaster.stop()

    def test_eeg_preview_log_message_is_summarized(self):
        app = XRApp()
        try:
            message = Message(
                id="msg-1",
                replyTo=None,
                source="core",
                target="xr",
                kind="request",
                path="/bci/eeg/preview",
                payload={
                    "seq": 7,
                    "samplingRate": 100,
                    "channelCount": 32,
                    "sampleCount": 50,
                    "shape": [32, 50],
                    "data": [[1, 2, 3, 4], [5, 6, 7, 8]],
                    "channelLabels": ["FP2", "AF2", "F4"],
                },
            )

            summary = app._summarize_eeg_preview_log(message)

            self.assertIn("/bci/eeg/preview", summary)
            self.assertIn("seq=7", summary)
            self.assertIn("100Hz", summary)
            self.assertIn("32ch", summary)
            self.assertIn("50pts", summary)
            self.assertIn("samples=[1, 2, 3", summary)
        finally:
            app.broadcaster.stop()

    def test_ssvep_classify_response_updates_last_result(self):
        app = XRApp()
        try:
            message = Message(
                id="msg-ssvep",
                replyTo="req-ssvep",
                source="core",
                target="xr",
                kind="response",
                path="/xr/ssvep/classify",
                payload={"result": 2},
            )

            app._update_last_result(message)

            self.assertEqual(app.last_marker_result, "结果: SSVEP result=2")
        finally:
            app.broadcaster.stop()

    def test_mi_prepare_response_updates_last_result(self):
        app = XRApp()
        try:
            message = Message(
                id="msg-mi-prepare",
                replyTo="req-mi-prepare",
                source="core",
                target="xr",
                kind="response",
                path="/xr/mi/prepare",
                payload={"status": "preparing", "message": "正在训练模型"},
            )

            app._update_last_result(message)

            self.assertEqual(
                app.last_marker_result,
                "结果: MI prepare status=preparing message=正在训练模型",
            )
        finally:
            app.broadcaster.stop()

    def test_mi_classify_response_updates_last_result(self):
        app = XRApp()
        try:
            message = Message(
                id="msg-mi-classify",
                replyTo="req-mi-classify",
                source="core",
                target="xr",
                kind="response",
                path="/xr/mi/classify",
                payload={"result": 2},
            )

            app._update_last_result(message)

            self.assertEqual(app.last_marker_result, "结果: MI result=2")
        finally:
            app.broadcaster.stop()

    def test_on_request_updates_result_for_ssvep_classify_response(self):
        app = XRApp()
        app.session_mgr.state = ConnectionState.ACTIVE
        app.state = ConnectionState.ACTIVE
        app.session_mgr.session = object()
        try:
            message = Message(
                id="msg-ssvep",
                replyTo="req-ssvep",
                source="core",
                target="xr",
                kind="response",
                path="/xr/ssvep/classify",
                payload={"result": 1},
            )

            import asyncio
            asyncio.run(app.on_request(message))

            self.assertEqual(app.last_marker_result, "结果: SSVEP result=1")
        finally:
            app.broadcaster.stop()

    def test_eeg_preview_logging_is_throttled_for_five_seconds(self):
        app = XRApp()
        try:
            message = Message(
                id="msg-1",
                replyTo=None,
                source="core",
                target="xr",
                kind="request",
                path="/bci/eeg/preview",
                payload={
                    "seq": 1,
                    "samplingRate": 100,
                    "channelCount": 32,
                    "sampleCount": 50,
                    "data": [[1, 2, 3, 4]],
                },
            )
            captured: list[str] = []
            app._write_log = captured.append

            with patch("bci_xrdemo.tui.time.monotonic", side_effect=[10.0, 12.0, 15.1]):
                app._log_incoming_request(message)
                app._log_incoming_request(message)
                app._log_incoming_request(message)

            self.assertEqual(len(captured), 2)
            self.assertIn("seq=1", captured[0])
            self.assertIn("seq=1", captured[1])
        finally:
            app.broadcaster.stop()

    def test_eeg_to_text_session_display_updates(self):
        app = XRApp()
        try:
            app.current_eeg_to_text_session_id = "eeg-123"
            captured: list[str] = []
            widget = Mock()
            widget.update.side_effect = captured.append

            with patch.object(app, "query_one", return_value=widget):
                app._update_eeg_to_text_session_display()

            self.assertEqual(captured, ["SessionID: eeg-123"])
        finally:
            app.broadcaster.stop()

    def test_eeg_to_text_marker_payload_contains_protocol_fields(self):
        app = XRApp()
        app.session_mgr.state = ConnectionState.ACTIVE
        app.state = ConnectionState.ACTIVE
        app.session_mgr.session = object()
        app.current_eeg_to_text_session_id = "eeg-123"
        try:
            task = Mock()

            def fake_create_task(coro):
                coro.close()
                return task

            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                create_task.side_effect = fake_create_task
                with patch.object(app, "_send_marker_task", new_callable=AsyncMock) as send_marker_task:
                    app._send_eeg_to_text_marker("char_highlight", phase="start")

            create_task.assert_called_once()
            marker = send_marker_task.call_args[0][0]
            self.assertEqual(marker.path, "/xr/marker/report")
            self.assertEqual(marker.payload["markerType"], "char_highlight")
            self.assertEqual(marker.payload["paradigm"], "eeg_to_text")
            self.assertEqual(marker.payload["sessionId"], "eeg-123")
            self.assertEqual(marker.payload["trialId"], "trial-eeg-123")
            self.assertEqual(marker.payload["char"], "你")
            self.assertEqual(marker.payload["phase"], "start")
            self.assertEqual(marker.payload["text"], "你好")
        finally:
            app.broadcaster.stop()

    def test_mi_marker_buttons_send_marker_report(self):
        app = XRApp()
        app.session_mgr.state = ConnectionState.ACTIVE
        app.state = ConnectionState.ACTIVE
        app.session_mgr.session = object()
        try:
            task = Mock()

            def fake_create_task(coro):
                coro.close()
                return task

            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                create_task.side_effect = fake_create_task
                with patch.object(app, "_send_marker_task", new_callable=AsyncMock) as send_marker_task:
                    app._send_mi_marker_type("left")

            create_task.assert_called_once()
            marker = send_marker_task.call_args[0][0]
            self.assertEqual(marker.path, "/xr/marker/report")
            self.assertEqual(marker.payload["markerType"], "left")
            self.assertEqual(marker.payload["trigger"], "manual_button")
        finally:
            app.broadcaster.stop()

    def test_ssvep_button_sends_classify_request(self):
        app = XRApp()
        app.session_mgr.state = ConnectionState.ACTIVE
        app.state = ConnectionState.ACTIVE
        app.session_mgr.session = object()
        try:
            task = Mock()

            def fake_create_task(coro):
                coro.close()
                return task

            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                create_task.side_effect = fake_create_task
                with patch.object(app, "_send_marker_task", new_callable=AsyncMock) as send_marker_task:
                    app._send_ssvep_classify()

            create_task.assert_called_once()
            request = send_marker_task.call_args[0][0]
            self.assertEqual(request.path, "/xr/ssvep/classify")
            self.assertEqual(request.payload["markerType"], "SSVEP_REQUEST")
            self.assertEqual(request.payload["freqs"], [8.6, 9.6, 10.6])
            self.assertEqual(request.payload["window_time"], 3.0)
        finally:
            app.broadcaster.stop()

    def test_mi_prepare_button_sends_prepare_request(self):
        app = XRApp()
        app.session_mgr.state = ConnectionState.ACTIVE
        app.state = ConnectionState.ACTIVE
        app.session_mgr.session = object()
        try:
            task = Mock()

            def fake_create_task(coro):
                coro.close()
                return task

            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                create_task.side_effect = fake_create_task
                with patch.object(app, "_send_marker_task", new_callable=AsyncMock) as send_marker_task:
                    app._send_mi_prepare()

            create_task.assert_called_once()
            request = send_marker_task.call_args[0][0]
            self.assertEqual(request.path, "/xr/mi/prepare")
            self.assertTrue(request.payload["sessionId"].startswith("mi-predict-"))
        finally:
            app.broadcaster.stop()

    def test_mi_classify_button_sends_classify_request(self):
        app = XRApp()
        app.session_mgr.state = ConnectionState.ACTIVE
        app.state = ConnectionState.ACTIVE
        app.session_mgr.session = object()
        app.current_mi_predict_session_id = "mi-predict-123"
        try:
            task = Mock()

            def fake_create_task(coro):
                coro.close()
                return task

            with patch("bci_xrdemo.tui.asyncio.create_task") as create_task:
                create_task.side_effect = fake_create_task
                with patch.object(app, "_send_marker_task", new_callable=AsyncMock) as send_marker_task:
                    app._send_mi_classify()

            create_task.assert_called_once()
            request = send_marker_task.call_args[0][0]
            self.assertEqual(request.path, "/xr/mi/classify")
            self.assertEqual(request.payload["sessionId"], "mi-predict-123")
            self.assertEqual(request.payload["windowTime"], 4.0)
        finally:
            app.broadcaster.stop()


if __name__ == "__main__":
    unittest.main()
