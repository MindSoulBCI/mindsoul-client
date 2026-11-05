#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
#![allow(dead_code)]
#![allow(unused_variables)]
#![allow(unused_imports)]

mod backend;
mod bdf_recorder;
mod comm;
mod logging;
mod python_sidecar;
mod commands {
    pub mod auth;
    pub mod discovery;
    pub mod protocol;
    pub mod session;
    pub mod webview;
    pub mod eeg_export;
}

use backend::api::{AppConfigState, BackendSessionState, BackendApi};
use commands::auth::{
    email_register, ensure_auth_token, get_current_user, login_doctor, refresh_token,
    send_email_code, username_register, validate_token,
};
use commands::discovery::{scan_devices, DiscoveryState};
use commands::protocol::protocol_request;
use commands::session::{
    connect_device, disconnect_device, ensure_mi_model, get_recording_status, poll_vr_messages,
    retrain_mi_model, send_vr_command, start_eeg_to_image_recording, start_eeg_to_text_recording,
    start_recording, start_training_recording, stop_eeg_to_image_recording,
    stop_eeg_to_text_recording, stop_recording, stop_training_recording, upload_log_files,
    upload_recording_file, MiPrepareState, SessionState, XRContextState,
};
use commands::webview::{
    logout_from_mindsoul, open_bci_web_window, open_mindsoul_in_main_window, open_mindsoul_window,
};
use logging::{init_logger, log_dir, LoggerConfig};
use python_sidecar::{
    run_python_sidecar_once, start_python_sidecar_stream, stop_python_sidecar_stream,
    PythonSidecarState,
};
use serde_json::Value;
use tauri::{menu, AppHandle, Emitter, Manager, RunEvent, Runtime, WindowEvent};
use tracing::{info, warn, debug};

fn format_timestamp(timestamp: u64) -> String {
    let secs = timestamp / 1000;
    let millis = timestamp % 1000;
    let hours = (secs / 3600) % 24;
    let minutes = (secs / 60) % 60;
    let seconds = secs % 60;
    format!("{:02}:{:02}:{:02}.{:03}", hours, minutes, seconds, millis)
}

fn format_duration(ms: u64) -> String {
    if ms >= 1000 {
        format!("{:}.{:03}s", ms / 1000, ms % 1000)
    } else {
        format!("{}ms", ms)
    }
}

#[tauri::command]
async fn open_devtools<R: Runtime>(app: AppHandle<R>) -> Result<(), String> {
    if let Some(window) = app.get_webview_window("main") {
        window.open_devtools();
        Ok(())
    } else {
        Err("Window not found".to_string())
    }
}

#[tauri::command]
async fn log_render_time<R: Runtime>(app: AppHandle<R>, data: Value) -> Result<String, String> {
    // 记录主进程收到消息的时间
    let received_time = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as u64;

    let click_time = data["click_time"].as_u64().unwrap_or(0);
    let render_start = data["render_start"].as_u64().unwrap_or(0);
    let render_end = data["render_end"].as_u64().unwrap_or(0);
    let frequency = data["frequency"].as_u64().unwrap_or(10);

    let click_to_render = render_start.saturating_sub(click_time);
    let render_latency = render_end.saturating_sub(render_start);
    let transfer_latency = received_time.saturating_sub(render_end);
    let total_latency = received_time.saturating_sub(click_time);

    println!("\n╔══════════════════════════════════════════════════════════════════╗");
    println!(
        "║     🎬 SSVEP 渲染时间线 [{}] - {}Hz                          ║",
        format_timestamp(received_time),
        frequency
    );
    println!("╠══════════════════════════════════════════════════════════════════╣");
    println!("║  阶段          │ 时间                      │ 相对上一步          ║");
    println!("╠════════════════╪═══════════════════════════╪═════════════════════╣");
    println!(
        "║  1.点击触发    │ {}            │ 基准点               ║",
        format_timestamp(click_time)
    );
    println!(
        "║  2.开始渲染    │ {}            │ +{:18}  ║",
        format_timestamp(render_start),
        format_duration(click_to_render)
    );
    println!(
        "║  3.渲染完成    │ {}            │ +{:18}  ║",
        format_timestamp(render_end),
        format_duration(render_latency)
    );
    println!(
        "║  4.主进程接收  │ {}            │ +{:18}  ║",
        format_timestamp(received_time),
        format_duration(transfer_latency)
    );
    println!("╠════════════════╧═══════════════════════════╧═════════════════════╣");
    println!("║  📊 总延迟: {:53} ║", format_duration(total_latency));
    println!("║  ├─ 点击→渲染: {:48} ║", format_duration(click_to_render));
    println!("║  ├─ 渲染耗时:  {:48} ║", format_duration(render_latency));
    println!(
        "║  └─ 传输到主进程: {:44} ║",
        format_duration(transfer_latency)
    );
    println!("╚══════════════════════════════════════════════════════════════════╝\n");

    let response = format!(
        "SSVEP {}Hz: 渲染延迟={}",
        frequency,
        format_duration(render_latency)
    );

    app.emit("from-main", &response)
        .map_err(|e| e.to_string())?;

    Ok(response)
}

fn main() {
    // 初始化日志系统
    let logger_config = LoggerConfig::default();
    if let Err(e) = init_logger(logger_config) {
        eprintln!("日志初始化失败: {e}");
    }

    let log_path = log_dir();
    info!("MindSoul Core 启动");
    info!("日志目录: {}", log_path.display());

    info!("doctor_vr_runtime state=READY sessionId= deviceId= seq=0 errorCode=");
    let discovery_state = DiscoveryState::default();
    let app = tauri::Builder::default()
        .manage(discovery_state)
        .manage(SessionState::default())
        .manage(XRContextState::default())
        .manage(MiPrepareState::default())
        .manage(PythonSidecarState::default())
        .manage(AppConfigState::default())
        .manage(BackendSessionState::default())
        .setup(|app| {
            // Desktop actions live in the native menu; website pages stay untouched.
            let bci_item = menu::MenuItem::with_id(app, "open_bci", "Mindsoul", true, None::<&str>)?;
            let refresh_item = menu::MenuItem::with_id(app, "refresh_website", "刷新网页", true, None::<&str>)?;
            let devtools_item = menu::MenuItem::with_id(app, "open_devtools", "开发工具", true, None::<&str>)?;
            let menu_builder = menu::Menu::with_items(app, &[&bci_item, &refresh_item, &devtools_item])?;
            app.set_menu(menu_builder)?;

            let app_handle = app.handle().clone();
            app.on_menu_event(move |_app, event| {
                let window = app_handle.get_webview_window("mindsoul")
                    .filter(|window| window.is_visible().unwrap_or(false))
                    .or_else(|| app_handle.get_webview_window("main"));
                match event.id().as_ref() {
                    "open_bci" => {
                        let app = app_handle.clone();
                        tauri::async_runtime::spawn(async move {
                            let state = app.state::<BackendSessionState>();
                            let token = state.auth_token().await.unwrap_or_default();
                            let refresh = state.refresh_token().await.unwrap_or_default();
                            let query = url::form_urlencoded::Serializer::new(String::new())
                                .append_pair("authToken", &token)
                                .append_pair("authRefreshToken", &refresh)
                                .finish();
                            if let Err(error) = open_bci_web_window(app.clone(), Some(format!("bci-web/index.html?{}", query))).await {
                                tracing::error!("open_bci_web_failed error={error}");
                                let _ = app.emit("bci-open-error", error);
                            }
                        });
                    }
                    "refresh_website" => {
                        if let Some(window) = window { let _ = window.eval("window.location.reload();"); }
                    }
                    "open_devtools" => {
                        if let Some(window) = window { window.open_devtools(); }
                    }
                    _ => {}
                }
            });

            let discovery_state = app.state::<DiscoveryState>();
            if let Err(error) = discovery_state.start_listener() {
                if error.contains("Address already in use")
                    || error.contains("只允许使用一次")
                    || error.contains("10048")
                {
                    warn!("discovery_listener already_running error={error}");
                } else {
                    return Err(std::io::Error::other(error).into());
                }
            }

            let polling_app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                tokio::time::sleep(std::time::Duration::from_secs(5)).await;
                let mut interval = tokio::time::interval(std::time::Duration::from_secs(10));
                loop {
                    interval.tick().await;
                    let config_state = polling_app_handle.state::<AppConfigState>();
                    let session_state = polling_app_handle.state::<BackendSessionState>();
                    let client = BackendApi::authorized_client_from_values(
                        &config_state,
                        &session_state,
                        None,
                        None,
                    )
                    .await;

                    match client.fetch_simulation_strategy("bci_mi_simulation_strategy").await {
                        Ok(strategy) => {
                            config_state.update_mi_strategy(strategy).await;
                            info!("Successfully updated MI simulation strategy");
                        }
                        Err(e) => {
                            debug!("Failed to fetch MI simulation strategy: {}", e);
                        }
                    }

                    match client.fetch_simulation_strategy("bci_ssvep_simulation_strategy").await {
                        Ok(strategy) => {
                            config_state.update_ssvep_strategy(strategy).await;
                            info!("Successfully updated SSVEP simulation strategy");
                        }
                        Err(e) => {
                            debug!("Failed to fetch SSVEP simulation strategy: {}", e);
                        }
                    }
                }
            });

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::eeg_export::export_eeg_files,
            commands::eeg_export::export_recording_bundle,
            commands::eeg_export::open_eeg_export_folder,
            log_render_time,
            open_devtools,
            open_bci_web_window,
            open_mindsoul_window,
            open_mindsoul_in_main_window,
            logout_from_mindsoul,
            run_python_sidecar_once,
            start_python_sidecar_stream,
            stop_python_sidecar_stream,
            login_doctor,
            send_email_code,
            email_register,
            username_register,
            refresh_token,
            validate_token,
            ensure_auth_token,
            get_current_user,
            protocol_request,
            scan_devices,
            connect_device,
            disconnect_device,
            poll_vr_messages,
            send_vr_command,
            start_recording,
            stop_recording,
            start_training_recording,
            stop_training_recording,
            start_eeg_to_image_recording,
            start_eeg_to_text_recording,
            stop_eeg_to_image_recording,
            stop_eeg_to_text_recording,
            get_recording_status,
            upload_recording_file,
            upload_log_files,
            ensure_mi_model,
            retrain_mi_model,
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app, event| {
        match event {
            RunEvent::ExitRequested { .. } | RunEvent::Exit => {
                info!("MindSoul Core 关闭，清理资源...");
                let sidecar_state = app.state::<PythonSidecarState>();
                sidecar_state.shutdown();
                info!("MindSoul Core 已关闭");
            }
            RunEvent::WindowEvent {
                label,
                event: win_event,
                ..
            } => {
                if matches!(&win_event, WindowEvent::Resized(_) | WindowEvent::ScaleFactorChanged { .. }) {
                    let handle = app.clone();
                    let label = label.clone();
                    // Read the current size on execution, so older queued resize events
                    // cannot restore stale bounds after maximize/DPI/fullscreen changes.
                    tauri::async_runtime::spawn(async move {
                        if let Some(window) = handle.get_webview_window(&label) {
                            if let Ok(size) = window.inner_size() {
                                if size.width > 0 && size.height > 0 {
                                    let webview: &tauri::Webview = window.as_ref();
                                    if let Err(error) = webview.set_bounds(tauri::Rect {
                                        position: tauri::PhysicalPosition::new(0, 0).into(),
                                        size: size.into(),
                                    }) {
                                        tracing::warn!(%error, "WebView resize failed");
                                    }
                                }
                            }
                        }
                    });
                }
                // MindSoul 子窗口关闭后恢复主窗口，避免只剩隐藏的登录壳进程
                if label == "mindsoul" && matches!(win_event, WindowEvent::Destroyed) {
                    if let Some(main) = app.get_webview_window("main") {
                        let _ = main.show();
                        let _ = main.set_focus();
                    }
                }
                // 主窗口关闭时，清理子进程、关闭所有窗口
                if label == "main" && matches!(win_event, WindowEvent::CloseRequested { .. }) {
                    let sidecar_state = app.state::<PythonSidecarState>();
                    sidecar_state.shutdown();
                    if let Some(ms) = app.get_webview_window("mindsoul") {
                        let _ = ms.close();
                    }
                    if let Some(bci) = app.get_webview_window("bci-web") {
                        let _ = bci.close();
                    }
                }
            }
            _ => {}
        }
    });
}
