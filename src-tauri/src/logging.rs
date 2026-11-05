use std::{path::PathBuf, sync::OnceLock};
use chrono::Local;
use tracing_appender::rolling::{RollingFileAppender, Rotation};
use tracing_subscriber::{fmt, prelude::*, EnvFilter};

static STARTUP_LOG_TIMESTAMP: OnceLock<String> = OnceLock::new();

pub struct LoggerConfig {
    pub log_dir: PathBuf,
    pub log_file_prefix: String,
    pub max_log_files: usize,
}

impl Default for LoggerConfig {
    fn default() -> Self {
        // 日志目录优先级：exe 同级 logs > 用户目录
        let log_dir = std::env::current_exe()
            .ok()
            .and_then(|exe| exe.parent().map(|p| p.to_path_buf()))
            .map(|dir| dir.join("logs"))
            .filter(|dir| {
                // 尝试创建目录，如果成功则使用
                std::fs::create_dir_all(dir).is_ok()
            })
            .unwrap_or_else(|| {
                // 回退到用户目录
                let home = std::env::var("HOME")
                    .or_else(|_| std::env::var("USERPROFILE"))
                    .unwrap_or_else(|_| ".".to_string());
                PathBuf::from(home)
                    .join("Library")
                    .join("Application Support")
                    .join("bci-desktop")
                    .join("logs")
            });

        Self {
            log_dir,
            log_file_prefix: "bci-core".to_string(),
            max_log_files: 30,
        }
    }
}

pub fn init_logger(config: LoggerConfig) -> Result<(), Box<dyn std::error::Error>> {
    // 确保日志目录存在
    std::fs::create_dir_all(&config.log_dir)?;

    // 使用启动时固定的日志文件名，不按日期滚动
    let log_file_name = current_log_file_name(&config.log_file_prefix);
    let file_appender =
        RollingFileAppender::new(Rotation::NEVER, &config.log_dir, log_file_name);

    // 创建环境过滤器，可通过 RUST_LOG 环境变量覆盖
    let env_filter = EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info"));

    // 文件层 - 输出到日志文件，不带颜色
    let file_layer = fmt::layer()
        .with_writer(file_appender)
        .with_ansi(false)
        .with_target(true)
        .with_thread_ids(true)
        .with_file(true)
        .with_line_number(true);

    // 控制台层 - 输出到控制台，带颜色
    let console_layer = fmt::layer()
        .with_writer(std::io::stdout)
        .with_target(true)
        .with_thread_ids(false)
        .with_file(false)
        .with_line_number(false);

    // 配置订阅者，同时输出到文件和控制台
    tracing_subscriber::registry()
        .with(env_filter)
        .with(file_layer)
        .with(console_layer)
        .init();

    tracing::info!(
        log_dir = %config.log_dir.display(),
        "日志系统初始化完成"
    );

    Ok(())
}

pub fn log_dir() -> PathBuf {
    let config = LoggerConfig::default();
    config.log_dir
}

pub fn dated_log_file_name(log_file_prefix: &str, date_str: &str) -> String {
    format!("{}.{}.log", log_file_prefix, date_str)
}

fn startup_log_timestamp() -> &'static str {
    STARTUP_LOG_TIMESTAMP
        .get_or_init(|| Local::now().format("%Y-%m-%d-%H-%M").to_string())
        .as_str()
}

pub fn current_log_file_name(log_file_prefix: &str) -> String {
    dated_log_file_name(log_file_prefix, startup_log_timestamp())
}

pub fn current_log_file_path(log_dir: &std::path::Path, log_file_prefix: &str) -> PathBuf {
    log_dir.join(current_log_file_name(log_file_prefix))
}

pub fn find_latest_log_file(log_dir: &std::path::Path, log_file_prefix: &str) -> Option<PathBuf> {
    let new_prefix = format!("{}.", log_file_prefix);
    let new_suffix = ".log";
    let legacy_dash_prefix = format!("{}-", log_file_prefix);
    let legacy_prefix = format!("{}.log.", log_file_prefix);
    let mut candidates = std::fs::read_dir(log_dir)
        .ok()?
        .filter_map(|entry| entry.ok())
        .map(|entry| entry.path())
        .filter(|path| {
            path.file_name()
                .and_then(|name| name.to_str())
                .map(|name| {
                    (name.starts_with(&new_prefix) && name.ends_with(new_suffix))
                        || (name.starts_with(&legacy_dash_prefix) && name.ends_with(new_suffix))
                        || name.starts_with(&legacy_prefix)
                })
                .unwrap_or(false)
        })
        .collect::<Vec<_>>();
    candidates.sort();
    candidates.pop()
}

/// 截断字符串到指定长度，超过时添加省略号
pub fn truncate_string(s: &str, max_len: usize) -> String {
    if s.len() <= max_len {
        s.to_string()
    } else {
        // max_len is a byte budget. Cutting inside a Chinese character or emoji
        // panics and can stop the thread that receives sidecar responses.
        let mut end = max_len;
        while !s.is_char_boundary(end) {
            end -= 1;
        }
        format!("{}...", &s[..end])
    }
}

/// 格式化 payload，限制长度避免刷爆日志
pub fn format_payload(payload: &serde_json::Value) -> String {
    let s = payload.to_string();
    truncate_string(&s, 400)
}

#[cfg(test)]
mod tests {
    use super::{dated_log_file_name, find_latest_log_file, truncate_string};
    use std::fs;

    #[test]
    fn truncation_handles_every_utf8_byte_boundary() {
        let text = "DEBUG: 设备离线回放（测试）🧠 EEG";
        for limit in 0..text.len() {
            let result = truncate_string(text, limit);
            let prefix = result.strip_suffix("...").expect("truncated suffix");
            assert!(prefix.len() <= limit);
            assert!(text.starts_with(prefix));
        }
        assert_eq!(truncate_string(text, text.len()), text);
        assert_eq!(truncate_string("abcdef", 3), "abc...");
    }

    #[test]
    fn builds_dated_log_file_name_with_shared_format() {
        assert_eq!(
            dated_log_file_name("bci-core", "2026-05-07-14-23"),
            "bci-core.2026-05-07-14-23.log"
        );
    }

    #[test]
    fn finds_latest_log_file_by_prefix_and_date_suffix() {
        let temp_dir = std::env::temp_dir().join(format!(
            "bci-desktop-log-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(&temp_dir).unwrap();
        fs::write(temp_dir.join("bci-core.2026-05-06-09-30.log"), "a").unwrap();
        fs::write(temp_dir.join("bci-core.2026-05-07-14-23.log"), "b").unwrap();
        fs::write(temp_dir.join("bci-py.2026-05-07-14-23.log"), "c").unwrap();

        let latest = find_latest_log_file(&temp_dir, "bci-core").unwrap();

        assert_eq!(
            latest.file_name().and_then(|name| name.to_str()),
            Some("bci-core.2026-05-07-14-23.log")
        );

        let _ = fs::remove_dir_all(&temp_dir);
    }
}
