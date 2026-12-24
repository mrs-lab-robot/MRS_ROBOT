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
  保存前先 Show edited。Undo 回退最近一步。保存文件使用新的 schema=3，
  之前的 ALIGN 快照、补偿和撤回记录不再加载，也不自动改写旧文件。
  新版 Save 后的自由微调不会在重启时被重置。F0/F1/F2 共用编辑器。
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
- Transfer L to R：保留当前左臂及左右 E 补偿，用左臂的基座刚体变换
  T_L @ inverse(T_L0) @ T_R0 更新右臂，恢复名义双臂相对安装关系。
  不自动保存；Undo 回退，Save 才持久化。并非 B Mirror。
- 非安全认证的显示编辑器，只作配准实验。打开 ALIGN 默认暂停；F1/F2 的
  Enable arms 允许在面板打开时观察受控的双臂运动。松开所有按键、摇杆回中，
  再按住对应握把控制臂，握把按住时 Trigger 控制该夹爪；松开双握把后
  Trigger 可操作面板。握把按住时不执行调参按钮。每次编辑和切换均释放运动，
  ACK 后重新通过回中检查。服务端仅允许握把控制的双臂和对应 Trigger，
  不转发头、底盘、摇杆或面键命令；跟踪、TF、视频或连接失效时释放。
  Pause arms 停止面板内控制。
  Exit + Resume 在本体确认退出后留在沉浸模式，按原有流程让双手柄按键松开、
  摇杆回中后恢复完整控制。底栏 CLOSE、头显退出和调节中的断线保持暂停。
  不改变原有控制速度、FK、IK 或关节限位。动态图像曝光与 TF 时间同步
  仍需另行验收，模型不用于安全避障。

## F2：与 RViz 共用运行时 URDF 和 TF（默认 N11）

在本体已经启动 robot_state_publisher、/tf、/tf_static、/joint_states 后，
从仓库根目录执行：

```bash
bash scripts/prepare-vr-f2-models.sh
cd MRS_VR/webxr
npm run build
```

F2 用系统 ROS Python 从正在运行的 robot_state_publisher 读取实际
`robot_description`，从当前 AMENT_PREFIX_PATH 解析视觉网格。导出器仅对
显示副本应用现有 L7R 手指几何（使用 `MRS_VR/.runtime/l7r-fingers/`），
不改 TCP 或任何关节定义。使用原模型三角形预算，按 URDF、网格、导出器和预算
的哈希缓存两个 GLB；仅在模型变化时重新导出。缓存位于
`MRS_VR/.runtime/f2-models/`，不进入 Git。改变运行时 URDF/网格后再执行一次准备命令，
无需因此重新构建前端。若 ROS 节点有命名空间，传 `--node /实际节点名`；
如已有独立的模型导出 Python 环境，设置 `MRS_VR_MODEL_PYTHON`。
不能读取运行时模型或 L7R 文件时明确报错，不发布新缓存。

保持 N11、R17、ABCDE 编辑、TF/WSS 帧协议、相机和控制链路不变。更新代码后
重新构建 WebXR，重启正常 HTTPS 4443 后端，退出旧沉浸会话并刷新页面：

- N11 普通入口 `https://<本体地址>:4443/` 即 F2；也可显式使用 `?arm_pose=F2`。
- `?arm_pose=F1` 使用已有离线 L7R GLB 和同一 TF 路线。
- `?arm_pose=F0` 保留原浏览器 FK 对照；其他标定配置仍使用原路线。
- F2 缓存不存在或资源不可用时明确降级至 F1（浏览器日志与状态 API），
  不是 F2 验收成功；三个显示入口均以 150 mm 为未编辑基准。
  旧名义布局已移除，旧 schema 快照不再加载，文件保留至首次新 Save。

F1/F2 在本体端以同一 JointState 源时间戳查询 head_base_link 至 head_yaw_link
及左右 link0、每个 link0 至 link1～7、hand 和两个手指的 TF。服务端一次计算
ALIGN/E 补偿及左右眼相对 head_base_link 的变换；头显只更新已加载的显示节点，
依照最新眼位渲染，面板与腕部窗保持原路线。不传双眼渲染视频，不在逐帧路径导出 GLB。
150 mm 为两个 link0 原点的显示基准，而非第一关节中心间距；原有 A/B/C/D 自由微调
仍可改变实际显示距离。Compare N11、Reset/Restore 回到 150 mm，Save 保存实际编辑结果，
不是每次重进都强制清零。ROS 全部运动学、控制、TCP 与 URDF 保持原样。

检查 `/api/vr-f2-model` 的 ready=true、source=robot_description、
base_spacing_mm=150 及 model_id；进入 N11 沉浸模式后检查
`/api/vr-arm-pose-status`：source=F2、model_id 与前一接口一致、clients>0、
tf_ready=true、display_status=ready (static comparison)。
未编辑时 display_base_mm=150、selected_base_mm=150；ros_base_mm 为实际测量 TF 距离。
ALIGN 初始 Actual=150.00、Base=150，编辑、Compare、Save、Exit、重新连接
都以同一套服务端状态绘制。若 TF 缺失或过期，则隐藏配准双臂，不静默退回 F0。
仍为 N11 静态比较实验，不声明图像曝光与 ROS 已同步，不用于安全避障。
