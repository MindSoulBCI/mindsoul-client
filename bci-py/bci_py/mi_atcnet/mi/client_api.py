"""与客户端无关的适配入口，可接收电极名称或已确认的 CH 编号。"""
from dataclasses import asdict
from pathlib import Path
import numpy as np
from .edapt import EDAPTOnlineMI
from .preprocessing import MIPreprocessor
from ..eeg.channel import MIChannelSelector

class MIClient:
    def __init__(self,checkpoint=None,device='auto',project_root=None):
        self.root=Path(project_root) if project_root else Path(__file__).resolve().parents[1]
        checkpoint=checkpoint or self.root/'data/checkpoints/edapt_atcnet_bnci_3class.pt'
        self.runtime=EDAPTOnlineMI(self.root,checkpoint,device)
        self.selector=MIChannelSelector.from_json(self.root/'config/channel.json')
        self.preprocessor=MIPreprocessor()
    def _select(self,eeg_uv,channel_names):
        x=np.asarray(eeg_uv);names=list(channel_names)
        if x.ndim!=2 or x.shape[0]!=len(names) or len(names)!=len(set(names)):raise ValueError('Invalid channel array/names')
        wanted=self.runtime.channel_names
        if set(wanted).issubset(names):return x[[names.index(n) for n in wanted]]
        return self.selector.select(x,names,250).data
    def predict(self,eeg_uv,channel_names,sampling_rate,window='mi'):
        """mi: 四秒数据；full: 从本地 trial t=0 开始，至少含 t=8 秒。
        返回 cue_id 为 1/2/3；predicted_id 为内部 0/1/2。
        """
        x=self._select(eeg_uv,channel_names)
        if window=='mi':epoch=self.preprocessor.from_mi_window(x,self.runtime.channel_names,sampling_rate,1000)
        elif window=='full':epoch=self.preprocessor.from_full_trial(x,self.runtime.channel_names,sampling_rate,1000)
        else:raise ValueError('window must be mi or full')
        p=self.runtime.predict(epoch);return {**asdict(p),'cue_id':p.predicted_id+1}
    def calibrate(self,eeg_uv,channel_names,sampling_rate,true_cue,window='mi'):
        """真实提示标签已知的校准；先预测再更新。自由控制不能传预测值作为标签。"""
        x=self._select(eeg_uv,channel_names)
        if window=='mi':epoch=self.preprocessor.from_mi_window(x,self.runtime.channel_names,sampling_rate,1000)
        elif window=='full':epoch=self.preprocessor.from_full_trial(x,self.runtime.channel_names,sampling_rate,1000)
        else:raise ValueError('window must be mi or full')
        p=self.runtime.process_labeled_trial(epoch,true_cue);return {**asdict(p),'cue_id':p.predicted_id+1}
    def save_calibration(self,path):return self.runtime.save_subject_checkpoint(path)
