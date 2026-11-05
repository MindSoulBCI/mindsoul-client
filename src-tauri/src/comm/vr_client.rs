use std::time::Duration;

use anyhow::{anyhow, bail, Result};
use serde_json::{json, Value};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    time::timeout,
};

use crate::{
    backend::{client::BackendClient, types::SessionTokenRequest},
    comm::{
        protocol::{decode_frame, encode_frame, WireMessage, KIND_ERROR, KIND_RESPONSE},
        types::DiscoveredDevice,
    },
};

const CONNECT_TIMEOUT: Duration = Duration::from_secs(2);
const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(2);
const ACK_TIMEOUT: Duration = Duration::from_secs(3);
const POLL_TIMEOUT: Duration = Duration::from_millis(20);

pub struct ConnectedVrSession {
    pub device: DiscoveredDevice,
    pub session_id: String,
    pub xr_user_id: Option<u64>,
    pub next_seq: u64,
    pub time_offset_ms: i64,
    pub stream: TcpStream,
}

pub struct CommandAck {
    pub command_id: String,
    pub result: String,
}

pub async fn connect_and_handshake(
    device: &DiscoveredDevice,
    doctor_id: u64,
    backend_device_user_id: u64,
    backend: &BackendClient,
) -> Result<ConnectedVrSession> {
    let token = backend
        .create_session_token(&SessionTokenRequest {
            device_id: backend_device_user_id,
        })
        .await?;

    let mut stream = timeout(
        CONNECT_TIMEOUT,
        TcpStream::connect((device.ip.as_str(), device.control_port)),
    )
    .await
    .map_err(|_| anyhow!("tcp connect timeout"))??;

    let hello = WireMessage::request(
        "msg-1",
        "core",
        "xr",
        "/xr/session/connect",
        now_ts(),
        json!({
            "sessionId": token.session_id.clone(),
            "sessionToken": token.session_token,
            "doctorId": doctor_id,
        }),
    );
    stream.write_all(&encode_frame(&hello)?).await?;

    let ack = read_wire_message(&mut stream).await?;
    if ack.path != "/xr/session/connect" {
        bail!("unexpected handshake response");
    }
    if ack.kind == KIND_ERROR {
        let error_code = ack.payload["code"].as_str().unwrap_or("XR_CONNECT_ERROR");
        bail!("handshake rejected: {}", error_code);
    }
    if ack.kind != KIND_RESPONSE {
        bail!("unexpected handshake response kind");
    }

    let xr_user_id = ack.payload.get("userId").and_then(Value::as_u64);
    tracing::info!(
        session_id = %token.session_id,
        device_id = %device.device_id,
        xr_user_id = ?xr_user_id,
        handshake_payload = %ack.payload,
        "XR握手返回用户上下文"
    );

    backend
        .activate_session(&token.session_id, backend_device_user_id)
        .await?;

    let time_offset_ms = calculate_time_offset_ms(ack.ts, now_ts());
    tracing::info!(
        session_id = %token.session_id,
        device_id = %device.device_id,
        xr_ts = ack.ts,
        offset_ms = time_offset_ms,
        "时间对齐"
    );

    Ok(ConnectedVrSession {
        device: device.clone(),
        session_id: token.session_id,
        xr_user_id,
        next_seq: 2,
        time_offset_ms,
        stream,
    })
}

pub async fn send_command(
    session: &mut ConnectedVrSession,
    action: &str,
    params: serde_json::Value,
) -> Result<CommandAck> {
    let command_id = format!("cmd-{}", session.next_seq);
    let message = WireMessage::request(&command_id, "core", "xr", action, now_ts(), params);
    session.next_seq += 1;
    session.stream.write_all(&encode_frame(&message)?).await?;

    let ack = read_wire_message_with_timeout(&mut session.stream, ACK_TIMEOUT).await?;
    if ack.reply_to.as_deref() != Some(command_id.as_str()) {
        bail!("unexpected command response");
    }
    if ack.kind == KIND_ERROR {
        let error_code = ack.payload["code"].as_str().unwrap_or("XR_COMMAND_ERROR");
        bail!(error_code.to_string());
    }
    if ack.kind != KIND_RESPONSE {
        bail!("unexpected command response kind");
    }

    Ok(CommandAck {
        command_id,
        result: "OK".to_string(),
    })
}

pub async fn send_message(session: &mut ConnectedVrSession, message: &WireMessage) -> Result<()> {
    session.stream.write_all(&encode_frame(message)?).await?;
    Ok(())
}

pub async fn poll_incoming_messages(
    session: &mut ConnectedVrSession,
    max_messages: usize,
) -> Result<Vec<WireMessage>> {
    let mut messages = Vec::new();

    for _ in 0..max_messages {
        let mut len_buf = [0_u8; 4];
        let len_read = timeout(POLL_TIMEOUT, session.stream.read_exact(&mut len_buf)).await;
        match len_read {
            Ok(Ok(_)) => {}
            Ok(Err(error)) => return Err(error.into()),
            Err(_) => break,
        }

        let len = u32::from_be_bytes(len_buf) as usize;
        let mut payload = vec![0_u8; len];
        timeout(POLL_TIMEOUT, session.stream.read_exact(&mut payload))
            .await
            .map_err(|_| anyhow!("read payload timeout"))??;

        let mut frame = len_buf.to_vec();
        frame.extend_from_slice(&payload);
        let decoded = decode_frame(&frame)?;
        messages.push(apply_time_offset(decoded, session.time_offset_ms));
    }

    Ok(messages)
}

fn calculate_time_offset_ms(remote_ts: u64, local_received_ts: u64) -> i64 {
    (local_received_ts as i128 - remote_ts as i128).clamp(i64::MIN as i128, i64::MAX as i128) as i64
}

fn apply_time_offset(mut message: WireMessage, offset_ms: i64) -> WireMessage {
    message.ts = offset_timestamp(message.ts, offset_ms);
    adjust_payload_time_fields(&mut message.payload, offset_ms, None);
    message
}

fn adjust_payload_time_fields(value: &mut Value, offset_ms: i64, field_name: Option<&str>) {
    match value {
        Value::Object(map) => {
            for (key, child) in map.iter_mut() {
                adjust_payload_time_fields(child, offset_ms, Some(key));
            }
        }
        Value::Array(items) => {
            for item in items {
                adjust_payload_time_fields(item, offset_ms, None);
            }
        }
        Value::Number(number) => {
            let should_adjust = field_name
                .map(|name| name == "ts" || name.ends_with("At") || name.ends_with("_at"))
                .unwrap_or(false);
            if should_adjust {
                if let Some(raw) = number.as_u64() {
                    *value = Value::from(offset_timestamp(raw, offset_ms));
                }
            }
        }
        _ => {}
    }
}

fn offset_timestamp(value: u64, offset_ms: i64) -> u64 {
    if offset_ms >= 0 {
        value.saturating_add(offset_ms as u64)
    } else {
        value.saturating_sub(offset_ms.unsigned_abs())
    }
}

async fn read_wire_message(stream: &mut TcpStream) -> Result<WireMessage> {
    read_wire_message_with_timeout(stream, HANDSHAKE_TIMEOUT).await
}

async fn read_wire_message_with_timeout(
    stream: &mut TcpStream,
    wait_for: Duration,
) -> Result<WireMessage> {
    let mut len_buf = [0_u8; 4];
    timeout(wait_for, stream.read_exact(&mut len_buf))
        .await
        .map_err(|_| anyhow!("read frame timeout"))??;
    let len = u32::from_be_bytes(len_buf) as usize;
    let mut payload = vec![0_u8; len];
    timeout(wait_for, stream.read_exact(&mut payload))
        .await
        .map_err(|_| anyhow!("read payload timeout"))??;

    let mut frame = len_buf.to_vec();
    frame.extend_from_slice(&payload);
    decode_frame(&frame)
}

fn now_ts() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

#[cfg(test)]
mod tests {
    use super::{apply_time_offset, calculate_time_offset_ms};
    use crate::comm::protocol::WireMessage;

    #[test]
    fn computes_local_alignment_offset_from_handshake_response() {
        assert_eq!(calculate_time_offset_ms(1_000, 1_120), 120);
        assert_eq!(calculate_time_offset_ms(1_200, 1_120), -80);
    }

    #[test]
    fn applies_offset_to_message_ts_and_time_like_payload_fields() {
        let message = WireMessage::request(
            "msg-1",
            "xr",
            "core",
            "/xr/marker/report",
            1_000,
            serde_json::json!({
                "markerId": "m-1",
                "markerAt": 900,
                "nested": {
                    "eventAt": 910
                }
            }),
        );

        let adjusted = apply_time_offset(message, 120);
        assert_eq!(adjusted.ts, 1_120);
        assert_eq!(adjusted.payload["markerAt"], 1_020);
        assert_eq!(adjusted.payload["nested"]["eventAt"], 1_030);
    }
}
