"""Unified protocol envelope helpers for XR demo."""
import json
import struct
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class ConnectionState(str, Enum):
    IDLE = "IDLE"
    CONNECTING = "CONNECTING"
    ACTIVE = "ACTIVE"
    RECONNECTING = "RECONNECTING"
    CLOSED = "CLOSED"


@dataclass
class Message:
    id: str
    replyTo: Optional[str]
    source: str
    target: str
    kind: str
    path: str
    ts: int = 0
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.ts == 0:
            self.ts = int(time.time() * 1000)

    def to_json(self) -> bytes:
        return json.dumps(asdict(self), ensure_ascii=False).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes) -> "Message":
        obj = json.loads(data.decode("utf-8"))
        return cls(
            id=obj["id"],
            replyTo=obj.get("replyTo"),
            source=obj["source"],
            target=obj["target"],
            kind=obj["kind"],
            path=obj["path"],
            ts=obj.get("ts", 0),
            payload=obj.get("payload", {}),
        )


class Framing:
    """4-byte big-endian length frame."""

    @staticmethod
    def encode(data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + data

    @staticmethod
    def decode(buf: bytes) -> tuple[bytes, bytes]:
        if len(buf) < 4:
            return b"", buf
        length = struct.unpack(">I", buf[:4])[0]
        if len(buf) < 4 + length:
            return b"", buf
        return buf[4 : 4 + length], buf[4 + length :]


def request_message(
    message_id: str,
    source: str,
    target: str,
    path: str,
    payload: Optional[dict[str, Any]] = None,
    ts: int = 0,
) -> Message:
    return Message(
        id=message_id,
        replyTo=None,
        source=source,
        target=target,
        kind="request",
        path=path,
        ts=ts,
        payload=payload or {},
    )


def response_message(
    request: Message,
    payload: Optional[dict[str, Any]] = None,
    source: str = "xr",
    target: str = "core",
) -> Message:
    return Message(
        id=f"{request.id}:response",
        replyTo=request.id,
        source=source,
        target=target,
        kind="response",
        path=request.path,
        payload=payload or {},
    )


def error_response(
    request: Message,
    code: str,
    message: str,
    source: str = "xr",
    target: str = "core",
) -> Message:
    return Message(
        id=f"{request.id}:error",
        replyTo=request.id,
        source=source,
        target=target,
        kind="error",
        path=request.path,
        payload={
            "code": code,
            "message": message,
        },
    )


def announce_message(
    message_id: str,
    source: str,
    target: str,
    path: str,
    payload: dict[str, Any],
    ts: int = 0,
) -> Message:
    return Message(
        id=message_id,
        replyTo=None,
        source=source,
        target=target,
        kind="announce",
        path=path,
        ts=ts,
        payload=payload,
    )
