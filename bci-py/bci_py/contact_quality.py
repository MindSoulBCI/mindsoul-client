"""Boruien contact quality: manufacturer peak-to-peak rules, not ohmic impedance."""
import math
import itertools
import re
from numbers import Real

RULE = '峰峰值 10–100 μV 绿色，>100–150 μV 黄色，<10 或 >150 μV 红色；绿/黄可采集'
ELECTRODES = {'REF': 'CPz', 'GND': 'Fp1/Fp2 中间', 'A1': 'A1', 'A2': 'A2'}


def contact_raw_report(raw):
    """Bounded SDK evidence, independent of matching/normalization; never a pass."""
    truncated = [False]
    remaining = [4096]
    def scalar(value, depth=0):
        remaining[0] -= 1
        if remaining[0] < 0:
            truncated[0] = True
            return '<node limit>'
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, Real):
            number = float(value)
            return number if math.isfinite(number) else str(value)
        if isinstance(value, str):
            if len(value) > 240: truncated[0] = True
            return value[:240]
        if isinstance(value, (dict, list, tuple)):
            if depth >= 4:
                truncated[0] = True
                return '<depth limit>'
            if len(value) > 64: truncated[0] = True
            if isinstance(value, dict):
                return {str(k)[:240]: scalar(v, depth+1) for k,v in itertools.islice(value.items(),64)}
            return [scalar(v,depth+1) for v in value[:64]]
        text = repr(value)
        if len(text) > 240: truncated[0] = True
        return text[:240]
    report = {'type': type(raw).__name__}
    if isinstance(raw, dict):
        report.update(count=len(raw), entries=[{'key': scalar(k), 'value': scalar(v),
                      'valueType': type(v).__name__} for k, v in itertools.islice(raw.items(), 64)],
                      truncated=len(raw) > 64)
    elif isinstance(raw, (list, tuple)):
        report.update(count=len(raw), values=[scalar(v) for v in raw[:64]], truncated=len(raw) > 64)
    else:
        report['value'] = scalar(raw)
        if hasattr(raw, 'shape'):
            report['shape'] = list(raw.shape)
    report['truncated'] = report.get('truncated',False) or truncated[0]
    return report


def _channel_values(raw, labels, sampling_rate=None):
    """Accept the observed SDK report, keeping row indices distinct from electrodes."""
    mapping = 'electrode_names'
    sources = {}
    report_meta = None
    if isinstance(raw, dict):
        if 'channels' in raw and isinstance(raw['channels'], dict):
            rows = raw['channels']
            count = raw.get('n_channels')
            if isinstance(count,bool) or count != len(labels):
                raise ValueError('SDK 接触报告 n_channels 与当前 EEG 通道数不一致，不能映射通道')
            if sampling_rate is not None and raw.get('sampling_rate') != sampling_rate:
                raise ValueError('SDK 接触报告 sampling_rate 与当前设备采样率不一致')
            for key in ('pass_count','fail_count','abnormal_count'):
                if key in raw:
                    value = raw[key]
                    if (isinstance(value,bool) or not isinstance(value,Real) or not math.isfinite(float(value)) or
                            value < 0 or value > len(labels) or int(value) != value):
                        raise ValueError('SDK 接触报告统计字段非法：' + key)
            if 'pass_count' in raw and 'fail_count' in raw and raw['pass_count'] + raw['fail_count'] != len(labels):
                raise ValueError('SDK 接触报告通过数与失败数不等于 EEG 通道数')
            report_meta = {k:raw.get(k) for k in ('sampling_rate','duration_sec','n_channels','pass_count','fail_count','abnormal_count')}
            normalized = {str(k).strip().upper():v for k,v in rows.items()}
            if len(normalized) != len(rows):
                raise ValueError('SDK 接触报告包含重复通道标识')
            indexed = [(k,re.fullmatch(r'CH([0-9]+)',k)) for k in normalized]
            if indexed and all(match for _,match in indexed):
                mapping = 'sdk_index_to_configured_eeg_row'
                values = {}
                seen = set()
                for key, match in indexed:
                    index = int(match.group(1))
                    if index < 1 or index > len(labels) or index in seen:
                        raise ValueError('SDK 接触报告序号重复或超出 EEG 数据行范围，不能映射通道')
                    seen.add(index)
                    label = labels[index-1].upper()
                    values[label] = normalized[key]
                    sources[label] = key.lower()
            elif any(match for _,match in indexed):
                raise ValueError('SDK 接触报告混用通道序号和电极名，不能确认映射')
            else:
                values = normalized
                sources = {k:k for k in values}
        else:
            values = {str(k).strip().upper():v for k,v in raw.items()}
            sources = {k:k for k in values}
        for alias, label in [('PO3','A1'),('PO4','A2')]:
            if label not in values and alias in values:
                values[label] = values[alias]
                sources[label] = sources[alias]
    elif isinstance(raw,(list,tuple)):
        if len(raw) != len(labels):
            raise ValueError('数值列表长度与当前 EEG 通道数不一致，不能确认数据顺序')
        mapping = 'configured_eeg_row_list'
        values = dict(zip((label.upper() for label in labels),raw))
        sources = {label.upper():str(i+1) for i,label in enumerate(labels)}
    else:
        raise ValueError('阻抗接口数据必须是通道等级字典、SDK 接触报告或峰峰值列表')
    return values, sources, mapping, report_meta


def _row_quality(raw):
    if not isinstance(raw,dict):
        value, level = quality_value(raw)
        return value, level, {}
    # Manufacturer note defines peak-to-peak thresholds, not robust Vpp or spectral flags.
    # Missing raw peak-to-peak is unknown; never silently substitute a different statistic.
    field = 'vpp_peak_to_peak_uv'
    value, level = quality_value(raw.get(field))
    flag_names = ('power_ok','vpp_ok','impedance_ok','electrode_abnormal','power_near_zero','vpp_near_zero')
    flags = {k:raw[k] for k in flag_names if k in raw}
    invalid_flags = [k for k,v in flags.items() if not isinstance(v,bool)]
    failures = []
    for key, text in [('impedance_ok','厂家综合判定未通过'),('power_ok','厂家 45–55 Hz 指标未通过'),('vpp_ok','厂家 Vpp 指标未通过')]:
        if flags.get(key) is False: failures.append(text)
    for key, text in [('electrode_abnormal','厂家判定电极异常'),('power_near_zero','厂家判定功率近零'),('vpp_near_zero','厂家判定 Vpp 近零')]:
        if flags.get(key) is True: failures.append(text)
    public_flags = {k:v if isinstance(v,bool) else str(v)[:240] for k,v in flags.items()}
    details = {'valueField':field,'valueMetric':'原始峰峰值',
               'sdkMetrics':contact_raw_report(raw),'sdkFlags':public_flags,'failureReasons':failures,
               'invalidFlags':invalid_flags,'rawPeakToPeakUv':quality_value(raw.get('vpp_peak_to_peak_uv'))[0]}
    return value,level,details


def quality_value(value):
    if isinstance(value, Real) and not isinstance(value, bool):
        number = float(value)
        if not math.isfinite(number) or number < 0:
            return None, 'unknown'
        level = 'good' if 10 <= number <= 100 else 'acceptable' if 100 < number <= 150 else 'poor'
        return number, level
    text = str(value).strip().lower()
    levels = {'好': 'good', '绿色': 'good', '绿': 'good', 'good': 'good',
              '较好': 'acceptable', '黄色': 'acceptable', '黄': 'acceptable', 'acceptable': 'acceptable',
              '差': 'poor', '红色': 'poor', '红': 'poor', 'poor': 'poor', 'bad': 'poor'}
    if text in levels:
        return None, levels[text]
    # The supplied manufacturer note defines numeric returns in microvolts.
    try:
        return quality_value(float(text))
    except (TypeError, ValueError):
        return None, 'unknown'


def required_labels(labels, selected, ear_reference):
    available = {label.upper(): label for label in labels}
    normal = [label for label in labels if label.upper() not in ('A1', 'A2', 'REF', 'GND')]
    wanted = list(selected) if selected is not None else normal
    if not wanted:
        raise ValueError('至少选择一个实验关注通道')
    if any(str(label).upper() not in available for label in wanted):
        raise ValueError('关注通道必须来自当前设备的通道列表')
    wanted = [available[str(label).upper()] for label in wanted if str(label).upper() not in ('A1', 'A2', 'REF', 'GND')]
    if not wanted:
        raise ValueError('至少选择一个 EEG 关注通道，不能仅选参考或地电极')
    if ear_reference:
        if 'A1' not in available or 'A2' not in available:
            raise ValueError('当前设备未配置 A1/A2，不能确认耳参考质量')
        wanted += [available['A1'], available['A2']]
    return list(dict.fromkeys(wanted))


def normalize_boruien(raw, labels, selected=None, ear_reference=False, sampling_rate=None):
    required = required_labels(labels, selected, ear_reference)
    values, sources, mapping, report_meta = _channel_values(raw,labels,sampling_rate)
    channels = []
    for label in labels:
        item = values.get(label.upper())
        value, level, details = _row_quality(item)
        channels.append({'channel': label, 'value': value, 'unit': 'μV' if value is not None else '',
                         'level': level, 'required': label in required,
                         'sdkChannel':sources.get(label.upper()), **details,
                         'physicalLocation': ELECTRODES.get(label.upper(), label),
                         'raw': None if item is None else contact_raw_report(item) if isinstance(item,dict) else str(item)})
    # REF/GND readings are shown only if actually supplied, never fabricated as green.
    for label in ('REF', 'GND'):
        if label in values and label not in (x.upper() for x in labels):
            value, level, details = _row_quality(values[label])
            channels.append({'channel': label, 'value': value, 'unit': 'μV' if value is not None else '',
                             'level': level, 'required': False, 'physicalLocation': ELECTRODES[label], **details,
                             'raw': contact_raw_report(values[label]) if isinstance(values[label],dict) else str(values[label])})
    summary = {level: sum(c['level'] == level for c in channels) for level in ('good', 'acceptable', 'poor', 'unknown')}
    targets = [c for c in channels if c['required']]
    summary.update(total=len(channels), requiredTotal=len(targets),
                   requiredGood=sum(c['level'] == 'good' for c in targets),
                   requiredAcceptable=sum(c['level'] == 'acceptable' for c in targets),
                   requiredPoor=sum(c['level'] == 'poor' for c in targets),
                   requiredUnknown=sum(c['level'] == 'unknown' for c in targets),
                   levelsPassed=bool(targets) and all(c['level'] in ('good', 'acceptable') for c in targets), passed=False)
    # SDK aggregate/flags are diagnostic evidence, separate from the documented colour rule.
    summary['sdkAggregateUnresolved'] = False
    matched = [label for label in labels if label.upper() in values]
    diagnostics = {'rawReturn': contact_raw_report(raw), 'matchedChannels': matched,
                   'mapping':mapping,'sdkReport':report_meta,
                   'channelMapping':[{'sdkChannel':sources.get(label.upper()),'channel':label,'eegRow':i+1} for i,label in enumerate(labels)],
                   'manufacturerDocumentLocations': {'A1':'PO3','A2':'PO4'},
                   'referenceVerification':'文档为物理REF（CPz）；SDK报告未提供参考配置，尚未核实',
                   'missingChannels': [label for label in labels if label.upper() not in values],
                   'recognizedChannels': [c['channel'] for c in channels if c['level'] != 'unknown']}
    if not values:
        diagnostics['reason'] = 'empty_return'
    elif not matched:
        diagnostics['reason'] = 'channel_names_unmatched'
    elif not diagnostics['recognizedChannels']:
        diagnostics['reason'] = 'values_unrecognized'
    elif summary['requiredUnknown']:
        diagnostics['reason'] = 'required_channels_unknown'
    else:
        diagnostics['reason'] = 'recognized'
    rule = RULE + '；结构化报告使用原始峰峰值，SDK鲁棒值及综合标志仅供诊断；物理参考由设备决定' 
    return {'channels': channels, 'summary': summary, 'diagnostics': diagnostics, 'rule': rule, 'metric': 'peak_to_peak_contact_quality',
            'source': 'boruien_device_sdk', 'electrodeLocations': ELECTRODES, 'requiredChannels': required,
            'refreshIntervalMs': 3000}
