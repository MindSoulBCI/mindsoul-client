# Mindsoul1.0 — 源码包

Windows 10/11 64 位脑电采集与分析客户端。包含三设备适配、实时监测、录制、MI（运动想象）和 SSVEP（稳态视觉诱发电位）工作流程。

## 开始使用

1. 完整解压。安装 Python 3.10 64 位、Node.js 18 及以上、Rust/MSVC（编译环境）和 WebView2（网页运行组件）。厂家扩展要求 Windows x64 与 CPython 3.10。
2. 首次运行 `02-setup.cmd`。
3. 运行 `03-start-hardware.cmd`；离线回放使用 `08-start-replay.cmd`。
4. 运行 `05-build-portable.cmd`，生成 `Mindsoul1.0-Windows-Portable.zip`。如已存在 portable-output 文件夹，请先移走旧的构建产物。

源码版本号统一为 1.0.0。完整操作见 USER-GUIDE.md；交接及验证范围见 RELEASE-NOTES.md、VALIDATION.md。设备协议材料位于 docs/device-integration/vendor。

本包保留运行代码、测试、构建脚本及厂家扩展。公开发布前由团队确认代码和厂家文件的分发许可，见 THIRD-PARTY-NOTICES.md。
