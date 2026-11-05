import unittest

from bci_xrdemo.network import TCPHandler
from bci_xrdemo.protocol import request_message


class TCPHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_raises_when_writer_is_not_ready(self):
        handler = TCPHandler(lambda _msg: None, lambda _msg: None)
        message = request_message(
            message_id="req-1",
            source="xr",
            target="core",
            path="/xr/marker/report",
            payload={},
        )

        with self.assertRaisesRegex(RuntimeError, "writer is not ready"):
            await handler.send(message)

    async def test_dispatch_forwards_response_messages_to_callback(self):
        seen = []

        async def on_request(msg):
            seen.append(msg)

        handler = TCPHandler(lambda _msg: None, on_request)
        message = request_message(
            message_id="req-2",
            source="core",
            target="xr",
            path="/xr/ssvep/classify",
            payload={"result": 2},
        )
        message.kind = "response"

        await handler._dispatch(message)

        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].kind, "response")
        self.assertEqual(seen[0].path, "/xr/ssvep/classify")


if __name__ == "__main__":
    unittest.main()
