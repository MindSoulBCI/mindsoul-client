use std::{fs::{self, File}, io::{self, Write}, path::{Path, PathBuf}};
use serde::Deserialize;
use serde_json::{json, Value};
use tauri::{AppHandle, Manager, Runtime, WebviewWindow};
use zip::{write::SimpleFileOptions, ZipWriter};

#[derive(Deserialize)]
pub struct EegExportFile { name: String, contents: String }

fn local_window<R: Runtime>(window: &WebviewWindow<R>) -> Result<(), String> {
    if window.label() != "bci-web" { return Err("请在本地 Mindsoul 窗口导出".into()); }
    Ok(())
}
fn export_root<R: Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    let root=app.path().download_dir().map_err(|e|e.to_string())?.join("BCI").join("exports");
    fs::create_dir_all(&root).map_err(|e|e.to_string())?;
    Ok(root)
}
fn safe_name(name: &str) -> bool {
    !name.is_empty() && name.len() < 128 && !name.starts_with('.') &&
    name.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_')) &&
    ["csv", "json", "txt"].contains(&Path::new(name).extension().and_then(|s|s.to_str()).unwrap_or(""))
}
#[tauri::command]
pub async fn export_eeg_files<R: Runtime>(app: AppHandle<R>, window: WebviewWindow<R>, files: Vec<EegExportFile>) -> Result<Value, String> {
    local_window(&window)?;
    if files.is_empty() || files.len() > 5 || files.iter().any(|f| !safe_name(&f.name)) { return Err("导出文件名或数量无效".into()); }
    let size: usize=files.iter().map(|f|f.contents.len()).sum();
    if size>150*1024*1024 { return Err("导出内容过大，请使用完整 BDF 录制导出".into()); }
    let root=export_root(&app)?;
    let dir=root.join(format!("eeg-{}", chrono::Local::now().format("%Y%m%d-%H%M%S-%f")));
    fs::create_dir(&dir).map_err(|e|e.to_string())?;
    for file in files { fs::write(dir.join(file.name),file.contents).map_err(|e|e.to_string())?; }
    Ok(json!({"path":dir.to_string_lossy()}))
}
#[tauri::command]
pub async fn export_recording_bundle<R: Runtime>(app: AppHandle<R>, window: WebviewWindow<R>, file_path: String) -> Result<Value,String> {
    local_window(&window)?;
    let base=app.path().home_dir().map_err(|e|e.to_string())?.join("Downloads").join("BCI").join("recordings");
    let base=base.canonicalize().map_err(|e|e.to_string())?;
    let source=PathBuf::from(file_path).canonicalize().map_err(|e|e.to_string())?;
    if !source.starts_with(&base) || source.extension().and_then(|v|v.to_str())!=Some("bdf") { return Err("仅允许导出本客户端录制目录中的 BDF 文件".into()); }
    let output=export_root(&app)?.join(format!("recording-{}.zip",chrono::Local::now().format("%Y%m%d-%H%M%S-%f")));
    let result_path=output.clone();
    tauri::async_runtime::spawn_blocking(move || -> Result<(),String> {
        let mut zip=ZipWriter::new(File::create(&output).map_err(|e|e.to_string())?);
        let options=SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
        for path in [source.clone(),source.with_extension("jsonl"),source.with_extension("mapping.json"),source.with_extension("segment.json")] {
            if !path.exists() { continue; }
            let path=path.canonicalize().map_err(|e|e.to_string())?;
            if !path.starts_with(&base) { return Err("标记文件路径无效".into()); }
            let name=path.file_name().and_then(|v|v.to_str()).ok_or("文件名无效")?;
            zip.start_file(name,options).map_err(|e|e.to_string())?;
            io::copy(&mut File::open(&path).map_err(|e|e.to_string())?,&mut zip).map_err(|e|e.to_string())?;
        }
        zip.start_file("README.txt",options).map_err(|e|e.to_string())?;
        zip.write_all("BDF contains raw EEG and event annotations. JSONL retains full marker labels and software wall-clock timing. Mapping and segment JSON sidecars, when present, preserve hardware-to-electrode assignments. Keep these files together. Display filters do not alter recordings.\n".as_bytes()).map_err(|e|e.to_string())?;
        zip.finish().map_err(|e|e.to_string())?;
        Ok(())
    }).await.map_err(|e|e.to_string())??;
    Ok(json!({"path":result_path.to_string_lossy()}))
}
#[tauri::command]
pub fn open_eeg_export_folder<R: Runtime>(app: AppHandle<R>, window: WebviewWindow<R>) -> Result<(),String> {
    local_window(&window)?;
    let root=export_root(&app)?;
    #[cfg(target_os="windows")]
    std::process::Command::new("explorer.exe").arg(root).spawn().map_err(|e|e.to_string())?;
    #[cfg(not(target_os="windows"))]
    return Err(format!("导出目录：{}",root.display()));
    #[cfg(target_os="windows")]
    Ok(())
}
