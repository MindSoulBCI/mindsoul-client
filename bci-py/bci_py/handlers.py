import random
import time
from typing import Any, Callable, Dict, List, Tuple

from bci_py.protocol import envelope, error_for, response_for

CLASSIFICATION_LABELS = ("left", "right", "rest")


def build_classification_payload(
    choice_fn: Callable[[Tuple[str, ...]], str] = random.choice,
    uniform_fn: Callable[[float, float], float] = random.uniform,
    randint_fn: Callable[[int, int], int] = random.randint,
) -> Dict[str, Any]:
    return {
        "label": choice_fn(CLASSIFICATION_LABELS),
        "score": round(uniform_fn(0.55, 0.98), 2),
        "samples": [randint_fn(8, 32) for _ in range(6)],
    }


def apply_classification_delay(
    sleep_fn: Callable[[float], None] = time.sleep,
    uniform_fn: Callable[[float, float], float] = random.uniform,
) -> None:
    sleep_fn(round(uniform_fn(0.5, 1.5), 2))


def handle_request(
    request: Dict[str, Any],
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    choice_fn: Callable[[Tuple[str, ...]], str] = random.choice,
    uniform_fn: Callable[[float, float], float] = random.uniform,
    randint_fn: Callable[[int, int], int] = random.randint,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], bool]:
    path = request.get("path")
    if path == "/sys/ping":
        return response_for(request, {"pong": True}), [], False
    if path == "/bci/device/connect":
        return response_for(request, {"status": "connected"}), [], False
    if path == "/bci/device/disconnect":
        return response_for(request, {"status": "disconnected"}), [], False
    if path == "/bci/device/status":
        return response_for(request, {"status": "disconnected"}), [], False
    if path == "/bci/device/reconnect":
        return response_for(request, {"status": "connected"}), [], False
    if path == "/bci/stream/start":
        return response_for(request, {}), [], False
    # DEPRECATED: /bci/classification/run 已废弃，请使用 /xr/ssvep/classify 触发 SSVEP 分类
    if path == "/bci/classification/run":
        apply_classification_delay(sleep_fn=sleep_fn, uniform_fn=uniform_fn)
        return (
            response_for(request, build_classification_payload(choice_fn, uniform_fn, randint_fn)),
            [],
            False,
        )
    if path == "/bci/stream/stop":
        return response_for(request, {}), [], True
    if path == "/xr/marker/report":
        return response_for(request, {}), [], False
    if path == "/xr/ssvep/classify":
        payload = request.get("payload", {})
        apply_classification_delay(sleep_fn=sleep_fn, uniform_fn=uniform_fn)
        classification_payload = build_classification_payload(choice_fn, uniform_fn, randint_fn)
        label_to_result = {"left": 1, "right": 2, "rest": 3}
        return (response_for(request, {"result": label_to_result.get(classification_payload["label"], 0)}), [], False)
    if path == "/bci/recording/start":
        return response_for(request, {"recording": True}), [], False
    if path == "/bci/recording/stop":
        return response_for(request, {"recording": False}), [], False

    return error_for(request, "UNSUPPORTED_PY_PATH", f"unsupported path: {path}"), [], False
