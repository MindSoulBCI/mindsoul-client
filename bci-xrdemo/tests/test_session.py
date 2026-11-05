import unittest
from unittest.mock import AsyncMock

from bci_xrdemo.protocol import request_message
from bci_xrdemo.session import SessionManager


class SessionManagerTests(unittest.IsolatedAsyncioTestCase):
    async def test_do_login_uses_supplied_credentials(self):
        manager = SessionManager(lambda _: None)
        manager.auth.login = AsyncMock(return_value=(True, "ok"))

        result = await manager.do_login("demo-user", "demo-pass")

        self.assertEqual(result, (True, "ok"))
        manager.auth.login.assert_awaited_once_with("demo-user", "demo-pass")

    async def test_handle_connect_returns_response(self):
        manager = SessionManager(lambda _: None)
        manager.verify_token = AsyncMock(return_value=(True, ""))
        manager.activate_session = AsyncMock()
        manager.auth.user_id = "1001"

        request = request_message(
            message_id="connect-1",
            source="core",
            target="xr",
            path="/xr/session/connect",
            payload={
                "sessionId": "sess-1",
                "sessionToken": "token-1",
                "doctorId": "doctor-1",
            },
        )

        response = await manager.handle_connect(request)

        self.assertEqual(response.kind, "response")
        self.assertEqual(response.path, "/xr/session/connect")
        self.assertEqual(response.payload["userId"], 1001)

    async def test_handle_connect_missing_fields_returns_error(self):
        manager = SessionManager(lambda _: None)
        request = request_message(
            message_id="connect-2",
            source="core",
            target="xr",
            path="/xr/session/connect",
            payload={},
        )

        response = await manager.handle_connect(request)

        self.assertEqual(response.kind, "error")
        self.assertEqual(response.payload["code"], "INVALID_CONNECT_PAYLOAD")


if __name__ == "__main__":
    unittest.main()
