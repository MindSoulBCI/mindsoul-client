# Mindsoul Attention V1 HTTP API

此服务直接调用 V1 的 Python 推理代码和原权重。输入为 BrainLink Pro 的单通道原始脑电（raw EEG），采样率 512 Hz，每次发送按时间顺序排列的 2048 个连续样本（4 秒）。输出 0–100 分，表示当前信号在模型中相对于睁眼静息更接近心算条件的程度，可用作游戏反馈。其他设备、采样率及新的使用场景需要单独验证。

## 本地运行

Windows 安装 64 位 Python 3.12 后双击 `start-api.cmd`。也可以在当前目录执行以下命令（Linux/macOS 可把 `python` 改为 `python3`，并在虚拟环境内安装）。

```sh
python -m pip install -r requirements-api.txt
python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

启动后可通过 [接口文档](http://127.0.0.1:8000/docs) 查看并试调。

| HTTP 接口 | 用途 |
| --- | --- |
| `GET /health` | 检查服务运行和模型加载状态 |
| `GET /v1/attention/model` | 获取模型标识、通道数、采样率和窗口规格 |
| `POST /v1/attention/predict` | 为一窗原始脑电评分 |

预测请求使用 `application/json`，字段为 `sample_rate_hz`（512）、`samples`（2048 个有限数值）、`contact_ok`（布尔值，由采集端提供）。成功返回示例见下方。

```json
{"model":"Mindsoul-Attention-V1","score":61.5,"valid":true,"reason":null}
```

接触异常或信号质量未通过模型检查时，接口返回 HTTP 200，`valid` 为 `false`，`score` 为 `null`，`reason` 为 `contact` 或 `signal`。字段或窗口规格错误返回 422，超过 128 KiB 返回 413。

调用端可在首个完整窗口之后，每收到 256 个新样本发送一次（约 0.5 秒一次）。设备断开、数据出现缺口或接触异常时清空缓冲区，等待新的连续 4 秒。页面收到无效帧或超时时应暂停使用评分。

## 接入 Mindsoul 网页

推荐链路为「设备采集程序 → Mindsoul 网页或后端 → 内部推理 API → 页面反馈」。若现有后端已上线，可为它添加同源转发路由，由它负责登录鉴权、调用量统计或 Token 计量。模型 API 返回评分，设备采集与平台计量由调用方处理。各用户会话分别维护采集缓冲区，本 API 独立处理每个请求。

可将服务部署在现有后端所在服务器或私有网络。Docker 示例将模型服务放进现有后端可访问的 Docker 网络。示例中的网络名需要替换为实际网络名。

```sh
docker build -t mindsoul-attention-v1-api .
docker run -d --name mindsoul-attention --network mindsoul-internal mindsoul-attention-v1-api
```

当业务后端也在该 Docker 网络内时，向 `http://mindsoul-attention:8000/v1/attention/predict` 转发。业务后端负责 HTTPS、访问控制、超时和限流。网页使用项目配置的同源接口。模型服务本身无登录功能，按上述命令运行时容器端口仅在 Docker 网络中可访问。

浏览器页面需要应用层提供脑电来源。演示可使用示例信号或选取已有文件中的连续信号窗，实时评分则需要 BrainLink Pro 与受支持的采集链路，例如已接设备的 Windows 客户端。

## 模型来源

权重及推理代码来自 Mindsoul Attention V1。训练数据为 Ghozzi, Ammar & Souani, *BrainLink Pro EEG Dataset: Calm Rest and Mental Concentration*, Mendeley Data V1（[DOI 10.17632/cmh89hd5gf.1](https://doi.org/10.17632/cmh89hd5gf.1)，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。V1 通过分窗、频谱特征提取与逻辑回归拟合得到模型参数。
