use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};

use tauri::State;

use crate::comm::{
    discovery::{recent_logs, start_discovery_listener, DeviceStore},
    types::ScanDevicesResponse,
};

pub struct DiscoveryState {
    pub store: Arc<Mutex<DeviceStore>>,
    pub logs: Arc<Mutex<Vec<crate::comm::types::UdpLogEntry>>>,
    listener_started: AtomicBool,
}

impl Default for DiscoveryState {
    fn default() -> Self {
        Self {
            store: Arc::new(Mutex::new(DeviceStore::default())),
            logs: Arc::new(Mutex::new(Vec::new())),
            listener_started: AtomicBool::new(false),
        }
    }
}

impl DiscoveryState {
    pub fn start_listener(&self) -> Result<(), String> {
        self.start_listener_with(|store, logs| {
            start_discovery_listener(store, logs).map_err(|error| error.to_string())
        })
    }

    fn start_listener_with<F>(&self, start_fn: F) -> Result<(), String>
    where
        F: FnOnce(
            Arc<Mutex<DeviceStore>>,
            Arc<Mutex<Vec<crate::comm::types::UdpLogEntry>>>,
        ) -> Result<(), String>,
    {
        if self.listener_started.swap(true, Ordering::SeqCst) {
            return Ok(());
        }

        if let Err(error) = start_fn(self.store.clone(), self.logs.clone()) {
            self.listener_started.store(false, Ordering::SeqCst);
            return Err(error);
        }

        Ok(())
    }
}

#[tauri::command]
pub fn scan_devices(state: State<'_, DiscoveryState>) -> Result<ScanDevicesResponse, String> {
    let now_ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|error| error.to_string())?
        .as_millis() as u64;
    let store = state.store.lock().map_err(|error| error.to_string())?;
    Ok(ScanDevicesResponse {
        devices: store.online_devices(now_ts),
        logs: recent_logs(&state.logs),
    })
}

#[cfg(test)]
mod tests {
    use super::DiscoveryState;
    use std::sync::atomic::{AtomicUsize, Ordering};

    #[test]
    fn start_listener_is_idempotent() {
        let state = DiscoveryState::default();
        let start_calls = AtomicUsize::new(0);

        state
            .start_listener_with(|_, _| {
                start_calls.fetch_add(1, Ordering::SeqCst);
                Ok(())
            })
            .unwrap();
        state
            .start_listener_with(|_, _| {
                start_calls.fetch_add(1, Ordering::SeqCst);
                Ok(())
            })
            .unwrap();

        assert_eq!(start_calls.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn start_listener_retries_after_failure() {
        let state = DiscoveryState::default();
        let start_calls = AtomicUsize::new(0);

        let first = state.start_listener_with(|_, _| {
            start_calls.fetch_add(1, Ordering::SeqCst);
            Err("bind failed".to_string())
        });
        let second = state.start_listener_with(|_, _| {
            start_calls.fetch_add(1, Ordering::SeqCst);
            Ok(())
        });

        assert_eq!(first.unwrap_err(), "bind failed");
        assert!(second.is_ok());
        assert_eq!(start_calls.load(Ordering::SeqCst), 2);
    }
}
