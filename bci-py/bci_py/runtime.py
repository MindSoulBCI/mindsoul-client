import json
import os
import logging
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from bci_py.handlers import handle_request
from bci_py.logging_config import setup_logging, truncate_payload
from bci_py.protocol import emit, error_for
from bci_py.service import RealSidecarService

EEG_LOG_INTERVAL_SEC = 10.0
_last_eeg_log_at: dict[str, float] = {}


def _should_log_eeg_message(message: dict) -> bool:
    path = message.get("path")
    if path not in ("/bci/eeg/push", "/bci/eeg/preview"):
        return True

    now = time.time()
    last = _last_eeg_log_at.get(path, 0.0)
    if now - last < EEG_LOG_INTERVAL_SEC:
        return False
    _last_eeg_log_at[path] = now
    return True


def configure_stdio():
    for pipe in (sys.stdin,sys.stdout,sys.stderr):
        if hasattr(pipe,'reconfigure'):pipe.reconfigure(encoding='utf-8',errors='strict')


def run_once() -> None:
    response, _, _ = handle_request({"id": "web-once", "path": "/bci/classification/run"})
    emit(response)


def run_stream() -> None:
    configure_stdio()
    # 初始化日志系统
    setup_logging(log_level=logging.DEBUG)
    logger = logging.getLogger(__name__)
    logger.info("run_stream: 预加载 SDK 模块，避免与 stdin 线程冲突")
    
    # 预加载 SDK 模块，避免后续在 stdin 线程存在时加载导致死锁
    from bci_py.device_adapter import _ensure_sdk_loaded
    if os.environ.get("BCI_SDK_MODE", "").lower() != "replay":
        _ensure_sdk_loaded()
    logger.info("run_stream: SDK 预加载完成")
    
    service = RealSidecarService()
    request_queue: "queue.Queue[dict]" = queue.Queue()
    stop_requested = False
    heavy_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='algorithm')
    heavy_slots = threading.BoundedSemaphore(2)
    contact_slot = threading.BoundedSemaphore(1)
    parent_closed = threading.Event()

    def read_stdin() -> None:
        logger.info("stdin reader thread started")
        while not stop_requested:
            try:
                line = sys.stdin.readline()
                if not line:
                    logger.info("stdin EOF reached")
                    break
                line = line.strip()
                if not line:
                    continue
                logger.debug(f"stdin received: {line[:100]}")
                try:
                    request_queue.put(json.loads(line))
                except json.JSONDecodeError as e:
                    logger.warning(f"Invalid JSON from stdin: {e}")
            except Exception as e:
                logger.error(f"stdin read error: {e}")
                break
        parent_closed.set()
        logger.info("stdin reader thread exiting")

    stdin_thread = threading.Thread(target=read_stdin, daemon=True)
    stdin_thread.start()
    logger.info(f"run_stream: stdin thread started, is_alive={stdin_thread.is_alive()}")
    
    logger.info("BCI Python sidecar started")

    try:
        while not stop_requested and not parent_closed.is_set():
            while True:
                try:
                    request = request_queue.get_nowait()
                except queue.Empty:
                    break
                if request.get('path') == '/bci/device/impedance':
                    logger.info('接触检测请求进入后台 id=%s', request.get('id'))
                    # A stuck vendor read must not stall status, disconnect or recordings.
                    def contact_in_background(local_request):
                        try:
                            response, outgoing, _ = service.handle_request(local_request)
                            service._messages.put(response)
                            for message in outgoing:
                                service._messages.put(message)
                        except Exception as error:
                            service._messages.put(error_for(local_request, 'IMPEDANCE_READ_FAILED', str(error)))
                        finally:
                            contact_slot.release()
                    if contact_slot.acquire(blocking=False):
                        threading.Thread(target=contact_in_background, args=(request,),
                                         daemon=True, name='contact-request').start()
                    else:
                        emit(error_for(request, 'IMPEDANCE_BUSY', '接触检测正在进行，请等待本次结果'))
                    continue
                if request.get('path') in ('/bci/model/status', '/bci/mi/workbench/v26-prepare', '/bci/model/predict', '/xr/ssvep/classify', '/bci/mi/model/train', '/bci/ssvep/calibration/restore', '/bci/mi/workbench/phase', '/bci/mi/workbench/predict'):
                    # Main loop keeps emitting EEG and accepting stop/disconnect during classification.
                    def classify_in_background(local_request):
                        try:
                            response, outgoing, _ = service.handle_request(local_request)
                            service._messages.put(response)
                            for message in outgoing:
                                service._messages.put(message)
                        except Exception as error:
                            service._messages.put(error_for(local_request, 'LOCAL_SSVEP_FAILED', str(error)))
                        finally:
                            heavy_slots.release()
                    if heavy_slots.acquire(blocking=False):
                        heavy_workers.submit(classify_in_background, request)
                    else:
                        emit(error_for(request, 'ALGORITHM_BUSY', '已有耗时操作，请等待完成'))
                    continue
                try:
                    # 记录精简后的协议内容，避免大 payload 淹没日志
                    logger.debug(f"Received request: {truncate_payload(request)}")
                    response, outgoing_messages, should_stop = service.handle_request(request)
                    logger.debug(f"Response: {truncate_payload(response)}")
                except Exception as error:
                    logger.error(f"Request failed: {error}")
                    response = error_for(request, 'PY_STREAM_REQUEST_FAILED', str(error))
                    outgoing_messages = []
                    should_stop = False
                emit(response)
                for outgoing in outgoing_messages:
                    logger.debug(f"Outgoing: {truncate_payload(outgoing)}")
                    emit(outgoing)
                stop_requested = should_stop or stop_requested

            for message in service.drain_messages():
                if _should_log_eeg_message(message):
                    logger.debug(f"Drained message: {truncate_payload(message)}")
                emit(message)

            time.sleep(0.05)
    
    except BrokenPipeError:
        logger.info("parent output pipe closed")
    finally:
        parent_closed.set()
        # EOF is also a shutdown request, not just the end of the reader thread.
        try:
            service._disconnect_device()
        finally:
            heavy_workers.shutdown(wait=False, cancel_futures=True)
            logger.info("BCI Python sidecar stopped")
            logging.shutdown()
