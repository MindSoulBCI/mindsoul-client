use base64::Engine;
use tauri::State;
use tokio::sync::Mutex;

use crate::backend::{
    client::{AuthSession, BackendClient},
    types::{
        CreateMiModelRecordRequest, CreateMiTrainingRecordRequest, MiLatestResourceResponse,
        MiModelRecord, MiTrainingRecord, PredictionReportRequest, SessionTokenRequest,
        SessionTokenResponse, UploadedFile, SimulationStrategy,
    },
};

pub const DEFAULT_BACKEND_BASE_URL: &str = "https://mindsoul.cn";

#[derive(Default)]
pub struct AppConfigState {
    inner: Mutex<AppConfig>,
}

#[derive(Default, Clone)]
struct AppConfig {
    backend_base_url: String,
    mi_strategy: SimulationStrategy,
    ssvep_strategy: SimulationStrategy,
}

impl AppConfigState {
    pub async fn set_backend_base_url(&self, backend_base_url: Option<String>) {
        let mut state = self.inner.lock().await;
        state.backend_base_url =
            backend_base_url.unwrap_or_else(|| std::env::var("MINDSOUL_BACKEND_URL").unwrap_or_else(|_| DEFAULT_BACKEND_BASE_URL.to_string()));
    }

    pub async fn backend_base_url(&self) -> String {
        let state = self.inner.lock().await;
        if state.backend_base_url.is_empty() {
            std::env::var("MINDSOUL_BACKEND_URL").unwrap_or_else(|_| DEFAULT_BACKEND_BASE_URL.to_string())
        } else {
            state.backend_base_url.clone()
        }
    }

    pub async fn update_mi_strategy(&self, strategy: SimulationStrategy) {
        let mut state = self.inner.lock().await;
        state.mi_strategy = strategy;
    }

    pub async fn mi_strategy(&self) -> SimulationStrategy {
        let state = self.inner.lock().await;
        state.mi_strategy.clone()
    }

    pub async fn update_ssvep_strategy(&self, strategy: SimulationStrategy) {
        let mut state = self.inner.lock().await;
        state.ssvep_strategy = strategy;
    }

    pub async fn ssvep_strategy(&self) -> SimulationStrategy {
        let state = self.inner.lock().await;
        state.ssvep_strategy.clone()
    }
}

#[derive(Default)]
pub struct BackendSessionState {
    inner: Mutex<BackendSessionContext>,
}

#[derive(Default, Clone)]
struct BackendSessionContext {
    auth_token: Option<String>,
    refresh_token: Option<String>,
    current_user_id: Option<u64>,
    epoch: u64,
}

impl BackendSessionState {
    pub async fn update_tokens(
        &self,
        auth_token: Option<String>,
        refresh_token: Option<String>,
        current_user_id: Option<u64>,
    ) {
        let mut state = self.inner.lock().await;
        if auth_token.is_some() {
            if state.auth_token.is_none() || (current_user_id.is_some() && state.current_user_id != current_user_id) { state.epoch = state.epoch.wrapping_add(1); }
            state.auth_token = auth_token;
        }
        if refresh_token.is_some() {
            state.refresh_token = refresh_token;
        }
        if current_user_id.is_some() {
            state.current_user_id = current_user_id;
        }
    }

    pub async fn desktop_snapshot(&self) -> serde_json::Value {
        let s = self.inner.lock().await;
        serde_json::json!({"token":s.auth_token,"refreshToken":s.refresh_token,"userId":s.current_user_id,"epoch":s.epoch})
    }

    pub async fn metering_auth(&self)->Option<(u64,String)>{let s=self.inner.lock().await;Some((s.current_user_id?,s.auth_token.clone()?))}

    pub async fn auth_token(&self) -> Option<String> {
        self.inner.lock().await.auth_token.clone()
    }

    pub async fn refresh_token(&self) -> Option<String> {
        self.inner.lock().await.refresh_token.clone()
    }

    pub async fn current_user_id(&self) -> Option<u64> {
        self.inner.lock().await.current_user_id
    }

    pub async fn set_current_user_id(&self, current_user_id: Option<u64>) {
        let mut state = self.inner.lock().await;
        state.current_user_id = current_user_id;
    }

    pub async fn clear(&self) {
        let mut state = self.inner.lock().await;
        state.epoch = state.epoch.wrapping_add(1);
        state.auth_token = None;
        state.refresh_token = None;
        state.current_user_id = None;
    }
}

pub struct BackendApi;

impl BackendApi {
    pub async fn authorized_client(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
    ) -> BackendClient {
        Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await
    }

    pub async fn authorized_client_from_values(
        config_state: &AppConfigState,
        session_state: &BackendSessionState,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
    ) -> BackendClient {
        let resolved_auth = if auth_token.is_some() {
            auth_token
        } else {
            session_state.auth_token().await
        };
        BackendClient::new(
            Self::resolved_base_url_from_values(config_state, backend_base_url).await,
        )
        .with_auth_token(resolved_auth)
    }

    pub async fn send_email_code(
        config_state: State<'_, AppConfigState>,
        backend_base_url: Option<String>,
        email: &str,
    ) -> Result<String, String> {
        let client = Self::client_without_auth(config_state, backend_base_url).await;
        client
            .send_email_code(email)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn login(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        username: &str,
        password: &str,
    ) -> Result<AuthSession, String> {
        let client = Self::client_without_auth(config_state.clone(), backend_base_url).await;
        let session = client
            .login(username, password)
            .await
            .map_err(|error| error.to_string())?;
        Self::store_session(config_state, session_state, None, &session).await;
        Ok(session)
    }

    pub async fn email_register(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        email: &str,
        verify_code: &str,
        username: &str,
        password: &str,
        institution_id: u64,
    ) -> Result<AuthSession, String> {
        let client = Self::client_without_auth(config_state.clone(), backend_base_url).await;
        let session = client
            .email_register(email, verify_code, username, password, institution_id)
            .await
            .map_err(|error| error.to_string())?;
        Self::store_session(config_state, session_state, None, &session).await;
        Ok(session)
    }

    pub async fn register(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        username: &str,
        password: &str,
    ) -> Result<AuthSession, String> {
        let client = Self::client_without_auth(config_state.clone(), backend_base_url).await;
        let session = client
            .register(username, password)
            .await
            .map_err(|error| error.to_string())?;
        Self::store_session(config_state, session_state, None, &session).await;
        Ok(session)
    }

    pub async fn refresh_token(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        refresh_token: &str,
    ) -> Result<AuthSession, String> {
        let client = Self::client_without_auth(config_state.clone(), backend_base_url).await;
        let session = client
            .refresh_token(refresh_token)
            .await
            .map_err(|error| error.to_string())?;
        Self::store_session(config_state, session_state, None, &session).await;
        Ok(session)
    }

    pub async fn validate_token(
        config_state: State<'_, AppConfigState>,
        backend_base_url: Option<String>,
        token: &str,
    ) -> Result<bool, String> {
        let client = Self::client_without_auth(config_state, backend_base_url).await;
        client
            .validate_token(token)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn get_current_user(
        config_state: State<'_, AppConfigState>,
        backend_base_url: Option<String>,
        token: &str,
    ) -> Result<serde_json::Value, String> {
        let client = Self::client_without_auth(config_state, backend_base_url).await;
        client
            .get_current_user(token)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn ensure_auth_token(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        token: String,
        refresh_token: Option<String>,
    ) -> Result<AuthSession, String> {
        let resolved_base_url =
            Self::resolved_base_url(config_state.clone(), backend_base_url).await;
        let exp = decode_jwt_exp(&token);
        let now_secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        const EXPIRY_BUFFER_SECS: u64 = 3600;

        if let Some(exp_secs) = exp {
            if exp_secs > now_secs + EXPIRY_BUFFER_SECS {
                let profile = BackendClient::new(resolved_base_url.clone()).get_current_user(&token)
                    .await.map_err(|e| e.to_string())?;
                let id = profile["id"].as_u64().ok_or("登录账户缺少有效用户 ID，请重新登录")?;
                let session = AuthSession {
                    id: Some(id),
                    username: profile["username"].as_str().map(str::to_owned),
                    token, refresh_token,
                    role: profile["role"].as_str().map(str::to_owned),
                };
                Self::store_session(
                    config_state,
                    session_state,
                    Some(resolved_base_url),
                    &session,
                )
                .await;
                return Ok(session);
            }
        }

        match refresh_token {
            Some(rt) if !rt.is_empty() => {
                let client = BackendClient::new(resolved_base_url.clone());
                let mut session = client
                    .refresh_token(&rt)
                    .await
                    .map_err(|error| error.to_string())?;
                let profile = client.get_current_user(&session.token).await.map_err(|e|e.to_string())?;
                session.id = Some(profile["id"].as_u64().ok_or("登录账户缺少有效用户 ID")?);
                session.username = profile["username"].as_str().map(str::to_owned);
                Self::store_session(
                    config_state,
                    session_state,
                    Some(resolved_base_url),
                    &session,
                )
                .await;
                Ok(session)
            }
            _ => Err("Token expired and no refresh token available".to_string()),
        }
    }

    pub async fn create_session_token(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        device_id: u64,
    ) -> Result<SessionTokenResponse, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .create_session_token(&SessionTokenRequest { device_id })
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn activate_session(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        session_id: &str,
        device_id: u64,
    ) -> Result<(), String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .activate_session(session_id, device_id)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn close_session(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        session_id: &str,
        reason: &str,
    ) -> Result<(), String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .close_session(session_id, reason)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn upload_file(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        file_path: &str,
        file_name: Option<&str>,
        content_type: Option<&str>,
    ) -> Result<UploadedFile, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .upload_file(file_path, file_name, content_type)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn create_mi_training_record(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        request: &CreateMiTrainingRecordRequest,
    ) -> Result<MiTrainingRecord, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .create_mi_training_record(request)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn create_mi_model_record(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        request: &CreateMiModelRecordRequest,
    ) -> Result<MiModelRecord, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .create_mi_model_record(request)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn latest_mi_resource(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        user_id: u64,
    ) -> Result<MiLatestResourceResponse, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .latest_mi_resource(user_id)
            .await
            .map_err(|error| error.to_string())
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn eeg_to_text_predict(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        bdf_file_url: &str,
        marker_file_url: &str,
        dataset_key: Option<&str>,
        task_key: Option<&str>,
        real_subject_name: Option<&str>,
        prompt_subject_key: Option<&str>,
        batch_size: Option<u32>,
        pre_sec: Option<f64>,
        post_sec: Option<f64>,
    ) -> Result<serde_json::Value, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .eeg_to_text_predict(
                bdf_file_url,
                marker_file_url,
                dataset_key,
                task_key,
                real_subject_name,
                prompt_subject_key,
                batch_size,
                pre_sec,
                post_sec,
            )
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn eeg_to_image_create_task(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        bdf_file_url: &str,
        label: Option<&str>,
        trial_pad_before_sec: Option<f64>,
        trial_pad_after_sec: Option<f64>,
        manual_offset_seconds: Option<f64>,
    ) -> Result<serde_json::Value, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .eeg_to_image_create_task(
                bdf_file_url,
                label,
                trial_pad_before_sec,
                trial_pad_after_sec,
                manual_offset_seconds,
            )
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn fetch_simulation_strategy(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        dict_type: &str,
    ) -> Result<SimulationStrategy, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .fetch_simulation_strategy(dict_type)
            .await
            .map_err(|error| error.to_string())
    }

    pub async fn report_prediction(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
        request: &PredictionReportRequest,
    ) -> Result<serde_json::Value, String> {
        let client =
            Self::client_with_auth(config_state, session_state, backend_base_url, auth_token).await;
        client
            .report_prediction(request)
            .await
            .map_err(|error| error.to_string())
    }

    async fn client_without_auth(
        config_state: State<'_, AppConfigState>,
        backend_base_url: Option<String>,
    ) -> BackendClient {
        BackendClient::new(Self::resolved_base_url(config_state, backend_base_url).await)
    }

    async fn client_with_auth(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        auth_token: Option<String>,
    ) -> BackendClient {
        let resolved_auth = if auth_token.is_some() {
            auth_token
        } else {
            session_state.auth_token().await
        };
        BackendClient::new(Self::resolved_base_url(config_state, backend_base_url).await)
            .with_auth_token(resolved_auth)
    }

    async fn resolved_base_url(
        config_state: State<'_, AppConfigState>,
        backend_base_url: Option<String>,
    ) -> String {
        Self::resolved_base_url_from_values(&config_state, backend_base_url).await
    }

    async fn resolved_base_url_from_values(
        config_state: &AppConfigState,
        backend_base_url: Option<String>,
    ) -> String {
        let resolved = backend_base_url
            .filter(|value| !value.trim().is_empty())
            .unwrap_or_else(|| std::env::var("MINDSOUL_BACKEND_URL").unwrap_or_else(|_| DEFAULT_BACKEND_BASE_URL.to_string()));
        config_state
            .set_backend_base_url(Some(resolved.clone()))
            .await;
        resolved
    }

    async fn store_session(
        config_state: State<'_, AppConfigState>,
        session_state: State<'_, BackendSessionState>,
        backend_base_url: Option<String>,
        session: &AuthSession,
    ) {
        let resolved_base_url = match backend_base_url {
            Some(base_url) => base_url,
            None => config_state.backend_base_url().await,
        };
        config_state
            .set_backend_base_url(Some(resolved_base_url))
            .await;
        session_state
            .update_tokens(
                Some(session.token.clone()),
                session.refresh_token.clone(),
                session.id,
            )
            .await;
    }
}

fn decode_jwt_exp(token: &str) -> Option<u64> {
    let parts: Vec<&str> = token.split('.').collect();
    if parts.len() != 3 {
        return None;
    }
    let payload_bytes = base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(parts[1])
        .ok()?;
    let payload: serde_json::Value = serde_json::from_slice(&payload_bytes).ok()?;
    payload.get("exp").and_then(|v| v.as_u64())
}
