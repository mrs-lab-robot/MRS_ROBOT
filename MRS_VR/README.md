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
  A/B/C/D 叠加至同一对基座刚体矩阵。
- E Tool：选择 Left tool / Right tool。J7 每步 1°，沿本臂 URDF 关节轴
  修正显示角度，连杆 7 及下游随动。Local XYZ 每步 1 mm、Rot XYZ 每步
  1°，沿随手腕运动的 Link7 局部坐标轴调节夹爪固定安装位姿，旋转中心为
  当前 hand 原点。+Y 为开合轴，+Z 为伸出轴；不改变控制 TCP、IK、反馈、
  夹爪尺寸或腕部相机窗定位。Reset this tool 仅清除当前选中一侧 E 的补偿。
- Base spacing 仅保留 150 mm，点击恢复实际显示间距，保留当前中点、连线
  方向、两臂朝向与 E 补偿。A/B/C/D/E 编辑仍不限幅，Actual 显示实际间距，
  Base 为 150 mm。Restore 恢复 150 mm，Restore layout 恢复相对布局；
  Reset 恢复 150 mm 基准及原始末端。Compare N11 显示未补偿的 150 mm 基准，
  保存前先 Show edited。Undo 回退最近一步。保存文件使用新的 schema=2，
  之前的 ALIGN 快照、补偿和撤回记录不再加载，也不自动改写旧文件。
  新版 Save 后的自由微调不会在重启时被重置。F0/F1 共用编辑器。
- A/B/C/D/E 共用一套编辑结果与撤回记录，Compare N11 仅切换预览，
  同时暂时旁路基座及末端显示补偿并显示选定基准。
  打开 ALIGN 时载入上次保存的显示补偿。Save 原子更新本体
  `.runtime/head-calibration/model-alignment/applied.json` 并立即应用，退出、
  重连及重启后继续使用。Undo 回退最近一次编辑；回退后的结果需再次 Save。
  Reset 150 mm 后点击 Save 可将无补偿的基准显示设为当前结果。仅加载本版本
  重新保存的快照。应用前提为匹配的 N11 视频映射、眼变换与模型几何。
- 沉浸画面裁掉精确标定重映射中不存在有效源像素的区域（加载
  `/api/head-immersive-validity.png`，由系统 ROS Python + OpenCV
  从已选标定 map 生成）。不改变有效像素方向、视场、相机外参或画面比例，
  不按颜色删除真实暗色物体。无效区域露出背景；若遮罩不可用则保留源像素。
- 非安全认证的显示编辑器。操作前停止本体其他运动来源，确保静止与安全间隙。
  编辑时客户端暂停遥操作，WSS 服务端释放并阻断该连接的遥操作数据；
  Exit + Resume 在本体确认退出后留在沉浸模式，按原有流程让双手柄按键松开、
  摇杆回中后恢复控制。底栏 CLOSE、头显退出和调节中的断线保持暂停。
  N11 对比使用当前反馈，可观察遥操作中的显示效果；动态时间同步仍需另行验收。

## F1：与 RViz 共用 TF 的 N11 静态显示实验

保持现有 L7R GLB、R17、N11、F1 TF/WSS 协议及 GLB 名义身份（62 mm）。
F1 在服务端仅对显示基座重设 150 mm；旧 ALIGN 快照不再生效，从无补偿的
150 mm 开始重新编辑。更新代码后重新构建 WebXR（不重新导出模型，不重编 ROS 工作空间），
重启原 HTTPS 4443 后端。关闭之前的沉浸会话，同一头显依次打开：

- F0：`https://<本体地址>:4443/`（原有浏览器 FK 路线，默认）。
- F1：`https://<本体地址>:4443/?arm_pose=F1`（只读 TF 路线）。

F1 连接才启动独立 ROS Python TF 订阅；须已有正常运行的
robot_state_publisher、/tf、/tf_static、实测 /joint_states、N11 视频和
L7R 模型。以同一 JointState 源时间戳查询 head_base_link 到 head_yaw_link
及左右 link0 的位姿、每个 link0 到 link1～7、hand 和两个手指的位姿。
本体后端用原显示基座布局（或已编辑的 ALIGN 绝对基座矩阵）重基座，
一次计算双臂及 E 补偿，再计算左右相机相对 head_base_link 的变换。
头显仅更新两眼显示模型节点并应用最新头显视点；其他面板/腕部窗口仍走原路线。
不修改 ROS URDF、控制 IK、TCP、实际反馈、相机参数、遥操作安全逻辑或已保存文件。

当 F1 数据缺失、过期或 N11 不匹配时，隐藏配准双臂，不静默显示 F0。
检查 `https://<本体地址>:4443/api/vr-arm-pose-status`：F1 页面打开时
`clients` 应大于 0，`tf_ready` 为 true，`display_status` 为
`ready (static comparison)`；`ros_base_mm` 为运行时 ROS 基座间距，
`display_base_mm` 为当前显示布局（自由微调后不必等于 150 mm），
`selected_base_mm` 固定为 150 mm。
新版 API 的 `spacing_protocol` 为 2，`display_source` 为 nominal、editing、
compare 或 saved，`alignment_revision` 与 WSS ALIGN ACK 对应。F1 面板 Actual
从已接收的 F1 帧基座矩阵计算，并在该帧与当前 ALIGN ACK 一致后允许 Save；
退出后应显示 saved，刷新或重启后仍为最后保存的值（不需要 Compare）。
这里的间距是两条 link0 坐标原点距离，非 link1/第一关节中心距离。
ROS 集成模型的升降滑台左右基座固定 joint origin 为 X±75 mm、
Y=145.55 mm、Z=25 mm；头固定基座为 (0,140,100) mm。
独立 IK URDF 使用本体原点至 link0 的 Y±31 mm、Z=735 mm；
F1 显示保留双基座中点和安装方向，150 mm 参考间距不改变 J1～J7
及工具运动学、ROS TF 或控制。
F1 与 F0 均使用当前反馈作静态 N11 对比，不声明图像曝光与 ROS 已同步，
不得将可视化配准用于安全避障；动态跟随误差需另行测量。
