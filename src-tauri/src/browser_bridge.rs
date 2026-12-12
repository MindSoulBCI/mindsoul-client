//! Authenticated loopback transport for the optional Chrome / Edge extension.
use tower_http::cors::CorsLayer;
use crate::backend::{
    api::{AppConfigState, BackendSessionState},
    client::BackendClient,
};
use axum::{
    extract::{DefaultBodyLimit, State},
    http::{HeaderMap, StatusCode, HeaderValue, Method, header::{AUTHORIZATION,CONTENT_TYPE}},
    routing::post,
    Json, Router,
};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, VecDeque},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tauri::{AppHandle, Listener, Manager, Runtime};

struct Bridge<R: Runtime> {
    app: AppHandle<R>,
    events: Mutex<(u64, VecDeque<(u64, u64, Value)>)>,
    tokens: Mutex<HashMap<String, (u64, Instant)>>,
}
type Failure = (StatusCode, String);
async fn authorize<R: Runtime>(state: &Bridge<R>, headers: &HeaderMap) -> Result<u64, Failure> {
    if let Some(origin)=headers.get("origin").and_then(|v|v.to_str().ok()){if !matches!(origin,"https://mindsoul.cn"|"http://localhost:3012"|"http://127.0.0.1:3012")&&!origin.starts_with("chrome-extension://"){return Err((StatusCode::FORBIDDEN,"Untrusted origin".into()));}}
    let host = headers
        .get("host")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if !matches!(host, "127.0.0.1:18765" | "localhost:18765") {
        return Err((StatusCode::FORBIDDEN, "Invalid host".into()));
    }
    let page = headers.get("x-mindsoul-page-origin").or_else(|| headers.get("origin")).and_then(|v|v.to_str().ok());
    if let Some(page) = page {
        if let Some(origin) = headers.get("origin").and_then(|v|v.to_str().ok()) {
            if !origin.starts_with("chrome-extension://") && page != origin {
                return Err((StatusCode::FORBIDDEN,"网页环境来源不一致".into()));
            }
        }
        let backend = state.app.state::<AppConfigState>().backend_base_url().await;
        let backend_url = url::Url::parse(&backend).map_err(|_|(StatusCode::FORBIDDEN,"客户端服务地址无效".into()))?;
        let local_backend = matches!(backend_url.host_str(),Some("localhost"|"127.0.0.1"|"::1"));
        let local_page = matches!(page,"http://localhost:3012"|"http://127.0.0.1:3012");
        if (page == "https://mindsoul.cn" && local_backend) || (local_page && !local_backend) {
            return Err((StatusCode::FORBIDDEN,"客户端和网页连接了不同环境，请在两端选择相同服务并登录同一账户".into()));
        }
    }
    let token = headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.strip_prefix("Bearer "))
        .filter(|s| !s.is_empty())
        .ok_or((StatusCode::UNAUTHORIZED, "请先登录网页与客户端".into()))?;
    let session = state.app.state::<BackendSessionState>();
    let user = session
        .current_user_id()
        .await
        .ok_or((StatusCode::UNAUTHORIZED, "客户端尚未登录".into()))?;
    if session.auth_token().await.as_deref() == Some(token) {
        return Ok(user);
    }
    {
        let cache = state
            .tokens
            .lock()
            .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, "bridge lock".into()))?;
        if cache
            .get(token)
            .map(|(id, at)| *id == user && at.elapsed() < Duration::from_secs(60))
            .unwrap_or(false)
        {
            return Ok(user);
        }
    }
    let base = state.app.state::<AppConfigState>().backend_base_url().await;
    let profile = BackendClient::new(base)
        .get_current_user(token)
        .await
        .map_err(|_| (StatusCode::UNAUTHORIZED, "网页登录已失效".into()))?;
    if profile["id"].as_u64() != Some(user) {
        return Err((StatusCode::FORBIDDEN, "网页与客户端需使用同一账户".into()));
    }
    let mut cache = state
        .tokens
        .lock()
        .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, "bridge lock".into()))?;
    if cache.len() > 32 {
        cache.clear();
    }
    cache.insert(token.to_string(), (user, Instant::now()));
    Ok(user)
}
async fn invoke<R: Runtime>(
    State(state): State<Arc<Bridge<R>>>,
    headers: HeaderMap,
    Json(body): Json<Value>,
) -> Result<Json<Value>, Failure> {
    authorize(&state, &headers).await?;
    let app = state.app.clone();
    let args = &body["args"];
    let result: Result<Value, String> = match body["command"].as_str().unwrap_or("") {
        "protocol_request" => {
            let message = serde_json::from_value(args["message"].clone())
                .map_err(|_| (StatusCode::BAD_REQUEST, "Invalid message".into()))?;
            let response = crate::commands::protocol::protocol_request(
                app.clone(),
                app.state::<crate::commands::session::SessionState>(),
                app.state::<crate::python_sidecar::PythonSidecarState>(),
                message,
            )
            .await;
            response.and_then(|v| serde_json::to_value(v).map_err(|e| e.to_string()))
        }
        "prepare_model_usage" => crate::model_usage::prepare_model_usage(app, args["taskType"].as_str().unwrap_or("").to_string()).await,
        "set_task_usage_mode" => crate::model_usage::set_task_usage_mode(app, args["taskType"].as_str().unwrap_or("").to_string(), args["usageMode"].as_str().unwrap_or("").to_string()).await,
        "predict_text_sample" => match args["index"].as_u64().filter(|n|*n<=u32::MAX as u64) {Some(index)=>crate::model_usage::predict_text_sample(index as u32).await,None=>Err("无效样例编号".into())},
        "retry_model_usage" => crate::model_usage::retry_model_usage(app).await,
        "report_model_usage" => {
            crate::model_usage::report_model_usage(app, args["usage"].clone()).await
        }
        _ => Err("浏览器桥不允许此命令；请在客户端执行设备配置".into()),
    };
    result
        .map(|data| Json(json!({"ok":true,"data":data})))
        .map_err(|message| (StatusCode::BAD_REQUEST, message))
}
async fn events<R: Runtime>(
    State(state): State<Arc<Bridge<R>>>,
    headers: HeaderMap,
    Json(body): Json<Value>,
) -> Result<Json<Value>, Failure> {
    let user = authorize(&state, &headers).await?;
    let since = body["since"].as_u64().unwrap_or(0);
    let events = state
        .events
        .lock()
        .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, "bridge lock".into()))?;
    let rows: Vec<Value> = events
        .1
        .iter()
        .filter(|(seq, id, _)| *seq > since && *id == user)
        .map(|(_, _, v)| v.clone())
        .collect();
    Ok(Json(json!({"seq":events.0,"events":rows})))
}
pub fn start<R: Runtime>(app: AppHandle<R>) {
    let state = Arc::new(Bridge {
        app: app.clone(),
        events: Mutex::new((0, VecDeque::new())),
        tokens: Mutex::new(HashMap::new()),
    });
    for name in ["protocol_message", "brain_token_usage"] {
        let state = state.clone();
        let app = app.clone();
        app.clone().listen(name, move |event| {
            if let Ok(payload) = serde_json::from_str::<Value>(event.payload()) {
                let state = state.clone();
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    let user = app
                        .state::<BackendSessionState>()
                        .current_user_id()
                        .await
                        .unwrap_or(0);
                    if let Ok(mut events) = state.events.lock() {
                        events.0 += 1;
                        let seq = events.0;
                        events.1.push_back((
                            seq,
                            user,
                            json!({"eventName":name,"payload":payload}),
                        ));
                        while events.1.len() > 100 {
                            events.1.pop_front();
                        }
                    };
                });
            }
        });
    }
    tauri::async_runtime::spawn(async move {
        let router = Router::new()
            .route("/invoke", post(invoke::<R>))
            .route("/events", post(events::<R>))
            .layer(CorsLayer::new().allow_origin([HeaderValue::from_static("https://mindsoul.cn"),HeaderValue::from_static("http://localhost:3012"),HeaderValue::from_static("http://127.0.0.1:3012")]).allow_methods([Method::POST]).allow_headers([AUTHORIZATION,CONTENT_TYPE, axum::http::HeaderName::from_static("x-mindsoul-page-origin")]).allow_private_network(true))
            .layer(DefaultBodyLimit::max(1024 * 1024))
            .with_state(state);
        match tokio::net::TcpListener::bind("127.0.0.1:18765").await {
            Ok(listener) => {
                if let Err(error) = axum::serve(listener, router).await {
                    tracing::error!("browser bridge: {error}");
                }
            }
            Err(error) => tracing::error!("浏览器桥启动失败（18765）: {error}"),
        }
    });
}
