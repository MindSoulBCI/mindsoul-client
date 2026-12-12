"""Safe, readable recording names and collision-free per-acquisition folders."""
import re
import uuid
from datetime import datetime
from pathlib import Path


def recording_name(value=None, subject='P001', task='脑电采集'):
    text = str(value or '').strip() or (str(subject or 'P001').strip() + '_' + str(task or '脑电采集').strip())
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', text).strip(' .')[:80].rstrip(' .')
    if not text:
        text = 'P001_脑电采集'
    if re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', text, re.I):
        text = '_' + text
    return text


def acquisition_folder(root, name):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    # The display name is retained; timestamp + random ID prevents overwriting repeated names.
    folder = root / (recording_name(name) + '__' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '_' + uuid.uuid4().hex[:6])
    folder.mkdir(exist_ok=False)
    return folder
