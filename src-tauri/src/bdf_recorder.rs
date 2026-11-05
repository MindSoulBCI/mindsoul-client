use std::sync::Arc;
use tokio::sync::Mutex;

#[derive(Clone)]
pub struct BdfRecorder {
    state: Arc<Mutex<RecorderState>>,
}

struct RecorderState {
    recording: bool,
    start_timestamp_ms: Option<u64>,
}

impl Default for RecorderState {
    fn default() -> Self {
        Self {
            recording: false,
            start_timestamp_ms: None,
        }
    }
}

impl BdfRecorder {
    pub fn new() -> Self {
        Self {
            state: Arc::new(Mutex::new(RecorderState::default())),
        }
    }

    pub async fn is_recording(&self) -> bool {
        let state = self.state.lock().await;
        state.recording
    }

    pub async fn start(&self) -> Result<u64, String> {
        let mut state = self.state.lock().await;
        if state.recording {
            return Err("already recording".to_string());
        }

        let start_ts = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_millis() as u64;

        state.recording = true;
        state.start_timestamp_ms = Some(start_ts);

        Ok(start_ts)
    }

    pub async fn stop(&self) -> Result<(), String> {
        let mut state = self.state.lock().await;
        if !state.recording {
            return Err("not recording".to_string());
        }

        state.recording = false;
        state.start_timestamp_ms = None;

        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn test_start_stop_recording() {
        let recorder = BdfRecorder::new();

        assert!(!recorder.is_recording().await);

        let start_ts = recorder.start().await.unwrap();
        assert!(recorder.is_recording().await);
        assert!(start_ts > 0);

        recorder.stop().await.unwrap();
        assert!(!recorder.is_recording().await);
    }

    #[tokio::test]
    async fn test_double_start_fails() {
        let recorder = BdfRecorder::new();
        recorder.start().await.unwrap();

        let result = recorder.start().await;
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("already recording"));
    }

    #[tokio::test]
    async fn test_stop_without_start_fails() {
        let recorder = BdfRecorder::new();

        let result = recorder.stop().await;
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("not recording"));
    }

    #[tokio::test]
    async fn test_restart_after_stop_uses_fresh_state() {
        let recorder = BdfRecorder::new();

        let first_start = recorder.start().await.unwrap();
        recorder.stop().await.unwrap();
        let second_start = recorder.start().await.unwrap();

        assert!(second_start >= first_start);
        assert!(recorder.is_recording().await);
    }
}
