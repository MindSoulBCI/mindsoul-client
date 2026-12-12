# MindSoul 2.0 交付验证

- 47 项 Node 原生回归测试通过（包含正式计量接线、已有采集/事件、登录生命周期）。
- 应用版本及 npm/Cargo 第三方依赖锁完整性检查通过。
- 本地模拟32通道模型接口，验证有/无 AFz 两种情况下的输入形状、Fz 占位、实际唯一通道计量及原始窗长度。未请求真实模型服务器。
- Python 源码语法编译检查通过。
- 未完成 Windows 原生构建/设备、线上账号钱包实测及完整 pytest/Vitest：本环境缺 Windows/MSVC/Rust、完整 Python 和 npm 依赖。需在部署机器按 DEPLOYMENT.md 验收。
