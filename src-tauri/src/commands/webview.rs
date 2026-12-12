use crate::backend::api::{AppConfigState, BackendSessionState};
use serde::Deserialize;
use crate::backend::client::BackendClient;
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{AppHandle, Emitter, Manager, Runtime, WebviewUrl, WebviewWindowBuilder};
use tracing::info;
use url::Url;

const BCI_WEB_WINDOW_LABEL: &str = "bci-web";
const BCI_WEB_WINDOW_TITLE: &str = "Mindsoul";
const MINDSOUL_WINDOW_LABEL: &str = "mindsoul";
const MINDSOUL_WINDOW_TITLE: &str = "MindSoul";
/// 登录页所在主窗口（与 tauri.conf.json 中 `label` 一致）
const MAIN_WINDOW_LABEL: &str = "main";
const SHARED_WINDOW_WIDTH: f64 = 1400.0;
const SHARED_WINDOW_HEIGHT: f64 = 800.0;

/// 防止并发打开 MindSoul 窗口的标志
static MINDSOUL_OPENING: AtomicBool = AtomicBool::new(false);

#[derive(Deserialize)]
struct AppUrlsConfig {
    #[serde(rename = "mindsoulDashboardUrl")]
    mindsoul_dashboard_url: String,
}

fn default_mindsoul_url() -> &'static str {
    static DEFAULT_URL: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    DEFAULT_URL
        .get_or_init(|| {
            let raw = include_str!("../../../src/config/app-urls.json");
            serde_json::from_str::<AppUrlsConfig>(raw)
                .map(|config| config.mindsoul_dashboard_url)
                .expect("failed to load mindsoulDashboardUrl from src/config/app-urls.json")
        })
        .as_str()
}

/// Runtime settings are read before deciding whether a cached login belongs here.
#[tauri::command]
pub fn get_client_launch_config() -> serde_json::Value {
    serde_json::json!({"backendBaseUrl":"https://mindsoul.cn","mode":"live_web"})
}

async fn configured_web_base<R: Runtime>(app: &AppHandle<R>) -> Result<String,String> {
    let backend = app.state::<AppConfigState>().backend_base_url().await;
    let parsed = Url::parse(&backend).map_err(|e|e.to_string())?;
    if matches!(parsed.host_str(), Some("localhost" | "127.0.0.1" | "::1")) {
        Ok("http://127.0.0.1:3012".to_owned())
    } else { Ok(parsed.origin().ascii_serialization()) }
}

#[tauri::command]
pub async fn desktop_web_session<R: Runtime>(app: AppHandle<R>, window: tauri::WebviewWindow<R>) -> Result<serde_json::Value,String> {
    let expected = configured_web_base(&app).await?;
    let current = window.url().map_err(|e|e.to_string())?;
    let canonical = |u: Url| { let mut u=u; if u.host_str()==Some("localhost") { let _=u.set_host(Some("127.0.0.1")); } u.origin().ascii_serialization() };
    if canonical(current) != canonical(Url::parse(&expected).map_err(|e|e.to_string())?) {
        return Err("客户端与网页环境不一致，请使用相同服务地址登录".to_owned());
    }
    live_session_snapshot(&app).await
}

// Validate the complete account before the remote page initializes its menus.
async fn live_session_snapshot<R: Runtime>(app: &AppHandle<R>) -> Result<serde_json::Value, String> {
    let session = app.state::<BackendSessionState>();
    let mut snapshot = session.desktop_snapshot().await;
    let token = snapshot["token"].as_str().ok_or("请先登录客户端")?.to_owned();
    let base = app.state::<AppConfigState>().backend_base_url().await;
    let client = BackendClient::new(base.clone());
    let profile = tokio::time::timeout(std::time::Duration::from_secs(20), client.get_current_user(&token))
        .await.map_err(|_| "获取网页账户信息超时，请检查网络后重试".to_owned())?
        .map_err(|e| e.to_string())?;
    if profile["id"].as_u64().is_none() || profile["id"] != snapshot["userId"] {
        return Err("登录账户信息不一致，请重新登录".to_owned());
    }
    let latest = session.desktop_snapshot().await;
    if latest["epoch"] != snapshot["epoch"] || latest["token"] != snapshot["token"] {
        return Err("登录状态已更新，请重新打开网页".to_owned());
    }
    let mut web_profile = serde_json::Map::new();
    for key in ["id", "username", "email", "user_email", "user_type", "userType", "role",
                "institution_id", "institutionId", "institution_name", "institutionName", "orgName",
                "login_method", "loginMethod"] {
        if let Some(value) = profile.get(key) { web_profile.insert(key.to_owned(), value.clone()); }
    }
    snapshot["profile"] = serde_json::Value::Object(web_profile);
    snapshot["backendBaseUrl"] = serde_json::json!(base);
    Ok(snapshot)
}

async fn live_initialization_script<R: Runtime>(app: &AppHandle<R>, path: &str) -> Result<String, String> {
    let snapshot = live_session_snapshot(app).await?;
    let origin = configured_web_base(app).await?;
    let seed_id = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .map_err(|e|e.to_string())?.as_nanos().to_string();
    let session_json = serde_json::to_string(&snapshot).map_err(|e|e.to_string())?;
    let origin_json = serde_json::to_string(&origin).map_err(|e|e.to_string())?;
    let seed_json = serde_json::to_string(&format!("mindsoul-bootstrap-{seed_id}")).map_err(|e|e.to_string())?;
    let apply = include_str!("../../../public/desktop-auth-session.js");
    let channel = include_str!("../../../public/desktop-channel.js");
    let lifecycle = build_mindsoul_initialization_script("", "", path);
    // Only the first document in this window consumes this snapshot. Later
    // documents use the current native session, so refresh/logout cannot revive it.
    Ok(format!("if(location.origin === {origin_json}) {{\n{channel}\n{apply}\nif(!sessionStorage.getItem({seed_json})) {{ sessionStorage.setItem({seed_json}, '1'); window.__mindsoulApplySession({session_json}); }}\n{lifecycle}\n}}"))
}

fn hide_main_window<R: Runtime>(app: &AppHandle<R>) {
    if let Some(main) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        let _ = main.hide();
    }
}

fn shared_window_size() -> (f64, f64) {
    (SHARED_WINDOW_WIDTH, SHARED_WINDOW_HEIGHT)
}

#[tauri::command]
pub async fn open_bci_web_window<R: Runtime>(
    app: AppHandle<R>,
    path: Option<String>,
) -> Result<(), String> {
    let target_path = resolve_bci_web_path(path.as_deref())?;
    let (width, height) = shared_window_size();

    if let Some(window) = app.get_webview_window(BCI_WEB_WINDOW_LABEL) {
        let target = window.url().map_err(|e|e.to_string())?.join(&format!("/{target_path}")).map_err(|e|e.to_string())?;
        window.navigate(target).map_err(|e|e.to_string())?;
        window.show().map_err(|error| error.to_string())?;
        window.set_focus().map_err(|error| error.to_string())?;
        return Ok(());
    }

    // bci-web 已放在 public/ 目录，Vite 会原样复制到 dist/，Tauri 嵌入后通过 App URL 即可访问
    let webview_url = WebviewUrl::App(target_path.into());

    let window = WebviewWindowBuilder::new(&app, BCI_WEB_WINDOW_LABEL, webview_url)
        .title(BCI_WEB_WINDOW_TITLE)
        .inner_size(width, height)
        .resizable(true)
        .build()
        .map_err(|error| error.to_string())?;
    let webview: &tauri::Webview<R> = window.as_ref();
    webview.set_auto_resize(true).map_err(|error| error.to_string())?;

    Ok(())
}

#[tauri::command]
pub async fn open_mindsoul_window<R: Runtime>(
    app: AppHandle<R>,
    url: Option<String>,
    auth_token: String,
    refresh_token: Option<String>,
) -> Result<(), String> {
    // 防止并发打开
    if MINDSOUL_OPENING.swap(true, Ordering::SeqCst) {
        return Ok(());
    }
    let rt = refresh_token.unwrap_or_default();
    let result = open_mindsoul_window_impl(&app, url, auth_token, rt).await;
    MINDSOUL_OPENING.store(false, Ordering::SeqCst);
    result
}

/// 让主窗口直接导航到 mindsoul.cn（替换主窗口内容）
#[tauri::command]
pub async fn open_mindsoul_in_main_window<R: Runtime>(
    app: AppHandle<R>,
    url: Option<String>,
    auth_token: String,
    refresh_token: Option<String>,
) -> Result<(), String> {
    // Use the same pre-initialized remote window for every entry point.
    open_mindsoul_window(app, url, auth_token, refresh_token).await
}

async fn open_mindsoul_window_impl<R: Runtime>(
    app: &AppHandle<R>,
    url: Option<String>,
    auth_token: String,
    refresh_token: String,
) -> Result<(), String> {
    let base = configured_web_base(&app).await?;
    let default_url = format!("{base}/dashboard");
    let target_url = resolve_remote_url(url.as_deref(), &default_url, "mindsoul")?;
    let target_url = fresh_navigation_url(&target_url, std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH).map_err(|e|e.to_string())?.as_nanos())?;
    if Url::parse(&target_url).map_err(|e|e.to_string())?.origin() != Url::parse(&base).map_err(|e|e.to_string())?.origin() {
        return Err("网页地址与登录服务不一致，请重新选择环境".to_owned());
    }
    let (width, height) = shared_window_size();
    let bci_web_path =
        resolve_bci_web_path(None).unwrap_or_else(|_| "bci-web/index.html".to_string());
    let _ = (auth_token, refresh_token);
    let initialization_script = live_initialization_script(app, &bci_web_path).await?;
    let parsed_url: Url = target_url
        .parse()
        .map_err(|error: url::ParseError| error.to_string())?;

    if let Some(window) = app.get_webview_window(MINDSOUL_WINDOW_LABEL) {
        if window.url().map_err(|e|e.to_string())?.origin() != parsed_url.origin() {
            return Err("网页窗口环境已变化，请关闭客户端后重新登录".to_owned());
        }
        let destination = serde_json::to_string(&target_url).map_err(|e|e.to_string())?;
        // Seed account data and navigate in ONE JavaScript evaluation. Never
        // navigate first and race an eval against the destination page scripts.
        window.eval(format!("{initialization_script}\nwindow.location.replace({destination});"))
            .map_err(|error| error.to_string())?;
        window.show().map_err(|error| error.to_string())?;
        window.set_focus().map_err(|error| error.to_string())?;
        hide_main_window(app);
        return Ok(());
    }

    let window =
        WebviewWindowBuilder::new(app, MINDSOUL_WINDOW_LABEL, WebviewUrl::External(parsed_url))
            .title(MINDSOUL_WINDOW_TITLE)
            .inner_size(width, height)
            .resizable(true)
            .initialization_script(initialization_script)
            .build()
            .map_err(|error| error.to_string())?;

    // 监听 mindsoul 窗口关闭事件，关闭后退出应用
    let app_handle = app.clone();
    window.on_window_event(move |event| {
        if let tauri::WindowEvent::CloseRequested { .. } = event {
            info!("MindSoul 窗口关闭，退出应用...");
            // 先清理子进程，再退出
            let sidecar_state = app_handle.state::<crate::python_sidecar::PythonSidecarState>();
            sidecar_state.shutdown();
            if let Some(main_window) = app_handle.get_webview_window(MAIN_WINDOW_LABEL) {
                let _ = main_window.close();
            }
            app_handle.exit(0);
        }
    });

    hide_main_window(app);
    Ok(())
}

/// Open the authoritative platform task with the same device bridge and account.
#[tauri::command]
pub async fn open_platform_task<R: Runtime>(app: AppHandle<R>, task: String) -> Result<(), String> {
    let route = match task.as_str() {
        "mi" => "/dashboard/bci-tasks/mi-bci",
        "eeg-text" => "/dashboard/bci-tasks/eeg-text",
        "eeg-image" => "/dashboard/bci-tasks/eeg-image",
        "attention" => "/dashboard/bci-tasks/attention",
        "typing" => "/dashboard/bci-tasks/ssvep",
        "emotion" => "/dashboard/bci-tasks/emotion-recognition",
        "exoskeleton" => "/dashboard/bci-tasks/exoskeleton",
        "humanoid" => "/dashboard/bci-tasks/humanoid",
        "seizure" => "/dashboard/bci-tasks/seizure-detection",
        "content" => "/dashboard/bci-tasks/content-prediction",
        "meg-eeg" => "/dashboard/eeg-signals/offline/meg-eeg-training",
        "eeg-fmri" => "/dashboard/bci-tasks/eeg-fmri-prediction",
        _ => return Err("未知平台任务".to_string()),
    };
    let session = app.state::<BackendSessionState>();
    let token = session.auth_token().await.ok_or("请先登录平台账户")?;
    let refresh = session.refresh_token().await;
    let base = configured_web_base(&app).await?;
    open_mindsoul_window(app, Some(format!("{base}{route}?channel=full")), token, refresh).await
}

/// 从 MindSoul 窗口退出登录：清除 token、隐藏 mindsoul 窗口、恢复主窗口到登录页
#[tauri::command]
pub async fn logout_from_mindsoul<R: Runtime>(app: AppHandle<R>) -> Result<(), String> {
    info!("从 MindSoul 窗口退出登录");
    app.state::<BackendSessionState>().clear().await;
    if let Some(window) = app.get_webview_window(BCI_WEB_WINDOW_LABEL) { let _ = window.hide(); }
    // 隐藏 mindsoul 窗口（不关闭，避免触发 CloseRequested 导致进程退出）
    if let Some(window) = app.get_webview_window(MINDSOUL_WINDOW_LABEL) {
        let _ = window.hide();
    }
    // 在主窗口中清除 localStorage 并 reload（最可靠的方式回到登录页）
    if let Some(main) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        let _ = main
            .eval("window.localStorage.removeItem('bci-auth-session'); window.location.reload();");
        let _ = main.show();
        let _ = main.set_focus();
    }
    Ok(())
}

fn resolve_bci_web_path(candidate: Option<&str>) -> Result<String, String> {
    let trimmed = candidate.unwrap_or("bci-web/index.html").trim();
    if trimmed.is_empty() {
        return Ok("bci-web/index.html".to_string());
    }
    if trimmed.contains("://") {
        return Err("bci-web local path must not be an external url".to_string());
    }
    Ok(trimmed.to_string())
}

fn resolve_remote_url(
    candidate: Option<&str>,
    default_url: &str,
    label: &str,
) -> Result<String, String> {
    let trimmed = candidate.unwrap_or(default_url).trim();
    if trimmed.is_empty() {
        return Ok(default_url.to_string());
    }

    let parsed = url::Url::parse(trimmed).map_err(|error| error.to_string())?;
    match parsed.scheme() {
        "http" | "https" => Ok(parsed.to_string()),
        _ => Err(format!("{label} url must use http or https")),
    }
}

// A unique navigation request avoids reusing a cached HTML entry when the
// maintained website is reopened. Script/asset versioning stays with the site.
fn fresh_navigation_url(target: &str, nonce: u128) -> Result<String, String> {
    let mut parsed = Url::parse(target).map_err(|error| error.to_string())?;
    let pairs: Vec<(String, String)> = parsed.query_pairs()
        .filter(|(key, _)| key != "_desktop_open")
        .map(|(key, value)| (key.into_owned(), value.into_owned())).collect();
    parsed.set_query(None);
    parsed.query_pairs_mut().extend_pairs(pairs)
        .append_pair("_desktop_open", &nonce.to_string());
    Ok(parsed.to_string())
}

fn build_mindsoul_initialization_script(
    auth_token: &str,
    refresh_token: &str,
    bci_web_path: &str,
) -> String {
    let _ = (auth_token, refresh_token); // credentials must never be embedded in a reusable script
    let path_json = serde_json::to_string(bci_web_path).expect("serialize local entry path");
    let lifecycle = include_str!("../../../public/desktop-auth-lifecycle.js");
    let entry = include_str!("../../../public/bci-web-entry.js");
    let usage_bridge = include_str!("../../../public/platform-usage.js");
    format!("window.__bciWebEntryPath = {path_json};\n{lifecycle}\n{usage_bridge}\n{entry}")
}

#[cfg(test)]
mod tests {
    use super::{
        build_mindsoul_initialization_script, default_mindsoul_url, resolve_bci_web_path,
        resolve_remote_url, fresh_navigation_url,
    };

    #[test]
    fn reopening_site_uses_a_fresh_request_and_preserves_route() {
        let first = fresh_navigation_url("https://mindsoul.cn/dashboard?task=mi#section", 101).unwrap();
        let second = fresh_navigation_url(&first, 102).unwrap();
        assert_ne!(first, second);
        let parsed = url::Url::parse(&second).unwrap();
        assert_eq!(parsed.origin().ascii_serialization(), "https://mindsoul.cn");
        assert_eq!(parsed.path(), "/dashboard");
        assert_eq!(parsed.fragment(), Some("section"));
        assert_eq!(parsed.query_pairs().filter(|(key, _)| key == "_desktop_open").count(), 1);
        assert!(parsed.query_pairs().any(|(key, value)| key == "task" && value == "mi"));
    }

    #[test]
    fn uses_default_path_when_missing() {
        assert_eq!(resolve_bci_web_path(None).unwrap(), "bci-web/index.html");
    }

    #[test]
    fn rejects_external_urls_for_bci_web_path() {
        let error = resolve_bci_web_path(Some("http://127.0.0.1:8081/bci-web/")).unwrap_err();
        assert!(error.contains("must not be an external url"));
    }

    #[test]
    fn accepts_local_bci_web_path_with_query() {
        assert_eq!(
            resolve_bci_web_path(Some("bci-web/index.html?authToken=jwt")).unwrap(),
            "bci-web/index.html?authToken=jwt"
        );
    }

    #[test]
    fn resolves_default_remote_url_when_candidate_is_blank() {
        assert_eq!(
            resolve_remote_url(Some("   "), default_mindsoul_url(), "mindsoul").unwrap(),
            default_mindsoul_url()
        );
    }

    #[test]
    fn builds_mindsoul_initialization_script_with_auth_token() {
        let script =
            build_mindsoul_initialization_script("jwt-token", "rt-token", "bci-web/index.html");
        assert!(!script.contains("jwt-token"));
        assert!(!script.contains("rt-token"));
        assert!(script.contains("desktop_web_session"));
        assert!(script.contains("bci-web-entry"));
        assert!(script.contains("open_bci_web_window"));
        assert!(script.contains("attachShadow"));
        assert!(!script.contains("bci-inject-root"));
        assert!(!script.contains("mindsoul-eeg"));
        assert!(!script.contains("history.pushState"));
    }

    #[test]
    fn credentials_are_not_captured_by_initialization_script() {
        let script = build_mindsoul_initialization_script("SECRET_JWT", "SECRET_REFRESH", "bci-web/index.html");
        assert!(!script.contains("SECRET_JWT"));
        assert!(!script.contains("SECRET_REFRESH"));
    }
}
