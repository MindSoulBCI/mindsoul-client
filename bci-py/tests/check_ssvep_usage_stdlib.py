"""Exercise the real accounting wrapper without loading a vendor SDK."""
import ast
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parents[1] / 'bci_py'
namespace = {'input_usage': runpy.run_path(str(ROOT/'model_usage.py'))['input_usage'], 'Dict':dict, 'Any':object, 'Tuple':tuple, 'List':list}
tree = ast.parse((ROOT/'service.py').read_text(encoding='utf-8'))
cls = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='RealSidecarService')
method = next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='handle_request')
exec(compile(ast.Module(body=[method],type_ignores=[]),str(ROOT/'service.py'),'exec'),namespace)
class AccountingTest(unittest.TestCase):
 def run_window(self,target,mode='meter'):
  fake=SimpleNamespace(_handle_request=lambda request:({'kind':'response','payload':{'channels':['O1','OZ','O2'],'samplingRate':500,'windowTime':3,'calibrationTarget':target,'updated':bool(target)}},[],False),_adapter_signal_profile=lambda:(['O1','OZ','O2'],500,None),_data_source=lambda:'offline_replay')
  return namespace['handle_request'](fake,{'id':'window','path':'/xr/ssvep/classify','payload':{'usageMode':mode}})[0]['payload']
 def check_target(self,target):
  usage=self.run_window(target)['model_input_usage']
  self.assertEqual(usage,dict(requestId='window',taskType='SSVEP',channelCount=3,samplingRateHz=500.,validSamples=1500,sourceType='offline_replay',usageMode='meter'))
 def test_calibration_a(self):self.check_target('A')
 def test_calibration_b(self):self.check_target('B')
 def test_prediction(self):self.check_target(None)
 def test_test_mode_does_not_submit_usage(self):self.assertNotIn('model_input_usage',self.run_window('A','test'))
if __name__=='__main__':unittest.main()
