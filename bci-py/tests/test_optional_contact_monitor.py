import tempfile
import threading
import unittest
from bci_py.service import RealSidecarService
from test_contact_quality import Adapter

class OptionalContactMonitorTests(unittest.TestCase):
    def service(self,profile='boruien_eeg32pro'):
        adapter=Adapter();adapter.profile=profile;adapter.connect()
        adapter.mapping_snapshot=lambda:{'activeHardwareChannels':[1,2,3,4,5]}
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        s=RealSidecarService(adapter=adapter,recording_base_dir=folder.name);self.addCleanup(s._disconnect_device)
        return s,adapter
    def request(self,s,path,p=None):return s.handle_request({'id':'optional','path':path,'payload':p or {}})[0]
    def test_monitor_and_record_without_a_measurement_keep_unmeasured_audit(self):
        for profile in ('boruien_eeg32pro','neuracle_w3_parrot32'):
            with self.subTest(profile=profile):
                s,a=self.service(profile)
                self.assertEqual(self.request(s,'/bci/stream/start')['kind'],'response')
                self.assertEqual(a.calls,0)
                self.assertEqual(s._contact_quality_audit()['mode'],'not_measured')
                self.assertFalse(s._contact_quality_audit()['qualityPassed'])
                r=self.request(s,'/bci/recording/start',{'sessionId':'unmeasured'})
                self.assertEqual(r['kind'],'response',r)
                self.assertFalse(s._contact_quality_audit()['qualityPassed'])
                self.request(s,'/bci/recording/stop')
    def test_measured_failure_does_not_block_or_turn_green(self):
        s,a=self.service();self.request(s,'/bci/device/contact-policy',{'quietConfirmed':True})
        r=self.request(s,'/bci/device/impedance');self.assertFalse(r['payload']['impedance']['summary']['passed'])
        self.assertEqual(self.request(s,'/bci/stream/start')['kind'],'response')
        self.assertEqual(s._contact_quality_audit()['mode'],'not_passed')
        self.assertFalse(s._contact_snapshot['summary']['passed'])
    def test_three_profiles_allow_unmeasured_state_but_hardware_faults_still_block(self):
        for profile in ('boruien_eeg32pro','neuracle_w3_parrot32','huiren_eegpro32'):
            s,a=self.service(profile);s._require_contact_ready()
            snapshot=a.status_snapshot;a.status_snapshot=lambda:{**snapshot(),'contactReadFaulted':True}
            with self.assertRaises(RuntimeError):s._require_contact_ready()
    def test_stream_and_measurement_remain_mutually_exclusive(self):
        s,a=self.service();self.request(s,'/bci/stream/start')
        self.assertEqual(self.request(s,'/bci/device/impedance')['payload']['code'],'IMPEDANCE_BUSY')
        self.assertEqual(a.calls,0);self.request(s,'/bci/stream/stop')
        self.assertEqual(self.request(s,'/bci/device/impedance')['kind'],'response')
        self.assertTrue(s._contact_io_lock.acquire(False))
        try:self.assertEqual(self.request(s,'/bci/stream/start')['payload']['code'],'IMPEDANCE_BUSY')
        finally:s._contact_io_lock.release()
