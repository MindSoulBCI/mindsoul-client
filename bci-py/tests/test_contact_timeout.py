"""Regression for the 2026-10-12 WEEGO read that blocked all stdio replies."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from bci_py.device_adapter import DeviceAdapter
from bci_py.service import RealSidecarService
from test_device_adapter import FakeAcquisition


def make_hanging_service(folder):
    class SDK(FakeAcquisition):
        def get_device_impedance(self):
            time.sleep(60)
        def disconnect_device(self):
            time.sleep(60)
    a=DeviceAdapter(sdk=SDK(),sleep_fn=lambda _:None,udp_sender=lambda *args:None)
    a.CONTACT_TIMEOUT_SEC=.4
    a.DISCONNECT_TIMEOUT_SEC=.05
    a.connect()
    return RealSidecarService(adapter=a,recording_base_dir=folder)


class ContactTimeoutTests(unittest.TestCase):
    def adapter(self,sdk,**kwargs):
        a=DeviceAdapter(sdk=sdk,sleep_fn=lambda _:None,udp_sender=lambda *args:None,**kwargs)
        a.CONTACT_TIMEOUT_SEC=.1
        a.DISCONNECT_TIMEOUT_SEC=.05
        a.connect()
        return a

    def test_wake_precedes_contact_read_without_starting_acquisition(self):
        sdk=FakeAcquisition();events=[]
        def read():
            self.assertTrue(events,'The SDK needs incoming EEG before peak-to-peak')
            events.append('read');return [50.0]*32
        sdk.get_device_impedance=read
        a=DeviceAdapter(sdk=sdk,sleep_fn=lambda t:events.append(('warmup',t)),
            udp_sender=lambda payload,host,port:events.append((payload,host,port)))
        a.connect();self.assertEqual(events,[])
        self.assertEqual(a.get_impedance(),[50.0]*32)
        self.assertEqual(events[0],(b'\xbb\x66\x01','127.0.0.1',8080))
        self.assertEqual(events[-1],'read');self.assertFalse(a.streaming)
        a.close()

    def test_hanging_read_times_out_and_rejects_overlap_or_cached_success(self):
        entered=threading.Event();release=threading.Event();sdk=FakeAcquisition();calls=[]
        def read():entered.set();calls.append(1);release.wait(3);return [50.0]*32
        sdk.get_device_impedance=read;a=self.adapter(sdk)
        try:
            started=time.monotonic()
            with self.assertRaisesRegex(TimeoutError,'未返回'):a.get_impedance()
            self.assertLess(time.monotonic()-started,.7)
            self.assertTrue(a.pending_io);self.assertTrue(a.status_snapshot()['contactReadFaulted'])
            with self.assertRaises(RuntimeError):a.get_impedance()
            self.assertEqual(len(calls),1)
            with self.assertRaises(RuntimeError):a.start_stream()
        finally:
            a.close();release.set();a._contact_worker.join(1)

    def test_hanging_disconnect_returns_and_blocks_new_connection(self):
        release=threading.Event();sdk=FakeAcquisition()
        sdk.disconnect_device=lambda:release.wait(3)
        a=self.adapter(sdk)
        try:
            started=time.monotonic();a.disconnect()
            self.assertLess(time.monotonic()-started,.5)
            self.assertEqual(a.status_snapshot()['status'],'disconnected')
            with self.assertRaises(RuntimeError):a.connect()
        finally:
            release.set();a._disconnect_worker.join(1)

    def late_result(self,action):
        entered=threading.Event();release=threading.Event();sdk=FakeAcquisition()
        def read():entered.set();release.wait(2);return [50.0]*32
        sdk.get_device_impedance=read;a=self.adapter(sdk);a.CONTACT_TIMEOUT_SEC=1
        with tempfile.TemporaryDirectory() as folder:
            s=RealSidecarService(adapter=a,recording_base_dir=folder);out=[]
            s.handle_request({'id':'policy','path':'/bci/device/contact-policy','payload':{'quietConfirmed':True}})
            t=threading.Thread(target=lambda:out.append(s.handle_request({'id':'read','path':'/bci/device/impedance'})[0]))
            t.start();self.assertTrue(entered.wait(1))
            try:
                if action=='disconnect':s._disconnect_device()
                else:s.handle_request({'id':'change','path':'/bci/device/contact-policy','payload':{'quietConfirmed':False}})
                release.set();t.join(2)
                self.assertFalse(t.is_alive());self.assertEqual(out[0]['kind'],'error')
                self.assertIsNone(s._contact_snapshot);self.assertEqual(s._contact_streak,0)
            finally:
                release.set();t.join(2);s._disconnect_device();s._mi_workbench.shutdown.set()

    def test_failed_disconnect_does_not_silently_reuse_old_sdk(self):
        sdk=FakeAcquisition();a=self.adapter(sdk)
        def failed():raise RuntimeError('socket close failed')
        sdk.disconnect_device=failed
        with self.assertRaisesRegex(RuntimeError,'close failed'):a.disconnect()
        with self.assertRaisesRegex(RuntimeError,'旧连接'):a.connect()
        self.assertTrue(a.status_snapshot()['disconnectFailed'])

    def test_disconnect_rejects_late_contact_result(self):self.late_result('disconnect')
    def test_policy_change_rejects_late_contact_result(self):self.late_result('policy')

    def test_stdio_status_ping_busy_and_disconnect_during_hanging_read(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            env=dict(os.environ,BCI_SDK_MODE='replay',BCI_LOG_DIR=folder,
                PYTHONPATH=str(root/'tests')+os.pathsep+str(root)+os.pathsep+os.environ.get('PYTHONPATH',''))
            boot="from test_contact_timeout import make_hanging_service;from bci_py import runtime;import sys;runtime.RealSidecarService=lambda:make_hanging_service(sys.argv[1]);runtime.run_stream()"
            log=(Path(folder)/'stderr.log').open('w')
            child=subprocess.Popen([sys.executable,'-u','-c',boot,folder],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,encoding='utf-8',env=env)
            replies=queue.Queue();cache={}
            def reader():
                for line in child.stdout:
                    try:replies.put(json.loads(line))
                    except ValueError:pass
            threading.Thread(target=reader,daemon=True).start()
            def send(ident,path,payload=None):
                child.stdin.write(json.dumps({'id':ident,'path':path,'payload':payload or {}})+'\n');child.stdin.flush()
            def wait(ident,timeout=5):
                deadline=time.monotonic()+timeout
                while ident not in cache:
                    item=replies.get(timeout=max(.01,deadline-time.monotonic()))
                    if item.get('replyTo'):cache[item['replyTo']]=item
                return cache.pop(ident)
            try:
                send('ping','/sys/ping');self.assertEqual(wait('ping')['kind'],'response')
                send('read','/bci/device/impedance');time.sleep(.08)
                started=time.monotonic();send('status','/bci/device/status');send('busy','/bci/device/impedance')
                self.assertEqual(wait('status')['kind'],'response');self.assertLess(time.monotonic()-started,.3)
                self.assertEqual(wait('busy')['payload']['code'],'IMPEDANCE_BUSY')
                failed=wait('read');self.assertEqual(failed['payload']['code'],'IMPEDANCE_READ_FAILED')
                self.assertIn('未返回',failed['payload']['message'])
                send('disconnect','/bci/device/disconnect');r=wait('disconnect')
                self.assertEqual(r['payload']['status'],'disconnected')
                send('switch','/bci/device/configure',{'profileId':'neuracle_w3_parrot32','config':{}})
                self.assertEqual(wait('switch')['payload']['code'],'DEVICE_CONFIG_BUSY')
                send('still','/sys/ping');self.assertEqual(wait('still')['kind'],'response')
            finally:
                child.terminate();child.wait(timeout=3)
                child.stdin.close();child.stdout.close();log.close()


if __name__=='__main__':unittest.main()
