import json
from pathlib import Path
import tempfile
import time
import unittest
import zipfile
import numpy as np
from bci_py.mi_workbench import MIWorkbench, LABELS, features, train_dataset


class Recorder:
    def __init__(self): self.events = []; self.started = []; self.stopped = []
    def start_training(self, ident, paradigm, name, **kwargs):
        self.started.append(ident); return {'filePath': 'test.bdf'}
    def stop_training(self, ident):
        self.stopped.append(ident); return {'filePath': '', 'sessionId': ident}
    def write_marker(self, at, text, payload): self.events.append(payload)


def eeg(label=0, n=600, rate=300, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / rate
    mu = np.array([[19,4,4],[4,4,19],[8,8,8]])[label]
    beta = np.array([[4,4,4],[4,4,4],[8,8,8]])[label]
    return (mu[:,None]*np.sin(2*np.pi*10*t)+beta[:,None]*np.sin(2*np.pi*20*t)) * rng.uniform(.93,1.07) + rng.normal(0,.5,(3,n))


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.recorder = Recorder()
        self.w = MIWorkbench(self.temp.name, self.recorder)
        self.w.push(eeg(), ['C3','Cz','C4'], 300)
        self.config = dict(subject='test', blocks=3, perClass=3, channels=['C3','CZ','C4'], durations={'imagery':2})
    def tearDown(self):
        self.w.shutdown.set()
        if self.w.active: self.w.stop()
        self.temp.cleanup()
    def trial(self, x=None):
        self.w.next_trial()
        self.w.present('imagery')
        self.w.push(eeg() if x is None else x, ['C3','CZ','C4'], 300)
        self.w.phase_at = time.monotonic()-2
        self.w.present('rest')
    def test_plan_balanced_randomized_and_persisted(self):
        s=self.w.start(self.config,'simulator')
        self.assertEqual(s['remaining'],27)
        for block in range(3):
            group=[t['label'] for t in self.w.queue if t['block']==block]
            for l in LABELS: self.assertEqual(group.count(l),3)
        self.assertEqual(json.loads((self.w.folder/'session.json').read_text())['source'],'simulator')
    def test_exact_raw_epoch_and_quality(self):
        self.w.start(self.config,'simulator'); x=eeg(n=750)
        self.trial(x)
        t=self.w.session['trials'][0]
        self.assertTrue(t['accepted'])
        with np.load(self.w.folder/t['file'], allow_pickle=False) as raw:
            np.testing.assert_array_equal(raw['eeg'],x[:,:600])
        self.assertEqual(t['sampleEnd']-t['sampleStart'],600)
        preview=self.w.trial_preview(t['id'])
        self.assertEqual(preview['channelLabels'],['C3','CZ','C4'])
    def test_pause_invalidates_and_requeues_unfinished_only(self):
        self.w.start(self.config,'simulator'); self.w.next_trial(); before=len(self.w.queue)
        ident=self.w.current['id']; self.w.present('imagery'); self.w.pause('blink')
        self.assertEqual(len(self.w.queue),before+1)
        t=next(t for t in self.w.session['trials'] if t['id']==ident)
        self.assertFalse(t['accepted']); self.assertFalse(t['quality']['valid'])
        self.w.resume(); self.assertEqual(self.w.next_trial()['current']['label'],t['label'])
    def test_bad_quality_cannot_be_restored(self):
        self.w.start(self.config,'simulator'); self.trial(np.zeros((3,600))); self.w.stop()
        t=self.w.session['trials'][0]
        self.assertFalse(t['quality']['valid'])
        with self.assertRaisesRegex(ValueError,'不能恢复'):self.w.review(t['id'],True,'review')
    def test_review_audit_and_supplement_keeps_block(self):
        self.w.start(self.config,'simulator'); self.trial(); self.w.stop()
        t=self.w.session['trials'][0]
        self.w.review(t['id'],False,'actual movement reported')
        self.assertEqual(len(self.w.session['audit']),1)
        s=self.w.start({},'simulator',True)
        self.assertEqual(s['remaining'],135)
        self.assertEqual(sum(q['block']==2 for q in self.w.queue),45)
    def test_reload_export_and_stream_reset(self):
        self.w.start(self.config,'simulator'); self.trial(); self.w.stop()
        ident=self.w.session['id']; result=self.w.export()
        with zipfile.ZipFile(result['filePath']) as z:
            self.assertIn('session/session.json',z.namelist())
            self.assertTrue(any(n.endswith('.npz') for n in z.namelist()))
        self.w.load_session(ident); self.assertEqual(len(self.w.session['trials']),1)
        self.w.clear_signal(); self.assertFalse(self.w.status()['eegFresh']);self.assertEqual(self.w.total,0)
    def test_phase_order_and_stale_signal_rejected(self):
        self.w.start(self.config,'simulator'); self.w.next_trial()
        with self.assertRaisesRegex(ValueError,'顺序'):self.w.present('rest')
        self.w.stop();self.w.last_data_at=0
        with self.assertRaisesRegex(ValueError,'实时 EEG'):self.w.start(self.config,'simulator')
    def test_real_training_holdout_no_overlap_and_model_predictions(self):
        self.w.start(self.config,'simulator'); self.w.stop()
        s=self.w.session;s['trials']=[]
        for block in range(3):
            for cls,l in enumerate(LABELS):
                for j in range(15):
                    ident=f'b{block}-{l}-{j}';file=ident+'.npz'
                    np.savez_compressed(self.w.folder/file,eeg=eeg(cls,seed=block*100+cls*10+j))
                    s['trials'].append(dict(id=ident, file=file,block=block,label=l,accepted=True,quality={'valid':True}))
        file,meta=train_dataset(self.w.folder,s)
        r=meta['report'];self.assertEqual(r['accuracy'],1.)
        self.assertFalse(set(r['trainTrialIds']) & set(r['testTrialIds']))
        self.assertTrue(all(i.startswith('b2-') for i in r['testTrialIds']))
        self.w.load_model(file)
        for cls,l in enumerate(LABELS):
            self.w.ring.clear();self.w.push(eeg(cls,seed=900+cls),['C3','CZ','C4'],300)
            self.assertEqual(self.w.predict(.34)['label'],l)
        # Changing only held-out epochs must not change fitted training parameters.
        first=np.load(file,allow_pickle=False)['weights'].copy()
        for t in s['trials']:
            if t['block']==2: np.savez_compressed(self.w.folder/t['file'],eeg=eeg(0,seed=77))
        second,_=train_dataset(self.w.folder,s)
        np.testing.assert_array_equal(first,np.load(second,allow_pickle=False)['weights'])
    def test_training_auto_selects_three_class_model_and_catalogue(self):
        self.w.start(self.config,'simulator'); self.w.stop()
        s=self.w.session
        for block in range(3):
            for cls,label in enumerate(LABELS):
                for j in range(15):
                    ident=f'auto-{block}-{label}-{j}'
                    np.savez_compressed(self.w.folder/(ident+'.npz'),eeg=eeg(cls,seed=block*100+cls*10+j))
                    s['trials'].append(dict(id=ident,file=ident+'.npz',block=block,label=label,accepted=True,quality={'valid':True}))
        self.w.train(usage_mode="meter",name="被试甲 · 个体模型")
        deadline=time.monotonic()+10
        while self.w.status()['job']['state']=='running' and time.monotonic()<deadline:
            time.sleep(.02)
        state=self.w.status()
        self.assertEqual(state['job']['state'],'done',state['job'])
        self.assertEqual(state['job']['model_input_usage']['usageMode'], 'meter')
        self.assertEqual(state['model']['labels'],['left','right','rest'])
        self.assertEqual(self.w.model['weights'].shape,(3,6))
        self.assertEqual(np.shape(state['model']['report']['confusion']),(3,3))
        entries=self.w.models();self.assertEqual(entries[0]['subject'],'test');self.assertEqual(entries[0]['name'],'被试甲 · 个体模型')
        self.w.rename_model(entries[0]['id'],'被试甲 · 第二次命名');self.assertEqual(self.w.models()[0]['name'],'被试甲 · 第二次命名')
        self.w.model=None
        self.w.select_model(entries[0]['id'])
        self.assertIsNotNone(self.w.model)
        with self.assertRaises(ValueError):self.w.select_model('../../bad')

    def test_legacy_four_class_sessions_are_not_silently_relabelled(self):
        self.w.start(self.config,'simulator');self.w.stop()
        self.w.session.pop('classes')
        with self.assertRaisesRegex(ValueError,'旧版'):self.w.train()
        with self.assertRaisesRegex(ValueError,'旧版'):self.w.start({},'simulator',True)

    def test_insufficient_data_does_not_fake_metrics(self):
        self.w.start(self.config,'simulator');self.w.stop()
        with self.assertRaisesRegex(ValueError,'左手.*训练试次.*30.*验证试次.*10'):train_dataset(self.w.folder,self.w.session)
    def test_reject_nonfinite_features_and_model_compatibility(self):
        with self.assertRaises(ValueError):features(np.full((3,600),np.nan),300)
        self.w.model={};self.w.model_meta={'samplingRate':2000,'channels':['C3','CZ','C4']}
        with self.assertRaisesRegex(ValueError,'不兼容'):self.w.predict()


class SidecarRouteTests(unittest.TestCase):
    def setUp(self):
        from bci_py.service import RealSidecarService
        from test_service import FakeAdapter
        self.temp = tempfile.TemporaryDirectory()
        self.service = RealSidecarService(adapter=FakeAdapter(), recording_base_dir=self.temp.name)
        self.w = self.service._mi_workbench
        self.w.push(eeg(), ['C3','CZ','C4'], 300)
    def tearDown(self):
        self.w.shutdown.set()
        if self.w.active:self.w.stop()
        self.temp.cleanup()
    def request(self, action, payload=None):
        return self.service.handle_request({'id':'test-mi','path':'/bci/mi/workbench/'+action,'payload':payload or {}})[0]
    def test_start_requires_live_stream_even_with_buffer(self):
        r=self.request('start',dict(subject='test',blocks=3,perClass=3))
        self.assertEqual(r['kind'],'error');self.assertIn('实时 EEG',r['payload']['message'])
    def test_mi_channels_are_not_gated_by_optional_contact_scope(self):
        self.service._broadcast_eeg=True
        self.service._device_profile_id='boruien_eeg32pro'
        self.service._contact_snapshot={'summary':{'passed':True},'requiredChannels':['C3']}
        r=self.request('start',dict(subject='test',channels=['C3','CZ','C4']))
        self.assertEqual(r['kind'],'response')
        self.assertEqual(self.w.session['contactQualityRuns'][-1]['requiredBeforeAcquisition'],False)
    def test_simulator_model_cannot_predict_on_real_source(self):
        self.w.model_meta={'source':'simulator'}
        r=self.request('predict')
        self.assertEqual(r['kind'],'error');self.assertIn('模拟器模型',r['payload']['message'])
    def test_status_and_heartbeat_never_read_sdk(self):
        count=self.service.adapter.reads
        self.assertEqual(self.request('status')['kind'],'response')
        self.assertEqual(self.request('heartbeat')['kind'],'response')
        self.assertEqual(self.service.adapter.reads,count)

if __name__ == '__main__':unittest.main()
