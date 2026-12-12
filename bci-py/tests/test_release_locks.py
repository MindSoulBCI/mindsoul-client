import importlib.util
from pathlib import Path
import shutil
import pytest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('release_guard',ROOT/'handoff/check-release-locks.py')
guard=importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def test_release_locks_are_consistent():
    assert guard.validate(ROOT)=='2.0.0'


@pytest.mark.parametrize('dependency',['dtoa','webpki-roots'])
def test_rejects_global_release_replacement(tmp_path,dependency):
    for file in ['package.json','package-lock.json','src-tauri/Cargo.lock','src-tauri/Cargo.toml','src-tauri/tauri.conf.json']:
        dest=tmp_path/file;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/file,dest)
    file=tmp_path/'src-tauri/Cargo.lock'
    text=file.read_text().replace('name = "'+dependency+'"\nversion = "1.0.11"','name = "'+dependency+'"\nversion = "1.0.12"')
    file.write_text(text)
    with pytest.raises(AssertionError,match='Cargo.lock dependencies changed'):
        guard.validate(tmp_path)


def test_windows_release_script_has_one_encoding_marker():
    data=(ROOT/'handoff/windows.ps1').read_bytes()
    assert data.startswith(b'\xef\xbb\xbf')
    assert data.decode('utf-8-sig').startswith('param(')


def test_single_channel_weights_are_in_the_frozen_sidecar_data():
    specs=list((ROOT/'bci-py').glob('*.spec'))
    assert any("collect_data_files('bci_py.attention_v1')" in p.read_text() for p in specs)
    assert (ROOT/'bci-py/bci_py/attention_v1/weights.json').is_file()
