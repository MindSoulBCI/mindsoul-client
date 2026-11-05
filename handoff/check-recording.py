"""Exercise the real source sidecar over stdio, including 32-channel BDF recording."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time


def main():
    root = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix='bci-recording-check-') as folder:
        env = dict(os.environ, BCI_SDK_MODE='replay', BCI_LOG_DIR=folder, PYTHONIOENCODING='utf-8')
        # Dedicated files keep this diagnostic separate from normal recordings.
        bootstrap = "import sys;sys.path.insert(0,sys.argv[1]);from bci_py.service import RealSidecarService;init=RealSidecarService.__init__;RealSidecarService.__init__=lambda self: init(self,recording_base_dir=sys.argv[2]);from bci_py.runtime import run_stream;run_stream()"
        stderr_path = Path(folder) / 'stderr.log'
        with stderr_path.open('w', encoding='utf-8') as stderr:
            child = subprocess.Popen([sys.executable, '-u', '-c', bootstrap, str(root/'bci-py'), folder],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                     text=True, encoding='utf-8', env=env)
            messages = queue.Queue()
            def read():
                for line in child.stdout:
                    try: messages.put(json.loads(line))
                    except ValueError: pass
            threading.Thread(target=read, daemon=True).start()
            sequence = 0
            def request(path, payload=None, timeout=8):
                nonlocal sequence
                sequence += 1
                ident = 'recording-check-' + str(sequence)
                child.stdin.write(json.dumps({'id':ident,'path':path,'payload':payload or {}})+'\n')
                child.stdin.flush()
                end = time.monotonic() + timeout
                while time.monotonic() < end:
                    try: item = messages.get(timeout=max(.01, end-time.monotonic()))
                    except queue.Empty: break
                    if item.get('replyTo') == ident:
                        if item.get('kind') == 'error': raise RuntimeError(str(item.get('payload')))
                        return item['payload']
                raise TimeoutError('Sidecar did not respond: ' + path)
            try:
                request('/bci/device/connect')
                for _ in range(80):
                    if request('/bci/device/status').get('connected'): break
                    time.sleep(.1)
                request('/bci/device/contact-policy', {'quietConfirmed':True,'requiredChannels':['C3','CZ','C4']})
                for i in range(3):
                    if i: time.sleep(3.1)
                    contact = request('/bci/device/impedance')
                assert contact['impedance']['summary']['passed'], contact
                request('/bci/stream/start')
                for _ in range(2):
                    start = request('/bci/recording/start')
                    state = request('/bci/recording/status')
                    assert state['manualRecording'] and state['manualFilePath'] == start['filePath']
                    time.sleep(.6)
                    request('/bci/recording/stop')
                listed = request('/bci/recording/list')['segments']
                assert len(listed) == 2, listed
                import pyedflib
                for segment in listed:
                    with pyedflib.EdfReader(segment['filePath']) as reader:
                        assert reader.signals_in_file == 32
                        assert reader.getSampleFrequency(0) == 500
                        assert reader.getNSamples()[0] >= 200
                request('/bci/stream/stop')
                request('/bci/device/disconnect')
                print('PASS: real stdio, contact check, 32ch/500Hz, two BDF segments, recording status and stop.')
                return 0
            except Exception as error:
                print('FAIL: ' + str(error), file=sys.stderr)
                if stderr_path.exists(): print(stderr_path.read_text(encoding='utf-8')[-6000:], file=sys.stderr)
                return 1
            finally:
                child.kill(); child.wait(timeout=5)


if __name__ == '__main__':
    sys.exit(main())
