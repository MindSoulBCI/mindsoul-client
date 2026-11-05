import json
import time
import threading
from typing import Any, Dict, Optional


_EMIT_LOCK = threading.Lock()

def emit(payload: Dict[str, Any]) -> None:
    with _EMIT_LOCK:
        print(json.dumps(payload, ensure_ascii=False), flush=True)


def envelope(
    message_id: str,
    reply_to: Optional[str],
    kind: str,
    path: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "id": message_id,
        "replyTo": reply_to,
        "source": "py",
        "target": "core",
        "kind": kind,
        "path": path,
        "ts": int(time.time() * 1000),
        "payload": payload,
    }


def log_message(message_id: str, level: str, message: str, **extra: Any) -> Dict[str, Any]:
    """创建日志消息."""
    payload = {"level": level, "message": message}
    payload.update(extra)
    return envelope(message_id, None, "announce", "/bci/log", payload)


def response_for(request: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    return envelope(
        f"{request['id']}:response",
        request["id"],
        "response",
        request["path"],
        payload,
    )


def error_for(request: Dict[str, Any], code: str, message: str) -> Dict[str, Any]:
    return envelope(
        f"{request['id']}:error",
        request["id"],
        "error",
        request["path"],
        {
            "code": code,
            "message": message,
        },
    )
