# Mindsoul 1.0 · 专注力螺旋丸实验性集成

## 来源与结论
- 来源：用户提供的网页端 `components/bci/AttentionRasengan.tsx` 与 `public/bci/rasenshuriken_glb_preview.html`。已复用原 Three.js 螺旋丸着色器及粒子效果。
- 采用用户提供的 Three.js 模块副本作为本地依赖，动画不依赖 CDN。保留原版权标记。
- 网页端 `app/dashboard/(shell)/bci-tasks/[task]/page.tsx` 的 `attentionLevel` 来自滑块，没有发现现成的、可直接部署的专注度预训练模型权重。
- 客户端已有 `/bci/eeg/raw` 实时多通道帧处理；本次只从通过数据来源校验的 `liveWaveformBuffer` 中读取数据，不更改三厂家驱动或录制文件。

## 运行
1. 原客户端正常安装依赖，运行 `03-start-hardware.cmd` 或按既有流程生成 Windows 便携版。
2. 连接 EEG 设备，启动脑电实时采集，保证有效电极位置映射。
3. 训练 → 专注力 → 放松基线（睁眼静坐）约 20 个有效窗口。
4. 专注校准（睁眼心算）约 20 个有效窗口。若比值没有形成可靠区分，要求重新校准。
5. 启动实时反馈，螺旋丸粒子效果跟随 0–100 的**个体相对指标**变化。

## 算法与局限
- `attention-engine.js` 使用 4 秒 EEG 数据窗、Hann 窗及 Goertzel 谱估计（约 1 Hz 频点），提取 theta 4–7 Hz / alpha 8–12 Hz / beta 13–30 Hz 相对谱功率。
- 仅纳入可识别位置标签的额/中央/顶区 EEG 电极；至少 2 个有效通道。`CH01` 等需要正确映射电极名。
- 使用 log(beta/(alpha+theta)) 作为**启发式谱特征**，校准两阶段形成个体参考区间，并以指数平滑显示。
- 不同任务、睁闭眼、运动伪迹、眼动、参考方式及药物等均可能影响频谱；此值不是主观专注的直接测量，不是分类准确率或疾病诊断依据。
- 两阶段只有连续时窗，具有明显重叠和统计依赖性，不能宣称获得独立样本数 20 或经过有效泛化验证。
- 该原型不含第三方预训练注意力分类权重：已找到相关公开算法和数据集，但无法保证跨设备的采样率、通道与标签迁移；须后续训练、跨被试评估和现场标定后再声称具备识别准确率。
- 无设备数据、无有效电极、四秒数据不足、校准区分不足、掉线时不输出伪造分数。
- 使用的是实时**显示数据帧**；需要确认设备采集的单位、参考与当前显示滤波是否适合科研指标。

## 文件
- `public/bci-web/attention-rasengan.html`、`attention-three.module.js`：本地螺旋丸渲染。
- `public/bci-web/attention-engine.js`：谱特征与个体指标。
- `public/bci-web/attention-mixin.js`：流程与真实 EEG 数据绑定。
- `public/bci-web/index.html`、`styles.css`、`app.js`、`workflow.js`：界面及集成。
- `public/bci-web/attention-engine.test.js`：基本自动化测试。

## 测试记录
- 通过 `node --test public/bci-web/attention-engine.test.js` 5 项测试。
- 通过 `node --check` 对新增与修改的 JS 进行静态语法检查。
- 本环境未安装项目 node_modules，因此 `npm test` 无法运行；未进行 Windows 便携编译、三设备真机联调、WebGL 渲染与预测效度检验。
