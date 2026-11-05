# EEGPro 32通道脑电设备有线连接技术文档

## 1. 概述

EEGPro 是一套 **32 通道脑电实时采集系统**，前端采集硬件基于 **ADS1299** 模数转换芯片，通过 **USB 虚拟串口（CDC）** 与上位机进行有线通信。本文档详细描述有线连接的物理层、数据链路层、协议帧结构及软件实现。

---

## 2. 系统架构

```
┌──────────────────────┐         USB 线缆          ┌──────────────────────┐
│   32通道脑电采集板    │ ◄──────────────────────► │    PC 上位机 (EEGPro) │
│                      │    USB CDC 虚拟串口        │                      │
│  · ADS1299 ×4        │                           │  · QSerialPort       │
│  · MCU (协议打包)     │                           │  · CommThread        │
│  · 电池供电           │                           │  · 实时波形/频谱/地形图 │
└──────────────────────┘                           └──────────────────────┘
```

**数据流向**：脑电信号 → 电极 → ADS1299 ADC → MCU 组帧 → USB CDC → PC 上位机 → 解析/滤波/显示/存储

---

## 3. 物理层 — USB 串口

### 3.1 连接方式

设备通过 **USB 线缆** 连接至 PC。在 PC 端，设备枚举为一个 **USB CDC ACM（虚拟串口）** 设备，操作系统为其分配一个串口号（如 Windows 下的 `COM3`、Linux 下的 `/dev/ttyACM0`）。

### 3.2 串口参数

| 参数       | 值                                        | 说明                     |
| ---------- | ----------------------------------------- | ------------------------ |
| **波特率** | 115200 / 230400 / 460800 / 921600 / 1M / 2M | 默认推荐最高波特率       |
| **数据位** | 8                                         |                          |
| **校验位** | 无 (NoParity)                             |                          |
| **停止位** | 1 (OneStop)                               |                          |
| **流控**   | 无 (NoFlowControl)                        | 纯数据流，无硬件握手     |

> **波特率选择说明**：32通道 × 250~2000 Hz 采样率 × 104 字节/帧，最高吞吐约 208 KB/s。推荐使用 **2 Mbps** 波特率以保证高采样率下不丢帧。

### 3.3 软件实现（Qt C++）

```cpp
// SerialThread::doOpen() — 串口打开逻辑
auto* ser = new QSerialPort();
ser->setPortName(m_portName);        // 如 "COM5"
ser->setBaudRate(m_baudrate);        // 如 2000000
ser->setDataBits(QSerialPort::Data8);
ser->setParity(QSerialPort::NoParity);
ser->setStopBits(QSerialPort::OneStop);
ser->setFlowControl(QSerialPort::NoFlowControl);
ser->open(QIODevice::ReadWrite);
```

上位机启动时会自动枚举系统可用串口，并填充到端口下拉列表中。

---

## 4. 数据链路层 — 帧同步与校验

### 4.1 同步机制

数据流中通过搜索 **同步头 `0xA5 0x5A`** 来定位帧边界。具体流程：

1. 串口读取的原始字节追加到接收缓冲区。
2. 在缓冲区中扫描连续的 `0xA5 0x5A`。
3. 丢弃同步头之前的所有字节（垃圾数据）。
4. 等待缓冲区积累至少 `104` 字节（一帧长度）。
5. 校验通过后取走一帧，继续处理下一帧；校验失败则丢弃 1 字节重新搜索同步头。

### 4.2 校验方式

采用 **16 位累加和校验（Checksum16）**：

$$\text{checksum} = \sum_{i=0}^{101} \text{data}[i] \quad (\text{取低 16 位})$$

校验覆盖范围：帧字节 `[0]` 至 `[101]`（不含校验字段本身），共 102 字节。

接收端计算累加和并与收到的校验值比对，不一致则判定为 **CRC 错误**，丢弃该帧并向前滑动 1 字节重新对齐。

### 4.3 缓冲区管理

- 最大缓冲大小：**16384 字节**（超出部分从头部丢弃）。
- 高吞吐读取：每次尝试读取 4096 字节，并循环取出底层缓冲中所有已到达数据。

---

## 5. 帧协议定义

### 5.1 帧结构（104 字节/帧）

```
┌────────┬──────┬──────────┬────────────────────────────┬────────┬──────────┐
│ SYNC   │ SEQ  │   CNT    │      CH1 ~ CH32             │ V_BAT  │ CRC16    │
│ 2 bytes│1 byte│ 2 bytes  │     96 bytes (32×3)         │ 1 byte │ 2 bytes  │
├────────┼──────┼──────────┼────────────────────────────┼────────┼──────────┤
│[0]  [1]│ [2]  │ [3]  [4] │ [5] ... [100]              │ [101]  │[102][103]│
└────────┴──────┴──────────┴────────────────────────────┴────────┴──────────┘
```

| 偏移 | 长度 | 字段    | 说明                                                |
| ---- | ---- | ------- | --------------------------------------------------- |
| 0    | 2    | SYNC    | 同步头，固定为 `0xA5 0x5A`                          |
| 2    | 1    | SEQ     | 包序号，0~255 循环递增，用于检测丢帧                |
| 3    | 2    | CNT     | 采样计数，大端序（Big-Endian）                      |
| 5    | 96   | CH1~32  | 32 通道 EEG 数据，每通道 3 字节，24 位有符号补码    |
| 101  | 1    | V_BAT   | 电池电量百分比（0~100）                             |
| 102  | 2    | CRC16   | 前 102 字节累加和校验，高字节在前                    |

### 5.2 通道数据编码

每个通道占用 3 字节（24 bit），**大端序（MSB → LSB）**，采用 **二进制补码** 表示有符号 ADC 原始值。

**解析逻辑**：

```cpp
// 从字节流还原 24 位有符号整数
int raw = (data[off] << 16) | (data[off+1] << 8) | data[off+2];
if (raw & 0x800000)          // 若最高位为 1（负数）
    raw -= 0x1000000;        // 符号扩展为 32 位有符号
```

### 5.3 ADS1299 物理值换算

$$V_{\mu V} = \frac{\text{ADC\_raw} \times V_{\text{REF}}}{Gain \times 2^{23}} \times 10^6 \approx \text{ADC\_raw} \times 0.02235 \ \mu V/\text{LSB}$$

| 参数          | 值       |
| ------------- | -------- |
| 参考电压 VREF | 4.5 V    |
| 默认增益 Gain | 24       |
| ADC 分辨率    | 24 bit   |
| LSB → μV 系数 | ~0.02235 |

增益可通过串口命令动态切换（×1 / ×2 / ×4 / ×6 / ×8 / ×12 / ×24）。

### 5.4 32 通道国际 10-20 命名

| CH  | 名称 | CH  | 名称 | CH  | 名称 | CH  | 名称 |
| --- | ---- | --- | ---- | --- | ---- | --- | ---- |
| 1   | Fp1  | 9   | FC1  | 17  | CP5  | 25  | P8   |
| 2   | Fp2  | 10  | FC2  | 18  | CP1  | 26  | PO3  |
| 3   | F7   | 11  | FC6  | 19  | CP2  | 27  | PO4  |
| 4   | F3   | 12  | T7   | 20  | CP6  | 28  | O1   |
| 5   | Fz   | 13  | C3   | 21  | P7   | 29  | Oz   |
| 6   | F4   | 14  | Cz   | 22  | P3   | 30  | O2   |
| 7   | F8   | 15  | C4   | 23  | Pz   | 31  | A1   |
| 8   | FC5  | 16  | T8   | 24  | P4   | 32  | A2   |

---

## 6. 数据传输速率分析

### 6.1 不同采样率下的数据吞吐

| 采样率  | 帧/秒   | 原始字节/秒 | 有效数据率（96B/帧） |
| ------- | ------- | ----------- | -------------------- |
| 250 Hz  | 250     | 26,000 B/s  | 24,000 B/s           |
| 500 Hz  | 500     | 52,000 B/s  | 48,000 B/s           |
| 1000 Hz | 1,000   | 104,000 B/s | 96,000 B/s           |
| 2000 Hz | 2,000   | 208,000 B/s | 192,000 B/s          |

### 6.2 波特率与吞吐匹配

| 波特率      | 理论最大吞吐 | 支持最大采样率 |
| ----------- | ------------ | -------------- |
| 115200      | ~11.5 KB/s   | 250 Hz ✅ 500 Hz ❌ |
| 460800      | ~46 KB/s     | 500 Hz ✅ 1000 Hz ❌ |
| 921600      | ~92 KB/s     | 1000 Hz ⚠️（临界） |
| 2000000     | ~200 KB/s    | 2000 Hz ✅      |

> **建议**：始终使用 **2 Mbps** 波特率，确保 2000 Hz 采样率下链路仍有裕量。

---

## 7. 上位机命令

上位机可通过串口向采集板发送文本命令（每条命令以换行符 `\n` 结尾）。

### 7.1 采样率命令

| 命令 | 采样率  | 说明                          |
| ---- | ------- | ----------------------------- |
| `~6` | 250 Hz  |                               |
| `~5` | 500 Hz  |                               |
| `~4` | 1000 Hz | 默认                          |
| `~3` | 2000 Hz |                               |

### 7.2 增益命令

| 命令       | 增益 | 说明                          |
| ---------- | ---- | ----------------------------- |
| `gain 1`   | ×1   |                               |
| `gain 2`   | ×2   |                               |
| `gain 4`   | ×4   |                               |
| `gain 6`   | ×6   |                               |
| `gain 8`   | ×8   |                               |
| `gain 12`  | ×12  |                               |
| `gain 24`  | ×24  | 默认                          |

---

## 8. 软件数据流（完整链路）

```
┌─────────┐    ┌──────────────┐    ┌──────────────┐    ┌────────────────┐
│ USB CDC │───►│ CommThread   │───►│ processBuffer│───►│ emitFrame      │
│ 原始字节 │    │ run() 读取   │    │ 同步+校验    │    │ 解析各通道ADC  │
└─────────┘    └──────────────┘    └──────────────┘    └───────┬────────┘
                                                              │
                                              frameReceived signal
                                                              │
┌────────────────┐    ┌──────────────┐    ┌────────────────┐   │
│ CSV 文件存储   │◄───│ onPlotTimer  │◄───│ IIR 滤波器      │◄──┘
│ (可选)         │    │ 33ms/30fps  │    │ · 带通 0.5~70Hz │
└────────────────┘    │ 绘图刷新     │    │ · 陷波 50/60Hz  │
                      └──────┬───────┘    └────────────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
        ┌──────────┐  ┌──────────┐  ┌──────────┐
        │ 波形图    │  │ 频谱图    │  │ 脑地形图  │
        │ Waveform  │  │ Spectrum │  │ Topo     │
        └──────────┘  └──────────┘  └──────────┘
```

### 8.1 线程模型

- **通信线程（CommThread）**：独立 QThread，负责串口 I/O 和协议解析。解析完成的帧通过 `Qt::QueuedConnection` 信号发送到主线程。
- **主线程（GUI）**：接收 `frameReceived` 信号，执行 IIR 滤波、绘图刷新和 CSV 存储。

### 8.2 丢帧检测

利用帧中的 `SEQ` 字段（0~255 循环递增）。若相邻两帧的 SEQ 差值不为 1（考虑 255→0 的回绕），则判定为丢帧：

$$\text{drop\_count} = (\text{seq}_{\text{current}} - \text{seq}_{\text{last}} - 1 + 256) \bmod 256$$

---

## 9. 错误处理与统计

| 统计项   | 说明                                                |
| -------- | --------------------------------------------------- |
| 帧 OK    | 校验通过的成功帧计数                                |
| CRC 错误 | 校验失败计数（每 100 次打印一次日志，前 10 次逐次打印） |
| 缓冲大小 | 当前接收缓冲区积压字节数                            |
| 帧率     | 每秒成功帧数，应接近设定采样率                      |
| 吞吐     | 每秒接收字节数（kbps）                              |

每 **5 秒** 输出一次统计日志。

---

## 10. 故障排查

| 现象                 | 可能原因                   | 解决方法                              |
| -------------------- | ------------------------- | ------------------------------------- |
| 串口打开失败         | 驱动未安装 / 端口被占用    | 安装 USB CDC 驱动；关闭其他占用程序    |
| 无数据 / 帧率为 0    | 波特率不匹配              | 确认波特率设置为设备固件对应值         |
| CRC 错误率高         | 波特率过低 / USB 线缆不良  | 提高波特率至 2M；更换优质屏蔽 USB 线  |
| 帧率远低于采样率     | 链路带宽不足              | 提高波特率；降低采样率               |
| 缓冲区持续增长       | PC 处理不及（GUI 卡顿）   | 关闭频谱/地形图面板；降低采样率       |
| 丢帧率持续上升       | SEQ 不连续                 | 检查 USB 线缆；排除电磁干扰           |

---

## 11. 相关源文件索引

| 文件               | 说明                                |
| ------------------ | ----------------------------------- |
| `comm_thread.h`    | 通信线程基类、SerialThread、WifiThread 定义 |
| `comm_thread.cpp`  | 串口/TCP 打开、读写、帧同步、校验实现 |
| `eeg_protocol.h`   | 帧结构、校验算法、通道命名、颜色、增益/采样率命令 |
| `mainwindow.cpp`   | 连接 UI、端口枚举、帧接收、丢帧检测、滤波管线 |
| `mainwindow.h`     | MainWindow 类声明                   |
| `iir_filter.h`     | IIR 双二阶滤波器（带通/陷波）       |

---

## 12. Python 连接与解析示例

> 依赖：`pyserial`（`pip install pyserial`），绘图可选 `matplotlib numpy`。

### 12.1 基础帧解析器（eeg_reader.py）

```python
"""
EEGPro 32通道脑电数据 Python 读取器
协议：104字节/帧，USB虚拟串口，Checksum16校验
"""

import struct
import serial
import time

# ── 协议常量 ──
SYNC0, SYNC1  = 0xA5, 0x5A
PROTO_CH      = 32
FRAME_SIZE    = 104          # 总字节数
FRAME_CRC_END = 102          # 校验覆盖范围 [0:102]

# 32 通道 10-20 命名
CH_NAMES_1020 = [
    "Fp1","Fp2","F7","F3","Fz","F4","F8","FC5",
    "FC1","FC2","FC6","T7","C3","Cz","C4","T8",
    "CP5","CP1","CP2","CP6","P7","P3","Pz","P4",
    "P8","PO3","PO4","O1","Oz","O2","A1","A2"
]

# ADS1299 物理换算: VREF=4.5V, GAIN=24, 24bit
ADS_VREF         = 4.5
ADS_DEFAULT_GAIN = 24.0
RAW_TO_UV        = ADS_VREF / (ADS_DEFAULT_GAIN * 8388608.0) * 1e6  # ≈0.02235 µV/LSB


def checksum16(data: bytes) -> int:
    """计算 16 位累加和校验（低 16 位）"""
    return sum(data) & 0xFFFF


def parse_frame(frame: bytes):
    """
    解析一帧数据，返回 dict 或 None（校验失败）。
    frame 必须 >= 104 字节。
    """
    if len(frame) < FRAME_SIZE:
        return None

    # 校验 [0:102] 的累加和
    calc = checksum16(frame[:FRAME_CRC_END])
    recv = (frame[102] << 8) | frame[103]
    if calc != recv:
        return None

    # SEQ & CNT（大端）
    seq = frame[2]
    cnt = (frame[3] << 8) | frame[4]

    # 32 通道 24bit 有符号解析
    channels = []
    for i in range(PROTO_CH):
        off = 5 + i * 3
        raw = (frame[off] << 16) | (frame[off + 1] << 8) | frame[off + 2]
        if raw & 0x800000:          # 符号扩展
            raw -= 0x1000000
        channels.append(raw)

    vbat = frame[101]

    return {
        "seq":      seq,
        "cnt":      cnt,
        "channels": channels,   # list[int] 原始 ADC 值
        "vbat":     vbat,
    }


def raw_to_microvolts(raw: int) -> float:
    """ADC 原始值 → 微伏（µV）"""
    return raw * RAW_TO_UV
```

### 12.2 实时串口读取循环

```python
def read_eeg_stream(port: str, baudrate: int = 2000000,
                    duration_sec: float = 0, callback=None):
    """
    打开串口并持续读取 EEG 帧。

    参数
    ----
    port         : 串口号，如 "COM5" (Windows) 或 "/dev/ttyACM0" (Linux)
    baudrate     : 波特率，推荐 2000000
    duration_sec : 采集时长（秒），0 表示无限运行
    callback     : 每帧回调 callback(frame_dict)，返回 True 提前停止

    返回
    ----
    stats : dict  {frames_ok, crc_err, bytes_total, elapsed_sec}
    """
    ser = serial.Serial(
        port=port,
        baudrate=baudrate,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=0.5,          # 超时 0.5s
    )

    buf       = bytearray()
    frames_ok = 0
    crc_err   = 0
    t0        = time.time()

    print(f"[串口] 已打开 {port} @ {baudrate} bps")

    try:
        while True:
            # 检查运行时长
            elapsed = time.time() - t0
            if duration_sec > 0 and elapsed >= duration_sec:
                break

            # 读取串口数据并追加到缓冲区
            raw = ser.read(ser.in_waiting or 4096)
            if raw:
                buf.extend(raw)

            # 限制最大缓冲
            MAX_BUF = 16384
            if len(buf) > MAX_BUF:
                del buf[:len(buf) - MAX_BUF]

            # ── 帧同步与解析 ──
            while len(buf) >= FRAME_SIZE:
                # 搜索同步头 0xA5 0x5A
                sync_idx = -1
                for i in range(len(buf) - 1):
                    if buf[i] == SYNC0 and buf[i + 1] == SYNC1:
                        sync_idx = i
                        break

                if sync_idx < 0:
                    # 无同步头，保留末尾少量字节
                    if len(buf) > FRAME_SIZE - 1:
                        del buf[:len(buf) - (FRAME_SIZE - 1)]
                    break

                # 丢弃同步头前的垃圾
                if sync_idx > 0:
                    del buf[:sync_idx]

                if len(buf) < FRAME_SIZE:
                    break  # 数据不足，等待下次读取

                # 校验
                calc = checksum16(buf[:FRAME_CRC_END])
                recv = (buf[102] << 8) | buf[103]

                if calc == recv:
                    frames_ok += 1
                    frame = parse_frame(bytes(buf[:FRAME_SIZE]))
                    del buf[:FRAME_SIZE]

                    if callback and frame:
                        stop = callback(frame)
                        if stop:
                            return _make_stats(frames_ok, crc_err,
                                               ser.in_waiting, len(buf), t0)
                else:
                    crc_err += 1
                    del buf[:1]  # 滑 1 字节重新对齐

    except KeyboardInterrupt:
        print("\n[用户中断]")

    finally:
        ser.close()
        print(f"[串口] 已关闭")

    return _make_stats(frames_ok, crc_err, 0, len(buf), t0)


def _make_stats(frames_ok, crc_err, ser_buf, buf_size, t0):
    elapsed = time.time() - t0
    return {
        "frames_ok":   frames_ok,
        "crc_err":     crc_err,
        "serial_buf":  ser_buf,
        "ring_buf":    buf_size,
        "elapsed_sec": elapsed,
        "fps":         frames_ok / elapsed if elapsed > 0 else 0,
    }
```

### 12.3 控制命令发送

```python
def send_cmd(ser: serial.Serial, cmd: str):
    """发送文本命令（自动追加 \\n）"""
    data = cmd.encode("utf-8")
    if not data.endswith(b"\n"):
        data += b"\n"
    ser.write(data)
    ser.flush()


# ── 使用示例 ──
# ser = serial.Serial("COM5", 2000000, timeout=0.5)
# send_cmd(ser, "~4")        # 切换采样率到 1000 Hz
# send_cmd(ser, "gain 24")   # 设置增益 ×24
```

### 12.4 完整读取示例（含丢帧检测 & 实时绘图）

```python
def example_read_and_plot():
    """
    读取 10 秒数据，打印统计信息，并用 matplotlib 绘制 CH1 波形。
    需要: pip install pyserial matplotlib numpy
    """
    import numpy as np
    import matplotlib.pyplot as plt

    PORT      = "COM5"       # ← 修改为实际串口号
    BAUDRATE  = 2000000
    DURATION  = 10.0         # 采集 10 秒

    records   = []           # 存储所有帧的 (ch1_µV, seq, cnt)
    frames_ok = [0]
    crc_err   = [0]
    drops     = [0]
    last_seq  = [-1]

    def on_frame(fr):
        frames_ok[0] += 1

        # 丢帧检测
        if last_seq[0] != -1:
            d = (fr["seq"] - last_seq[0] - 1) % 256
            if d > 0:
                drops[0] += d
        last_seq[0] = fr["seq"]

        # 记录 CH1 的微伏值
        ch1_uv = raw_to_microvolts(fr["channels"][0])
        records.append((ch1_uv, fr["seq"], fr["cnt"]))
        return False  # 不停止

    stats = read_eeg_stream(PORT, BAUDRATE, DURATION, callback=on_frame)

    print(f"\n{'='*50}")
    print(f"总帧数:   {stats['frames_ok']}")
    print(f"CRC错误:  {stats['crc_err']}")
    print(f"丢帧数:   {drops[0]}")
    print(f"运行时长: {stats['elapsed_sec']:.1f} 秒")
    print(f"实际帧率: {stats['fps']:.1f} fps")
    print(f"{'='*50}")

    if records:
        data = np.array([r[0] for r in records])
        t    = np.arange(len(data)) / stats['fps'] if stats['fps'] > 0 \
                else np.arange(len(data))

        plt.figure(figsize=(12, 4))
        plt.plot(t, data, linewidth=0.5, color="#1565c0")
        plt.xlabel("时间 (s)")
        plt.ylabel("幅值 (µV)")
        plt.title(f"CH1 (Fp1) — {PORT} @ {BAUDRATE} bps")
        plt.tight_layout()
        plt.show()


if __name__ == "__main__":
    example_read_and_plot()
```

### 12.5 跨平台串口枚举

```python
import serial.tools.list_ports

def list_serial_ports():
    """列出所有可用串口"""
    ports = serial.tools.list_ports.comports()
    for p in ports:
        print(f"  {p.device}  —  {p.description}  [{p.hwid}]")
    return [p.device for p in ports]

# ── 使用 ──
# ports = list_serial_ports()
# print(f"可用串口: {ports}")
```

### 12.6 Python 与 C++ 对比速查

| 操作               | C++ (Qt)                                    | Python (pyserial)                        |
| ------------------ | ------------------------------------------- | ---------------------------------------- |
| 打开串口           | `QSerialPort::open(ReadWrite)`              | `serial.Serial(port, baudrate)`          |
| 读取               | `ser->readAll()`                            | `ser.read(size)`                         |
| 写入               | `ser->write(data)`                          | `ser.write(data)`                        |
| 校验计算           | `checksum16(data, 102)`                     | `sum(data[:102]) & 0xFFFF`               |
| 24bit 符号扩展     | `if (raw & 0x800000) raw -= 0x1000000`      | `if raw & 0x800000: raw -= 0x1000000`    |
| ADC → µV           | `raw * RAW_TO_UV`                           | `raw * RAW_TO_UV`                        |
| 发送命令           | `m_comm->sendCmd("~4")`                     | `ser.write(b"~4\\n")`                    |

---

> **版本**：EEGPro v1.0  
> **Qt 版本**：Qt 5/6（兼容）  
> **平台**：Windows / Linux
