//! Authenticated, synchronous BrainToken settlement. Never fabricates a billing receipt.
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager, Runtime};
use tokio::sync::Mutex;
use std::{collections::HashMap,time::Duration};

#[derive(Default)]
pub struct ModelUsageState { receipts: Mutex<HashMap<String,Value>>, pending: Mutex<HashMap<String,Value>>, settlement: Mutex<()> }
fn valid_task(task:&str)->bool {
    matches!(task,"MI"|"SSVEP"|"ATTENTION"|"EEG_TEXT"|"EEG_IMAGE"|"EMOTION"|"HUMANOID"|"EXOSKELETON"|"EEG_FMRI"|"MEG_EEG"|"SEIZURE"|"CONTENT")
}
pub fn request_task(path:&str,payload:&Value)->String {
    payload["usageTask"].as_str().or(payload["taskType"].as_str()).filter(|t|valid_task(t))
        .unwrap_or(if path.contains("attention"){"ATTENTION"}else if path.contains("ssvep")||path=="/bci/classification/run"{"SSVEP"}else{"MI"}).to_string()
}
pub async fn mode<R:Runtime>(_app:&AppHandle<R>,_task:&str)->String {"meter".into()}
async fn account_post<R:Runtime>(app:&AppHandle<R>,path:&str,body:Value,expected:Option<u64>)->Result<Value,String>{
    let (account,token)=app.state::<crate::backend::api::BackendSessionState>().metering_auth().await.ok_or("请先登录")?;
    if expected.is_some() && expected!=Some(account){return Err("账户已切换，请重新运行任务".into());}
    let base=app.state::<crate::backend::api::AppConfigState>().backend_base_url().await;
    let base=base.trim_end_matches('/');let base=base.strip_suffix("/api").unwrap_or(base);
    let response=reqwest::Client::builder().timeout(Duration::from_secs(20)).build().map_err(|e|e.to_string())?
        .post(format!("{base}/api/brain-token/{path}")).bearer_auth(token).json(&body).send().await.map_err(|_|format!("Token 服务连接失败（{path}），请检查网络及后端地址"))?;
    let status=response.status();
    let result:Value=response.json().await.map_err(|_|format!("Token 接口 {path} 返回 HTTP {}，响应不是有效 JSON",status.as_u16()))?;
    if !status.is_success()||result["code"]!=200 {
        let message=result["message"].as_str().or(result["msg"].as_str()).unwrap_or("Token 结算失败");
        let id=body["requestId"].as_str().unwrap_or("preflight");
        tracing::warn!(endpoint=path,http_status=status.as_u16(),api_code=%result["code"],request_id=id,"BrainToken API rejected request");
        return Err(format!("Token {path} 失败：HTTP {} / code {}；{}；请求编号 {}",status.as_u16(),result["code"],message,id));
    }
    Ok(result["data"].clone())
}
pub async fn preflight<R:Runtime>(app:&AppHandle<R>)->Result<(),String>{
    let account=app.state::<crate::backend::api::BackendSessionState>().current_user_id().await.ok_or("请先登录")?;
    let prefix=format!("{account}:");
    if app.state::<ModelUsageState>().pending.lock().await.keys().any(|k|k.starts_with(&prefix)){
        return Err("有消费结果尚未确认，请先点击重新检查服务，按原请求编号重试；不要重复运行模型".into());
    }
    let wallet=account_post(app,"wallet",json!({}),None).await?;
    match wallet.get("billingEnabled") {
        Some(Value::Bool(true)) => {},
        Some(Value::Bool(false)) => return Err("服务器未启用 BrainToken 消费。请在后端启用 brain-token.billing-enabled 并重启服务，再运行 19-check-online-token.cmd 检查".into()),
        _ => return Err("Token 钱包响应缺少有效 billingEnabled 字段，请检查后端版本与 API 路由；尚未调用模型或扣费".into()),
    }
    if wallet["balance"].as_i64().unwrap_or(0)<=0{return Err("BrainToken 余额不足".into());}
    Ok(())
}
#[tauri::command]
pub async fn prepare_model_usage<R:Runtime>(app:AppHandle<R>,task_type:String)->Result<Value,String>{
    if !valid_task(&task_type){return Err("不支持的任务".into());}
    preflight(&app).await?;Ok(json!({"usageMode":"meter","billingEnabled":true}))
}
#[tauri::command]
pub async fn set_task_usage_mode<R:Runtime>(app:AppHandle<R>,task_type:String,usage_mode:String)->Result<Value,String>{
    if !valid_task(&task_type)||usage_mode!="meter"{return Err("正式服务仅支持正常 Token 消费".into());}
    prepare_model_usage(app,task_type).await
}
#[tauri::command]
pub async fn retry_model_usage<R:Runtime>(app:AppHandle<R>)->Result<Value,String>{
    let account=app.state::<crate::backend::api::BackendSessionState>().current_user_id().await.ok_or("请先登录")?;
    let prefix=format!("{account}:");
    let items:Vec<Value>=app.state::<ModelUsageState>().pending.lock().await.iter().filter(|(k,_)|k.starts_with(&prefix)).map(|(_,v)|v.clone()).collect();
    if items.is_empty(){preflight(&app).await?;}
    let mut count=0;
    for usage in items { settle(&app,&usage).await?;count+=1; }
    Ok(json!({"settled":true,"retried":count,"message":"服务检查完成，待确认请求已按原编号重试"}))
}
pub async fn settle<R:Runtime>(app:&AppHandle<R>,usage:&Value)->Result<Value,String>{
    let account=app.state::<crate::backend::api::BackendSessionState>().current_user_id().await.ok_or("请先登录")?;
    let id=usage["requestId"].as_str().filter(|s|!s.is_empty()).ok_or("缺少用量请求编号")?;
    let key=format!("{account}:{id}");
    let state=app.state::<ModelUsageState>();
    let _guard=state.settlement.lock().await;
    if let Some(receipt)=state.receipts.lock().await.get(&key).cloned(){return Ok(receipt);}
    {
        let mut pending=state.pending.lock().await;
        if let Some(original)=pending.get(&key){
            if original!=usage{return Err("同一请求编号不能更换用量参数".into());}
        }else if pending.keys().any(|k|k.starts_with(&format!("{account}:"))){
            return Err("有消费结果未确认，请先按原请求编号重试".into());
        }
        if pending.len()>=128 && !pending.contains_key(&key){return Err("待确认消费请求过多，请先重新检查 Token 服务".into());}
        pending.insert(key.clone(),usage.clone());
    }
    let result=account_post(app,"model-usage",usage.clone(),Some(account)).await;
    let receipt=match result {
        Ok(receipt)=>receipt,
        Err(message)=>{
            let _=app.emit("brain_token_usage",json!({"task_type":usage["taskType"],"usage_mode":"meter","brain_token_usage":{"available":false,"message":message}}));
            return Err(format!("{message}；请求编号 {id}；消费未确认，请勿反复运行模型；可重新检查服务并按原编号重试"));
        }
    };
    let b=&receipt["brain_token_billing"];
    if b["billingEnabled"]!=true||!(b["applied"]==true||b["idempotent"]==true||b["mode"]=="no_billable_usage"){
        return Err("Token 结算未确认".into());
    }
    {
        let mut cache=state.receipts.lock().await;
        if cache.len()>1000{cache.clear();}
        cache.insert(key.clone(),receipt.clone());
    }
    state.pending.lock().await.remove(&key);
    if app.state::<crate::backend::api::BackendSessionState>().current_user_id().await==Some(account){
        let _=app.emit("brain_token_usage",receipt.clone());
    }
    Ok(receipt)
}
pub async fn queue_usage<R:Runtime>(app:&AppHandle<R>,usage:&Value)->Result<Value,String>{settle(app,usage).await}
#[tauri::command]
pub async fn report_model_usage<R:Runtime>(app:AppHandle<R>,usage:Value)->Result<Value,String>{settle(&app,&usage).await}
pub async fn settle_recording<R:Runtime>(app:&AppHandle<R>,id:&str,task:&str,artifact:&Value,_selected:&str)->Result<Value,String>{
    let source=artifact["dataSource"].as_str().unwrap_or("live_eeg");
    let kind=if source.contains("simulat")||source.contains("synthetic"){"simulator"}else if source.contains("replay"){"offline_replay"}else{"live_eeg"};
    settle(app,&json!({"requestId":id,"taskType":task,"channelCount":artifact["channelCount"],"samplingRateHz":artifact["samplingRate"],"validSamples":artifact["sampleCount"],"sourceType":kind})).await
}
#[tauri::command]
pub async fn predict_text_sample(index:u32)->Result<Value,String>{
    let _=index;
    Err("请通过网页文字识别入口调用已接入 Token 结算的样例接口".into())
}
