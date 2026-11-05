"""XR request handlers."""
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

from .protocol import Message, error_response, request_message, response_message


class CommandExecutor:
    """Handle incoming XR requests under the unified protocol."""

    def __init__(self, on_send: Callable[[Message], Awaitable[None]]):
        self.on_send = on_send

    async def execute(self, msg: Message) -> Message:
        """Handle only the minimal XR commands kept for local testing."""
        if msg.path == "/sys/ping":
            response = response_message(msg)
            await self.on_send(response)
            return response
        if msg.path == "/xr/result/set":
            response = response_message(msg)
            await self.on_send(response)
            return response
        if msg.path == "/bci/eeg/preview":
            response = response_message(msg)
            await self.on_send(response)
            return response
        if msg.path == "/xr/mi/training/start":
            return await self._handle_mi_training_start(msg)
        if msg.path == "/xr/mi/training/stop":
            return await self._handle_mi_training_stop(msg)
        if msg.path == "/xr/mi/prepare":
            return await self._handle_mi_prepare(msg)
        if msg.path == "/xr/mi/classify":
            return await self._handle_mi_classify(msg)
        if msg.path in ("/xr/eeg-to-text/start", "/xr/eeg_to_text/start"):
            return await self._handle_eeg_to_text_start(msg)
        if msg.path in ("/xr/eeg-to-text/stop", "/xr/eeg_to_text/stop"):
            return await self._handle_eeg_to_text_stop(msg)
        if msg.path in ("/xr/eeg-to-image/start", "/xr/eeg_to_image/start"):
            return await self._handle_eeg_to_image_start(msg)
        if msg.path in ("/xr/eeg-to-image/stop", "/xr/eeg_to_image/stop"):
            return await self._handle_eeg_to_image_stop(msg)

        response = error_response(
            msg,
            code="UNKNOWN_PATH",
            message=f"unsupported path: {msg.path}",
        )
        await self.on_send(response)
        return response

    async def _handle_mi_training_start(self, msg: Message) -> Message:
        """Handle MI training start request - send mock response."""
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        training_name = payload.get("trainingName", "left-right-foot")
        started_at = int(time.time() * 1000)
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "trainingName": training_name,
                "startedAt": started_at,
            },
        )
        await self.on_send(response)
        return response

    async def _handle_mi_training_stop(self, msg: Message) -> Message:
        """Handle MI training stop request - send mock response."""
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        ended_at = int(time.time() * 1000)
        started_at = ended_at - 64000
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "trainingName": "left-right-foot",
                "startedAt": started_at,
                "endedAt": ended_at,
                "durationMs": ended_at - started_at,
                "filePath": f"/Users/.../training-mi-{session_id}.bdf",
                "fileSizeBytes": 24567890,
                "url": "https://mindsoul.cn/ms/uploads/bdf/xxx.bdf",
            },
        )
        await self.on_send(response)
        return response

    async def _handle_mi_prepare(self, msg: Message) -> Message:
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "status": "ready",
                "message": "MI 环境已就绪，可开始分类",
                "ready": True,
                "userId": 380,
                "localModelDir": "/Users/.../mi/model/prepare-demo",
                "modelRecord": {
                    "id": 1,
                    "userId": 380,
                    "trainingRecordId": 1,
                    "name": "left-right-foot-model",
                    "modelUrl": "https://mindsoul.cn/ms/uploads/files/demo.zip",
                },
                "trainingRecord": {
                    "id": 1,
                    "userId": 380,
                    "name": "left-right-foot",
                    "bdfUrl": "https://mindsoul.cn/ms/uploads/bdf/demo.bdf",
                },
                "errorCode": None,
                "errorMessage": None,
            },
        )
        await self.on_send(response)
        return response

    async def _handle_mi_classify(self, msg: Message) -> Message:
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "result": 2,
                "modelRecord": {
                    "id": 1,
                    "userId": 380,
                    "trainingRecordId": 1,
                    "name": "left-right-foot-model",
                    "modelUrl": "https://mindsoul.cn/ms/uploads/files/demo.zip",
                },
            },
        )
        await self.on_send(response)
        return response

    async def _handle_eeg_to_text_start(self, msg: Message) -> Message:
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        started_at = int(time.time() * 1000)
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "trainingName": payload.get("trainingName", "eeg-to-text"),
                "startedAt": started_at,
            },
        )
        await self.on_send(response)
        return response

    async def _handle_eeg_to_text_stop(self, msg: Message) -> Message:
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        ended_at = int(time.time() * 1000)
        started_at = ended_at - 64000
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "trainingName": "eeg-to-text",
                "startedAt": started_at,
                "endedAt": ended_at,
                "durationMs": ended_at - started_at,
                "filePath": f"/Users/.../training-eeg_to_text-{session_id}.bdf",
                "fileSizeBytes": 24567890,
                "url": "https://mindsoul.cn/ms/uploads/bdf/xxx.bdf",
                "result": {
                    "ok": True,
                    "message": "ok",
                    "run_id": "run-1",
                },
            },
        )
        await self.on_send(response)
        return response

    async def _handle_eeg_to_image_start(self, msg: Message) -> Message:
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        started_at = int(time.time() * 1000)
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "trainingName": payload.get("trainingName", "eeg-to-image"),
                "startedAt": started_at,
            },
        )
        await self.on_send(response)
        return response

    async def _handle_eeg_to_image_stop(self, msg: Message) -> Message:
        payload = msg.payload or {}
        session_id = payload.get("sessionId", "")
        ended_at = int(time.time() * 1000)
        started_at = ended_at - 64000
        response = response_message(
            msg,
            payload={
                "sessionId": session_id,
                "trainingName": "eeg-to-image",
                "startedAt": started_at,
                "endedAt": ended_at,
                "durationMs": ended_at - started_at,
                "filePath": f"/Users/.../training-eeg_to_image-{session_id}.bdf",
                "fileSizeBytes": 24567890,
                "bdfUrl": "https://mindsoul.cn/api/upload/xxx.bdf",
                "result": {
                    "ok": True,
                    "taskId": f"task-{session_id}",
                    "message": "任务已创建",
                    "createdAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                },
            },
        )
        await self.on_send(response)
        return response


def create_marker_message(
    marker_type: str,
    trigger: str,
    extra_payload: Optional[dict[str, Any]] = None,
) -> Message:
    """Create a minimal marker report request."""
    marker_at = int(time.time() * 1000)
    payload: dict[str, Any] = {
        "markerId": f"marker-{marker_at}",
        "markerType": marker_type,
        "markerAt": marker_at,
        "trigger": trigger,
    }
    if extra_payload:
        payload.update(extra_payload)
    return request_message(
        message_id=f"marker-{marker_at}",
        source="xr",
        target="core",
        path="/xr/marker/report",
        payload=payload,
    )


def create_ssvep_classify_message(
    marker_type: str,
    freqs: list[float],
    window_time: float,
    actual_target: int = 0,
    extra_payload: Optional[dict[str, Any]] = None,
) -> Message:
    marker_at = int(time.time() * 1000)
    payload: dict[str, Any] = {
        "markerId": f"ssvep-{marker_at}",
        "markerType": marker_type,
        "markerAt": marker_at,
        "freqs": freqs,
        "window_time": window_time,
        "actualTarget": actual_target,
    }
    if extra_payload:
        payload.update(extra_payload)
    return request_message(
        message_id=f"ssvep-{marker_at}",
        source="xr",
        target="core",
        path="/xr/ssvep/classify",
        payload=payload,
    )


def create_mi_training_start_message(session_id: str, training_name: str = "left-right-foot") -> Message:
    """Create a MI training start request message."""
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"mi-start-{ts}",
        source="xr",
        target="core",
        path="/xr/mi/training/start",
        payload={
            "sessionId": session_id,
            "trainingName": training_name,
        },
        ts=ts,
    )


def create_mi_training_stop_message(session_id: str) -> Message:
    """Create a MI training stop request message."""
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"mi-stop-{ts}",
        source="xr",
        target="core",
        path="/xr/mi/training/stop",
        payload={
            "sessionId": session_id,
        },
        ts=ts,
    )


def create_mi_prepare_message(session_id: str) -> Message:
    """Create a MI prepare request message."""
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"mi-prepare-{ts}",
        source="xr",
        target="core",
        path="/xr/mi/prepare",
        payload={
            "sessionId": session_id,
        },
        ts=ts,
    )


def create_mi_classify_message(
    session_id: str,
    window_time: float = 4.0,
    actual_target: int = 0,
) -> Message:
    """Create a MI classify request message."""
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"mi-classify-{ts}",
        source="xr",
        target="core",
        path="/xr/mi/classify",
        payload={
            "sessionId": session_id,
            "windowTime": window_time,
            "actualTarget": actual_target,
        },
        ts=ts,
    )


def create_eeg_to_text_start_message(session_id: str, training_name: str = "eeg-to-text") -> Message:
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"eeg-start-{ts}",
        source="xr",
        target="core",
        path="/xr/eeg-to-text/start",
        payload={
            "sessionId": session_id,
            "trainingName": training_name,
        },
        ts=ts,
    )


def create_eeg_to_text_stop_message(session_id: str) -> Message:
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"eeg-stop-{ts}",
        source="xr",
        target="core",
        path="/xr/eeg-to-text/stop",
        payload={
            "sessionId": session_id,
        },
        ts=ts,
    )


def create_eeg_to_image_start_message(session_id: str, training_name: str = "eeg-to-image") -> Message:
    ts = int(time.time() * 1000)
    return request_message(
        message_id=f"img-start-{ts}",
        source="xr",
        target="core",
        path="/xr/eeg-to-image/start",
        payload={
            "sessionId": session_id,
            "trainingName": training_name,
        },
        ts=ts,
    )


def create_eeg_to_image_stop_message(
    session_id: str,
    label: Optional[str] = None,
    trial_pad_before_sec: float = 0.0,
    trial_pad_after_sec: float = 0.0,
    manual_offset_seconds: float = 0.0,
) -> Message:
    ts = int(time.time() * 1000)
    payload: dict[str, object] = {
        "sessionId": session_id,
    }
    if label is not None:
        payload["label"] = label
    payload["trialPadBeforeSec"] = trial_pad_before_sec
    payload["trialPadAfterSec"] = trial_pad_after_sec
    payload["manualOffsetSeconds"] = manual_offset_seconds
    return request_message(
        message_id=f"img-stop-{ts}",
        source="xr",
        target="core",
        path="/xr/eeg-to-image/stop",
        payload=payload,
        ts=ts,
    )
