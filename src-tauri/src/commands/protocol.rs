use serde_json::json;
use tauri::{AppHandle, Runtime, State};

use crate::{
    comm::protocol::WireMessage,
    commands::session::{handle_core_protocol_request, send_vr_request, SessionState},
    python_sidecar::{protocol_request_to_python, PythonSidecarState},
};

#[tauri::command]
pub async fn protocol_request<R: Runtime>(
    app: AppHandle<R>,
    session_state: State<'_, SessionState>,
    python_state: State<'_, PythonSidecarState>,
    message: WireMessage,
) -> Result<WireMessage, String> {
    validate_web_request(&message)?;
    log_core_message("recv", &message);

    match (message.target.as_str(), message.path.as_str()) {
        ("core", "/sys/ping") => {
            let response = WireMessage::response(
                &response_id(&message.id),
                &message.id,
                "core",
                "web",
                &message.path,
                now_ts(),
                json!({"pong": true}),
            );
            log_core_message("send", &response);
            Ok(response)
        }
        ("core", _) => {
            if let Some(result) = handle_core_protocol_request(app.clone(), &message).await {
                let response = match result {
                    Ok(payload) => WireMessage::response(
                        &response_id(&message.id),
                        &message.id,
                        "core",
                        "web",
                        &message.path,
                        now_ts(),
                        payload,
                    ),
                    Err(error) => WireMessage::error(
                        &response_id(&message.id),
                        &message.id,
                        "core",
                        "web",
                        &message.path,
                        now_ts(),
                        "CORE_REQUEST_FAILED",
                        &error,
                    ),
                };
                log_core_message("send", &response);
                Ok(response)
            } else {
                let response = WireMessage::error(
                    &response_id(&message.id),
                    &message.id,
                    "core",
                    "web",
                    &message.path,
                    now_ts(),
                    "UNSUPPORTED_CORE_PATH",
                    "unsupported core protocol path",
                );
                log_core_message("send", &response);
                Ok(response)
            }
        }
        ("py", _) => {
            tracing::info!(
                id = %message.id,
                path = %message.path,
                payload = %summarize_payload(&message.payload),
                "路由到 Py"
            );
            let response = protocol_request_to_python(app, python_state, &message).await?;
            log_core_message("send", &response);
            Ok(response)
        }
        ("xr", "/xr/marker/report") => {
            let response = protocol_request_to_python(app, python_state, &message).await?;
            Ok(response)
        }
        ("xr", _) => {
            match send_vr_request(session_state, message.path.clone(), message.payload.clone())
                .await
            {
                Ok(snapshot) => {
                    let response = WireMessage::response(
                        &response_id(&message.id),
                        &message.id,
                        "core",
                        "web",
                        &message.path,
                        now_ts(),
                        serde_json::to_value(snapshot).map_err(|error| error.to_string())?,
                    );
                    log_core_message("send", &response);
                    Ok(response)
                }
                Err(error) => {
                    let response = WireMessage::error(
                        &response_id(&message.id),
                        &message.id,
                        "core",
                        "web",
                        &message.path,
                        now_ts(),
                        "XR_REQUEST_FAILED",
                        &error,
                    );
                    log_core_message("send", &response);
                    Ok(response)
                }
            }
        }
        _ => {
            let response = WireMessage::error(
                &response_id(&message.id),
                &message.id,
                "core",
                "web",
                &message.path,
                now_ts(),
                "UNSUPPORTED_TARGET",
                "unsupported protocol target",
            );
            log_core_message("send", &response);
            Ok(response)
        }
    }
}

fn log_core_message(direction: &str, message: &WireMessage) {
    tracing::info!(
        direction,
        id = %message.id,
        reply_to = message.reply_to.as_deref().unwrap_or("-"),
        source = %message.source,
        target = %message.target,
        kind = %message.kind,
        path = %message.path,
        payload = %summarize_payload(&message.payload),
        "Core 消息"
    );
}

fn summarize_payload(payload: &serde_json::Value) -> String {
    const MAX_LEN: usize = 240;
    let text = payload.to_string();
    if text.len() <= MAX_LEN {
        text
    } else {
        let truncate_at = text
            .char_indices()
            .take(MAX_LEN)
            .last()
            .map(|(i, c)| i + c.len_utf8())
            .unwrap_or(0);
        format!("{}...", &text[..truncate_at])
    }
}

fn validate_web_request(message: &WireMessage) -> Result<(), String> {
    if message.kind != "request" {
        return Err("protocol_request only accepts request messages".to_string());
    }
    if message.source != "web" {
        return Err("protocol_request only accepts web source messages".to_string());
    }
    Ok(())
}

fn response_id(request_id: &str) -> String {
    format!("{request_id}:response")
}

fn now_ts() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
