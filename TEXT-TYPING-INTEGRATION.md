# Mindsoul 1.0 · 脑电识别与打字任务集成说明

## 代码来源与真实能力边界

- 网页端 `components/dashboard/EegTextRecognitionTask.tsx`：原实现为句子默读和内置 EEG 示例的 GLIM 模型调用，API 是 `/model-gateway/predict/sample/{index}`。这不是实时采集数据推理接口；用户提供的源码包不包含 GLIM 模型权重和可通用部署的跨设备推理模块。
- 网页端 `app/dashboard/bci-tasks/ssvep/keyboard/page.tsx`：原实现通过操作界面选中候选字符，再由 SSVEP 确认/拒绝。没有凭空声称浏览器鼠标就是眼动追踪。
- 客户端 `public/bci-web/app.js`、`ssvep-calibration.js` 已有实测设备 EEG 数据帧处理及双目标 `/web/ssvep/classify` 接口，采用 `project1_online_tdca`，校准/频率匹配可选。本次直接复用既有模块，未更改三设备驱动。

## 交付功能

1. 训练入口新增 **脑电识别**、**打字任务**；保留 MI、SSVEP、专注力入口，整体沿用原客户端的白底卡片和字号。
2. 脑电识别：以句子默读任务做真实 EEG 采集。启用需要连接硬件、实时数据帧最近 3 秒内有更新，且原始数据正在录制。开始与结束会通过现有 `/web/marker/report` 写入 `READ_START`/`READ_END`，事件注释携带被试编号、目标句子、试次 ID。停止后可导出试次记录 CSV（不是原始 EEG 文件）；原始 EEG 继续由客户端录制管理器保存。
3. 打字任务：手动点选候选字符，打开原有 SSVEP 双目标刺激屏；A 为确认，B 为拒绝。完成一次分类后关闭刺激屏，点击“读取本次判定”。只有真实采集接口返回 `accepted=true` 且 `label=A` 才添加字符；B/NO_DECISION/过期/低置信度一律不输入。模型结果在刺激屏关闭前独立快照，防止被原组件清空。支持空格、退格、清空及文本导出。
4. 不包含“无需眼动硬件即可预测看哪个字符”的逻辑；不包含“已经部署的跨被试自然语言 EEG 解码模型”。

## 使用顺序

- 按原版 `02-setup.cmd` 设置环境，`03-start-hardware.cmd` 启动 Windows 客户端。
- **脑电识别**：设备 → 采集实时显示 → 开始录制 → 训练 → 脑电识别 → 设置被试和句子 → 开始试次 → 结束录制并导出 EEG 文件。
- **打字任务**：设备连接并正常采集 → 训练 → SSVEP → 检查刷新率及校准 A/B → 打字任务 → 选择字符 → 打开刺激屏 → 注视 A/B 并执行一次识别 → 关闭刺激屏 → 读取本次判定。建议使用 O1/Oz/O2 等有效枕区导联，并核对设备通道映射。

## 验证边界

- 通过 `node --test public/bci-web/text-keyboard.test.js public/bci-web/attention-engine.test.js` 的 11 项测试；`node --check` 语法通过。
- 尚未完成完整 NPM/Vite 打包、Rust/Windows 便携版编译、真机 EEG/SSVEP 联调，不能宣称在 Windows 上已经端到端验收。
- EEG 录制标记正确性、实时分类时间窗、屏幕刷新与视觉刺激同步、光敏性风险提示和实际准确率必须现场核验。长时间观看闪烁刺激可能引发不适，出现不适立即停止。

## 修改文件

- `public/bci-web/index.html`：任务入口和两项任务布局。
- `public/bci-web/text-keyboard.js`：任务流程、标记、SSVEP 字符确认、导出。
- `public/bci-web/app.js`：混入任务与预测快照。
- `public/bci-web/workflow.js`：切换任务时结束默读试次。
- `public/bci-web/styles.css`：统一主题布局。
- `public/bci-web/text-keyboard.test.js`：自动化基础测试。
