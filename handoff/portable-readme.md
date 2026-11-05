# Mindsoul1.0 — Windows 便携版

1. 将整个压缩包解压到可写目录。
2. 双击 `START-HARDWARE.cmd`，使用真实设备；离线回放使用 `START-REPLAY.cmd`。
3. 请保留 mindsoul.exe 与 resources 文件夹的相对位置；不需要安装 Python、Node.js 或 Rust。

需要 Windows 10/11 64 位和 WebView2（网页运行组件）。慧仁 USB（通用串行总线）设备需要串口驱动；博睿康 Pony 需要厂家软件开启 DataService（数据转发服务）。网站及云端功能需网络、账户和接口权限。

慧仁连接诊断：关闭客户端及占用串口的软件后，运行 `18-diagnose-huiren-usb.cmd`。

操作见 USER-GUIDE.md；发布说明及验证范围见 RELEASE-NOTES.md、VALIDATION.md。
