import unittest

from bci_py.protocol import envelope, error_for, response_for


class ProtocolTests(unittest.TestCase):
    def test_envelope_uses_py_as_source(self) -> None:
        message = envelope("msg-1", None, "request", "/sys/ping", {})

        self.assertEqual(message["source"], "py")
        self.assertEqual(message["target"], "core")
        self.assertEqual(message["path"], "/sys/ping")
        self.assertIsInstance(message["ts"], int)

    def test_response_for_reuses_request_path(self) -> None:
        request = {"id": "req-1", "path": "/bci/classification/run"}

        message = response_for(request, {"label": "left"})

        self.assertEqual(message["replyTo"], "req-1")
        self.assertEqual(message["kind"], "response")
        self.assertEqual(message["path"], "/bci/classification/run")
        self.assertEqual(message["payload"]["label"], "left")

    def test_error_for_builds_standard_error_payload(self) -> None:
        request = {"id": "req-1", "path": "/bci/stream/start"}

        message = error_for(request, "SDK_ERROR", "device disconnected")

        self.assertEqual(message["kind"], "error")
        self.assertEqual(message["payload"]["code"], "SDK_ERROR")
        self.assertEqual(message["payload"]["message"], "device disconnected")
