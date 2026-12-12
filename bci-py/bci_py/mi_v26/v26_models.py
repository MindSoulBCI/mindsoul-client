from __future__ import annotations

import copy
from dataclasses import dataclass, asdict
import numpy as np
from scipy.linalg import eigh
from scipy.signal import butter, sosfiltfilt
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from pyriemann.estimation import Covariances
from pyriemann.tangentspace import TangentSpace

BANDS = ((8, 12), (12, 16), (16, 20), (20, 24), (24, 30))


def _band(x, sfreq, band, order=4):
    sos = butter(order, band, btype="bandpass", fs=sfreq, output="sos")
    return sosfiltfilt(sos, np.asarray(x), axis=-1)


def cov_mean(x):
    covs = []
    for epoch in np.asarray(x, dtype=np.float64):
        e = epoch - epoch.mean(axis=-1, keepdims=True)
        c = (e @ e.T) / max(1, e.shape[-1] - 1)
        scale = max(float(np.trace(c) / max(1, c.shape[0])), 1e-12)
        c += np.eye(c.shape[0]) * scale * 1e-6
        covs.append(c)
    return np.mean(covs, axis=0)


def invsqrt_spd(c, floor=1e-12):
    w, v = eigh(c)
    w = np.maximum(w, floor)
    return (v * (w ** -0.5)) @ v.T


def estimate_ea_whitener(x):
    return invsqrt_spd(cov_mean(x))


def apply_whitener(x, w):
    return np.einsum("ij,njt->nit", w, np.asarray(x)).astype(np.float32)


class FilterBankRiemann(BaseEstimator, ClassifierMixin):
    def __init__(self, sfreq=80.0, bands=BANDS, c=0.03):
        self.sfreq = sfreq
        self.bands = bands
        self.c = c

    def fit(self, x, y):
        self.transforms_ = []
        feats = []
        for band in self.bands:
            cov = Covariances(estimator="oas")
            ts = TangentSpace(metric="riemann")
            z = cov.fit_transform(_band(x, self.sfreq, band))
            feats.append(ts.fit_transform(z))
            self.transforms_.append((cov, ts))
        z = np.concatenate(feats, axis=1)
        self.scaler_ = StandardScaler().fit(z)
        self.clf_ = LogisticRegression(C=self.c, class_weight="balanced", max_iter=4000, solver="lbfgs")
        self.clf_.fit(self.scaler_.transform(z), y)
        self.classes_ = self.clf_.classes_
        return self

    def _features(self, x):
        feats = []
        for band, (cov, ts) in zip(self.bands, self.transforms_):
            feats.append(ts.transform(cov.transform(_band(x, self.sfreq, band))))
        return self.scaler_.transform(np.concatenate(feats, axis=1))

    def predict_proba(self, x):
        return self.clf_.predict_proba(self._features(x))


def build_riemann(sfreq=80.0, c=0.03):
    return FilterBankRiemann(sfreq=sfreq, c=c)


@dataclass(frozen=True)
class V15Config:
    name: str
    supcon_weight: float
    coral_weight: float
    temperature: float = 0.10
    projection_dim: int = 64
    dropout: float = 0.40
    kernel_length: int = 48
    f1: int = 12
    d: int = 2
    f2: int = 24
    weight_decay: float = 5e-4
    learning_rate: float = 5e-4
    label_smoothing: float = 0.10
    separable_kernel: int = 16
    left_right_aux_weight: float = 0.20

    def to_dict(self):
        return asdict(self)


V15_SEARCH_SPACE = (
    V15Config("SupCon30-CORAL010-LRaux10", 0.30, 0.010, left_right_aux_weight=0.10),
    V15Config("SupCon30-CORAL010-LRaux20", 0.30, 0.010, left_right_aux_weight=0.20),
    V15Config("SupCon30-CORAL010-LRaux30", 0.30, 0.010, left_right_aux_weight=0.30),
)


def make_model(n_chans, n_classes, config: V15Config):
    import torch.nn as nn

    class EEGNetV15(nn.Module):
        def __init__(self):
            super().__init__()
            f1, d, f2 = config.f1, config.d, config.f2
            self.block1 = nn.Sequential(
                nn.Conv2d(1, f1, (1, config.kernel_length), padding=(0, config.kernel_length // 2), bias=False),
                nn.BatchNorm2d(f1, momentum=0.1),
                nn.Conv2d(f1, f1 * d, (n_chans, 1), groups=f1, bias=False),
                nn.BatchNorm2d(f1 * d, momentum=0.1),
                nn.ELU(), nn.AvgPool2d((1, 4)), nn.Dropout(config.dropout),
            )
            self.block2 = nn.Sequential(
                nn.Conv2d(f1*d, f1*d, (1, config.separable_kernel), padding=(0, config.separable_kernel//2), groups=f1*d, bias=False),
                nn.Conv2d(f1*d, f2, (1, 1), bias=False),
                nn.BatchNorm2d(f2, momentum=0.1), nn.ELU(), nn.AvgPool2d((1, 8)), nn.Dropout(config.dropout),
            )
            self.pool = nn.AdaptiveAvgPool2d((1, 8))
            dim = f2 * 8
            self.classifier = nn.Linear(dim, n_classes)
            self.projector = nn.Sequential(nn.Linear(dim, 128), nn.ELU(), nn.Linear(128, config.projection_dim))
            self.left_right_head = nn.Linear(dim, 2)

        def forward_features(self, x):
            x = self.block1(x); x = self.block2(x); x = self.pool(x)
            return x.flatten(1)

        def forward(self, x, return_features=False):
            feat = self.forward_features(x)
            logits = self.classifier(feat)
            if return_features:
                return logits, feat, self.projector(feat)
            return logits

    return EEGNetV15()


def standardize_epochs(x):
    x = np.asarray(x, dtype=np.float32)
    x = x - x.mean(axis=-1, keepdims=True)
    return x / np.maximum(x.std(axis=-1, keepdims=True), 1e-6)


def _class_weights(y, n_classes):
    counts = np.bincount(y, minlength=n_classes).astype(float)
    w = counts.sum() / np.maximum(counts, 1.0)
    return w / max(w.mean(), 1e-12)


def _subject_weights(subjects):
    subjects = np.asarray(subjects)
    u, c = np.unique(subjects, return_counts=True)
    inv = {s: 1.0/n for s, n in zip(u, c)}
    w = np.asarray([inv[s] for s in subjects], dtype=np.float64)
    return w / w.mean()


def supervised_contrastive_loss(z, y, subject_id, temperature=0.1):
    import torch
    z = torch.nn.functional.normalize(z, dim=1)
    sim = (z @ z.T) / temperature
    n = len(y)
    eye = torch.eye(n, dtype=torch.bool, device=z.device)
    # Prefer same-class samples from different subjects: explicitly targets cross-subject representation invariance.
    positive = (y[:, None] == y[None, :]) & (subject_id[:, None] != subject_id[None, :]) & ~eye
    logits_mask = ~eye
    sim = sim - sim.max(dim=1, keepdim=True).values.detach()
    exp_sim = torch.exp(sim) * logits_mask.float()
    log_prob = sim - torch.log(exp_sim.sum(dim=1, keepdim=True).clamp_min(1e-12))
    pos_count = positive.sum(dim=1)
    valid = pos_count > 0
    if not torch.any(valid):
        return z.sum() * 0.0
    mean_log_prob_pos = (positive.float() * log_prob).sum(dim=1) / pos_count.clamp_min(1)
    return -mean_log_prob_pos[valid].mean()


def cross_subject_coral_loss(features, subject_id):
    """Align per-subject feature means/covariances within each minibatch."""
    import torch
    unique = torch.unique(subject_id)
    groups = []
    for s in unique:
        f = features[subject_id == s]
        if f.shape[0] >= 2:
            groups.append(f)
    if len(groups) < 2:
        return features.sum() * 0.0
    means, covs = [], []
    for f in groups:
        means.append(f.mean(0))
        fc = f - f.mean(0, keepdim=True)
        covs.append((fc.T @ fc) / max(1, f.shape[0]-1))
    m0 = torch.stack(means).mean(0)
    c0 = torch.stack(covs).mean(0)
    mean_loss = torch.stack([(m-m0).pow(2).mean() for m in means]).mean()
    cov_loss = torch.stack([(c-c0).pow(2).mean() for c in covs]).mean()
    return mean_loss + cov_loss


def train_representation_model(x_train, y_train, subjects, x_val, y_val, classes, config: V15Config,
                               seed=20260922, max_epochs=45, patience=10, batch_size=96, verbose=True):
    import torch
    from torch.utils.data import DataLoader, TensorDataset, WeightedRandomSampler
    from sklearn.metrics import balanced_accuracy_score, f1_score

    torch.manual_seed(seed); np.random.seed(seed)
    if torch.cuda.is_available(): torch.cuda.manual_seed_all(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    c2i = {c:i for i,c in enumerate(classes)}
    xt = standardize_epochs(x_train)[:,None,:,:]
    xv = standardize_epochs(x_val)[:,None,:,:]
    yt = np.asarray([c2i[v] for v in y_train], dtype=np.int64)
    yv = np.asarray([c2i[v] for v in y_val], dtype=np.int64)
    subjects = np.asarray(subjects)
    su, sid = np.unique(subjects, return_inverse=True)

    model = make_model(xt.shape[2], len(classes), config).to(device)
    ce = torch.nn.CrossEntropyLoss(weight=torch.tensor(_class_weights(yt,len(classes)),dtype=torch.float32,device=device),
                                   label_smoothing=config.label_smoothing)
    opt = torch.optim.AdamW(model.parameters(), lr=config.learning_rate, weight_decay=config.weight_decay)
    sampler = WeightedRandomSampler(torch.tensor(_subject_weights(subjects), dtype=torch.double), len(subjects), replacement=True,
                                    generator=torch.Generator().manual_seed(seed))
    ds = TensorDataset(torch.tensor(xt), torch.tensor(yt), torch.tensor(sid, dtype=torch.long))
    loader = DataLoader(ds, batch_size=batch_size, sampler=sampler, drop_last=False)

    best_state, best_score, best_epoch, stale, hist = None, (-1,-1), 0, 0, []
    for ep in range(1, max_epochs+1):
        model.train(); totals=[0.,0.,0.,0.,0.]; nseen=0
        for xb,yb,sb in loader:
            xb,yb,sb=xb.to(device),yb.to(device),sb.to(device)
            opt.zero_grad(set_to_none=True)
            logits, feat, proj = model(xb, return_features=True)
            l_ce = ce(logits,yb)
            l_sc = supervised_contrastive_loss(proj,yb,sb,config.temperature)
            l_da = cross_subject_coral_loss(feat,sb)
            lr_mask = (yb == c2i.get("left_hand", -99)) | (yb == c2i.get("right_hand", -98))
            if torch.any(lr_mask):
                lr_target = (yb[lr_mask] == c2i["right_hand"]).long()
                l_lr = torch.nn.functional.cross_entropy(model.left_right_head(feat[lr_mask]), lr_target)
            else:
                l_lr = feat.sum() * 0.0
            loss = l_ce + config.supcon_weight*l_sc + config.coral_weight*l_da + config.left_right_aux_weight*l_lr
            loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(),5.0); opt.step()
            vals=[loss,l_ce,l_sc,l_da,l_lr]
            for i,v in enumerate(vals): totals[i]+=float(v.item())*len(xb)
            nseen += len(xb)
        model.eval(); preds=[]
        with torch.no_grad():
            for i in range(0,len(xv),128):
                z=torch.tensor(xv[i:i+128],dtype=torch.float32,device=device)
                preds.append(model(z).argmax(1).cpu().numpy())
        pred=np.concatenate(preds)
        ba=float(balanced_accuracy_score(yv,pred)); mf=float(f1_score(yv,pred,average="macro"))
        hist.append({"epoch":ep,"loss":totals[0]/nseen,"ce":totals[1]/nseen,"supcon":totals[2]/nseen,"coral":totals[3]/nseen,"leftRightAux":totals[4]/nseen,"balancedAccuracy":ba,"macroF1":mf})
        if verbose: print(f"{config.name} ep {ep}: BA={ba:.4f} F1={mf:.4f} CE={totals[1]/nseen:.3f} SC={totals[2]/nseen:.3f} DA={totals[3]/nseen:.3f} LR={totals[4]/nseen:.3f}",flush=True)
        if (ba,mf)>best_score:
            best_score=(ba,mf); best_epoch=ep; best_state=copy.deepcopy(model.state_dict()); stale=0
        else:
            stale+=1
            if stale>=patience: break
    model.load_state_dict(best_state); model=model.cpu().eval()
    return model,{"config":config.to_dict(),"bestEpoch":best_epoch,"bestValidationBalancedAccuracy":best_score[0],"bestValidationMacroF1":best_score[1],"deviceUsed":str(device),"history":hist}


def model_proba(model,x,batch_size=128):
    import torch
    xx=standardize_epochs(x)[:,None,:,:]; out=[]; model.eval()
    with torch.no_grad():
        for i in range(0,len(xx),batch_size):
            logits=model(torch.tensor(xx[i:i+batch_size],dtype=torch.float32))
            out.append(torch.softmax(logits,1).numpy())
    return np.concatenate(out)


def encoder_features(model,x,batch_size=128):
    import torch
    xx=standardize_epochs(x)[:,None,:,:]; out=[]; model.eval()
    with torch.no_grad():
        for i in range(0,len(xx),batch_size):
            out.append(model.forward_features(torch.tensor(xx[i:i+batch_size],dtype=torch.float32)).numpy())
    return np.concatenate(out)
