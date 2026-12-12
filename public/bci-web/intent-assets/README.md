# 自建图库 · 脑电意图候选匹配

这是独立项目，可把整个文件夹交给采集同事。程序按本目录中的图表加载图片，不读取原图像识别项目，也不需要从网上下载图库。先读 [实验方案](EXPERIMENT_PROTOCOL.md)。

短试跑、校准和测试按空格开始后，均先睁眼注视十字 60 秒，再自动进入第一张图的流程：白屏约 0.75 秒、看图至少 2 秒、提示后按一下并松开才切换。匹配使用图片出现后最初 1 秒的脑电；程序不单独保存静息脑电。

- `intent_match.py`：图库检查、脑电流发现、PsychoPy 呈现、校准与匹配。
- `stimuli/intent/`：120 张自建意图图片。
- `stimuli_manifest_intent.csv`：图片编号、词义和相对路径；程序不使用其中的旧划分和重复次数字段。
- `vocabulary.csv`：完整意图词表。

在本文件夹打开终端，使用 Python 3.9 或更高版本。采集环境需要安装 `requirements.txt` 列出的依赖；如设备不输出原始 LSL EEG，需要先配置厂商导出程序或设备适配器。

```bash
python intent_match.py validate
python intent_match.py discover
python intent_match.py calibrate --stream "替换为发现的流名称" --profile P001_S01.npz
python intent_match.py match --stream "替换为发现的流名称" --profile P001_S01.npz
```

`validate` 不需要设备或采集依赖。校准文件含原始 EEG，仅保存在授权的数据目录；请勿与项目及图片一起分发。测试输出在终端，正式试采时请留存输出。操作员按空格开始；每张图采完后，受试者等屏幕提示，按一次切换键（默认空格，可用 `--advance-key return` 改为回车）。实体按钮需能向电脑发送对应键盘按键。按 Esc 提前退出；提前退出不会保留当前运行的完整结果。
