import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from bci_py.contact_quality import contact_raw_report, normalize_boruien
from bci_py.device_adapter import DeviceAdapter
from bci_py.service import RealSidecarService
from test_contact_quality import Adapter
from test_device_adapter import FakeAcquisition


class ContactDiagnosticTests(unittest.TestCase):
    def service(self):
        adapter = Adapter()
        adapter.connected = True
        adapter.raw = {}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service = RealSidecarService(adapter=adapter, recording_base_dir=folder.name)
        self.addCleanup(service._disconnect_device)
        self.request(service, '/bci/device/contact-policy', {'quietConfirmed': True})
        self.request(service, '/bci/device/impedance')
        return service, adapter

    def request(self, service, path, payload=None):
        return service.handle_request({'id':'diag', 'path':path, 'payload':payload or {}})[0]

    def test_legacy_explicit_diagnostic_remains_restricted_but_normal_monitor_is_optional(self):
        service, adapter = self.service()
        result = self.request(service, '/bci/stream/start', {'diagnosticPreview': True})
        self.assertEqual(result['kind'], 'response')
        self.assertTrue(result['payload']['diagnosticPreview'])
        self.assertFalse(result['payload']['contactQuality']['summary']['passed'])
        self.assertTrue(adapter.streaming)
        deadline = time.monotonic() + 1
        messages = []
        while time.monotonic() < deadline and not any(m.get('path') == '/bci/eeg/push' for m in messages):
            time.sleep(.02)
            messages += service.drain_messages()
        self.assertTrue(any(m.get('path') == '/bci/eeg/push' for m in messages))
        for path in ('/bci/recording/start', '/bci/recording/training/start', '/bci/mi/model/train',
                     '/bci/mi/workbench/start', '/bci/mi/workbench/train', '/bci/mi/workbench/predict', '/xr/ssvep/classify'):
            result = self.request(service, path, {'sessionId':'diag', 'paradigm':'MI'})
            self.assertEqual(result['payload']['code'], 'DIAGNOSTIC_PREVIEW_ONLY', path)
        self.assertFalse(service._recording_manager.status()['recording'])
        self.assertEqual(self.request(service, '/bci/device/impedance')['kind'], 'error')
        self.request(service, '/bci/stream/stop')
        self.assertFalse(service._diagnostic_preview)
        self.assertEqual(self.request(service, '/bci/stream/start', {'diagnosticPreview':True})['kind'], 'error')

    def test_known_poor_or_partial_results_cannot_use_diagnostic_bypass(self):
        service, adapter = self.service()
        for raw in ({'C3':'差'}, {'C3':'好'}, {'C3':'好','CZ':'好','C4':'好'}):
            adapter.raw = raw
            self.request(service, '/bci/device/impedance')
            result = self.request(service, '/bci/stream/start', {'diagnosticPreview':True})
            self.assertEqual(result['kind'], 'error')
            self.assertFalse(service._diagnostic_preview)
        adapter.profile = 'neuracle_w3_parrot32'
        self.assertEqual(self.request(service, '/bci/stream/start', {'diagnosticPreview':True})['kind'], 'error')

    def test_pending_or_faulted_sdk_and_active_contact_call_block_diagnostic(self):
        service, adapter = self.service()
        snapshot = adapter.status_snapshot
        for field in ('sdkPendingOperation','contactReadFaulted','disconnectFailed'):
            adapter.status_snapshot = lambda f=field: {**snapshot(), f:True}
            result = self.request(service, '/bci/stream/start', {'diagnosticPreview':True})
            self.assertEqual(result['payload']['code'], 'SDK_NOT_READY')
        adapter.status_snapshot = snapshot
        entered = threading.Event()
        release = threading.Event()
        def read(): entered.set(); release.wait(2); return {}
        adapter.get_impedance = read
        worker = threading.Thread(target=lambda:self.request(service, '/bci/device/impedance'))
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            result = self.request(service, '/bci/stream/start', {'diagnosticPreview':True})
            self.assertEqual(result['payload']['code'], 'IMPEDANCE_BUSY')
        finally:
            release.set(); worker.join(2)

    def test_start_failure_does_not_leave_diagnostic_permission_or_fake_pass(self):
        service, adapter = self.service()
        adapter.start_stream = lambda: (_ for _ in ()).throw(RuntimeError('native failed'))
        self.assertEqual(self.request(service, '/bci/stream/start', {'diagnosticPreview':True})['kind'], 'error')
        self.assertFalse(service._diagnostic_preview)
        self.assertFalse(service._contact_snapshot['summary']['passed'])

    def test_raw_evidence_keeps_unmatched_keys_and_unrecognized_values_without_guessing(self):
        for raw, reason in [({},'empty_return'), ({'CH01':'好'},'channel_names_unmatched'),
                            ({'C3':'未初始化'},'values_unrecognized')]:
            snap = normalize_boruien(raw, ['C3','CZ'])
            self.assertEqual(snap['diagnostics']['reason'], reason)
            self.assertEqual(snap['diagnostics']['rawReturn'], contact_raw_report(raw))
            self.assertFalse(snap['summary']['levelsPassed'])
        snap = normalize_boruien({' c3 ':'好','CZ':'差'}, ['C3','CZ'])
        self.assertEqual(snap['channels'][0]['level'], 'good')
        self.assertEqual(snap['channels'][1]['level'], 'poor')
        bounded = contact_raw_report({str(i):'a'*1000 for i in range(100)})
        self.assertTrue(bounded['truncated'])
        self.assertEqual(len(bounded['entries']),64)
        self.assertLess(len(json.dumps(bounded)),22000)

    def test_raw_result_is_logged_even_when_normalization_cannot_match_any_channel(self):
        sdk = FakeAcquisition()
        sdk.get_device_impedance = lambda:{'unexpected-channel':'未初始化'}
        a = DeviceAdapter(sdk=sdk, sleep_fn=lambda _:None, udp_sender=lambda *args:None)
        a.connect()
        try:
            with self.assertLogs('bci_py.device_adapter',level='INFO') as logs:
                a.get_impedance()
            line = next(line for line in logs.output if 'BORUIEN_CONTACT_RAW ' in line)
            evidence = json.loads(line.split('BORUIEN_CONTACT_RAW ',1)[1])
            self.assertEqual(evidence['entries'][0]['key'],'unexpected-channel')
            self.assertEqual(evidence['entries'][0]['value'],'未初始化')
        finally:
            a.close()


if __name__ == '__main__':
    unittest.main()
