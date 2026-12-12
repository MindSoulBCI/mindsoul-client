# bci-py

## EEG 设备配置（双设备验收版）

sidecar 通过 `/bci/device/profiles` 和 `/bci/device/configure` 暴露两个采集配置：

- `boruien_eeg32pro`：博瑞恩 EEG32Pro，使用随包的厂商 Python `.pyd` SDK。
- `neuracle_w3_parrot32`：博睿康 Neuracle W3 / Parrot 32，连接 `Neuracle.EEGRecorder` 的 DataService TCP 转发（默认 `127.0.0.1:8712`）。

博睿康数据按厂家 MATLAB API 解析为小端 `float32`，帧内顺序为 EEG 通道后接可选 TRG 通道。通道标签与采样率由 BCI Web 配置，并同步用于实时预览和 BDF 录制。

`bci-py` 是桌面端集成的 Python sidecar 项目目录。
当前仓库同时保留了 [`bci-pydemo`](/Users/sunxiaolong/projects/bci-desktop/bci-pydemo) 作为无硬件场景下的 demo sidecar。

当前阶段：

- 该目录内的脚本由 `bci-desktop` 在本地开发和测试时直接调用
- Rust 侧可按模式选择启动这里的真实 sidecar 或 `bci-pydemo` 的 demo sidecar
- 包内逻辑位于 `bci_py/`，根目录脚本仅作为兼容入口

后续目标：

- `bci-py` 可以独立演进为单独项目
- 桌面端构建或打包阶段再将其产物集成进最终应用

当前入口：

- 开发脚本：`python_demo.py`
- Python 包：`bci_py/`
- 项目元数据：`pyproject.toml`
- 最小单测：`tests/`

真实模式要求：

- Windows 10/11 64-bit
- Python 3.10
- `numpy`
- 供应商提供的 `eeg_acquisition` 模块

当前真实 sidecar 已经接入：

- 设备连接 / 断开
- 设备状态查询
- 启停 EEG 推流
- UDP 唤醒放大器
- 将真实 chunk 转成 `/bci/eeg/push`

当前仍为占位的部分：

- `classification` 相关结果仍是 mock
- 自动重连和更细粒度硬件诊断仍待补充
