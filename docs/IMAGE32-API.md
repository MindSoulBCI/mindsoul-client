# MindSoul 32通道图像分类接口

模型版本 `atms32_closedset_v1`。公网通过8502认证网关访问，内部模型服务仍监听 `127.0.0.1:8021`。

## 8502公网接口（2026-11-30更新）

所有请求需带 `X-API-Key` 请求头。密钥由管理员通过受控渠道提供给同事。

| 操作 | 方法 | URL |
|---|---|---|
| 健康检查 | GET | http://182.150.59.12:8502/model-api/image32/health |
| 示例分类 | POST | http://182.150.59.12:8502/model-api/image32/predict/sample/0 |
| 自定义EEG分类 | POST | http://182.150.59.12:8502/model-api/image32/predict |

PowerShell先设置环境变量 `EEG_IMAGE32_API_KEY`，再执行：

```powershell
curl.exe -H "X-API-Key: $env:EEG_IMAGE32_API_KEY" http://182.150.59.12:8502/model-api/image32/health
curl.exe -X POST -H "X-API-Key: $env:EEG_IMAGE32_API_KEY" http://182.150.59.12:8502/model-api/image32/predict/sample/0
python 调用示例.py --base http://182.150.59.12:8502/model-api/image32 --sample 0
```

缺失或错误密钥返回401。公网入口为HTTP，真实脑电数据请使用可信VPN或下面的加密SSH隧道。请求体上限24 MiB。

## Windows同事连接

需要服务器授权的SSH账号及密钥，使用Windows自带OpenSSH。在终端执行以下命令，并保持终端开启。使用服务维护者提供的服务器地址与授权账号。

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 18021:127.0.0.1:8021 <授权SSH账号>@<模型服务器>
```

该命令通过加密SSH连接访问服务器8021端口，在同事电脑提供 `http://127.0.0.1:18021`。若18021已占用，选择其他本地端口，并同步调整调用地址。

## API

| 操作 | 方法 | URL（隧道连接后） |
|---|---|---|
| 健康检查 | GET | http://127.0.0.1:18021/image32/health |
| 示例分类 | POST | http://127.0.0.1:18021/image32/predict/sample/0 |
| 自定义EEG分类 | POST | http://127.0.0.1:18021/image32/predict |
| OpenAPI定义 | GET | http://127.0.0.1:18021/openapi.json |
| 在线交互文档 | GET | http://127.0.0.1:18021/docs |

示例编号为0–199，使用公开受试者对应图片的10次留出记录进行预测平均。

```powershell
curl.exe http://127.0.0.1:18021/image32/health
curl.exe -X POST http://127.0.0.1:18021/image32/predict/sample/0
curl.exe -H "Content-Type: application/json" --data-binary "@request.json" http://127.0.0.1:18021/image32/predict
```

## 自定义EEG请求

JSON字段 `eeg` 为二维 `[32][250]` 或三维 `[N][32][250]`，N为1–80。`channel_names`必须含以下32个名称且不重复，服务会按名称重排。Fz保留占位并在计算前置零。

```text
Fp1 Fp2 AFz F7 F3 Fz F4 F8 FT7 FC3 FCz FC4 FT8 T7 C3 Cz
C4 T8 TP7 CP3 CP4 TP8 P7 P3 Pz P4 P8 PO3 PO4 O1 Oz O2
```

其他字段为 `sampling_rate_hz: 250` 和 `preprocessed: true`。

输入要求与训练数据匹配的预处理。把1000Hz原始数据简单改标签、缩放或降采样，不能保证得到匹配的输入。当前训练数据经过公开数据集的63通道预处理后选取31通道，原始设备端的等价预处理、参考及时间窗尚待验证。API的250Hz检查只验证声明值，调用方负责数据实际采样率。

## 返回

返回 `status`、`model`、`input_shape`、`fz_masked`、`confidence_calibrated: false`、`candidates`。候选列表最多5项，每项包含0起始 `sample_index`、`score` 和 `stimulus_image_url`。分数为softmax输出，未做概率校准。

`stimulus_image_url` 是官网相对路径 `/eeg-image/stimulus/{编号}`，需要与已部署官网地址拼接。该图片路径由原图像服务提供，32通道服务本身不托管刺激图片。

模型只在公开受试者sub-01、固定200图的重复记录划分上验证。单次Top-1为33.1%，5次预测平均为88.5%，10次为98.0%，不能作为真实设备或新用户的准确率。接口支持多次记录的logits平均。

常见错误为422（形状、通道、采样率或预处理声明不符）、404（样本编号越界）、连接拒绝（隧道未启动、隧道断开或服务未运行）。当前进程未配置开机自启，服务器重启后需维护人员恢复服务。
