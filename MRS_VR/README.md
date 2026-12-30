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
首次启用需重启头部图传并刷新头显页面；同一双目标定下切换头眼方案只需退出旧沉浸会话、选择方案并刷新页面。
采集、导出和比较步骤见 [VR 标定文件交付](../docs/vr_calibration_outputs.md)。

虚拟环境、node_modules、构建缓存、机器配置、证书、私钥、数据集、
运行日志和临时备份副本不属于代码备份。本次整合保留原有运行逻辑；
源码与当前部署网页的重新构建一致性需另外验证。

## 多头眼标定方案的沉浸式虚实模型微调（静态实验）

在仓库根目录选用 `bash scripts/select-vr-calibration.sh N11`（如有多个 N11
文件，请传入具体 YAML 路径），重启头部图传及 WebXR 后端。重新构建 WebXR，
在原 HTTPS 4443 页面进入沉浸模式，使用底部 **ALIGN** 按钮。必须有已选方案对应的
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
  Reset 恢复 150 mm 基准及原始末端。Compare N11（或当前方案） 显示未补偿的 150 mm 基准，
  保存前先 Show edited。Undo 回退最近一步。保存文件使用新的 schema=3，
  之前的 ALIGN 快照、补偿和撤回记录不再加载，也不自动改写旧文件。
  新版 Save 后的自由微调不会在重启时被重置。F0/F1/F2 共用编辑器。
- A/B/C/D/E 共用一套编辑结果与撤回记录，Compare N11（或当前方案） 仅切换预览，
  同时暂时旁路基座及末端显示补偿并显示选定基准。
  打开 ALIGN 时载入当前标定的上次保存补偿。N11 继续使用原有
  `.runtime/head-calibration/model-alignment/applied.json`，其他方案使用
  `.runtime/head-calibration/model-alignment/profiles/<完整 YAML 的 SHA256>/applied.json`。
  Save 原子更新本体对应文件并立即应用，退出、重连及重启后继续使用。
  改变方案不会把 N11 补偿带入其他方案，也不会覆盖其文件；新方案初次使用从 150 mm 未补偿基准开始。Undo 回退最近一次编辑；回退后的结果需再次 Save。
  Reset 150 mm 后点击 Save 可将无补偿的基准显示设为当前结果。仅加载本版本
  重新保存的快照。应用前提为匹配的完整标定身份、视频映射、眼变换与模型几何。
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

## F2：与 RViz 共用运行时 URDF 和 TF（支持多套头眼标定）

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

保留现有 R17、ABCDE 编辑、TF/WSS 传输、相机和控制链路。更新代码后
重新构建 WebXR，重启正常 HTTPS 4443 后端，退出旧沉浸会话并刷新页面：

- 已选用以 head_yaw_link 为参考的有效标定 YAML 时，普通入口
  `https://<本体地址>:4443/` 即 F2；也可显式使用 `?arm_pose=F2`。
  N11～N15 及其他符合相同格式的已导出方案均适用，不需要重新标定双目或导出模型。
- `?arm_pose=F1` 使用已有离线 L7R GLB 和同一 TF 路线。
- `?arm_pose=F0` 保留原浏览器 FK 对照；off 时保留默认非标定显示。
- F2 缓存不存在或资源不可用时明确降级至 F1（浏览器日志与状态 API），
  不是 F2 验收成功；三个显示入口均以 150 mm 为未编辑基准。
  旧名义布局已移除，旧 schema 快照不再加载，文件保留至首次新 Save。

F1/F2 在本体端以同一 JointState 源时间戳查询 head_base_link 至 head_yaw_link
及左右 link0、每个 link0 至 link1～7、hand 和两个手指的 TF。服务端一次计算
ALIGN/E 补偿及左右眼相对 head_base_link 的变换；头显只更新已加载的显示节点，
依照最新眼位渲染，面板与腕部窗保持原路线。不传双眼渲染视频，不在逐帧路径导出 GLB。
150 mm 为两个 link0 原点的显示基准，而非第一关节中心间距；原有 A/B/C/D 自由微调
仍可改变实际显示距离。Compare N11（或当前方案）、Reset/Restore 回到 150 mm，Save 保存实际编辑结果，
不是每次重进都强制清零。ROS 全部运动学、控制、TCP 与 URDF 保持原样。

检查 `/api/vr-f2-model` 的 ready=true、source=robot_description、
base_spacing_mm=150 及 model_id；进入所选方案沉浸模式后检查
`/api/vr-arm-pose-status`：source=F2、model_id 与前一接口一致、clients>0、
tf_ready=true、display_status=ready (static comparison)，
calibration_profile 为实际加载的方案、calibration_identity 为该完整 YAML 的 SHA256 身份。
未编辑时 display_base_mm=150、selected_base_mm=150；ros_base_mm 为实际测量 TF 距离。
ALIGN 初始 Actual=150.00、Base=150，编辑、Compare、Save、Exit、重新连接
都以同一套服务端状态绘制。若 TF 缺失或过期，则隐藏配准双臂，不静默退回 F0。
仍为静态比较实验，不声明图像曝光与 ROS 已同步，不用于安全避障。

### 固定 F2 比较头眼解算方法

使用本体既有 YAML（不随代码提交），先退出旧沉浸会话并释放控制。
从仓库根目录查看可用配置：

```bash
bash scripts/select-vr-calibration.sh --list
bash scripts/select-vr-calibration.sh N11
```

N11 Tsai、N12 Park、N13 Stereo joint LS、N14 Axis correction joint LS、
N15 Axis correction Huber 使用支撑件修复后同一 81/20 采集会话及双目映射；
N14/N15 的头轴修正随各自 YAML 在本体 TF 的头眼变换中计算。
依次选择 N12、N13、N14、N15，并每次刷新同一 `?arm_pose=F2` 入口。
如某个 ID 有多份 YAML，选择明确路径。只有更换双目映射或 videoReady=false
时才需要重启头部图传；更换头眼参数不需要重新导出 GLB 或构建前端。
切换期间不要继续遥操作，也不要在旧页面保存 ALIGN。保持本体和头部静止，
首先用 ALIGN 的 Compare 当前方案查看未补偿基准；再单独调节并 Save。
返回 N11 时恢复相同 N11 YAML 对应的原有保存结果。

### V4.4 静态头眼方案对照

沿用上面的 F2 准备、构建及检查流程。机器专属 YAML 和映射留在本体，
通过 `bash scripts/select-vr-calibration.sh /path/to/profile.yaml` 选择。
先退出沉浸模式并释放控制。切换映射时重启头部图传，每次切换都刷新
`?arm_pose=F2`。对照时确认 `display_source=nominal`，不要混入 ALIGN 编辑。

可选的 `registration.v44Extra` 供 F1/F2 显示使用。M8/M18 的 kind 8 使用
名义 pitch、yaw 两个关节原点（origins，共 6 个数，单位 m）及 8 个轴向与轴心修正参数。
M9/M19 的 kind 9 在原有轴修正后叠加 4 组局部旋转向量和位移（共 24 个参数，
按 sin(yaw)、1−cos(yaw)、sin(pitch)、1−cos(pitch) 排列，每组先 rad 后 m）。
仅适用于 Rx(pitch) Rz(yaw) 头部链。带此字段的配置不能用于 F0 或旧版服务端。
不带该字段的方案继续使用原变换。此修正仅影响显示，不写入 TF 或机器人控制。
