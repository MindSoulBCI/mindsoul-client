"""配置"""

import os
import uuid

MODEL = os.environ.get("MODEL", "DemoDevice")
CONTROL_PORT = int(os.environ.get("CONTROL_PORT", "37888"))
BROADCAST_ADDR = os.environ.get("BROADCAST_ADDR", "255.255.255.255")

DEFAULT_BACKEND_URL = "https://mindsoul.cn"

DEFAULT_XR_USERNAME = os.environ.get("XR_USERNAME", "xr_user")
DEFAULT_XR_PASSWORD = os.environ.get("XR_PASSWORD", "password123")
XR_USER_ID = os.environ.get("XR_USER_ID", "2")

TOKEN_EXPIRE_SECONDS = 60
HEARTBEAT_INTERVAL = 1.0
HEARTBEAT_TIMEOUT = 3.0
PROTOCOL_VERSION = 1

# Demo-only behavior: generate a fresh device ID on each process start so multiple
# local XR instances do not collide by default. Real devices MUST persist a stable
# ID across restarts, otherwise the desktop cannot reliably identify the same unit.
_GENERATED_DEVICE_ID = f"xr-{uuid.uuid4().hex[:8]}"


def device_id() -> str:
    return os.environ.get("DEVICE_ID", _GENERATED_DEVICE_ID)


def backend_url() -> str:
    return os.environ.get("BACKEND_URL", DEFAULT_BACKEND_URL).rstrip("/")


def xr_username() -> str:
    return DEFAULT_XR_USERNAME


def xr_password() -> str:
    return DEFAULT_XR_PASSWORD


def advertised_ip() -> str:
    return os.environ.get("ADVERTISED_IP", "").strip()


def discovery_desktop_listen_port() -> int:
    return int(os.environ.get("DISCOVERY_DESKTOP_LISTEN_PORT", "47777"))


def discovery_target_host() -> str:
    return os.environ.get("DISCOVERY_TARGET_HOST", BROADCAST_ADDR)
