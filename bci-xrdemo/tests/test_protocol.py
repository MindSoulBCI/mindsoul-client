import unittest

from bci_xrdemo.protocol import (
    Framing,
    Message,
    announce_message,
    error_response,
    request_message,
    response_message,
)


class ProtocolTests(unittest.TestCase):
    def test_request_round_trip(self):
        msg = request_message(
            message_id="req-1",
            source="xr",
            target="core",
            path="/xr/result/set",
            payload={"label": "left"},
        )

        encoded = Framing.encode(msg.to_json())
        decoded, rest = Framing.decode(encoded)
        msg2 = Message.from_json(decoded)

        self.assertEqual(rest, b"")
        self.assertEqual(msg2.kind, "request")
        self.assertEqual(msg2.path, "/xr/result/set")
        self.assertEqual(msg2.payload["label"], "left")

    def test_announce_message_shape(self):
        msg = announce_message(
            message_id="announce-1",
            source="xr",
            target="core",
            path="/xr/discovery/announce",
            payload={
                "deviceId": "xr-1",
                "model": "DemoDevice",
                "controlPort": 37888,
                "status": "idle",
            },
        )

        self.assertEqual(msg.kind, "announce")
        self.assertEqual(msg.path, "/xr/discovery/announce")

    def test_response_and_error_keep_original_path(self):
        request = request_message(
            message_id="req-2",
            source="core",
            target="xr",
            path="/xr/session/connect",
            payload={},
        )

        ok = response_message(request)
        err = error_response(request, code="INVALID", message="bad")

        self.assertEqual(ok.replyTo, "req-2")
        self.assertEqual(ok.path, "/xr/session/connect")
        self.assertEqual(err.kind, "error")
        self.assertEqual(err.path, "/xr/session/connect")


if __name__ == "__main__":
    unittest.main()
