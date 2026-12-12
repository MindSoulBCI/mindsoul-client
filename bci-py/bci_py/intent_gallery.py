"""Same-subject cued-image templates; source samples come from the existing raw ring."""
import json
import threading
import time
import uuid
from pathlib import Path
import numpy as np
from .model_usage import input_usage

IDS = [26, 95, 94, 80]


def features(x):
    x = np.asarray(x, dtype=float)
    if x.ndim != 2 or x.shape[1] < 64 or not np.isfinite(x).all():
        raise ValueError('无效的连续脑电窗口')
    bins = np.stack([part.mean(axis=1) for part in np.array_split(x, 8, axis=1)])
    return (bins - bins.mean(axis=0)).ravel()


def fit(matrix, labels, ids):
    matrix = np.asarray(matrix)
    if any(list(labels).count(i) < 2 for i in ids):
        raise ValueError('每类至少需要两个完整校准试次')
    center, scale = matrix.mean(axis=0), matrix.std(axis=0)
    scale[scale < max(scale.max() * .001, np.finfo(float).tiny)] = 1
    templates = np.stack([((matrix - center) / scale)[np.asarray(labels) == i].mean(axis=0) for i in ids])
    return center, scale, templates


def match(f, center, scale, templates, ids, margin=.1):
    d = np.linalg.norm(templates - (f - center) / scale, axis=1)
    order = np.argsort(d)
    gap = float((d[order[1]] - d[order[0]]) / max(d[order[1]], 1e-9))
    return {'prediction': int(ids[order[0]]) if gap >= margin else None, 'margin': gap,
            'distances': [{'id': int(ids[i]), 'distance': float(d[i])} for i in order]}


class IntentGallery:
    def __init__(self, service):
        self.service = service
        self.lock = threading.RLock()
        self.run = None

    @property
    def root(self):
        p = Path(self.service._recording_manager.base_dir) / 'intent-profiles'
        p.mkdir(parents=True, exist_ok=True)
        return p

    def profile(self, ident):
        if not isinstance(ident, str) or len(ident) != 32 or any(c not in '0123456789abcdef' for c in ident):
            raise ValueError('模板编号无效')
        with np.load(self.root / (ident + '.npz'), allow_pickle=False) as f:
            return {k: f[k].copy() for k in f.files}

    def signature(self):
        w = self.service._mi_workbench
        return json.dumps([self.service._device_profile_id, self.service._device_config, w.labels, w.rate], sort_keys=True, ensure_ascii=False)

    def handle(self, action, p, request_id):
        with self.lock:
            return self._handle(action, p, request_id)

    def _handle(self, action, p, request_id):
        if action == 'list':
            rows = []
            for f in self.root.glob('*.npz'):
                try:
                    d = self.profile(f.stem)
                    rows.append({'id': f.stem, 'name': str(d['name'].item()), 'subject': str(d['subject'].item())})
                except (ValueError, OSError, KeyError):
                    continue
            return {'profiles': rows}
        w = self.service._mi_workbench
        if action == 'begin':
            subject = str(p.get('subject', '')).strip()
            if not subject or p.get('mode') not in ('calibrate', 'test'):
                raise ValueError('请选择被试与校准／测试阶段')
            if not self.service._collection_archive.active or self.service._collection_archive.active['task'] != 'intent-gallery':
                raise ValueError('请先开始意图匹配录制')
            with w.lock:
                if w.rate < 64 or time.monotonic() - w.last_data_at > 2:
                    raise ValueError('请连接并启动至少 64 Hz 的连续 EEG')
                signature = self.signature()
            profile = self.profile(p['profileId']) if p['mode'] == 'test' else None
            if profile is not None and (profile['subject'].item() != subject or profile['signature'].item() != signature):
                raise ValueError('被试、设备或通道设置与校准不一致')
            self.run = dict(id=uuid.uuid4().hex, subject=subject, mode=p['mode'], signature=signature,
                            profile=profile, matrix=[], labels=[], arm=None, captured=set(), samples=0,
                            source=self.service._data_source(), collection=self.service._collection_archive.active['id'])
            return {'runId': self.run['id']}
        r = self.run
        active = self.service._collection_archive.active
        if not r or p.get('runId') != r['id'] or not active or active['id'] != r['collection']:
            raise ValueError('会话已结束或编号不匹配')
        if action == 'arm':
            with w.lock:
                if time.monotonic() - w.last_data_at > .5 or self.signature() != r['signature']:
                    raise ValueError('实时 EEG 已中断或通道改变')
                if p.get('target') not in IDS or p.get('trial') in r['captured']:
                    raise ValueError('刺激编号无效或试次已采集')
                r['arm'] = dict(start=w.total, generation=w.intent_generation, rate=w.rate,
                                trial=p['trial'], target=p['target'], at=time.monotonic())
            return {'armed': True, 'timingBasis': 'software_present_to_next_received_sample'}
        if action in ('capture', 'predict'):
            a = r['arm']
            if not a or p.get('trial') != a['trial'] or a['trial'] in r['captured']:
                raise ValueError('请先呈现刺激并开启当前采集窗')
            if (action == 'predict') != (r['mode'] == 'test'):
                raise ValueError('校准与独立测试操作不匹配')
            with w.lock:
                if (w.intent_generation != a['generation'] or self.signature() != r['signature'] or
                        time.monotonic() - w.last_data_at > .5 or time.monotonic() - a['at'] > 8):
                    raise ValueError('采集窗中断、通道改变或处理超时；当前试次无效')
                n = a['rate']
                if w.total - a['start'] < n:
                    return {'ready': False}
                ring = np.concatenate(list(w.ring), axis=1)
                offset = a['start'] - (w.total - ring.shape[1])
                if offset < 0:
                    raise ValueError('原始采集窗已过期')
                x = ring[:, offset:offset+n].copy()
            f = features(x)
            r['captured'].add(a['trial'])
            r['arm'] = None
            r['samples'] += n
            out = {'ready': True, 'trial': a['trial'], 'target': a['target'], 'samples': n}
            if action == 'capture':
                r['matrix'].append(f)
                r['labels'].append(a['target'])
            else:
                out.update(match(f, *(r['profile'][k] for k in ('center','scale','templates','ids'))))
                out['model_input_usage'] = input_usage(request_id, 'EEG_IMAGE', len(w.labels), w.rate, n, r['source'])
            return out
        if action == 'train':
            with w.lock:
                if self.signature() != r['signature']:
                    raise ValueError('设备或通道配置已改变，请重新校准')
            if r['mode'] != 'calibrate':
                raise ValueError('测试阶段不更新模板')
            center, scale, templates = fit(r['matrix'], r['labels'], IDS)
            ident = uuid.uuid4().hex
            name = str(p.get('name') or (r['subject'] + '_意图匹配')).strip()[:80]
            with (self.root / (ident+'.npz')).open('xb') as f:
                np.savez_compressed(f, ids=IDS, center=center, scale=scale, templates=templates,
                                    signature=r['signature'], subject=r['subject'], name=name)
            return {'profileId': ident, 'name': name, 'trials': len(r['labels']),
                    'model_input_usage': input_usage(request_id, 'EEG_IMAGE', len(w.labels), w.rate, r['samples'], r['source'])}
        raise ValueError('未知意图匹配操作')
