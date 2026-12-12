"""Supplied ATCNet PRE+CFT adapter. Raw uV -> exact four-second 22-channel pipeline."""
from pathlib import Path
import json,time,uuid
import numpy as np
LABELS=['left','right','feet']
FORMAT='mindsoul-mi-atcnet-subject-v1'
ROOT=Path(__file__).parent/'mi_atcnet'
CHANNELS=[c.upper() for c in json.loads((ROOT/'data/checkpoints/edapt_atcnet_bnci_3class.pt.json').read_text(encoding='utf-8'))['channel_names']]

def validate_channels(labels):
    names=[str(n).strip().upper() for n in labels]
    missing=[n for n in CHANNELS if n not in names]
    if missing:raise ValueError('ATCNet 缺少指定的 22 通道：'+','.join(missing))
    return [names.index(n) for n in CHANNELS]

def client(checkpoint=None):
    from .mi_atcnet.mi.client_api import MIClient
    import torch
    torch.set_num_threads(min(4,torch.get_num_threads()))
    return MIClient(checkpoint=checkpoint,project_root=ROOT,device='cpu')

def predict(model,x,labels,rate):
    selected=np.asarray(x)[validate_channels(labels)]
    # Use the original package preprocessing and checkpoint channel identity/order.
    return model.predict(selected,model.runtime.channel_names,rate,window='mi')

def train_dataset(folder,manifest):
    from sklearn.metrics import accuracy_score,f1_score,recall_score,confusion_matrix
    trials=[t for t in manifest['trials'] if t['accepted'] and t['quality']['valid']]
    last=manifest['config']['blocks']-1
    train=[t for t in trials if t['block']!=last];test=[t for t in trials if t['block']==last]
    for label in LABELS:
        if sum(t['label']==label for t in train)<6 or sum(t['label']==label for t in test)<5:raise ValueError('ATCNet 每类至少 6 个校准试次及 5 个独立验证试次')
    model=client();idx=validate_channels(manifest['channelLabels']);rate=manifest['samplingRate']
    def raw(t):
        with np.load(Path(folder)/t['file'],allow_pickle=False) as f:return f['eeg'][idx,:round(4*rate)]
    for t in train:model.calibrate(raw(t),model.runtime.channel_names,rate,true_cue=LABELS.index(t['label'])+1)
    y=[LABELS.index(t['label']) for t in test];pred=[model.predict(raw(t),model.runtime.channel_names,rate)['predicted_id'] for t in test]
    report=dict(accuracy=float(accuracy_score(y,pred)),macroF1=float(f1_score(y,pred,labels=range(3),average='macro',zero_division=0)),recall=recall_score(y,pred,labels=range(3),average=None,zero_division=0).tolist(),confusion=confusion_matrix(y,pred,labels=range(3)).tolist(),classes=LABELS,heldOutBlock=last,trainTrialIds=[t['id'] for t in train],testTrialIds=[t['id'] for t in test],evaluation='supervised PRE+CFT on prior blocks; final block held out, no updates during validation')
    ident='mi-atcnet-'+uuid.uuid4().hex[:12];checkpoint=Path(folder)/(ident+'.pt');model.save_calibration(checkpoint)
    meta=dict(format=FORMAT,engine='atcnet',id=ident,subject=manifest['config']['subject'],channels=CHANNELS,samplingRate=rate,windowSeconds=4.,labels=LABELS,createdAt=int(time.time()*1000),sessionId=manifest['id'],revision=manifest['revision'],report=report,source=manifest['source'],ptpLimit=manifest['config']['ptpLimit'],checkpoint=checkpoint.name,pretrained=False)
    file=Path(folder)/(ident+'.npz');np.savez_compressed(file,metadata=np.array(json.dumps(meta,ensure_ascii=False)));file.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8');return str(file),meta
