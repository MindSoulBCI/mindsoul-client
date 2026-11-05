import unittest

from bci_xrdemo.commands import CommandExecutor
from bci_xrdemo.protocol import Framing, Message, announce_message, error_response, response_message
from bci_xrdemo.session import SessionManager


class UnifiedProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_announce_uses_unified_envelope(self):
        message = announce_message(
            "xr-001-1000",
            "xr",
            "core",
            "/xr/discovery/announce",
            {
                "deviceId": "xr-001",
                "model": "DemoDevice",
                "controlPort": 37888,
                "status": "idle",
            },
            ts=1000,
        )

        encoded = Framing.encode(message.to_json())
        decoded, rest = Framing.decode(encoded)
        parsed = Message.from_json(decoded)

        self.assertEqual(rest, b"")
        self.assertEqual(parsed.kind, "announce")
        self.assertEqual(parsed.path, "/xr/discovery/announce")
        self.assertEqual(parsed.payload["deviceId"], "xr-001")

    async def test_session_manager_returns_connect_response_for_valid_request(self):
        manager = SessionManager(lambda _: None)
        manager.verify_token = unittest.mock.AsyncMock(return_value=(True, ""))
        manager.activate_session = unittest.mock.AsyncMock()
        manager.auth.user_id = "1001"

        request = Message(
            id="msg-1",
            replyTo=None,
            source="core",
            target="xr",
            kind="request",
            path="/xr/session/connect",
            ts=1000,
            payload={
                "sessionId": "sess-1",
                "sessionToken": "token-1",
                "doctorId": "42",
            },
        )

        response = await manager.handle_connect(request)

        self.assertEqual(response.kind, "response")
        self.assertEqual(response.replyTo, "msg-1")
        self.assertEqual(response.path, "/xr/session/connect")
        self.assertEqual(response.payload["userId"], 1001)

    async def test_command_executor_returns_response_for_ping(self):
        sent = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = Message(
            id="cmd-1",
            replyTo=None,
            source="core",
            target="xr",
            kind="request",
            path="/sys/ping",
            ts=1000,
            payload={},
        )

        response = await executor.execute(request)

        self.assertEqual(response.kind, "response")
        self.assertEqual(response.replyTo, "cmd-1")
        self.assertEqual(response.path, "/sys/ping")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].path, "/sys/ping")

    async def test_command_executor_returns_error_for_unknown_path(self):
        sent = []

        async def capture(message: Message):
            sent.append(message)

        executor = CommandExecutor(capture)
        request = Message(
            id="cmd-2",
            replyTo=None,
            source="core",
            target="xr",
            kind="request",
            path="/xr/unknown/path",
            ts=1000,
            payload={},
        )

        response = await executor.execute(request)

        self.assertEqual(response.kind, "error")
        self.assertEqual(response.replyTo, "cmd-2")
        self.assertEqual(response.path, "/xr/unknown/path")


class ProtocolHelperTests(unittest.TestCase):
    def test_response_helpers_use_unified_shape(self):
        request = Message(
            id="msg-1",
            replyTo=None,
            source="core",
            target="xr",
            kind="request",
            path="/sys/ping",
            ts=1000,
            payload={},
        )

        response = response_message(request, {})
        error = error_response(request, "XR_ERROR", "failed")

        self.assertEqual(response.kind, "response")
        self.assertEqual(response.replyTo, "msg-1")
        self.assertEqual(error.kind, "error")
        self.assertEqual(error.payload["code"], "XR_ERROR")


if __name__ == "__main__":
    unittest.main()
