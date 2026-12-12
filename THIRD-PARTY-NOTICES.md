# 第三方组件说明

本包使用 Tauri、React、Vue、Python、NumPy、SciPy、MNE、scikit-learn、PyEDFlib、Matplotlib、PySerial 等组件，适用各组件自身许可证。保留随附的第三方许可、版权及包元数据。

SSVEP（稳态视觉诱发电位）第三方实现及来源位于 bci-py/bci_py/project1_ssvep/third_party；便携包对应资源位于 resources/sidecars/bci-py/_internal。应同时保留其中的 LICENSE、README 和来源信息。

厂家 .pyd（二进制扩展）及协议说明、驱动不因随包交付而自动获得开源或再分发许可。本次为团队内部交接，未替团队授予整个项目新的开源许可证；对外发布前确认这些文件的授权范围。

## MI V26

用户提供的 v26 权重及推理代码按原提供方权属约定使用；本次集成不为模型新增开源授权。Motor-32 来源及 EEGMMIDB 署名见 docs/v26/source_data_provenance.json 和原交接说明。tests/fixtures/v26_original_reference.npz 含 S029R04 的 4 个预处理脑电片段及原代码参考输出，仅作集成回归，数据来源 PhysioNet EEGMMIDB v1.0.0，Schalk et al. 2004；数据集 ODC Attribution License v1.0，https://physionet.org/content/eegmmidb/1.0.0/ 。

## 摄像头眼部定位

MediaPipe Tasks Vision 0.10.22-rc.20250304，Apache 2.0；许可证随 public/bci-web/vendor/vision/LICENSE 分发。Face Landmarker 模型与 WASM 本地随包提供。来源：
https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.22-rc.20250304/
https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task
https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker/web_js
屏幕注视坐标由本客户端会话内岭回归校准估计；MediaPipe 的脸部/虹膜定位本身不等同于屏幕注视识别。
