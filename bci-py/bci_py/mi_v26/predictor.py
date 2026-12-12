"""Original v26 inference with numeric deployment parameters (no sklearn pickle)."""
from pathlib import Path
import json
import numpy as np
import torch
from scipy.special import softmax
from pyriemann.estimation import Covariances
from pyriemann.tangentspace import TangentSpace
from .v26_models import V15Config,make_model,model_proba,apply_whitener,_band
from .fusion import LABELS,apply_scales,logprob_features,apply_rest_rescue
HERE=Path(__file__).resolve().parent

def ordered_logits(x,weights,bias,classes):
    p=softmax(np.asarray(x)@weights.T+bias,axis=1)
    return p[:,[classes.index(l) for l in LABELS]]

class Predictor:
    def __init__(self, folder=None):
        torch.set_num_threads(min(4,torch.get_num_threads()))
        folder=Path(folder) if folder else HERE/'models_v26'
        self.bundle=json.loads((folder/'deployment_parameters.json').read_text())
        with np.load(folder/'deployment_parameters.npz',allow_pickle=False) as f:self.parameters={k:f[k].copy() for k in f.files}
        b=self.bundle
        if b['labels']!=LABELS:raise ValueError('V26 标签顺序错误')
        self.models={}
        for seed in set(b['selectedSeeds'])|set(b['stackFeatureOrder']['eegnetSeeds']):
            cp=torch.load(folder/f'member_{seed}_v26.pt',map_location='cpu',weights_only=True)
            if cp['classes']!=LABELS or cp['n_chans']!=len(b.get('channels',list(range(32)))):raise ValueError('V26 权重规格错误')
            m=make_model(cp['n_chans'],4,V15Config(**cp['config']));m.load_state_dict(cp['state_dict'],strict=True);self.models[seed]=m.eval()
    def predict_aligned(self,x):
        b=self.bundle;a=self.parameters
        ps={s:model_proba(m,x) for s,m in self.models.items()}
        feats=[]
        for i,band in enumerate(b['bands']):
            cov=Covariances(estimator='oas').transform(_band(x,b['sfreq'],band))
            ts=TangentSpace(metric='riemann');ts.reference_=a['reference_'+str(i)]
            feats.append(ts.transform(cov))
        z=(np.concatenate(feats,axis=1)-a['riemann_mean'])/a['riemann_scale']
        pr=ordered_logits(z,a['riemann_weights'],a['riemann_bias'],b['riemannClasses'])
        pe=np.mean([ps[s] for s in b['selectedSeeds']],axis=0)
        p=apply_scales((1-b['riemannWeight'])*pe+b['riemannWeight']*pr,b['classScales'])
        order=b['stackFeatureOrder'];parts=[ps[s] for s in order['eegnetSeeds']]
        if order['includeRiemann']:parts.append(pr)
        stack=ordered_logits(logprob_features(parts),a['stack_weights'],a['stack_bias'],b['stackClasses'])
        p=(1-b['stackWeight'])*p+b['stackWeight']*stack;p/=p.sum(1,keepdims=True)
        rest=b['restRescue'];return apply_rest_rescue(p,rest['ratio'],rest['maxTop'],rest['restBoost'])
    def predict(self,x,w):return self.predict_aligned(apply_whitener(x,w))
