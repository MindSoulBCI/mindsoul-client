"""Loopback TCP using official HEEG wire layout, through real service and BDF writer."""
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
import numpy as np
from bci_py.neuracle_adapter import NeuracleTcpAdapter
from bci_py.service import RealSidecarService
from test_neuracle_stream import packet


class Forwarder:
    def __init__(self, legacy=False, corrupt=False, channels=32):
        self.channels = channels
        self.legacy,self.corrupt=legacy,corrupt
        self.server=socket.socket();self.server.bind(('127.0.0.1',0));self.port=self.server.getsockname()[1]
        self.server.listen(1);self.stop=threading.Event();self.client=None;self.sent=0
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        try:
            self.client,_=self.server.accept()
            start=time.monotonic()
            while not self.stop.is_set():
                chunk=[]
                for _ in range(50):
                    i=self.sent;t=i/1000
                    values=[20*np.sin(2*np.pi*(8+c%5)*t)+c/10 for c in range(self.channels)]
                    trigger=7 if 600 <= i%1000 < 620 else 0
                    raw=packet(values,trigger=trigger,legacy=self.legacy)
                    if self.corrupt and i==800:raw=raw[:-2]+b'XX'
                    chunk.append(raw);self.sent+=1
                data=b''.join(chunk)
                # Deliberate splits in the header and data payload.
                self.client.sendall(data[:3]);self.client.sendall(data[3:37]);self.client.sendall(data[37:])
                self.stop.wait(max(0,start+self.sent/1000-time.monotonic()))
        except OSError:pass
    def close(self):
        self.stop.set()
        for sock in [self.client,self.server]:
            if sock:
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                sock.close()
        self.thread.join(2)


class IntegrationTests(unittest.TestCase):
    def test_auto_22_channels_reaches_display_algorithms_and_bdf(self):
        server = Forwarder(channels=22)
        with tempfile.TemporaryDirectory() as folder:
            a = NeuracleTcpAdapter(port=server.port, channel_labels=[f'CH{i:02d}' for i in range(1,33)],
                stream_format='auto', auto_detect_channels=True)
            s = RealSidecarService(adapter=a, recording_base_dir=folder)
            def call(path, payload=None):
                response, _, _ = s.handle_request({'id':path, 'path':path, 'payload':payload or {}})
                self.assertEqual(response['kind'], 'response', response)
                return response['payload']
            try:
                call('/bci/device/connect'); self.wait(a.is_connected)
                call('/bci/device/contact-policy', {'externalVerified':True})
                call('/bci/stream/start')
                filename = call('/bci/recording/start')['filePath']
                self.wait(lambda:s._seq >= 2)
                self.assertEqual(call('/bci/device/status')['channelCount'], 22)
                self.assertEqual(len(s._mi_workbench.labels), 22)
                call('/bci/recording/stop'); call('/bci/stream/stop')
                import pyedflib
                with pyedflib.EdfReader(filename) as reader:
                    self.assertEqual(reader.signals_in_file, 22)
                    self.assertEqual(reader.getSampleFrequency(0), 1000)
                    self.assertGreater(np.ptp(reader.readSignal(0)), 10)
            finally:
                s._disconnect_device(); s._mi_workbench.shutdown.set(); server.close()

    @staticmethod
    def wait(predicate,timeout=5):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.01)
        raise AssertionError('Timed out waiting for integration state')

    def run_pipeline(self,legacy=False):
        server=Forwarder(legacy)
        with tempfile.TemporaryDirectory() as folder:
            a=NeuracleTcpAdapter(host='127.0.0.1',port=server.port,sampling_rate=1000,
                channel_labels=[f'CH{i:02d}' for i in range(1,33)],stream_format='heeg_2021' if legacy else 'auto')
            service=RealSidecarService(adapter=a,recording_base_dir=folder)
            def call(path,payload=None):
                r,_,_=service.handle_request({'id':path,'path':path,'payload':payload or {}})
                self.assertEqual(r['kind'],'response',r);return r['payload']
            try:
                call('/bci/device/connect');self.wait(a.is_connected)
                call('/bci/device/contact-policy',{'externalVerified':True})
                call('/bci/stream/start')
                file=call('/bci/recording/start')['filePath']
                # Adapter returns before the stream worker writes EEG and markers.
                self.wait(lambda:service._seq>=2)
                state=call('/bci/device/status')
                self.assertTrue(state['dataValidated']);self.assertEqual(state['channelCount'],32);self.assertEqual(state['samplingRate'],1000)
                self.assertEqual(state['streamFormat'],'heeg_2021' if legacy else 'heeg_2024')
                self.assertTrue(service._local_ssvep.signature)
                self.assertEqual(service._mi_workbench.rate,1000)
                events=service.drain_messages()
                self.assertTrue(any(m['path']=='/bci/eeg/push' for m in events))
                self.assertTrue(any(m['path']=='/bci/marker/hardware' and m['payload']['trigger']==7 for m in events))
                call('/bci/recording/stop');call('/bci/stream/stop');call('/bci/device/disconnect')
                import pyedflib
                with pyedflib.EdfReader(file) as reader:
                    self.assertEqual(reader.signals_in_file,32);self.assertEqual(reader.getSampleFrequency(0),1000)
                    x=reader.readSignal(0);self.assertTrue(np.isfinite(x).all());self.assertGreater(np.ptp(x),10)
                    self.assertTrue(any(str(t).startswith('TRG:7') for t in reader.readAnnotations()[2]))
            finally:
                service._disconnect_device();service._mi_workbench.shutdown.set();server.close()

    def test_2024_auto_tcp_to_preview_algorithms_markers_and_bdf(self):self.run_pipeline()
    def test_2021_tcp_to_preview_algorithms_markers_and_bdf(self):self.run_pipeline(True)

    def test_corrupt_packet_stops_and_closes_recording(self):
        server=Forwarder(corrupt=True)
        with tempfile.TemporaryDirectory() as folder:
            a=NeuracleTcpAdapter(host='127.0.0.1',port=server.port,channel_labels=[f'CH{i:02d}' for i in range(1,33)],stream_format='heeg_2024')
            s=RealSidecarService(adapter=a,recording_base_dir=folder)
            try:
                a.connect();s._external_contact_verified=True
                s.handle_request({'id':'start','path':'/bci/stream/start'})
                r,_,_=s.handle_request({'id':'record','path':'/bci/recording/start'})
                self.assertEqual(r['kind'],'response');file=r['payload']['filePath']
                self.wait(lambda:s._status=='error')
                self.wait(lambda:not s._recording_manager.status()['recording'])
                self.assertIn('包尾',s._error)
                import pyedflib
                with pyedflib.EdfReader(file) as reader:self.assertEqual(reader.getSampleFrequency(0),1000)
            finally:
                s._disconnect_device();s._mi_workbench.shutdown.set();server.close()

if __name__=='__main__':unittest.main()
