use crate::backend::api::BackendSessionState;
use serde::Deserialize;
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
    let target_url = resolve_remote_url(url.as_deref(), default_mindsoul_url(), "mindsoul")?;
    let bci_web_path =
        resolve_bci_web_path(None).unwrap_or_else(|_| "bci-web/index.html".to_string());
    let rt = refresh_token.unwrap_or_default();
    let initialization_script =
        build_mindsoul_initialization_script(&auth_token, &rt, &bci_web_path);
    let parsed_url = target_url
        .parse()
        .map_err(|error: url::ParseError| error.to_string())?;

    if let Some(window) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        window
            .navigate(parsed_url)
            .map_err(|error| error.to_string())?;
        window
            .eval(&initialization_script)
            .map_err(|error| error.to_string())?;
        return Ok(());
    }

    Err("主窗口不存在".to_string())
}

async fn open_mindsoul_window_impl<R: Runtime>(
    app: &AppHandle<R>,
    url: Option<String>,
    auth_token: String,
    refresh_token: String,
) -> Result<(), String> {
    let target_url = resolve_remote_url(url.as_deref(), default_mindsoul_url(), "mindsoul")?;
    let (width, height) = shared_window_size();
    let bci_web_path =
        resolve_bci_web_path(None).unwrap_or_else(|_| "bci-web/index.html".to_string());
    let initialization_script =
        build_mindsoul_initialization_script(&auth_token, &refresh_token, &bci_web_path);
    let parsed_url = target_url
        .parse()
        .map_err(|error: url::ParseError| error.to_string())?;

    if let Some(window) = app.get_webview_window(MINDSOUL_WINDOW_LABEL) {
        window
            .navigate(parsed_url)
            .map_err(|error| error.to_string())?;
        window
            .eval(initialization_script)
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

/// 从 MindSoul 窗口退出登录：清除 token、隐藏 mindsoul 窗口、恢复主窗口到登录页
#[tauri::command]
pub async fn logout_from_mindsoul<R: Runtime>(app: AppHandle<R>) -> Result<(), String> {
    info!("从 MindSoul 窗口退出登录");
    app.state::<BackendSessionState>().clear().await;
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

fn build_mindsoul_initialization_script(
    auth_token: &str,
    refresh_token: &str,
    bci_web_path: &str,
) -> String {
    let auth_token_json = serde_json::to_string(auth_token)
        .expect("serializing auth token for initialization script should not fail");
    let refresh_token_json = serde_json::to_string(refresh_token)
        .expect("serializing refresh token for initialization script should not fail");
    // Preserve the live website; add only its isolated bottom-right launcher.
    let path_json = serde_json::to_string(bci_web_path)
        .expect("serializing BCI Web entry path should not fail");
    let entry = include_str!("../../../public/bci-web-entry.js");
    format!(
        "window.localStorage.setItem('authToken', {auth_token_json});\nwindow.localStorage.setItem('refreshToken', {refresh_token_json});\nwindow.__bciWebEntryPath = {path_json};\n{entry}"
    )
}

#[cfg(test)]
mod tests {
    use super::{
        build_mindsoul_initialization_script, default_mindsoul_url, resolve_bci_web_path,
        resolve_remote_url,
    };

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
        assert!(script.contains("localStorage.setItem('authToken', \"jwt-token\")"));
        assert!(script.contains("localStorage.setItem('refreshToken', \"rt-token\")"));
        assert!(script.contains("bci-web-entry"));
        assert!(script.contains("open_bci_web_window"));
        assert!(script.contains("attachShadow"));
        assert!(!script.contains("bci-inject-root"));
        assert!(!script.contains("mindsoul-eeg"));
        assert!(!script.contains("history.pushState"));
    }

    #[test]
    fn escapes_mindsoul_initialization_script_token_content() {
        let script =
            build_mindsoul_initialization_script("a'b\"c\\d", "r't\"q\\e", "bci-web/index.html");
        assert!(script.contains("localStorage.setItem('authToken', \"a'b\\\"c\\\\d\")"));
        assert!(script.contains("localStorage.setItem('refreshToken', \"r't\\\"q\\\\e\")"));
    }
}
