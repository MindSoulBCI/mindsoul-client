"""Session handling for XR unified protocol."""
import time
from dataclasses import dataclass
from typing import Callable, Optional

from . import config
from .protocol import ConnectionState, Message, error_response, response_message


@dataclass
class Session:
    session_id: str
    session_token: str
    doctor_id: str
    expire_at: int
    status: ConnectionState = ConnectionState.IDLE


class AuthManager:
    """Backend login and auth header management."""

    def __init__(self):
        self.token: Optional[str] = None
        self.user_id: Optional[str] = None
        self.logged_in = False

    async def login(self, username: str, password: str) -> tuple[bool, str]:
        try:
            import aiohttp

            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{config.backend_url()}/api/user/auth/login",
                    json={"username": username, "password": password},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status != 200:
                        return False, f"Login failed: {resp.status}"
                    data = await resp.json()
                    self.token = data.get("token") or data.get("data", {}).get("token")
                    self.user_id = str(
                        data.get("userId")
                        or data.get("id")
                        or data.get("data", {}).get("userId")
                        or data.get("data", {}).get("id")
                        or config.XR_USER_ID
                    )
                    self.logged_in = True
                    return True, str(data)
        except Exception as exc:
            return False, f"Login error: {exc}"

    def get_auth_header(self) -> dict[str, str]:
        if self.token:
            return {"Authorization": f"Bearer {self.token}"}
        return {}


class SessionManager:
    """Manage XR session connect/disconnect flow."""

    def __init__(self, on_state_change: Callable[[ConnectionState], None]):
        self.on_state_change = on_state_change
        self.auth = AuthManager()
        self.session: Optional[Session] = None
        self.state = ConnectionState.IDLE

    def set_state(self, new_state: ConnectionState):
        self.state = new_state
        self.on_state_change(new_state)

    async def do_login(self, username: str, password: str) -> tuple[bool, str]:
        return await self.auth.login(username, password)

    async def verify_token(
        self,
        session_id: str,
        session_token: str,
        doctor_id: str,
    ) -> tuple[bool, str]:
        try:
            import aiohttp

            headers = self.auth.get_auth_header()
            headers["Content-Type"] = "application/json"
            verify_url = f"{config.backend_url()}/api/sessions/verify"
            print(
                "xr_verify_request "
                f"url={verify_url} "
                f"hasAuth={'Authorization' in headers} "
                f"sessionId={session_id} doctorId={doctor_id}"
            )
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    verify_url,
                    json={
                        "sessionId": session_id,
                        "sessionToken": session_token,
                        "doctorId": doctor_id,
                    },
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    body_text = await resp.text()
                    print(
                        "xr_verify_response "
                        f"status={resp.status} "
                        f"body={body_text}"
                    )
                    if resp.status != 200:
                        return False, f"VERIFY_HTTP_{resp.status}"
                    data = await resp.json()
                    if data.get("ok") is False:
                        return False, data.get("errorCode", "VERIFY_REJECTED")
                    return True, ""
        except Exception as exc:
            print(f"xr_verify_exception error={exc}")
            return False, str(exc)

    async def activate_session(self, session_id: str):
        try:
            import aiohttp

            headers = self.auth.get_auth_header()
            headers["Content-Type"] = "application/json"
            async with aiohttp.ClientSession() as session:
                await session.post(
                    f"{config.backend_url()}/api/sessions/activate",
                    json={"sessionId": session_id},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=5),
                )
        except Exception:
            pass

    async def close_session(self, session_id: str, reason: str = "disconnect"):
        try:
            import aiohttp

            headers = self.auth.get_auth_header()
            headers["Content-Type"] = "application/json"
            async with aiohttp.ClientSession() as session:
                await session.post(
                    f"{config.backend_url()}/api/sessions/close",
                    json={"sessionId": session_id, "reason": reason},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=5),
                )
        except Exception:
            pass

    async def handle_connect(self, msg: Message) -> Message:
        """Handle `/xr/session/connect` request."""
        self.set_state(ConnectionState.CONNECTING)

        session_id = str(msg.payload.get("sessionId", "")).strip()
        session_token = str(msg.payload.get("sessionToken", "")).strip()
        doctor_id = str(msg.payload.get("doctorId", "")).strip()

        if not session_id or not session_token or not doctor_id:
            self.set_state(ConnectionState.IDLE)
            return error_response(
                msg,
                code="INVALID_CONNECT_PAYLOAD",
                message="sessionId, sessionToken and doctorId are required",
            )

        valid, error_code = await self.verify_token(session_id, session_token, doctor_id)
        if not valid:
            self.set_state(ConnectionState.IDLE)
            return error_response(
                msg,
                code=error_code or "VERIFY_REJECTED",
                message="session connect rejected",
            )

        self.session = Session(
            session_id=session_id,
            session_token=session_token,
            doctor_id=doctor_id,
            expire_at=int(time.time() * 1000) + config.TOKEN_EXPIRE_SECONDS * 1000,
            status=ConnectionState.ACTIVE,
        )
        self.set_state(ConnectionState.ACTIVE)
        await self.activate_session(session_id)
        payload = {}
        if self.auth.user_id and self.auth.user_id.isdigit():
            payload["userId"] = int(self.auth.user_id)
        return response_message(msg, payload)

    async def handle_disconnect(self):
        if self.session:
            await self.close_session(self.session.session_id, "disconnect")
        self.session = None
        self.set_state(ConnectionState.IDLE)
