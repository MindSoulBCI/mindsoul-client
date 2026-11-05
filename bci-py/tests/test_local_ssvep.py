import threading
import time
import unittest
import numpy as np
from bci_py.local_ssvep import LocalSSVEP
from bci_py.project1_ssvep.classifier import _OnlineTDCA


class TestLocalSSVEP(unittest.TestCase):
    def predict(self, frequency=12, extra=None, labels=None, through_service=False):
        engine = LocalSSVEP()
        labels = labels or ['O1','OZ','O2']
        fs = 500
        rng = np.random.default_rng(7)
        engine.push(rng.normal(size=(3,125)),labels,fs)
        def feed():
            for k in range(8):
                time.sleep(.015)
                t=(np.arange(125)+k*125)/fs
                sig=np.sin(2*np.pi*frequency*t)+.6*np.sin(2*np.pi*2*frequency*t)
                engine.push(np.array([sig+.08*rng.normal(size=125) for _ in labels]),labels,fs)
        worker=threading.Thread(target=feed); worker.start()
        try:
            payload={'engine':'project1_online_tdca','freqs':[12,15],'window_time':1,**(extra or {})}
            if through_service:
                from bci_py.service import RealSidecarService
                service=RealSidecarService(adapter=object())
                service._local_ssvep=engine
                service._stream_thread=worker
                response=service._handle_xr_ssvep_classify({'id':'test','path':'/xr/ssvep/classify','payload':payload})
                self.assertEqual(response['kind'],'response')
                r=response['payload']
            else:
                r=engine.classify(payload,threading.Event())
            return r,engine
        finally:
            worker.join()

    def test_service_uses_project1_without_vendor_algorithm(self):
        r,_=self.predict(through_service=True)
        self.assertEqual(r['result'],1)
        self.assertEqual(r['engine'],'project1_online_tdca')

    def test_service_missing_stream_is_error_not_class_zero(self):
        from bci_py.service import RealSidecarService
        response=RealSidecarService(adapter=object())._handle_xr_ssvep_classify({'id':'test','path':'/xr/ssvep/classify','payload':{'engine':'project1_online_tdca'}})
        self.assertEqual(response['kind'],'error')
        self.assertNotIn('result',response['payload'])

    def test_two_frequencies_and_real_scores(self):
        for frequency,result in [(12,1),(15,2)]:
            r,_=self.predict(frequency)
            self.assertEqual(r['result'],result)
            self.assertTrue(r['accepted'])
            self.assertFalse(r['marginIsProbability'])
            self.assertEqual(r['processedSamplingRate'],250)

    def test_actual_target_does_not_change_prediction(self):
        a,_=self.predict(extra={'actualTarget':'12'})
        b,_=self.predict(extra={'actualTarget':'15'})
        self.assertEqual(a['result'],b['result'])
        np.testing.assert_allclose(a['scores'],b['scores'])

    def test_explicit_electrode_mapping(self):
        r,_=self.predict(extra={'channels':['CH01=O1','CH02=OZ','CH03=O2']},labels=['CH01','CH02','CH03'])
        self.assertEqual(r['result'],1)
        self.assertEqual(r['channels'],['O1','OZ','O2'])

    def test_threshold_can_abstain(self):
        r,_=self.predict(extra={'minScore':100})
        self.assertEqual(r['result'],0)
        self.assertIsNone(r['frequency'])

    def test_supervised_update_after_prediction(self):
        r,engine=self.predict(extra={'calibrationLabel':'A'})
        self.assertTrue(r['updated'])
        self.assertEqual(r['adaptationTrials'],1)
        self.assertEqual(engine.model._adaptation_trials,1)

    def test_missing_stale_and_unmapped_data_rejected(self):
        engine=LocalSSVEP()
        with self.assertRaisesRegex(RuntimeError,'新鲜 EEG'):
            engine.classify({},threading.Event())
        engine.push(np.ones((1,125)),['CH01'],500)
        with self.assertRaisesRegex(ValueError,'未映射'):
            engine.classify({'channels':['CH01']},threading.Event())
        engine.last_received=time.monotonic()-10
        with self.assertRaisesRegex(RuntimeError,'新鲜 EEG'):
            engine.classify({},threading.Event())

    def test_cancel_and_configuration_change_cancel_wait(self):
        for clear in [False,True]:
            engine=LocalSSVEP(); cancel=threading.Event()
            engine.push(np.ones((3,125)),['O1','OZ','O2'],500)
            def end():
                time.sleep(.02)
                if clear: engine.clear()
                else: cancel.set()
            worker=threading.Thread(target=end);worker.start()
            with self.assertRaisesRegex(RuntimeError,'取消'):
                engine.classify({},cancel)
            worker.join()

    def test_invalid_frequency_count_and_window(self):
        for payload in [{'freqs':[12]},{'freqs':[12,12]},{'freqs':[float('nan'),15]}, {'window_time':10}]:
            with self.assertRaises(ValueError):
                LocalSSVEP.parameters(payload)

    def test_optimized_block_math_matches_supplied_formula(self):
        rng=np.random.default_rng(4);n=30;c=3;s=2
        a,b,x=[rng.normal(size=(n,c)) for _ in range(3)]
        z=np.zeros((n,n));eye=np.eye(n)
        block=np.block([[z,z,-s*eye],[z,z,s*s*eye],[-s*eye,s*s*eye,(s-1)*s*eye]])
        tmp=np.vstack([a,b,x]);ac=a.T@x;bc=b.T@x
        expected=tmp.T@block@tmp
        actual=-s*(ac+ac.T)+s*s*(bc+bc.T)+(s-1)*s*(x.T@x)
        np.testing.assert_allclose(actual,expected,atol=1e-10)

    def test_flat_signal_is_not_valid_frequency(self):
        engine=LocalSSVEP();engine.push(np.zeros((3,125)),['O1','OZ','O2'],500)
        def feed():
            time.sleep(.02);engine.push(np.zeros((3,1000)),['O1','OZ','O2'],500)
        worker=threading.Thread(target=feed);worker.start()
        with self.assertRaisesRegex(ValueError,'平直'):
            engine.classify({'window_time':1},threading.Event())
        worker.join()

if __name__ == '__main__':
    unittest.main()
