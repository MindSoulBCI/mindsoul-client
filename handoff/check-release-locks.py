"""Reject accidental release-number replacement in third-party dependencies."""
import hashlib
import json
import re
from pathlib import Path

CARGO_DIGEST = "a5afc65a52729b79eb8823f1a952b6d2c895573768d5aab782ab978c7c2632aa"
NPM_DIGEST = "5c2900a01c16eb805f68ad8fb85492b5a197ce7feee6586e48c50789d2923dca"


def validate(root):
    root = Path(root)
    app = json.loads((root / 'package.json').read_text(encoding='utf-8'))['version']
    npm = json.loads((root / 'package-lock.json').read_text(encoding='utf-8'))
    lock = (root / 'src-tauri/Cargo.lock').read_text(encoding='utf-8')
    match = re.search(r'name = "mindsoul"\nversion = "([^"\n]+)"', lock)
    assert match and match.group(1) == app, 'Cargo application version differs from package.json'
    assert npm['version'] == app and npm['packages']['']['version'] == app, 'npm application version mismatch'
    for file in ['src-tauri/Cargo.toml', 'src-tauri/tauri.conf.json']:
        text = (root / file).read_text(encoding='utf-8')
        version = json.loads(text)['version'] if file.endswith('.json') else re.search(r'^version = "([^"\n]+)"', text, re.M).group(1)
        assert version == app, file + ' application version mismatch'
    normalized = re.sub(r'(name = "mindsoul"\nversion = ")[^"]+("\n)', r'\g<1>__APP_VERSION__\2', lock, count=1)
    assert hashlib.sha256(normalized.encode()).hexdigest() == CARGO_DIGEST, 'Cargo.lock dependencies changed; restore the verified lock file, do not globally replace version numbers'
    deps = {k: v for k, v in npm['packages'].items() if k}
    digest = hashlib.sha256(json.dumps(deps, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert digest == NPM_DIGEST, 'package-lock.json dependencies changed'
    return app


if __name__ == '__main__':
    version = validate(Path(__file__).resolve().parent.parent)
    print('Release version and third-party lock integrity OK: ' + version)
