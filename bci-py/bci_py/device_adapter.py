"""设备适配器 - 对接 EEG SDK 接口."""
import importlib
import os
import socket
import sys
import time
import threading
import logging
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from bci_py.contact_quality import contact_raw_report

# SDK 模块直接打包在可执行文件中，无需动态路径查找
_sdk_loaded = False
_sdk_load_lock = __import__('threading').Lock()


def _ensure_sdk_loaded():
    """确保 SDK 模块已加载."""
    global _sdk_loaded
    
    # 使用锁防止并发加载
    with _sdk_load_lock:
        if _sdk_loaded:
            return

        import logging
        logger = logging.getLogger(__name__)
        logger.info("_ensure_sdk_loaded: 开始加载 SDK")

        # PyInstaller 打包后，pyd 文件在 sys._MEIPASS 目录
        if hasattr(sys, '_MEIPASS'):
            logger.info(f"_ensure_sdk_loaded: sys._MEIPASS = {sys._MEIPASS}")
            # 添加打包目录到 Python 路径
            sys.path.insert(0, sys._MEIPASS)
        else:
            # 开发模式：添加 bci_py 目录到 Python 路径，以便找到 .pyd 文件
            bci_py_dir = str(Path(__file__).parent)
            if bci_py_dir not in sys.path:
                logger.info(f"_ensure_sdk_loaded: 开发模式，添加路径 {bci_py_dir}")
                sys.path.insert(0, bci_py_dir)

        # 预加载所有 SDK 模块
        for module_name in ['interface', 'eeg_acquisition', 'algorithm', 'preprocessing']:
            try:
                logger.info(f"_ensure_sdk_loaded: 开始加载模块 {module_name}")
                importlib.import_module(module_name)
                logger.info(f"_ensure_sdk_loaded: 模块 {module_name} 加载成功")
            except ImportError as e:
                logger.error(f"_ensure_sdk_loaded: 模块 {module_name} 加载失败: {e}")
            except Exception as e:
                logger.error(f"_ensure_sdk_loaded: 模块 {module_name} 加载异常: {type(e).__name__}: {e}")

        _sdk_loaded = True
        logger.info("_ensure_sdk_loaded: SDK 加载完成")


def _create_interface():
    """创建 Interface SDK 实例."""
    import logging
    logger = logging.getLogger(__name__)
    logger.info("_create_interface: 开始")

    # 检查是否使用模拟器模式
    sdk_mode = os.environ.get('BCI_SDK_MODE', '').lower()
    if sdk_mode == 'simulator':
        logger.info("_create_interface: 模拟器模式，加载 Python 模拟器")
        # 导入模拟器模块，确保 eeg_simulator 路径优先于 bci_py 中的 .pyd
        sim_dir = Path(__file__).parent.parent.parent / 'eeg_simulator'
        # 移除 bci_py 目录（含真实 .pyd），防止 import 找到 .pyd 而非 .py
        bci_py_dir = str(Path(__file__).parent)
        sys.path = [p for p in sys.path if p != bci_py_dir]
        if str(sim_dir) not in sys.path:
            sys.path.insert(0, str(sim_dir))
        # 清除可能已被加载的真实 interface 模块
        if 'interface' in sys.modules:
            del sys.modules['interface']
        module = importlib.import_module('interface')
        Interface = module.Interface
        instance = Interface()
        logger.info(f"_create_interface: 模拟器实例创建成功, instance={instance}")
        return instance

    _ensure_sdk_loaded()
    logger.info("_create_interface: 导入 interface 模块")
    module = importlib.import_module('interface')
    logger.info("_create_interface: 获取 Interface 类")
    Interface = module.Interface
    logger.info("_create_interface: 创建 Interface 实例")
    instance = Interface()
    logger.info(f"_create_interface: 完成, instance={instance}")
    return instance


def _sdk_metadata_from_instance(sdk: Any) -> Dict[str, Optional[str]]:
    _ensure_sdk_loaded()
    try:
        module = sys.modules.get('interface')
        if module is None:
            module = importlib.import_module('interface')

        version = getattr(module, '__version__', None)
        artifact_path = None
        if hasattr(module, '__file__') and module.__file__:
            artifact_path = Path(module.__file__)

        updated_at = None
        if artifact_path and artifact_path.exists():
            updated_at = datetime.fromtimestamp(artifact_path.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')

        return {
            'sdkVersion': str(version) if version else None,
            'sdkUpdatedAt': updated_at,
            'sdkPath': str(artifact_path) if artifact_path else None,
        }
    except Exception:
        return {
            'sdkVersion': None,
            'sdkUpdatedAt': None,
            'sdkPath': None,
        }


def _default_udp_sender(payload: bytes, host: str, port: int) -> None:
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        udp_sock.sendto(payload, (host, port))
    finally:
        udp_sock.close()


class DeviceAdapter:
    """设备适配器 - 封装 EEG SDK 接口."""

    READY_STALE_SEC = 300.0
    READY_WARMUP_SEC = 1.0
    WAKE_PACKET = bytes([0xbb, 0x66, 0x01])
    CONTACT_TIMEOUT_SEC = 5.0
    DISCONNECT_TIMEOUT_SEC = 1.0

    def __init__(
        self,
        *,
        tcp_port: int = 5001,
        sampling_rate: int = 2000,
        channel_labels: Optional[List[str]] = None,
        sdk: Optional[Any] = None,
        udp_sender: Callable[[bytes, str, int], None] = _default_udp_sender,
        sleep_fn: Callable[[float], None] = time.sleep,
        udp_port: int = 8080,
        log_fn: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._tcp_port = tcp_port
        self._sampling_rate = sampling_rate
        self.sampling_rate = sampling_rate
        self.channel_labels = list(channel_labels or [
            "FP2", "AFZ", "F4", "F8", "FCZ", "FC4", "FT8", "CZ",
            "T7", "C3", "FT7", "FC3", "F7", "F3", "FZ", "FP1",
            "O2", "A2", "P8", "P4", "TP8", "CP4", "T8", "C4",
            "CP3", "TP7", "PZ", "P3", "P7", "A1", "OZ", "O1",
        ])
        self.channel_count = len(self.channel_labels)
        self.chunk_samples = max(1, sampling_rate // 2)
        self._ssvep_config: Dict[str, Any] = {}
        self._mi_config: Dict[str, Any] = {}
        self._udp_sender = udp_sender
        self._sleep_fn = sleep_fn
        self.udp_port = udp_port
        self._log_fn = log_fn or (lambda level, msg: None)
        self.client_ip: Optional[str] = None
        self._sdk: Optional[Any] = sdk
        self._algorithm_set = False
        self._sdk_version: Optional[str] = None
        self._sdk_updated_at: Optional[str] = None
        self._sdk_path: Optional[str] = None
        self._sdk_metadata_loaded = False
        self._connected = False
        self._streaming = False
        self._ready = False
        self._last_ready_at: Optional[float] = None
        self._last_data_at: Optional[float] = None
        self._connect_worker = None
        self._connection_generation = 0
        self._contact_worker = None
        self._disconnect_worker = None
        self._contact_guard = threading.Lock()
        self._contact_faulted = False
        self._disconnect_failed = False

    @property
    def pending_io(self) -> bool:
        return any(worker and worker is not threading.current_thread() and worker.is_alive() for worker in
                   (self._connect_worker, self._contact_worker, self._disconnect_worker))

    def _log(self, level: str, message: str, **extra: Any) -> None:
        self._log_fn(level, message)

    @property
    def streaming(self) -> bool:
        return self._streaming

    def _ensure_sdk_instance(self) -> Any:
        if self._sdk is None:
            self._log("info", "创建 SDK 接口实例...")
            self._sdk = _create_interface()
        if not self._sdk_metadata_loaded:
            metadata = _sdk_metadata_from_instance(self._sdk)
            self._sdk_version = metadata.get('sdkVersion')
            self._sdk_updated_at = metadata.get('sdkUpdatedAt')
            self._sdk_path = metadata.get('sdkPath')
            self._sdk_metadata_loaded = True
            self._log("info", f"SDK 实例已创建, version={self._sdk_version}")
        return self._sdk

    def _update_client_ip(self) -> None:
        sdk = self._sdk
        client_ip = getattr(sdk, 'client_ip', None)
        if not client_ip:
            daq = getattr(sdk, 'daq', None)
            client_ip = getattr(daq, 'client_ip', None) if daq is not None else None
        self.client_ip = client_ip or None

    def _ensure_connected(self) -> None:
        if self.is_connected():
            return
        self.connect()

    def _needs_ready(self) -> bool:
        if not self._ready:
            return True
        if self._last_data_at is None:
            return False
        return (time.time() - self._last_data_at) >= self.READY_STALE_SEC

    def ensure_ready(self) -> None:
        generation = self._connection_generation
        self._ensure_connected()
        self._update_client_ip()
        if not self._needs_ready():
            return
        if not self.client_ip:
            self._log("warning", "设备已连接但未获取到 client_ip，跳过唤醒")
            return
        self._log("info", f"向设备发送 UDP 唤醒: {self.client_ip}:{self.udp_port}")
        self._udp_sender(self.WAKE_PACKET, self.client_ip, self.udp_port)
        self._log("info", f"等待设备预热 {self.READY_WARMUP_SEC} 秒")
        self._sleep_fn(self.READY_WARMUP_SEC)
        if generation != self._connection_generation:
            raise RuntimeError('设备准备已取消，不能使用旧连接')
        self._ready = True
        self._last_ready_at = time.time()

    def _normalize_read_result(self, result: Any, point_num: int) -> Tuple[np.ndarray, np.ndarray]:
        if result is None:
            raise RuntimeError('read_device_data returned None')

        data_matrix = np.asarray(result, dtype=np.float64)
        if data_matrix.shape != (self.channel_count, point_num):
            raise ValueError(f'博瑞恩 SDK EEG 形状 {data_matrix.shape} 与配置 {(self.channel_count, point_num)} 不一致')
        if not np.isfinite(data_matrix).all():
            raise ValueError('博瑞恩 SDK EEG 含非有限数值')
        timestamp = np.arange(point_num, dtype=np.float64)

        return (
            np.asarray(data_matrix, dtype=np.float64),
            np.asarray(timestamp, dtype=np.float64),
        )

    def set_algorithm(self, algorithm: str, channels: List[str]) -> None:
        sdk = self._ensure_sdk_instance()

        if algorithm == "SSVEP":
            freqs = self._ssvep_config.get('freqs', [8.0, 9.0])
            window_time = self._ssvep_config.get('window_time', 3.0)
            param = {
                "algorithm": "SSVEP",
                "freqs": freqs,
                "window_time": window_time,
                "sampling_rate": self._sampling_rate
            }
        elif algorithm == "MI":
            param = {
                "algorithm": "MI",
                "model_path": self._mi_config.get("model_path", ""),
                "window_time": self._mi_config.get("window_time", 4.0),
            }
        else:
            param = {"algorithm": algorithm, "channels": channels}

        sdk.set_algorithm(param)
        self._algorithm_set = True
        self._log("info", f"算法已配置: {param}")

    def configure_ssvep(self, freqs: List[float], window_time: float) -> None:
        self._ssvep_config = {
            "freqs": freqs,
            "window_time": window_time
        }

    def configure_mi(self, model_path: str, window_time: float) -> None:
        self._mi_config = {
            "model_path": model_path,
            "window_time": window_time,
        }

    CONNECT_TIMEOUT_SEC = 8

    def connect(self) -> None:
        """连接设备."""
        import logging
        logger = logging.getLogger(__name__)

        self._log("info", "开始连接设备")
        logger.info("connect: 开始连接设备")
        if self.pending_io:
            raise RuntimeError('上一次厂家操作仍未结束，请先等待断开完成；持续无响应时重启客户端')
        if self._disconnect_failed:
            raise RuntimeError('厂家断开失败，旧连接未确认释放；请重启客户端后再连接')
        if self._contact_faulted:
            if self._connected:
                raise RuntimeError('厂家接触检测已超时，请先断开设备再重新连接')
            self._sdk = None
            self._sdk_metadata_loaded = False
            self._contact_faulted = False
        if self.is_connected():
            self._log("info", "设备已连接，跳过重复连接")
            return
        if self._connect_worker and self._connect_worker.is_alive():
            raise RuntimeError('上一次 SDK 连接仍未返回，不能重复连接；请等待或重启客户端')

        logger.info("connect: 获取 SDK 实例")
        try:
            sdk = self._ensure_sdk_instance()
            logger.info(f"connect: SDK 实例就绪, _sdk={sdk}")
        except Exception as e:
            error_msg = f"创建 SDK 接口失败: {type(e).__name__}: {e}"
            self._log("error", error_msg)
            logger.error(f"connect: _ensure_sdk_instance() 异常: {e}")
            raise
        
        self._log("info", "调用 sdk.connect_device()，等待硬件连接...")
        logger.info("connect: 准备启动子线程调用 connect_device()")
        import threading
        import queue

        result_queue: 'queue.Queue[Tuple[Optional[Exception], Optional[Any]]]' = queue.Queue()
        generation = self._connection_generation
        def _connect_target() -> None:
            try:
                logger.info("_connect_target: 调用 self._sdk.connect_device()")
                self._log("debug", "连接线程: 调用 connect_device()")
                sdk.connect_device()
                if generation != self._connection_generation:
                    sdk.disconnect_device()
                    result_queue.put((RuntimeError('连接已取消'), None))
                    return
                logger.info("_connect_target: connect_device() 成功返回")
                self._log("info", "连接线程: connect_device() 成功返回")
                result_queue.put((None, True))
            except Exception as e:
                error_msg = f"连接线程异常: {type(e).__name__}: {e}"
                logger.error(f"_connect_target: connect_device() 异常: {e}")
                self._log("error", error_msg)
                result_queue.put((e, None))

        connect_thread = threading.Thread(target=_connect_target, daemon=True)
        self._connect_worker = connect_thread
        connect_thread.start()
        logger.info(f"connect: 等待 connect_thread 最多 {self.CONNECT_TIMEOUT_SEC} 秒")
        self._log("info", f"等待连接线程完成，超时时间: {self.CONNECT_TIMEOUT_SEC}秒")
        connect_thread.join(timeout=self.CONNECT_TIMEOUT_SEC)

        if connect_thread.is_alive():
            self._connection_generation += 1
            error_msg = f"连接超时（{self.CONNECT_TIMEOUT_SEC}秒），设备无响应"
            self._log("error", error_msg)
            logger.error(f"connect: {error_msg}")
            self._connected = False
            raise TimeoutError(error_msg)
        
        exc, _ = None, None
        try:
            exc, _ = result_queue.get_nowait()
        except queue.Empty:
            # 线程已完成但没有结果，可能是被中断了
            logger.warning("connect: 线程已完成但没有结果")
            self._log("warning", "连接线程已完成但未返回结果")
        if exc is not None:
            error_msg = f"连接失败: {type(exc).__name__}: {exc}"
            self._log("error", error_msg)
            logger.error(f"connect: {error_msg}")
            self._connected = False
            raise exc
        
        self._connected = True
        self._update_client_ip()
        self._ready = False
        self._last_ready_at = None
        self._last_data_at = None

        self._log("info", f"设备连接成功, client_ip={self.client_ip}")

    def is_connected(self) -> bool:
        if self._contact_faulted:
            return False
        if self._sdk is None:
            self._connected = False
            return False
        try:
            self._connected = bool(self._sdk.is_device_connect())
        except Exception:
            self._connected = False
        return self._connected

    def start_stream(self) -> None:
        self._ensure_connected()
        self.ensure_ready()

        self._log("info", "启动推流...")
        # Interface 文档未定义 start_stream()，这里只切换本地推流状态，
        # 实际数据读取由 read_device_data() 驱动。
        self._streaming = True
        self._log("info", "推流已启动")

    def prepare_collection(self) -> None:
        """Wake hardware for recording without enabling the UI preview flag."""
        self._ensure_connected()
        self.ensure_ready()

    def read_chunk(self, point_num: int = 1000) -> Tuple[np.ndarray, np.ndarray]:
        self._ensure_connected()
        sdk = self._ensure_sdk_instance()
        result = sdk.read_device_data(point_num)
        data, timestamp = self._normalize_read_result(result, point_num)
        self._last_data_at = time.time()
        return data, timestamp

    def stop_stream(self) -> None:
        self._log("info", "停止推流...")
        # Interface 文档未定义 stop_stream()，这里不再调用潜在的私有/非标准 SDK 能力，
        # 仅更新本地推流状态，由上层停止读取线程。
        self._streaming = False
        self._log("info", "推流已停止")

    def disconnect(self) -> None:
        self._log("info", "断开设备连接...")
        self._connection_generation += 1
        self._connected = False
        self.client_ip = None
        self._streaming = False
        self._ready = False
        self._last_ready_at = None
        self._last_data_at = None
        if self._sdk is None:
            return
        if self._disconnect_worker and self._disconnect_worker.is_alive():
            return
        sdk = self._sdk
        errors = []
        self._disconnect_failed = False
        def close_sdk():
            try:
                sdk.disconnect_device()
            except Exception as error:
                errors.append(error)
                self._disconnect_failed = True
                self._log('error', '厂家断开接口异常：' + str(error))
        self._disconnect_worker = threading.Thread(target=close_sdk, daemon=True,
                                                    name='boruien-disconnect')
        self._disconnect_worker.start()
        self._disconnect_worker.join(self.DISCONNECT_TIMEOUT_SEC)
        if self._disconnect_worker.is_alive():
            self._contact_faulted = True
            self._log('warning', '厂家断开接口未返回，旧连接不可复用；必要时重启客户端')
        elif errors:
            self._contact_faulted = True
            raise errors[0]
        self._log("info", "设备已断开")

    def close(self) -> None:
        try:
            self.stop_stream()
        finally:
            self.disconnect()

    def set_marker(self, marker_time: int) -> None:
        # Interface 文档未定义 set_marker_timestamp()，当前不再向 SDK 下发 marker。
        _ = marker_time

    def start_classify(self) -> None:
        self._ensure_connected()
        self.ensure_ready()
        if not self._algorithm_set:
            raise RuntimeError('algorithm not set, call set_algorithm() first')
        self._sdk.start_classify()

    def is_classify_finished(self) -> bool:
        if self._sdk is None:
            return False
        return self._sdk.is_algorithm_finished()

    def get_classify_result(self) -> int:
        self._ensure_connected()
        return self._sdk.get_algorithm_output()

    def train_model(self, data_path: str, save_path: Optional[str] = None) -> None:
        self._ensure_connected()
        if save_path is not None:
            self._sdk.train_mi_model(data_path, save_path)
        else:
            self._sdk.train_mi_model(data_path)

    def get_impedance(self) -> Any:
        """Wake before the SDK's peak-to-peak read; never wait indefinitely."""
        if not self._contact_guard.acquire(blocking=False):
            raise RuntimeError('接触检测正在进行，不能并发读取厂家接口')
        try:
            if self._contact_faulted or self.pending_io:
                raise RuntimeError('上一次厂家检测或断开仍未恢复，请断开后重新连接；持续无响应时重启客户端')
            generation = self._connection_generation
            result = []
            def read_contact():
                try:
                    if generation != self._connection_generation:
                        raise RuntimeError('接触检测已取消')
                    self._log('info', '接触检测：准备设备并发送必要的 UDP 唤醒')
                    self.ensure_ready()
                    self._log('info', '接触检测：调用 get_device_impedance()')
                    value = self._sdk.get_device_impedance()
                    logging.getLogger(__name__).info('BORUIEN_CONTACT_RAW %s', json.dumps(contact_raw_report(value), ensure_ascii=False))
                    if generation != self._connection_generation:
                        raise RuntimeError('接触检测已取消，忽略旧连接结果')
                    self._log('info', '接触检测：厂家接口已返回')
                    result.append((None, value))
                except Exception as error:
                    result.append((error, None))
            self._contact_worker = threading.Thread(target=read_contact, daemon=True,
                                                    name='boruien-contact-read')
            self._contact_worker.start()
            self._contact_worker.join(self.CONTACT_TIMEOUT_SEC)
            if self._contact_worker.is_alive():
                self._contact_faulted = True
                self._connection_generation += 1
                self._ready = False
                message = f'博瑞恩厂家接触检测超过 {self.CONTACT_TIMEOUT_SEC:g} 秒未返回；请断开后重新连接，持续无响应时重启客户端并保留 logs'
                self._log('error', message)
                raise TimeoutError(message)
            error, value = result[0]
            if error:
                raise error
            return value
        finally:
            self._contact_guard.release()

    def status_snapshot(self) -> Dict[str, Any]:
        return {
            'status': 'connected' if self._connected else 'disconnected',
            'clientIp': self.client_ip,
            'streaming': self._streaming,
            'ready': self._ready,
            'sdkPendingOperation': self.pending_io,
            'contactReadFaulted': self._contact_faulted,
            'disconnectFailed': self._disconnect_failed,
            'sdkVersion': self._sdk_version,
            'sdkUpdatedAt': self._sdk_updated_at,
            'sdkPath': self._sdk_path,
            'deviceProfileId': 'boruien_eeg32pro',
            'deviceName': '博瑞恩 WEEGO32-D',
            'samplingRate': self.sampling_rate,
            'channelCount': self.channel_count,
            'channelLabels': self.channel_labels,
            'streamChannelCount': self.channel_count,
            'capabilities': {
                'rawEeg': True,
                'softwareMarkers': True,
                'hardwareTrigger': False,
                'impedance': True,
                'vendorAlgorithms': True,
            },
        }
