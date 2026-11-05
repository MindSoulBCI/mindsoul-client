import tempfile
import unittest
from unittest.mock import patch

from bci_py.service import RealSidecarService
from test_contact_quality import Adapter


class ContactOverrideTests(unittest.TestCase):
    def request(self, service, path, payload=None):
        return service.handle_request({'id': 'override', 'path': path, 'payload': payload or {}})[0]

    def service(self):
        adapter = Adapter()
        adapter.connect()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service = RealSidecarService(adapter=adapter, recording_base_dir=folder.name)
        self.addCleanup(service._disconnect_device)
        return service, adapter

    def test_explicit_override_allows_failed_quality_without_faking_pass(self):
        service, adapter = self.service()
        adapter.raw = {'C3': 0, 'CZ': 0, 'C4': 0, 'A1': 0, 'A2': 0}
        self.request(service, '/bci/device/contact-policy', {'quietConfirmed': True})
        measured = self.request(service, '/bci/device/impedance')
        self.assertFalse(measured['payload']['impedance']['summary']['passed'])
        enabled = self.request(service, '/bci/device/contact-override', {'enabled': True})
        self.assertTrue(enabled['payload']['contactOverride']['enabled'])
        service._require_contact_ready()
        self.assertFalse(service._contact_snapshot['summary']['passed'])
        audit = service._contact_quality_audit()
        self.assertEqual(audit['mode'], 'operator_override')
        self.assertFalse(audit['qualityPassed'])

    def test_override_is_device_scoped_and_rejected_when_sdk_is_faulted(self):
        service, adapter = self.service()
        snapshot = adapter.status_snapshot
        adapter.status_snapshot = lambda: {**snapshot(), 'contactReadFaulted': True}
        denied = self.request(service, '/bci/device/contact-override', {'enabled': True})
        self.assertEqual(denied['payload']['code'], 'SDK_NOT_READY')
        adapter.status_snapshot = snapshot
        self.assertEqual(self.request(service, '/bci/device/contact-override', {'enabled': True})['kind'], 'response')
        service._disconnect_device()
        self.assertFalse(service._contact_override['enabled'])

    def test_pony_override_requires_exit_from_vendor_impedance_mode(self):
        service, adapter = self.service()
        adapter.profile = 'neuracle_w3_parrot32'
        denied = self.request(service, '/bci/device/contact-override', {'enabled': True})
        self.assertEqual(denied['payload']['code'], 'VENDOR_MODE_CONFIRMATION_REQUIRED')
        allowed = self.request(service, '/bci/device/contact-override', {'enabled': True, 'vendorModeExited': True})
        self.assertEqual(allowed['kind'], 'response')
        self.assertTrue(allowed['payload']['contactOverride']['enabled'])

    def test_real_only_request_refuses_simulator_before_adapter_read(self):
        service,adapter=self.service()
        with patch('bci_py.service.os.environ', {'BCI_SDK_MODE':'simulator'}):
            result=self.request(service,'/bci/device/contact-override',{'enabled':True,'requireHardware':True})
            self.assertEqual(result['payload']['code'],'REAL_DEVICE_REQUIRED')
            result=self.request(service,'/bci/stream/start',{'requireHardware':True})
            self.assertEqual(result['payload']['code'],'REAL_DEVICE_REQUIRED')
            self.assertFalse(service._broadcast_eeg)

    def test_failed_quality_risk_override_keeps_current_hardware_source(self):
        service,adapter=self.service()
        adapter.raw={'C3':0,'CZ':0,'C4':0}
        with patch('bci_py.service.os.environ', {'BCI_SDK_MODE':'hardware'}):
            service._device_profile_id='boruien_eeg32pro'
            original=service.adapter
            result=self.request(service,'/bci/device/contact-override',{'enabled':True,'requireHardware':True})
            self.assertEqual(result['kind'],'response')
            self.assertIs(service.adapter,original)
            self.assertEqual(result['payload']['dataSource'],'boruien_eeg32pro')
            self.assertTrue(result['payload']['contactOverride']['enabled'])


if __name__ == '__main__':
    unittest.main()
