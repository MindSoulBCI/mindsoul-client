import json
import sys
from pathlib import Path
import pytest
from bci_py import demo, huiren_diagnostic

ROOT=Path(__file__).resolve().parents[2]

def test_frozen_entry_dispatches_arguments_without_protocol_mode(monkeypatch):
    calls=[]
    monkeypatch.setattr(sys,'argv',['bci-py.exe','huiren-diagnose','--port','COM5'])
    monkeypatch.setattr(huiren_diagnostic,'main',lambda args:calls.append(args))
    demo.main()
    assert calls==[['--port','COM5']]

def test_failure_report_keeps_diagnostics_and_closes_serial(tmp_path,monkeypatch):
    instances=[]
    class Adapter:
        def __init__(self,config,*args):self.config=config;self.closed=False;instances.append(self)
        def connect(self):raise ConnectionError('COM5 no bytes')
        def status_snapshot(self):return {'huiren':{'diagnostics':{'rxBytes':0}}}
        def close(self):self.closed=True
    monkeypatch.setattr(huiren_diagnostic,'HuirenSerialAdapter',Adapter)
    with pytest.raises(SystemExit) as e:
        huiren_diagnostic.main(['--port','COM5','--rate','1000','--set-rate'],root=tmp_path)
    assert e.value.code==1 and instances[0].closed
    report=json.loads(next((tmp_path/'acceptance-results').glob('*.json')).read_text())
    assert report['result']=='FAILED' and report['status']['huiren']['diagnostics']['rxBytes']==0
    assert instances[0].config['rateControl']=='set'
    assert not instances[0].config['serialDtr'] and not instances[0].config['serialRts']

def test_portable_packaging_and_launcher_use_bundled_diagnostic():
    build=(ROOT/'handoff/windows.ps1').read_text(encoding='utf-8-sig')
    cmd=(ROOT/'18-diagnose-huiren-usb.cmd').read_text(encoding='utf-8-sig')
    assert 'Copy-Item \'.\\18-diagnose-huiren-usb.cmd\' "$portable\\18-diagnose-huiren-usb.cmd"' in build
    assert 'bci-py.exe" huiren-diagnose --port' in cmd
    assert cmd.index('goto portable')<cmd.index('goto source')
    assert "'bci_py.huiren_diagnostic'" in (ROOT/'bci-py/bci-py.spec').read_text()
