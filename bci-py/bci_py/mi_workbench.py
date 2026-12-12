"""Local, vendor-independent MI calibration. No extra SDK reader and no pickle models."""
from collections import deque
from pathlib import Path
import json
import csv
import io
import threading
import time
import uuid
import zipfile

import numpy as np
from scipy.signal import butter, sosfiltfilt, iirnotch, filtfilt, resample_poly

LABELS = ['left', 'right', 'rest']
from . import mi_v26_runtime as v26
from . import mi_nine_runtime as nine
ATC_LABELS=["left","right","feet"]
def runtime(engine):
    if engine=="atcnet":
        from . import mi_atcnet_runtime
        return mi_atcnet_runtime
    return nine if engine=="nine" else v26

def is_pretrained(engine):return engine in ("v26","nine","atcnet")
from .model_usage import input_usage
from .recording_names import recording_name, acquisition_folder
from .display_names import display_name

CLASS_NAMES = {'left': '左手', 'right': '右手', 'rest': '静息', 'feet': '双脚'}
MODEL_FORMAT = 'mindsoul-mi-bandpower-lda-v2-three-class'
MIN_TRAIN_PER_CLASS = 30
MIN_TEST_PER_CLASS = 10
PHASES = ['imagery', 'rest']


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    tmp.replace(path)


def features(data, rate):
    """Per-channel log mu/beta power, identical processing in calibration and prediction."""
    x = np.asarray(data, dtype=float)
    if x.ndim != 2 or x.shape[1] < rate or not np.isfinite(x).all():
        raise ValueError('至少需要一秒完整且有限的 EEG 数据')
    if rate < 100:
        raise ValueError('MI 需要至少 100 Hz 采样率')
    x = x - x.mean(axis=1, keepdims=True)
    result = []
    for lo, hi in [(8, 13), (13, 30)]:
        filtered = sosfiltfilt(butter(4, [lo, hi], fs=rate, btype='bandpass', output='sos'), x, axis=1)
        result.extend(np.log(np.maximum(np.mean(filtered ** 2, axis=1), 1e-12)))
    return np.asarray(result)


def predict_features(model, x):
    scores = (x - model['center']) / model['scale'] @ model['weights'].T + model['bias']
    scores -= np.max(scores)
    p = np.exp(scores)
    p /= p.sum()
    return p


def train_dataset(folder, manifest):
    """Whole final block is held out. No tuning/refitting on that block."""
    from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
    from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, recall_score
    if manifest.get('classes') != LABELS:
        raise ValueError('此为旧版会话，请新建左手、右手和静息采集')
    accepted = [t for t in manifest['trials'] if t['accepted'] and t['quality']['valid']]
    last_block = manifest['config']['blocks'] - 1
    if last_block < 2:
        raise ValueError('至少需要 3 个区块；最后一个完整区块专门用于验证')
    train = [t for t in accepted if t['block'] != last_block]
    test = [t for t in accepted if t['block'] == last_block]
    for label in LABELS:
        if sum(t['label'] == label for t in train) < MIN_TRAIN_PER_CLASS or sum(t['label'] == label for t in test) < MIN_TEST_PER_CLASS:
            raise ValueError(f'{CLASS_NAMES[label]}：有效训练试次至少 30 个，验证试次至少 10 个，请补采')
    config = manifest['config']
    montage = manifest['channelLabels']
    selected = [montage.index(s) for s in config['channels']]
    def matrix(trials):
        result = []
        for t in trials:
            with np.load(Path(folder) / t['file'], allow_pickle=False) as raw:
                result.append(features(raw['eeg'][selected], manifest['samplingRate']))
        return np.asarray(result)
    X = matrix(train)
    Y = np.array([LABELS.index(t['label']) for t in train])
    center = X.mean(axis=0)
    scale = np.maximum(X.std(axis=0), 1e-6)
    lda = LinearDiscriminantAnalysis(solver='lsqr', shrinkage='auto', priors=np.ones(len(LABELS)) / len(LABELS))
    lda.fit((X - center) / scale, Y)
    model = dict(center=center, scale=scale, weights=lda.coef_, bias=lda.intercept_)
    predicted = [int(np.argmax(predict_features(model, x))) for x in matrix(test)]
    truth = [LABELS.index(t['label']) for t in test]
    report = {
        'accuracy': float(accuracy_score(truth, predicted)),
        'macroF1': float(f1_score(truth, predicted, labels=range(len(LABELS)), average='macro', zero_division=0)),
        'recall': recall_score(truth, predicted, labels=range(len(LABELS)), average=None, zero_division=0).tolist(),
        'confusion': confusion_matrix(truth, predicted, labels=range(len(LABELS))).tolist(),
        'classes': LABELS, 'trainTrialIds': [t['id'] for t in train],
        'testTrialIds': [t['id'] for t in test], 'heldOutBlock': last_block,
        'trainCounts': {l: sum(t['label'] == l for t in train) for l in LABELS},
        'testCounts': {l: sum(t['label'] == l for t in test) for l in LABELS},
        'evaluation': 'last-block holdout; model never refitted on test data',
    }
    metadata = {
        'format': MODEL_FORMAT, 'subject': config['subject'], 'id': 'mi-' + uuid.uuid4().hex[:12],
        'channels': config['channels'], 'samplingRate': manifest['samplingRate'],
        'windowSeconds': config['durations']['imagery'], 'labels': LABELS,
        'createdAt': int(time.time() * 1000), 'sessionId': manifest['id'],
        'revision': manifest['revision'], 'report': report,
        'algorithm': '8–13 / 13–30 Hz log bandpower + shrinkage LDA',
        'ptpLimit': config['ptpLimit'], 'source': manifest['source'], 'probabilities': 'uncalibrated softmax scores',
    }
    file = Path(folder) / (metadata['id'] + '.npz')
    np.savez_compressed(file, **model, metadata=np.array(json.dumps(metadata, ensure_ascii=False)))
    write_json(file.with_suffix('.json'), metadata)
    return str(file), metadata


class MIWorkbench:
    def __init__(self, base_dir, recorder):
        self.base = Path(getattr(recorder,'base_dir',base_dir)) / 'mi-workbench'
        self.recorder = recorder
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.ring = deque()
        self.intent_generation = 0
        self.total = 0
        self.rate = 0
        self.labels = []
        self.last_data_at = 0.
        self.session = None
        self.folder = None
        self.active = False
        self.paused = False
        self.current = None
        self.capture = []
        self.phase = 'idle'
        self.phase_at = 0.
        self.queue = []
        self.artifact = None
        self.model = None
        self.model_meta = None
        self.model_path = None
        self.job = {'state': 'idle'}
        self.export_job = {'state': 'idle'}
        self.last_command = time.monotonic()
        self.v26_warmup_generation = 0
        self.shutdown = threading.Event()
        threading.Thread(target=self._watchdog, daemon=True).start()

    def _watchdog(self):
        while not self.shutdown.wait(.5):
            with self.lock:
                if self.active and not self.paused and (time.monotonic() - self.last_command > 3 or time.monotonic() - self.last_data_at > 3):
                    self.pause('界面心跳或 EEG 中断超过 3 秒；本试次作废，恢复后重做')

    def push(self, data, labels, rate):
        with self.condition:
            labels = [str(l).upper() for l in labels]
            x = np.asarray(data, dtype=float)
            if x.ndim != 2 or x.shape[0] != len(labels) or x.shape[1] == 0:
                return
            if self.labels != labels or self.rate != rate:
                if self.active:
                    self.pause('通道或采样率发生改变')
                self.ring.clear(); self.intent_generation += 1
                self.total = 0
            self.labels, self.rate = labels, int(rate)
            self.last_data_at = time.monotonic()
            x = x.copy()
            self.ring.append(x)
            self.total += x.shape[1]
            while sum(c.shape[1] for c in self.ring) > self.rate * 90 and len(self.ring) > 1:
                self.ring.popleft()
            if self.active and self.current and self.phase == 'imagery':
                self.capture.append(x)
            self.condition.notify_all()

    def clear_signal(self, reason='采集已停止'):
        with self.lock:
            if self.active:
                self.stop(reason)
            self.ring.clear(); self.intent_generation += 1
            self.total = 0
            self.last_data_at = 0
            self.model = None
            self.model_meta = None
            self.v26_warmup_generation += 1
            if self.job.get('state')=='running':self.job={'state':'error','message':'数据采集已停止'}

    def _save(self):
        if self.session:
            write_json(self.folder / 'session.json', self.session)

    def _event(self, event, **extra):
        e = dict(type=event, markerAt=int(time.time() * 1000), sample=self.total,
                 recordingSessionId=getattr(self, 'recording_session', None),
                 recordingSample=self.total-getattr(self, 'recording_start_sample', self.total),
                 sampleClock='received-chunk boundary; not hardware-synchronized', **extra)
        with (self.folder / 'events.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(e, ensure_ascii=False, allow_nan=False) + '\n')
        description = ('MI:task:' + e['label']) if event == 'phase' and e.get('phase') == 'imagery' else 'MI:iti_rest' if event == 'phase' and e.get('phase') == 'rest' else 'MI:' + event
        self.recorder.write_marker(e['markerAt'], description, e)
        return e

    def start(self, payload, source, supplement=False):
        with self.lock:
            if self.active or self.job['state'] == 'running' or self.export_job['state'] == 'running':
                raise ValueError('请先停止当前采集或等待训练完成')
            if not self.rate or time.monotonic() - self.last_data_at > 2:
                raise ValueError('请先连接设备、通过接触检查并启动实时 EEG')
            if supplement:
                if not self.session:
                    raise ValueError('没有可补采的训练会话')
                if self.labels != self.session['channelLabels'] or self.rate != self.session['samplingRate'] or source != self.session['source']:
                    raise ValueError('补采的设备、通道和采样率必须与原会话一致')
                if self.session.get('classes') not in (LABELS, v26.LABELS, ATC_LABELS):
                    raise ValueError('此为旧版会话，请新建三类采集')
                c = self.session['config']
                if payload.get('subject') and str(payload['subject']).strip()!=c['subject']:
                    raise ValueError('补采不能更换被试，请新建采集会话')
                c['perClass'] = max(c['perClass'], MIN_TEST_PER_CLASS, int(np.ceil(MIN_TRAIN_PER_CLASS/(c['blocks']-1))))
            else:
                c = dict(payload)
                c['engine'] = c.get('engine', 'local_lda')
                if c['engine'] not in ('v26','nine','atcnet','local_lda'):raise ValueError('MI 算法无效')
                if is_pretrained(c['engine']):
                    r=runtime(c['engine']);r.validate_channels(self.labels)
                    c['channels']=list(r.CHANNELS)
                    c['durations']={'imagery':4.,'rest':2. if c['engine']=='atcnet' else 4.}
                    c['cueSeconds']=4. if c['engine']=='atcnet' else 0.
                c['blocks'] = int(c.get('blocks', 6))
                c['perClass'] = int(c.get('perClass', 10))
                if not 3 <= c['blocks'] <= 12 or not 3 <= c['perClass'] <= 20:
                    raise ValueError('区块数 3–12，每区块每类试次 3–20')
                c['subject'] = str(c.get('subject', '')).strip()[:80]
                if not c['subject']:
                    raise ValueError('请输入受试者编号')
                c['channels'] = [str(x).upper() for x in c.get('channels', ['C3', 'CZ', 'C4'])]
                if len(c['channels']) < 3 or len(set(c['channels'])) != len(c['channels']) or any(l not in self.labels for l in c['channels']):
                    raise ValueError('请选择至少 3 个存在且不重复的 MI 通道（建议 C3,CZ,C4）')
                c['durations'] = {k: float(c.get('durations', {}).get(k, v)) for k, v in zip(PHASES, [5, 4])}
                if any(not np.isfinite(v) or v < .5 or v > 15 for v in c['durations'].values()) or c['durations']['imagery'] < 2:
                    raise ValueError('阶段时长 0.5–15 秒，想象阶段至少 2 秒')
                c['ptpLimit'] = float(c.get('ptpLimit', 200))
                if not np.isfinite(c['ptpLimit']) or not 20 <= c['ptpLimit'] <= 5000:
                    raise ValueError('峰峰值阈值应为 20–5000 µV')
                c['blockRest'] = float(c.get('blockRest', 30))
                if not np.isfinite(c['blockRest']) or not 5 <= c['blockRest'] <= 120:
                    raise ValueError('区块休息应为 5–120 秒')
                c['itiJitter'] = float(c.get('itiJitter', 1))
                if not np.isfinite(c['itiJitter']) or not 0 <= c['itiJitter'] <= 5:
                    raise ValueError('间隔随机浮动应为 0–5 秒')
                c['seed'] = int(c.get('seed', int.from_bytes(__import__('os').urandom(4), 'little')))
                ident = 'mi-' + time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
                c['recordingName']=recording_name(c.get('recordingName'),c['subject'],'运动想象')
                self.folder = acquisition_folder(self.base,c['recordingName'])
                self.session = dict(id=ident, source=source, classes=list(runtime(c['engine']).LABELS if is_pretrained(c['engine']) else LABELS), config=c, channelLabels=self.labels,
                                    samplingRate=self.rate, createdAt=int(time.time()*1000), trials=[], revision=0,
                                    artifacts=[], audit=[], eventsFile='events.jsonl')
                self.model = self.model_meta = None
                self.job = {'state': 'idle'}
            rng = np.random.default_rng(c['seed'] + self.session['revision'])
            self.queue = []
            for block in range(c['blocks']):
                labels = []
                for label in self.session['classes']:
                    count = sum(t['block'] == block and t['label'] == label and t['accepted'] and t['quality']['valid'] for t in self.session['trials']) if supplement else 0
                    labels += [label] * max(0, c['perClass'] - count)
                rng.shuffle(labels)
                self.queue.extend({'label': l, 'block': block, 'restSeconds': max(.5, c['durations']['rest'] + rng.uniform(-c.get('itiJitter', 1), c.get('itiJitter', 1)))} for l in labels)
            if not self.queue:
                raise ValueError('所有区块各类有效试次已达标，无需补采')
            run = self.session['id'] + '-run' + str(len(self.session['artifacts']) + 1)
            name=recording_name(payload.get('recordingName') or c.get('recordingName'),c['subject'],'运动想象')
            self.session['recordingName']=name
            recording = self.recorder.start_training(run, 'mi-workbench', c['subject'],recording_name=name,folder=self.folder,task_name='运动想象')
            self.recording_session = run
            self.recording_start_sample = self.total
            self.model = self.model_meta = None
            self.active, self.paused = True, False
            self.phase = 'idle'
            self.current = None
            self.last_command = time.monotonic()
            self._event('run_start', recording=recording, supplement=supplement)
            self._save()
            return self.status()

    def next_trial(self):
        with self.lock:
            if not self.active or self.paused or self.current:
                raise ValueError('当前状态不能开始新试次')
            if not self.queue:
                return self.stop('计划已完成')
            self.current = dict(self.queue.pop(0), id='trial-' + uuid.uuid4().hex[:12], phaseIndex=-1)
            self.capture = []
            self.phase = 'idle'
            self.last_command = time.monotonic()
            return self.status()

    def present(self, phase, actual_at=None):
        with self.condition:
            if not self.active or self.paused or not self.current:
                raise ValueError('没有运行中的试次')
            if phase=='imagery' and self.session['config'].get('engine')=='atcnet' and time.monotonic()-self.current.get('cueAt',time.monotonic())<3.25:raise ValueError('ATCNet 需要先呈现约四秒提示，再开始想象')
            index = self.current['phaseIndex'] + 1
            if index >= len(PHASES) or PHASES[index] != phase:
                raise ValueError('阶段顺序错误，试次需要重做')
            now = time.monotonic()
            if self.phase == 'imagery':
                elapsed = now - self.phase_at
                expected = self.session['config']['durations']['imagery']
                if abs(elapsed - expected) > .75:
                    self.pause('想象阶段显示时长偏差超过 0.75 秒')
                    return self.status()
                # Complete fixed-length epoch using the same stream; never read the SDK here.
                n = round(expected * self.rate)
                deadline = time.monotonic() + 2
                while sum(c.shape[1] for c in self.capture) < n and time.monotonic() < deadline and self.active and not self.paused:
                    self.condition.wait(.1)
                if not self.active or self.paused:
                    return self.status()
                self._finish_trial(n)
            self.phase, self.phase_at = phase, time.monotonic()
            self.current['phaseIndex'] = index
            self.last_command = time.monotonic()
            event = self._event('phase', phase=phase, trialId=self.current['id'], label=self.current['label'],
                                block=self.current['block'], displayedAt=actual_at)
            if phase == 'imagery':
                self.capture = []
                self.current['recordingSessionId'] = self.recording_session
                self.current['recordingSampleStart'] = self.total-self.recording_start_sample
                self.current['sampleStart'] = self.total
                self.current['imageryAt'] = event['markerAt']
            if phase == 'rest':
                self.current = None
            return self.status()

    def _finish_trial(self, n):
        c = self.session['config']
        data = np.concatenate(self.capture, axis=1)[:, :n] if self.capture else np.empty((len(self.labels), 0))
        chosen = [self.labels.index(l) for l in c['channels']]
        x = data[chosen]
        reasons = []
        if x.shape[1] != n: reasons.append('样本不足/断流')
        finite = bool(np.isfinite(x).all())
        if not finite: reasons.append('非有限数值')
        ptp = np.ptp(x, axis=1).tolist() if finite and x.shape[1] else []
        std = np.std(x, axis=1).tolist() if finite and x.shape[1] else []
        if ptp and max(ptp) > c['ptpLimit']: reasons.append('幅值超阈值，需检查眨眼/肌电/松动')
        if std and min(std) < .1: reasons.append('平线通道')
        ident = self.current['id']
        file = ident + '.npz'
        np.savez_compressed(self.folder / file, eeg=data, samplingRate=self.rate, channelLabels=np.array(self.labels))
        t = {k: v for k, v in self.current.items() if k != 'phaseIndex'}
        t.update(file=file, sampleEnd=t['sampleStart'] + data.shape[1], accepted=not reasons,
                 quality=dict(valid=not reasons, reasons=reasons, ptpUv=ptp, stdUv=std), reviewReason='')
        self.session['trials'].append(t)
        self.session['revision'] += 1
        self._event('trial_end', trialId=ident, label=t['label'], block=t['block'], quality=t['quality'], sampleStart=t['sampleStart'], sampleEnd=t['sampleEnd'])
        self._save()

    def pause(self, reason='操作者暂停'):
        with self.lock:
            if not self.active or self.paused:
                return self.status()
            if self.current and not any(t['id'] == self.current['id'] for t in self.session['trials']):
                t = {k: v for k, v in self.current.items() if k != 'phaseIndex'}
                t.update(accepted=False, quality=dict(valid=False, reasons=[reason]), reviewReason=reason, file='')
                self.session['trials'].append(t)
                self.queue.insert(0, dict(label=t['label'], block=t['block'], restSeconds=t.get('restSeconds', self.session['config']['durations']['rest'])))
                self.session['revision'] += 1
            self.current = None
            self.capture = []
            self.paused = True
            self.phase = 'paused'
            self._event('pause', reason=reason)
            self._save()
            self.condition.notify_all()
            return self.status()

    def data_gap(self, missing):
        with self.condition:
            if self.job.get('state')=='running' and self.job.get('message','').startswith('V26 预热'):
                self.v26_warmup_generation+=1
                self.job={'state':'error','message':'预热数据中断，请重新开始'}
            self.ring.clear(); self.intent_generation += 1
            if self.active:
                self.pause('数据缺口；当前试次重做')
                self._event('data_gap', missingSamples=int(missing), durationSeconds=int(missing)/self.rate)
                artifact = self.recorder.stop_training(self.recording_session)
                artifact.update(recordingSessionId=self.recording_session, sourceStartSample=self.recording_start_sample,
                                sourceEndSample=self.total, missingSamplesAfter=int(missing))
                self.session['artifacts'].append(artifact)
                self.total += int(missing)
                run = self.session['id'] + '-run' + str(len(self.session['artifacts'])+1)
                recording = self.recorder.start_training(run, 'mi-workbench', self.session['config']['subject'],recording_name=self.session.get('recordingName'),folder=self.folder,task_name='运动想象')
                self.recording_session, self.recording_start_sample = run, self.total
                self._event('segment_start', recording=recording, reason='data_gap')
                self._event('pause', reason='数据缺口后的续段，等待恢复试次')
                self._save()
            else:
                self.total += int(missing)
            self.condition.notify_all()

    def mark(self, event, block=None):
        with self.lock:
            if not self.active or self.paused or event not in ('preparing', 'block_rest','cue'):
                raise ValueError('当前状态不能标记此阶段')
            if event=='cue' and (self.session['config'].get('engine')!='atcnet' or not self.current):raise ValueError('此模型不使用 ATCNet 提示阶段')
            if event=='cue':self.current['cueAt']=time.monotonic()
            self._event(event, block=block,trialId=self.current['id'] if self.current else None,label=self.current['label'] if self.current else None)
            return self.status()

    def resume(self):
        with self.lock:
            if not self.active or not self.paused or time.monotonic() - self.last_data_at > 2:
                raise ValueError('请确保 EEG 已恢复，再恢复试次')
            self.paused = False
            self.phase = 'idle'
            self.last_command = time.monotonic()
            self._event('resume')
            return self.status()

    def stop(self, reason='操作者停止'):
        with self.lock:
            if self.active:
                self.pause(reason)
                self._event('run_stop', reason=reason)
                self.active = False
                self.paused = False
                self.phase = 'stopped'
                self.artifact = self.recorder.stop_training(self.recording_session)
                self.artifact.update(recordingSessionId=self.recording_session, sourceStartSample=self.recording_start_sample, sourceEndSample=self.total)
                self.session['artifacts'].append(self.artifact)
                self._save()
                (self.folder/'events.tsv').write_text(self.events_tsv(),encoding='utf-8')
            return self.status()

    def review(self, ident, accepted, reason):
        with self.lock:
            if self.active or self.job['state'] == 'running' or self.export_job['state'] == 'running':
                raise ValueError('停止采集并等待训练完成后再审核')
            if not isinstance(accepted, bool):
                raise ValueError('accepted 必须是布尔值')
            if not str(reason).strip():
                raise ValueError('请输入审核理由')
            t = next(t for t in self.session['trials'] if t['id'] == ident)
            if accepted and not t['quality']['valid']:
                raise ValueError('断流/平线/超阈值试次不能恢复为有效数据，请补采')
            self.session['audit'].append(dict(trialId=ident, before=t['accepted'], after=bool(accepted), reason=reason, at=int(time.time()*1000)))
            t.update(accepted=bool(accepted), reviewReason=str(reason))
            self.session['revision'] += 1
            self.model = self.model_meta = None
            self.job = {'state': 'idle', 'message': '审核已改变，原模型失效，请重新训练'}
            self._save()
            return self.status()

    def train(self, usage_mode="test", name=None):
        with self.lock:
            if self.active or not self.session or self.job['state'] == 'running' or self.export_job['state'] == 'running':
                raise ValueError('请先停止、保存并审核数据')
            if self.session.get('classes') not in (LABELS, v26.LABELS, ATC_LABELS):
                raise ValueError('此为旧版会话，请新建三类采集')
            # Snapshot prevents worker accessing mutable trial metadata.
            snapshot = json.loads(json.dumps(self.session))
            folder = self.folder
            self.job = {'state': 'running', 'message': '训练中…'}
            self.model = self.model_meta = None
            def run():
                try:
                    file, meta = (runtime(snapshot['config']['engine']).train_dataset if is_pretrained(snapshot['config'].get('engine')) else train_dataset)(folder, snapshot)
                    with self.lock:
                        sample_count = 0
                        for trial in snapshot['trials']:
                            if trial['accepted'] and trial['quality']['valid']:
                                with np.load(Path(folder)/trial['file'], allow_pickle=False) as raw:
                                    sample_count += min(raw['eeg'].shape[1], round(3.5*snapshot['samplingRate'])) if meta.get('engine') in ('v26','nine') else raw['eeg'].shape[1]
                        usage = input_usage(meta['id'], 'MI', len(meta['channels']), snapshot['samplingRate'], sample_count, snapshot['source'])
                        meta['name']=str(name or (snapshot['config']['subject']+' · '+snapshot['config'].get('engine','LDA')+' · '+time.strftime('%Y-%m-%d %H:%M'))).strip()[:80]
                        self._write_model_meta(file,meta)
                        usage['usageMode'] = usage_mode
                        self.job = {'state': 'done', 'modelPath': file, 'metadata': meta, 'model_input_usage': usage, 'message': '训练完成'}
                        self.load_model(file)
                except Exception as e:
                    with self.lock:
                        self.job = {'state': 'error', 'message': str(e)}
            threading.Thread(target=run, daemon=True).start()
            return self.status()

    def load_model(self, file):
        with self.lock:
            if self.active or self.job['state'] == 'running' or self.export_job['state'] == 'running':
                raise ValueError('采集或训练期间不能加载模型')
            with np.load(Path(file), allow_pickle=False) as m:
                meta = json.loads(str(m['metadata']))
                if meta.get('format') in (v26.FORMAT,nine.FORMAT):
                    return self._load_v26(m,meta,file)
                if meta.get('engine')=='atcnet':
                    r=runtime('atcnet');r.validate_channels(self.labels)
                    if meta['samplingRate']!=self.rate:raise ValueError('模型采样率与当前设备不同')
                    self.model=r.client(Path(file).parent/Path(meta['checkpoint']).name);self.model_meta=meta;self.model_path=str(file);return self.status()
                if meta['format'] != MODEL_FORMAT or meta['labels'] != LABELS:
                    raise ValueError('该模型不支持左手、右手和静息三分类，请重新训练')
                model = {k: np.array(m[k], dtype=float) for k in ['center', 'scale', 'weights', 'bias']}
            d = 2 * len(meta['channels'])
            if model['weights'].shape != (len(LABELS),d) or model['bias'].shape != (len(LABELS),) or model['center'].shape != (d,) or model['scale'].shape != (d,) or any(not np.isfinite(x).all() for x in model.values()) or np.any(model['scale'] <= 0):
                raise ValueError('模型参数损坏')
            if meta['samplingRate'] != self.rate or any(l not in self.labels for l in meta['channels']):
                raise ValueError('模型采样率或通道与当前设备不一致')
            if self.session and meta['sessionId'] == self.session['id'] and meta['revision'] != self.session['revision']:
                raise ValueError('审核/补采数据已经改变，请重新训练模型')
            self.model, self.model_meta, self.model_path = model, meta, str(file)
            return self.status()

    def models(self):
        items = []
        for file in self.base.glob('*/*.npz'):
            sidecar = file.with_suffix('.json')
            if not sidecar.is_file():
                continue
            try:
                m = json.loads(sidecar.read_text(encoding='utf-8'))
                if m.get('format') not in (MODEL_FORMAT,v26.FORMAT,nine.FORMAT,'mindsoul-mi-atcnet-subject-v1') or m.get('labels') not in (LABELS,v26.LABELS,ATC_LABELS):
                    continue
                items.append(dict(id=m['id'], subject=m.get('subject', ''), name=display_name(m.get('name') or m.get('subject')) or m['id'], engine=m.get('engine','local_lda'), sessionId=m['sessionId'],
                                  createdAt=m['createdAt'], revision=m['revision'], source=m['source'],
                                  channels=m['channels'], samplingRate=m['samplingRate'], report=m['report']))
            except (OSError, ValueError, KeyError):
                continue
        return sorted(items, key=lambda x: x['createdAt'], reverse=True)[:100]

    def select_model(self, ident):
        if ident not in {m['id'] for m in self.models()}:
            raise ValueError('请选择已保存的模型')
        for file in self.base.glob('*/*.npz'):
            if file.stem == ident:
                return self.load_model(file)
        raise ValueError('模型文件不存在')

    def predict(self, min_score=.65):
        with self.lock:
            if self.active or self.model is None:
                raise ValueError('请结束训练采集并加载通过验证的本地模型')
            if time.monotonic() - self.last_data_at > 2:
                raise ValueError('实时 EEG 已中断')
            m = self.model_meta
            if m['samplingRate'] != self.rate or any(l not in self.labels for l in m['channels']):
                raise ValueError('设备通道或采样率与模型不兼容')
            if m.get('format') in (v26.FORMAT,nine.FORMAT):
                return self._predict_v26(min_score)
            if m.get('engine')=='atcnet':return self._predict_atcnet(min_score)
            if m['report']['macroF1'] < .5 or m['report']['accuracy'] < .5 or min(m['report']['recall']) < 1 / len(LABELS):
                raise ValueError('模型验证未通过，请补采后重新训练')
            n = round(m['windowSeconds'] * self.rate)
            x = np.concatenate(list(self.ring), axis=1)
            if x.shape[1] < n:
                raise ValueError('实时窗口尚未收集足够样本')
            x = x[[self.labels.index(l) for l in m['channels']], -n:]
            if not np.isfinite(x).all() or np.max(np.ptp(x, axis=1)) > m.get('ptpLimit', 200) or np.min(np.std(x, axis=1)) < .1:
                raise ValueError('实时窗口质量不合格，本次不输出指令')
            p = predict_features(self.model, features(x, self.rate))
            index = int(np.argmax(p))
            threshold = float(min_score)
            if not np.isfinite(threshold) or not 1 / len(LABELS) <= threshold <= 1:
                raise ValueError('判定阈值应为 1/3–1')
            return dict(label=LABELS[index] if p[index] >= threshold else 'uncertain', scores=p.tolist(),
                        classes=LABELS, modelId=m['id'], sampleEnd=self.total, windowSeconds=m['windowSeconds'],
                        scoreMeaning='未校准模型分数；不是正确率', source=m['source'])

    def _load_v26(self, saved, meta, file):
        r=runtime(meta.get('engine','v26'));r.validate_channels(self.labels)
        if meta['samplingRate']!=self.rate or meta['labels']!=v26.LABELS:raise ValueError('V26 采集配置不兼容')
        if self.session and meta['sessionId']==self.session['id'] and meta['revision']!=self.session['revision']:raise ValueError('审核数据已经改变，请重新适配')
        model={k:np.array(saved[k],dtype=float) for k in ['ea','adapter_weights','adapter_bias']}
        if model['ea'].shape!=(len(r.CHANNELS),len(r.CHANNELS)) or model['adapter_weights'].shape!=(4,4) or model['adapter_bias'].shape!=(4,) or any(not np.isfinite(x).all() for x in model.values()):raise ValueError('V26 适配参数损坏')
        self.model,self.model_meta,self.model_path=model,meta,str(file)
        return self.status()

    def prepare_v26(self, source, usage_mode="test", engine="v26"):
        if engine=="atcnet":return self.prepare_atcnet(source)
        r=runtime(engine);model_name='MI-Nine' if engine=='nine' else 'V26'
        with self.lock:
            if self.active or self.job['state']=='running':raise ValueError('请先结束当前任务')
            r.validate_channels(self.labels)
            if time.monotonic()-self.last_data_at>2:raise ValueError('请先启动实时脑电')
            self.v26_warmup_generation+=1
            generation=self.v26_warmup_generation; start=self.total
            self.model=self.model_meta=None
            self.job={'state':'running','message':model_name+' 预热 0 / 20'}
            labels=list(self.labels);rate=self.rate
        def run():
            try:
                with self.condition:
                    needed=round(70*rate)
                    while self.total-start<needed:
                        if generation!=self.v26_warmup_generation or self.labels!=labels or self.rate!=rate:raise ValueError('预热已取消')
                        if time.monotonic()-self.last_data_at>3:raise ValueError('脑电中断，预热已停止')
                        self.job['message']=f'{model_name} 预热 {min(20,int((self.total-start)/(3.5*rate)))} / 20'
                        self.condition.wait(.5)
                    x=np.concatenate(list(self.ring),axis=1)[:,-needed:].copy()
                selected=x[r.validate_channels(labels)]
                for i in range(0,needed,round(3.5*rate)):
                    part=selected[:,i:i+round(3.5*rate)]
                    if not np.isfinite(part).all() or np.max(np.ptp(part,axis=1))>200 or np.min(np.std(part,axis=1))<.1:raise ValueError('预热信号质量不合格，请检查电极')
                windows=np.stack([r.preprocess(x[:,i:i+round(3.5*rate)],labels,rate,0) for i in range(0,needed,round(3.5*rate))])
                ea=r.aligned(windows)
                r.base_predict(windows[:1],ea) # Validate actual checkpoint inference before ready.
                with self.lock:
                    if generation!=self.v26_warmup_generation:raise ValueError('预热已取消')
                    self.model={'ea':ea}
                    self.model_meta=dict(format=r.FORMAT,engine=engine,id=engine+'-pretrained-ea',name=engine+' · 预训练',subject=engine,channels=r.CHANNELS,samplingRate=rate,windowSeconds=4.,labels=r.LABELS,source=source,ptpLimit=200,createdAt=int(time.time()*1000),report=None,pretrained=True)
                    self.job={'state':'done','message':model_name+' 预训练模型已就绪','model_input_usage':dict(input_usage('v26-warmup-'+uuid.uuid4().hex,'MI',len(r.CHANNELS),rate,needed,source), usageMode=usage_mode)}
            except Exception as e:
                with self.lock:
                    if generation==self.v26_warmup_generation:self.job={'state':'error','message':str(e)}
        threading.Thread(target=run,daemon=True).start()
        return self.status()

    def _predict_v26(self, min_score):
        m=self.model_meta
        r=runtime(m.get("engine","v26"))
        report=m.get('report')
        if report and (report['accuracy']<.5 or report['macroF1']<.5 or min(report['recall'])<.25):raise ValueError('个体模型验证未通过')
        threshold=float(min_score)
        if not np.isfinite(threshold) or not .25<=threshold<=1:raise ValueError('阈值应为 0.25–1')
        n=round(4*self.rate);x=np.concatenate(list(self.ring),axis=1)
        if x.shape[1]<n:raise ValueError('等待完整 4 秒窗口')
        x=x[:,-n:];idx=r.validate_channels(self.labels);selected=x[idx]
        if not np.isfinite(x).all() or np.max(np.ptp(selected,axis=1))>m['ptpLimit'] or np.min(np.std(selected,axis=1))<.1:raise ValueError('实时窗口质量不合格')
        p=r.probabilities(self.model,r.preprocess(x,self.labels,self.rate)[None])[0];i=int(p.argmax())
        return dict(label=r.LABELS[i] if p[i]>=threshold else 'uncertain',scores=p.tolist(),classes=r.LABELS,modelId=m['id'],sampleEnd=self.total,windowSeconds=3.5,source=m['source'],scoreMeaning='未校准模型分数；不是正确率')

    def _write_model_meta(self,file,meta):
        with np.load(file,allow_pickle=False) as saved:arrays={k:saved[k].copy() for k in saved.files if k!='metadata'}
        np.savez_compressed(file,**arrays,metadata=np.array(json.dumps(meta,ensure_ascii=False)))
        write_json(Path(file).with_suffix('.json'),meta)

    def rename_model(self,ident,name):
        name=str(name or '').strip()
        if not name or len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('请输入 1–80 个可见字符')
        with self.lock:
            if self.active or self.job['state']=='running':raise ValueError('请先结束当前任务')
            if ident not in {m['id'] for m in self.models()}:raise ValueError('请选择已保存模型')
            for file in self.base.glob('*/*.npz'):
                if file.stem==ident:
                    with np.load(file,allow_pickle=False) as data:meta=json.loads(str(data['metadata']))
                    meta['name']=name;self._write_model_meta(file,meta)
                    if self.model_meta and self.model_meta['id']==ident:self.model_meta['name']=name
                    return self.status()

    def prepare_atcnet(self,source):
        with self.lock:
            if self.active or self.job['state']=='running':raise ValueError('请先结束当前任务')
            r=runtime('atcnet');r.validate_channels(self.labels)
            if time.monotonic()-self.last_data_at>2:raise ValueError('请先启动实时脑电')
            self.model=r.client();self.model_meta=dict(format=r.FORMAT,engine='atcnet',id='atcnet-pretrained',name='ATCNet · 公开预训练',subject='ATCNet',channels=r.CHANNELS,samplingRate=self.rate,windowSeconds=4.,labels=r.LABELS,source=source,ptpLimit=200,createdAt=int(time.time()*1000),report=None,pretrained=True)
            return self.status()

    def _predict_atcnet(self,min_score):
        m=self.model_meta;r=runtime('atcnet');n=round(4*self.rate)
        report=m.get('report')
        if report and (report['accuracy']<.5 or report['macroF1']<.5 or min(report['recall'])<1/3):raise ValueError('ATCNet 个体模型验证未通过，请补采后重新校准')
        x=np.concatenate(list(self.ring),axis=1)[:,-n:];selected=x[r.validate_channels(self.labels)]
        if x.shape[1]!=n:raise ValueError('等待完整四秒窗口')
        if not np.isfinite(selected).all() or np.max(np.ptp(selected,axis=1))>m.get('ptpLimit',200) or np.min(np.std(selected,axis=1))<.1:raise ValueError('实时窗口质量不合格')
        result=r.predict(self.model,x,self.labels,self.rate);p=list(result['probabilities'].values());i=int(result['predicted_id'])
        threshold=float(min_score)
        if not 1/3<=threshold<=1:raise ValueError('判定阈值应为 1/3–1')
        return dict(label=r.LABELS[i] if p[i]>=threshold else 'uncertain',scores=p,classes=r.LABELS,modelId=m['id'],sampleEnd=self.total,windowSeconds=4.,source=m['source'],scoreMeaning='未校准模型分数；不是正确率')

    def trial_preview(self, ident, band='0.5-40', notch=50):
        with self.lock:
            if not self.session:
                raise ValueError('没有会话')
            t = next(t for t in self.session['trials'] if t['id'] == ident)
            if not t['file']:
                raise ValueError('中断试次没有完整波形')
            with np.load(self.folder / t['file'], allow_pickle=False) as raw:
                channels = self.session['config']['channels']
                indices = [self.session['channelLabels'].index(l) for l in channels]
                x = raw['eeg'][indices]
                rate=self.session['samplingRate']
                if band not in ('raw','0.5-40','8-30') or notch not in (0,50,60):
                    raise ValueError('审核显示滤波参数无效')
                x=np.asarray(x,dtype=float).copy()
                if not np.isfinite(x).all():
                    raise ValueError('该试次含无效采样值，不能生成连续审核波形')
                if band!='raw':
                    x-=np.median(x,axis=1,keepdims=True)
                if notch and notch<rate/2:
                    b,a=iirnotch(notch,30,fs=rate)
                    x=filtfilt(b,a,x,axis=1)
                if band!='raw':
                    lo,hi=map(float,band.split('-'))
                    x=sosfiltfilt(butter(4,[lo,min(hi,rate*.45)],fs=rate,btype='bandpass',output='sos'),x,axis=1)
                step=max(1,int(np.ceil(x.shape[1]/1500))) if band!='raw' else 1
                if step>1:
                    x=resample_poly(x,1,step,axis=1)
                return dict(data=x.tolist(), channelLabels=channels,
                            samplingRate=rate/step, decimation=step, displayBand=band, notch=notch,
                            description='display-only; raw files and quality decisions unchanged')

    def sessions(self):
        result = []
        for file in sorted(self.base.glob('*/session.json'), reverse=True)[:100]:
            try:
                s = json.loads(file.read_text(encoding='utf-8'))
                result.append(dict(id=s['id'], recordingName=s.get('recordingName',s['config'].get('recordingName','')), subject=s['config']['subject'], count=len(s['trials']), compatible=s.get('classes') in (LABELS,v26.LABELS,ATC_LABELS)))
            except (OSError, ValueError, KeyError):
                continue
        return result

    def load_session(self, ident):
        with self.lock:
            if self.active or self.job['state'] == 'running' or self.export_job['state'] == 'running':
                raise ValueError('当前任务未结束')
            if ident not in [s['id'] for s in self.sessions()]:
                raise ValueError('请选择已有会话')
            selected=None
            for file in self.base.glob('*/session.json'):
                try:
                    if file.resolve().is_relative_to(self.base.resolve()) and json.loads(file.read_text(encoding='utf-8')).get('id')==ident:
                        selected=file.parent;break
                except (OSError,ValueError):
                    continue
            if selected is None:raise ValueError('会话目录不存在')
            self.folder=selected
            self.session = json.loads((self.folder / 'session.json').read_text(encoding='utf-8'))
            self.current = None
            self.phase = 'stopped'
            self.model = self.model_meta = None
            self.job = {'state': 'idle'}
            return self.status()

    def start_export(self):
        with self.lock:
            if self.active or self.job['state'] == 'running' or self.export_job['state'] == 'running' or not self.session:
                raise ValueError('请先停止并保存，等待训练或导出完成')
            self.export_job = {'state': 'running'}
            def run():
                try:
                    result = self.export()
                    with self.lock:
                        self.export_job = dict(state='done', **result)
                except Exception as e:
                    with self.lock:
                        self.export_job = dict(state='error', message=str(e))
            threading.Thread(target=run, daemon=True).start()
            return self.status()

    def events_tsv(self):
        rows = [json.loads(line) for line in (self.folder/'events.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        rate = self.session['samplingRate']
        out = io.StringIO()
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(['onset', 'duration', 'trial_type', 'value', 'block', 'trial_id', 'sample', 'recording', 'wall_time_ms', 'missing_samples'])
        for i, e in enumerate(rows):
            kind = e['type']
            if kind == 'phase':
                kind = 'task' if e.get('phase') == 'imagery' else 'iti_rest'
            duration = 0.
            if kind in ('task','iti_rest','pause','block_rest','preparing','cue'):
                boundaries = {'task': {'phase','pause','run_stop','data_gap'},
                              'iti_rest': {'phase','pause','run_stop','block_rest'},
                              'pause': {'resume','run_stop','data_gap'},
                              'block_rest': {'phase','pause','run_stop'},
                              'preparing': {'phase','pause','run_stop'},'cue': {'phase','pause','run_stop'}}[kind]
                next_event = next((r for r in rows[i+1:] if r['type'] in boundaries), None)
                if next_event and 'recordingSample' in e and next_event.get('recordingSessionId') == e.get('recordingSessionId'):
                    duration = max(0, next_event['recordingSample']-e['recordingSample']) / rate
            local = e.get('recordingSample')
            writer.writerow([f'{local/rate:.6f}' if local is not None else 'n/a', f'{duration:.6f}', kind,
                             e.get('label','n/a'), e.get('block','n/a'), e.get('trialId','n/a'),
                             local if local is not None else 'n/a', e.get('recordingSessionId','n/a'), e['markerAt'], e.get('missingSamples',0)])
        return out.getvalue()

    def export(self):
        with self.lock:
            if self.active or self.job['state'] == 'running' or not self.session:
                raise ValueError('请先停止并保存，等待训练完成')
            folder = self.folder
            artifacts = list(self.session['artifacts'])
            file = self.base / (recording_name(self.session.get('recordingName') or self.session['id']) + '-export-' + uuid.uuid4().hex[:6] + '.zip')
        with zipfile.ZipFile(file, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('session/events.tsv', self.events_tsv())
            z.writestr('session/events_readme.txt', 'onset/duration in seconds relative to recording segment; sample zero-based. task/rest = instructed rest class; iti_rest = between-trial rest. Software chunk-boundary timing, not hardware trigger. JSONL contains full timing/audit. Legacy exports without recordingSample use n/a, never fabricated offsets.\n')
            for p in folder.iterdir():
                if p.is_file() and p.name!='events.tsv': z.write(p, 'session/' + p.name)
            for i, a in enumerate(artifacts):
                for key in ['filePath', 'markerPath']:
                    p = Path(a.get(key, ''))
                    if p.is_file() and p.parent != folder:
                        z.write(p, f'recordings/run{i+1}/' + p.name)
                        if key == 'filePath':
                            for suffix in ('.mapping.json', '.segment.json'):
                                sidecar=p.with_suffix(suffix)
                                if sidecar.is_file():z.write(sidecar, f'recordings/run{i+1}/'+sidecar.name)
        return dict(filePath=str(file), fileSizeBytes=file.stat().st_size)

    def status(self):
        with self.lock:
            s = self.session
            counts = {l: sum(t['label'] == l and t['accepted'] and t['quality']['valid'] for t in s['trials']) if s else 0 for l in (s['classes'] if s else LABELS)}
            return dict(active=self.active, paused=self.paused, phase=self.phase, current=self.current,
                        remaining=len(self.queue), counts=counts, session=s, folder=str(self.folder or ''),
                        job=self.job, exportJob=self.export_job, model=self.model_meta, modelPath=self.model_path, totalSamples=self.total,
                        eegFresh=bool(self.last_data_at and time.monotonic() - self.last_data_at < 2))
