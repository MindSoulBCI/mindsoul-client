use anyhow::Result;
use reqwest::multipart::{Form, Part};
use serde::de::DeserializeOwned;
use tokio::fs;

use crate::backend::types::{
    ActivateSessionRequest, CloseSessionRequest, CreateMiModelRecordRequest,
    CreateMiTrainingRecordRequest, EmailRegisterRequest, LoginRequest, MiLatestResourceRequest,
    MiLatestResourceResponse, MiModelRecord, MiTrainingRecord, PredictionReportRequest,
    RefreshTokenRequest, RegisterRequest, SendEmailCodeRequest, SessionTokenRequest,
    SessionTokenResponse, SimulationStrategy, TypedConfigItem, UploadedFile,
};

pub use crate::backend::types::AuthSession;

const API_PREFIX: &str = "/api";
const PREDICTION_REPORT_PATH: &str = "/bci/prediction-record";

pub struct BackendClient {
    base_url: String,
    http: reqwest::Client,
    auth_token: Option<String>,
}

/// Parse response JSON using two-phase approach: first check business code,
/// then extract typed data. This avoids deserialization failures when the server
/// returns error responses where `data` is a validation-error object instead of
/// the expected type.
async fn parse_api_result<T: DeserializeOwned>(response: reqwest::Response) -> Result<T> {
    let raw: serde_json::Value = response.json().await?;
    let code = raw["code"].as_i64().unwrap_or(-1);
    let msg = raw["msg"].as_str().unwrap_or("请求失败").to_string();
    anyhow::ensure!(code == 200, "{}", msg);
    let data = raw
        .get("data")
        .filter(|v| !v.is_null())
        .ok_or_else(|| anyhow::anyhow!("missing payload"))?;
    Ok(serde_json::from_value(data.clone())?)
}

/// Same as parse_api_result but for responses where data may be null/missing on success.
async fn parse_api_result_optional<T: DeserializeOwned>(
    response: reqwest::Response,
) -> Result<Option<T>> {
    let raw: serde_json::Value = response.json().await?;
    let code = raw["code"].as_i64().unwrap_or(-1);
    let msg = raw["msg"].as_str().unwrap_or("请求失败").to_string();
    anyhow::ensure!(code == 200, "{}", msg);
    match raw.get("data").filter(|v| !v.is_null()) {
        Some(data) => Ok(Some(serde_json::from_value(data.clone())?)),
        None => Ok(None),
    }
}

impl BackendClient {
    pub fn new(base_url: impl Into<String>) -> Self {
        Self {
            base_url: base_url.into(),
            http: reqwest::Client::new(),
            auth_token: None,
        }
    }

    pub fn with_auth_token(mut self, auth_token: Option<String>) -> Self {
        self.auth_token = auth_token;
        self
    }

    pub async fn create_session_token(
        &self,
        request: &SessionTokenRequest,
    ) -> Result<SessionTokenResponse> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/sessions/token")),
            )
            .json(request)
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn send_email_code(&self, email: &str) -> Result<String> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/auth/email/send-code"))
            .json(&SendEmailCodeRequest {
                email: email.to_string(),
            })
            .send()
            .await?
            .error_for_status()?;
        Ok(parse_api_result_optional::<String>(response)
            .await?
            .unwrap_or_default())
    }

    pub async fn login(&self, username: &str, password: &str) -> Result<AuthSession> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/auth/login"))
            .json(&LoginRequest {
                username: username.to_string(),
                password: password.to_string(),
            })
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn email_register(
        &self,
        email: &str,
        verify_code: &str,
        username: &str,
        password: &str,
        institution_id: u64,
    ) -> Result<AuthSession> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/auth/email/register"))
            .json(&EmailRegisterRequest {
                email: email.to_string(),
                verify_code: verify_code.to_string(),
                username: username.to_string(),
                password: password.to_string(),
                institution_id,
            })
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn register(&self, username: &str, password: &str) -> Result<AuthSession> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/auth/register"))
            .json(&RegisterRequest {
                username: username.to_string(),
                password: password.to_string(),
            })
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn refresh_token(&self, refresh_token: &str) -> Result<AuthSession> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/auth/refresh-token"))
            .json(&RefreshTokenRequest {
                token: refresh_token.to_string(),
            })
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    /// 验证 token 是否有效（通过请求 /user/current 接口）
    pub async fn validate_token(&self, token: &str) -> Result<bool> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/current"))
            .header("Authorization", format!("Bearer {}", token))
            .send()
            .await?
            .error_for_status()?;
        let raw: serde_json::Value = response.json().await?;
        let code = raw["code"].as_i64().unwrap_or(-1);
        Ok(code == 200)
    }

    /// 获取当前用户信息
    pub async fn get_current_user(&self, token: &str) -> Result<serde_json::Value> {
        let response = self
            .http
            .post(build_api_url(&self.base_url, "/user/current"))
            .header("Authorization", format!("Bearer {}", token))
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn activate_session(&self, session_id: &str, device_id: u64) -> Result<()> {
        self.authorized(
            self.http
                .post(build_api_url(&self.base_url, "/sessions/activate")),
        )
        .json(&ActivateSessionRequest {
            session_id: session_id.to_string(),
            device_id,
        })
        .send()
        .await?
        .error_for_status()?;
        Ok(())
    }

    pub async fn close_session(&self, session_id: &str, reason: &str) -> Result<()> {
        self.authorized(
            self.http
                .post(build_api_url(&self.base_url, "/sessions/close")),
        )
        .json(&CloseSessionRequest {
            session_id: session_id.to_string(),
            reason: reason.to_string(),
        })
        .send()
        .await?
        .error_for_status()?;
        Ok(())
    }

    pub async fn upload_file(
        &self,
        file_path: &str,
        file_name: Option<&str>,
        content_type: Option<&str>,
    ) -> Result<UploadedFile> {
        let bytes = fs::read(file_path).await?;
        let inferred_name = std::path::Path::new(file_path)
            .file_name()
            .and_then(|value| value.to_str())
            .unwrap_or("upload.bin")
            .to_string();
        let part_name = file_name.unwrap_or(&inferred_name).to_string();
        let mime = content_type.unwrap_or("application/octet-stream");
        let part = Part::bytes(bytes).file_name(part_name).mime_str(mime)?;
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/upload/file")),
            )
            .multipart(Form::new().part("file", part))
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn create_mi_training_record(
        &self,
        request: &CreateMiTrainingRecordRequest,
    ) -> Result<MiTrainingRecord> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/mi/training-record")),
            )
            .json(request)
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn create_mi_model_record(
        &self,
        request: &CreateMiModelRecordRequest,
    ) -> Result<MiModelRecord> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/mi/model-record")),
            )
            .json(request)
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn latest_mi_resource(&self, user_id: u64) -> Result<MiLatestResourceResponse> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/mi/latest-resource")),
            )
            .json(&MiLatestResourceRequest { content: user_id })
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn eeg_to_text_predict(
        &self,
        bdf_file_url: &str,
        marker_file_url: &str,
        dataset_key: Option<&str>,
        task_key: Option<&str>,
        real_subject_name: Option<&str>,
        prompt_subject_key: Option<&str>,
        batch_size: Option<u32>,
        pre_sec: Option<f64>,
        post_sec: Option<f64>,
    ) -> Result<serde_json::Value> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/eeg/predict")),
            )
            .json(&serde_json::json!({
                "bdfFileUrl": bdf_file_url,
                "markerJsonlUrl": marker_file_url,
                "datasetKey": dataset_key,
                "taskKey": task_key,
                "realSubjectName": real_subject_name,
                "promptSubjectKey": prompt_subject_key,
                "batchSize": batch_size,
                "preSec": pre_sec,
                "postSec": post_sec,
            }))
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn eeg_to_image_create_task(
        &self,
        bdf_file_url: &str,
        label: Option<&str>,
        trial_pad_before_sec: Option<f64>,
        trial_pad_after_sec: Option<f64>,
        manual_offset_seconds: Option<f64>,
    ) -> Result<serde_json::Value> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, "/eeg/image/predict")),
            )
            .json(&serde_json::json!({
                "bdfUrl": bdf_file_url,
                "label": label,
                "trialPadBeforeSec": trial_pad_before_sec,
                "trialPadAfterSec": trial_pad_after_sec,
                "manualOffsetSeconds": manual_offset_seconds,
            }))
            .send()
            .await?
            .error_for_status()?;
        parse_api_result(response).await
    }

    pub async fn report_prediction(
        &self,
        request: &PredictionReportRequest,
    ) -> Result<serde_json::Value> {
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, PREDICTION_REPORT_PATH)),
            )
            .json(request)
            .send()
            .await?
            .error_for_status()?;
        Ok(parse_api_result_optional::<serde_json::Value>(response)
            .await?
            .unwrap_or(serde_json::Value::Null))
    }

    pub async fn fetch_simulation_strategy(&self, dict_type: &str) -> Result<SimulationStrategy> {
        let path = "/front/typed-config/list";
        let response = self
            .authorized(
                self.http
                    .post(build_api_url(&self.base_url, path))
                    .json(&serde_json::json!({"type": dict_type}))
                    .timeout(std::time::Duration::from_millis(2000)),
            )
            .send()
            .await?
            .error_for_status()?;
        let items: Vec<TypedConfigItem> = parse_api_result(response).await?;
        let first = items
            .first()
            .ok_or_else(|| anyhow::anyhow!("Empty typed_config array"))?;
        Ok(first.value.clone())
    }

    fn authorized(&self, builder: reqwest::RequestBuilder) -> reqwest::RequestBuilder {
        if let Some(token) = &self.auth_token {
            builder.bearer_auth(token)
        } else {
            builder
        }
    }
}

fn build_api_url(base_url: &str, path: &str) -> String {
    format!("{}{}{}", base_url.trim_end_matches('/'), API_PREFIX, path)
}

#[cfg(test)]
mod tests {
    use super::build_api_url;

    #[test]
    fn builds_documented_auth_login_endpoint() {
        assert_eq!(
            build_api_url("https://mindsoul.cn", "/user/auth/login"),
            "https://mindsoul.cn/api/user/auth/login"
        );
    }

    #[test]
    fn trims_trailing_slashes_when_building_api_urls() {
        assert_eq!(
            build_api_url("https://mindsoul.cn/", "/sessions/token"),
            "https://mindsoul.cn/api/sessions/token"
        );
    }

    #[test]
    fn builds_latest_mi_resource_endpoint() {
        assert_eq!(
            build_api_url("https://mindsoul.cn", "/mi/latest-resource"),
            "https://mindsoul.cn/api/mi/latest-resource"
        );
    }
}
