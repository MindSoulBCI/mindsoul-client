"""Frozen v26 ensemble, disjoint EA buffer and supervised log-score adapter."""
from pathlib import Path
import json, threading, time, uuid
import numpy as np

LABELS=['left','right','feet','rest']
FORMAT='mindsoul-mi-v26-ea-v1'
CHANNELS=[s.upper() for s in json.loads((Path(__file__).parent/'mi_v26/motor32_profile.json').read_text())['channels']]
_predictor=None
_predict_lock=threading.Lock()

def validate_channels(labels):
    missing=[c for c in CHANNELS if c not in labels]
    if missing: raise ValueError('V26 缺少 Motor-32 电极：'+','.join(missing))
    return [labels.index(c) for c in CHANNELS]

def preprocess(data, labels, rate, offset=.5):
    import mne
    idx=validate_channels(labels)
    x=np.asarray(data,dtype=float)[idx]*1e-6 # Device stream is microvolts; MNE takes volts.
    if not np.isfinite(x).all() or x.shape[1]<round((offset+3.5)*rate):raise ValueError('V26 需要完整且有限的 3.5 秒分析窗')
    raw=mne.io.RawArray(x,mne.create_info(CHANNELS,rate,'eeg'),verbose='ERROR')
    raw.set_eeg_reference('average',projection=False,verbose='ERROR')
    raw.filter(8.,30.,method='iir',verbose='ERROR');raw.resample(80.,verbose='ERROR')
    start=round(offset*80);out=raw.get_data(start=start,stop=start+280).astype(np.float32)
    if out.shape!=(32,280):raise ValueError('V26 分析窗长度错误')
    return out

def base_predict(x, ea):
    global _predictor
    with _predict_lock:
        if _predictor is None:
            from .mi_v26.predictor import Predictor
            _predictor=Predictor()
        return _predictor.predict(x,ea)

def aligned(x):
    from .mi_v26.v26_models import estimate_ea_whitener
    return estimate_ea_whitener(x)

def probabilities(model,x):
    p=base_predict(x,model['ea'])
    if 'adapter_weights' in model:
        z=np.log(np.clip(p,1e-6,1.))@model['adapter_weights'].T+model['adapter_bias']
        z-=z.max(axis=1,keepdims=True);q=np.exp(z);q/=q.sum(axis=1,keepdims=True)
        p=.5*p+.5*q
    return p

def train_dataset(folder,manifest):
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, f1_score, recall_score, confusion_matrix, balanced_accuracy_score
    trials=[t for t in manifest['trials'] if t['accepted'] and t['quality']['valid']]
    last=manifest['config']['blocks']-1
    prior=[t for t in trials if t['block']!=last];test=[t for t in trials if t['block']==last]
    if len(prior)<20:raise ValueError('V26 至少需要 20 个独立 EA 预热试次')
    ea_trials=prior[:20];train=prior[20:]
    for label in LABELS:
        if sum(t['label']==label for t in train)<5 or sum(t['label']==label for t in test)<5:
            raise ValueError('扣除 20 个 EA 试次后，每类适配与独立验证至少各 5 个试次，请补采')
    def matrix(rows):
        out=[]
        for t in rows:
            with np.load(Path(folder)/t['file'],allow_pickle=False) as f:
                out.append(preprocess(f['eeg'],manifest['channelLabels'],manifest['samplingRate']))
        return np.stack(out)
    ea=aligned(matrix(ea_trials));model={'ea':ea}
    p=base_predict(matrix(train),ea);y=np.array([LABELS.index(t['label']) for t in train])
    clf=LogisticRegression(C=.1,class_weight='balanced',max_iter=1000).fit(np.log(np.clip(p,1e-6,1)),y)
    if list(clf.classes_)!=list(range(4)):raise ValueError('适配类别不完整')
    model.update(adapter_weights=clf.coef_,adapter_bias=clf.intercept_)
    xt=matrix(test);p0=base_predict(xt,ea);pred=probabilities(model,xt).argmax(axis=1);truth=[LABELS.index(t['label']) for t in test]
    report=dict(accuracy=float(accuracy_score(truth,pred)),balancedAccuracy=float(balanced_accuracy_score(truth,pred)),macroF1=float(f1_score(truth,pred,labels=range(4),average='macro',zero_division=0)),recall=recall_score(truth,pred,labels=range(4),average=None,zero_division=0).tolist(),confusion=confusion_matrix(truth,pred,labels=range(4)).tolist(),classes=LABELS,baseAccuracy=float(accuracy_score(truth,p0.argmax(axis=1))),trainTrialIds=[t['id'] for t in train],testTrialIds=[t['id'] for t in test],eaTrialIds=[t['id'] for t in ea_trials],heldOutBlock=last,trainCounts={l:sum(t['label']==l for t in train) for l in LABELS},testCounts={l:sum(t['label']==l for t in test) for l in LABELS},evaluation='first 20 prior-block trials EA only; remaining prior-block trials log-score adaptation; final block held out; no refit or selection on final block')
    meta=dict(format=FORMAT,engine='v26',subject=manifest['config']['subject'],id='mi-v26-'+uuid.uuid4().hex[:12],channels=CHANNELS,samplingRate=manifest['samplingRate'],windowSeconds=4.,labels=LABELS,createdAt=int(time.time()*1000),sessionId=manifest['id'],revision=manifest['revision'],report=report,source=manifest['source'],ptpLimit=manifest['config']['ptpLimit'],algorithm='frozen v26 + EA + 0.5 blended supervised log-score logistic adapter',probabilities='uncalibrated model scores')
    file=Path(folder)/(meta['id']+'.npz');np.savez_compressed(file,**model,metadata=np.array(json.dumps(meta,ensure_ascii=False)));file.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    return str(file),meta
