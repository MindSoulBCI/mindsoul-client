# Mindsoul 1.0.12 使用与部署说明

本包为完整源码（含原有设备适配、模型权重、120 张意图图片），不是已编译的 Windows 便携程序。沿用 1.0.11 的数据保存、录制前命名及显示滤波功能。本次未修改线上网站内容或账号权限。

## 在 Windows 使用

1. 解压到新的目录，例如 D:\Mindsoul1.0.12，不要覆盖旧程序或 recordings。
2. 在装有原先构建工具的 Windows 电脑运行 `02-setup.cmd`，完成后运行 `03-start-hardware.cmd` 测试。需要 Python 3.10、Node 和 Rust/MSVC；与上一版本的构建环境一致。
3. 要交付给没有开发环境的电脑，运行 `05-build-portable.cmd`。成功后复制生成的 `Mindsoul1.0.12-Windows-Portable.zip`，解压运行 `START-HARDWARE.cmd`。
4. 使用原平台账号登录。先运行 `19-check-online-token.cmd`，输入同一账号检查服务；密码不写入报告，不执行模型推理，不申请 Token 扣减。
5. 旧数据保留在旧目录。若需在新版浏览，可在程序关闭后复制旧 recordings 到新程序对应的数据保存目录；保留原文件夹和所有同名附属文件，避免覆盖。

## 新增“意图匹配”

脑机任务 → 图像识别 → 模型识别 → 意图匹配。客户端直接使用当前已连接设备的原始 EEG，不用另开 PsychoPy 或 LSL。

1. 连接设备并启动采集，确认有效数据。填写被试编号、模板名称、每类次数。
2. 首次建议每类 2 次短试跑，完成后改用每类 12 次重新校准。默认四张图：026 洗手、095 看书、094 听音乐、080 开风扇；每轮四类各一次，顺序随机。
3. 点击“开始校准并录制”，在弹窗命名；留空默认“被试编号＋意图匹配校准”。白屏至少 0.75 秒 → 单张图 → 自动截取约 1 秒原始脑电 → 出现提示后受试者按一次空格翻页。提前按键不翻页，长按不连续翻页。
4. 校准完成自动建立并保存模板。休息后选择同一被试的模板，点击“独立测试并录制”；默认 48 个新试次，模板不更新。正确数、拒识数仅显示在操作员区域，不显示在被试刺激区域。
5. “全屏”放大被试画面；结束时 Esc 或“结束并保存”。切换任务、后台、录制中断或数据缺口将中止，保留已写入的原始数据和中止事件。未完成试次不算完成。
6. 在“采集记录与导出”导出各轮完整分析包。脑电与事件同一目录，BDF+ 内嵌简短注释；同名 `.events.csv`/`.jsonl` 保存完整事件，包括 IMAGE_ONSET、EEG_WINDOW_START/END、ADVANCE_KEY、MATCH_RESULT、TRIAL_END、INTENT_ABORT。`session.json` 记录阶段、被试、模板编号和参数。模板独立保存在 recordings/intent-profiles，不把含个人数据的模板随程序转发。

模型沿用上传包的 8 个时间分箱、通道去均值、校准集标准化及最近模板距离匹配，拒识间隔阈值 0.1。被试、设备、通道顺序、采样率不同不能共用模板。校准训练与测试匹配按已有 EEG_IMAGE 类型提交实际输入样本用量，由后端决定 Token；不是已有远程 63 通道图像重建模型，不需要补零成 63 通道。录制/刺激事件本身不单独计模型用量。

这是“同被试、固定四张图片的观看匹配”验证；四类均衡机会水平为 25%，不保证达到某个准确率，也不能当成无图自主意图解码。原始数据始终保存，默认显示滤波不修改录制数据。时间对齐采用软件画面呈现后收到的 EEG 样本边界，有屏幕、传输及缓冲延迟；不是经过光电验证的 TTL 硬件触发。

## 文字/情绪任务“网页”跳转

已确认线上网站有完整和精简两个频道。它会把带 Tauri 桥接的桌面窗口默认为 lite，白名单不包含文字与情绪，继而重定向到任务列表。

本版使用网站已支持的 `?channel=full`，并在桌面窗口内的导航中保持该参数。直接打开：
- https://mindsoul.cn/dashboard/bci-tasks/eeg-text?channel=full
- https://mindsoul.cn/dashboard/bci-tasks/emotion-recognition?channel=full

无需上传覆盖网页代码；仍由网站校验登录、机构和角色权限。如果外部普通浏览器能打开、旧客户端仍跳回列表，关闭旧客户端，确认启动的是新版。若新版完整频道仍提示无权访问，请由管理员核对当前账号权限；本版不会伪造权限。

## Token：“服务未启用”需要服务器执行的步骤

客户端不能自行开启服务器扣费。截图错误来自调用模型之前的钱包检查，尚未送入模型。旧版本把字段缺失也显示为“未启用”；本版区分真正的 false、响应字段不兼容、网络/鉴权错误。

将以下步骤交给维护 `bci-server` 的同事：

1. 保留当前生产数据库、账号、余额和运行 profile。确认部署的是包含 `ModelUsageController`、`MeteredUsageService` 的合并版本。
2. 推荐在原启动命令追加 Spring Boot 参数 `--brain-token.billing-enabled=true`。例如原命令若为 `java -jar bci-server.jar --spring.profiles.active=prd`，改为 `java -jar bci-server.jar --spring.profiles.active=prd --brain-token.billing-enabled=true`。这里 jar 名称和 prd 仅是示例，沿用服务器实际名称和 profile。
3. 或将本包 server-support/application-model-integration.yml 放入现有后端源码的 src/main/resources，重新构建，并把生产激活 profile 从原值改为“原值,model-integration”（追加在最后）。不要激活 local，不要替换现有 application.yml、数据库连接或站点配置。若已有同名配置，先比较内容，只修改 billing-enabled 和正确的 meter-url。
4. 云效 Flow / Docker：在现有后端服务的启动参数或配置管理处做同样修改，按现有流程重新发布后端容器。不要在客户端执行 java，也不要只重启前端。不要用新配置覆盖已有密钥等环境变量。
5. 保持 `brain-token.meter-url` 指向实际计量服务，原默认值为 `http://182.150.59.12:8502/model-api/braintoken/meter`。需确认后端容器/服务器能访问；若计量服务另有地址，使用实际值。
6. 登录后运行客户端的 19 检查工具。钱包 `billingEnabled=true`、余额大于 0、usage-history 成功才具备扣费前提。若 history 报表缺失，先备份数据库，再由维护者执行 server-support/model-usage-20261111.sql；已存在不用重复建表或重置数据。
7. 之后在客户端运行一次真实文字/情绪识别窗口，核对正常模型结果及“已消费 N BrainToken”回执，再检查网页用量记录。19 检查不等于已完成真实设备、模型推理和扣费联调。

不要通过关闭客户端检查或写假回执解决此问题。后端未启用时，模型识别会继续明确报错。若配置生效后出现“模型接口 HTTP …”，是下一阶段的模型服务/通道问题，需要按实际错误处理，不能用 Token 配置代替部署模型。

## 验证范围

附 VALIDATION-20261122.json。当前环境可检查 Python 服务、前端单元测试、采集回归及前端构建；无法在此完成 Windows 原生打包、真实三种 EEG 设备、生产账号扣费或服务器重启。原功能包的 README 和实验方案保留在 public/bci-web/intent-assets 供对照，本版已补上自动录制、测试结果与事件保存。
