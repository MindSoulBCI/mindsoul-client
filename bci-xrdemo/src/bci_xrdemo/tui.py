"""TUI界面"""
import asyncio
import socket
import time
from datetime import datetime
from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.widgets import Static, Button, Input, Header, Footer, TextArea

from . import config
from .networking import discover_local_ipv4_addrs, find_available_tcp_port
from .protocol import ConnectionState, Message, request_message
from .network import UDPBroadcaster, TCPServer
from .session import SessionManager
from .commands import (
    CommandExecutor,
    create_mi_classify_message,
    create_mi_prepare_message,
    create_eeg_to_text_start_message,
    create_eeg_to_text_stop_message,
    create_eeg_to_image_start_message,
    create_eeg_to_image_stop_message,
    create_marker_message,
    create_ssvep_classify_message,
)

MAX_LOG_LINES = 400
EEG_PREVIEW_LOG_INTERVAL_SECONDS = 10.0
EEG_PREVIEW_LOG_SAMPLE_LIMIT = 6


class XRApp(App):
    """XR设备TUI"""

    BINDINGS = [
        ("ctrl+c", "quit", "关闭"),
    ]

    CSS = """
    Screen {
        layout: vertical;
    }
    #main {
        layout: horizontal;
        height: 1fr;
    }
    #left {
        width: 30%;
        border: solid green;
        padding: 1;
        overflow-y: auto;
    }
    #right {
        width: 70%;
        border: solid blue;
        padding: 1;
    }
    .panel-title {
        margin: 1 0 0 0;
        text-style: bold;
    }
    #right .panel-title:first-child {
        margin-top: 0;
    }
    #left .panel-title:first-child {
        margin-top: 0;
    }
    .hint {
        color: $text-muted;
        margin: 0 0 1 0;
    }
    .section-value {
        margin: 0;
    }
    #status-bar-row {
        height: auto;
    }
    #status-bar-row .panel-title {
        margin: 0 1 0 0;
        width: auto;
    }
    #status-bar {
        width: 1fr;
    }
    #expand-btn {
        width: 6;
        height: 3;
    }
    #status-expanded {
        height: auto;
        display: none;
    }
    #status-expanded.visible {
        display: block;
    }
    #login-form-row {
        height: auto;
    }
    Button {
        width: 12;
        height: 3;
    }
    #login-btn, #expand-btn {
        width: 6;
        height: 3;
    }
    #login-username, #login-password {
        width: 1fr;
    }
    #log-panel {
        height: 1fr;
    }
    #log {
        height: 1fr;
    }
    #quick-actions {
        height: auto;
        margin: 1 0 0 0;
        border-top: solid $surface-lighten-1;
        padding: 1 0 0 0;
    }
    #action-row {
        height: auto;
    }
    #mi-marker-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #ssvep-row {
        height: auto;
        margin: 1 0 0 0;
        border-top: solid $surface-lighten-1;
        padding: 1 0 0 0;
    }
    #ssvep-classify-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #mi-predict-row {
        height: auto;
        margin: 1 0 0 0;
        border-top: solid $surface-lighten-1;
        padding: 1 0 0 0;
    }
    #mi-predict-session-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #ping-btn, #copy-log-btn, #clear-log-btn {
        width: 7;
    }
    #copy-log-btn, #clear-log-btn {
        margin-left: 1;
    }
    #mi-training-row {
        height: auto;
        margin: 1 0 0 0;
        border-top: solid $surface-lighten-1;
        padding: 1 0 0 0;
    }
    #mi-session-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #mi-session-display, #mi-predict-session-display, #eeg-text-session-display, #eeg-image-session-display {
        width: 1fr;
        margin-left: 1;
        padding: 0 1;
        color: $text-muted;
        border: round $surface-lighten-1;
    }
    #mi-start-btn, #mi-stop-btn, #marker-left-btn, #marker-right-btn, #marker-foot-btn,
    #ssvep-classify-btn, #mi-prepare-btn, #mi-classify-btn,
    #eeg-text-start-btn, #eeg-text-stop-btn,
    #eeg-text-highlight-btn, #eeg-text-highlight-end-btn, #eeg-text-result-btn,
    #eeg-image-start-btn, #eeg-image-stop-btn {
        width: 10;
        height: 3;
    }
    #eeg-text-row {
        height: auto;
        margin: 1 0 0 0;
        border-top: solid $surface-lighten-1;
        padding: 1 0 0 0;
    }
    #eeg-text-session-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #eeg-text-marker-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #eeg-text-session-display {
        width: 1fr;
        margin-left: 1;
        padding: 0 1;
        color: $text-muted;
        border: round $surface-lighten-1;
    }
    #eeg-image-row {
        height: auto;
        margin: 1 0 0 0;
        border-top: solid $surface-lighten-1;
        padding: 1 0 0 0;
    }
    #eeg-image-session-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #eeg-image-session-display {
        width: 1fr;
        margin-left: 1;
        padding: 0 1;
        color: $text-muted;
        border: round $surface-lighten-1;
    }
    #eeg-image-result-row {
        height: auto;
        margin: 1 0 0 0;
    }
    #eeg-image-result-btn {
        width: 10;
        height: 3;
    }
    #eeg-image-task-id {
        width: 1fr;
        margin-left: 1;
        padding: 0 1;
        color: $text-muted;
        border: round $surface-lighten-1;
    }
    """

    def __init__(self):
        super().__init__()
        self.state = ConnectionState.IDLE
        self.remote_addr = "-"
        self.msg_sent_count = 0
        self.msg_recv_count = 0
        self.last_sent_msg = "-"
        self.last_recv_msg = "-"
        self.last_udp_broadcast_at = "-"
        self.last_marker_result = "结果: 等待分类响应"
        self.current_mi_session_id = "-"
        self.current_mi_predict_session_id = "-"
        self.current_eeg_to_text_session_id = "-"
        self.current_eeg_to_image_session_id = "-"
        self.current_eeg_to_image_task_id = "-"
        self.last_eeg_preview_log_at = 0.0
        self.status_expanded = False
        self.log_lines: list[str] = []
        self.login_username = config.xr_username()
        self.login_password = config.xr_password()
        self.broadcast_task = None
        self.session_mgr = SessionManager(self.on_state_change)
        self.cmd_executor = CommandExecutor(self.send_to_writer)
        self.local_ip = self._get_local_ip()
        self.control_port = find_available_tcp_port(config.CONTROL_PORT)
        self.broadcaster = UDPBroadcaster(
            self.local_ip,
            self.control_port,
            self._on_udp_broadcast_sent,
        )
        self.tcp_server = TCPServer(
            self.control_port,
            self.on_connect,
            self.on_request,
        )

    def _get_local_ip(self) -> str:
        override = config.advertised_ip()
        if override:
            return override

        try:
            candidates = discover_local_ipv4_addrs()
            if candidates:
                return candidates[0]
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except:
            return "127.0.0.1"

    def compose(self) -> ComposeResult:
        yield Header()
        with Container(id="main"):
            with Vertical(id="left"):
                with Horizontal(id="status-bar-row"):
                    yield Static("状态", classes="panel-title")
                    yield Static(f"{config.device_id()} | {self.local_ip}:{self.control_port} | 登录: 未登录 | 连接: IDLE", id="status-bar", classes="section-value")
                    yield Button("展开", id="expand-btn", variant="primary")
                with Vertical(id="status-expanded"):
                    yield Static("SessionID: - | DoctorID: -", id="session-summary", classes="section-value")
                    yield Static("过期: -", id="session-expire", classes="section-value")
                    yield Static("最近UDP: -", id="udp-last-broadcast", classes="section-value")
                yield Static("登录配置", classes="panel-title")
                yield Static("默认值已填好，可直接修改。", classes="hint")
                with Horizontal(id="login-form-row"):
                    yield Input(value=self.login_username, placeholder="账号", id="login-username")
                    yield Input(value=self.login_password, placeholder="密码", id="login-password")
                    yield Button("登录", id="login-btn", variant="primary")
                with Vertical(id="quick-actions"):
                    yield Static("快速命令", classes="panel-title")
                    yield Static("保留最常用的 ping 测试动作。", classes="hint")
                    with Horizontal(id="action-row"):
                        yield Button("Ping", id="ping-btn")
                        yield Button("复制日志", id="copy-log-btn")
                        yield Button("清空日志", id="clear-log-btn")
                with Vertical(id="mi-training-row"):
                    yield Static("MI 训练", classes="panel-title")
                    yield Static("XR 与 core 对接 MI 训练与 marker 打标。", classes="hint")
                    with Horizontal(id="mi-session-row"):
                        yield Button("开始MI训练", id="mi-start-btn", variant="primary")
                        yield Button("停止MI训练", id="mi-stop-btn", variant="primary")
                        yield Static(f"SessionID: {self.current_mi_session_id}", id="mi-session-display")
                    with Horizontal(id="mi-marker-row"):
                        yield Button("Left 打标", id="marker-left-btn", variant="primary")
                        yield Button("Right 打标", id="marker-right-btn", variant="primary")
                        yield Button("Foot 打标", id="marker-foot-btn", variant="primary")
                with Vertical(id="ssvep-row"):
                    yield Static("SSVEP 预测", classes="panel-title")
                    yield Static("XR 通过独立请求触发 SSVEP 分类。", classes="hint")
                    with Horizontal(id="ssvep-classify-row"):
                        yield Button("发起预测", id="ssvep-classify-btn", variant="primary")
                with Vertical(id="mi-predict-row"):
                    yield Static("MI 预测", classes="panel-title")
                    yield Static("先准备环境，再执行 MI 分类。", classes="hint")
                    with Horizontal(id="mi-predict-session-row"):
                        yield Button("准备环境", id="mi-prepare-btn", variant="primary")
                        yield Button("开始分类", id="mi-classify-btn", variant="primary")
                        yield Static(f"SessionID: {self.current_mi_predict_session_id}", id="mi-predict-session-display")
                with Vertical(id="eeg-text-row"):
                    yield Static("EEG To Text", classes="panel-title")
                    yield Static("模拟 EEG 转文字开始与停止流程。", classes="hint")
                    with Horizontal(id="eeg-text-session-row"):
                        yield Button("开始E2T", id="eeg-text-start-btn", variant="primary")
                        yield Button("停止E2T", id="eeg-text-stop-btn", variant="primary")
                        yield Static(f"SessionID: {self.current_eeg_to_text_session_id}", id="eeg-text-session-display")
                    with Horizontal(id="eeg-text-marker-row"):
                        yield Button("高亮你", id="eeg-text-highlight-btn", variant="primary")
                        yield Button("结束你", id="eeg-text-highlight-end-btn", variant="primary")
                        yield Button("文本结果", id="eeg-text-result-btn", variant="primary")
                with Vertical(id="eeg-image-row"):
                    yield Static("EEG To Image", classes="panel-title")
                    yield Static("模拟 EEG 转图像开始与停止流程。", classes="hint")
                    with Horizontal(id="eeg-image-session-row"):
                        yield Button("开始E2I", id="eeg-image-start-btn", variant="primary")
                        yield Button("停止E2I", id="eeg-image-stop-btn", variant="primary")
                        yield Static(f"SessionID: {self.current_eeg_to_image_session_id}", id="eeg-image-session-display")
                    with Horizontal(id="eeg-image-result-row"):
                        yield Button("获取结果", id="eeg-image-result-btn", variant="primary")
                        yield Static("TaskID: -", id="eeg-image-task-id")
            with Vertical(id="right"):
                yield Static("日志", classes="panel-title")
                yield TextArea(
                    text="",
                    read_only=True,
                    show_line_numbers=False,
                    language="markdown",
                    id="log",
                )
        yield Footer()

    def on_mount(self):
        self._start_services()

    def _start_services(self):
        asyncio.create_task(self._start_tcp_server())
        self._write_log("未登录，暂不广播设备")

    def _ensure_broadcast_started(self) -> bool:
        if not self.session_mgr.auth.logged_in:
            return False
        if self.broadcast_task and not self.broadcast_task.done():
            return False
        self.broadcast_task = asyncio.create_task(self.broadcaster.start())
        self._write_log(
            f"UDP广播已启动 -> {config.discovery_target_host()}:{config.discovery_desktop_listen_port()}"
        )
        return True

    def _on_udp_broadcast_sent(self, ts: int):
        self.last_udp_broadcast_at = datetime.fromtimestamp(ts / 1000).strftime("%H:%M:%S")
        try:
            self.query_one("#udp-last-broadcast", Static).update(
                f"最近UDP广播: {self.last_udp_broadcast_at}"
            )
        except Exception:
            pass

    async def _start_tcp_server(self):
        await self.tcp_server.start()
        if self.control_port != config.CONTROL_PORT:
            self._write_log(
                f"默认TCP端口 {config.CONTROL_PORT} 被占用，已切换到 {self.control_port}"
            )
        self._write_log(f"TCP服务端已启动: 0.0.0.0:{self.control_port}")

    def on_state_change(self, new_state: ConnectionState):
        """状态变更回调"""
        self.state = new_state
        self._update_all_status()

    def _write_log(self, msg: str):
        """写日志"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {msg}"
        self.log_lines.append(line)
        if len(self.log_lines) > MAX_LOG_LINES:
            self.log_lines = self.log_lines[-MAX_LOG_LINES:]
        try:
            log_widget = self.query_one("#log", TextArea)
            log_widget.text = "\n".join(self.log_lines)
            log_widget.scroll_end(animate=False)
        except Exception:
            pass

    def _update_all_status(self):
        """更新所有状态显示"""
        try:
            auth = self.session_mgr.auth
            login_text = f"已登录 ({self.login_username})" if auth.logged_in else "未登录"
            status_bar = self.query_one("#status-bar", Static)
            status_bar.update(f"{config.device_id()} | {self.local_ip}:{self.control_port} | 登录: {login_text} | 连接: {self.state.value}")
            self._update_session_info()
            self.query_one("#udp-last-broadcast", Static).update(f"最近UDP: {self.last_udp_broadcast_at}")
        except Exception:
            pass

    def _toggle_status_expanded(self):
        """展开/收起状态详情"""
        self.status_expanded = not self.status_expanded
        try:
            expanded = self.query_one("#status-expanded")
            btn = self.query_one("#expand-btn", Button)
            if self.status_expanded:
                expanded.add_class("visible")
                btn.label = "收起"
            else:
                expanded.remove_class("visible")
                btn.label = "展开"
        except Exception:
            pass

    def _update_session_info(self):
        """更新Session信息"""
        try:
            session = self.session_mgr.session
            summary_widget = self.query_one("#session-summary", Static)
            exp_widget = self.query_one("#session-expire", Static)

            if session:
                summary_widget.update(
                    f"SessionID: {session.session_id} | DoctorID: {session.doctor_id}"
                )
                exp_widget.update(f"过期: {datetime.fromtimestamp(session.expire_at/1000).strftime('%H:%M:%S')}")
            else:
                summary_widget.update("SessionID: - | DoctorID: -")
                exp_widget.update("过期: -")
        except Exception:
            pass

    async def on_connect(self, msg: Message) -> Message:
        """处理 /xr/session/connect"""
        self.msg_recv_count += 1
        self.last_recv_msg = f"{msg.path}"
        peer = self.tcp_server.handler.writer.get_extra_info("peername") if self.tcp_server.handler.writer else None
        self._write_log(
            f"收到连接请求: sessionId={msg.payload.get('sessionId')}, "
            f"doctorId={msg.payload.get('doctorId')}, peer={peer}"
        )
        self._update_all_status()

        response = await self.session_mgr.handle_connect(msg)
        self.remote_addr = str(peer or "connected")
        self.msg_sent_count += 1
        self.last_sent_msg = f"{response.kind} {response.path}"
        self._write_log(f"发送连接响应: {response.kind}")
        self._update_all_status()
        return response

    async def on_request(self, msg: Message):
        """处理通用 request"""
        self.msg_recv_count += 1
        self.last_recv_msg = f"{msg.kind} {msg.path}"
        self._log_incoming_request(msg)
        self._update_all_status()
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            if msg.path in ("/xr/result/set", "/xr/ssvep/classify", "/xr/mi/prepare", "/xr/mi/classify"):
                self._update_last_result(msg)
            elif msg.path == "/bci/eeg/preview":
                self._update_last_eeg_preview(msg)
            if msg.kind == "request":
                await self.cmd_executor.execute(msg)
        else:
            self._write_log("忽略请求: 会话未激活")

    def _log_incoming_request(self, msg: Message):
        if msg.kind == "response" and msg.path in ("/xr/ssvep/classify", "/xr/mi/prepare", "/xr/mi/classify"):
            self._write_log(f"收到响应: {msg.path} {msg.payload}")
            return
        if msg.path != "/bci/eeg/preview":
            self._write_log(f"收到{msg.kind}: {msg.path} {msg.payload}")
            return

        now = time.monotonic()
        if now - self.last_eeg_preview_log_at < EEG_PREVIEW_LOG_INTERVAL_SECONDS:
            return

        self.last_eeg_preview_log_at = now
        self._write_log(self._summarize_eeg_preview_log(msg))

    def _summarize_eeg_preview_log(self, msg: Message) -> str:
        payload = msg.payload if isinstance(msg.payload, dict) else {}
        seq = payload.get("seq", "-")
        rate = payload.get("samplingRate", "-")
        channels = payload.get("channelCount", "-")
        sample_count = payload.get("sampleCount", "-")
        data = payload.get("data")
        sample_preview: list[object] = []
        if isinstance(data, list) and data:
            first_channel = data[0]
            if isinstance(first_channel, list):
                sample_preview = first_channel[:EEG_PREVIEW_LOG_SAMPLE_LIMIT]
        return (
            f"收到请求: {msg.path} "
            f"seq={seq} {rate}Hz {channels}ch {sample_count}pts "
            f"samples={sample_preview}"
        )

    async def send_to_writer(self, msg: Message):
        """发送消息到客户端"""
        try:
            await self.tcp_server.handler.send(msg)
        except Exception as error:
            self._write_log(f"发送失败: {msg.kind} {msg.path} error={error}")
            raise
        else:
            self.msg_sent_count += 1
            self.last_sent_msg = f"{msg.kind} {msg.path}"
            self._write_log(f"发送消息: {msg.kind} {msg.path}")
            self._update_all_status()

    def on_button_pressed(self, event: Button.Pressed):
        """按钮点击"""
        if event.button.id == "expand-btn":
            self._toggle_status_expanded()
        elif event.button.id == "login-btn":
            self._do_login()
        elif event.button.id == "marker-left-btn":
            self._send_mi_marker_type("left")
        elif event.button.id == "marker-right-btn":
            self._send_mi_marker_type("right")
        elif event.button.id == "marker-foot-btn":
            self._send_mi_marker_type("foot")
        elif event.button.id == "ssvep-classify-btn":
            self._send_ssvep_classify()
        elif event.button.id == "mi-prepare-btn":
            self._send_mi_prepare()
        elif event.button.id == "mi-classify-btn":
            self._send_mi_classify()
        elif event.button.id == "ping-btn":
            self._send_ping()
        elif event.button.id == "copy-log-btn":
            self._copy_logs()
        elif event.button.id == "clear-log-btn":
            self._clear_logs()
        elif event.button.id == "mi-start-btn":
            self._mi_training_start()
        elif event.button.id == "mi-stop-btn":
            self._mi_training_stop()
        elif event.button.id == "eeg-text-start-btn":
            self._eeg_to_text_start()
        elif event.button.id == "eeg-text-stop-btn":
            self._eeg_to_text_stop()
        elif event.button.id == "eeg-text-highlight-btn":
            self._send_eeg_to_text_marker("char_highlight", phase="start")
        elif event.button.id == "eeg-text-highlight-end-btn":
            self._send_eeg_to_text_marker("char_highlight", phase="end")
        elif event.button.id == "eeg-text-result-btn":
            self._send_eeg_to_text_marker("text_result")
        elif event.button.id == "eeg-image-start-btn":
            self._eeg_to_image_start()
        elif event.button.id == "eeg-image-stop-btn":
            self._eeg_to_image_stop()
        elif event.button.id == "eeg-image-result-btn":
            self._eeg_to_image_get_result()

    def _do_login(self):
        """执行登录"""
        username, password = self._read_login_inputs()

        async def login_task():
            self._write_log(f"正在登录后端: {username}")
            success, err = await self.session_mgr.do_login(username, password)
            if success:
                self._ensure_broadcast_started()
                self._write_log(f"登录成功! userId: {self.session_mgr.auth.user_id}")
                self._update_all_status()
            else:
                self._write_log(f"登录失败: {err}")

        asyncio.create_task(login_task())

    def _read_login_inputs(self) -> tuple[str, str]:
        username = self.login_username
        password = self.login_password
        try:
            username = self.query_one("#login-username", Input).value.strip() or username
            password = self.query_one("#login-password", Input).value or password
        except Exception:
            pass
        self.login_username = username
        self.login_password = password
        return username, password

    def _send_ping(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            msg = request_message(
                message_id=f"local-{int(datetime.now().timestamp() * 1000)}",
                source="xr",
                target="core",
                path="/sys/ping",
                payload={},
            )
            self._write_log("[本地测试] 发送请求: /sys/ping")
            asyncio.create_task(self.cmd_executor.execute(msg))
        else:
            self._write_log("[本地测试] 会话未激活，无法发送 Ping")

    def _send_mi_marker_type(self, marker_type: str):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            marker = create_marker_message(
                marker_type,
                "manual_button",
            )
            self._write_log(f"[MI训练] 发送 marker 打标: {marker_type}")
            asyncio.create_task(self._send_marker_task(marker))
        else:
            self._write_log("[MI训练] 会话未激活，无法发送 marker 打标")

    def _send_ssvep_classify(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            self._set_last_result("结果: 等待 SSVEP 分类响应...")
            request = create_ssvep_classify_message(
                "SSVEP_REQUEST",
                [8.6, 9.6, 10.6],
                3.0,
                {"trigger": "manual_button"},
            )
            self._write_log("[SSVEP] 发送分类请求")
            asyncio.create_task(self._send_marker_task(request))
        else:
            self._write_log("[SSVEP] 会话未激活，无法发送分类请求")

    def _send_mi_prepare(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            if self.current_mi_predict_session_id == "-":
                import random
                import string
                timestamp_ms = int(datetime.now().timestamp() * 1000)
                rand4 = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
                self.current_mi_predict_session_id = f"mi-predict-{timestamp_ms}-{rand4}"
                self._update_mi_predict_session_display()
            request = create_mi_prepare_message(self.current_mi_predict_session_id)
            self._set_last_result("结果: 等待 MI 环境准备响应...")
            self._write_log(f"[MI预测] 发送环境准备请求, sessionId={self.current_mi_predict_session_id}")
            asyncio.create_task(self._send_marker_task(request))
        else:
            self._write_log("[MI预测] 会话未激活，无法准备环境")

    def _send_mi_classify(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            if self.current_mi_predict_session_id == "-":
                self._write_log("[MI预测] 请先准备环境")
                return
            request = create_mi_classify_message(self.current_mi_predict_session_id)
            self._set_last_result("结果: 等待 MI 分类响应...")
            self._write_log(f"[MI预测] 发送分类请求, sessionId={self.current_mi_predict_session_id}")
            asyncio.create_task(self._send_marker_task(request))
        else:
            self._write_log("[MI预测] 会话未激活，无法发送分类请求")

    async def _send_marker_task(self, marker: Message):
        try:
            await self.send_to_writer(marker)
        except Exception as error:
            self._write_log(f"[本地测试] 请求发送异常: {error}")

    def _mi_training_start(self):
        """开始 MI 训练"""
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            import random
            import string
            timestamp_ms = int(datetime.now().timestamp() * 1000)
            rand4 = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
            session_id = f"mi-{timestamp_ms}-{rand4}"
            self.current_mi_session_id = session_id
            self._update_mi_session_display()
            msg = request_message(
                message_id=f"mi-start-{timestamp_ms}",
                source="xr",
                target="core",
                path="/xr/mi/training/start",
                payload={
                    "sessionId": session_id,
                    "trainingName": "left-right-foot",
                },
            )
            self._write_log(f"[MI训练] 开始训练, sessionId={session_id}")
            asyncio.create_task(self._send_mi_training_request(msg))
        else:
            self._write_log("[MI训练] 会话未激活，无法开始训练")

    def _mi_training_stop(self):
        """停止 MI 训练"""
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            if self.current_mi_session_id == "-":
                self._write_log("[MI训练] 没有正在进行的训练会话")
                return
            msg = request_message(
                message_id=f"mi-stop-{int(datetime.now().timestamp() * 1000)}",
                source="xr",
                target="core",
                path="/xr/mi/training/stop",
                payload={
                    "sessionId": self.current_mi_session_id,
                },
            )
            self._write_log(f"[MI训练] 停止训练, sessionId={self.current_mi_session_id}")
            asyncio.create_task(self._send_mi_training_request(msg))
            self.current_mi_session_id = "-"
            self._update_mi_session_display()
        else:
            self._write_log("[MI训练] 会话未激活，无法停止训练")

    async def _send_mi_training_request(self, msg: Message):
        """发送 MI 训练请求到 core"""
        try:
            await self.send_to_writer(msg)
        except Exception as error:
            self._write_log(f"[MI训练] 请求发送异常: {error}")

    def _update_mi_session_display(self):
        """更新 MI session 显示"""
        try:
            self.query_one("#mi-session-display", Static).update(
                f"SessionID: {self.current_mi_session_id}"
            )
        except Exception:
            pass

    def _update_mi_predict_session_display(self):
        try:
            self.query_one("#mi-predict-session-display", Static).update(
                f"SessionID: {self.current_mi_predict_session_id}"
            )
        except Exception:
            pass

    def _eeg_to_text_start(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            import random
            import string
            timestamp_ms = int(datetime.now().timestamp() * 1000)
            rand4 = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
            session_id = f"eeg-{timestamp_ms}-{rand4}"
            self.current_eeg_to_text_session_id = session_id
            self._update_eeg_to_text_session_display()
            msg = create_eeg_to_text_start_message(session_id)
            self._write_log(f"[EEGToText] 开始, sessionId={session_id}")
            asyncio.create_task(self._send_eeg_to_text_request(msg))
        else:
            self._write_log("[EEGToText] 会话未激活，无法开始")

    def _eeg_to_text_stop(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            if self.current_eeg_to_text_session_id == "-":
                self._write_log("[EEGToText] 没有正在进行的会话")
                return
            msg = create_eeg_to_text_stop_message(self.current_eeg_to_text_session_id)
            self._write_log(f"[EEGToText] 停止, sessionId={self.current_eeg_to_text_session_id}")
            asyncio.create_task(self._send_eeg_to_text_request(msg))
            self.current_eeg_to_text_session_id = "-"
            self._update_eeg_to_text_session_display()
        else:
            self._write_log("[EEGToText] 会话未激活，无法停止")

    async def _send_eeg_to_text_request(self, msg: Message):
        try:
            await self.send_to_writer(msg)
        except Exception as error:
            self._write_log(f"[EEGToText] 请求发送异常: {error}")

    def _send_eeg_to_text_marker(self, marker_type: str, phase: str | None = None):
        if self.session_mgr.state != ConnectionState.ACTIVE or not self.session_mgr.session:
            self._write_log("[EEGToText] 会话未激活，无法上报 Marker")
            return
        if self.current_eeg_to_text_session_id == "-":
            self._write_log("[EEGToText] 没有正在进行的会话，无法上报 Marker")
            return

        payload = {
            "paradigm": "eeg_to_text",
            "sessionId": self.current_eeg_to_text_session_id,
            "trialId": f"trial-{self.current_eeg_to_text_session_id}",
            "text": "你好",
        }
        if marker_type == "char_highlight":
            payload.update(
                {
                    "char": "你",
                    "index": 0,
                    "durationMs": 120,
                }
            )
            if phase:
                payload["phase"] = phase

        marker = create_marker_message(
            marker_type,
            "manual_button",
            payload,
        )
        phase_text = f"/{phase}" if phase else ""
        self._write_log(f"[EEGToText] 上报Marker: {marker_type}{phase_text}")
        asyncio.create_task(self._send_marker_task(marker))

    def _update_eeg_to_text_session_display(self):
        try:
            self.query_one("#eeg-text-session-display", Static).update(
                f"SessionID: {self.current_eeg_to_text_session_id}"
            )
        except Exception:
            pass

    def _eeg_to_image_start(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            import random
            import string
            timestamp_ms = int(datetime.now().timestamp() * 1000)
            rand4 = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
            session_id = f"img-{timestamp_ms}-{rand4}"
            self.current_eeg_to_image_session_id = session_id
            self._update_eeg_to_image_session_display()
            msg = create_eeg_to_image_start_message(session_id)
            self._write_log(f"[EEGToImage] 开始, sessionId={session_id}")
            asyncio.create_task(self._send_eeg_to_image_request(msg))
        else:
            self._write_log("[EEGToImage] 会话未激活，无法开始")

    def _eeg_to_image_stop(self):
        if self.session_mgr.state == ConnectionState.ACTIVE and self.session_mgr.session:
            if self.current_eeg_to_image_session_id == "-":
                self._write_log("[EEGToImage] 没有正在进行的会话")
                return
            msg = create_eeg_to_image_stop_message(self.current_eeg_to_image_session_id)
            self._write_log(f"[EEGToImage] 停止, sessionId={self.current_eeg_to_image_session_id}")
            asyncio.create_task(self._send_eeg_to_image_request(msg))
            # 模拟收到 taskId
            self.current_eeg_to_image_task_id = f"task-{self.current_eeg_to_image_session_id}"
            self.query_one("#eeg-image-task-id", Static).update(f"TaskID: {self.current_eeg_to_image_task_id}")
            self.current_eeg_to_image_session_id = "-"
            self._update_eeg_to_image_session_display()
        else:
            self._write_log("[EEGToImage] 会话未激活，无法停止")

    async def _send_eeg_to_image_request(self, msg: Message):
        try:
            await self.send_to_writer(msg)
        except Exception as error:
            self._write_log(f"[EEGToImage] 请求发送异常: {error}")

    def _update_eeg_to_image_session_display(self):
        try:
            self.query_one("#eeg-image-session-display", Static).update(
                f"SessionID: {self.current_eeg_to_image_session_id}"
            )
        except Exception:
            pass

    def _eeg_to_image_get_result(self):
        """获取 EEG 转图像结果"""
        if self.current_eeg_to_image_task_id == "-":
            self._write_log("[EEGToImage] 没有 TaskID，请先停止录制")
            return
        self._write_log(f"[EEGToImage] 获取结果, taskId={self.current_eeg_to_image_task_id}")
        # TODO: 调用 backend /api/eeg/image/result 接口获取图像 URL
        # 模拟结果
        self._write_log(f"[EEGToImage] 结果: status=completed, image_url=https://example.com/results/{self.current_eeg_to_image_task_id}/image.png")
        self._set_last_result(f"图像: https://example.com/results/{self.current_eeg_to_image_task_id}/image.png")

    def _copy_logs(self):
        text = "\n".join(self.log_lines)
        self.app.copy_to_clipboard(text)
        self._write_log("日志已复制到剪贴板")

    def _clear_logs(self):
        self.log_lines = []
        try:
            self.query_one("#log", TextArea).text = ""
        except Exception:
            pass
        self._write_log("日志已清空")

    def _update_last_result(self, msg: Message):
        payload = msg.payload
        if msg.path == "/xr/ssvep/classify":
            result = payload.get("result", "-")
            self._set_last_result(f"结果: SSVEP result={result}")
            return
        if msg.path == "/xr/mi/prepare":
            status = payload.get("status", "-")
            message = payload.get("message", "-")
            self._set_last_result(f"结果: MI prepare status={status} message={message}")
            return
        if msg.path == "/xr/mi/classify":
            result = payload.get("result", "-")
            self._set_last_result(f"结果: MI result={result}")
            return
        label = payload.get("label", "-")
        score = payload.get("score", "-")
        marker_type = payload.get("markerType", "-")
        marker_id = payload.get("markerId", "-")
        self._set_last_result(
            f"结果: {marker_type} | ID {marker_id} | Label {label} | Score {score}"
        )

    def _update_last_eeg_preview(self, msg: Message):
        payload = msg.payload
        sample_rate = payload.get("samplingRate", "-")
        channel_count = payload.get("channelCount", "-")
        frame_count = payload.get("sampleCount", "-")
        channel_labels = payload.get("channelLabels") or []
        first_label = channel_labels[0] if isinstance(channel_labels, list) and channel_labels else "--"
        shape = payload.get("shape") or ["-", "-"]
        self._set_last_result(
            f"Preview: {sample_rate}Hz | {channel_count}ch | {first_label} | {frame_count} pts | {shape[0]}x{shape[1]}"
        )
        self._write_log(
            f"收到 EEG Preview: rate={sample_rate}Hz channels={channel_count} samples={frame_count} first={first_label}"
        )

    def _set_last_result(self, text: str):
        self.last_marker_result = text
        try:
            self.query_one("#last-result", Static).update(text)
        except Exception:
            pass


def main():
    app = XRApp()
    app.run()
