import unittest
import time
from unittest.mock import patch
import numpy as np
from bci_py.contact_quality import normalize_boruien, quality_value
from bci_py.service import RealSidecarService
from bci_py.device_profiles import normalize_profile_config


class Adapter:
    channel_labels = ['C3', 'CZ', 'C4', 'A1', 'A2']
    sampling_rate = 1000
    chunk_samples = 100
    profile = 'boruien_eeg32pro'
    streaming = False
    connected = False
    calls = 0
    raw = {'C3': 50, 'CZ': 110, 'C4': 151, 'A1': 0, 'A2': 0}
    def status_snapshot(self):
        return {'status': 'connected' if self.connected else 'disconnected',
                'streaming': self.streaming, 'deviceProfileId': self.profile,
                'capabilities': {'impedance': self.profile == 'boruien_eeg32pro'}}
    def connect(self): self.connected = True
    def close(self): self.connected = False; self.streaming = False
    def start_stream(self): self.streaming = True
    def stop_stream(self): self.streaming = False
    def read_chunk(self):
        time.sleep(0.01)
        return np.zeros((5,100),dtype=np.float32), np.arange(100)/1000
    def get_impedance(self): self.calls += 1; return self.raw


class ContactQualityTests(unittest.TestCase):
    def test_exact_numeric_boundaries_and_invalid_values(self):
        for value, level in [(0,'poor'),(9.99,'poor'),(10,'good'),(100,'good'),(100.01,'acceptable'),(150,'acceptable'),(150.01,'poor'),(-1,'unknown'),(float('nan'),'unknown'),(float('inf'),'unknown'),(True,'unknown')]:
            self.assertEqual(quality_value(value)[1], level)

    def test_full_scope_excludes_ears_and_uses_microvolts(self):
        snap = normalize_boruien({'C3':50, 'C4':110, 'A1':0, 'A2':None}, ['C3','C4','A1','A2'])
        self.assertTrue(snap['summary']['levelsPassed'])
        self.assertEqual(snap['summary']['requiredTotal'],2)
        self.assertEqual(snap['channels'][0]['unit'], 'μV')
        self.assertFalse(snap['channels'][-1]['required'])

    def test_ears_required_only_for_ear_reference_and_aliases_are_physical(self):
        snap = normalize_boruien({'C3':'好','PO3':'较好','PO4':'差'},['C3','A1','A2'],ear_reference=True)
        self.assertFalse(snap['summary']['levelsPassed'])
        self.assertEqual(snap['channels'][1]['physicalLocation'],'A1')
        self.assertIsNone(snap['channels'][1]['value'])

    def test_scope_and_missing_readings_do_not_pass(self):
        raw={'C3':'好','CZ':'较好','C4':'差'}
        self.assertTrue(normalize_boruien(raw,['C3','CZ','C4'],['C3','CZ'])['summary']['levelsPassed'])
        self.assertFalse(normalize_boruien({'C3':'好'},['C3','C4'])['summary']['levelsPassed'])
        for selected in ([],['UNKNOWN'],['A1']):
            with self.assertRaises(ValueError): normalize_boruien(raw,['C3','CZ','C4','A1'],selected)
        with self.assertRaises(ValueError): normalize_boruien([50],['C3','C4'])

    def service(self):
        adapter=Adapter(); service=RealSidecarService(adapter=adapter)
        adapter.connect()  # Physical contact detection follows an explicit connection.
        self.addCleanup(service._disconnect_device)
        return service,adapter

    def request(self, service, path, payload=None):
        return service.handle_request({'id':'qc-test','path':path,'payload':payload or {}})[0]

    def approve(self, service):
        result=self.request(service,'/bci/device/contact-policy',{'requiredChannels':['C3','CZ'],'quietConfirmed':True})
        self.assertEqual(result['kind'],'response')
        for at in (100,103,106):
            with patch('bci_py.service.time.time',return_value=at):
                result=self.request(service,'/bci/device/impedance')
        self.assertTrue(result['payload']['impedance']['summary']['passed'])

    def test_stability_spacing_quiet_and_failures_reset_acceptance(self):
        service,adapter=self.service()
        self.request(service,'/bci/device/contact-policy',{'requiredChannels':['C3','CZ'],'quietConfirmed':True})
        for at,expected in [(100,1),(101,1),(103,2),(106,3)]:
            with patch('bci_py.service.time.time',return_value=at):
                result=self.request(service,'/bci/device/impedance')
            self.assertEqual(result['payload']['impedance']['stableReadings'],expected)
        adapter.raw={'C3':0,'CZ':120}
        with patch('bci_py.service.time.time',return_value=109):
            result=self.request(service,'/bci/device/impedance')
        self.assertFalse(result['payload']['impedance']['summary']['passed'])
        self.assertEqual(service._contact_streak,0)

    def test_backend_allows_monitor_without_acceptance_and_does_not_measure_automatically(self):
        service,adapter=self.service()
        result=self.request(service,'/bci/stream/start')
        self.assertEqual(result['kind'],'response')
        self.assertTrue(service._collection_active())
        self.assertEqual(adapter.calls,0)
        self.assertFalse(service._contact_quality_audit()['qualityPassed'])

    def test_freshness_and_policy_reset_and_device_disconnect(self):
        service,_=self.service(); self.approve(service)
        with patch('bci_py.service.time.time',return_value=110): service._require_contact_ready()
        with patch('bci_py.service.time.time',return_value=122):service._require_contact_ready()
        self.request(service,'/bci/device/contact-policy',{'quietConfirmed':True})
        self.assertIsNone(service._contact_snapshot)
        self.approve(service); service._disconnect_device()
        self.assertIsNone(service._contact_snapshot)
        self.assertFalse(service._contact_policy['quietConfirmed'])

    def test_measurement_never_calls_sdk_during_acquisition(self):
        service,adapter=self.service(); self.approve(service)
        service._broadcast_eeg=True
        calls=adapter.calls
        result=self.request(service,'/bci/device/impedance')
        self.assertEqual(result['kind'],'error')
        self.assertEqual(adapter.calls,calls)
        self.assertEqual(self.request(service,'/bci/device/contact-policy')['kind'],'error')

    def test_neuracle_external_check_uses_separate_rules(self):
        service,adapter=self.service(); adapter.profile='neuracle_w3_parrot32'
        self.assertEqual(self.request(service,'/bci/device/impedance')['kind'],'error')
        self.assertEqual(adapter.calls,0)
        self.assertEqual(self.request(service,'/bci/stream/start')['kind'],'response')
        self.request(service,'/bci/stream/stop')
        self.request(service,'/bci/device/contact-policy',{'externalVerified':True})
        service._require_contact_ready()
        self.assertIsNone(service._contact_snapshot)
        service._disconnect_device()
        self.assertFalse(service._external_contact_verified)

    def test_boruien_rejects_neuracle_settings_and_duplicate_labels(self):
        with self.assertRaises(ValueError): normalize_profile_config('boruien_eeg32pro',{'samplingRate':1000})
        with self.assertRaises(ValueError): normalize_profile_config('neuracle_w3_parrot32',{'channelCount':2,'channelLabels':['C3','c3']})

    def test_approved_scope_collects_without_detection_and_can_resume_without_recheck(self):
        service,adapter=self.service(); self.approve(service)
        service._contact_snapshot['updatedAt']=int(time.time()*1000)
        response=self.request(service,'/bci/stream/start')
        self.assertEqual(response['kind'],'response')
        self.assertTrue(service._broadcast_eeg)
        calls=adapter.calls
        self.assertEqual(self.request(service,'/bci/device/impedance')['kind'],'error')
        self.assertEqual(adapter.calls,calls)
        self.request(service,'/bci/stream/stop')
        self.assertEqual(self.request(service,'/bci/stream/start')['kind'],'response')

    def test_read_failure_invalidates_previous_green_snapshot(self):
        service,adapter=self.service(); self.approve(service)
        def fail(): raise RuntimeError('device read failure')
        adapter.get_impedance=fail
        result=self.request(service,'/bci/device/impedance')
        self.assertEqual(result['kind'],'error')
        self.assertIsNone(service._contact_snapshot)
        self.assertEqual(service._contact_streak,0)
