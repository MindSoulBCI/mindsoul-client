from .display_names import display_name
"""Project1 SSVEP on the existing acquisition stream, never a second SDK reader."""
from collections import deque
from types import SimpleNamespace
import threading
import time
import json
import uuid
import copy
import zipfile
from pathlib import Path
import numpy as np


class LocalSSVEP:
    def __init__(self, base_dir=None):
        self.condition = threading.Condition()
        self.busy = threading.Lock()
        self.chunks = deque()
        self.total = 0
        self.generation = 0
        self.signature = None
        self.last_received = 0.0
        self.model = None
        self.model_key = None
        self.base = Path(base_dir) / 'ssvep-calibration' if base_dir else None
        self.archive = None
        self.source = None
        self.quality_audit = None
        self.session_name = ""

    def clear(self):
        with self.condition:
            self.chunks.clear()
            self.total = 0
            self.generation += 1
            self.signature = None
            self.last_received = 0.0
            self.model = None
            self.model_key = None
            self.archive = None
            self.quality_audit = None
            self.session_name = ""
            self.condition.notify_all()

    def interrupt(self, missing=0):
        """Cancel incomplete windows while retaining a committed same-device calibration."""
        with self.condition:
            self.chunks.clear()
            self.total += max(0,int(missing))
            self.generation += 1
            self.last_received = 0.
            if self.model_key is not None:
                key=list(self.model_key);key[5]=self.generation;self.model_key=tuple(key)
            self.condition.notify_all()

    def push(self, data, labels, rate):
        data = np.asarray(data, dtype=float)
        if data.ndim != 2 or data.shape[0] != len(labels) or data.shape[1] == 0:
            return
        signature = (tuple(str(x).upper() for x in labels), float(rate))
        with self.condition:
            if signature != self.signature:
                self.chunks.clear()
                self.total = 0
                self.generation += 1
                self.signature = signature
                self.model = None
                self.model_key = None
            start = self.total
            self.total += data.shape[1]
            self.chunks.append((start, self.total, data.copy()))
            while self.chunks and self.chunks[0][1] < self.total - 16 * rate:
                self.chunks.popleft()
            self.last_received = time.monotonic()
            self.condition.notify_all()

    @staticmethod
    def parameters(payload):
        freqs = tuple(float(x) for x in payload.get('freqs', [12, 15]))
        window = float(payload.get('window_time', payload.get('windowTime', 3)))
        if len(freqs) != 2 or not all(np.isfinite(freqs)) or min(freqs) < 8 or max(freqs) > 40 or abs(freqs[0] - freqs[1]) < .1:
            raise ValueError('项目1为二分类：需两个不同的 8–40 Hz 频率')
        if not np.isfinite(window) or not .5 <= window <= 5:
            raise ValueError('分析窗口需为 0.5–5 秒')
        tokens = payload.get('channels', ['O1', 'OZ', 'O2'])
        if isinstance(tokens, str):
            tokens = [x.strip() for x in tokens.split(',') if x.strip()]
        if not tokens or len(tokens) > 9:
            raise ValueError('请选择 1–9 个枕顶通道；CHxx 必须明确填写 CHxx=电极名')
        threshold = float(payload.get('minMargin', .15))
        min_score = float(payload.get('minScore', .1))
        if not np.isfinite(threshold) or not 0 <= threshold <= 1 or not np.isfinite(min_score) or min_score < 0:
            raise ValueError('分数间隔阈值需为 0–1，最低分数需为非负数')
        return freqs, window, tokens, threshold, min_score

    @staticmethod
    def stimulus_layout(payload):
        raw = payload.get('stimulusLayout')
        if raw is None:
            return {}
        limits = {'screenWidthCm': (15, 200), 'viewingDistanceCm': (20, 200),
                  'targetAngle': (2, 10), 'separationAngle': (8, 40)}
        layout = {key: float(raw.get(key, float('nan'))) for key in limits}
        if any(not np.isfinite(v) or not limits[k][0] <= v <= limits[k][1] for k, v in layout.items()) or layout['separationAngle'] <= 2 * layout['targetAngle']:
            raise ValueError('刺激布局参数无效')
        return layout

    def classify(self, payload, cancel_event):
        freqs, window, tokens, threshold, min_score = self.parameters(payload)
        evaluation=str(payload.get('evaluationTarget') or '').upper()
        if evaluation not in ('','A','B'):raise ValueError('测试目标需为 A/B 或空')
        decoder=str(payload.get('decoder','adaptive'))
        if decoder not in ('adaptive','fbcca'):raise ValueError('请选择有效的识别算法')
        layout = self.stimulus_layout(payload)
        layout_key = json.dumps(layout, sort_keys=True)
        calibration = str(payload.get('calibrationLabel') or '').upper()
        if calibration and calibration not in ('A', 'B'):
            raise ValueError('校准标签需为 A 或 B')
        if calibration and payload.get('presentationMode') == 'single_check':
            raise ValueError('单目标检查不能更新双目标校准模型')
        refresh = float(payload.get('refreshRate', 60))
        if not np.isfinite(refresh) or not 50 <= refresh <= 240 or max(freqs) >= refresh / 2:
            raise ValueError('请填写实际显示器刷新率 50–240 Hz，刺激频率必须低于刷新率一半')
        if not self.busy.acquire(blocking=False):
            raise RuntimeError('已有 SSVEP 分类在执行，请等待完成')
        started = time.monotonic()
        try:
            with self.condition:
                if self.signature is None or started - self.last_received > 2:
                    raise RuntimeError('无新鲜 EEG 数据，请先连接设备、阻抗达标并开始采集')
                labels, rate = self.signature
                if rate < 250:
                    raise ValueError('项目1预处理需原始采样率至少 250 Hz')
                indices, names = [], []
                for token in tokens:
                    parts = str(token).upper().split('=')
                    hardware, name = parts[0].strip(), parts[-1].strip()
                    if (self.quality_audit or {}).get('deviceProfileId')=='huiren_eegpro32' and hardware!=name:
                        raise ValueError('慧仁电极位置以设备映射为准，训练中不能再次重命名')
                    if len(parts) > 2 or hardware not in labels:
                        raise ValueError(f'设备无通道 {hardware}；当前为 {list(labels)}')
                    if hardware.startswith('CH') and len(parts) != 2:
                        raise ValueError(f'{hardware} 未映射标准电极名，请填 {hardware}=O1 等')
                    if name not in {'O1','OZ','O2','POZ','PO3','PO4','PO5','PO6','PO7','PO8','PZ','P3','P4','P7','P8'}:
                        raise ValueError(f'{name} 不是本接口支持的枕顶电极，请确认真实位点')
                    indices.append(labels.index(hardware)); names.append(name)
                if len(set(indices)) != len(indices) or len(set(names)) != len(names):
                    raise ValueError('通道或映射位点重复')
                generation, offset = self.generation, self.total
                latency = .14
                count = int(round((window + latency) * rate))
                deadline = started + window + 3
                while self.total - offset < count:
                    if cancel_event.is_set() or generation != self.generation:
                        raise RuntimeError('采集已停止或设备已切换，分类取消')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError('EEG 数据不足或中断，分类超时')
                    self.condition.wait(min(remaining, .1))
                if cancel_event.is_set() or generation != self.generation:
                    raise RuntimeError('采集已停止或设备已切换，分类取消')
                if not self.chunks or self.chunks[0][0] > offset:
                    raise RuntimeError('分析窗口已过期，请重试')
                parts = [data[indices, max(0,offset-a):min(b,offset+count)-a]
                         for a,b,data in self.chunks if b > offset and a < offset+count]
                raw = np.concatenate(parts, axis=1)
            if not np.isfinite(raw).all() or np.any(np.std(raw, axis=1) < 1e-10):
                raise ValueError('EEG 含无效值或平直通道，请检查接触和通道映射')
            # Lazy import keeps acquisition independent of algorithm resources.
            from bci_py.project1_ssvep.preprocessing import prepare_ssvep_data
            from bci_py.project1_ssvep.classifier import BinarySSVEPClassifier
            preprocess_start = time.monotonic()
            trial = prepare_ssvep_data(SimpleNamespace(data=raw, sampling_rate=rate,
                hardware_channels=[labels[i] for i in indices], electrode_names=names),
                crop_start_seconds=latency, crop_duration_seconds=window)
            preprocess_ms = (time.monotonic() - preprocess_start) * 1000
            key = (freqs, window, tuple(indices), tuple(names), rate, generation, refresh, layout_key)
            diagnostic = payload.get('presentationMode') == 'single_check'
            with self.condition:
                if generation!=self.generation:raise RuntimeError('采集窗口已中断，分类取消')
                if not diagnostic and self.model_key != key:
                    self.model = BinarySSVEPClassifier(*freqs, refresh_rate=refresh)
                    self.model_key = key
                    self.archive = None
                model = BinarySSVEPClassifier(*freqs, refresh_rate=refresh) if diagnostic else self.model
            inference_start = time.monotonic()
            mode_before_update = 'Online TDCA' if decoder=='adaptive' and min(model._class_counts) >= 2 else 'FB-CCA'
            frequency_result=model.predict(trial,method='fbcca')
            result = model.predict(trial) if decoder=='adaptive' else frequency_result
            scores = [float(result.score_a), float(result.score_b)]
            if not np.isfinite(scores).all():
                raise ValueError('分类分数不是有限数值')
            accepted = result.confidence >= threshold and max(scores) >= min_score
            updated = False
            # Evaluation target is NEVER passed into model scoring or adaptation.
            if calibration:
                with self.condition:
                    if cancel_event.is_set() or generation != self.generation:
                        raise RuntimeError('采集已停止或设备已切换，校准取消')
                candidate=copy.deepcopy(model)
                candidate.update(trial, calibration)
                with self.condition:
                    if cancel_event.is_set() or generation != self.generation:
                        raise RuntimeError('采集窗口已中断，校准取消')
                    self._save_trial(raw, labels, indices, names, rate, freqs, window, refresh, calibration, scores, layout, payload.get('stimulusTiming'))
                    self.model=candidate
                    model=candidate
                    updated=True
            with self.condition:
                if cancel_event.is_set() or generation != self.generation:
                    raise RuntimeError('采集窗口已中断，分类取消')
            output={'result': (1 if result.label == 'A' else 2) if accepted else 0,
                'candidateResult': 1 if result.label == 'A' else 2,
                'label': result.label if accepted else 'NO_DECISION',
                'frequency': result.frequency if accepted else None,
                'scores': scores, 'scoreMargin': float(result.confidence),
                'marginIsProbability': False, 'accepted': bool(accepted),
                'engine': 'project1_online_tdca', 'mode': mode_before_update, 'decoder':decoder,
                'frequencyScores':[float(frequency_result.score_a),float(frequency_result.score_b)],
                'updated': updated, 'adaptationTrials': model._adaptation_trials,
                'calibrationTarget': calibration or None, 'calibrationCounts': dict(zip(('A','B'), model._class_counts)),
                'calibrationSessionId': self.archive.name if self.archive and not diagnostic else None,
                'diagnosticOnly': payload.get('presentationMode') == 'single_check',
                'calibrationArchive': str(self.archive) if self.archive else None,
                'refreshRate': refresh,
                'channels': names, 'samplingRate': rate, 'processedSamplingRate': 250,
                'windowTime': window, 'visualLatencySeconds': latency,
                'preprocessMs': preprocess_ms, 'inferenceMs': (time.monotonic()-inference_start)*1000,
                'elapsedMs': (time.monotonic()-started)*1000,
                'windowStartSample': offset, 'windowEndSample': offset+count,
                'timingBasis': 'post-request acquisition chunks; software timing, not hardware synchronized'}
            output['evaluationTarget']=evaluation or None
            output['evaluationCorrect']=(output['label']==evaluation) if evaluation else None
            with self.condition:
                if generation != self.generation:raise RuntimeError('采集窗口已中断，记录取消')
                self._save_recognition(raw,output,payload.get('stimulusTiming'))
            return output
        finally:
            self.busy.release()

    def _save_recognition(self, raw, output, timing):
        if not self.archive or output['updated'] or output.get('diagnosticOnly'):
            return
        folder=self.archive/'recognition';folder.mkdir(exist_ok=True)
        file='window-'+uuid.uuid4().hex[:12]+'.npz'
        np.savez_compressed(folder/file,eeg=raw)
        index=folder/'windows.json'
        records=json.loads(index.read_text(encoding='utf-8')) if index.exists() else []
        records.append(dict(file=file,savedAt=int(time.time()*1000),result=output,stimulusTiming=timing))
        while len(records)>100:
            old=records.pop(0)['file'];(folder/old).unlink(missing_ok=True)
        temp=folder/'windows.tmp';temp.write_text(json.dumps(records,ensure_ascii=False,allow_nan=False),encoding='utf-8');temp.replace(index)

    def export_calibration(self, session_id):
        if not self.busy.acquire(blocking=False):raise RuntimeError('请先停止校准或识别，再导出')
        try:
            if not self.base or session_id not in [item['id'] for item in self.list_calibrations()]:
                raise ValueError('请选择校准记录')
            folder=self.base/session_id;target=self.base/(session_id+'-diagnostic.zip')
            with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as z:
                for file in folder.rglob('*'):
                    if file.is_file() and file.suffix in ('.npz','.json'):
                        z.write(file,session_id+'/'+str(file.relative_to(folder)))
            return dict(filePath=str(target),fileSizeBytes=target.stat().st_size)
        finally:self.busy.release()

    def _save_trial(self, raw, labels, indices, names, rate, freqs, window, refresh, target, scores, layout, timing=None):
        if self.base is None:
            return
        if self.archive is None:
            self.archive = self.base / ('ssvep-' + uuid.uuid4().hex[:12])
            self.archive.mkdir(parents=True)
            manifest = dict(format='mindsoul-ssvep-calibration-v1', name=self.session_name or time.strftime('校准 %Y-%m-%d %H:%M'), source=self.source,
                channels=[labels[i] for i in indices], electrodes=names, samplingRate=rate,
                freqs=freqs, windowTime=window, refreshRate=refresh, stimulusLayout=layout, trials=[],
                contactQualityAudit=dict(self.quality_audit or {}),
                createdAt=int(time.time()*1000), evaluation='scores are computed before supervised update; use separate unlabelled trials for validation')
        else:
            manifest = json.loads((self.archive / 'session.json').read_text(encoding='utf-8'))
        if len(manifest['trials']) >= 200:
            raise ValueError('本校准会话已有 200 个试次，请重置后开始新会话')
        file = 'trial-' + uuid.uuid4().hex[:12] + '.npz'
        np.savez_compressed(self.archive / file, eeg=raw)
        manifest['trials'].append(dict(file=file, label=target, scoresBeforeUpdate=scores, stimulusTiming=timing, savedAt=int(time.time()*1000)))
        tmp = self.archive / 'session.tmp'
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        tmp.replace(self.archive / 'session.json')

    def list_calibrations(self):
        found = []
        if self.base and self.base.exists():
            for file in sorted(self.base.glob('ssvep-*/session.json'), reverse=True):
                try:
                    m = json.loads(file.read_text(encoding='utf-8'))
                    found.append(dict(name=display_name(m.get('name')) or time.strftime('校准 %Y-%m-%d %H:%M',time.localtime(m.get('createdAt',0)/1000)), id=file.parent.name, path=str(file.parent), source=m['source'],
                        trials=len(m['trials']), counts={label: sum(t['label'] == label for t in m['trials']) for label in ('A','B')},
                        channels=m['channels'], freqs=m['freqs'], windowTime=m['windowTime'], refreshRate=m['refreshRate'], stimulusLayout=m.get('stimulusLayout', {})))
                except (OSError, ValueError, KeyError):
                    continue
        return found[:100]

    def rename_calibration(self,session_id,name):
        name=str(name or '').strip()
        if not name or len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('请输入 1–80 个可见字符')
        with self.busy:
            if session_id not in {s['id'] for s in self.list_calibrations()}:raise ValueError('请选择已保存校准')
            path=self.base/session_id/'session.json';data=json.loads(path.read_text(encoding='utf-8'));data['name']=name
            temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)
            if self.archive and self.archive.name==session_id:self.session_name=name
            return dict(name=name,sessionId=session_id)

    def calibration_trials(self, session_id):
        if not self.base or session_id not in [item['id'] for item in self.list_calibrations()]:
            raise ValueError('请从当前校准列表选择会话')
        with self.busy:
            manifest=json.loads((self.base/session_id/'session.json').read_text(encoding='utf-8'))
            return dict(sessionId=session_id, trials=[dict(id=t['file'],label=t['label'],savedAt=t['savedAt'])
                        for t in reversed(manifest['trials'])])

    def restore(self, session_id, payload, source):
        if not self.busy.acquire(blocking=False):
            raise RuntimeError('SSVEP 正在执行，请稍后恢复')
        try:
            if not self.base or session_id not in [s['id'] for s in self.list_calibrations()]:
                raise ValueError('请从当前校准列表选择会话')
            folder = self.base / session_id
            m = json.loads((folder / 'session.json').read_text(encoding='utf-8'))
            freqs, window, tokens, _, _ = self.parameters(payload)
            layout = self.stimulus_layout(payload)
            layout_key = json.dumps(layout, sort_keys=True)
            refresh = float(payload.get('refreshRate', 60))
            with self.condition:
                signature, generation = self.signature, self.generation
            if not signature or time.monotonic() - self.last_received > 2:
                raise RuntimeError('请先开始当前设备的实时采集')
            labels, rate = signature
            hardware = [str(t).upper().split('=')[0].strip() for t in tokens]
            names = [str(t).upper().split('=')[-1].strip() for t in tokens]
            if (m['source'] != source or hardware != m['channels'] or names != m['electrodes'] or rate != m['samplingRate'] or
                    list(freqs) != m['freqs'] or window != m['windowTime'] or refresh != m['refreshRate'] or layout != m.get('stimulusLayout', {})):
                raise ValueError('校准的设备来源、通道映射、采样率、频率、窗口、刷新率和刺激布局必须与当前配置一致')
            if not 1 <= len(m['trials']) <= 200:
                raise ValueError('校准试次数量无效')
            excluded = None
            if payload.get('undoLast') or payload.get('excludeTrialId'):
                if payload.get('excludeTrialId'):
                    index=next((i for i,t in enumerate(m['trials']) if t['file']==payload['excludeTrialId']),None)
                    if index is None:raise ValueError('该试次不存在或已经排除')
                else:index=len(m['trials'])-1
                excluded = m['trials'].pop(index)
                m.setdefault('excludedTrials', []).append(dict(**excluded, reason='operator_excluded', excludedAt=int(time.time()*1000)))
            from bci_py.project1_ssvep.preprocessing import prepare_ssvep_data
            from bci_py.project1_ssvep.classifier import BinarySSVEPClassifier
            model = BinarySSVEPClassifier(*freqs, refresh_rate=refresh)
            for entry in m['trials']:
                file = Path(entry['file'])
                if file.name != str(file) or file.suffix != '.npz':
                    raise ValueError('校准文件名无效')
                with np.load(folder / file, allow_pickle=False) as saved:
                    raw = saved['eeg']
                if raw.shape != (len(hardware), int(round((window + .14)*rate))) or not np.isfinite(raw).all():
                    raise ValueError('校准 EEG 形状或数值无效')
                trial = prepare_ssvep_data(SimpleNamespace(data=raw, sampling_rate=rate,
                    hardware_channels=hardware, electrode_names=names), crop_start_seconds=.14, crop_duration_seconds=window)
                model.update(trial, entry['label'])
                with self.condition:
                    if generation != self.generation:
                        raise RuntimeError('设备已切换或采集已停止，恢复取消')
            with self.condition:
                self.model = model
                self.model_key = (freqs, window, tuple(labels.index(h) for h in hardware), tuple(names), rate, generation, refresh, layout_key)
                self.archive = folder
                self.session_name = display_name(m.get('name')) or time.strftime('校准 %Y-%m-%d %H:%M',time.localtime(m.get('createdAt',0)/1000))
                if excluded:
                    tmp=folder/'session.tmp'
                    tmp.write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')
                    tmp.replace(folder/'session.json')
            from .model_usage import input_usage
            restored = dict(archive=str(folder), adaptationTrials=model._adaptation_trials, counts={label: sum(t['label'] == label for t in m['trials']) for label in ('A','B')})
            if m['trials']:
                restored['model_input_usage'] = input_usage('ssvep-restore-'+uuid.uuid4().hex,'SSVEP',len(hardware),rate,round(window*rate)*len(m['trials']),source)
            return restored
        finally:
            self.busy.release()

    def reset_model(self, name=None):
        if name is not None:
            name=str(name).strip()
            if not name or len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('校准名称需为 1–80 个可见字符')
        if not self.busy.acquire(blocking=False):
            raise RuntimeError('SSVEP 正在执行，请稍后重置')
        try:
            with self.condition:
                self.model = None
                self.model_key = None
                self.archive = None
                self.session_name = name or ""
        finally:
            self.busy.release()
