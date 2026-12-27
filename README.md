<div align="center">

<img src="src/assets/mindsoul-logo.png" alt="MindSoul" height="180" />

# MindSoul 2.0：把脑电采集、范式实验与实时识别，装进一个桌面客户端

<p align="center">
  <img src="https://img.shields.io/badge/version-2.0.0-blue?style=flat-square" alt="version">
  <img src="https://img.shields.io/badge/platform-Windows%20x64-0078D6?style=flat-square" alt="platform">
  <img src="https://img.shields.io/badge/Tauri-2.10-24C8D8?style=flat-square" alt="Tauri">
  <img src="https://img.shields.io/badge/license-Modified%20Apache--2.0-lightgrey?style=flat-square" alt="license">
</p>

**多设备 EEG 实时采集 · 电极检查与原始录制 · MI / SSVEP / 专注力 / 认知范式 · 图像与文字脑机识别 · BrainToken 用量结算**

</div>

> 当前交付为 **Windows x64 全量源码与运行资源**（v2.0.0），非预编译安装包；线上网页服务不在本包中，不覆盖现网。部署、验收与发布前审核见 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 📰 News

> - **[v2.0.0]** 恢复正式账户 BrainToken 钱包预检、模型输入用量提交、余额/结算错误提示、同请求号重试与网页设备联动；统一应用、打包和录制元数据版本，恢复正式应用名与录制路径。
> - **[v2.0.0]** 保留 NeuSen W 自动读取通道元数据、图像32 真实导联映射与 AFz 备选导联，新增图像32 实际输入用量计量（补零与替代导联不计为额外物理通道）。
> - **[v2.0.0]** 交付 47 项 Node 原生回归测试，覆盖采集/事件、登录生命周期与正式计量接线；Windows 原生编译与真实设备/账号联调需在部署机器按 [VALIDATION.md](VALIDATION.md) 与 [DEPLOYMENT.md](DEPLOYMENT.md) 完成。

## 为什么做 MindSoul？

脑机接口的研究与工程落地，常常卡在「最后一公里」：

- **设备各自为政**：不同厂家的串口、TCP、转发协议与通道映射互不通用，换个设备就要重调参数；
- **采集与实验难对齐**：原始脑电、刺激事件、试次审核、导出分析包分散在不同工具里，复现实验成本高；
- **算法与真实信号脱节**：波形显示、电极接触质量、导联缺失与模型输入契约互相牵制，离线能跑不代表在线可用；
- **模型调用缺少可核验的计费闭环**：谁在什么时候用了多少真实输入、是否重复扣费，需要服务端与客户端共同可追溯。

MindSoul 把这些环节收拢到一个桌面客户端：统一的设备接入层、实时波形与电极检查、原始录制与事件导出、可配置的范式任务、本地与远程模型推理，以及基于正式账户的 BrainToken 结算。采集、波形显示与导出本身不计费，只有有效模型调用才走结算回执。

### 核心能力

| 模块 | 能力 |
|---|---|
| **实时采集** | 真实波形监看（10 秒固定时窗、扫描线、通道组/量程/滤波/间距可调），显示参数不改写原始录制数据；电极接触质量检查 |
| **录制与导出** | 原始 EEG + 内嵌标记 + 事件表分段保存，导出完整分析包；默认目录 `Downloads/BCI/recordings` 与 `Downloads/BCI/exports` |
| **MI 运动想象** | 采集 → 数据审核/排除补采 → 模型适配 → 在线识别；支持 MI-Nine、ATCNet、V26（Motor-32）、个体 LDA，V26 前 20 区块做 EA 对齐 |
| **SSVEP** | 双目标 12/15 Hz 校准与在线识别（个体校准 / 频率匹配），支持 SSVEP 打字与摄像头注视选字 + SSVEP 确认 |
| **专注力与认知** | 专注力 V1 本地单通道推理 + 3D 粒子反馈；N-back 等情绪/认知采集范式 |
| **图像 / 文字 / 情绪 / fMRI** | 32 通道真实导联映射图像匹配（缺 AFz 时按规定备选导联并记录替代来源，Fz 置零）、63 通道远程图像重建、文字识别、FACED 情绪模型、fMRI 工作区 |
| **计量与网页联动** | 正式账户登录 `mindsoul.cn`，BrainToken 钱包预检、实际输入用量提交、同请求号重试；登录后打开线上工作台并保持账号/设备桥接 |

### 支持的设备

| 设备 | 接入方式 | 说明 |
|---|---|---|
| 慧仁创欣 EEGPro 32 | USB 串口 | 按实际端口选择；默认 EEGPro 累加校验、2000000 波特率、1000 Hz、增益 ×24、DTR/RTS 关闭 |
| 博瑞恩 WEEGO32-D | 原生 TCP（108B 放大器 / 29B 同步盒）或厂家 SDK 兼容模式 | 参数见 [BORUIEN-CONNECTION.md](BORUIEN-CONNECTION.md)，不可套用慧仁串口参数 |
| 博睿康 Pony NSM2 | 厂家采集软件 + DataService 转发 | 需确认转发地址、端口、采样率与实际通道数 |
| 博睿康 NeuSen W | Collect 官方软件转发 | 客户端自动读取通道元数据，图像32 按真实导联映射 |
| 模拟器 / 离线回放 | `04-start-simulator.cmd` / `08-start-replay.cmd` | 无硬件即可联调波形、范式与回放检查 |

## 社区与交流

欢迎扫码添加微信，备注 **「MindSoul + 姓名/单位」**，我们会拉你进入 MindSoul 用户与交流群，一起讨论设备接入、范式设计、模型集成与实验复现。

<table align="center">
  <tr>
    <td align="center" width="360">
      <strong>微信个人号（拉群）</strong>
    </td>
    <td align="center" width="360">
      <strong>线上工作台</strong>
    </td>
  </tr>
  <tr>
    <td align="center" valign="middle" height="360">
      <img src="assets/wechat-qr.jpg" height="300" alt="微信个人二维码" />
    </td>
    <td align="center" valign="middle" height="360">
      <p>使用正式账户登录<br/><a href="https://mindsoul.cn">mindsoul.cn</a></p>
      <p>客户端与网页共用同一账号与服务环境，登录后自动打开 <code>/dashboard</code> 线上工作台。</p>
    </td>
  </tr>
  <tr>
    <td align="center">
      <sub>扫码添加微信，备注「MindSoul + 姓名/单位」，邀请入群交流</sub>
    </td>
    <td align="center">
      <sub>网页内容由网站维护人员独立发布，客户端无需为其重新打包</sub>
    </td>
  </tr>
</table>

入群后可以：
- 🔔 第一时间获取客户端版本与范式更新通知
- 💬 交流多厂家设备接线、通道映射与信号质量问题
- 🧪 分享 MI / SSVEP / 图像等范式配置、数据集与实验结果
- 🛠️ 反馈 bug、提需求，参与测试与共建

## 快速开始 (Quick Start)

> 仅支持 **Windows 10/11 x64**。厂家二进制扩展按 CPython 3.10 Windows x64 编译，不能直接用于 macOS 或其他 Python 版本。

**环境依赖**：Node.js 20/22 LTS、Python 3.10 x64、Rust stable (MSVC)、Visual Studio Build Tools C++ 工作负载、WebView2 Runtime。首次安装依赖需联网。

完整解压后，在根目录依次双击：

```text
02-setup.cmd          # 安装依赖、准备 Python sidecar
01-check.cmd          # 环境与 SDK 检查
03-start-hardware.cmd # 真实设备模式启动
```

没有硬件时，用 `04-start-simulator.cmd` 启动模拟器，或用 `08-start-replay.cmd` 离线回放；需要 Windows 便携包时运行 `05-build-portable.cmd`，生成 `Mindsoul2.0.0-Windows-Portable.zip`（便携版须完整解压后运行 `START-HARDWARE.cmd`）。根目录 `06`–`20` 系列脚本提供 MI、SSVEP、回放、录制、双设备、性能、慧仁 USB 诊断与在线计量检查。

开发者常用命令：

```bash
npm run build            # tsc + vite build
npm test                 # vitest
npm run test:collection  # 采集/事件/计量/登录生命周期回归
npm run test:robot       # 机器人范式检查
npm run bundle:current   # cargo tauri build
```

## 目录结构

```text
MindSoul/
├── README.md                  # 本文件
├── src/                       # React + TypeScript 登录与主壳层
├── src-tauri/                 # Tauri 2 Rust 后端：设备通信、sidecar、录制、认证、计量
├── public/bci-web/            # 桌面加载的本地采集工作区（波形、范式、识别、导出）
├── bci-py/                    # Python 设备适配与算法：图像32、MI、SSVEP、专注力、回放
├── eeg_simulator/             # EEG 模拟器
├── browser-extension/         # 可选浏览器扩展接入
├── drivers/huiren/            # 慧仁设备驱动（第三方授权）
├── server-support/            # 服务端配置与 BrainToken 用量表迁移参考
├── protocols-20261124/        # 情绪视频诱发、N-back 等范式协议
├── docs/                      # 模型接口、数据格式、设备集成与 V26 说明
├── handoff/                   # Windows 安装/检查/诊断脚本
└── 01~20-*.cmd                # Windows 一键入口脚本
```

## 📖 文档导航

| 想了解什么 | 文档 |
|---|---|
| 设备连接、MI / SSVEP / 专注力操作 | [USER-GUIDE.md](USER-GUIDE.md) |
| 构建、BrainToken 配置、发布前审核 | [DEPLOYMENT.md](DEPLOYMENT.md) |
| 交付验证范围与未完成项 | [VALIDATION.md](VALIDATION.md) |
| 客户端与线上网页的关系 | [LIVE-WEB.md](LIVE-WEB.md) |
| 图像32 模型接口 | [docs/IMAGE32-API.md](docs/IMAGE32-API.md) |
| EDF / fMRI 接口 | [docs/EDF_FMRI_API_USAGE.md](docs/EDF_FMRI_API_USAGE.md) |
| 采集范式与数据格式 | [protocols-20261124/](protocols-20261124/)、[docs/data-format-guide.md](docs/data-format-guide.md) |
| MI V26 技术交接 | [docs/v26/技术交接.md](docs/v26/技术交接.md)、[MI-V26.md](MI-V26.md) |
| 博瑞恩连接参数 | [BORUIEN-CONNECTION.md](BORUIEN-CONNECTION.md) |
| 采集审计与计量说明 | [COLLECTION-AUDIT.md](COLLECTION-AUDIT.md)、[RELEASE-NOTES.md](RELEASE-NOTES.md) |

## 贡献与反馈

欢迎提 Issue、PR，或把你在真实设备上的接入经验、范式配置与复现结果分享到交流群。提交前请先阅读 [DEPLOYMENT.md](DEPLOYMENT.md) 的发布要求，不要将密钥、测试账号或个人数据写入提交。

模型服务与计费必须在服务端校验身份、定价与输入并做去重，客户端逻辑不作为防绕过手段；发现安全问题请优先联系维护者，不要公开披露细节。

## License

本项目客户端采用 [修改版 Apache License 2.0](LICENSE)（全文见 [LICENSE-APACHE2.0.txt](LICENSE-APACHE2.0.txt)）：允许商业使用，但未经书面授权不得基于源码运营多租户服务，且不得移除或改动前端 LOGO 与版权信息。

厂家 `.pyd` 二进制扩展、驱动、协议文档及第三方 SSVEP 实现、MI V26 权重**不适用**上述许可，详见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)；对外公开发布前须由权利人确认再分发授权。
