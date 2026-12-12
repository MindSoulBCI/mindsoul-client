# MindSoul 2.0 · 部署交接

本包是 Windows x64 全量客户端源码及原运行资源（应用内部版本 2.0.0），不是已编译的安装包。网页服务器代码不在本包中，不覆盖现网。此包供团队部署、合并和公开发布前审核。

## 1. 构建
- Windows 10/11 x64；安装 Node.js 20/22 LTS、Python 3.10 x64、Rust stable（MSVC）及 Visual Studio Build Tools C++ 工作负载、WebView2 Runtime。厂家二进制扩展按 CPython 3.10 Windows x64 适配，不能直接用于 macOS。
- 完整解压到新目录，依次双击 02-setup.cmd、01-check.cmd、03-start-hardware.cmd。首次安装依赖需联网；模拟或回放使用 04-start-simulator.cmd / 08-start-replay.cmd。
- 05-build-portable.cmd 自动运行 Python/JS 检查、冻结 sidecar、构建 Tauri Release 并生成 Mindsoul2.0.0-Windows-Portable.zip。便携版须完整解压后运行 START-HARDWARE.cmd。
- 原录制和导出目录为 Downloads/BCI/recordings 和 Downloads/BCI/exports；评估版的旧目录不迁移、不删除。

## 2. 线上配置 / BrainToken
- 正式账号登录 https://mindsoul.cn；客户端与网页使用同一账号、同一服务环境。客户端恢复默认网页登录与设备桥接。浏览器扩展是可选的独立接入方式。
- 服务端需存在 GET/POST 对应账户接口、POST /api/brain-token/wallet 和 POST /api/brain-token/model-usage；核对后端已启用 brain-token.billing-enabled，并已应用用量表迁移。server-support 中是已有服务端配置/迁移参考，非完整服务器，不要直接覆盖线上配置；由服务端负责人审查后配置。
- 结算前检查登录、钱包及余额。正式模式固定 meter；不提供免计量开关。预测结果只有通过结算回执才返回；已由网关正确结算的结果不重复提交。失败或超时用原 requestId 重试，避免重复调用。有效用量由设备/算法的输入元数据提供，具体额度由后端计算。单纯连接设备、波形显示、采集导出不等于模型消费。
- 19-check-online-token.cmd 用正式账号检查钱包/网关/用量记录，不调用预测。受控真实模型验收：记录余额 → 设备采集 → 一次有效模型调用 → 检查显示回执和网页流水。有效回执应为 billingEnabled=true 且 applied/idempotent 或 no_billable_usage。需要分别验收实时、回放、训练/校准、专注反馈、远程识别、fMRI 等路径。
- 计量不得仅依赖开源客户端逻辑。服务端必须验证身份、定价、输入，去重并拒绝不受信任的用量；正式网关应使用服务端鉴权/结算，不能依赖修改客户端实现防绕过。

## 3. 图像模型和设备
- 保留 NeuSen W Collect 转发、Pony、慧仁创欣和博瑞恩，以及原有本地/远端模型、任务范式、事件录制等。NeuSen W 自动读取实际通道元数据，图像32模式按真实导联映射，缺 AFz 时仅使用规定备选导联并记录替代来源；Fz 是模型约定的置零位。替代条件下的准确率需单独验证。
- 32通道图像模型通过 EEG_IMAGE32_BASE_URL 配置服务地址，EEG_IMAGE32_API_KEY 由服务管理员在运行环境提供；EEG_IMAGE32_STIMULUS_BASE_URL 指定图片源站。运行 20-configure-image32.cmd 可选择已建立的 SSH 隧道或可信 VPN。默认服务地址沿用现有接口，不含密钥；生产建议用 HTTPS 认证网关。真实 EEG 属于敏感数据，请不要通过未加密的公网 HTTP 传输。
- 图像32实时计量采用实际采集的一秒窗口、原采样率、唯一实际输入通道数，不把补零或重复替代当作额外物理通道。内置样例需服务返回有效 input_shape，按实际样例输入规格标记 official_sample；无法确认形状则明确报错。
- MINDSOUL_MODEL_API_BASE 为文字/63通道图像/情绪模型入口。fMRI 使用其单独模型服务配置。端点在线与服务授权须在目标环境验收，接口说明见 docs/IMAGE32-API.md 和 docs/EDF_FMRI_API_USAGE.md。
- 专注力 V1 为原本本地单通道推理；保持既有信号处理与模型参数。模型分数不是跨设备或临床验证后的性能指标。

## 4. 对外发布前审核
- 本包不包含私人调试版路径、测试账号默认密码、历史补丁记录、旧调试结果/数据检查报告或 API 密钥。
- 保留运行所需厂商 SDK、驱动、预训练模型权重、素材、许可证和公开数据回归夹具。厂家 SDK/驱动/协议资料及团队模型权重的再分发授权尚未核实，详见 THIRD-PARTY-NOTICES.md。公开仓库前应由权利人确认许可；无授权资源改为受控下载/安装。勿自行添加未经确认的项目开源许可证。
- 确认正式模型服务的账户权限、HTTPS、日志脱敏、EEG 数据处理授权与服务端计量防绕过。本包未部署线上服务，也未消耗真实额度。
