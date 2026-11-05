"""Sequential WEEGO SDK evidence before/after one real EEG read, bounded by a parent process."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]


def write_report(path, report):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def worker(path):
    # Set real mode before any vendor module is imported. No simulator fallback.
    os.environ['BCI_SDK_MODE'] = 'hardware'
    os.environ['BCI_LOG_DIR'] = str(path.parent)
    sys.path.insert(0, str(ROOT / 'bci-py'))
    report = {'device':'博瑞恩 WEEGO32-D', 'mode':'hardware', 'startedAt':datetime.now().isoformat(),
              'purpose':'SDK原始接触返回和真实EEG短读；此报告不代表接触验收通过', 'stage':'importing', 'reads':[]}
    write_report(path, report)
    adapter = None
    try:
        import numpy as np
        from bci_py.device_adapter import DeviceAdapter
        from bci_py.contact_quality import contact_raw_report, normalize_boruien
        from bci_py.logging_config import setup_logging
        setup_logging(str(path.parent), log_file_prefix='weego-contact-raw')
        adapter = DeviceAdapter()
        report['stage'] = 'connecting'
        write_report(path, report)
        adapter.connect()
        report['deviceStatus'] = adapter.status_snapshot()
        for phase in ('before_eeg_read', 'after_eeg_read'):
            report['stage'] = 'contact_' + phase
            write_report(path, report)
            raw = adapter.get_impedance()
            reading = {'phase':phase, 'at':datetime.now().isoformat(), 'rawReturn':contact_raw_report(raw)}
            try:
                normalized = normalize_boruien(raw, adapter.channel_labels)
                reading.update(summary=normalized['summary'], diagnostics=normalized['diagnostics'])
            except Exception as error:
                reading['normalizationError'] = str(error)
            report['reads'].append(reading)
            write_report(path, report)
            if phase == 'before_eeg_read':
                report['stage'] = 'reading_real_eeg'
                write_report(path, report)
                adapter.prepare_collection()
                data, timestamps = adapter.read_chunk()
                report['eegRead'] = {'shape':list(data.shape), 'timestampShape':list(np.asarray(timestamps).shape),
                                     'finite':bool(np.isfinite(data).all()), 'samples':int(data.shape[-1])}
                write_report(path, report)
        report['stage'] = 'finished'
    except Exception as error:
        report['errorAtStage'] = report['stage']
        report['stage'] = 'failed'
        report['error'] = type(error).__name__ + ': ' + str(error)
    finally:
        write_report(path, report)
        if adapter is not None:
            try:
                adapter.close()
            except Exception as error:
                report['disconnectError'] = str(error)
        write_report(path, report)
    return 1 if report.get('error') else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.worker:
        return worker(args.output)
    if sys.platform != 'win32' or sys.version_info[:2] != (3,10):
        print('Requires Windows and the project Python 3.10 x64 environment. Run 02 first.')
        return 1
    folder = ROOT / 'contact-diagnostics' / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + str(os.getpid()))
    folder.mkdir(parents=True)
    output = folder / 'contact-raw.json'
    write_report(output, {'stage':'starting_child', 'device':'博瑞恩 WEEGO32-D', 'mode':'hardware'})
    print('Real WEEGO device only. Close the client and vendor acquisition programs first.')
    print('Capturing original contact returns before/after one EEG read (maximum 35 seconds).')
    with (folder / 'sdk-console.log').open('w',encoding='utf-8') as console:
        try:
            result = subprocess.run([sys.executable,str(Path(__file__).resolve()),'--worker','--output',str(output)],
                                    stdout=console,stderr=console,cwd=ROOT,timeout=35)
            code = result.returncode
        except subprocess.TimeoutExpired:
            # subprocess.run kills and waits for the child before returning here.
            report = json.loads(output.read_text(encoding='utf-8'))
            report.update(errorAtStage=report.get('stage'), stage='process_timeout',
                          error='厂家接口或真实EEG读取超过35秒，已结束诊断子进程；此前原始返回仍保留')
            write_report(output, report)
            code = 1
    print('Report folder:', folder)
    print('Send this complete folder as ZIP. An EEG read does not mean contact acceptance passed.')
    print('Exit code:',code)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
