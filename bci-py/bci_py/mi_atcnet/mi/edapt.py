"""ATCNet 预测及监督持续微调。保持原项目公共类名；第三方源码不改动。
轻量部署实现 PRE+CFT；不启用原 EDAPT 的 TTA / AdaBN / 对齐分支。
"""
from dataclasses import dataclass,asdict
from pathlib import Path
from collections import deque
import json,threading
import numpy as np
import torch
from .model import build_atcnet

@dataclass(frozen=True)
class MIPrediction:
    trial_index:int
    predicted_id:int
    predicted_name:str
    true_id:int|None
    true_name:str|None
    probabilities:dict
    correct:bool|None
    finetune_loss:float|None

class EDAPTOnlineMI:
    CLASS_NAMES=('left_hand','right_hand','feet')
    def __init__(self,project_root,checkpoint_path,device='auto'):
        self.project_root=Path(project_root).resolve()
        self.checkpoint_path=Path(checkpoint_path).resolve()
        self.device=torch.device('cuda' if device=='auto' and torch.cuda.is_available() else 'cpu' if device=='auto' else device)
        cp=torch.load(self.checkpoint_path,map_location='cpu',weights_only=True)
        self.metadata=cp['metadata'];m=self.metadata
        if m.get('pipeline_version')!='mi_bnci_v1': raise ValueError('Incompatible preprocessing version; retrain with this package')
        self.n_channels=22;self.n_times=1000;self.n_outputs=3
        self.channel_names=m['channel_names'];self.class_names=m['class_names']
        if self.class_names!=list(self.CLASS_NAMES): raise ValueError('Invalid class order')
        self.model=build_atcnet(self.device);self.model.load_state_dict(cp['model_state_dict'],strict=True);self.model.eval()
        c=json.loads((self.project_root/'config/mi_config.json').read_text(encoding='utf-8'))['edapt']
        self.cfg=c;self.optimizer=torch.optim.Adam(self.model.parameters(),lr=float(c.get('lr_finetune',3e-4)))
        if 'optimizer_state_dict' in cp:self.optimizer.load_state_dict(cp['optimizer_state_dict'])
        self.epoch_buffer=deque(maxlen=int(c.get('cft_window_size',50)));self.label_buffer=deque(maxlen=self.epoch_buffer.maxlen)
        self.trial_index=int(cp.get('trial_index',0));self.correct_history=list(cp.get('correct_history',[]));self.lock=threading.RLock()
    @staticmethod
    def cue_to_class_id(label):
        aliases={'left':0,'left_hand':0,'1':0,'right':1,'right_hand':1,'2':1,'feet':2,'foot':2,'3':2}
        key=str(label).strip().lower()
        if key not in aliases:raise ValueError('Use cue 1/2/3 or left_hand/right_hand/feet; zero-based integers are not accepted')
        return aliases[key]
    def _validate_epoch(self,epoch_v):
        x=np.asarray(epoch_v,dtype=np.float32)
        if x.shape!=(22,1000) or not np.isfinite(x).all():raise ValueError('Expected finite [22,1000] epoch in volts')
        return x
    def predict(self,epoch_v,true_label=None):
        with self.lock:
            x=self._validate_epoch(epoch_v)
            self.model.eval()
            with torch.no_grad():p=self.model(torch.from_numpy(x.copy()).unsqueeze(0).to(self.device)*1e6).softmax(1)[0].cpu().tolist()
            k=int(np.argmax(p));t=None if true_label is None else self.cue_to_class_id(true_label)
            return MIPrediction(self.trial_index,k,self.class_names[k],t,None if t is None else self.class_names[t],dict(zip(self.class_names,p)),None if t is None else k==t,None)
    def update(self,epoch_v,true_label):
        with self.lock:
            self.epoch_buffer.append(self._validate_epoch(epoch_v).copy());self.label_buffer.append(self.cue_to_class_id(true_label))
            # 小批次早期不更新，避免少量单类别样本导致模型立即坍塌。
            if len(self.epoch_buffer)<max(6,int(self.cfg.get('finetune_warmup_trials',6))) or len(set(self.label_buffer))<3:return 0.
            x=torch.tensor(np.stack(self.epoch_buffer),device=self.device)*1e6;y=torch.tensor(list(self.label_buffer),device=self.device)
            self.model.train();losses=[]
            for _ in range(int(self.cfg.get('finetune_epochs',3))):
                self.optimizer.zero_grad();loss=torch.nn.functional.cross_entropy(self.model(x),y);loss.backward();torch.nn.utils.clip_grad_norm_(self.model.parameters(),5.);self.optimizer.step();losses.append(loss.item())
            self.model.eval();return float(np.mean(losses)) if losses else 0.
    def process_labeled_trial(self,epoch_v,true_label):
        with self.lock:
            p=self.predict(epoch_v,true_label);loss=self.update(epoch_v,true_label);self.correct_history.append(int(p.correct));self.trial_index+=1
            return MIPrediction(**{**asdict(p),'finetune_loss':loss})
    def accuracy(self):return float(np.mean(self.correct_history)) if self.correct_history else None
    def save_subject_checkpoint(self,path):
        with self.lock:
            path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
            torch.save(dict(model_state_dict=self.model.state_dict(),metadata=self.metadata,optimizer_state_dict=self.optimizer.state_dict(),trial_index=self.trial_index,correct_history=self.correct_history),path)
            return path
