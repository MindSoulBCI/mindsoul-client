import unittest

from bci_py.handlers import handle_request


class HandlerTests(unittest.TestCase):
    def test_handle_ping_returns_pong(self) -> None:
        response, outgoing, should_stop = handle_request({"id": "req-1", "path": "/sys/ping"})

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["payload"]["pong"], True)

    def test_handle_stream_stop_sets_stop_flag(self) -> None:
        response, outgoing, should_stop = handle_request({"id": "req-2", "path": "/bci/stream/stop"})

        self.assertTrue(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["path"], "/bci/stream/stop")

    def test_handle_stream_start_returns_response_without_outgoing_messages(self) -> None:
        response, outgoing, should_stop = handle_request({"id": "req-2a", "path": "/bci/stream/start"})

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["path"], "/bci/stream/start")

    def test_handle_xr_marker_report_only_acknowledges_marker(self) -> None:
        sleep_calls = []
        uniform_values = iter([0.75, 0.67])

        response, outgoing, should_stop = handle_request(
            {
                "id": "req-3",
                "path": "/xr/marker/report",
                "payload": {
                    "markerId": "m-1",
                    "markerType": "STIM_ONSET",
                    "markerAt": 123,
                },
            },
            sleep_fn=sleep_calls.append,
            choice_fn=lambda labels: "right",
            uniform_fn=lambda start, end: next(uniform_values),
        )

        self.assertFalse(should_stop)
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/xr/marker/report")
        self.assertEqual(sleep_calls, [])
        self.assertEqual(outgoing, [])

    def test_handle_xr_ssvep_classify_returns_result_only(self) -> None:
        sleep_calls = []
        uniform_values = iter([0.75, 0.67])

        response, outgoing, should_stop = handle_request(
            {
                "id": "req-3b",
                "path": "/xr/ssvep/classify",
                "payload": {
                    "markerId": "m-1",
                    "markerType": "STIM_ONSET",
                    "markerAt": 123,
                },
            },
            sleep_fn=sleep_calls.append,
            choice_fn=lambda labels: "right",
            uniform_fn=lambda start, end: next(uniform_values),
        )

        self.assertFalse(should_stop)
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/xr/ssvep/classify")
        self.assertEqual(sleep_calls, [0.75])
        self.assertEqual(outgoing, [])
        self.assertEqual(response["payload"], {"result": 2})

    def test_handle_device_connect_reports_connected_status(self) -> None:
        response, outgoing, should_stop = handle_request(
            {"id": "req-4", "path": "/bci/device/connect"}
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/bci/device/connect")
        self.assertEqual(response["payload"]["status"], "connected")

    def test_handle_device_status_reports_disconnected_by_default(self) -> None:
        response, outgoing, should_stop = handle_request(
            {"id": "req-5", "path": "/bci/device/status"}
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/bci/device/status")
        self.assertEqual(response["payload"]["status"], "disconnected")

    def test_handle_device_disconnect_reports_disconnected_status(self) -> None:
        response, outgoing, should_stop = handle_request(
            {"id": "req-6", "path": "/bci/device/disconnect"}
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/bci/device/disconnect")
        self.assertEqual(response["payload"]["status"], "disconnected")
