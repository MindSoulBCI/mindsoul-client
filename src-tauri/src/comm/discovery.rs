use std::collections::HashMap;
use std::net::UdpSocket;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use anyhow::{bail, Result};
use serde::Deserialize;

use crate::comm::{
    protocol::KIND_ANNOUNCE,
    types::{DiscoveredDevice, UdpLogEntry},
};

const ANNOUNCE_PATH: &str = "/xr/discovery/announce";
const LISTEN_PORT: u16 = 47_777;
const OFFLINE_THRESHOLD_MS: u64 = 5_000;
const MAX_LOG_ENTRIES: usize = 120;

#[derive(Debug, Default)]
pub struct DeviceStore {
    by_id: HashMap<String, DiscoveredDevice>,
}

impl DeviceStore {
    pub fn upsert(&mut self, device: DiscoveredDevice) {
        self.by_id.insert(device.device_id.clone(), device);
    }

    pub fn online_devices(&self, now_ts: u64) -> Vec<DiscoveredDevice> {
        self.by_id
            .values()
            .filter(|device| !is_device_offline(device.ts, now_ts))
            .cloned()
            .collect()
    }
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DeviceAnnounceEnvelope {
    source: String,
    target: String,
    kind: String,
    path: String,
    payload: DeviceAnnouncePayload,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DeviceAnnouncePayload {
    device_id: String,
    model: String,
    control_port: u16,
    status: String,
}

pub fn discovery_listen_port() -> u16 {
    LISTEN_PORT
}

pub fn parse_device_message(
    raw: &str,
    source_ip: &str,
    received_at: u64,
) -> Result<DiscoveredDevice> {
    let message: DeviceAnnounceEnvelope = serde_json::from_str(raw)?;
    if message.kind != KIND_ANNOUNCE {
        bail!("unsupported announce kind");
    }
    if message.path != ANNOUNCE_PATH {
        bail!("unsupported announce path");
    }
    if message.source != "xr" || message.target != "core" {
        bail!("unsupported announce route");
    }

    Ok(DiscoveredDevice {
        device_id: message.payload.device_id,
        model: message.payload.model,
        ip: source_ip.to_string(),
        control_port: message.payload.control_port,
        status: message.payload.status,
        ts: received_at,
    })
}

pub fn start_discovery_listener(
    store: Arc<Mutex<DeviceStore>>,
    logs: Arc<Mutex<Vec<UdpLogEntry>>>,
) -> Result<()> {
    let socket = UdpSocket::bind(("0.0.0.0", discovery_listen_port()))?;
    socket.set_read_timeout(Some(Duration::from_millis(250)))?;

    std::thread::spawn(move || {
        let mut buffer = [0_u8; 4096];
        loop {
            match socket.recv_from(&mut buffer) {
                Ok((size, addr)) => {
                    let received_at = now_ts();
                    let raw = match std::str::from_utf8(&buffer[..size]) {
                        Ok(raw) => raw,
                        Err(_) => continue,
                    };

                    push_log(
                        &logs,
                        UdpLogEntry {
                            direction: "RECEIVED".to_string(),
                            peer: addr.to_string(),
                            message: raw.to_string(),
                            ts: received_at,
                        },
                    );

                    let Ok(device) = parse_device_message(raw, &addr.ip().to_string(), received_at)
                    else {
                        continue;
                    };

                    if let Ok(mut store) = store.lock() {
                        store.upsert(device);
                    }
                }
                Err(error)
                    if matches!(
                        error.kind(),
                        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                    ) => {}
                Err(_) => break,
            }
        }
    });

    Ok(())
}

pub fn recent_logs(logs: &Arc<Mutex<Vec<UdpLogEntry>>>) -> Vec<UdpLogEntry> {
    match logs.lock() {
        Ok(logs) => logs.clone(),
        Err(_) => Vec::new(),
    }
}

fn push_log(logs: &Arc<Mutex<Vec<UdpLogEntry>>>, entry: UdpLogEntry) {
    if let Ok(mut logs) = logs.lock() {
        logs.insert(0, entry);
        logs.truncate(MAX_LOG_ENTRIES);
    }
}

pub fn is_device_offline(last_seen_ts: u64, now_ts: u64) -> bool {
    now_ts.saturating_sub(last_seen_ts) >= OFFLINE_THRESHOLD_MS
}

fn now_ts() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

#[cfg(test)]
fn sample_device(device_id: &str, ip: &str, ts: u64) -> DiscoveredDevice {
    DiscoveredDevice {
        device_id: device_id.to_string(),
        model: "VisionPro".to_string(),
        ip: ip.to_string(),
        control_port: 37_888,
        status: "IDLE".to_string(),
        ts,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn merges_same_device_by_device_id() {
        let mut store = DeviceStore::default();
        store.upsert(sample_device("vr-001", "192.168.1.20", 10_000));
        store.upsert(sample_device("vr-001", "192.168.1.33", 10_001));

        let devices = store.online_devices(10_001);
        assert_eq!(devices.len(), 1);
        assert_eq!(devices[0].ip, "192.168.1.33");
    }

    #[test]
    fn parses_unified_xr_discovery_announce() {
        let raw = r#"{
            "id": "xr-001-1773252635186",
            "replyTo": null,
            "source": "xr",
            "target": "core",
            "kind": "announce",
            "path": "/xr/discovery/announce",
            "ts": 1773252635186,
            "payload": {
                "deviceId": "xr-001",
                "model": "DemoDevice",
                "controlPort": 37888,
                "status": "idle"
            }
        }"#;

        let device = parse_device_message(raw, "192.168.31.148", 1_773_252_640_000).unwrap();
        assert_eq!(device.device_id, "xr-001");
        assert_eq!(device.ip, "192.168.31.148");
        assert_eq!(device.control_port, 37888);
        assert_eq!(device.status, "idle");
        assert_eq!(device.ts, 1_773_252_640_000);
    }

    #[test]
    fn local_debug_uses_same_udp_port() {
        assert_eq!(discovery_listen_port(), 47_777);
    }

    #[test]
    fn filters_out_devices_not_seen_within_five_seconds() {
        let mut store = DeviceStore::default();
        store.upsert(sample_device("vr-001", "192.168.31.20", 5_001));
        store.upsert(sample_device("vr-002", "192.168.31.21", 1_000));

        let devices = store.online_devices(10_000);

        assert_eq!(devices.len(), 1);
        assert_eq!(devices[0].device_id, "vr-001");
        assert!(!is_device_offline(5_001, 10_000));
        assert!(is_device_offline(5_000, 10_000));
    }
}
