# SSVEP 训练数据格式说明

## 文件结构

```json
{
  "startTime": 1770903679099,      // 实验开始时间戳（毫秒）
  "endTime": 1770903876543,        // 实验结束时间戳（毫秒）
  "frequencies": [                 // 使用的频率配置
    { "id": 1, "label": "8 Hz", "value": 8 },
    { "id": 2, "label": "10 Hz", "value": 10 },
    ...
  ],
  "trials": [                      // 30个试次的详细数据
    {
      "id": 1,                     // 试次序号（1-30）
      "targetFreq": 10,            // 目标频率（Hz）
      "cueStart": 1770903680000,   // Cue阶段开始时间
      "cueEnd": 1770903681000,     // Cue阶段结束时间
      "stimStart": 1770903681000,  // 刺激阶段开始时间
      "stimEnd": 1770903683000,    // 刺激阶段结束时间
      "restStart": 1770903683000,  // 休息阶段开始时间
      "restEnd": 1770903687000,    // 休息阶段结束时间
      "renderDelay": 15            // 渲染延迟（毫秒）
    },
    ...
  ]
}
```

## 字段详解

### 🕐 时间戳字段（Unix 毫秒时间戳）

所有时间戳都是**自 1970-01-01 00:00:00 UTC 以来的毫秒数**。

**转换为可读时间：**
```javascript
const date = new Date(timestamp)
console.log(date.toISOString())  // "2026-02-12T14:34:39.099Z"
```

**转换为本地时间：**
```python
import datetime
local_time = datetime.datetime.fromtimestamp(timestamp / 1000)
print(local_time.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3])
```

---

### 📊 关键计算字段

#### 1. `cueDuration = cueEnd - cueStart`
**含义：** Cue提示阶段的实际持续时间  
**理论值：** 1000ms (1秒)  
**用途：** 验证系统计时准确性

#### 2. `stimDuration = stimEnd - stimStart`
**含义：** 刺激呈现的实际持续时间  
**理论值：** 2000ms (2秒)  
**用途：** 
- 与 EEG 数据对齐时间窗口
- 提取 SSVEP 特征（通常是刺激开始后 0.5-2s）

#### 3. `restDuration = restEnd - restStart`
**含义：** 休息阶段实际持续时间  
**理论值：** 3000-4000ms (随机)  
**用途：** 确保被试有足够恢复时间

#### 4. `totalTrialDuration = restEnd - cueStart`
**含义：** 单个试次的总持续时间  
**用途：** 实验效率分析

---

### 🎯 核心分析字段

#### `targetFreq` (目标频率)
**值：** 8, 10, 12, 15, 20 Hz  
**用途：**
- **分类标签**：机器学习的目标变量（y）
- **特征提取**：在 EEG 数据中计算各频率的功率谱密度（PSD）
- **CCA 分析**：与参考信号做典型相关分析

#### `renderDelay` (渲染延迟)
**含义：** 从调用 setState 到 RAF 回调执行的时间  
**典型值：** 3-20ms  
**用途：**
- **关键校正参数**！用于对齐 EEG 和视觉刺激
- 计算公式：`actualStimOnset = stimStart + renderDelay`

---

## 💡 实际使用示例

### 1. 提取刺激时间窗口（Python）
```python
import numpy as np

def extract_trial_epoch(eeg_data, trial, fs=250):
    """
    从 EEG 数据中提取单个试次的刺激期数据
    
    参数：
        eeg_data: numpy array (channels, samples)
        trial: dict - 单个试次的 JSON 数据
        fs: int - EEG 采样率（Hz）
    
    返回：
        epoch: numpy array (channels, samples)
    """
    # 刺激实际开始时间 = stimStart + renderDelay
    stim_onset_ms = trial['stimStart'] + trial['renderDelay']
    
    # 转换为采样点索引
    start_sample = int(stim_onset_ms / 1000 * fs)
    end_sample = int(trial['stimEnd'] / 1000 * fs)
    
    # 提取数据
    epoch = eeg_data[:, start_sample:end_sample]
    
    return epoch, trial['targetFreq']  # 返回数据和标签
```

### 2. 按频率分组（Python）
```python
from collections import defaultdict

def group_by_frequency(trials):
    """按目标频率将试次分组"""
    groups = defaultdict(list)
    
    for trial in trials:
        freq = trial['targetFreq']
        groups[freq].append(trial)
    
    return groups

# 使用
groups = group_by_frequency(data['trials'])
print(f"8Hz 试次数: {len(groups[8])}")   # 6个
print(f"10Hz 试次数: {len(groups[10])}") # 6个
```

### 3. 计算 SSVEP 特征（MATLAB）
```matlab
% 提取 10Hz 试次的所有 epoch
freq_10Hz_trials = [trials([trials.targetFreq] == 10)];

% 对每个试次计算 FFT
for i = 1:length(freq_10Hz_trials)
    trial = freq_10Hz_trials(i);
    epoch = eeg_data(:, trial.stimStart:trial.stimEnd);
    
    % FFT
    fft_result = fft(epoch, [], 2);
    power = abs(fft_result).^2;
    
    % 提取 10Hz 及其谐波 (20Hz, 30Hz) 的功率
    freq_10_idx = round(10 * length(power) / fs) + 1;
    ssvep_power(i) = power(:, freq_10_idx);
end

% 平均功率作为特征
mean_power = mean(ssvep_power);
```

### 4. 数据质量检查（Python）
```python
def validate_trials(trials):
    """检查试次数据质量"""
    issues = []
    
    for trial in trials:
        # 检查 1: Cue 时长是否为 ~1000ms
        cue_duration = trial['cueEnd'] - trial['cueStart']
        if abs(cue_duration - 1000) > 100:
            issues.append(f"试次{trial['id']}: Cue时长异常 ({cue_duration}ms)")
        
        # 检查 2: 刺激时长是否为 ~2000ms
        stim_duration = trial['stimEnd'] - trial['stimStart']
        if abs(stim_duration - 2000) > 100:
            issues.append(f"试次{trial['id']}: 刺激时长异常 ({stim_duration}ms)")
        
        # 检查 3: 渲染延迟是否在合理范围
        if trial['renderDelay'] > 50:
            issues.append(f"试次{trial['id']}: 渲染延迟过高 ({trial['renderDelay']}ms)")
    
    return issues

# 使用
issues = validate_trials(data['trials'])
if issues:
    print("发现数据质量问题:")
    for issue in issues:
        print(f"  - {issue}")
else:
    print("✅ 所有试次数据正常")
```

---

## 🔬 典型分析流程

```
1. 加载 JSON 数据
   ↓
2. 同步 EEG 时间戳（如果有单独的 EEG 时间戳）
   ↓
3. 对每个试次：
   - 校正刺激开始时间（stimStart + renderDelay）
   - 提取刺激期 EEG 数据（0-2s）
   - 可选：去除前 0.5s（视觉延迟期）
   ↓
4. 特征提取：
   - FFT / PSD
   - CCA（典型相关分析）
   - FBCCA（滤波器组 CCA）
   ↓
5. 分类：
   - 训练：使用 trials 作为训练集
   - 测试：留出法或交叉验证
   ↓
6. 评估准确率
```

---

## ⚠️ 重要提示

1. **必须使用 `renderDelay` 校正**！否则会出现 10-50ms 的时间偏差

2. **不同频率试次是随机打乱的**，这是为了防止顺序效应，训练时要按频率分组

3. **时间戳精度为毫秒**，对于 250Hz 采样率的 EEG，对应 ±4 个采样点的误差

4. **建议预处理**：
   - 带通滤波：1-40Hz
   - 去趋势
   - 重参考（如平均重参考）
