use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DiscoveredDevice {
    pub device_id: String,
    pub model: String,
    pub ip: String,
    pub control_port: u16,
    pub status: String,
    pub ts: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct UdpLogEntry {
    pub direction: String,
    pub peer: String,
    pub message: String,
    pub ts: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ScanDevicesResponse {
    pub devices: Vec<DiscoveredDevice>,
    pub logs: Vec<UdpLogEntry>,
}
