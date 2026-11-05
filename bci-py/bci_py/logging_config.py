"""Logging configuration for BCI Python sidecar."""
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_STARTUP_LOG_TIMESTAMP = datetime.now().strftime("%Y-%m-%d-%H-%M")


def _get_default_log_dir() -> str:
    """获取默认日志目录.

    优先级：
    1. BCI_LOG_DIR 环境变量（由 Rust 传入）
    2. 可执行文件同级的 logs 目录
    3. 用户目录
    """
    # 1. 环境变量
    log_dir = os.environ.get('BCI_LOG_DIR')
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        return log_dir

    # 2. 可执行文件同级的 logs 目录
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后
        exe_dir = os.path.dirname(sys.executable)
        log_dir = os.path.join(exe_dir, 'logs')
        try:
            os.makedirs(log_dir, exist_ok=True)
            return log_dir
        except Exception:
            pass

    # 3. 用户目录
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA") or os.environ.get("USERPROFILE") or ".", "bci-desktop", "logs")
    else:
        home = os.environ.get("HOME") or "."
        return os.path.join(home, "Library", "Application Support", "bci-desktop", "logs")


def setup_logging(
    log_dir: Optional[str] = None,
    log_level: int = logging.INFO,
    log_file_prefix: str = "bci-py",
) -> None:
    """
    Setup logging with both file and console handlers.
    """
    import io
    if sys.platform == "win32":
        try:
            if hasattr(sys.stdout, 'buffer'):
                sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
            if hasattr(sys.stderr, 'buffer'):
                sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
        except Exception:
            pass

    if log_dir is None:
        log_dir = _get_default_log_dir()
    
    # 确保日志目录存在
    os.makedirs(log_dir, exist_ok=True)
    
    log_file = current_log_file_path(log_dir, log_file_prefix)
    
    # 配置根日志记录器
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    
    # 清除现有的处理器
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
    
    # 创建格式化器
    file_formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    console_formatter = logging.Formatter(
        '%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%H:%M:%S'
    )
    
    # 创建自定义处理器，确保每条日志后都刷新
    class FlushingFileHandler(logging.FileHandler):
        def emit(self, record):
            super().emit(record)
            self.flush()
    
    flushing_handler = FlushingFileHandler(log_file, encoding='utf-8')
    flushing_handler.setLevel(log_level)
    flushing_handler.setFormatter(file_formatter)
    root_logger.addHandler(flushing_handler)
    
    # 控制台处理器
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(log_level)
    console_handler.setFormatter(console_formatter)
    root_logger.addHandler(console_handler)
    
    logging.info(f"日志系统初始化完成，日志文件: {log_file}")


def dated_log_file_name(log_file_prefix: str, date_str: str) -> str:
    return f"{log_file_prefix}.{date_str}.log"


def current_log_file_path(log_dir: str, log_file_prefix: str) -> str:
    return os.path.join(log_dir, dated_log_file_name(log_file_prefix, _STARTUP_LOG_TIMESTAMP))


def _summarize_payload(value: Any, max_string_len: int, max_items: int) -> Any:
    if isinstance(value, dict):
        summary: dict[str, Any] = {}
        items = list(value.items())
        for index, (key, item) in enumerate(items):
            if index >= max_items:
                summary["__more_keys__"] = len(items) - max_items
                break
            summary[key] = _summarize_payload(item, max_string_len, max_items)
        return summary

    if isinstance(value, (list, tuple)):
        items = list(value)
        summary = [
            _summarize_payload(item, max_string_len, max_items)
            for item in items[:max_items]
        ]
        if len(items) > max_items:
            summary.append(f"... ({len(items) - max_items} more items)")
        return summary

    if isinstance(value, str):
        if len(value) <= max_string_len:
            return value
        return f"{value[:max_string_len]}... ({len(value)} chars)"

    return value


def truncate_payload(
    payload: dict,
    max_len: int = 400,
    max_string_len: int = 160,
    max_items: int = 8,
) -> str:
    """Summarize payload while preserving JSON structure."""
    summary = _summarize_payload(payload, max_string_len=max_string_len, max_items=max_items)
    text = json.dumps(summary, ensure_ascii=False)
    if len(text) <= max_len:
        return text
    return f"{text[:max_len]}... ({len(text)} chars)"


class PayloadTruncatingFilter(logging.Filter):
    """Filter that truncates payload in log records."""
    
    def __init__(self, max_len: int = 50):
        super().__init__()
        self.max_len = max_len
    
    def filter(self, record: logging.LogRecord) -> bool:
        # 如果消息包含 payload，截断它
        if hasattr(record, 'msg') and isinstance(record.msg, str):
            if 'payload' in record.msg.lower() or 'data' in record.msg.lower():
                # 简单截断消息
                if len(record.msg) > self.max_len:
                    record.msg = record.msg[:self.max_len] + "..."
        return True
