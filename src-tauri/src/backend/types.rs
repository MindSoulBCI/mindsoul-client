use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ApiResult<T> {
    pub code: i32,
    pub msg: String,
    pub data: Option<T>,
    pub success: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SendEmailCodeRequest {
    pub email: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct LoginRequest {
    pub username: String,
    pub password: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EmailRegisterRequest {
    pub email: String,
    pub verify_code: String,
    pub username: String,
    pub password: String,
    pub institution_id: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RegisterRequest {
    pub username: String,
    pub password: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AuthSession {
    #[serde(default)]
    pub id: Option<u64>,
    #[serde(default)]
    pub username: Option<String>,
    pub token: String,
    pub refresh_token: Option<String>,
    #[serde(default)]
    pub role: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RefreshTokenRequest {
    pub token: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SessionTokenRequest {
    pub device_id: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SessionTokenResponse {
    pub session_id: String,
    pub session_token: String,
    pub expire_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ActivateSessionRequest {
    pub session_id: String,
    pub device_id: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CloseSessionRequest {
    pub session_id: String,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct UploadedFile {
    pub url: String,
    pub filename: String,
    pub size: String,
    #[serde(rename = "type")]
    pub file_type: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MiTrainingRecord {
    pub id: u64,
    pub user_id: u64,
    pub name: String,
    pub bdf_url: String,
    #[serde(default)]
    pub remark: Option<String>,
    pub create_time: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MiModelRecord {
    pub id: u64,
    pub user_id: u64,
    pub training_record_id: u64,
    pub name: String,
    pub model_url: String,
    #[serde(default)]
    pub remark: Option<String>,
    pub create_time: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CreateMiTrainingRecordRequest {
    pub user_id: u64,
    pub name: String,
    pub bdf_url: String,
    #[serde(default)]
    pub remark: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CreateMiModelRecordRequest {
    pub user_id: u64,
    pub training_record_id: u64,
    pub name: String,
    pub model_url: String,
    #[serde(default)]
    pub remark: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MiLatestResourceRequest {
    pub content: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MiLatestResourceResponse {
    #[serde(default)]
    pub model: Option<MiModelRecord>,
    #[serde(default)]
    pub training: Option<MiTrainingRecord>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PredictionReportRequest {
    pub user_id: Option<u64>,
    pub paradigm: String,
    pub source: String,
    pub session_id: Option<String>,
    pub request_id: String,
    pub actual_target: String,
    pub predicted_target: String,
    pub model_record_id: Option<u64>,
    pub occurred_at: u64,
    pub simulated: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SimulationStrategy {
    pub enabled: bool,
    pub simulate_delay: bool,
    pub accuracy: f64,
    pub delay_min: f64,
    pub delay_max: f64,
}

impl Default for SimulationStrategy {
    fn default() -> Self {
        Self {
            enabled: false,
            simulate_delay: false,
            accuracy: 1.0,
            delay_min: 4.0,
            delay_max: 4.0,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct TypedConfigItem {
    #[serde(rename = "type")]
    pub type_: String,
    pub type_name: String,
    pub value: SimulationStrategy,
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_login_response_wrapper() {
        let raw = r#"{"code":200,"msg":"ok","data":{"id":1,"username":"desktop_user","token":"jwt"},"success":true}"#;
        let parsed: ApiResult<AuthSession> = serde_json::from_str(raw).unwrap();
        assert_eq!(parsed.code, 200);
        assert_eq!(
            parsed.data.unwrap().username,
            Some("desktop_user".to_string())
        );
    }

    #[test]
    fn parses_session_token_response_wrapper() {
        let raw = r#"{"code":200,"msg":"ok","data":{"sessionId":"s1","sessionToken":"t1","expireAt":"2026-03-12T02:53:34.55767"},"success":true}"#;
        let parsed: ApiResult<SessionTokenResponse> = serde_json::from_str(raw).unwrap();
        let data = parsed.data.unwrap();
        assert_eq!(data.session_id, "s1");
        assert_eq!(data.session_token, "t1");
        assert_eq!(data.expire_at, "2026-03-12T02:53:34.55767");
    }

    #[test]
    fn serializes_session_token_request_with_numeric_device_id() {
        let request = SessionTokenRequest { device_id: 2 };
        let serialized = serde_json::to_string(&request).unwrap();
        assert_eq!(serialized, r#"{"deviceId":2}"#);
    }

    #[test]
    fn parses_business_error_with_null_data() {
        let raw = r#"{"code":500,"msg":"Internal server error","data":null,"success":false}"#;
        let parsed: ApiResult<SessionTokenResponse> = serde_json::from_str(raw).unwrap();
        assert_eq!(parsed.code, 500);
        assert!(parsed.data.is_none());
    }

    #[test]
    fn parses_latest_mi_resource_response_with_nullable_fields() {
        let raw = r#"{
            "model": {
                "id": 10,
                "userId": 1001,
                "trainingRecordId": 1,
                "name": "MI模型-2026-04-23-v1",
                "modelUrl": "https://mindsoul.cn/ms/uploads/bdf/xxx.zip",
                "createTime": "2026-04-23T10:10:00"
            },
            "training": null
        }"#;

        let parsed: MiLatestResourceResponse = serde_json::from_str(raw).unwrap();
        assert_eq!(parsed.model.unwrap().id, 10);
        assert!(parsed.training.is_none());
    }

    #[test]
    fn serializes_latest_mi_resource_request_as_simple_request() {
        let request = MiLatestResourceRequest { content: 1001 };
        let serialized = serde_json::to_string(&request).unwrap();
        assert_eq!(serialized, r#"{"content":1001}"#);
    }

    #[test]
    fn parses_simulation_strategy() {
        let raw = r#"{"enabled":true,"simulateDelay":true,"accuracy":0.85,"delayMin":3.0,"delayMax":5.0}"#;
        let parsed: SimulationStrategy = serde_json::from_str(raw).unwrap();
        assert!(parsed.enabled);
        assert!(parsed.simulate_delay);
        assert_eq!(parsed.accuracy, 0.85);
        assert_eq!(parsed.delay_min, 3.0);
        assert_eq!(parsed.delay_max, 5.0);
    }

    #[test]
    fn parses_typed_config_with_simulation_strategy() {
        let raw = r#"{
            "code": 200,
            "msg": "操作成功",
            "data": [
                {
                    "type": "bci_mi_simulation_strategy",
                    "typeName": "MI模拟策略",
                    "value": {"enabled":true,"simulateDelay":true,"accuracy":0.85,"delayMin":3.0,"delayMax":5.0}
                }
            ],
            "success": true
        }"#;
        let parsed: ApiResult<Vec<TypedConfigItem>> = serde_json::from_str(raw).unwrap();
        assert_eq!(parsed.code, 200);
        assert!(parsed.success);

        let items = parsed.data.unwrap();
        let first = items.first().unwrap();
        assert_eq!(first.type_, "bci_mi_simulation_strategy");
        assert_eq!(first.type_name, "MI模拟策略");

        let strategy = &first.value;
        assert!(strategy.enabled);
        assert!(strategy.simulate_delay);
        assert_eq!(strategy.accuracy, 0.85);
        assert_eq!(strategy.delay_min, 3.0);
        assert_eq!(strategy.delay_max, 5.0);
    }
}
