use std::{
    collections::HashMap,
    fs::OpenOptions,
    io::Write as _,
    io::{BufRead, BufReader},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{Arc, Mutex, OnceLock},
    thread,
};

use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager, Runtime, State};
use tokio::{
    sync::oneshot,
    time::{timeout, Duration},
};

use crate::comm::protocol::{WireMessage, KIND_ERROR, KIND_RESPONSE};
use crate::commands::session::{send_vr_request_via_state, SessionState};

type PendingReplyMap = Arc<Mutex<HashMap<String, oneshot::Sender<WireMessage>>>>;

const EEG_CHANNEL_LABELS: [&str; 32] = [
    "FP2", "AF2", "F4", "F8", "FC2", "FC4", "FT8", "CZ", "T7", "C3", "FT7", "FC3", "F7", "F3",
    "FZ", "FP1", "O2", "A2", "P8", "P4", "TP8", "CP4", "T8", "C4", "CP3", "TP7", "PZ", "P3", "P7",
    "A1", "OZ", "O1",
];

#[derive(Default, Clone)]
pub struct PythonSidecarState {
    child: Arc<Mutex<Option<Child>>>,
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    pending_replies: PendingReplyMap,
}

impl PythonSidecarState {
    fn reconcile_child_state(&self) -> Result<bool, String> {
        let mut child_guard = self.child.lock().map_err(|e| e.to_string())?;
        let mut stdin_guard = self.stdin.lock().map_err(|e| e.to_string())?;

        let Some(child) = child_guard.as_mut() else {
            *stdin_guard = None;
            return Ok(false);
        };

        match child.try_wait().map_err(|error| error.to_string())? {
            Some(_) => {
                *child_guard = None;
                *stdin_guard = None;
                Ok(false)
            }
            None => Ok(true),
        }
    }

    fn take_child(&self) -> Result<Option<Child>, String> {
        self.child
            .lock()
            .map_err(|e| e.to_string())
            .map(|mut g| g.take())
    }

    fn replace_child(&self, child: Option<Child>) -> Result<(), String> {
        self.child
            .lock()
            .map_err(|e| e.to_string())
            .map(|mut g| *g = child)
    }

    fn replace_stdin(&self, stdin: Option<ChildStdin>) -> Result<(), String> {
        self.stdin
            .lock()
            .map_err(|e| e.to_string())
            .map(|mut g| *g = stdin)
    }

    fn has_child(&self) -> Result<bool, String> {
        self.reconcile_child_state()
    }

    fn write_request(&self, request: &WireMessage) -> Result<(), String> {
        use std::io::Write;

        if !self.reconcile_child_state()? {
            return Err("Python sidecar 进程未运行".to_string());
        }

        let mut stdin = self.stdin.lock().map_err(|e| e.to_string())?;
        let stdin = stdin
            .as_mut()
            .ok_or_else(|| "Python sidecar stdin 不可用".to_string())?;
        let encoded = serde_json::to_string(request).map_err(|error| error.to_string())?;
        log_python_debug(&format!(
            "core_py write_request id={} path={} payload={}",
            request.id,
            request.path,
            summarize_payload(&request.payload),
        ));
        stdin
            .write_all(encoded.as_bytes())
            .and_then(|_| stdin.write_all(b"\n"))
            .and_then(|_| stdin.flush())
            .map_err(|error| format!("发送 Python 请求失败: {error}"))
    }

    fn register_pending_reply(
        &self,
        request_id: &str,
    ) -> Result<oneshot::Receiver<WireMessage>, String> {
        let (tx, rx) = oneshot::channel();
        self.pending_replies
            .lock()
            .map_err(|e| e.to_string())?
            .insert(request_id.to_string(), tx);
        Ok(rx)
    }

    fn clear_pending_reply(&self, request_id: &str) -> Result<(), String> {
        self.pending_replies
            .lock()
            .map_err(|e| e.to_string())?
            .remove(request_id);
        Ok(())
    }

    pub fn shutdown(&self) {
        let _ = self.replace_stdin(None);
        if let Ok(Some(mut child)) = self.take_child() {
            // Closing stdin requests EOF cleanup; bound the grace period for stuck SDK calls.
            let deadline = std::time::Instant::now() + std::time::Duration::from_secs(3);
            while std::time::Instant::now() < deadline {
                if matches!(child.try_wait(), Ok(Some(_))) { return; }
                thread::sleep(std::time::Duration::from_millis(25));
            }
            #[cfg(target_os = "windows")]
            {
                use std::os::windows::process::CommandExt;
                // Windows 上 PyInstaller 会 spawn 子进程，child.kill() 只杀引导进程，
                // 必须用 taskkill /T 杀整个进程树
                let pid = child.id();
                let _ = std::process::Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &pid.to_string()])
                    .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
                    .status();
                let _ = child.wait();
            }
            #[cfg(not(target_os = "windows"))]
            {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

/// 获取项目根目录
fn project_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("project root")
        .to_path_buf()
}

/// 获取开发模式下的 Python 命令和 bci-py 入口脚本路径
fn get_dev_python_command() -> Result<(PathBuf, PathBuf), String> {
    let python_exe = if cfg!(target_os = "windows") {
        project_root()
            .join(".venv")
            .join("Scripts")
            .join("python.exe")
    } else {
        project_root().join(".venv").join("bin").join("python3")
    };

    if !python_exe.exists() {
        return Err(format!(
            "开发模式需要 .venv/Scripts/python.exe，请先创建虚拟环境: {}",
            python_exe.display()
        ));
    }

    let entry_script = project_root().join("bci-py").join("python_demo.py");
    if !entry_script.exists() {
        return Err(format!("未找到入口脚本: {}", entry_script.display()));
    }

    Ok((python_exe, entry_script))
}

/// 判断是否在开发模式
#[cfg(debug_assertions)]
fn is_dev_mode(_app: &AppHandle<impl Runtime>) -> bool {
    true
}

#[cfg(not(debug_assertions))]
fn is_dev_mode(_app: &AppHandle<impl Runtime>) -> bool {
    false
}

/// 查找 bci-py.exe 可执行文件
fn find_sidecar_executable(app: Option<&AppHandle<impl Runtime>>) -> Result<PathBuf, String> {
    // 从可执行文件同级目录查找（bci-py.exe 与 mindsoul.exe 在同一目录）
    if let Some(executable_dir) = std::env::current_exe()
        .ok()
        .and_then(|path| path.parent().map(|p| p.to_path_buf()))
    {
        // 直接在 exe 同级目录
        let exe_path = executable_dir.join("bci-py.exe");
        if exe_path.exists() {
            return Ok(exe_path);
        }

        // resources/sidecars/bci-py/bci-py.exe (旧路径，兼容)
        let exe_path = executable_dir
            .join("resources")
            .join("sidecars")
            .join("bci-py")
            .join("bci-py.exe");
        if exe_path.exists() {
            return Ok(exe_path);
        }

        // macOS .app bundle 结构
        if executable_dir.file_name().and_then(|n| n.to_str()) == Some("MacOS") {
            if let Some(contents_dir) = executable_dir.parent() {
                let exe_path = contents_dir.join("MacOS").join("bci-py.exe");
                if exe_path.exists() {
                    return Ok(exe_path);
                }
            }
        }
    }

    // 从 app 资源目录查找
    if let Some(app_handle) = app {
        if let Ok(resource_dir) = app_handle.path().resource_dir() {
            let exe_path = resource_dir
                .join("sidecars")
                .join("bci-py")
                .join("bci-py.exe");
            if exe_path.exists() {
                return Ok(exe_path);
            }
        }
    }

    Err("未找到 bci-py.exe，请确保已正确打包 Python sidecar".to_string())
}

#[tauri::command]
pub fn run_python_sidecar_once<R: Runtime>(
    app: AppHandle<R>,
    state: State<'_, PythonSidecarState>,
) -> Result<Value, String> {
    let mut command = if is_dev_mode(&app) {
        // 开发模式：使用 Python 源码
        let (python_exe, entry_script) = get_dev_python_command()?;
        let mut cmd = Command::new(&python_exe);
        cmd.arg(&entry_script);
        cmd
    } else {
        // 生产模式：使用编译好的 exe
        let exe_path = find_sidecar_executable(Some(&app))?;
        Command::new(&exe_path)
    };
    // 开发模式下不隐藏窗口，便于调试
    if !is_dev_mode(&app) {
        configure_sidecar_command(&mut command);
    }

    let output = command
        .arg("once")
        .output()
        .map_err(|error| format!("启动 Python sidecar 失败: {error}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!("Python sidecar 执行失败: {}", stderr.trim()));
    }

    let stdout = String::from_utf8(output.stdout).map_err(|error| error.to_string())?;
    let line = stdout
        .lines()
        .find(|candidate| !candidate.trim().is_empty())
        .ok_or_else(|| {
            let stderr = String::from_utf8_lossy(&output.stderr);
            format!("Python sidecar 没有输出. stderr: {}", stderr.trim())
        })?;

    let parsed = parse_python_message(line)?;
    Ok(parsed.payload)
}

#[tauri::command]
pub fn start_python_sidecar_stream<R: Runtime>(
    app: AppHandle<R>,
    state: State<'_, PythonSidecarState>,
) -> Result<String, String> {
    if state.child.lock().map_err(|e| e.to_string())?.is_some() {
        return Ok("python sidecar stream already running".to_string());
    }

    let (mut command, working_dir) = if is_dev_mode(&app) {
        // 开发模式：使用 Python 源码
        let (python_exe, entry_script) = get_dev_python_command()?;
        log_python_debug(&format!(
            "core_py start_stream dev mode python={} entry={}",
            python_exe.display(),
            entry_script.display(),
        ));
        let mut cmd = Command::new(&python_exe);
        cmd.arg(&entry_script);
        let working_dir = entry_script.parent().unwrap().to_path_buf();
        (cmd, working_dir)
    } else {
        // 生产模式：使用编译好的 exe
        let exe_path = find_sidecar_executable(Some(&app))?;
        log_python_debug(&format!("core_py start_stream exe={}", exe_path.display(),));
        let working_dir = exe_path.parent().unwrap().to_path_buf();
        (Command::new(&exe_path), working_dir)
    };

    // 使用与 Rust core 相同的日志目录
    let log_dir = crate::logging::log_dir();
    std::fs::create_dir_all(&log_dir).ok();

    // 开发模式下不隐藏窗口，便于调试
    if !is_dev_mode(&app) {
        configure_sidecar_command(&mut command);
    }
    // 设置环境变量
    command.env("BCI_LOG_DIR", &log_dir);
    command.env("PYTHONUTF8", "1");
    command.env("PYTHONIOENCODING", "utf-8");
    // 支持模拟器模式：BCI_SDK_MODE=simulator 使用 eeg_simulator 替代真实 SDK
    if let Ok(sdk_mode) = std::env::var("BCI_SDK_MODE") {
        command.env("BCI_SDK_MODE", sdk_mode);
    }

    log_python_debug(&format!("core_py log_dir={}", log_dir.display()));

    let mut child = command
        .arg("stream")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| format!("启动 Python stream 失败: {error}"))?;

    let child_id = child.id();
    log_python_debug(&format!("core_py child spawned pid={:?}", child_id));

    let stdin = child
        .stdin
        .take()
        .ok_or_else(|| "Python stream stdin 不可用".to_string())?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "Python stream stdout 不可用".to_string())?;
    let stderr = child
        .stderr
        .take()
        .ok_or_else(|| "Python stream stderr 不可用".to_string())?;

    state.replace_stdin(Some(stdin))?;
    state.replace_child(Some(child))?;

    let app_handle = app.clone();
    let pending_replies = state.pending_replies.clone();
    thread::spawn(move || {
        let mut reader = BufReader::new(stdout);
        let mut line_buf = Vec::new();
        while let Ok(n) = reader.read_until(b'\n', &mut line_buf) {
            if n == 0 {
                break;
            }
            let raw = String::from_utf8_lossy(&line_buf);
            let raw = raw.trim();
            if !raw.is_empty() {
                log_python_debug(&format!("core_py stdout raw={}", raw));
                match parse_python_message(&raw) {
                    Ok(message) => {
                        if resolve_pending_reply(&pending_replies, &message) {
                            line_buf.clear();
                            continue;
                        }
                        handle_python_message(app_handle.clone(), &message);
                        // Preview and status_changed are emitted by the handler. Never
                        // broadcast the full EEG matrix or duplicate status events.
                        if !matches!(message.path.as_str(), "/bci/eeg/push" | "/bci/device/status_changed") {
                            let _ = app_handle.emit("protocol_message", &message);
                        }
                        // Raw EEG stays in Python for recording/training; the UI receives
                        // one compact preview only, without legacy full-matrix broadcasts.
                    }
                    Err(error) => {
                        // 非 JSON 协议格式的输出，作为日志消息发送到前端
                        log_python_debug(&format!(
                            "core_py stdout non_json_log={} raw={}",
                            error, raw
                        ));
                        // 发送非 JSON 输出作为日志事件
                        let log_payload = serde_json::json!({
                            "level": "info",
                            "source": "sdk",
                            "message": raw,
                        });
                        let _ = app_handle.emit("python-sdk-log", log_payload);
                    }
                }
            }
            line_buf.clear();
        }
    });

    let app_handle = app.clone();
    thread::spawn(move || {
        let reader = BufReader::new(stderr);
        for line in reader.lines() {
            match line {
                Ok(raw) if !raw.trim().is_empty() => {
                    log_python_debug(&format!("core_py stderr raw={raw}"));
                    let _ = app_handle.emit("python-demo-error", Value::String(raw));
                }
                Ok(_) => {}
                Err(_) => break,
            }
        }
        log_python_debug("core_py stderr reader thread exiting");
    });

    // 启动一个线程监控 Python 进程状态
    let app_handle = app.clone();
    thread::spawn(move || {
        // 等待子进程状态变化（这里简化处理，只是延迟检查）
        thread::sleep(Duration::from_secs(2));
        // 这里只是日志，实际进程状态由 reconcile_child_state 处理
        log_python_debug("core_py process monitor: checked after 2 seconds");
    });

    Ok("python sidecar stream started".to_string())
}

#[tauri::command]
pub fn stop_python_sidecar_stream(state: State<'_, PythonSidecarState>) -> Result<String, String> {
    state.replace_stdin(None)?;
    match state.take_child()? {
        Some(mut child) => {
            #[cfg(target_os = "windows")]
            {
                use std::os::windows::process::CommandExt;
                let pid = child.id();
                std::process::Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &pid.to_string()])
                    .creation_flags(0x0800_0000)
                    .status()
                    .map_err(|error| format!("停止 Python stream 失败: {error}"))?;
                let _ = child.wait();
            }
            #[cfg(not(target_os = "windows"))]
            {
                child
                    .kill()
                    .map_err(|error| format!("停止 Python stream 失败: {error}"))?;
                let _ = child.wait();
            }
            Ok("python sidecar stream stopped".to_string())
        }
        None => Ok("python sidecar stream not running".to_string()),
    }
}

pub async fn protocol_request_to_python<R: Runtime>(
    app: AppHandle<R>,
    state: State<'_, PythonSidecarState>,
    request: &WireMessage,
) -> Result<WireMessage, String> {
    let mut normalized = normalize_python_request(request);
    let usage_account = app.state::<crate::backend::api::BackendSessionState>().current_user_id().await;
    let task=crate::model_usage::request_task(&normalized.path,&normalized.payload);
    let selected=crate::model_usage::mode(&app,&task).await;
    if normalized.path=="/bci/model/image32/sample" || normalized.path.contains("predict") || normalized.path.contains("classif") || normalized.path.ends_with("/train") || normalized.path.ends_with("/v26-prepare") {
        crate::model_usage::preflight(&app).await?;
    }
    normalized.payload["usageMode"]=serde_json::json!(selected);
    let app_for_usage = app.clone();
    let mut response = match normalized.path.as_str() {
        "/bci/stream/start" => {
            ensure_python_process_running(app, &state)?;
            forward_request_to_python(&state, &normalized).await
        }
        "/bci/stream/stop" => {
            if !state.has_child()? {
                return Ok(WireMessage::response(
                    &response_id(&normalized.id),
                    &normalized.id,
                    "py",
                    "web",
                    &request.path,
                    now_ts(),
                    serde_json::json!({}),
                ));
            }
            forward_request_to_python(&state, &normalized).await
        }
        _ => {
            ensure_python_process_running(app, &state)?;
            forward_request_to_python(&state, &normalized).await
        }
    }?;
    if response.kind == KIND_RESPONSE {
        let prediction = matches!(normalized.path.as_str(), "/bci/model/image32/sample" | "/bci/intent/train" | "/bci/intent/predict" | "/bci/mi/workbench/predict" | "/bci/model/predict" | "/xr/ssvep/classify" | "/bci/classification/run");
        if (prediction || (normalized.path == "/bci/attention/predict" && response.payload["valid"] == true)) && response.payload.get("model_input_usage").is_none() && response.payload["usage_record_id"].is_null() {
            return Err("模型未返回有效计量信息，未确认 Token 结算，请重试".into());
        }
        if response.payload.get("usage_record_id").is_some() && !response.payload["usage_record_id"].is_null() {
            let b=&response.payload["brain_token_billing"];
            if usage_account.is_none() || app_for_usage.state::<crate::backend::api::BackendSessionState>().current_user_id().await != usage_account {
                return Err("账户已切换，请重新运行任务".into());
            }
            if b["billingEnabled"] != true || !(b["applied"]==true || b["idempotent"]==true || b["mode"]=="no_billable_usage") {
                return Err("Token 结算未确认".into());
            }
            let _=app_for_usage.emit("brain_token_usage",serde_json::json!({"task_type":task,"brain_token_usage":response.payload["brain_token_usage"],"brain_token_billing":b}));
        } else if let Some(mut usage) = response.payload.get("model_input_usage").cloned() {
            if usage_account.is_none() || app_for_usage.state::<crate::backend::api::BackendSessionState>().current_user_id().await != usage_account {
                return Err("账户已切换，请重新运行任务".into());
            }
            if usage.get("usageMode").is_none(){usage["usageMode"]=serde_json::json!(selected);}
            let receipt = crate::model_usage::queue_usage(&app_for_usage, &usage).await?;
            response.payload["brain_token_usage"] = receipt["brain_token_usage"].clone();
            response.payload["brain_token_billing"] = receipt["brain_token_billing"].clone();
        }
    }
    Ok(response)
}

fn normalize_python_request(request: &WireMessage) -> WireMessage {
    let mut normalized = request.clone();
    normalized.path = match request.path.as_str() {
        "/web/marker/report" => "/xr/marker/report".to_string(),
        "/web/ssvep/classify" => "/xr/ssvep/classify".to_string(),
        _ => request.path.clone(),
    };
    normalized
}

fn ensure_python_process_running<R: Runtime>(
    app: AppHandle<R>,
    state: &State<'_, PythonSidecarState>,
) -> Result<(), String> {
    if state.has_child()? {
        return Ok(());
    }
    start_python_sidecar_stream(app, state.clone()).map(|_| ())
}

async fn forward_request_to_python(
    state: &State<'_, PythonSidecarState>,
    request: &WireMessage,
) -> Result<WireMessage, String> {
    let receiver = state.register_pending_reply(&request.id)?;
    let writer_state = state.inner().clone();
    let outgoing = request.clone();

    // connect 操作需要等待硬件连接，使用较长超时
    let timeout_secs = if matches!(request.path.as_str(), "/bci/collection/export" | "/bci/recording/export") {
        180
    } else if request.path == "/bci/ssvep/calibration/restore" {
        120
    } else if matches!(request.path.as_str(), "/bci/model/predict" | "/bci/model/image32/sample") {
        200
    } else if request.path == "/bci/device/impedance" {
        20
    } else if request.path.contains("/connect") {
        20
    } else {
        10
    };
    let operation = async move {
        tauri::async_runtime::spawn_blocking(move || writer_state.write_request(&outgoing))
            .await.map_err(|error| error.to_string())??;
        receiver.await.map_err(|_| "Python 响应通道已关闭".to_string())
    };
    let result = timeout(Duration::from_secs(timeout_secs), operation).await;
    // Also clean up failed sends; a dead pipe must not leak a pending reply.
    state.clear_pending_reply(&request.id)?;
    match result {
        Ok(Ok(message)) if message.kind == KIND_RESPONSE || message.kind == KIND_ERROR => {
            Ok(message)
        }
        Ok(Ok(_)) => Err("Python 返回了不支持的消息类型".to_string()),
        Ok(Err(error)) => Err(error),
        Err(_) => Err("等待 Python 响应超时".to_string()),
    }
}

#[cfg(target_os = "windows")]
fn configure_sidecar_command(command: &mut Command) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    command.creation_flags(CREATE_NO_WINDOW);
}

#[cfg(not(target_os = "windows"))]
fn configure_sidecar_command(_: &mut Command) {}

fn parse_python_message(line: &str) -> Result<WireMessage, String> {
    let parsed: WireMessage =
        serde_json::from_str(line).map_err(|error| format!("无效 JSON: {error}"))?;
    if parsed.kind.is_empty() {
        return Err("缺少 kind 字段".to_string());
    }
    if parsed.path.is_empty() {
        return Err("缺少 path 字段".to_string());
    }
    Ok(parsed)
}

fn response_id(request_id: &str) -> String {
    format!("{request_id}:response")
}

fn resolve_pending_reply(pending_replies: &PendingReplyMap, message: &WireMessage) -> bool {
    let Some(reply_to) = message.reply_to.as_deref() else {
        return false;
    };

    let Ok(mut pending) = pending_replies.lock() else {
        return false;
    };
    let Some(sender) = pending.remove(reply_to) else {
        return false;
    };
    log_python_message_debug(
        "core_py reply",
        message,
        Some(format!("replyTo={reply_to}")),
    );
    let _ = sender.send(message.clone());
    true
}

fn handle_python_message<R: Runtime>(app: AppHandle<R>, message: &WireMessage) {
    log_python_message_debug("core_py unsolicited", message, None);

    if message.path == "/bci/eeg/push" {
        // The raw 32ch x 2000Hz JSON payload is intentionally NOT emitted into the
        // WebView. Recording already happens in the Python sidecar before this point.
        // Sending the full matrix to JS caused severe UI stalls during acceptance tests.
        // The UI receives only the compact preview below; raw data remains untouched
        // for BDF recording and algorithm use.
        if let Some(preview_payload) = build_eeg_preview_payload(&message.payload) {
            emit_and_forward_eeg_preview(app, message, preview_payload);
            return;
        }
    }

    if message.path == "/bci/device/status_changed" {
        let _ = app.emit("protocol_message", message);
        return;
    }

    let Some((path, payload)) = xr_forward_request(message) else {
        return;
    };
    let xr_message = WireMessage::request(
        &xr_forward_message_id(&path),
        "core",
        "xr",
        &path,
        now_ts(),
        payload.clone(),
    );
    log_xr_forward_info(
        message.path.as_str(),
        xr_message.path.as_str(),
        &xr_message.payload,
    );
    // XR receives its own transport; do not rebroadcast this frame to every WebView.
    tauri::async_runtime::spawn(async move {
        let session_state = app.state::<SessionState>();
        if session_state.is_active().await {
            let _ = send_vr_request_via_state(&session_state, path, payload).await;
        }
    });
}

fn emit_and_forward_eeg_preview<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
    preview_payload: Value,
) {
    let preview_message = WireMessage::request(
        &format!("{}:preview", message.id),
        "core",
        "web",
        "/bci/eeg/preview",
        now_ts(),
        preview_payload.clone(),
    );
    let _ = app.emit("protocol_message", &preview_message);

    let xr_message = WireMessage::request(
        &xr_forward_message_id("/bci/eeg/preview"),
        "core",
        "xr",
        "/bci/eeg/preview",
        now_ts(),
        preview_payload.clone(),
    );
    log_xr_forward_info(
        message.path.as_str(),
        xr_message.path.as_str(),
        &xr_message.payload,
    );
    // XR receives its own transport; do not rebroadcast this frame to every WebView.
    tauri::async_runtime::spawn(async move {
        let session_state = app.state::<SessionState>();
        if session_state.is_active().await {
            let _ = send_vr_request_via_state(
                &session_state,
                "/bci/eeg/preview".to_string(),
                preview_payload,
            )
            .await;
        }
    });
}

fn classification_result_to_xr_payload(message: &WireMessage) -> Value {
    serde_json::json!({
        "markerId": message.payload["markerId"].clone(),
        "markerType": message.payload["markerType"].clone(),
        "label": message.payload["label"].clone(),
        "score": message.payload["score"].clone(),
    })
}

fn build_eeg_preview_payload(payload: &Value) -> Option<Value> {
    let seq = payload.get("seq")?.clone();
    let received_at = payload.get("receivedAt")?.clone();
    let data = payload.get("data")?.as_array()?;

    let preview_data: Vec<Value> = data
        .iter()
        .map(downsample_channel_values)
        .collect::<Option<Vec<_>>>()?;

    let channel_count = preview_data.len();
    let sample_count = preview_data.first()?.as_array()?.len();
    let input_sample_count = data.first()?.as_array()?.len();
    if sample_count == 0 {
        return None;
    }

    let input_rate = payload
        .get("samplingRate")
        .and_then(Value::as_u64)
        .unwrap_or(2000);
    let preview_rate = ((input_rate as f64) * (sample_count as f64) / (input_sample_count as f64))
        .round()
        .max(1.0) as u64;
    let channel_labels = payload
        .get("channelLabels")
        .cloned()
        .unwrap_or_else(eeg_channel_labels_value);

    Some(serde_json::json!({
        "seq": seq,
        "receivedAt": received_at,
        "samplingRate": preview_rate,
        "sourceSamplingRate": payload.get("sourceSamplingRate").cloned().unwrap_or(Value::from(input_rate)),
        "sourceEndSample": payload.get("sourceEndSample").cloned().unwrap_or(Value::Null),
        "displayOnly": true,
        "displayFilterApplied": payload.get("displayFilterApplied").cloned().unwrap_or(Value::from("raw")),
        "displayNotchApplied": payload.get("displayNotchApplied").cloned().unwrap_or(Value::from(0)),
        "rawRecordingUnchanged": payload.get("rawRecordingUnchanged").cloned().unwrap_or(Value::from(true)),
        "dataSource": payload.get("dataSource").cloned().unwrap_or(Value::Null),
        "channelCount": channel_count,
        "sampleCount": sample_count,
        "shape": [channel_count, sample_count],
        "data": preview_data,
        "channelLabels": channel_labels,
    }))
}

fn downsample_channel_values(channel: &Value) -> Option<Value> {
    let values = channel.as_array()?;
    if values.is_empty() {
        return None;
    }

    let bucket_count = 50usize.min(values.len());
    let mut downsampled = Vec::with_capacity(bucket_count);
    for bucket in 0..bucket_count {
        let start = bucket * values.len() / bucket_count;
        let end = ((bucket + 1) * values.len() / bucket_count).max(start + 1);
        let slice = &values[start..end];
        let mut sum = 0.0_f64;
        for value in slice {
            sum += value.as_f64()?;
        }
        downsampled.push(Value::from(sum / slice.len() as f64));
    }

    Some(Value::Array(downsampled))
}

fn xr_forward_request(message: &WireMessage) -> Option<(String, Value)> {
    match message.path.as_str() {
        "/bci/classification/result" => Some((
            "/xr/result/set".to_string(),
            classification_result_to_xr_payload(message),
        )),
        _ => None,
    }
}

fn eeg_channel_labels_value() -> Value {
    Value::Array(
        EEG_CHANNEL_LABELS
            .iter()
            .map(|label| Value::String((*label).to_string()))
            .collect(),
    )
}

fn xr_forward_message_id(path: &str) -> String {
    match path {
        "/xr/result/set" => "core-xr-result".to_string(),
        "/bci/eeg/preview" => "core-xr-eeg-preview".to_string(),
        _ => format!("core-xr-forward-{}", path.replace('/', "-")),
    }
}

fn now_ts() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

fn summarize_payload(payload: &Value) -> String {
    const MAX_LEN: usize = 240;
    let text = payload.to_string();
    summarize_text(&text, MAX_LEN)
}

fn log_python_debug(message: &str) {
    if let Some(key) = eeg_log_key_for_text(message) {
        if !should_log_eeg_key(key) {
            return;
        }
    }

    let rendered = summarize_debug_message(message);
    write_python_debug(&rendered);
}

fn write_python_debug(rendered: &str) {
    println!("{rendered}");

    let path = std::env::temp_dir().join("bci-python-debug.log");
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(file, "{rendered}");
    }
}

fn summarize_debug_message(message: &str) -> String {
    if is_eeg_log_message(message) {
        return summarize_text(message, 320);
    }
    message.to_string()
}

fn log_python_message_debug(prefix: &str, message: &WireMessage, extra: Option<String>) {
    if is_eeg_log_path(message.path.as_str()) && !should_log_eeg_key(message.path.as_str()) {
        return;
    }

    let extra = extra.map(|value| format!(" {value}")).unwrap_or_default();
    let rendered = summarize_debug_message(&format!(
        "{prefix}{extra} id={} kind={} path={} payload={}",
        message.id,
        message.kind,
        message.path,
        summarize_payload(&message.payload),
    ));
    write_python_debug(&rendered);
}

fn log_xr_forward_info(source_path: &str, target_path: &str, payload: &Value) {
    if (is_eeg_log_path(source_path) || is_eeg_log_path(target_path))
        && !should_log_eeg_key(target_path)
    {
        return;
    }

    tracing::info!(
        source_path = %source_path,
        target_path = %target_path,
        payload = %summarize_payload(payload),
        "转发消息到 XR"
    );
}

fn is_eeg_log_message(message: &str) -> bool {
    let eeg_markers = [
        "/bci/eeg/push",
        "/bci/eeg/preview",
        "/bci/eeg/raw",
        "\"channelCount\"",
        "\"sampleCount\"",
        "\"samplingRate\"",
        "\"data\":[[",
        "\"data\": [[",
    ];

    eeg_markers.iter().any(|marker| message.contains(marker))
}

fn eeg_log_key_for_text(message: &str) -> Option<&'static str> {
    if message.contains("/bci/eeg/raw") {
        Some("/bci/eeg/raw")
    } else if message.contains("/bci/eeg/push") {
        Some("/bci/eeg/push")
    } else if message.contains("/bci/eeg/preview") {
        Some("/bci/eeg/preview")
    } else {
        None
    }
}

fn is_eeg_log_path(path: &str) -> bool {
    matches!(path, "/bci/eeg/push" | "/bci/eeg/preview" | "/bci/eeg/raw")
}

fn should_log_eeg_key(key: &str) -> bool {
    const EEG_LOG_INTERVAL_MS: u64 = 10_000;
    static EEG_LOG_TIMES: OnceLock<Mutex<HashMap<String, u64>>> = OnceLock::new();

    let now = now_ts();
    let times = EEG_LOG_TIMES.get_or_init(|| Mutex::new(HashMap::new()));
    let Ok(mut guard) = times.lock() else {
        return true;
    };

    match guard.get(key).copied() {
        Some(last_ts) if now.saturating_sub(last_ts) < EEG_LOG_INTERVAL_MS => false,
        _ => {
            guard.insert(key.to_string(), now);
            true
        }
    }
}

fn summarize_text(text: &str, max_len: usize) -> String {
    crate::logging::truncate_string(text, max_len)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replay_start_log_with_chinese_device_name_does_not_panic() {
        // This is the first /bci/log message emitted by the actual replay stream.
        // Its 240-byte payload limit used to land inside the Chinese device name.
        let payload = serde_json::json!({
            "level": "info",
            "message": "DEBUG: adapter status={'status': 'connected', 'streaming': True, 'clientIp': 'local-replay', 'sdkVersion': 'virtual-replay-v1', 'sdkPath': 'offline_replay', 'deviceProfileId': 'offline_replay', 'deviceName': '离线回放虚拟设备（测试）', 'samplingRate': 500, 'channelCount': 32}",
        });
        let text = payload.to_string();
        assert!(text.len() > 240);
        assert!(!text.is_char_boundary(240));
        let summary = summarize_payload(&payload);
        assert!(summary.ends_with("..."));
        assert!(text.starts_with(summary.trim_end_matches("...")));
        let preview_log = format!("/bci/eeg/preview {}", "脑电🧠".repeat(80));
        assert!(summarize_debug_message(&preview_log).ends_with("..."));
    }

    #[test]
    fn parses_valid_python_json_line() {
        let parsed = parse_python_message(
            r#"{"id":"py-1","replyTo":"web-1","source":"py","target":"core","kind":"response","path":"/bci/classification/run","ts":123,"payload":{"message":"hello"}}"#,
        ).expect("should parse");

        assert_eq!(parsed.kind, "response");
        assert_eq!(parsed.ts, 123);
        assert_eq!(parsed.payload["message"], "hello");
    }

    #[test]
    fn rejects_line_without_kind() {
        let error = parse_python_message(
            r#"{"id":"py-1","source":"py","target":"core","kind":"","path":"/bci/run","ts":123,"payload":{}}"#,
        ).unwrap_err();
        assert!(error.contains("kind"));
    }

    #[test]
    fn builds_eeg_preview_payload() {
        let channel_a: Vec<u64> = (0..100u64).collect();
        let channel_b: Vec<u64> = (100..200u64).collect();
        let payload = serde_json::json!({
            "seq": 12,
            "receivedAt": 1711000000188u64,
            "samplingRate": 200,
            "channelCount": 2,
            "sampleCount": 100,
            "shape": [2, 100],
            "data": [channel_a, channel_b],
            "channelLabels": null,
        });

        let preview = build_eeg_preview_payload(&payload).expect("should build preview");
        assert_eq!(preview["seq"], 12);
        assert_eq!(preview["samplingRate"], 100);
        assert_eq!(preview["sourceSamplingRate"], 200);
        assert_eq!(preview["sampleCount"], 50);
        assert_eq!(preview["shape"], serde_json::json!([2, 50]));
        assert_eq!(preview["channelLabels"], eeg_channel_labels_value());
    }

    #[test]
    fn classification_result_to_xr_payload_works() {
        let message = parse_python_message(
            r#"{"id":"py-2","replyTo":null,"source":"py","target":"core","kind":"request","path":"/bci/classification/result","ts":123,"payload":{"markerId":"m-1","label":"left","score":0.93}}"#,
        ).unwrap();

        let payload = classification_result_to_xr_payload(&message);
        assert_eq!(payload["markerId"], "m-1");
        assert_eq!(payload["label"], "left");
        assert_eq!(payload["score"], 0.93);
    }

    #[test]
    fn normalizes_web_paths_before_forwarding_to_python() {
        let marker_request = WireMessage::request(
            "web-1",
            "web",
            "core",
            "/web/marker/report",
            123,
            serde_json::json!({}),
        );
        let normalized_marker = normalize_python_request(&marker_request);
        assert_eq!(normalized_marker.path, "/xr/marker/report");

        let ssvep_request = WireMessage::request(
            "web-2",
            "web",
            "core",
            "/web/ssvep/classify",
            124,
            serde_json::json!({}),
        );
        let normalized_ssvep = normalize_python_request(&ssvep_request);
        assert_eq!(normalized_ssvep.path, "/xr/ssvep/classify");
    }
}
