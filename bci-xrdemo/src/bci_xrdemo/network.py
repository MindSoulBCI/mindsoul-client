"""XR networking built on the unified protocol."""
import asyncio
import socket
import time
from typing import Awaitable, Callable, Optional

from . import config
from .protocol import Framing, Message, announce_message


class UDPBroadcaster:
    """Broadcast the latest XR discovery announce envelope."""

    def __init__(
        self,
        ip: str,
        control_port: int,
        on_broadcast_sent: Optional[Callable[[int], None]] = None,
    ):
        self.ip = ip
        self.control_port = control_port
        self.on_broadcast_sent = on_broadcast_sent
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.running = False

    async def start(self):
        self.running = True
        while self.running:
            ts = int(time.time() * 1000)
            msg = announce_message(
                message_id=f"{config.device_id()}-{ts}",
                source="xr",
                target="core",
                path="/xr/discovery/announce",
                ts=ts,
                payload={
                    "deviceId": config.device_id(),
                    "model": config.MODEL,
                    "controlPort": self.control_port,
                    "status": "idle",
                },
            )
            self.socket.sendto(
                msg.to_json(),
                (config.discovery_target_host(), config.discovery_desktop_listen_port()),
            )
            if self.on_broadcast_sent:
                self.on_broadcast_sent(ts)
            await asyncio.sleep(1)

    def stop(self):
        self.running = False
        self.socket.close()


class TCPHandler:
    """Decode incoming unified protocol frames and dispatch by path."""

    def __init__(
        self,
        on_connect: Callable[[Message], Awaitable[Message]],
        on_request: Callable[[Message], Awaitable[None]],
    ):
        self.on_connect = on_connect
        self.on_request = on_request
        self.writer: Optional[asyncio.StreamWriter] = None
        self.buf = b""

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.writer = writer
        self.buf = b""
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                self.buf += data
                while True:
                    msg_bytes, self.buf = Framing.decode(self.buf)
                    if not msg_bytes:
                        break
                    msg = Message.from_json(msg_bytes)
                    await self._dispatch(msg)
        except Exception:
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def _dispatch(self, msg: Message):
        if msg.kind == "request" and msg.path == "/xr/session/connect":
            response = await self.on_connect(msg)
            await self.send(response)
            return
        await self.on_request(msg)

    async def send(self, msg: Message):
        if self.writer is None:
            raise RuntimeError("tcp writer is not ready")
        self.writer.write(Framing.encode(msg.to_json()))
        await self.writer.drain()


class TCPServer:
    """TCP server for the XR unified protocol."""

    def __init__(
        self,
        control_port: int,
        on_connect: Callable[[Message], Awaitable[Message]],
        on_request: Callable[[Message], Awaitable[None]],
    ):
        self.control_port = control_port
        self.handler = TCPHandler(on_connect, on_request)
        self.server: Optional[asyncio.Server] = None

    async def start(self):
        self.server = await asyncio.start_server(
            self.handler.handle,
            "0.0.0.0",
            self.control_port,
        )

    async def stop(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
