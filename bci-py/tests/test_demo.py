import unittest

from bci_py.handlers import handle_request


class DemoTests(unittest.TestCase):
    def test_handle_request_returns_delayed_random_classification_response(self) -> None:
        sleep_calls = []
        uniform_values = iter([1.25, 0.81])
        randint_values = iter([12, 19, 27, 31, 15, 22])

        response, outgoing, should_stop = handle_request(
            {"id": "req-1", "path": "/bci/classification/run"},
            sleep_fn=sleep_calls.append,
            choice_fn=lambda labels: "right",
            uniform_fn=lambda start, end: next(uniform_values),
            randint_fn=lambda start, end: next(randint_values),
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/bci/classification/run")
        self.assertEqual(sleep_calls, [1.25])
        self.assertEqual(response["payload"]["label"], "right")
        self.assertEqual(response["payload"]["score"], 0.81)
        self.assertEqual(response["payload"]["samples"], [12, 19, 27, 31, 15, 22])

    def test_handle_request_stops_stream_on_stream_stop(self) -> None:
        response, outgoing, should_stop = handle_request(
            {"id": "req-2", "path": "/bci/stream/stop"}
        )

        self.assertTrue(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/bci/stream/stop")

    def test_handle_request_acknowledges_stream_start(self) -> None:
        response, outgoing, should_stop = handle_request(
            {"id": "req-2a", "path": "/bci/stream/start"}
        )

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "response")
        self.assertEqual(response["path"], "/bci/stream/start")

    def test_handle_request_returns_error_for_unknown_path(self) -> None:
        response, outgoing, should_stop = handle_request({"id": "req-3", "path": "/unknown"})

        self.assertFalse(should_stop)
        self.assertEqual(outgoing, [])
        self.assertEqual(response["kind"], "error")
        self.assertEqual(response["payload"]["code"], "UNSUPPORTED_PY_PATH")
