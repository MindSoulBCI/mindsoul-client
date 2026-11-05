"""32ch/2000Hz source-sidecar control latency and BDF regression; no physical hardware."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import numpy as np


def main():
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as folder:
        env=dict(os.environ,BCI_SDK_MODE='replay',BCI_LOG_DIR=folder,PYTHONIOENCODING='utf-8')
        bootstrap="import sys;sys.path.insert(0,sys.argv[1]);from bci_py.service import RealSidecarService;init=RealSidecarService.__init__;RealSidecarService.__init__=lambda self:init(self,recording_base_dir=sys.argv[2]);from bci_py.runtime import run_stream;run_stream()"
        with (Path(folder)/'stderr.log').open('w') as log:
            child=subprocess.Popen([sys.executable,'-u','-c',bootstrap,str(root/'bci-py'),folder],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,encoding='utf-8',env=env)
            q=queue.Queue();cache={};sizes=[]
            def read():
                for line in child.stdout:
                    try:
                        item=json.loads(line)
                        if item.get('path')=='/bci/eeg/push':sizes.append(len(line.encode('utf-8')))
                        q.put(item)
                    except ValueError:pass
            threading.Thread(target=read,daemon=True).start()
            sequence=0
            def send(path,payload=None):
                nonlocal sequence
                sequence+=1;ident='perf-'+str(sequence)
                child.stdin.write(json.dumps(dict(id=ident,path=path,payload=payload or {}))+'\n');child.stdin.flush();return ident
            def wait(ident,timeout=10):
                end=time.monotonic()+timeout
                while ident not in cache:
                    item=q.get(timeout=max(.01,end-time.monotonic()))
                    if item.get('replyTo'):cache[item['replyTo']]=item
                    if time.monotonic()>end:raise TimeoutError(ident)
                r=cache.pop(ident)
                if r['kind']=='error':raise RuntimeError(r['payload'])
                return r['payload']
            def request(path,payload=None):return wait(send(path,payload))
            try:
                request('/bci/device/configure',{'profileId':'offline_replay','config':{'samplingRate':2000,'chunkMs':500}})
                request('/bci/device/connect')
                for _ in range(50):
                    if request('/bci/device/status')['connected']:break
                    time.sleep(.05)
                request('/bci/device/contact-policy',{'quietConfirmed':True})
                for i in range(3):
                    if i:time.sleep(3.1)
                    contact=request('/bci/device/impedance')
                assert contact['impedance']['summary']['passed']
                request('/bci/stream/start');time.sleep(.6)
                latencies=[];starts=[];stops=[]
                start=time.monotonic()
                r=request('/bci/recording/start');starts.append((time.monotonic()-start)*1000)
                # Real local algorithm waits for two seconds of future EEG in a
                # background worker. Controls must keep responding during it.
                classify_id=send('/xr/ssvep/classify',{'engine':'project1_online_tdca','freqs':[12,15],'window_time':2,'channels':['O1','OZ','O2']})
                for _ in range(35):
                    t=time.monotonic();status=request('/bci/device/status');latencies.append((time.monotonic()-t)*1000)
                    assert status['streaming'];time.sleep(.03)
                classification=wait(classify_id)
                t=time.monotonic();request('/bci/recording/stop');stops.append((time.monotonic()-t)*1000)
                t=time.monotonic();request('/bci/recording/start');starts.append((time.monotonic()-t)*1000)
                time.sleep(1.1)
                t=time.monotonic();request('/bci/recording/stop');stops.append((time.monotonic()-t)*1000)
                segments=request('/bci/recording/list')['segments'];assert len(segments)==2
                import pyedflib
                for seg in segments:
                    with pyedflib.EdfReader(seg['filePath']) as reader:
                        assert reader.signals_in_file==32 and reader.getSampleFrequency(0)==2000
                        assert np.isfinite(reader.readSignal(0)).all()
                request('/bci/stream/stop');request('/bci/device/disconnect')
                result=dict(mode='virtual replay source sidecar; not Windows/hardware/UI',channels=32,samplingRate=2000,
                    statusRequests=len(latencies),statusP95Ms=float(np.percentile(latencies,95)),statusMaxMs=max(latencies),
                    recordingStartMs=starts,recordingStopMs=stops,previewMedianBytes=float(np.median(sizes)),
                    classificationEngine=classification['engine'],segments=len(segments),bdfValidated=True)
                assert max(latencies)<1000, result
                print(json.dumps(result,ensure_ascii=False,indent=2))
                return 0
            finally:
                child.terminate()
                try:child.wait(timeout=3)
                except subprocess.TimeoutExpired:child.kill();child.wait()
if __name__=='__main__':raise SystemExit(main())
