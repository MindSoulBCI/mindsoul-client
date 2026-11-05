"""Import-only preflight: never opens a device or starts acquisition."""
import sys, struct, importlib
from pathlib import Path
assert sys.platform == 'win32' and sys.version_info[:2] == (3, 10) and struct.calcsize('P') == 8
sdk = Path(__file__).resolve().parents[1] / 'bci-py' / 'bci_py'
sys.path.insert(0, str(sdk))
for name in ['numpy', 'scipy', 'pyedflib', 'mne', 'sklearn', 'matplotlib', 'eeg_acquisition', 'preprocessing', 'ssvep', 'motor_imagery', 'algorithm', 'interface']:
    module = importlib.import_module(name)
    print('IMPORT OK:', name, getattr(module, '__file__', '(builtin)'))
assert hasattr(importlib.import_module('interface'), 'Interface'), 'SDK has no Interface class'
print('Import checks passed; hardware connectivity is not yet verified.')
