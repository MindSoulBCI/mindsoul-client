# eeg_acquisition_simulator

EEG 数据采集 SDK 模拟器，用于 bci-desktop 项目验证 SDK 加载机制。

## 使用方法

### 开发测试

```bash
cd eeg_acquisition_simulator
python test_sdk.py
```

### 打包为 .pyd

使用 Nuitka 打包：

```bash
pip install nuitka
cd eeg_acquisition_simulator
python -m nuitka --module eeg_acquisition --output-dir=dist
```

打包产物为 `dist/eeg_acquisition.pyd`，将其放在 pysidecar 可执行文件同目录下即可。

### 验证加载

查看 `sdk_simulator.log` 文件：
- 有 `[EEG_SIM]` 日志 → 加载的是模拟器
- 没有日志 → 加载的是真 SDK
