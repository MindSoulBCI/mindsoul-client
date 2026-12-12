# 中文关键词＋意图 PsychoPy实验程序

该程序在同一次session中完成两项文字想象任务，但使用不同block和不同事件码：

- 关键词：台灯、空调、电视、冰箱、手机、风扇、窗帘。
- 意图：打开、关闭、增加、减少、停止、求助、暂停、确认。

开始先采60秒空屏静息，记录 `opening_rest_onset`。先做4个默念区块，圆点提示默念，词之间使用短空屏。最后一个独立区块使用方块提示轻声读，做法在实验开头统一说明。
每词12次默念、1次轻声读。每次共180次默念、15次轻声读。计划10名参与者、每人3个不同日期。
奇数参与者编号先做关键词，偶数编号先做意图。

轻声朗读使用独立的`condition=soft_read`和独立事件码，只用于对照与伪迹分析，不能混入
`condition=imagery`的文字想象训练数据。

## 文件

- `run_experiment.py`：正式PsychoPy程序。
- `experiment_config.json`：参与者/session计划、次数、时长、显示器与触发配置。
- `trigger_map.json`：所有事件码。
- `design.py`：平衡随机化逻辑。
- `trigger.py`：无触发、并口、串口或LSL触发后端。
- `validate_design.py`：不安装PsychoPy也可执行的设计检查。

## 运行前

1. 在刺激电脑安装PsychoPy Standalone或兼容的Python环境。
2. 把整个`chinese_eeg_text_collection`目录复制到刺激电脑，保持CSV相对路径不变。
3. 先保持`experiment_config.json`中的`trigger.backend`为`none`，完成全流程演练。
4. 确认EEG设备触发接口后，再改成`parallel`、`serial`或`lsl`并填写地址/端口。
5. 用光电二极管或设备厂商推荐方法验证实际显示—触发延迟；代码正确不等于硬件同步已经验证。

## 启动

在PsychoPy的Coder中打开并运行`run_experiment.py`，或在PsychoPy环境中执行：

```bash
python run_experiment.py
```

输入：

- `participant_id`：例如`sub-001`。
- `session_id`：例如`ses-01`。
- `operator_id`：例如`op-001`。
- 输出目录。

按空格开始或继续，按Esc安全中止。每个block结束后程序立即写出当前日志，即使中止也会保留已完成试次。

## 输出

- `*_trials.csv`：每个完成试次一行，含关键词/意图标签及各阶段实际翻屏时间。
- `*_events.tsv`：长格式事件表，可用于EEG分段和BIDS转换。
- `*_metadata.json`：session、随机种子、任务顺序、触发后端和完成状态。

## 正式采集前仍需确认

- EEG设备品牌、型号和触发接口。
- 刺激电脑操作系统及串口/并口地址。
- 显示器编号、分辨率和实测刷新率。
- EEG采集软件是否把8位事件码原样写入原始文件。
- 事件码是否与设备已有系统冲突。

未完成上述硬件联调前，程序只能用于行为演练，不能直接开始正式EEG采集。
