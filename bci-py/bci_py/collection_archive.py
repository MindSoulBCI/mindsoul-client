"""Persist task schedules/events next to raw EEG; export closed recordings only."""
import csv
import io
import json
import os
import re
import threading
import time
import uuid
import zipfile
from .recording_names import recording_name, acquisition_folder
from pathlib import Path


class CollectionArchive:
    def __init__(self, recorder):
        self.recorder = recorder
        self.active = None
        self.lock = threading.RLock()

    @property
    def root(self):
        return Path(self.recorder.base_dir).resolve()

    def _folder(self, session):
        folder = (self.root / session.get('storageFolder', 'task-sessions/' + session['id'])).resolve()
        if not folder.is_relative_to(self.root):
            raise ValueError('任务保存目录无效')
        return folder

    def _find(self, ident):
        if not isinstance(ident,str) or not re.fullmatch(r'task-[a-f0-9]{32}',ident):
            raise ValueError('会话编号无效')
        legacy=self.root/'task-sessions'/ident/'session.json'
        candidates=[legacy] if legacy.is_file() else self.root.rglob('session.json')
        for file in candidates:
            try:
                session=json.loads(file.read_text(encoding='utf-8'))
                if session.get('id')==ident and file.resolve().is_relative_to(self.root):
                    session['storageFolder']=file.parent.relative_to(self.root).as_posix()
                    return session
            except (OSError,ValueError,KeyError):
                continue
        raise ValueError('采集会话不存在或不匹配')

    def _save(self, session):
        folder = self._folder(session)
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / 'session.tmp'
        temp.write_text(json.dumps(session, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
        os.replace(temp, folder / 'session.json')
        return folder

    def start(self, payload):
        with self.lock:
            if self.active and payload.get('requestId') and payload.get('requestId') == self.active.get('requestId'):
                return {**self.active, 'recordingStatus': self.recorder.status()}
            if self.active:
                raise ValueError('另一采集任务尚未结束，请先结束并保存')
            state = self.recorder.status()
            if state.get('activeTrainingSessions'):
                raise ValueError('MI 正式采集正在录制，请先结束该会话')
            metadata = payload.get('metadata') or {}
            task = str(payload.get('task', 'collection'))
            subject = str(metadata.get('subject_id') or metadata.get('subject') or 'P001')
            task_name = str(metadata.get('taskName') or task)
            name = recording_name(payload.get('recordingName') or metadata.get('recordingName'), subject, task_name)
            folder = acquisition_folder(self.root, name)
            ident = 'task-' + uuid.uuid4().hex
            dedicated = bool(state.get('manualRecording'))
            # Never append a task to an operator's unrelated recording: use an independent writer.
            recording = (self.recorder.start_training(ident,task,subject,recording_name=name,folder=folder,task_name=task_name)
                         if dedicated else self.recorder.start_manual(recording_name=name,subject_id=subject,task_name=task_name,folder=folder))
            owned = True
            session = {'id': ident, 'task': task,
                       'recordingName': name, 'subjectId': subject, 'taskName': task_name,
                       'storageFolder': folder.relative_to(self.root).as_posix(), 'dedicatedTraining': dedicated,
                       'requestId': payload.get('requestId'), 'startedAt': int(time.time()*1000), 'status': 'active', 'ownedRecording': owned,
                       'recordingFiles': [recording['filePath']], 'metadata': payload.get('metadata', {}),
                       'schedule': payload.get('schedule', []), 'eventCount': 0, 'failedMarkers': 0,
                       'timeBasis': 'software_wall_clock; display onsets are not hardware TTL'}
            try:
                self._save(session)
                self.active = session
            except Exception:
                if dedicated:
                    self.recorder.stop_training(ident)
                elif owned:
                    self.recorder.stop_manual()
                raise
            return {**session, 'recordingStatus': self.recorder.status()}

    def record(self, payload, written):
        with self.lock:
            if not self.active:
                return
            session = self.active
            state = self.recorder.status()
            current = session['recordingFiles'][-1]
            active = {str(Path(h.file_path).resolve()) for h in self.recorder._active_handles()}
            written = bool(written and str(Path(current).resolve()) in active)
            row = {**(payload.get('meta') or {}), **payload, 'recordingWritten': bool(written), 'recordingFile': current,
                   'receivedAt': int(time.time()*1000), 'timeBasis': 'software_wall_clock'}
            folder = self._folder(session)
            with (folder / 'events.jsonl').open('a', encoding='utf-8') as file:
                file.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            session['eventCount'] += 1
            session['failedMarkers'] += int(not written)
            # Persist counters periodically, full events are durable on each request.
            if session['eventCount'] % 25 == 0:
                self._save(session)

    def finish(self, payload):
        with self.lock:
            if not self.active:
                return {**self._find(payload.get('sessionId')), 'recordingStatus': self.recorder.status()}
            if payload.get('sessionId') != self.active['id']:
                raise ValueError('采集会话不存在或不匹配')
            session = self.active
            session['status'] = payload.get('status', 'completed')
            session['endedAt'] = int(time.time()*1000)
            session['summary'] = payload.get('summary', {})
            session['finalEvents'] = payload.get('events', [])
            # Do not close a manual recording started by the operator; do not close
            # a replacement recorder after a device gap or another workflow restart.
            state = self.recorder.status()
            if session.get('dedicatedTraining'):
                self.recorder.stop_training(session['id'])
            elif session['ownedRecording'] and state.get('manualFilePath') == session['recordingFiles'][0]:
                self.recorder.stop_manual()
            folder = self._save(session)
            rows = [json.loads(line) for line in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines() if line] if (folder/'events.jsonl').exists() else []
            for filename, table in [('events.csv',rows),('schedule.csv',session.get('schedule',[])),('final_events.csv',session.get('finalEvents',[]))]:
                (folder/filename).write_text(self._table(table),encoding='utf-8')
            self.active = None
            return {**session, 'sessionPath': str(folder), 'recordingStatus': self.recorder.status()}

    def listing(self):
        result = []
        for file in self.root.rglob('session.json'):
            try:
                session = json.loads(file.read_text(encoding='utf-8'))
                if not re.fullmatch(r'task-[a-f0-9]{32}', session['id']):
                    continue
                session['storageFolder']=file.parent.relative_to(self.root).as_posix()
                # An unfinished journal remains recoverable after application exit.
                if session['status'] == 'active' and not self.active:
                    session['status'] = 'interrupted'
                result.append(session)
            except (OSError, ValueError, KeyError):
                continue
        return sorted(result, key=lambda s: s['startedAt'], reverse=True)[:100]

    @staticmethod
    def _table(rows):
        out = io.StringIO(newline='')
        flattened = [{k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                      for k, v in row.items()} for row in rows]
        if flattened:
            fields = list(dict.fromkeys(k for row in flattened for k in row))
            writer = csv.DictWriter(out, fields)
            writer.writeheader()
            writer.writerows(flattened)
        return '\ufeff' + out.getvalue()

    def export(self, session_id):
        if not isinstance(session_id, str) or not re.fullmatch(r'task-[a-f0-9]{32}', session_id):
            raise ValueError('会话编号无效')
        session = self._find(session_id)
        folder = self._folder(session)
        active_paths = {Path(h.file_path).resolve() for h in self.recorder._active_handles()}
        files = [Path(p).resolve() for p in session['recordingFiles']]
        if self.active and self.active['id'] == session_id or any(p in active_paths for p in files):
            raise ValueError('脑电文件仍在录制，请先结束并保存录制')
        if not files or any(not p.is_relative_to(self.root) or not p.is_file() or p.suffix != '.bdf' for p in files):
            raise ValueError('原始脑电文件缺失或路径无效；会话日志仍保留在任务目录')
        events_file = folder / 'events.jsonl'
        rows = [json.loads(line) for line in events_file.read_text(encoding='utf-8').splitlines() if line] if events_file.exists() else []
        if session['status'] == 'active' and not self.active:
            session['status'] = 'interrupted'
            session['recovered'] = True
        session['eventCount'] = len(rows)
        session['failedMarkers'] = sum(not row.get('recordingWritten', False) for row in rows)
        export_dir = self.root.parent / 'exports'
        export_dir.mkdir(parents=True, exist_ok=True)
        target = export_dir / (recording_name(session.get('recordingName') or session_id) + '-' + uuid.uuid4().hex[:8] + '.zip')
        partial = target.with_suffix('.partial')
        try:
            with zipfile.ZipFile(partial, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                archive.writestr('session.json', json.dumps(session, ensure_ascii=False, indent=2))
                archive.writestr('events.csv', self._table(rows))
                archive.writestr('schedule.csv', self._table(session.get('schedule', [])))
                archive.writestr('final_events.csv', self._table(session.get('finalEvents', [])))
                if events_file.exists():
                    archive.write(events_file, 'events.jsonl')
                hashes = {}
                import hashlib
                for i, source in enumerate(files, 1):
                    for file in [source, source.with_suffix('.jsonl'), source.with_suffix('.mapping.json'), source.with_suffix('.segment.json'), source.with_suffix('.events.csv')]:
                        if file.is_file() and file.resolve().is_relative_to(self.root):
                            arcname = f'recordings/{i:03d}/' + file.name
                            archive.write(file, arcname)
                            h = hashlib.sha256()
                            with file.open('rb') as stream:
                                for chunk in iter(lambda: stream.read(1024*1024), b''):
                                    h.update(chunk)
                            hashes[arcname] = h.hexdigest()
                archive.writestr('sha256.json', json.dumps(hashes, indent=2))
                archive.writestr('README.txt', 'BDF+ 含内嵌事件注释；同名 events.csv/JSONL 提供完整事件参数。events.csv 保留完整刺激身份、条件和软件墙钟时间；final_events.csv 为程序最终有效性记录（若有）。schedule.csv 是计划顺序，不是实际呈现日志。标记为软件时间，未经显示器/TTL 延迟验证。参考 BDF 旁 JSONL 的 onset_seconds 和 timing_basis 对齐 EEG，勿把收到事件时刻当硬件触发。\n')
            os.replace(partial, target)
        except Exception:
            partial.unlink(missing_ok=True)
            raise
        return {'path': str(target), 'recordingCount': len(files), 'eventCount': len(rows)}
