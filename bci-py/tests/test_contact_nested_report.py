import json
import unittest
from unittest.mock import patch
from bci_py.contact_quality import contact_raw_report, normalize_boruien
from bci_py.device_profiles import BORUIEN_CHANNEL_LABELS
from bci_py.service import RealSidecarService
from test_contact_quality import Adapter


def row(vpp=50, **extra):
    return {'band_power_45_55hz':20,'vpp_uv':vpp,'vpp_peak_to_peak_uv':vpp,
            'power_ok':True,'vpp_ok':True,'power_near_zero':False,'vpp_near_zero':False,
            'electrode_abnormal':False,'impedance_ok':True, **extra}


def report(rows, failed=0, abnormal=0):
    return {'sampling_rate':2000,'duration_sec':1.0,'n_channels':len(rows),
            'pass_count':len(rows)-failed,'fail_count':failed,'abnormal_count':abnormal,'channels':rows}


class NestedReportTests(unittest.TestCase):
    def test_numeric_indices_follow_current_eeg_rows_not_lexicographic_keys_or_another_montage(self):
        rows = {f'ch{i}':row(10+i) for i in reversed(range(1,33))}
        snap = normalize_boruien(report(rows),BORUIEN_CHANNEL_LABELS,sampling_rate=2000)
        self.assertEqual(snap['summary']['unknown'],0)
        self.assertEqual(snap['channels'][0]['sdkChannel'],'ch1')
        self.assertEqual(snap['channels'][0]['channel'],'FP2')
        self.assertEqual(snap['channels'][9]['channel'],'C3')
        self.assertEqual(snap['channels'][9]['value'],20)
        self.assertEqual(snap['channels'][9]['sdkChannel'],'ch10')
        self.assertEqual(snap['channels'][29]['physicalLocation'],'A1')
        self.assertFalse(snap['channels'][29]['required'])
        self.assertTrue(snap['summary']['levelsPassed'])
        self.assertFalse(snap['summary']['passed'])

    def test_observed_ch1_metrics_are_red_and_both_native_measurements_are_preserved(self):
        for robust, raw_peak, power, abnormal in [(1208.664218401148,2287.703097269783,21796.62612104651,2),
                                                  (2872.289624104361,4421.024397962486,20117.336200762555,1)]:
            rows={f'ch{i}':row(robust,power_ok=False,vpp_ok=False,impedance_ok=False) for i in range(1,33)}
            rows['ch1'].update(vpp_peak_to_peak_uv=raw_peak,band_power_45_55hz=power)
            snap=normalize_boruien(report(rows,failed=32,abnormal=abnormal),BORUIEN_CHANNEL_LABELS,sampling_rate=2000)
            self.assertEqual(snap['channels'][0]['level'],'poor')
            self.assertEqual(snap['channels'][0]['value'],raw_peak)
            self.assertEqual(snap['channels'][0]['rawPeakToPeakUv'],raw_peak)
            self.assertEqual(snap['summary']['poor'],32)
            self.assertFalse(snap['summary']['levelsPassed'])
            self.assertEqual(snap['diagnostics']['sdkReport']['fail_count'],32)

    def test_export_keeps_all_nested_channels_and_flags_as_structured_json(self):
        raw=report({f'ch{i}':row(10+i) for i in range(1,33)})
        evidence=json.loads(json.dumps(contact_raw_report(raw),ensure_ascii=False))
        nested=next(e['value'] for e in evidence['entries'] if e['key']=='channels')
        self.assertIsInstance(nested,dict)
        self.assertEqual(len(nested),32)
        self.assertEqual(nested['ch32']['vpp_uv'],42)
        self.assertIs(nested['ch32']['impedance_ok'],True)
        self.assertFalse(evidence['truncated'])

    def test_depth_and_collection_limits_are_explicit_in_export(self):
        evidence=contact_raw_report({'channels':{f'ch{i}':row() for i in range(1,101)}})
        self.assertTrue(evidence['truncated'])
        nested=next(e['value'] for e in evidence['entries'] if e['key']=='channels')
        self.assertEqual(len(nested),64)
        raw={};raw['self']=raw
        self.assertTrue(contact_raw_report(raw)['truncated'])

    def test_documented_peak_to_peak_rule_is_separate_from_sdk_flags(self):
        for flags in ({'power_ok':False},{'impedance_ok':False},{'electrode_abnormal':True},{'vpp_near_zero':True}):
            snap=normalize_boruien(report({'ch1':row(**flags)},failed=1),['C3'])
            self.assertEqual(snap['channels'][0]['level'],'good')
            self.assertTrue(snap['summary']['levelsPassed'])
            self.assertTrue(snap['channels'][0]['failureReasons'])
        snap=normalize_boruien(report({'ch1':row(50,vpp_peak_to_peak_uv=160)},failed=1),['C3'])
        self.assertEqual(snap['channels'][0]['level'],'poor')
        self.assertEqual(snap['channels'][0]['value'],160)

    def test_robust_only_report_cannot_substitute_for_raw_peak_to_peak(self):
        snap=normalize_boruien(report({'ch1':{'vpp_uv':50}},failed=1),['C3'])
        self.assertEqual(snap['channels'][0]['level'],'unknown')
        self.assertFalse(snap['summary']['levelsPassed'])

    def test_invalid_counts_rates_duplicate_indices_and_mixed_names_are_rejected(self):
        raw=report({'ch1':row(),'ch2':row()})
        for change in ({'n_channels':32},{'sampling_rate':1000},{'pass_count':-1},{'pass_count':1}):
            with self.assertRaises(ValueError):normalize_boruien({**raw,**change},['C3','CZ'],sampling_rate=2000)
        for rows in ({'ch0':row(),'ch2':row()},{'ch1':row(),'ch01':row()}, {'ch1':row(),'CZ':row()}):
            with self.assertRaises(ValueError):normalize_boruien(report(rows),['C3','CZ'])

    def test_partial_return_keeps_missing_channel_unknown_and_cannot_pass(self):
        raw=report({'ch1':row(),'ch2':row()});del raw['channels']['ch2']
        snap=normalize_boruien(raw,['C3','CZ'])
        self.assertEqual(snap['summary']['requiredUnknown'],1)
        self.assertFalse(snap['summary']['levelsPassed'])

    def test_named_nested_rows_and_flat_legacy_levels_still_work(self):
        snap=normalize_boruien(report({'C3':row(),'CZ':row(110),'C4':row(151)}),['C3','CZ','C4'],['C3','CZ'])
        self.assertTrue(snap['summary']['levelsPassed'])
        self.assertEqual(snap['channels'][1]['level'],'acceptable')
        flat=normalize_boruien({'C3':'好','CZ':'较好'},['C3','CZ'])
        self.assertTrue(flat['summary']['levelsPassed'])

    def test_nested_green_requires_three_spaced_reads_and_one_failure_resets_acceptance(self):
        adapter=Adapter();adapter.channel_labels=['C3','CZ'];adapter.sampling_rate=2000
        adapter.raw=report({'ch1':row(),'ch2':row(110)})
        service=RealSidecarService(adapter=adapter);adapter.connect()
        self.addCleanup(service._disconnect_device)
        def request(path,payload=None):return service.handle_request({'id':'nested','path':path,'payload':payload or {}})[0]
        request('/bci/device/contact-policy',{'quietConfirmed':True})
        for at,expected in ((100,1),(101,1),(103,2),(106,3)):
            with patch('bci_py.service.time.time',return_value=at):out=request('/bci/device/impedance')
            self.assertEqual(out['payload']['impedance']['stableReadings'],expected)
        self.assertTrue(out['payload']['impedance']['summary']['passed'])
        adapter.raw=report({'ch1':row(151,power_ok=False,impedance_ok=False),'ch2':row()},failed=1)
        with patch('bci_py.service.time.time',return_value=109):out=request('/bci/device/impedance')
        self.assertFalse(out['payload']['impedance']['summary']['passed'])
        self.assertEqual(service._contact_streak,0)


if __name__=='__main__':unittest.main()
