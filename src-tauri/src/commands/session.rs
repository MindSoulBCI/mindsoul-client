use std::{
    collections::HashMap,
    fs::{self, File},
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
    sync::{Arc, Mutex as StdMutex, OnceLock},
};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::{async_runtime::spawn, AppHandle, Emitter, Manager, Runtime, State};
use tokio::{sync::Mutex, time::sleep};
use zip::write::SimpleFileOptions;

use crate::{
    backend::{
        api::{AppConfigState, BackendApi, BackendSessionState},
        types::{
            CreateMiModelRecordRequest, CreateMiTrainingRecordRequest, MiLatestResourceResponse,
            MiModelRecord, MiTrainingRecord, PredictionReportRequest,
        },
    },
    bdf_recorder::BdfRecorder,
    comm::{
        protocol::WireMessage,
        reconnect::{linear_backoff_ms, RECONNECT_WINDOW_MS},
        types::DiscoveredDevice,
        vr_client::{
            connect_and_handshake, poll_incoming_messages, send_command, send_message,
            ConnectedVrSession,
        },
    },
    logging::{current_log_file_path, find_latest_log_file, log_dir},
    python_sidecar::{protocol_request_to_python, PythonSidecarState},
};

const DEFAULT_BACKEND_BASE_URL: &str = "https://mindsoul.cn";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TrainingRecordingStartParams {
    pub session_id: String,
    pub paradigm: String,
    pub training_name: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct EegToTextStartParams {
    pub session_id: String,
    pub training_name: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct EegToImageStartParams {
    pub session_id: String,
    pub training_name: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct EegToTextStopParams {
    pub session_id: String,
    pub dataset_key: Option<String>,
    pub task_key: Option<String>,
    pub real_subject_name: Option<String>,
    pub prompt_subject_key: Option<String>,
    pub batch_size: Option<u32>,
    pub pre_sec: Option<f64>,
    pub post_sec: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct EegToImageStopParams {
    pub session_id: String,
    pub label: Option<String>,
    pub trial_pad_before_sec: Option<f64>,
    pub trial_pad_after_sec: Option<f64>,
    pub manual_offset_seconds: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EnsureMiModelResult {
    pub local_model_dir: String,
    pub source: String,
    pub model_record: Option<MiModelRecord>,
    pub training_record: Option<MiTrainingRecord>,
}

#[derive(Debug, Clone, PartialEq)]
struct MiTrainingRequest {
    session_id: String,
    training_name: Option<String>,
    remark: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct XRContext {
    pub user_id: Option<u64>,
    pub connected_at: Option<u64>,
}

#[derive(Default)]
pub struct XRContextState {
    inner: Mutex<XRContext>,
}

impl XRContextState {
    pub async fn set_connected(&self, user_id: Option<u64>, connected_at: u64) {
        let mut context = self.inner.lock().await;
        context.user_id = user_id;
        context.connected_at = Some(connected_at);
    }

    pub async fn clear(&self) {
        let mut context = self.inner.lock().await;
        *context = XRContext::default();
    }

    pub async fn snapshot(&self) -> XRContext {
        self.inner.lock().await.clone()
    }
}

async fn resolve_protocol_user_id<R: Runtime>(
    app: &AppHandle<R>,
    message: &WireMessage,
) -> Option<u64> {
    if message.source == "web" {
        return app.state::<BackendSessionState>().current_user_id().await;
    }

    app.state::<XRContextState>().snapshot().await.user_id
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MiPrepareSnapshot {
    pub session_id: String,
    pub status: String,
    pub message: String,
    pub ready: bool,
    pub user_id: u64,
    pub local_model_dir: Option<String>,
    pub model_record: Option<MiModelRecord>,
    pub training_record: Option<MiTrainingRecord>,
    pub error_code: Option<String>,
    pub error_message: Option<String>,
    pub updated_at: u64,
}

#[derive(Default)]
pub struct MiPrepareState {
    inner: Mutex<HashMap<u64, MiPrepareSnapshot>>,
}

const MI_PREPARE_STALE_MS: u64 = 15_000;

impl MiPrepareState {
    pub async fn snapshot(&self, user_id: u64) -> Option<MiPrepareSnapshot> {
        self.inner.lock().await.get(&user_id).cloned()
    }

    pub async fn set(&self, snapshot: MiPrepareSnapshot) {
        self.inner.lock().await.insert(snapshot.user_id, snapshot);
    }

    pub async fn clear(&self, user_id: u64) {
        self.inner.lock().await.remove(&user_id);
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ConnectionStateSnapshot {
    pub state: String,
    pub session_id: String,
    pub device_id: String,
    pub error_code: String,
    pub updated_at: u64,
    pub last_command_id: String,
    pub last_command_action: String,
    pub last_command_result: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct TransportLogEntry {
    pub direction: String,
    pub peer: String,
    pub message: String,
    pub ts: u64,
}

pub struct SessionState {
    inner: Arc<Mutex<SessionRuntimeState>>,
    pub recorder: BdfRecorder,
}

impl Default for SessionState {
    fn default() -> Self {
        Self {
            inner: Arc::new(Mutex::new(SessionRuntimeState::default())),
            recorder: BdfRecorder::new(),
        }
    }
}

impl SessionState {
    pub async fn is_active(&self) -> bool {
        let runtime = self.inner.lock().await;
        runtime.snapshot.state == "ACTIVE" && runtime.active_session.is_some()
    }
}

struct SessionRuntimeState {
    snapshot: ConnectionStateSnapshot,
    active_session: Option<ConnectedVrSession>,
    inbound_loop_started: bool,
}

impl Default for SessionRuntimeState {
    fn default() -> Self {
        Self {
            snapshot: ConnectionStateSnapshot {
                state: "IDLE".to_string(),
                session_id: String::new(),
                device_id: String::new(),
                error_code: String::new(),
                updated_at: now_ts(),
                last_command_id: String::new(),
                last_command_action: String::new(),
                last_command_result: String::new(),
            },
            active_session: None,
            inbound_loop_started: false,
        }
    }
}

#[tauri::command]
pub async fn connect_device<R: Runtime>(
    app: AppHandle<R>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    xr_context_state: State<'_, XRContextState>,
    state: State<'_, SessionState>,
    _python_state: State<'_, PythonSidecarState>,
    device: DiscoveredDevice,
    doctor_id: u64,
    backend_device_user_id: Option<u64>,
    backend_base_url: Option<String>,
    backend_auth_token: Option<String>,
) -> Result<ConnectionStateSnapshot, String> {
    let shared_state = state.inner.clone();

    {
        let mut runtime = shared_state.lock().await;
        if runtime.snapshot.state == "RECONNECTING" {
            return Ok(runtime.snapshot.clone());
        }

        runtime.snapshot = ConnectionStateSnapshot {
            state: "CONNECTING".to_string(),
            session_id: String::new(),
            device_id: device.device_id.clone(),
            error_code: String::new(),
            updated_at: now_ts(),
            last_command_id: String::new(),
            last_command_action: String::new(),
            last_command_result: String::new(),
        };
        log_session_state(&runtime.snapshot, 0);

        if !runtime.inbound_loop_started {
            runtime.inbound_loop_started = true;
            let shared_state = shared_state.clone();
            let app_handle = app.clone();
            spawn(async move {
                run_incoming_message_loop(app_handle, shared_state).await;
            });
        }
    }

    let backend_device_user_id = backend_device_user_id.unwrap_or(2);
    let base_url = backend_base_url.unwrap_or_else(|| DEFAULT_BACKEND_BASE_URL.to_string());
    let client = BackendApi::authorized_client(
        app_config_state,
        backend_session_state,
        Some(base_url.clone()),
        backend_auth_token.clone(),
    )
    .await;
    match connect_and_handshake(&device, doctor_id, backend_device_user_id, &client).await {
        Ok(session) => {
            let connected_at = now_ts();
            xr_context_state
                .set_connected(session.xr_user_id, connected_at)
                .await;
            tracing::info!(
                device_id = %device.device_id,
                session_id = %session.session_id,
                xr_user_id = ?session.xr_user_id,
                connected_at,
                "XR连接成功"
            );
            let mut runtime = shared_state.lock().await;
            let snapshot = snapshot_with_command(
                "ACTIVE",
                &session.session_id,
                &device.device_id,
                "",
                "",
                "",
                "",
            );
            runtime.snapshot = snapshot.clone();
            runtime.active_session = Some(session);
            log_session_state(&runtime.snapshot, 1);
            Ok(snapshot)
        }
        Err(error) => {
            let reconnect_snapshot = {
                let mut runtime = shared_state.lock().await;
                runtime.active_session = None;
                runtime.snapshot = snapshot_with_command(
                    "RECONNECTING",
                    "",
                    &device.device_id,
                    &error.to_string(),
                    "",
                    "",
                    "",
                );
                log_session_state(&runtime.snapshot, 1);
                runtime.snapshot.clone()
            };

            spawn(async move {
                run_reconnect_loop(
                    app.clone(),
                    shared_state,
                    device,
                    doctor_id,
                    backend_device_user_id,
                    base_url,
                    backend_auth_token,
                )
                .await;
            });

            Ok(reconnect_snapshot)
        }
    }
}

#[tauri::command]
pub async fn disconnect_device(
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    xr_context_state: State<'_, XRContextState>,
    state: State<'_, SessionState>,
    backend_base_url: Option<String>,
    backend_auth_token: Option<String>,
) -> Result<ConnectionStateSnapshot, String> {
    let shared_state = state.inner.clone();
    let (session_id, device_id) = {
        let mut runtime = shared_state.lock().await;
        let ids = (
            runtime.snapshot.session_id.clone(),
            runtime.snapshot.device_id.clone(),
        );
        runtime.active_session = None;
        ids
    };

    if !session_id.is_empty() {
        let _ = BackendApi::close_session(
            app_config_state,
            backend_session_state,
            backend_base_url,
            backend_auth_token,
            &session_id,
            "manual_disconnect",
        )
        .await;
    }

    xr_context_state.clear().await;

    let mut runtime = shared_state.lock().await;
    runtime.snapshot = snapshot_with_command(
        "CLOSED",
        &session_id,
        &device_id,
        "",
        &runtime.snapshot.last_command_id,
        &runtime.snapshot.last_command_action,
        &runtime.snapshot.last_command_result,
    );
    log_session_state(&runtime.snapshot, 0);
    Ok(runtime.snapshot.clone())
}

#[tauri::command]
pub async fn send_vr_command(
    state: State<'_, SessionState>,
    action: String,
    params: serde_json::Value,
) -> Result<ConnectionStateSnapshot, String> {
    send_vr_request(state, action, params).await
}

#[tauri::command]
pub async fn ensure_mi_model<R: Runtime>(
    app: AppHandle<R>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    python_state: State<'_, PythonSidecarState>,
    user_id: u64,
    backend_base_url: Option<String>,
    auth_token: Option<String>,
) -> Result<EnsureMiModelResult, String> {
    ensure_mi_model_impl(
        app,
        app_config_state,
        backend_session_state,
        python_state,
        user_id,
        backend_base_url,
        auth_token,
    )
    .await
}

#[tauri::command]
pub async fn retrain_mi_model<R: Runtime>(
    app: AppHandle<R>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    python_state: State<'_, PythonSidecarState>,
    user_id: u64,
    backend_base_url: Option<String>,
    auth_token: Option<String>,
) -> Result<EnsureMiModelResult, String> {
    retrain_mi_model_impl(
        app,
        app_config_state,
        backend_session_state,
        python_state,
        user_id,
        backend_base_url,
        auth_token,
    )
    .await
}

async fn retrain_mi_model_impl<R: Runtime>(
    app: AppHandle<R>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    python_state: State<'_, PythonSidecarState>,
    user_id: u64,
    backend_base_url: Option<String>,
    auth_token: Option<String>,
) -> Result<EnsureMiModelResult, String> {
    let latest = BackendApi::latest_mi_resource(
        app_config_state,
        backend_session_state,
        backend_base_url,
        auth_token,
        user_id,
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("查询最新资源", error))?;

    let training_record = latest
        .training
        .ok_or_else(|| "MI_TRAINING_REQUIRED".to_string())?;
    train_model_from_training_record(
        app,
        python_state,
        user_id,
        training_record,
        "retrained_from_cached_bdf",
        "retrained_from_downloaded_bdf",
    )
    .await
}

async fn ensure_mi_model_impl<R: Runtime>(
    app: AppHandle<R>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    python_state: State<'_, PythonSidecarState>,
    user_id: u64,
    backend_base_url: Option<String>,
    auth_token: Option<String>,
) -> Result<EnsureMiModelResult, String> {
    let latest = BackendApi::latest_mi_resource(
        app_config_state,
        backend_session_state,
        backend_base_url,
        auth_token,
        user_id,
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("查询最新资源", error))?;

    if let Some(model_record) = latest.model {
        let model_dir = mi_model_dir(&app, model_record.id)?;
        if has_usable_model_cache(&model_dir)? {
            return Ok(EnsureMiModelResult {
                local_model_dir: model_dir.to_string_lossy().to_string(),
                source: "cached_model".to_string(),
                model_record: Some(model_record),
                training_record: latest.training,
            });
        }

        let zip_path = model_dir.join("model.zip");
        download_to_file(&model_record.model_url, &zip_path)
            .await
            .map_err(|error| ensure_mi_model_stage_error("下载模型", error))?;
        unzip_model_archive(&zip_path, &model_dir)
            .await
            .map_err(|error| ensure_mi_model_stage_error("解压模型", error))?;

        return Ok(EnsureMiModelResult {
            local_model_dir: model_dir.to_string_lossy().to_string(),
            source: "downloaded_model".to_string(),
            model_record: Some(model_record),
            training_record: latest.training,
        });
    }

    let training_record = latest
        .training
        .ok_or_else(|| "MI_TRAINING_REQUIRED".to_string())?;
    train_model_from_training_record(
        app,
        python_state,
        user_id,
        training_record,
        "trained_from_cached_bdf",
        "trained_from_downloaded_bdf",
    )
    .await
}

async fn train_model_from_training_record<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    user_id: u64,
    training_record: MiTrainingRecord,
    cached_source: &str,
    downloaded_source: &str,
) -> Result<EnsureMiModelResult, String> {
    let bdf_path = mi_training_bdf_path(&app, training_record.id)?;
    let trained_from_cached_bdf = bdf_path.exists();
    if !trained_from_cached_bdf {
        download_to_file(&training_record.bdf_url, &bdf_path)
            .await
            .map_err(|error| ensure_mi_model_stage_error("下载训练BDF", error))?;
    }

    let model_prefix = mi_training_model_prefix_path(training_record.id);
    train_mi_model(
        app.clone(),
        python_state,
        bdf_path.to_string_lossy().to_string(),
        model_prefix.to_string_lossy().as_ref(),
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("本地训练", error))?;

    let generated_files = collect_generated_model_files(&model_prefix)
        .map_err(|error| ensure_mi_model_stage_error("收集模型文件", error))?;
    let model_zip_path = zip_generated_model_files(&model_prefix, &generated_files)
        .await
        .map_err(|error| ensure_mi_model_stage_error("打包模型文件", error))?;

    let uploaded = BackendApi::upload_file(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        None,
        None,
        &model_zip_path.to_string_lossy(),
        None,
        None,
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("上传模型文件", error))?;

    let model_name = format!("{}-model", training_record.name);
    tracing::info!(
        user_id,
        training_record_id = training_record.id,
        model_name = %model_name,
        model_url = %uploaded.url,
        "创建MI模型记录"
    );
    let created_model = BackendApi::create_mi_model_record(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        None,
        None,
        &CreateMiModelRecordRequest {
            user_id,
            training_record_id: training_record.id,
            name: model_name,
            model_url: uploaded.url.clone(),
            remark: Some("桌面端本地训练生成".to_string()),
        },
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("创建模型记录", error))?;

    let model_dir = mi_model_dir(&app, created_model.id)?;
    copy_file_to_dir(&model_zip_path, &model_dir.join("model.zip"))
        .map_err(|error| ensure_mi_model_stage_error("写入本地模型缓存", error))?;
    unzip_model_archive(&model_dir.join("model.zip"), &model_dir)
        .await
        .map_err(|error| ensure_mi_model_stage_error("解压新模型", error))?;

    Ok(EnsureMiModelResult {
        local_model_dir: model_dir.to_string_lossy().to_string(),
        source: if trained_from_cached_bdf {
            cached_source.to_string()
        } else {
            downloaded_source.to_string()
        },
        model_record: Some(created_model),
        training_record: Some(training_record),
    })
}

pub async fn send_vr_request(
    state: State<'_, SessionState>,
    path: String,
    payload: Value,
) -> Result<ConnectionStateSnapshot, String> {
    let shared_state = state.inner.clone();
    send_vr_request_with_shared_state(shared_state, path, payload).await
}

pub async fn send_vr_request_via_state(
    state: &SessionState,
    path: String,
    payload: Value,
) -> Result<ConnectionStateSnapshot, String> {
    send_vr_request_with_shared_state(state.inner.clone(), path, payload).await
}

async fn send_vr_request_with_shared_state(
    shared_state: Arc<Mutex<SessionRuntimeState>>,
    path: String,
    payload: Value,
) -> Result<ConnectionStateSnapshot, String> {
    let mut runtime = shared_state.lock().await;
    let outcome = {
        let session = runtime
            .active_session
            .as_mut()
            .ok_or_else(|| "NO_ACTIVE_SESSION".to_string())?;
        let result = send_command(session, &path, payload).await;
        let session_id = session.session_id.clone();
        let device_id = session.device.device_id.clone();
        let seq = session.next_seq.saturating_sub(1);
        (result, session_id, device_id, seq)
    };

    match outcome {
        (Ok(ack), session_id, device_id, seq) => {
            runtime.snapshot = snapshot_with_command(
                "ACTIVE",
                &session_id,
                &device_id,
                "",
                &ack.command_id,
                &path,
                &ack.result,
            );
            log_session_state(&runtime.snapshot, seq);
            Ok(runtime.snapshot.clone())
        }
        (Err(error), session_id, device_id, seq) => {
            let error_code = if error.to_string().contains("timeout") {
                "ACK_TIMEOUT".to_string()
            } else {
                error.to_string()
            };
            runtime.snapshot = snapshot_with_command(
                "ACTIVE",
                &session_id,
                &device_id,
                &error_code,
                "",
                &path,
                "ERROR",
            );
            log_session_state(&runtime.snapshot, seq);
            Err(error_code)
        }
    }
}

#[tauri::command]
pub async fn poll_vr_messages<R: Runtime>(
    app: AppHandle<R>,
    state: State<'_, SessionState>,
    python_state: State<'_, PythonSidecarState>,
) -> Result<Vec<TransportLogEntry>, String> {
    let shared_state = state.inner.clone();
    let mut runtime = shared_state.lock().await;
    let session = match runtime.active_session.as_mut() {
        Some(session) => session,
        None => return Ok(Vec::new()),
    };

    let peer = format!("{}:{}", session.device.ip, session.device.control_port);
    let messages = poll_incoming_messages(session, 16)
        .await
        .map_err(|error| error.to_string())?;
    drop(runtime);

    let _ = python_state;
    process_incoming_messages(app, &messages).await;

    Ok(messages
        .iter()
        .map(|message| transport_log_entry(&peer, message))
        .collect())
}

async fn run_incoming_message_loop<R: Runtime>(
    app: AppHandle<R>,
    shared_state: Arc<Mutex<SessionRuntimeState>>,
) {
    loop {
        let poll_result = {
            let mut runtime = shared_state.lock().await;
            let session = match runtime.active_session.as_mut() {
                Some(session) => session,
                None => {
                    drop(runtime);
                    sleep(std::time::Duration::from_millis(60)).await;
                    continue;
                }
            };
            poll_incoming_messages(session, 16).await
        };

        match poll_result {
            Ok(messages) => {
                if messages.is_empty() {
                    sleep(std::time::Duration::from_millis(30)).await;
                    continue;
                }
                process_incoming_messages(app.clone(), &messages).await;
            }
            Err(error) => {
                let error_str = error.to_string();
                // 不可恢复的连接错误：eof / 远程主机强制关闭连接 / 连接重置
                let is_fatal = error_str.contains("early eof")
                    || error_str.contains("远程主机强迫关闭")
                    || error_str.contains("connection reset")
                    || error_str.contains("ConnectionReset")
                    || error_str.contains("Broken pipe")
                    || error_str.contains("broken pipe");

                if is_fatal {
                    tracing::warn!(%error, "XR 连接断开，退出消息循环");
                    let mut runtime = shared_state.lock().await;
                    let device_id = runtime.snapshot.device_id.clone();
                    runtime.active_session = None;
                    runtime.inbound_loop_started = false;
                    runtime.snapshot = snapshot_with_command(
                        "RECONNECTING",
                        "",
                        &device_id,
                        &error_str,
                        &runtime.snapshot.last_command_id,
                        &runtime.snapshot.last_command_action,
                        &runtime.snapshot.last_command_result,
                    );
                    log_session_state(&runtime.snapshot, 0);
                    // 通知前端连接断开
                    let _ = app.emit("xr_connection_lost", &runtime.snapshot);
                    return; // 退出循环
                }

                tracing::error!(%error, "XR 消息接收失败");
                sleep(std::time::Duration::from_millis(120)).await;
            }
        }
    }
}

async fn process_incoming_messages<R: Runtime>(app: AppHandle<R>, messages: &[WireMessage]) {
    for message in messages {
        tracing::info!(
            id = %message.id,
            source = %message.source,
            target = %message.target,
            kind = %message.kind,
            path = %message.path,
            payload = %message.payload,
            "收到 XR 消息"
        );
        let _ = app.emit("protocol_message", message);
        if let Some(result) = handle_core_protocol_request(app.clone(), message).await {
            let _ = send_xr_reply(app.clone(), message, result).await;
            continue;
        }
    }
}

pub async fn handle_core_protocol_request<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Option<Result<Value, String>> {
    if message.kind != "request" {
        return None;
    }

    match canonical_protocol_path(&message.path) {
        "/xr/mi/training/start" => Some(handle_xr_mi_training_start(app, message).await),
        "/xr/mi/training/stop" => Some(handle_xr_mi_training_stop(app, message).await),
        "/xr/mi/prepare" => Some(handle_xr_mi_prepare(app, message).await),
        "/xr/mi/classify" => Some(handle_xr_mi_classify(app, message).await),
        "/xr/eeg-to-text/start" | "/xr/eeg_to_text/start" => {
            Some(handle_xr_eeg_to_text_start(app, message).await)
        }
        "/xr/eeg-to-text/stop" | "/xr/eeg_to_text/stop" => {
            Some(handle_xr_eeg_to_text_stop(app, message).await)
        }
        "/xr/eeg-to-image/start" | "/xr/eeg_to_image/start" => {
            Some(handle_xr_eeg_to_image_start(app, message).await)
        }
        "/xr/eeg-to-image/stop" | "/xr/eeg_to_image/stop" => {
            Some(handle_xr_eeg_to_image_stop(app, message).await)
        }
        "/xr/marker/report" => Some(handle_protocol_marker_report(app, message).await),
        "/xr/ssvep/classify" => Some(handle_protocol_ssvep_classify(app, message).await),
        _ => None,
    }
}

fn canonical_protocol_path(path: &str) -> &str {
    match path {
        "/web/eeg-to-text/start" | "/web/eeg_to_text/start" => "/xr/eeg-to-text/start",
        "/web/eeg-to-text/stop" | "/web/eeg_to_text/stop" => "/xr/eeg-to-text/stop",
        "/web/eeg-to-image/start" | "/web/eeg_to_image/start" => "/xr/eeg-to-image/start",
        "/web/eeg-to-image/stop" | "/web/eeg_to_image/stop" => "/xr/eeg-to-image/stop",
        "/web/mi/training/start" => "/xr/mi/training/start",
        "/web/mi/training/stop" => "/xr/mi/training/stop",
        "/web/mi/prepare" => "/xr/mi/prepare",
        "/web/mi/classify" => "/xr/mi/classify",
        "/web/marker/report" => "/xr/marker/report",
        "/web/ssvep/classify" => "/xr/ssvep/classify",
        _ => path,
    }
}

async fn handle_protocol_marker_report<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let paradigm = message.payload["paradigm"].as_str().unwrap_or("ssvep");
    tracing::info!(
        id = %message.id,
        source = %message.source,
        path = %message.path,
        paradigm = %paradigm,
        payload = %message.payload,
        "转发 Marker 到 Py"
    );
    let app_handle = app.clone();
    let python_state = app_handle.state::<PythonSidecarState>();
    let response = protocol_request_to_python(app, python_state, message).await?;
    Ok(response.payload)
}

async fn handle_protocol_ssvep_classify<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let python_state = app.state::<PythonSidecarState>();
    let actual_target = parse_actual_target(&message.payload);
    let strategy = app.state::<AppConfigState>().ssvep_strategy().await;

    let freqs = message
        .payload
        .get("freqs")
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_f64())
                .map(|f| f.to_string())
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();

    // The explicit Project1 engine always classifies EEG, even if account simulations are enabled.
    let project1 = message.payload.get("engine").and_then(Value::as_str)
        == Some("project1_online_tdca");
    if strategy.enabled && !actual_target.is_empty() && !project1
        && message.payload.get("allowSimulation").and_then(Value::as_bool) != Some(false)
    {
        let window_time = message.payload
            .get("windowTime")
            .or_else(|| message.payload.get("window_time"))
            .and_then(|v| v.as_f64())
            .unwrap_or(3.0);

        let mut seed = std::time::SystemTime::now()
            .duration_since(std::time::SystemTime::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        // warm up PRNG: first output from close seeds is biased
        next_pseudo_random(&mut seed);

        if strategy.simulate_delay {
            // Bypass SDK call and simulate delay
            let delay_s = if strategy.delay_max > strategy.delay_min {
                let diff = strategy.delay_max - strategy.delay_min;
                strategy.delay_min + diff * next_pseudo_random(&mut seed)
            } else {
                strategy.delay_min
            };

            tracing::info!(
                window_time,
                delay_s,
                "SSVEP classify simulation: bypassing SDK with delay"
            );
            sleep(std::time::Duration::from_secs_f64(delay_s)).await;

            let is_correct = next_pseudo_random(&mut seed) < strategy.accuracy;
            let predicted_target = if is_correct {
                actual_target.clone()
            } else {
                let mut candidates = vec!["0".to_string()];
                candidates.extend(freqs.clone());
                candidates.retain(|c| !ssvep_targets_match(c, &actual_target));
                if candidates.is_empty() {
                    "0".to_string()
                } else {
                    let idx = ((next_pseudo_random(&mut seed) * candidates.len() as f64) as usize).min(candidates.len() - 1);
                    candidates[idx].clone()
                }
            };

            let result = if ssvep_targets_match(&predicted_target, "0") {
                0
            } else if let Some(pos) = freqs.iter().position(|f| ssvep_targets_match(f, &predicted_target)) {
                (pos + 1) as i64
            } else {
                0
            };

            {
                let bg_app = app.clone();
                let bg_id = message.id.clone();
                let bg_source = message.source.clone();
                let bg_session_id = prediction_session_id(&message.payload);
                let bg_actual = actual_target.clone();
                let bg_predicted = predicted_target.clone();
                tokio::spawn(async move {
                    report_prediction_result(
                        bg_app,
                        &bg_id,
                        &bg_source,
                        "ssvep",
                        bg_session_id,
                        bg_actual,
                        bg_predicted,
                        None,
                        true,
                    )
                    .await;
                });
            }

            Ok(serde_json::json!({
                "result": result,
                "actualTarget": actual_target,
                "predictedTarget": predicted_target,
            }))
        } else {
            // Run normal python call but intercept/override response on success
            tracing::info!(
                id = %message.id,
                source = %message.source,
                path = %message.path,
                payload = %message.payload,
                "转发 SSVEP classify 到 Py (拦截模式)"
            );
            match protocol_request_to_python(app.clone(), python_state, message).await {
                Ok(wire) => {
                    tracing::info!(
                        request_id = %message.id,
                        path = %message.path,
                        py_kind = %wire.kind,
                        py_payload = %wire.payload,
                        "收到 Py 的 SSVEP classify 响应 (拦截模拟)"
                    );

                    let is_correct = next_pseudo_random(&mut seed) < strategy.accuracy;
                    let predicted_target = if is_correct {
                        actual_target.clone()
                    } else {
                        let mut candidates = vec!["0".to_string()];
                        candidates.extend(freqs.clone());
                        candidates.retain(|c| !ssvep_targets_match(c, &actual_target));
                        if candidates.is_empty() {
                            "0".to_string()
                        } else {
                            let idx = ((next_pseudo_random(&mut seed) * candidates.len() as f64) as usize).min(candidates.len() - 1);
                            candidates[idx].clone()
                        }
                    };

                    let result = if ssvep_targets_match(&predicted_target, "0") {
                        0
                    } else if let Some(pos) = freqs.iter().position(|f| ssvep_targets_match(f, &predicted_target)) {
                        (pos + 1) as i64
                    } else {
                        0
                    };

                    {
                        let bg_app = app.clone();
                        let bg_id = message.id.clone();
                        let bg_source = message.source.clone();
                        let bg_session_id = prediction_session_id(&message.payload);
                        let bg_actual = actual_target.clone();
                        let bg_predicted = predicted_target.clone();
                        tokio::spawn(async move {
                            report_prediction_result(
                                bg_app,
                                &bg_id,
                                &bg_source,
                                "ssvep",
                                bg_session_id,
                                bg_actual,
                                bg_predicted,
                                None,
                                true,
                            )
                            .await;
                        });
                    }

                    let mut payload = wire.payload;
                    payload["result"] = serde_json::json!(result);
                    payload["actualTarget"] = serde_json::json!(actual_target);
                    payload["predictedTarget"] = serde_json::json!(predicted_target);
                    Ok(payload)
                }
                Err(e) => {
                    tracing::error!(
                        request_id = %message.id,
                        path = %message.path,
                        error = %e,
                        "SSVEP classify 转发到 Py 失败 (拦截模式)"
                    );
                    Err(e.to_string())
                }
            }
        }
    } else {
        // Normal logic when strategy is disabled
        tracing::info!(
            id = %message.id,
            source = %message.source,
            path = %message.path,
            payload = %message.payload,
            "转发 SSVEP classify 到 Py (未启用模拟)"
        );
        match protocol_request_to_python(app.clone(), python_state, message).await {
            Ok(wire) => {
                tracing::info!(
                    request_id = %message.id,
                    path = %message.path,
                    py_kind = %wire.kind,
                    py_payload = %wire.payload,
                    "收到 Py 的 SSVEP classify 响应"
                );
                if wire.kind == "error" {
                    return Err(wire.payload.get("message").and_then(Value::as_str)
                        .unwrap_or("SSVEP classification failed").to_string());
                }
                let result = wire.payload["result"]
                    .as_i64()
                    .ok_or_else(|| "missing ssvep classify result".to_string())?;
                let predicted_target = predicted_target_from_freqs(result, &freqs);
                {
                    let bg_app = app.clone();
                    let bg_id = message.id.clone();
                    let bg_source = message.source.clone();
                    let bg_session_id = prediction_session_id(&message.payload);
                    let bg_actual = actual_target.clone();
                    let bg_predicted = predicted_target.clone();
                    tokio::spawn(async move {
                        report_prediction_result(
                            bg_app,
                            &bg_id,
                            &bg_source,
                            "ssvep",
                            bg_session_id,
                            bg_actual,
                            bg_predicted,
                            None,
                            false,
                        )
                        .await;
                    });
                }
                let mut payload = wire.payload;
                payload["actualTarget"] = serde_json::json!(actual_target);
                payload["predictedTarget"] = serde_json::json!(predicted_target);
                Ok(payload)
            }
            Err(e) => {
                tracing::error!(
                    request_id = %message.id,
                    path = %message.path,
                    error = %e,
                    "SSVEP classify 转发到 Py 失败"
                );
                Err(e.to_string())
            }
        }
    }
}

async fn handle_xr_mi_prepare<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_prepare_request(&message.payload, &message.id);
    let user_id = resolve_protocol_user_id(&app, message)
        .await
        .ok_or_else(|| "MI_PREPARE_USER_NOT_FOUND".to_string())?;
    let prepare_state = app.state::<MiPrepareState>();

    if let Some(existing) = prepare_state.snapshot(user_id).await {
        let same_session = existing.session_id == request.session_id;
        let still_fresh = now_ts().saturating_sub(existing.updated_at) < MI_PREPARE_STALE_MS;

        if same_session
            && matches!(
                existing.status.as_str(),
                "ready" | "training_required" | "failed"
            )
        {
            return serde_json::to_value(existing).map_err(|error| error.to_string());
        }

        if existing.status == "preparing" && same_session && still_fresh {
            return serde_json::to_value(existing).map_err(|error| error.to_string());
        }
    }

    let initial = mi_prepare_snapshot(
        &request.session_id,
        user_id,
        "preparing",
        "正在检查 MI 环境",
        None,
        None,
        None,
        None,
        None,
    );
    prepare_state.set(initial.clone()).await;

    let app_handle = app.clone();
    let session_id = request.session_id.clone();
    spawn(async move {
        if let Err(error) =
            run_mi_prepare_task(app_handle.clone(), session_id.clone(), user_id).await
        {
            tracing::error!(session_id = %session_id, user_id, error = %error, "MI prepare 后台任务失败");
        }
    });

    serde_json::to_value(initial).map_err(|error| error.to_string())
}

async fn handle_xr_mi_classify<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_prepare_request(&message.payload, &message.id);
    let actual_target = parse_actual_target(&message.payload);
    let user_id = resolve_protocol_user_id(&app, message)
        .await
        .ok_or_else(|| "MI_NOT_READY".to_string())?;
    let prepare_state = app.state::<MiPrepareState>();
    let snapshot = prepare_state
        .snapshot(user_id)
        .await
        .ok_or_else(|| "MI_NOT_READY".to_string())?;
    if snapshot.status != "ready" || !snapshot.ready {
        return Err("MI_NOT_READY".to_string());
    }

    let strategy = app.state::<AppConfigState>().mi_strategy().await;
    let model_record_id = snapshot.model_record.as_ref().map(|record| record.id);

    if strategy.enabled && !actual_target.is_empty()
        && message.payload.get("allowSimulation").and_then(Value::as_bool) != Some(false)
    {
        let mut seed = std::time::SystemTime::now()
            .duration_since(std::time::SystemTime::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        // warm up PRNG: first output from close seeds is biased
        next_pseudo_random(&mut seed);

        if strategy.simulate_delay {
            let delay_s = if strategy.delay_max > strategy.delay_min {
                let diff = strategy.delay_max - strategy.delay_min;
                strategy.delay_min + diff * next_pseudo_random(&mut seed)
            } else {
                strategy.delay_min
            };

            tracing::info!(
                delay_s,
                "MI classify simulation: bypassing SDK with delay"
            );
            sleep(std::time::Duration::from_secs_f64(delay_s)).await;

            let is_correct = next_pseudo_random(&mut seed) < strategy.accuracy;
            let predicted_target = if is_correct {
                actual_target.clone()
            } else {
                let mut candidates = vec!["left".to_string(), "right".to_string(), "foot".to_string()];
                candidates.retain(|c| !mi_targets_match(c, &actual_target));
                if candidates.is_empty() {
                    "left".to_string()
                } else {
                    let idx = ((next_pseudo_random(&mut seed) * candidates.len() as f64) as usize).min(candidates.len() - 1);
                    candidates[idx].clone()
                }
            };

            let result = if mi_targets_match(&predicted_target, "left") {
                1
            } else if mi_targets_match(&predicted_target, "right") {
                2
            } else if mi_targets_match(&predicted_target, "foot") {
                3
            } else {
                0
            };

            {
                let bg_app = app.clone();
                let bg_id = message.id.clone();
                let bg_source = message.source.clone();
                let bg_session_id = Some(request.session_id.clone());
                let bg_actual = actual_target.clone();
                let bg_predicted = predicted_target.clone();
                tokio::spawn(async move {
                    report_prediction_result(
                        bg_app,
                        &bg_id,
                        &bg_source,
                        "mi",
                        bg_session_id,
                        bg_actual,
                        bg_predicted,
                        model_record_id,
                        true,
                    )
                    .await;
                });
            }

            return Ok(serde_json::json!({
                "sessionId": request.session_id,
                "result": result,
                "actualTarget": actual_target,
                "predictedTarget": predicted_target,
                "modelRecord": snapshot.model_record,
            }));
        } else {
            tracing::info!(
                id = %message.id,
                source = %message.source,
                path = %message.path,
                payload = %message.payload,
                "转发 MI classify 到 Py (拦截模式)"
            );
            let window_time = message
                .payload
                .get("windowTime")
                .and_then(|value| value.as_f64());
            match classify_mi(app.clone(), app.state::<PythonSidecarState>(), window_time).await {
                Ok(raw_result) => {
                    tracing::info!(
                        request_id = %message.id,
                        raw_result,
                        "收到 Py 的 MI classify 真实结果 (准备拦截修改)"
                    );

                    let is_correct = next_pseudo_random(&mut seed) < strategy.accuracy;
                    let predicted_target = if is_correct {
                        actual_target.clone()
                    } else {
                        let mut candidates = vec!["left".to_string(), "right".to_string(), "foot".to_string()];
                        candidates.retain(|c| !mi_targets_match(c, &actual_target));
                        if candidates.is_empty() {
                            "left".to_string()
                        } else {
                            let idx = ((next_pseudo_random(&mut seed) * candidates.len() as f64) as usize).min(candidates.len() - 1);
                            candidates[idx].clone()
                        }
                    };

                    let result = if mi_targets_match(&predicted_target, "left") {
                        1
                    } else if mi_targets_match(&predicted_target, "right") {
                        2
                    } else if mi_targets_match(&predicted_target, "foot") {
                        3
                    } else {
                        0
                    };

                    {
                        let bg_app = app.clone();
                        let bg_id = message.id.clone();
                        let bg_source = message.source.clone();
                        let bg_session_id = Some(request.session_id.clone());
                        let bg_actual = actual_target.clone();
                        let bg_predicted = predicted_target.clone();
                        tokio::spawn(async move {
                            report_prediction_result(
                                bg_app,
                                &bg_id,
                                &bg_source,
                                "mi",
                                bg_session_id,
                                bg_actual,
                                bg_predicted,
                                model_record_id,
                                true,
                            )
                            .await;
                        });
                    }

                    return Ok(serde_json::json!({
                        "sessionId": request.session_id,
                        "result": result,
                        "actualTarget": actual_target,
                        "predictedTarget": predicted_target,
                        "modelRecord": snapshot.model_record,
                    }));
                }
                Err(error) => {
                    return Err(format!("MI分类失败: {error}"));
                }
            }
        }
    }

    let window_time = message
        .payload
        .get("windowTime")
        .and_then(|value| value.as_f64());
    let result = classify_mi(app.clone(), app.state::<PythonSidecarState>(), window_time)
        .await
        .map_err(|error| format!("MI分类失败: {error}"))?;
    let mi_predicted = mi_predicted_target_str(result);
    {
        let bg_app = app.clone();
        let bg_id = message.id.clone();
        let bg_source = message.source.clone();
        let bg_session_id = Some(request.session_id.clone());
        let bg_actual = actual_target.clone();
        let bg_predicted = mi_predicted.clone();
        tokio::spawn(async move {
            report_prediction_result(
                bg_app,
                &bg_id,
                &bg_source,
                "mi",
                bg_session_id,
                bg_actual,
                bg_predicted,
                model_record_id,
                false,
            )
            .await;
        });
    }

    Ok(serde_json::json!({
        "sessionId": request.session_id,
        "result": result,
        "actualTarget": actual_target,
        "predictedTarget": mi_predicted,
        "modelRecord": snapshot.model_record,
    }))
}

async fn handle_xr_mi_training_start<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_training_request(&message.payload, &message.id)?;
    let python_state = app.state::<PythonSidecarState>();
    let result = start_training_recording(
        app.clone(),
        python_state,
        TrainingRecordingStartParams {
            session_id: request.session_id.clone(),
            paradigm: "mi".to_string(),
            training_name: request.training_name,
        },
    )
    .await?;
    build_mi_training_start_payload(&request.session_id, result)
}

async fn handle_xr_mi_training_stop<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_training_request(&message.payload, &message.id)?;
    let artifact_result = stop_training_recording(
        app.clone(),
        app.state::<PythonSidecarState>(),
        request.session_id.clone(),
    )
    .await?;
    let artifact = artifact_result
        .get("artifact")
        .cloned()
        .ok_or_else(|| "missing training artifact".to_string())?;
    let file_path = artifact["filePath"]
        .as_str()
        .ok_or_else(|| "missing artifact filePath".to_string())?
        .to_string();

    let bdf_upload = upload_recording_file(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        file_path.clone(),
        None,
        None,
        Some(artifact.clone()),
    )
    .await
    .map_err(|error| mi_training_stage_error("上传BDF文件", error))?;

    let bdf_url = bdf_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .and_then(|value| value.as_str())
        .ok_or_else(|| "missing uploaded bdf url".to_string())?
        .to_string();

    let training_name = request
        .training_name
        .clone()
        .or_else(|| {
            artifact
                .get("trainingName")
                .and_then(|value| value.as_str())
                .map(|value| value.to_string())
        })
        .unwrap_or_else(|| "mi-training".to_string());

    let context_user_id = resolve_protocol_user_id(&app, message).await;

    let training_record = if let Some(user_id) = context_user_id {
        tracing::info!(
            session_id = %request.session_id,
            context_user_id = user_id,
            training_name = %training_name,
            bdf_url = %bdf_url,
            "创建MI训练记录"
        );
        Some(
            BackendApi::create_mi_training_record(
                app.state::<AppConfigState>(),
                app.state::<BackendSessionState>(),
                None,
                None,
                &CreateMiTrainingRecordRequest {
                    user_id,
                    name: training_name.clone(),
                    bdf_url: bdf_url.clone(),
                    remark: request.remark.clone(),
                },
            )
            .await
            .map_err(|error| mi_training_stage_error("创建训练记录", error))?,
        )
    } else {
        None
    };

    if let (Some(user_id), Some(training_record)) = (context_user_id, training_record.clone()) {
        let app_handle = app.clone();
        let session_id = request.session_id.clone();
        let artifact_for_event = artifact.clone();
        let bdf_upload_for_event = bdf_upload.clone();
        spawn(async move {
            tracing::info!(
                session_id = %session_id,
                user_id,
                training_record_id = training_record.id,
                file_path = %file_path,
                "开始后台准备MI模型"
            );
            let background_result = prepare_mi_model_after_training(
                app_handle.clone(),
                session_id.clone(),
                user_id,
                training_record.clone(),
                file_path,
                artifact_for_event.clone(),
                bdf_upload_for_event.clone(),
            )
            .await;

            match background_result {
                Ok(result) => {
                    tracing::info!(
                        session_id = %session_id,
                        training_record_id = training_record.id,
                        model_record_id = ?result.get("modelRecord").and_then(|value| value.get("id")).and_then(|value| value.as_u64()),
                        model_url = ?result.get("modelUrl").and_then(|value| value.as_str()),
                        "后台MI模型准备完成"
                    );
                    let prepare_state = app_handle.state::<MiPrepareState>();
                    if let Some(snapshot) = prepare_state.snapshot(user_id).await {
                        if snapshot.session_id == session_id {
                            prepare_state.clear(user_id).await;
                        }
                    }
                    let _ = app_handle.emit("mi_model_ready_for_submit", &result);
                }
                Err(error) => {
                    tracing::error!(
                        session_id = %session_id,
                        training_record_id = training_record.id,
                        error = %error,
                        "后台MI模型准备失败"
                    );
                    let _ = app_handle.emit(
                        "mi_model_prepare_failed",
                        &serde_json::json!({
                            "sessionId": session_id,
                            "trainingRecordId": training_record.id,
                            "error": error,
                        }),
                    );
                }
            }
        });
    }

    let result = build_mi_training_result_payload(
        &request.session_id,
        artifact,
        Some(bdf_upload),
        None,
        training_record
            .map(|record| serde_json::to_value(record))
            .transpose()
            .map_err(|error| error.to_string())?,
        None,
    );
    let _ = app.emit("mi_training_ready_for_submit", &result);
    Ok(result)
}

async fn prepare_mi_model_after_training<R: Runtime>(
    app: AppHandle<R>,
    session_id: String,
    user_id: u64,
    training_record: MiTrainingRecord,
    file_path: String,
    artifact: Value,
    bdf_upload: Value,
) -> Result<Value, String> {
    let cached_bdf_path = mi_training_bdf_path(&app, training_record.id)
        .map_err(|error| mi_training_stage_error("准备BDF缓存目录", error))?;
    tracing::info!(
        session_id = %session_id,
        training_record_id = training_record.id,
        cached_bdf_path = %cached_bdf_path.display(),
        "写入MI训练BDF缓存"
    );
    copy_file_to_dir(Path::new(&file_path), &cached_bdf_path)
        .map_err(|error| mi_training_stage_error("写入BDF缓存", error))?;

    let app_config_state = app.state::<AppConfigState>();
    let backend_session_state = app.state::<BackendSessionState>();
    let python_state = app.state::<PythonSidecarState>();
    tracing::info!(
        session_id = %session_id,
        training_record_id = training_record.id,
        user_id,
        "调用retrain_mi_model开始后台准备模型"
    );
    let ensure_result = retrain_mi_model_impl(
        app.clone(),
        app_config_state,
        backend_session_state,
        python_state,
        user_id,
        None,
        None,
    )
    .await
    .map_err(|error| mi_training_stage_error("准备模型", error))?;

    let mut result = build_mi_training_result_payload(
        &session_id,
        artifact,
        Some(bdf_upload),
        None,
        Some(serde_json::to_value(training_record).map_err(|error| error.to_string())?),
        ensure_result
            .model_record
            .clone()
            .map(|record| serde_json::to_value(record))
            .transpose()
            .map_err(|error| error.to_string())?,
    );

    if let Some(object) = result.as_object_mut() {
        object.insert(
            "localModelDir".to_string(),
            Value::String(ensure_result.local_model_dir),
        );
        object.insert(
            "modelSource".to_string(),
            Value::String(ensure_result.source),
        );
    }

    Ok(result)
}

async fn handle_xr_eeg_to_text_start<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_training_request(&message.payload, &message.id)?;
    start_eeg_to_text_recording(
        app.clone(),
        app.state::<PythonSidecarState>(),
        EegToTextStartParams {
            session_id: request.session_id,
            training_name: request.training_name,
        },
    )
    .await
}

async fn handle_xr_eeg_to_text_stop<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_training_request(&message.payload, &message.id)?;
    let result = stop_eeg_to_text_recording(
        app.clone(),
        app.state::<PythonSidecarState>(),
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        EegToTextStopParams {
            session_id: request.session_id,
            ..EegToTextStopParams::default()
        },
    )
    .await?;
    let _ = app.emit("eeg_to_text_result_ready", &result);
    Ok(result)
}

async fn handle_xr_eeg_to_image_start<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_training_request(&message.payload, &message.id)?;
    start_eeg_to_image_recording(
        app.clone(),
        app.state::<PythonSidecarState>(),
        EegToImageStartParams {
            session_id: request.session_id,
            training_name: request.training_name,
        },
    )
    .await
}

async fn handle_xr_eeg_to_image_stop<R: Runtime>(
    app: AppHandle<R>,
    message: &WireMessage,
) -> Result<Value, String> {
    let request = parse_mi_training_request(&message.payload, &message.id)?;
    stop_eeg_to_image_recording(
        app.clone(),
        app.state::<PythonSidecarState>(),
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        EegToImageStopParams {
            session_id: request.session_id,
            ..EegToImageStopParams::default()
        },
    )
    .await
}

async fn send_xr_reply<R: Runtime>(
    app: AppHandle<R>,
    request: &WireMessage,
    result: Result<Value, String>,
) -> Result<(), String> {
    let session_state = app.state::<SessionState>();
    let shared_state = session_state.inner.clone();
    let mut runtime = shared_state.lock().await;
    let session = runtime
        .active_session
        .as_mut()
        .ok_or_else(|| "NO_ACTIVE_SESSION".to_string())?;

    let message = match result {
        Ok(payload) => WireMessage::response(
            &response_id(&request.id),
            &request.id,
            "core",
            "xr",
            &request.path,
            now_ts(),
            payload,
        ),
        Err(error) => WireMessage::response(
            &response_id(&request.id),
            &request.id,
            "core",
            "xr",
            &request.path,
            now_ts(),
            serde_json::json!({
                "ok": false,
                "error": error,
            }),
        ),
    };
    tracing::info!(
        request_id = %request.id,
        path = %request.path,
        kind = %message.kind,
        payload = %message.payload,
        "send_xr_reply"
    );

    send_message(session, &message)
        .await
        .map_err(|error| error.to_string())
}

fn parse_mi_training_request(
    payload: &Value,
    fallback_session_id: &str,
) -> Result<MiTrainingRequest, String> {
    Ok(MiTrainingRequest {
        session_id: payload
            .get("sessionId")
            .and_then(|value| value.as_str())
            .filter(|value| !value.is_empty())
            .unwrap_or(fallback_session_id)
            .to_string(),
        training_name: payload
            .get("trainingName")
            .and_then(|value| value.as_str())
            .map(|value| value.to_string()),
        remark: payload
            .get("remark")
            .and_then(|value| value.as_str())
            .map(|value| value.to_string()),
    })
}

fn parse_mi_prepare_request(payload: &Value, fallback_session_id: &str) -> MiTrainingRequest {
    MiTrainingRequest {
        session_id: payload
            .get("sessionId")
            .and_then(|value| value.as_str())
            .filter(|value| !value.is_empty())
            .unwrap_or(fallback_session_id)
            .to_string(),
        training_name: None,
        remark: None,
    }
}

fn mi_prepare_snapshot(
    session_id: &str,
    user_id: u64,
    status: &str,
    message: &str,
    local_model_dir: Option<String>,
    model_record: Option<MiModelRecord>,
    training_record: Option<MiTrainingRecord>,
    error_code: Option<String>,
    error_message: Option<String>,
) -> MiPrepareSnapshot {
    MiPrepareSnapshot {
        session_id: session_id.to_string(),
        status: status.to_string(),
        message: message.to_string(),
        ready: status == "ready",
        user_id,
        local_model_dir,
        model_record,
        training_record,
        error_code,
        error_message,
        updated_at: now_ts(),
    }
}

async fn set_mi_prepare_status<R: Runtime>(
    app: &AppHandle<R>,
    session_id: &str,
    user_id: u64,
    status: &str,
    message: &str,
    local_model_dir: Option<String>,
    model_record: Option<MiModelRecord>,
    training_record: Option<MiTrainingRecord>,
    error_code: Option<String>,
    error_message: Option<String>,
) {
    tracing::info!(
        session_id = %session_id,
        user_id,
        status = %status,
        message = %message,
        error_code = ?error_code,
        error_message = ?error_message,
        "MI prepare 状态更新"
    );
    let snapshot = mi_prepare_snapshot(
        session_id,
        user_id,
        status,
        message,
        local_model_dir,
        model_record,
        training_record,
        error_code,
        error_message,
    );
    app.state::<MiPrepareState>().set(snapshot).await;
}

fn build_mi_training_result_payload(
    session_id: &str,
    artifact: Value,
    bdf_upload: Option<Value>,
    model_upload: Option<Value>,
    training_record: Option<Value>,
    model_record: Option<Value>,
) -> Value {
    let bdf_url = bdf_upload
        .as_ref()
        .and_then(|value| value.get("file"))
        .and_then(|value| value.get("url"))
        .cloned()
        .unwrap_or(Value::Null);
    let model_url = model_upload
        .as_ref()
        .and_then(|value| value.get("file"))
        .and_then(|value| value.get("url"))
        .cloned()
        .or_else(|| {
            model_record
                .as_ref()
                .and_then(|value| value.get("modelUrl"))
                .cloned()
        })
        .unwrap_or(Value::Null);

    serde_json::json!({
        "sessionId": session_id,
        "trainingName": artifact.get("trainingName").cloned().unwrap_or(Value::Null),
        "startedAt": artifact.get("startedAt").cloned().unwrap_or(Value::Null),
        "endedAt": artifact.get("endedAt").cloned().unwrap_or(Value::Null),
        "durationMs": artifact.get("durationMs").cloned().unwrap_or(Value::Null),
        "filePath": artifact.get("filePath").cloned().unwrap_or(Value::Null),
        "fileSizeBytes": artifact.get("fileSizeBytes").cloned().unwrap_or(Value::Null),
        "url": bdf_url.clone(),
        "bdfUrl": bdf_url,
        "modelUrl": model_url,
        "trainingRecord": training_record.unwrap_or(Value::Null),
        "modelRecord": model_record.unwrap_or(Value::Null),
    })
}

fn build_mi_training_start_payload(session_id: &str, payload: Value) -> Result<Value, String> {
    let started_at = payload
        .get("startedAt")
        .cloned()
        .ok_or_else(|| "missing training startedAt".to_string())?;

    Ok(serde_json::json!({
        "sessionId": session_id,
        "startedAt": started_at,
    }))
}

fn mi_training_stage_error(stage: &str, error: impl std::fmt::Display) -> String {
    format!("MI训练{}失败: {}", stage, error)
}

fn ensure_mi_model_stage_error(stage: &str, error: impl std::fmt::Display) -> String {
    format!("MI模型准备{}失败: {}", stage, error)
}

fn next_pseudo_random(seed: &mut u128) -> f64 {
    *seed = seed.wrapping_mul(0x517cc1b727220a95).wrapping_add(0x3d857f02a0a2df37);
    let val = ((*seed >> 64) as u64) as f64 / (u64::MAX as f64 + 1.0);
    if val >= 1.0 {
        0.999999999999999
    } else {
        val
    }
}

fn ssvep_targets_match(a: &str, b: &str) -> bool {
    if let (Ok(a_f), Ok(b_f)) = (a.parse::<f64>(), b.parse::<f64>()) {
        (a_f - b_f).abs() < 1e-9
    } else {
        a == b
    }
}

fn mi_targets_match(a: &str, b: &str) -> bool {
    let parse_val = |s: &str| -> Option<i64> {
        if s.eq_ignore_ascii_case("left") {
            Some(1)
        } else if s.eq_ignore_ascii_case("right") {
            Some(2)
        } else if s.eq_ignore_ascii_case("foot") {
            Some(3)
        } else if let Ok(val) = s.parse::<f64>() {
            Some(val.round() as i64)
        } else {
            None
        }
    };

    match (parse_val(a), parse_val(b)) {
        (Some(val_a), Some(val_b)) => val_a == val_b,
        _ => a.eq_ignore_ascii_case(b),
    }
}

fn parse_actual_target(payload: &Value) -> String {
    payload
        .get("actualTarget")
        .or_else(|| payload.get("actual_target"))
        .map(|value| {
            if let Some(s) = value.as_str() {
                s.to_string()
            } else if let Some(i) = value.as_i64() {
                i.to_string()
            } else if let Some(u) = value.as_u64() {
                u.to_string()
            } else if let Some(f) = value.as_f64() {
                f.to_string()
            } else {
                String::new()
            }
        })
        .unwrap_or_default()
}

fn predicted_target_from_freqs(result: i64, freqs: &[String]) -> String {
    if result == 0 {
        return "0".to_string();
    }
    let idx = (result as usize).saturating_sub(1);
    freqs
        .get(idx)
        .cloned()
        .unwrap_or_else(|| result.to_string())
}

fn mi_predicted_target_str(result: i64) -> String {
    match result {
        1 => "left".to_string(),
        2 => "right".to_string(),
        3 => "foot".to_string(),
        _ => result.to_string(),
    }
}

fn prediction_session_id(payload: &Value) -> Option<String> {
    payload
        .get("sessionId")
        .and_then(|value| value.as_str())
        .filter(|value| !value.is_empty())
        .map(|value| value.to_string())
}

#[allow(clippy::too_many_arguments)]
async fn report_prediction_result<R: Runtime>(
    app: AppHandle<R>,
    message_id: &str,
    message_source: &str,
    paradigm: &str,
    session_id: Option<String>,
    actual_target: String,
    predicted_target: String,
    model_record_id: Option<u64>,
    simulated: bool,
) {
    let user_id = resolve_protocol_user_id(
        &app,
        &WireMessage {
            id: message_id.to_string(),
            source: message_source.to_string(),
            reply_to: None,
            target: String::new(),
            kind: String::new(),
            path: String::new(),
            ts: 0,
            payload: serde_json::Value::Null,
        },
    )
    .await;
    let request = PredictionReportRequest {
        user_id,
        paradigm: paradigm.to_string(),
        source: message_source.to_string(),
        session_id,
        request_id: message_id.to_string(),
        actual_target: actual_target.clone(),
        predicted_target: predicted_target.clone(),
        model_record_id,
        occurred_at: now_ts(),
        simulated,
    };
    match BackendApi::report_prediction(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        None,
        None,
        &request,
    )
    .await
    {
        Ok(response) => {
            tracing::info!(
                request_id = %message_id,
                paradigm = %paradigm,
                actual_target,
                predicted_target,
                response = %response,
                "预测结果上报成功"
            );
        }
        Err(error) => {
            tracing::warn!(
                request_id = %message_id,
                paradigm = %paradigm,
                actual_target,
                predicted_target,
                error = %error,
                "预测结果上报失败"
            );
        }
    }
}

async fn run_mi_prepare_task<R: Runtime>(
    app: AppHandle<R>,
    session_id: String,
    user_id: u64,
) -> Result<(), String> {
    let latest = BackendApi::latest_mi_resource(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        None,
        None,
        user_id,
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("查询最新资源", error))?;
    let latest_training = latest.training.clone();

    let prepared =
        prepare_mi_model_resource(app.clone(), user_id, session_id.clone(), latest).await;

    match prepared {
        Ok(result) => {
            set_mi_prepare_status(
                &app,
                &session_id,
                user_id,
                "preparing",
                "正在加载模型",
                Some(result.local_model_dir.clone()),
                result.model_record.clone(),
                result.training_record.clone(),
                None,
                None,
            )
            .await;
            let model_path = mi_sdk_model_path(&result.local_model_dir);
            load_mi_model(
                app.clone(),
                app.state::<PythonSidecarState>(),
                model_path.to_string_lossy().as_ref(),
                None,
            )
            .await
            .map_err(|error| ensure_mi_model_stage_error("加载模型", error))?;

            set_mi_prepare_status(
                &app,
                &session_id,
                user_id,
                "ready",
                "MI 环境已就绪，可开始分类",
                Some(result.local_model_dir),
                result.model_record,
                result.training_record,
                None,
                None,
            )
            .await;
            Ok(())
        }
        Err(error) if error == "MI_TRAINING_REQUIRED" => {
            set_mi_prepare_status(
                &app,
                &session_id,
                user_id,
                "training_required",
                "请先完成 MI 训练",
                None,
                None,
                None,
                Some("MI_TRAINING_REQUIRED".to_string()),
                Some("请先完成 MI 训练".to_string()),
            )
            .await;
            Ok(())
        }
        Err(error) => {
            set_mi_prepare_status(
                &app,
                &session_id,
                user_id,
                "failed",
                "MI 环境准备失败，请重试",
                None,
                None,
                latest_training,
                Some("MI_PREPARE_FAILED".to_string()),
                Some(error.clone()),
            )
            .await;
            Err(error)
        }
    }
}

async fn prepare_mi_model_resource<R: Runtime>(
    app: AppHandle<R>,
    user_id: u64,
    session_id: String,
    latest: MiLatestResourceResponse,
) -> Result<EnsureMiModelResult, String> {
    if let Some(model_record) = latest.model.clone() {
        let model_dir = mi_model_dir(&app, model_record.id)?;
        if has_usable_model_cache(&model_dir)? {
            return Ok(EnsureMiModelResult {
                local_model_dir: model_dir.to_string_lossy().to_string(),
                source: "cached_model".to_string(),
                model_record: Some(model_record),
                training_record: latest.training,
            });
        }

        set_mi_prepare_status(
            &app,
            &session_id,
            user_id,
            "preparing",
            "正在下载模型",
            None,
            Some(model_record.clone()),
            latest.training.clone(),
            None,
            None,
        )
        .await;
        let zip_path = model_dir.join("model.zip");
        download_to_file(&model_record.model_url, &zip_path)
            .await
            .map_err(|error| ensure_mi_model_stage_error("下载模型", error))?;
        unzip_model_archive(&zip_path, &model_dir)
            .await
            .map_err(|error| ensure_mi_model_stage_error("解压模型", error))?;

        return Ok(EnsureMiModelResult {
            local_model_dir: model_dir.to_string_lossy().to_string(),
            source: "downloaded_model".to_string(),
            model_record: Some(model_record),
            training_record: latest.training,
        });
    }

    let training_record = latest
        .training
        .clone()
        .ok_or_else(|| "MI_TRAINING_REQUIRED".to_string())?;
    prepare_mi_model_from_training_record(app, user_id, session_id, training_record).await
}

async fn prepare_mi_model_from_training_record<R: Runtime>(
    app: AppHandle<R>,
    user_id: u64,
    session_id: String,
    training_record: MiTrainingRecord,
) -> Result<EnsureMiModelResult, String> {
    let bdf_path = mi_training_bdf_path(&app, training_record.id)?;
    let trained_from_cached_bdf = bdf_path.exists();
    if !trained_from_cached_bdf {
        set_mi_prepare_status(
            &app,
            &session_id,
            user_id,
            "preparing",
            "正在下载训练数据",
            None,
            None,
            Some(training_record.clone()),
            None,
            None,
        )
        .await;
        download_to_file(&training_record.bdf_url, &bdf_path)
            .await
            .map_err(|error| ensure_mi_model_stage_error("下载训练BDF", error))?;
    }

    set_mi_prepare_status(
        &app,
        &session_id,
        user_id,
        "preparing",
        "正在训练模型",
        None,
        None,
        Some(training_record.clone()),
        None,
        None,
    )
    .await;

    let model_prefix = mi_training_model_prefix_path(training_record.id);
    train_mi_model(
        app.clone(),
        app.state::<PythonSidecarState>(),
        bdf_path.to_string_lossy().to_string(),
        model_prefix.to_string_lossy().as_ref(),
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("本地训练", error))?;

    let generated_files = collect_generated_model_files(&model_prefix)
        .map_err(|error| ensure_mi_model_stage_error("收集模型文件", error))?;
    let model_zip_path = zip_generated_model_files(&model_prefix, &generated_files)
        .await
        .map_err(|error| ensure_mi_model_stage_error("打包模型文件", error))?;

    set_mi_prepare_status(
        &app,
        &session_id,
        user_id,
        "preparing",
        "正在上传模型",
        None,
        None,
        Some(training_record.clone()),
        None,
        None,
    )
    .await;

    let uploaded = BackendApi::upload_file(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        None,
        None,
        &model_zip_path.to_string_lossy(),
        None,
        None,
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("上传模型文件", error))?;

    let created_model = BackendApi::create_mi_model_record(
        app.state::<AppConfigState>(),
        app.state::<BackendSessionState>(),
        None,
        None,
        &CreateMiModelRecordRequest {
            user_id,
            training_record_id: training_record.id,
            name: format!("{}-model", training_record.name),
            model_url: uploaded.url.clone(),
            remark: Some("桌面端本地训练生成".to_string()),
        },
    )
    .await
    .map_err(|error| ensure_mi_model_stage_error("创建模型记录", error))?;

    let model_dir = mi_model_dir(&app, created_model.id)?;
    copy_file_to_dir(&model_zip_path, &model_dir.join("model.zip"))
        .map_err(|error| ensure_mi_model_stage_error("写入本地模型缓存", error))?;
    unzip_model_archive(&model_dir.join("model.zip"), &model_dir)
        .await
        .map_err(|error| ensure_mi_model_stage_error("解压新模型", error))?;

    Ok(EnsureMiModelResult {
        local_model_dir: model_dir.to_string_lossy().to_string(),
        source: if trained_from_cached_bdf {
            "trained_from_cached_bdf".to_string()
        } else {
            "trained_from_downloaded_bdf".to_string()
        },
        model_record: Some(created_model),
        training_record: Some(training_record),
    })
}

fn mi_sdk_model_path(local_model_dir: &str) -> PathBuf {
    Path::new(local_model_dir).join("model")
}

fn mi_storage_root<R: Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    let base = app
        .path()
        .app_local_data_dir()
        .map_err(|error| error.to_string())?
        .join("mi");
    fs::create_dir_all(&base).map_err(|error| error.to_string())?;
    Ok(base)
}

fn mi_model_dir<R: Runtime>(app: &AppHandle<R>, model_id: u64) -> Result<PathBuf, String> {
    let dir = mi_storage_root(app)?
        .join("model")
        .join(model_id.to_string());
    fs::create_dir_all(&dir).map_err(|error| error.to_string())?;
    Ok(dir)
}

fn mi_training_bdf_path<R: Runtime>(
    app: &AppHandle<R>,
    training_id: u64,
) -> Result<PathBuf, String> {
    let dir = mi_storage_root(app)?
        .join("bdf")
        .join(training_id.to_string());
    fs::create_dir_all(&dir).map_err(|error| error.to_string())?;
    Ok(dir.join("training.bdf"))
}

fn mi_training_model_prefix_path(training_id: u64) -> PathBuf {
    std::env::temp_dir()
        .join("mindsoul")
        .join("mi-models")
        .join(format!("training-{}-{}", training_id, now_ts()))
        .join("model")
}

fn has_usable_model_cache(dir: &Path) -> Result<bool, String> {
    if !dir.exists() {
        return Ok(false);
    }
    for entry in fs::read_dir(dir).map_err(|error| error.to_string())? {
        let path = entry.map_err(|error| error.to_string())?.path();
        if path.is_file()
            && path
                .file_name()
                .and_then(|value| value.to_str())
                .is_some_and(|name| name != "model.zip")
        {
            return Ok(true);
        }
    }
    Ok(false)
}

async fn download_to_file(url: &str, target_path: &Path) -> Result<(), String> {
    if let Some(parent) = target_path.parent() {
        fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    }
    let tmp_path = target_path.with_extension(format!("{}.tmp", now_ts()));
    let response = reqwest::get(url).await.map_err(|error| error.to_string())?;
    let response = response
        .error_for_status()
        .map_err(|error| error.to_string())?;
    let bytes = response.bytes().await.map_err(|error| error.to_string())?;
    tokio::fs::write(&tmp_path, &bytes)
        .await
        .map_err(|error| error.to_string())?;
    if target_path.exists() {
        fs::remove_file(target_path).map_err(|error| error.to_string())?;
    }
    fs::rename(&tmp_path, target_path).map_err(|error| error.to_string())?;
    Ok(())
}

fn copy_file_to_dir(source: &Path, target: &Path) -> Result<(), String> {
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    }
    fs::copy(source, target).map_err(|error| error.to_string())?;
    Ok(())
}

async fn unzip_model_archive(zip_path: &Path, target_dir: &Path) -> Result<(), String> {
    let zip_path = zip_path.to_path_buf();
    let target_dir = target_dir.to_path_buf();
    tokio::task::spawn_blocking(move || -> Result<(), String> {
        fs::create_dir_all(&target_dir).map_err(|error| error.to_string())?;
        let file = File::open(&zip_path).map_err(|error| error.to_string())?;
        let mut archive = zip::ZipArchive::new(file).map_err(|error| error.to_string())?;
        for index in 0..archive.len() {
            let mut entry = archive.by_index(index).map_err(|error| error.to_string())?;
            let Some(name) = entry.enclosed_name().map(|value| value.to_path_buf()) else {
                continue;
            };
            let out_path = target_dir.join(name);
            if entry.is_dir() {
                fs::create_dir_all(&out_path).map_err(|error| error.to_string())?;
                continue;
            }
            if let Some(parent) = out_path.parent() {
                fs::create_dir_all(parent).map_err(|error| error.to_string())?;
            }
            let mut output = File::create(&out_path).map_err(|error| error.to_string())?;
            std::io::copy(&mut entry, &mut output).map_err(|error| error.to_string())?;
        }
        Ok(())
    })
    .await
    .map_err(|error| error.to_string())?
}

fn mi_model_prefix_path(session_id: &str) -> PathBuf {
    let base_dir = std::env::temp_dir()
        .join("mindsoul")
        .join("mi-models")
        .join(format!(
            "{}-{}",
            sanitize_path_segment(session_id),
            now_ts()
        ));
    base_dir.join("model")
}

fn sanitize_path_segment(value: &str) -> String {
    value
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' {
                ch
            } else {
                '_'
            }
        })
        .collect()
}

async fn train_mi_model<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    data_path: String,
    save_path: &str,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!(
            "mi-model-train-{}-{}",
            sanitize_path_segment(&data_path),
            now_ts()
        ),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/mi/model/train".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({
            "dataPath": data_path,
            "savePath": save_path,
        }),
    };

    let response = protocol_request_to_python(app, python_state, &request).await?;
    if response.kind != "response" {
        return Err(response.payload["message"]
            .as_str()
            .unwrap_or("mi model train failed")
            .to_string());
    }
    Ok(response.payload)
}

async fn load_mi_model<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    model_path: &str,
    window_time: Option<f64>,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!(
            "mi-model-load-{}-{}",
            sanitize_path_segment(model_path),
            now_ts()
        ),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/mi/model/load".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({
            "modelPath": model_path,
            "windowTime": window_time.unwrap_or(4.0),
        }),
    };

    let response = protocol_request_to_python(app, python_state, &request).await?;
    if response.kind != "response" {
        return Err(response.payload["message"]
            .as_str()
            .unwrap_or("mi model load failed")
            .to_string());
    }
    Ok(response.payload)
}

async fn classify_mi<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    window_time: Option<f64>,
) -> Result<i64, String> {
    let request = WireMessage {
        id: format!("mi-classify-{}", now_ts()),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/mi/classify".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({
            "windowTime": window_time.unwrap_or(4.0),
        }),
    };

    let response = protocol_request_to_python(app, python_state, &request).await?;
    if response.kind != "response" {
        return Err(response.payload["message"]
            .as_str()
            .unwrap_or("mi classify failed")
            .to_string());
    }
    response.payload["result"]
        .as_i64()
        .ok_or_else(|| "missing mi classify result".to_string())
}

fn collect_generated_model_files(model_prefix: &Path) -> Result<Vec<PathBuf>, String> {
    let parent = model_prefix
        .parent()
        .ok_or_else(|| "invalid model prefix path".to_string())?;
    let prefix = model_prefix
        .file_name()
        .and_then(|value| value.to_str())
        .ok_or_else(|| "invalid model prefix name".to_string())?;

    let mut files = Vec::new();
    for entry in fs::read_dir(parent).map_err(|error| error.to_string())? {
        let entry = entry.map_err(|error| error.to_string())?;
        let path = entry.path();
        if !path.is_file() {
            continue;
        }
        let Some(name) = path.file_name().and_then(|value| value.to_str()) else {
            continue;
        };
        if name.starts_with(prefix) && !name.ends_with(".zip") {
            files.push(path);
        }
    }
    files.sort();
    if files.is_empty() {
        return Err(format!(
            "未找到模型产物: prefix={}",
            model_prefix.to_string_lossy()
        ));
    }
    Ok(files)
}

async fn zip_generated_model_files(
    model_prefix: &Path,
    generated_files: &[PathBuf],
) -> Result<PathBuf, String> {
    let zip_path = model_prefix
        .parent()
        .ok_or_else(|| "invalid model prefix parent".to_string())?
        .join("model.zip");
    let files = generated_files.to_vec();
    let zip_path_for_worker = zip_path.clone();
    tokio::task::spawn_blocking(move || -> Result<(), String> {
        let file = File::create(&zip_path_for_worker).map_err(|error| error.to_string())?;
        let mut writer = zip::ZipWriter::new(file);
        let options =
            SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);

        for path in files {
            let file_name = path
                .file_name()
                .and_then(|value| value.to_str())
                .ok_or_else(|| "invalid model file name".to_string())?;
            writer
                .start_file(file_name, options)
                .map_err(|error| error.to_string())?;
            let bytes = fs::read(&path).map_err(|error| error.to_string())?;
            writer
                .write_all(&bytes)
                .map_err(|error| error.to_string())?;
        }
        writer.finish().map_err(|error| error.to_string())?;
        Ok(())
    })
    .await
    .map_err(|error| error.to_string())??;
    Ok(zip_path)
}

fn build_eeg_to_text_start_payload(session_id: &str, payload: Value) -> Result<Value, String> {
    let started_at = payload
        .get("startedAt")
        .cloned()
        .ok_or_else(|| "missing eeg-to-text startedAt".to_string())?;

    Ok(serde_json::json!({
        "sessionId": session_id,
        "startedAt": started_at,
    }))
}

fn build_eeg_to_image_start_payload(session_id: &str, payload: Value) -> Result<Value, String> {
    let started_at = payload
        .get("startedAt")
        .cloned()
        .ok_or_else(|| "missing eeg-to-image startedAt".to_string())?;

    Ok(serde_json::json!({
        "sessionId": session_id,
        "startedAt": started_at,
    }))
}

fn build_eeg_to_text_stop_payload(
    session_id: &str,
    artifact: Value,
    bdf_upload: Value,
    marker_upload: Value,
    predict: Value,
) -> Value {
    let bdf_url = bdf_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .cloned()
        .unwrap_or(Value::Null);
    let marker_url = marker_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .cloned()
        .unwrap_or(Value::Null);

    serde_json::json!({
        "sessionId": session_id,
        "trainingName": artifact.get("trainingName").cloned().unwrap_or(Value::Null),
        "startedAt": artifact.get("startedAt").cloned().unwrap_or(Value::Null),
        "endedAt": artifact.get("endedAt").cloned().unwrap_or(Value::Null),
        "durationMs": artifact.get("durationMs").cloned().unwrap_or(Value::Null),
        "filePath": artifact.get("filePath").cloned().unwrap_or(Value::Null),
        "fileSizeBytes": artifact.get("fileSizeBytes").cloned().unwrap_or(Value::Null),
        "bdfUrl": bdf_url,
        "markerJsonlUrl": marker_url,
        "result": predict,
    })
}

fn eeg_to_text_stage_error(stage: &str, error: impl std::fmt::Display) -> String {
    format!("EEG-to-text {}失败: {}", stage, error)
}

fn marker_file_has_entries(path: &Path) -> Result<bool, String> {
    let file = File::open(path).map_err(|error| error.to_string())?;
    let reader = BufReader::new(file);
    for line in reader.lines() {
        let line = line.map_err(|error| error.to_string())?;
        if !line.trim().is_empty() {
            return Ok(true);
        }
    }
    Ok(false)
}

fn eeg_to_image_stage_error(stage: &str, error: impl std::fmt::Display) -> String {
    format!("EEG-to-image {}失败: {}", stage, error)
}

fn build_eeg_to_image_stop_payload(
    session_id: &str,
    artifact: Value,
    bdf_upload: Value,
    predict: Value,
) -> Value {
    let bdf_url = bdf_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .cloned()
        .unwrap_or(Value::Null);

    serde_json::json!({
        "sessionId": session_id,
        "trainingName": artifact.get("trainingName").cloned().unwrap_or(Value::Null),
        "startedAt": artifact.get("startedAt").cloned().unwrap_or(Value::Null),
        "endedAt": artifact.get("endedAt").cloned().unwrap_or(Value::Null),
        "durationMs": artifact.get("durationMs").cloned().unwrap_or(Value::Null),
        "filePath": artifact.get("filePath").cloned().unwrap_or(Value::Null),
        "fileSizeBytes": artifact.get("fileSizeBytes").cloned().unwrap_or(Value::Null),
        "bdfUrl": bdf_url,
        "result": predict,
    })
}

async fn run_reconnect_loop<R: Runtime>(
    app: AppHandle<R>,
    shared_state: Arc<Mutex<SessionRuntimeState>>,
    device: DiscoveredDevice,
    doctor_id: u64,
    backend_device_user_id: u64,
    backend_base_url: String,
    backend_auth_token: Option<String>,
) {
    let app_config_state = app.state::<AppConfigState>();
    let backend_session_state = app.state::<BackendSessionState>();
    let client = BackendApi::authorized_client_from_values(
        &app_config_state,
        &backend_session_state,
        Some(backend_base_url),
        backend_auth_token,
    )
    .await;
    let mut elapsed = 0_u64;

    for delay in linear_backoff_ms(20) {
        if elapsed >= RECONNECT_WINDOW_MS || is_session_closed(&shared_state).await {
            break;
        }

        sleep(std::time::Duration::from_millis(delay)).await;
        elapsed += delay;

        if is_session_closed(&shared_state).await {
            return;
        }

        match connect_and_handshake(&device, doctor_id, backend_device_user_id, &client).await {
            Ok(session) => {
                app.state::<XRContextState>()
                    .set_connected(session.xr_user_id, now_ts())
                    .await;
                let mut runtime = shared_state.lock().await;
                runtime.snapshot = snapshot_with_command(
                    "ACTIVE",
                    &session.session_id,
                    &device.device_id,
                    "",
                    &runtime.snapshot.last_command_id,
                    &runtime.snapshot.last_command_action,
                    &runtime.snapshot.last_command_result,
                );
                runtime.active_session = Some(session);
                log_session_state(&runtime.snapshot, 1);
                return;
            }
            Err(error) => {
                let mut runtime = shared_state.lock().await;
                runtime.active_session = None;
                runtime.snapshot = snapshot_with_command(
                    "RECONNECTING",
                    "",
                    &device.device_id,
                    &error.to_string(),
                    &runtime.snapshot.last_command_id,
                    &runtime.snapshot.last_command_action,
                    &runtime.snapshot.last_command_result,
                );
                log_session_state(&runtime.snapshot, 1);
            }
        }
    }

    let mut runtime = shared_state.lock().await;
    runtime.active_session = None;
    runtime.snapshot = snapshot_with_command(
        "CLOSED",
        "",
        &device.device_id,
        "RECONNECT_TIMEOUT",
        &runtime.snapshot.last_command_id,
        &runtime.snapshot.last_command_action,
        &runtime.snapshot.last_command_result,
    );
    log_session_state(&runtime.snapshot, 0);
    app.state::<XRContextState>().clear().await;
}

async fn is_session_closed(shared_state: &Arc<Mutex<SessionRuntimeState>>) -> bool {
    let runtime = shared_state.lock().await;
    runtime.snapshot.state == "CLOSED"
}

fn snapshot_with_command(
    state: &str,
    session_id: &str,
    device_id: &str,
    error_code: &str,
    last_command_id: &str,
    last_command_action: &str,
    last_command_result: &str,
) -> ConnectionStateSnapshot {
    ConnectionStateSnapshot {
        state: state.to_string(),
        session_id: session_id.to_string(),
        device_id: device_id.to_string(),
        error_code: error_code.to_string(),
        updated_at: now_ts(),
        last_command_id: last_command_id.to_string(),
        last_command_action: last_command_action.to_string(),
        last_command_result: last_command_result.to_string(),
    }
}

fn log_session_state(snapshot: &ConnectionStateSnapshot, seq: u64) {
    if snapshot.state == "ACTIVE" && !should_log_active_session_state(snapshot, seq) {
        return;
    }

    tracing::info!(
        session_id = %snapshot.session_id,
        device_id = %snapshot.device_id,
        seq,
        error_code = %snapshot.error_code,
        state = %snapshot.state,
        "会话状态"
    );
}

fn should_log_active_session_state(snapshot: &ConnectionStateSnapshot, seq: u64) -> bool {
    const ACTIVE_LOG_INTERVAL_MS: u64 = 10_000;
    static ACTIVE_LOG_TIMES: OnceLock<StdMutex<HashMap<String, (u64, String, u64)>>> =
        OnceLock::new();

    let now = now_ts();
    let key = format!("{}:{}", snapshot.session_id, snapshot.device_id);
    let current_error = snapshot.error_code.clone();
    let state = ACTIVE_LOG_TIMES.get_or_init(|| StdMutex::new(HashMap::new()));
    let Ok(mut guard) = state.lock() else {
        return true;
    };

    match guard.get(&key) {
        Some((last_ts, last_error, last_seq))
            if now.saturating_sub(*last_ts) < ACTIVE_LOG_INTERVAL_MS
                && *last_error == current_error
                && seq >= *last_seq =>
        {
            false
        }
        _ => {
            guard.insert(key, (now, current_error, seq));
            true
        }
    }
}

fn transport_log_entry(peer: &str, message: &WireMessage) -> TransportLogEntry {
    let payload = if message.path == "/xr/marker/report" {
        format!(
            "markerId={} markerType={} markerAt={}",
            message.payload["markerId"].as_str().unwrap_or("--"),
            message.payload["markerType"].as_str().unwrap_or("--"),
            message.payload["markerAt"].as_u64().unwrap_or_default(),
        )
    } else {
        serde_json::to_string(&message.payload).unwrap_or_else(|_| "{}".to_string())
    };
    TransportLogEntry {
        direction: "RECEIVED".to_string(),
        peer: peer.to_string(),
        message: format!(
            "{} {} replyTo={} payload={}",
            message.kind,
            message.path,
            message.reply_to.as_deref().unwrap_or("--"),
            payload
        ),
        ts: message.ts,
    }
}

fn now_ts() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

fn response_id(request_id: &str) -> String {
    format!("{request_id}:response")
}

fn ensure_python_response(response: &WireMessage, fallback: &str) -> Result<(), String> {
    if response.kind != "response" {
        return Err(response.payload["message"]
            .as_str()
            .unwrap_or(fallback)
            .to_string());
    }
    Ok(())
}

#[tauri::command]
pub async fn start_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    recording_name: Option<String>, subject_id: Option<String>, task_name: Option<String>,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!("recording-start-{}", now_ts()),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/recording/start".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({"recordingName":recording_name,"subjectId":subject_id,"taskName":task_name}),
    };
    let response = protocol_request_to_python(app, python_state, &request).await?;
    ensure_python_response(&response, "recording start failed")?;
    tracing::info!(payload = %response.payload, "Py 端录制启动成功");
    Ok(response.payload)
}

#[tauri::command]
pub async fn stop_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!("recording-stop-{}", now_ts()),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/recording/stop".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({}),
    };
    let response = protocol_request_to_python(app, python_state, &request).await?;
    ensure_python_response(&response, "recording stop failed")?;
    tracing::info!(payload = %response.payload, "Py 端录制停止成功");
    Ok(response.payload)
}

#[tauri::command]
pub async fn get_recording_status<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!("recording-status-{}", now_ts()),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/recording/status".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({}),
    };
    let response = protocol_request_to_python(app, python_state, &request).await?;
    ensure_python_response(&response, "recording status failed")?;
    Ok(response.payload)
}

#[tauri::command]
pub async fn start_training_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    params: TrainingRecordingStartParams,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!(
            "training-recording-start-{}-{}",
            params.session_id,
            now_ts()
        ),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/recording/training/start".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({
            "sessionId": params.session_id,
            "paradigm": params.paradigm,
            "trainingName": params.training_name,
        }),
    };

    let response = protocol_request_to_python(app, python_state, &request).await?;
    if response.kind != "response" {
        return Err(response.payload["message"]
            .as_str()
            .unwrap_or("training recording start failed")
            .to_string());
    }
    Ok(response.payload)
}

#[tauri::command]
pub async fn stop_training_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    session_id: String,
) -> Result<Value, String> {
    let request = WireMessage {
        id: format!("training-recording-stop-{}-{}", session_id, now_ts()),
        reply_to: None,
        source: "core".to_string(),
        target: "py".to_string(),
        kind: "request".to_string(),
        path: "/bci/recording/training/stop".to_string(),
        ts: now_ts(),
        payload: serde_json::json!({
            "sessionId": session_id,
        }),
    };

    let response = protocol_request_to_python(app, python_state, &request).await?;
    if response.kind != "response" {
        return Err(response.payload["message"]
            .as_str()
            .unwrap_or("training recording stop failed")
            .to_string());
    }
    Ok(response.payload)
}

#[tauri::command]
pub async fn start_eeg_to_text_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    params: EegToTextStartParams,
) -> Result<Value, String> {
    let payload = start_training_recording(
        app,
        python_state,
        TrainingRecordingStartParams {
            session_id: params.session_id.clone(),
            paradigm: "eeg_to_text".to_string(),
            training_name: params
                .training_name
                .or_else(|| Some("eeg-to-text".to_string())),
        },
    )
    .await?;
    build_eeg_to_text_start_payload(&params.session_id, payload)
}

#[tauri::command]
pub async fn start_eeg_to_image_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    params: EegToImageStartParams,
) -> Result<Value, String> {
    let payload = start_training_recording(
        app,
        python_state,
        TrainingRecordingStartParams {
            session_id: params.session_id.clone(),
            paradigm: "eeg_to_image".to_string(),
            training_name: params
                .training_name
                .or_else(|| Some("eeg-to-image".to_string())),
        },
    )
    .await?;
    tracing::info!(
        session_id = %params.session_id,
        payload = %payload,
        "eeg_to_image_start_recording_ready"
    );
    build_eeg_to_image_start_payload(&params.session_id, payload)
}

#[tauri::command]
pub async fn stop_eeg_to_text_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    params: EegToTextStopParams,
) -> Result<Value, String> {
    let artifact_result =
        stop_training_recording(app.clone(), python_state, params.session_id.clone()).await?;
    let artifact = artifact_result
        .get("artifact")
        .cloned()
        .ok_or_else(|| "missing eeg-to-text artifact".to_string())?;
    tracing::info!(
        session_id = %params.session_id,
        artifact = %artifact,
        "eeg_to_text_stop_artifact_ready"
    );

    let file_path = artifact["filePath"]
        .as_str()
        .ok_or_else(|| "missing artifact filePath".to_string())?
        .to_string();

    // 上传 BDF 文件
    let bdf_upload = upload_recording_file(
        app_config_state.clone(),
        backend_session_state.clone(),
        file_path.clone(),
        None,
        None,
        None,
    )
    .await
    .map_err(|error| eeg_to_text_stage_error("上传BDF文件", error))?;
    tracing::info!(
        session_id = %params.session_id,
        file_path = %file_path,
        upload = %bdf_upload,
        "eeg_to_text_bdf_uploaded"
    );

    let bdf_url = bdf_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .and_then(|value| value.as_str())
        .ok_or_else(|| "missing uploaded bdf url".to_string())?;

    // 上传 marker JSONL 文件（与 BDF 同名同目录）
    let marker_path = artifact
        .get("markerPath")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "missing artifact markerPath".to_string())?
        .to_string();

    if !marker_file_has_entries(Path::new(&marker_path))
        .map_err(|error| eeg_to_text_stage_error("检查Marker文件", error))?
    {
        return Ok(build_eeg_to_text_stop_payload(
            &params.session_id,
            artifact,
            bdf_upload,
            Value::Null,
            serde_json::json!({
                "ok": false,
                "message": "未采集到有效 marker，已跳过推理",
                "preview": Value::Null,
                "summary": Value::Null,
                "runId": Value::Null,
                "bdfAdaptation": Value::Null,
            }),
        ));
    }

    let marker_upload = upload_recording_file(
        app_config_state.clone(),
        backend_session_state.clone(),
        marker_path,
        None,
        None,
        None,
    )
    .await
    .map_err(|error| eeg_to_text_stage_error("上传Marker文件", error))?;
    tracing::info!(
        session_id = %params.session_id,
        marker_path = %artifact["markerPath"].as_str().unwrap_or_default(),
        upload = %marker_upload,
        "eeg_to_text_marker_uploaded"
    );

    let marker_url = marker_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .and_then(|value| value.as_str())
        .ok_or_else(|| "missing uploaded marker url".to_string())?;

    tracing::info!(
        session_id = %params.session_id,
        bdf_url = %bdf_url,
        marker_url = %marker_url,
        dataset_key = ?params.dataset_key,
        task_key = ?params.task_key,
        real_subject_name = ?params.real_subject_name,
        prompt_subject_key = ?params.prompt_subject_key,
        batch_size = ?params.batch_size,
        pre_sec = ?params.pre_sec,
        post_sec = ?params.post_sec,
        "eeg_to_text_predict_request"
    );
    crate::model_usage::preflight(&app).await?;
    let usage_account=app.state::<BackendSessionState>().current_user_id().await.ok_or("请先登录")?;
    let usage_mode=crate::model_usage::mode(&app,"EEG_TEXT").await;
    let mut predict_result = BackendApi::eeg_to_text_predict(
        app_config_state,
        backend_session_state,
        None,
        None,
        bdf_url,
        marker_url,
        params.dataset_key.as_deref(),
        params.task_key.as_deref(),
        params.real_subject_name.as_deref(),
        params.prompt_subject_key.as_deref(),
        params.batch_size,
        params.pre_sec,
        params.post_sec,
    )
    .await
    .map_err(|error| eeg_to_text_stage_error("调用预测接口", error))?;
    if predict_result.get("ok").and_then(Value::as_bool) != Some(false) {
        if app.state::<BackendSessionState>().current_user_id().await != Some(usage_account) {
            return Err("账户已切换，请重新运行任务".into());
        }
        if predict_result.get("usage_record_id").is_some() && !predict_result["usage_record_id"].is_null() {
            let b=&predict_result["brain_token_billing"];
            if b["billingEnabled"] != true || !(b["applied"]==true || b["idempotent"]==true || b["mode"]=="no_billable_usage") {
                return Err("Token 结算未确认".into());
            }
        } else {
            let receipt = crate::model_usage::settle_recording(&app, &format!("eeg_text-{}", params.session_id), "EEG_TEXT", &artifact, &usage_mode).await?;
        predict_result["brain_token_usage"] = receipt["brain_token_usage"].clone();
        predict_result["brain_token_billing"] = receipt["brain_token_billing"].clone();
        }
    }
    tracing::info!(
        session_id = %params.session_id,
        predict_result = %predict_result,
        "eeg_to_text_predict_response"
    );

    Ok(build_eeg_to_text_stop_payload(
        &params.session_id,
        artifact,
        bdf_upload,
        marker_upload,
        predict_result,
    ))
}

#[tauri::command]
pub async fn stop_eeg_to_image_recording<R: Runtime>(
    app: AppHandle<R>,
    python_state: State<'_, PythonSidecarState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    params: EegToImageStopParams,
) -> Result<Value, String> {
    let artifact_result =
        stop_training_recording(app.clone(), python_state, params.session_id.clone()).await?;
    let artifact = artifact_result
        .get("artifact")
        .cloned()
        .ok_or_else(|| "missing eeg-to-image artifact".to_string())?;
    tracing::info!(
        session_id = %params.session_id,
        artifact = %artifact,
        "eeg_to_image_stop_artifact_ready"
    );

    let file_path = artifact["filePath"]
        .as_str()
        .ok_or_else(|| "missing artifact filePath".to_string())?
        .to_string();
    let bdf_upload = upload_recording_file(
        app_config_state.clone(),
        backend_session_state.clone(),
        file_path.clone(),
        None,
        None,
        None,
    )
    .await
    .map_err(|error| eeg_to_image_stage_error("上传BDF文件", error))?;
    tracing::info!(
        session_id = %params.session_id,
        file_path = %file_path,
        upload = %bdf_upload,
        "eeg_to_image_bdf_uploaded"
    );

    let bdf_url = bdf_upload
        .get("file")
        .and_then(|value| value.get("url"))
        .and_then(|value| value.as_str())
        .ok_or_else(|| "missing uploaded bdf url".to_string())?;

    tracing::info!(
        session_id = %params.session_id,
        bdf_url = %bdf_url,
        label = ?params.label,
        trial_pad_before_sec = params.trial_pad_before_sec,
        trial_pad_after_sec = params.trial_pad_after_sec,
        manual_offset_seconds = params.manual_offset_seconds,
        "eeg_to_image_create_task_request"
    );
    crate::model_usage::preflight(&app).await?;
    let usage_account=app.state::<BackendSessionState>().current_user_id().await.ok_or("请先登录")?;
    let usage_mode=crate::model_usage::mode(&app,"EEG_IMAGE").await;
    let mut predict_result = BackendApi::eeg_to_image_create_task(
        app_config_state,
        backend_session_state,
        None,
        None,
        bdf_url,
        params.label.as_deref(),
        params.trial_pad_before_sec,
        params.trial_pad_after_sec,
        params.manual_offset_seconds,
    )
    .await
    .map_err(|error| eeg_to_image_stage_error("调用图像任务接口", error))?;
    if predict_result.get("ok").and_then(Value::as_bool) != Some(false) {
        if app.state::<BackendSessionState>().current_user_id().await != Some(usage_account) {
            return Err("账户已切换，请重新运行任务".into());
        }
        if predict_result.get("usage_record_id").is_some() && !predict_result["usage_record_id"].is_null() {
            let b=&predict_result["brain_token_billing"];
            if b["billingEnabled"] != true || !(b["applied"]==true || b["idempotent"]==true || b["mode"]=="no_billable_usage") {
                return Err("Token 结算未确认".into());
            }
        } else {
            let receipt = crate::model_usage::settle_recording(&app, &format!("eeg_image-{}", params.session_id), "EEG_IMAGE", &artifact, &usage_mode).await?;
        predict_result["brain_token_usage"] = receipt["brain_token_usage"].clone();
        predict_result["brain_token_billing"] = receipt["brain_token_billing"].clone();
        }
    }
    tracing::info!(
        session_id = %params.session_id,
        predict_result = %predict_result,
        "eeg_to_image_create_task_response"
    );

    Ok(build_eeg_to_image_stop_payload(
        &params.session_id,
        artifact,
        bdf_upload,
        predict_result,
    ))
}

#[tauri::command]
pub async fn upload_recording_file(
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    file_path: String,
    backend_auth_token: Option<String>,
    backend_base_url: Option<String>,
    artifact: Option<Value>,
) -> Result<Value, String> {
    if !Path::new(&file_path).exists() {
        return Err(format!("file not found: {file_path}"));
    }

    let file_name = Path::new(&file_path)
        .file_name()
        .and_then(|value| value.to_str())
        .map(|value| value.to_string());

    let uploaded = BackendApi::upload_file(
        app_config_state,
        backend_session_state,
        backend_base_url,
        backend_auth_token,
        &file_path,
        file_name.as_deref(),
        Some("application/octet-stream"),
    )
    .await?;

    Ok(serde_json::json!({
        "file": uploaded,
        "artifact": artifact,
    }))
}

#[tauri::command]
pub async fn upload_log_files(
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    backend_auth_token: Option<String>,
    backend_base_url: Option<String>,
) -> Result<Value, String> {
    let log_dir = log_dir();
    let core_log_path = resolved_log_file_path(&log_dir, "bci-core")?;
    let py_log_path = resolved_log_file_path(&log_dir, "bci-py")?;

    let core_uploaded = upload_named_file(
        app_config_state.clone(),
        backend_session_state.clone(),
        backend_base_url.clone(),
        backend_auth_token.clone(),
        &core_log_path,
        "bci-core",
    )
    .await?;

    let py_uploaded = upload_named_file(
        app_config_state,
        backend_session_state,
        backend_base_url,
        backend_auth_token,
        &py_log_path,
        "bci-py",
    )
    .await?;

    Ok(serde_json::json!({
        "coreLog": {
            "filePath": core_log_path,
            "url": core_uploaded.url,
        },
        "pythonLog": {
            "filePath": py_log_path,
            "url": py_uploaded.url,
        },
    }))
}

fn resolved_log_file_path(log_dir: &Path, prefix: &str) -> Result<String, String> {
    let current = current_log_file_path(log_dir, prefix);
    let path = if current.exists() {
        current
    } else {
        find_latest_log_file(log_dir, prefix)
            .ok_or_else(|| format!("log file not found for prefix: {prefix}"))?
    };
    Ok(path.to_string_lossy().to_string())
}

async fn upload_named_file(
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    backend_base_url: Option<String>,
    backend_auth_token: Option<String>,
    file_path: &str,
    file_prefix: &str,
) -> Result<crate::backend::types::UploadedFile, String> {
    let file_name = canonical_log_upload_name(file_prefix, file_path).or_else(|| {
        Path::new(file_path)
            .file_name()
            .and_then(|value| value.to_str())
            .map(|value| value.to_string())
    });

    BackendApi::upload_file(
        app_config_state,
        backend_session_state,
        backend_base_url,
        backend_auth_token,
        file_path,
        file_name.as_deref(),
        Some("text/plain"),
    )
    .await
}

fn canonical_log_upload_name(file_prefix: &str, file_path: &str) -> Option<String> {
    let file_name = Path::new(file_path).file_name()?.to_str()?;
    let new_prefix = format!("{file_prefix}.");
    let legacy_prefix = format!("{file_prefix}.log.");

    if let Some(date) = file_name
        .strip_prefix(&new_prefix)
        .and_then(|value| value.strip_suffix(".log"))
    {
        return Some(format!("{file_prefix}.{date}.log"));
    }

    if let Some(date) = file_name.strip_prefix(&legacy_prefix) {
        return Some(format!("{file_prefix}.{date}.log"));
    }

    None
}

#[cfg(test)]
mod tests {
    use super::{
        build_eeg_to_image_start_payload, build_eeg_to_image_stop_payload,
        build_eeg_to_text_start_payload, build_eeg_to_text_stop_payload,
        build_mi_training_result_payload, canonical_log_upload_name, canonical_protocol_path,
        ensure_python_response, marker_file_has_entries, mi_predicted_target_str,
        parse_actual_target, parse_mi_training_request, predicted_target_from_freqs,
        resolved_log_file_path, ssvep_targets_match, transport_log_entry,
    };
    use crate::comm::protocol::WireMessage;
    use std::fs;
    use tauri::Manager;

    #[test]
    fn formats_response_wire_message_as_transport_log() {
        let message = WireMessage {
            id: "msg-8".to_string(),
            reply_to: Some("cmd-7".to_string()),
            source: "xr".to_string(),
            target: "core".to_string(),
            kind: "response".to_string(),
            path: "/xr/result/set".to_string(),
            ts: 1_773_252_634_000,
            payload: serde_json::json!({}),
        };

        let entry = transport_log_entry("192.168.31.148:37888", &message);
        assert_eq!(entry.direction, "RECEIVED");
        assert_eq!(entry.peer, "192.168.31.148:37888");
        assert!(entry.message.contains("response"));
        assert!(entry.message.contains("cmd-7"));
    }

    #[test]
    fn resolves_latest_log_file_when_current_date_file_missing() {
        let temp_dir = std::env::temp_dir().join(format!(
            "bci-desktop-session-log-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(&temp_dir).unwrap();
        fs::write(temp_dir.join("bci-py.2026-05-05-10-00.log"), "older").unwrap();
        fs::write(temp_dir.join("bci-py.2026-05-07-14-23.log"), "newer").unwrap();

        let resolved = resolved_log_file_path(&temp_dir, "bci-py").unwrap();

        assert!(resolved.ends_with("bci-py.2026-05-07-14-23.log"));

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn canonicalizes_legacy_core_log_name_for_upload() {
        let name = canonical_log_upload_name("bci-core", "/tmp/bci-core.log.2026-05-07").unwrap();
        assert_eq!(name, "bci-core.2026-05-07.log");
    }

    #[test]
    fn keeps_new_style_log_name_for_upload() {
        let name = canonical_log_upload_name("bci-py", "/tmp/bci-py.2026-05-07-14-23.log").unwrap();
        assert_eq!(name, "bci-py.2026-05-07-14-23.log");
    }

    #[test]
    fn canonicalizes_dot_style_core_log_name_for_upload() {
        let name =
            canonical_log_upload_name("bci-core", "/tmp/bci-core.2026-05-07-14-23.log").unwrap();
        assert_eq!(name, "bci-core.2026-05-07-14-23.log");
    }

    #[test]
    fn returns_error_when_python_response_kind_is_not_response() {
        let message = WireMessage {
            id: "msg-10".to_string(),
            reply_to: Some("cmd-9".to_string()),
            source: "py".to_string(),
            target: "core".to_string(),
            kind: "error".to_string(),
            path: "/bci/recording/start".to_string(),
            ts: 1_773_252_634_200,
            payload: serde_json::json!({
                "code": "RECORDING_START_FAILED",
                "message": "device not connected"
            }),
        };

        let result = ensure_python_response(&message, "recording start failed");
        assert!(result.is_err());
        assert_eq!(result.unwrap_err(), "device not connected");
    }

    #[test]
    fn formats_marker_wire_message_as_transport_log() {
        let message = WireMessage {
            id: "msg-9".to_string(),
            reply_to: None,
            source: "xr".to_string(),
            target: "core".to_string(),
            kind: "request".to_string(),
            path: "/xr/marker/report".to_string(),
            ts: 1_773_252_634_100,
            payload: serde_json::json!({
                "markerId": "marker-1",
                "markerType": "STIM_ONSET",
                "markerAt": 1_773_252_634_090u64
            }),
        };

        let entry = transport_log_entry("192.168.31.148:37888", &message);
        assert!(entry.message.contains("/xr/marker/report"));
        assert!(entry.message.contains("STIM_ONSET"));
        assert!(entry.message.contains("marker-1"));
    }

    #[test]
    fn maps_web_protocol_paths_to_xr_handlers() {
        assert_eq!(canonical_protocol_path("/web/mi/prepare"), "/xr/mi/prepare");
        assert_eq!(
            canonical_protocol_path("/web/ssvep/classify"),
            "/xr/ssvep/classify"
        );
        assert_eq!(
            canonical_protocol_path("/xr/marker/report"),
            "/xr/marker/report"
        );
    }

    #[test]
    fn parses_mi_training_request_with_defaults() {
        let payload = serde_json::json!({
            "trainingName": "mi-calibration",
            "remark": "left-right-foot"
        });

        let parsed = parse_mi_training_request(&payload, "mi-training-start-1").unwrap();
        assert_eq!(parsed.session_id, "mi-training-start-1");
        assert_eq!(parsed.training_name.as_deref(), Some("mi-calibration"));
        assert_eq!(parsed.remark.as_deref(), Some("left-right-foot"));
    }

    #[test]
    fn parses_prediction_actual_target() {
        let payload = serde_json::json!({
            "actualTarget": "left"
        });

        assert_eq!(parse_actual_target(&payload), "left");
    }

    #[test]
    fn parses_prediction_actual_target_numbers() {
        let payload_i = serde_json::json!({
            "actualTarget": 12
        });
        assert_eq!(parse_actual_target(&payload_i), "12");

        let payload_f = serde_json::json!({
            "actualTarget": 12.0
        });
        assert_eq!(parse_actual_target(&payload_f), "12");

        let payload_f_decimal = serde_json::json!({
            "actualTarget": 12.5
        });
        assert_eq!(parse_actual_target(&payload_f_decimal), "12.5");
    }

    #[test]
    fn test_ssvep_targets_match() {
        assert!(ssvep_targets_match("12.0", "12"));
        assert!(ssvep_targets_match("12", "12.0"));
        assert!(ssvep_targets_match("8.5", "8.5"));
        assert!(!ssvep_targets_match("12", "15"));
        assert!(ssvep_targets_match("left", "left"));
        assert!(!ssvep_targets_match("left", "right"));
    }

    #[test]
    fn defaults_missing_prediction_actual_target_to_empty() {
        let payload = serde_json::json!({});

        assert_eq!(parse_actual_target(&payload), "");
    }

    #[test]
    fn builds_minimal_mi_training_stop_payload() {
        let result = build_mi_training_result_payload(
            "mi-1",
            serde_json::json!({
                "paradigm": "mi",
                "trainingName": "left-right-foot",
                "filePath": "/tmp/a.bdf",
                "fileName": "a.bdf",
                "fileSizeBytes": 12,
                "startedAt": 100,
                "endedAt": 130,
                "durationMs": 30
            }),
            Some(serde_json::json!({
                "file": {
                    "url": "https://mindsoul.cn/a.bdf"
                }
            })),
            Some(serde_json::json!({
                "file": {
                    "url": "https://mindsoul.cn/a.zip"
                }
            })),
            Some(serde_json::json!({
                "id": 10
            })),
            Some(serde_json::json!({
                "id": 11
            })),
        );

        assert_eq!(result["sessionId"], "mi-1");
        assert_eq!(result["trainingName"], "left-right-foot");
        assert_eq!(result["startedAt"], 100);
        assert_eq!(result["endedAt"], 130);
        assert_eq!(result["durationMs"], 30);
        assert_eq!(result["filePath"], "/tmp/a.bdf");
        assert_eq!(result["fileSizeBytes"], 12);
        assert_eq!(result["url"], "https://mindsoul.cn/a.bdf");
        assert_eq!(result["bdfUrl"], "https://mindsoul.cn/a.bdf");
        assert_eq!(result["modelUrl"], "https://mindsoul.cn/a.zip");
        assert_eq!(result["trainingRecord"]["id"], 10);
        assert_eq!(result["modelRecord"]["id"], 11);
    }

    #[test]
    fn builds_mi_training_stop_payload_model_url_from_model_record_when_upload_missing() {
        let result = build_mi_training_result_payload(
            "mi-1",
            serde_json::json!({
                "trainingName": "left-right-foot",
                "filePath": "/tmp/a.bdf",
            }),
            Some(serde_json::json!({
                "file": {
                    "url": "https://mindsoul.cn/a.bdf"
                }
            })),
            None,
            None,
            Some(serde_json::json!({
                "id": 11,
                "modelUrl": "https://mindsoul.cn/a.zip"
            })),
        );

        assert_eq!(result["bdfUrl"], "https://mindsoul.cn/a.bdf");
        assert_eq!(result["modelUrl"], "https://mindsoul.cn/a.zip");
        assert_eq!(result["modelRecord"]["id"], 11);
    }

    #[test]
    fn builds_minimal_mi_training_start_payload() {
        let source = serde_json::json!({
            "recording": true,
            "recordingId": "rec-training-mi-1",
            "filePath": "/tmp/a.bdf",
            "startedAt": 100,
            "sessionId": "mi-1",
            "paradigm": "mi",
            "trainingName": "left-right-foot"
        });

        let result = super::build_mi_training_start_payload("mi-1", source).unwrap();

        assert_eq!(result["sessionId"], "mi-1");
        assert_eq!(result["startedAt"], 100);
        assert!(result.get("recording").is_none());
        assert!(result.get("trainingName").is_none());
        assert!(result.get("filePath").is_none());
    }

    #[test]
    fn builds_eeg_to_text_start_payload() {
        let source = serde_json::json!({
            "startedAt": 100,
            "sessionId": "eeg-1",
            "trainingName": "eeg-to-text"
        });

        let result = build_eeg_to_text_start_payload("eeg-1", source).unwrap();

        assert_eq!(result["sessionId"], "eeg-1");
        assert_eq!(result["startedAt"], 100);
        assert!(result.get("trainingName").is_none());
    }

    #[test]
    fn builds_eeg_to_text_stop_payload() {
        let artifact = serde_json::json!({
            "trainingName": "eeg-to-text",
            "startedAt": 100,
            "endedAt": 160,
            "durationMs": 60,
            "filePath": "/tmp/a.bdf",
            "fileSizeBytes": 12
        });
        let bdf_upload = serde_json::json!({
            "file": { "url": "https://mindsoul.cn/a.bdf" }
        });
        let marker_upload = serde_json::json!({
            "file": { "url": "https://mindsoul.cn/a.jsonl" }
        });
        let predict = serde_json::json!({
            "ok": true,
            "message": "ok",
            "run_id": "run-1"
        });

        let result =
            build_eeg_to_text_stop_payload("eeg-1", artifact, bdf_upload, marker_upload, predict);

        assert_eq!(result["sessionId"], "eeg-1");
        assert_eq!(result["filePath"], "/tmp/a.bdf");
        assert_eq!(result["bdfUrl"], "https://mindsoul.cn/a.bdf");
        assert_eq!(result["markerJsonlUrl"], "https://mindsoul.cn/a.jsonl");
        assert_eq!(result["result"]["run_id"], "run-1");
    }

    #[test]
    fn eeg_to_text_stage_error_adds_context() {
        assert_eq!(
            super::eeg_to_text_stage_error("上传Marker文件", "文件不能为空"),
            "EEG-to-text 上传Marker文件失败: 文件不能为空"
        );
    }

    #[test]
    fn eeg_to_image_stage_error_adds_context() {
        assert_eq!(
            super::eeg_to_image_stage_error("调用图像任务接口", "服务不可用"),
            "EEG-to-image 调用图像任务接口失败: 服务不可用"
        );
    }

    #[test]
    fn builds_eeg_to_image_start_payload() {
        let source = serde_json::json!({
            "startedAt": 100,
            "sessionId": "img-1",
            "trainingName": "eeg-to-image"
        });

        let result = build_eeg_to_image_start_payload("img-1", source).unwrap();

        assert_eq!(result["sessionId"], "img-1");
        assert_eq!(result["startedAt"], 100);
        assert!(result.get("trainingName").is_none());
    }

    #[test]
    fn builds_eeg_to_image_stop_payload() {
        let artifact = serde_json::json!({
            "trainingName": "eeg-to-image",
            "startedAt": 100,
            "endedAt": 160,
            "durationMs": 60,
            "filePath": "/tmp/a.bdf",
            "fileSizeBytes": 12
        });
        let bdf_upload = serde_json::json!({
            "file": { "url": "https://mindsoul.cn/a.bdf" }
        });
        let predict = serde_json::json!({
            "ok": true,
            "taskId": "task-1",
            "status": "queued"
        });

        let result = build_eeg_to_image_stop_payload("img-1", artifact, bdf_upload, predict);

        assert_eq!(result["sessionId"], "img-1");
        assert_eq!(result["filePath"], "/tmp/a.bdf");
        assert_eq!(result["bdfUrl"], "https://mindsoul.cn/a.bdf");
        assert_eq!(result["result"]["taskId"], "task-1");
        assert!(result.get("markerJsonlUrl").is_none());
    }

    #[test]
    fn marker_file_has_entries_returns_false_for_empty_file() {
        let path = std::env::temp_dir().join(format!(
            "marker-empty-{}.jsonl",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::write(&path, "\n  \n").unwrap();
        let result = marker_file_has_entries(&path).unwrap();
        let _ = fs::remove_file(&path);
        assert!(!result);
    }

    #[test]
    fn marker_file_has_entries_returns_true_for_non_empty_line() {
        let path = std::env::temp_dir().join(format!(
            "marker-non-empty-{}.jsonl",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::write(&path, "{\"kind\":\"start\"}\n").unwrap();
        let result = marker_file_has_entries(&path).unwrap();
        let _ = fs::remove_file(&path);
        assert!(result);
    }

    #[tokio::test]
    async fn test_ssvep_classify_simulation_simulate_delay() {
        let app = tauri::test::mock_app();
        let app_handle = app.handle();

        // Setup AppConfigState with enabled strategy, accuracy = 1.0, simulate_delay = true
        let config_state = super::AppConfigState::default();
        config_state
            .update_ssvep_strategy(crate::backend::types::SimulationStrategy {
                enabled: true,
                simulate_delay: true,
                accuracy: 1.0,
                delay_min: 0.01,
                delay_max: 0.02,
            })
            .await;
        app_handle.manage(config_state);

        // Manage PythonSidecarState
        app_handle.manage(super::PythonSidecarState::default());

        let message = WireMessage {
            id: "msg-test-ssvep".to_string(),
            reply_to: None,
            source: "xr".to_string(),
            target: "core".to_string(),
            kind: "request".to_string(),
            path: "/xr/ssvep/classify".to_string(),
            ts: 1000,
            payload: serde_json::json!({
                "actualTarget": "12",
                "freqs": [8.5, 10.0, 12.0, 15.0],
                "windowTime": 1.0,
            }),
        };

        let result = super::handle_protocol_ssvep_classify(app_handle.clone(), &message)
            .await
            .unwrap();

        // Since accuracy is 1.0, predictedTarget must be equal to actualTarget ("12")
        assert_eq!(result["actualTarget"], "12");
        assert_eq!(result["predictedTarget"], "12");
        // Result is index + 1 in freqs ("12" is index 2, so result = 3)
        assert_eq!(result["result"], 3);
    }

    #[tokio::test]
    async fn test_ssvep_classify_simulation_accuracy_zero() {
        let app = tauri::test::mock_app();
        let app_handle = app.handle();

        // Setup AppConfigState with enabled strategy, accuracy = 0.0, simulate_delay = true
        let config_state = super::AppConfigState::default();
        config_state
            .update_ssvep_strategy(crate::backend::types::SimulationStrategy {
                enabled: true,
                simulate_delay: true,
                accuracy: 0.0,
                delay_min: 0.001,
                delay_max: 0.002,
            })
            .await;
        app_handle.manage(config_state);

        // Manage PythonSidecarState
        app_handle.manage(super::PythonSidecarState::default());

        let message = WireMessage {
            id: "msg-test-ssvep".to_string(),
            reply_to: None,
            source: "xr".to_string(),
            target: "core".to_string(),
            kind: "request".to_string(),
            path: "/xr/ssvep/classify".to_string(),
            ts: 1000,
            payload: serde_json::json!({
                "actualTarget": "12",
                "freqs": [8.5, 10.0, 12.0, 15.0],
                "windowTime": 1.0,
            }),
        };

        let result = super::handle_protocol_ssvep_classify(app_handle.clone(), &message)
            .await
            .unwrap();

        // Since accuracy is 0.0, predictedTarget must NOT be equal to actualTarget ("12")
        assert_eq!(result["actualTarget"], "12");
        assert_ne!(result["predictedTarget"], "12");
        
        // Let's check candidate mapping is consistent
        let predicted = result["predictedTarget"].as_str().unwrap();
        let result_val = result["result"].as_i64().unwrap();
        
        let freqs = vec!["8.5".to_string(), "10".to_string(), "12".to_string(), "15".to_string()];
        let expected_result = if predicted == "0" {
            0
        } else {
            (freqs.iter().position(|f| f == predicted).unwrap() + 1) as i64
        };
        assert_eq!(result_val, expected_result);
    }

    #[tokio::test]
    async fn test_mi_classify_simulation_simulate_delay() {
        let app = tauri::test::mock_app();
        let app_handle = app.handle();

        // Setup AppConfigState with enabled strategy, accuracy = 1.0, simulate_delay = true
        let config_state = super::AppConfigState::default();
        config_state
            .update_mi_strategy(crate::backend::types::SimulationStrategy {
                enabled: true,
                simulate_delay: true,
                accuracy: 1.0,
                delay_min: 0.01,
                delay_max: 0.02,
            })
            .await;
        app_handle.manage(config_state);

        // Manage PythonSidecarState
        app_handle.manage(super::PythonSidecarState::default());

        // Manage XRContextState
        let xr_context_state = super::XRContextState {
            inner: tokio::sync::Mutex::new(super::XRContext {
                user_id: Some(42),
                connected_at: Some(1000),
            }),
        };
        app_handle.manage(xr_context_state);

        // Manage MiPrepareState
        let prepare_state = super::MiPrepareState {
            inner: tokio::sync::Mutex::new(std::collections::HashMap::new()),
        };
        prepare_state
            .set(super::MiPrepareSnapshot {
                session_id: "session-test-mi".to_string(),
                status: "ready".to_string(),
                message: "Ready".to_string(),
                ready: true,
                user_id: 42,
                local_model_dir: None,
                model_record: None,
                training_record: None,
                error_code: None,
                error_message: None,
                updated_at: 1000,
            })
            .await;
        app_handle.manage(prepare_state);

        let message = WireMessage {
            id: "msg-test-mi".to_string(),
            reply_to: None,
            source: "xr".to_string(),
            target: "core".to_string(),
            kind: "request".to_string(),
            path: "/xr/mi/classify".to_string(),
            ts: 1000,
            payload: serde_json::json!({
                "actualTarget": "left",
                "windowTime": 1.0,
                "sessionId": "session-test-mi",
            }),
        };

        let result = super::handle_xr_mi_classify(app_handle.clone(), &message)
            .await
            .unwrap();

        // Since accuracy is 1.0, predictedTarget must be equal to actualTarget ("left")
        assert_eq!(result["actualTarget"], "left");
        assert_eq!(result["predictedTarget"], "left");
        assert_eq!(result["result"], 1);
    }

    #[tokio::test]
    async fn test_mi_classify_simulation_accuracy_zero() {
        let app = tauri::test::mock_app();
        let app_handle = app.handle();

        // Setup AppConfigState with enabled strategy, accuracy = 0.0, simulate_delay = true
        let config_state = super::AppConfigState::default();
        config_state
            .update_mi_strategy(crate::backend::types::SimulationStrategy {
                enabled: true,
                simulate_delay: true,
                accuracy: 0.0,
                delay_min: 0.001,
                delay_max: 0.002,
            })
            .await;
        app_handle.manage(config_state);

        // Manage PythonSidecarState
        app_handle.manage(super::PythonSidecarState::default());

        // Manage XRContextState
        let xr_context_state = super::XRContextState {
            inner: tokio::sync::Mutex::new(super::XRContext {
                user_id: Some(42),
                connected_at: Some(1000),
            }),
        };
        app_handle.manage(xr_context_state);

        // Manage MiPrepareState
        let prepare_state = super::MiPrepareState {
            inner: tokio::sync::Mutex::new(std::collections::HashMap::new()),
        };
        prepare_state
            .set(super::MiPrepareSnapshot {
                session_id: "session-test-mi".to_string(),
                status: "ready".to_string(),
                message: "Ready".to_string(),
                ready: true,
                user_id: 42,
                local_model_dir: None,
                model_record: None,
                training_record: None,
                error_code: None,
                error_message: None,
                updated_at: 1000,
            })
            .await;
        app_handle.manage(prepare_state);

        let message = WireMessage {
            id: "msg-test-mi".to_string(),
            reply_to: None,
            source: "xr".to_string(),
            target: "core".to_string(),
            kind: "request".to_string(),
            path: "/xr/mi/classify".to_string(),
            ts: 1000,
            payload: serde_json::json!({
                "actualTarget": "left",
                "windowTime": 1.0,
                "sessionId": "session-test-mi",
            }),
        };

        let result = super::handle_xr_mi_classify(app_handle.clone(), &message)
            .await
            .unwrap();

        // Since accuracy is 0.0, predictedTarget must NOT be equal to actualTarget ("left")
        assert_eq!(result["actualTarget"], "left");
        assert_ne!(result["predictedTarget"], "left");

        // The predicted target should be "right" or "foot"
        let predicted = result["predictedTarget"].as_str().unwrap();
        assert!(predicted == "right" || predicted == "foot");

        let result_val = result["result"].as_i64().unwrap();
        let expected_val = if predicted == "right" { 2 } else { 3 };
        assert_eq!(result_val, expected_val);
    }
}
