"""Closed manual segments and streaming ZIP export; never accepts source paths from UI."""
import hashlib
import json
import os
import uuid
import zipfile
from datetime import datetime
from pathlib import Path


def save_segment(artifact, *, channel_labels, sampling_rate, sample_count, simulated):
    path = Path(artifact['filePath'])
    data = {**artifact, 'channelLabels': channel_labels, 'samplingRate': sampling_rate,
            'sampleCount': sample_count, 'signalDurationSeconds': sample_count / sampling_rate,
            'simulated': simulated, 'closed': True}
    target = path.with_suffix('.segment.json')
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, target)


class RecordingCatalog:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.export_dir = self.root.parent / 'exports'

    def list(self, active_paths=()):
        active = {Path(p).resolve() for p in active_paths}
        segments = []
        for path in self.root.glob('**/*.bdf'):
            source = path.resolve()
            if not source.is_relative_to(self.root) or source in active:
                continue
            try:
                metadata = source.with_suffix('.segment.json')
                if metadata.exists():
                    data = json.loads(metadata.read_text(encoding='utf-8'))
                    if data.get('closed') is not True:
                        continue
                else:
                    # Recover recordings made before the catalog existed. A readable,
                    # finalized BDF header is required; open writers are excluded above.
                    import pyedflib
                    with pyedflib.EdfReader(str(source)) as reader:
                        labels = reader.getSignalLabels()
                        rate = float(reader.getSampleFrequency(0))
                        duration = float(reader.file_duration)
                        started = int(reader.getStartdatetime().timestamp() * 1000)
                        data = {'startedAt': started, 'endedAt': started + int(duration*1000),
                                'durationMs': int(duration*1000), 'signalDurationSeconds': duration,
                                'samplingRate': rate, 'channelLabels': labels, 'closed': True}
                # Paths and IDs are reconstructed from trusted files, not sidecar fields.
                relative = source.relative_to(self.root).as_posix()
                segments.append({**data, 'recordingId': hashlib.sha256(relative.encode()).hexdigest()[:24],
                                 'filePath': str(source), 'fileName': source.name,
                                 'fileSizeBytes': source.stat().st_size,
                                 'simulated': 'virtual-replay-tests' in source.relative_to(self.root).parts,
                                 'kind': data.get('kind','manual')})
            except (OSError, ValueError, KeyError, RuntimeError):
                continue
        return sorted(segments, key=lambda item: item['startedAt'], reverse=True)

    def export(self, recording_ids, active_paths=()):
        if not isinstance(recording_ids, list) or not recording_ids or len(recording_ids) > 1000:
            raise ValueError('请选择 1–1000 段录制')
        if any(not isinstance(item, str) for item in recording_ids):
            raise ValueError('录制编号无效')
        ids = list(dict.fromkeys(recording_ids))
        known = {item['recordingId']: item for item in self.list(active_paths)}
        if any(item not in known for item in ids):
            raise ValueError('录制不存在或尚未关闭，请刷新列表')
        selected = sorted((known[item] for item in ids), key=lambda item: item['startedAt'])
        self.export_dir.mkdir(parents=True, exist_ok=True)
        name = f"EEG-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.zip"
        target = self.export_dir / name
        temporary = target.with_suffix('.partial')
        try:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                manifest = []
                for index, item in enumerate(selected, 1):
                    source = Path(item['filePath']).resolve()
                    if not source.is_relative_to(self.root):
                        raise ValueError('录制路径无效')
                    folder = f'{index:03d}-{source.stem}'
                    archive.write(source, folder + '/' + source.name)
                    marker = source.with_suffix('.jsonl')
                    if marker.is_file() and marker.resolve().is_relative_to(self.root):
                        archive.write(marker, folder + '/' + marker.name)
                    for sidecar in [source.with_suffix('.mapping.json'), source.with_suffix('.segment.json'), source.with_suffix('.events.csv')]:
                        if sidecar.is_file() and sidecar.resolve().is_relative_to(self.root):
                            archive.write(sidecar, folder + '/' + sidecar.name)
                    for task_file in ('session.json','events.jsonl','events.csv','schedule.csv','final_events.csv'):
                        sibling=source.parent/task_file
                        if sibling.is_file() and sibling.resolve().is_relative_to(self.root): archive.write(sibling,folder+'/'+task_file)
                    metadata = {k: v for k, v in item.items() if k not in ('filePath', 'markerPath')}
                    metadata['folder'] = folder
                    archive.writestr(folder + '/metadata.json', json.dumps(metadata, ensure_ascii=False, indent=2))
                    manifest.append(metadata)
                archive.writestr('manifest.json', json.dumps({'segmentCount': len(selected), 'segments': manifest}, ensure_ascii=False, indent=2))
                archive.writestr('README.txt', '每个文件夹是一段独立录制，包含原始 BDF、标记 JSONL 和元数据。各段未拼接。\nvirtual-replay-tests 来源为离线测试。\n')
            os.replace(temporary, target)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return {'path': str(target), 'segmentCount': len(selected)}
