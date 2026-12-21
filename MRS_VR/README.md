# MRS_VR 网页 VR

此目录同时保存 WebXR 开发源码、Python 后端和已部署的静态网页。

- `server/`：HTTPS/WSS、输入转换、ROS 关节反馈与桌面采集接口。
- `video/`：OAR3 H.264 重组与浏览器视频转发。
- `webxr/src/`：TypeScript/TSX 页面、VR 场景、视频客户端和交互逻辑。
- `webxr/ui/`：UIKitML 界面源码和静态界面 JSON。
- `webxr/public/`：字体、模型、音频等网页资源。
- `webxr/scripts/`：资源优化、界面编译及资源生成脚本。
- `webxr/package.json`、`package-lock.json`：前端依赖、锁文件和构建命令。
- `webxr/out/`：保留的已部署网页快照。后续构建产物默认忽略。
- `.runtime/start-webxr.sh`：启动后端，供 GUI 或用户服务调用。
- `pyproject.toml`：Python 包配置和测试依赖。
- `requirements.txt`：已部署后端的直接 Python 依赖版本。

## 前端构建

需要 Node.js >= 20.19.0 和 npm。从本目录进入前端工程：

```bash
cd webxr
npm ci
npm run build
```

构建先执行 `scripts/optimize-assets.mjs`，优化模型，
将 `ui/` 中的 UIKitML 编译到 `public/ui/` 并复制静态界面 JSON，
随后由 Next.js 静态导出到 `out/`。开发模式使用 `npm run dev`。
`public/ui/` 是生成目录；手工维护的界面 JSON 应放在 `ui/`。

## 本体部署

启动器加载相邻 `openflex_ws/install/setup.bash` 和 ROS 2 环境，
使用本目录的 `.venv/` 启动后端，后端提供 `webxr/out/` 中的网页。
TLS 证书和私钥需单独准备为 `.runtime/robot-cert.pem` 与
`.runtime/robot-key.pem`，不纳入 Git。
ROS_DOMAIN_ID 应与本体、桌面 GUI 一致，由部署环境设置。

## 标定参数比较

正常 WebXR 可加载本机导出的标定 YAML；在仓库根目录使用
`bash scripts/select-vr-calibration.sh A` 选择方案。
首次启用需重启头部图传并刷新头显页面；同一双目标定下切换 A～E 只需刷新页面。
采集、导出和比较步骤见 [VR 标定文件交付](../docs/vr_calibration_outputs.md)。

虚拟环境、node_modules、构建缓存、机器配置、证书、私钥、数据集、
运行日志和临时备份副本不属于代码备份。本次整合保留原有运行逻辑；
源码与当前部署网页的重新构建一致性需另外验证。

## N11 沉浸式虚实模型微调（静态实验）

在仓库根目录选用 `bash scripts/select-vr-calibration.sh N11`（如有多个 N11
文件，请传入具体 YAML 路径），重启头部图传及 WebXR 后端。重新构建 WebXR，
在原 HTTPS 4443 页面进入沉浸模式，使用底部 **ALIGN** 按钮。必须有对应 N11
视频映射及注册模型，且实际关节反馈和视频有效才能逐步调节。

- 本体 WSS `/ws` 接收 `model_alignment` 指令并返回两条 link0 的绝对
  4×4 显示位姿；采用 head_base_link 坐标：+X 右、+Y 前、+Z 上，
  旋转遵循右手法则。每次点击 1 mm 或 1°，不修改相机、URDF、FK、IK、控制目标。
- A Global：两臂共同平移，绕当前双基座中点及上述固定坐标轴旋转。
- B Mirror：X 对称外展/内收，每臂 1 mm（正号使双臂间距增加 2 mm）；
  Rot Y 右正左负；Outward Rot Z 右负左正。旋转分别绕各自当前基座原点。
- C Left / D Right：对应单臂在固定坐标轴方向平移和绕本臂当前基座原点转动。
  以上模式叠加至同一对刚体矩阵，非独立的多层补偿。
- 默认锁定 62 mm。A 的刚体操作及 B/C/D 的原地旋转可用；
  会改变间距的平移需主动解锁。Restore 62 mm 保留当前中点、连线方向和两臂朝向，
  仅恢复距离并锁定；Restore layout 恢复 N11 两基座相对位姿，以当前中点和左臂
  旋转补偿作为共同参考；Reset N11 恢复全部原始显示。Undo 撤销最近一次编辑。
- Compare N11 临时显示原始 N11，Show edited 恢复编辑效果。
  N17/N18/N19 是三个可覆盖的本机快照槽；Save 和 Load 在本体
  `.runtime/head-calibration/model-alignment/` 中保存/加载 JSON，
  与 N11 标定内容及原始模型几何绑定。每次成功 Save 同时写入默认显示快照
  `applied.json`，退出 ALIGN 后及重新连接时继续应用。Load 只加载编辑预览，
  Clear default 取消默认显示补偿并保留各槽。合适的 N11 视频映射与模型几何
  是应用快照的前提。
- 实验限制：每臂基座距 N11 最多 50 mm、转角最多 20°；
  非安全认证的显示编辑器。操作前停止本体其他运动来源，确保静止与安全间隙。
  编辑时客户端暂停遥操作，WSS 服务端释放并阻断该连接的遥操作数据；
  Exit + Resume 在本体确认退出后留在沉浸模式，按原有流程让双手柄按键松开、
  摇杆回中后恢复控制。底栏 CLOSE、头显退出和调节中的断线保持暂停。
  N11 对比使用当前反馈，可观察遥操作中的显示效果；动态时间同步仍需另行验收。
