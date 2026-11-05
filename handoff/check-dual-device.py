"""现场单设备检查。真实连接与短录制；不把 TCP 连通当作阻抗合格。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def run(args):
    import numpy as np
    sys.path.insert(0, str(ROOT / 'bci-py'))
    from bci_py.device_profiles import create_adapter, normalize_profile_config
    from bci_py.contact_quality import normalize_boruien
    from bci_py.bdf_recorder import RecordingManager
    config = json.loads(Path(args.config).read_text(encoding='utf-8-sig')) if args.config else {}
    config = normalize_profile_config(args.profile, config)
    out = ROOT / 'acceptance-results' / (args.profile + '-' + time.strftime('%Y%m%d-%H%M%S'))
    out.mkdir(parents=True)
    report = dict(profile=args.profile, configuration=config, hardwareTest=True,
        connected=False, contactPassed=False, recordingPassed=False, result='FAIL')
    adapter = None
    recorder = None
    started = False
    try:
        adapter = create_adapter(args.profile, config, lambda level,msg: print(level, msg, flush=True))
        adapter.connect()
        report['connected'] = adapter.is_connected()
        if not report['connected']:
            raise RuntimeError('设备未连接')
        if args.profile == 'boruien_eeg32pro':
            for i in range(3):
                if i: time.sleep(3)
                contact = normalize_boruien(adapter.get_impedance(), config['channelLabels'])
                if not contact['summary']['levelsPassed']:
                    raise RuntimeError('博瑞恩全部 EEG 关注通道未达绿/黄；请在界面调整后重新验收')
            report['contact'] = contact
            report['contactPassed'] = True
        else:
            if not args.external_checked:
                raise RuntimeError('博睿康必须先在 EEGRecorder 检查真实阻抗，再确认转发配置')
            report['contact'] = dict(method='EEGRecorder operator confirmation', numericImpedanceAvailable=False)
            report['contactPassed'] = True
        adapter.start_stream()
        recorder = RecordingManager(base_dir=str(out))
        recorder.configure_signal(adapter.channel_labels, adapter.sampling_rate, adapter.chunk_samples)
        file = recorder.start_manual()['filePath']; started = True
        samples = 0; chunks = 0; peaks = np.zeros(len(adapter.channel_labels))
        t0 = time.monotonic()
        while time.monotonic() - t0 < args.seconds:
            data, _ = adapter.read_chunk()
            if data.ndim != 2 or data.shape[0] != len(adapter.channel_labels) or data.shape[1] == 0 or not np.isfinite(data).all():
                raise RuntimeError('真实 EEG 的形状或数值无效；核对设备配置')
            recorder.write_eeg(data)
            peaks = np.maximum(peaks, np.ptp(data, axis=1)); samples += data.shape[1]; chunks += 1
        elapsed = time.monotonic() - t0
        artifact = recorder.stop_manual(); started = False
        import pyedflib
        with pyedflib.EdfReader(file) as reader:
            if reader.signals_in_file != len(adapter.channel_labels) or reader.getSampleFrequency(0) != adapter.sampling_rate:
                raise RuntimeError('BDF 通道或采样率与配置不一致')
            if not np.isfinite(reader.readSignal(0)).all(): raise RuntimeError('BDF 数值无效')
        ratio = samples / elapsed / adapter.sampling_rate
        report.update(adapterStatus=adapter.status_snapshot(), recording=artifact, receivedSamples=samples, chunks=chunks, elapsedSeconds=elapsed,
            throughputRatio=ratio, channelPeakToPeakUv=dict(zip(adapter.channel_labels, peaks.tolist())),
            recordingPassed=True, result='PASS' if .8 <= ratio <= 1.2 else 'REVIEW_THROUGHPUT',
            scope='connection, manufacturer-specific contact workflow, raw matrix and BDF; UI/MI/SSVEP still require the acceptance checklist')
    except Exception as error:
        report['error'] = str(error)
    finally:
        if started:
            try: recorder.stop_manual()
            except Exception as error: report['closeError'] = str(error)
        if adapter:
            try: adapter.close()
            except Exception as error: report['disconnectError'] = str(error)
        (out / 'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('RESULT:',report['result'], '\nREPORT:',out / 'result.json',flush=True)
    return 0 if report['result'] == 'PASS' else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--profile', choices=['boruien_eeg32pro','neuracle_w3_parrot32'])
    p.add_argument('--config', help='Neuracle JSON settings matched to actual EEGRecorder')
    p.add_argument('--external-checked', action='store_true')
    p.add_argument('--seconds', type=int, default=10)
    p.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.child: return run(args)
    if not args.profile:
        print('关闭客户端及其它占用设备的采集软件；博睿康保留 EEGRecorder 转发。')
        print('1=博瑞恩  2=博睿康')
        choice=input('设备: ').strip()
        if choice not in ('1','2'): return 1
        args.profile='boruien_eeg32pro' if choice=='1' else 'neuracle_w3_parrot32'
        if choice=='2':
            args.config=input('与现场 EEGRecorder 完全一致的配置 JSON 路径（必填）: ').strip().strip('"')
            if not args.config: return 1
            args.external_checked=input('已在厂家软件完成阻抗检查并核对通道/采样率/Trigger，输入 CHECKED: ').strip()=='CHECKED'
        elif input('被试保持安静，测试全部 EEG 接触质量并录制 10 秒，输入 START: ').strip()!='START': return 1
    if args.profile=='neuracle_w3_parrot32' and not args.config:
        print('必须提供实际 Neuracle 配置文件，不能用默认通道猜测验收。');return 1
    command=[sys.executable,str(Path(__file__).resolve()),'--child','--profile',args.profile,'--seconds',str(args.seconds)]
    if args.config:command+=['--config',args.config]
    if args.external_checked:command+=['--external-checked']
    try:
        return subprocess.run(command,env=dict(os.environ,BCI_SDK_MODE='hardware'),timeout=max(60,args.seconds+40)).returncode
    except subprocess.TimeoutExpired:
        print('FAIL: 厂家接口超时，测试进程已终止。此次结果不能判为通过。');return 1

if __name__ == '__main__':
    raise SystemExit(main())
