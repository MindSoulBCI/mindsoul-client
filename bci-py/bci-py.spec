# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

PROJECT_DIR = Path(SPECPATH)
SDK_DIR = PROJECT_DIR / 'bci_py'

sdk_binaries = [(str(pyd_file), '.') for pyd_file in SDK_DIR.glob('*.pyd')]
datas = collect_data_files('mne', includes=['*.pyi', '**/*.pyi'])
datas.extend(collect_data_files('bci_py.attention_v1'))
datas.extend(collect_data_files('bci_py.project1_ssvep', include_py_files=True, includes=['third_party/**/*']))

datas.extend(collect_data_files('bci_py.mi_v26'))
datas.extend(collect_data_files('bci_py.mi_nine'))
datas.extend(collect_data_files('bci_py.mi_atcnet', include_py_files=True))

hidden_imports = [
    'bci_py.mi_v26.predictor',
    'bci_py.mi_v26.v26_models',
    'bci_py.mi_v26.fusion',
    'bci_py.mi_v26_runtime',
    'bci_py.mi_nine_runtime',
    'bci_py.mi_atcnet_runtime',
    'bci_py.mi_atcnet.mi.client_api',
    'einops',
    'einops.layers.torch',
    'bci_py',
    'bci_py.service',
    'bci_py.collection_archive',
    'bci_py.model_usage',
    'bci_py.remote_models',
    'bci_py.intent_gallery',
    'bci_py.contact_quality',
    'bci_py.preview_filter',
    'bci_py.mi_workbench',
    'bci_py.local_ssvep',
    'bci_py.project1_ssvep.classifier',
    'bci_py.project1_ssvep.preprocessing',
    'bci_py.device_adapter',
    'bci_py.boruien_protocol',
    'bci_py.boruien_adapter',
    'bci_py.device_profiles',
    'bci_py.replay_adapter',
    'bci_py.neuracle_adapter',
    'bci_py.neuracle_stream',
    'bci_py.huiren_adapter',
    'bci_py.huiren_protocol',
    'bci_py.huiren_diagnostic',
    'serial',
    'serial.tools.list_ports',
    'bci_py.handlers',
    'bci_py.protocol',
    'bci_py.stream',
    'bci_py.runtime',
    'bci_py.bdf_recorder',
    'bci_py.logging_config',
    'bci_py.demo',
]

def keep_runtime_module(module_name):
    excluded_parts = {'.tests', '.testing', '.conftest'}
    return not any(part in module_name for part in excluded_parts)


for pkg in ['numpy', 'scipy', 'pyedflib', 'mne', 'sklearn', 'matplotlib', 'serial', 'pyriemann', 'joblib']:
    hidden_imports.extend(collect_submodules(pkg, filter=keep_runtime_module))

a = Analysis(
    ['python_demo.py'],
    pathex=[str(PROJECT_DIR)],
    binaries=sdk_binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'pandas', 'pytest'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='bci-py',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='bci-py',
)
