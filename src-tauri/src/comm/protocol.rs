use anyhow::{anyhow, bail, Result};
use serde::{Deserialize, Serialize};

pub const KIND_REQUEST: &str = "request";
pub const KIND_RESPONSE: &str = "response";
pub const KIND_ERROR: &str = "error";
pub const KIND_ANNOUNCE: &str = "announce";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WireMessage {
    pub id: String,
    pub reply_to: Option<String>,
    pub source: String,
    pub target: String,
    pub kind: String,
    pub path: String,
    pub ts: u64,
    pub payload: serde_json::Value,
}

impl WireMessage {
    pub fn request(
        id: &str,
        source: &str,
        target: &str,
        path: &str,
        ts: u64,
        payload: serde_json::Value,
    ) -> Self {
        Self {
            id: id.to_string(),
            reply_to: None,
            source: source.to_string(),
            target: target.to_string(),
            kind: KIND_REQUEST.to_string(),
            path: path.to_string(),
            ts,
            payload,
        }
    }

    pub fn response(
        id: &str,
        reply_to: &str,
        source: &str,
        target: &str,
        path: &str,
        ts: u64,
        payload: serde_json::Value,
    ) -> Self {
        Self {
            id: id.to_string(),
            reply_to: Some(reply_to.to_string()),
            source: source.to_string(),
            target: target.to_string(),
            kind: KIND_RESPONSE.to_string(),
            path: path.to_string(),
            ts,
            payload,
        }
    }

    pub fn error(
        id: &str,
        reply_to: &str,
        source: &str,
        target: &str,
        path: &str,
        ts: u64,
        code: &str,
        message: &str,
    ) -> Self {
        Self::response(
            id,
            reply_to,
            source,
            target,
            path,
            ts,
            serde_json::json!({
                "code": code,
                "message": message,
            }),
        )
        .with_kind(KIND_ERROR)
    }

    #[allow(dead_code)]
    pub fn announce(
        id: &str,
        source: &str,
        target: &str,
        path: &str,
        ts: u64,
        payload: serde_json::Value,
    ) -> Self {
        Self {
            id: id.to_string(),
            reply_to: None,
            source: source.to_string(),
            target: target.to_string(),
            kind: KIND_ANNOUNCE.to_string(),
            path: path.to_string(),
            ts,
            payload,
        }
    }

    fn with_kind(mut self, kind: &str) -> Self {
        self.kind = kind.to_string();
        self
    }
}

pub fn encode_frame(message: &WireMessage) -> Result<Vec<u8>> {
    let json = serde_json::to_vec(message)?;
    let len = u32::try_from(json.len()).map_err(|_| anyhow!("frame too large"))?;
    let mut frame = Vec::with_capacity(4 + json.len());
    frame.extend_from_slice(&len.to_be_bytes());
    frame.extend_from_slice(&json);
    Ok(frame)
}

pub fn decode_frame(bytes: &[u8]) -> Result<WireMessage> {
    if bytes.len() < 4 {
        bail!("frame too short");
    }

    let len = u32::from_be_bytes(bytes[..4].try_into()?) as usize;
    let payload = &bytes[4..];

    if payload.len() != len {
        bail!("frame length mismatch");
    }

    Ok(serde_json::from_slice(payload)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encode_then_decode_roundtrip() {
        let msg = WireMessage::request(
            "msg-1",
            "core",
            "xr",
            "/xr/session/connect",
            123,
            serde_json::json!({
                "sessionId": "sess-1",
                "sessionToken": "token-1",
                "doctorId": 42,
            }),
        );
        let bytes = encode_frame(&msg).unwrap();
        let decoded = decode_frame(&bytes).unwrap();
        assert_eq!(decoded.kind, "request");
        assert_eq!(decoded.path, "/xr/session/connect");
        assert_eq!(decoded.source, "core");
    }

    #[test]
    fn encodes_success_response_with_reply_to() {
        let msg = WireMessage::response(
            "msg-2",
            "msg-1",
            "xr",
            "core",
            "/xr/session/connect",
            1_771_000_002_001,
            serde_json::json!({}),
        );
        assert_eq!(msg.kind, "response");
        assert_eq!(msg.reply_to.as_deref(), Some("msg-1"));
        assert_eq!(msg.path, "/xr/session/connect");
    }

    #[test]
    fn encodes_error_payload_with_code_and_message() {
        let msg = WireMessage::error(
            "msg-3",
            "msg-1",
            "xr",
            "core",
            "/xr/session/connect",
            1_771_000_002_009,
            "INVALID_SESSION_TOKEN",
            "invalid session token",
        );
        assert_eq!(msg.kind, "error");
        assert_eq!(msg.payload["code"], "INVALID_SESSION_TOKEN");
        assert_eq!(msg.payload["message"], "invalid session token");
    }
}
