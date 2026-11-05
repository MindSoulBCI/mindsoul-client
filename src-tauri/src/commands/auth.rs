use tauri::State;

use crate::{
    backend::{
        api::{AppConfigState, BackendApi, BackendSessionState},
        types::AuthSession,
    },
    commands::session::SessionState,
};

#[tauri::command]
pub async fn ensure_auth_token(
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    token: String,
    refresh_token: Option<String>,
    backend_base_url: Option<String>,
) -> Result<AuthSession, String> {
    BackendApi::ensure_auth_token(
        app_config_state,
        backend_session_state,
        backend_base_url,
        token,
        refresh_token,
    )
    .await
}

#[tauri::command]
pub async fn send_email_code(
    app_config_state: State<'_, AppConfigState>,
    email: String,
    backend_base_url: Option<String>,
) -> Result<String, String> {
    BackendApi::send_email_code(app_config_state, backend_base_url, &email).await
}

#[tauri::command]
pub async fn login_doctor(
    _state: State<'_, SessionState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    username: String,
    password: String,
    backend_base_url: Option<String>,
) -> Result<AuthSession, String> {
    BackendApi::login(
        app_config_state,
        backend_session_state,
        backend_base_url,
        &username,
        &password,
    )
    .await
}

#[tauri::command]
pub async fn email_register(
    _state: State<'_, SessionState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    email: String,
    verify_code: String,
    username: String,
    password: String,
    institution_id: Option<u64>,
    backend_base_url: Option<String>,
) -> Result<AuthSession, String> {
    BackendApi::email_register(
        app_config_state,
        backend_session_state,
        backend_base_url,
        &email,
        &verify_code,
        &username,
        &password,
        institution_id.unwrap_or(1),
    )
    .await
}

#[tauri::command]
pub async fn username_register(
    _state: State<'_, SessionState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    username: String,
    password: String,
    backend_base_url: Option<String>,
) -> Result<AuthSession, String> {
    BackendApi::register(
        app_config_state,
        backend_session_state,
        backend_base_url,
        &username,
        &password,
    )
    .await
}

#[tauri::command]
pub async fn refresh_token(
    _state: State<'_, SessionState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    refresh_token: String,
    backend_base_url: Option<String>,
) -> Result<AuthSession, String> {
    BackendApi::refresh_token(
        app_config_state,
        backend_session_state,
        backend_base_url,
        &refresh_token,
    )
    .await
}

#[tauri::command]
pub async fn validate_token(
    _state: State<'_, SessionState>,
    app_config_state: State<'_, AppConfigState>,
    token: String,
    backend_base_url: Option<String>,
) -> Result<bool, String> {
    BackendApi::validate_token(app_config_state, backend_base_url, &token).await
}

#[tauri::command]
pub async fn get_current_user(
    _state: State<'_, SessionState>,
    app_config_state: State<'_, AppConfigState>,
    backend_session_state: State<'_, BackendSessionState>,
    token: String,
    backend_base_url: Option<String>,
) -> Result<serde_json::Value, String> {
    let user = BackendApi::get_current_user(app_config_state, backend_base_url, &token).await?;
    let current_user_id = user.get("id").and_then(|value| value.as_u64());
    backend_session_state
        .set_current_user_id(current_user_id)
        .await;
    Ok(user)
}
