import numpy as np
LABELS=["left_hand","right_hand","feet","rest"]
def ordered_proba(model,x):
    p=model.predict_proba(x); out=np.zeros((len(x),len(LABELS)),float)
    for j,c in enumerate(model.classes_): out[:,LABELS.index(str(c))]=p[:,j]
    return out

def apply_scales(p,scales):
    q=np.asarray(p,float).copy()
    for i,l in enumerate(LABELS):q[:,i]*=scales[l]
    q/=np.clip(q.sum(1,keepdims=True),1e-12,None)
    return q

def logprob_features(prob_list):
    # Concatenate calibrated log probabilities from diverse base predictors.
    return np.concatenate(
        [np.log(np.clip(np.asarray(p,float),1e-6,1.0)) for p in prob_list],
        axis=1
    )

def ordered_lr_proba(model, x):
    p=model.predict_proba(x)
    out=np.zeros((len(x),len(LABELS)),float)
    for j,c in enumerate(model.classes_):
        out[:,LABELS.index(str(c))]=p[:,j]
    return out

def apply_rest_rescue(p, ratio=None, max_top=None, boost=1.0):
    """
    Conservative precision repair:
    only reconsider a sample when an MI class wins but Rest is already a close
    alternative and the winning probability is low/moderate. This is not a hard
    Rest-vs-MI gate; it is a small probability correction on ambiguous epochs.
    """
    q=np.asarray(p,float).copy()
    if ratio is None or max_top is None or boost<=1.0:
        return q
    pred=np.argmax(q,axis=1)
    top=q[np.arange(len(q)),pred]
    rest=q[:,LABELS.index("rest")]
    mask=(pred!=LABELS.index("rest")) & (rest>=ratio*top) & (top<=max_top)
    q[mask,LABELS.index("rest")]*=boost
    q/=np.clip(q.sum(1,keepdims=True),1e-12,None)
    return q
