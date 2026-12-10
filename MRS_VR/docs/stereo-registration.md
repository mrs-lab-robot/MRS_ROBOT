# 双臂模型与双目视频 3D–2D 配准

当前开发分支：future/vr/model_alignment；本轮基准：3a80f89（已包含 743bb3c 第一阶段代码）。

## 统一配准链路

- 独立三维双臂持续显示，160°×120° 视频视域内外不裁剪模型、不切换几何算法。
- 操作者自由转头时，头部视频与模型共用方向参考系及 WebXR 逐眼观察；不将操作者头显旋转再次乘入模型的相机外参。
- 机器人头部实际运动时，通过 URDF 头部 pitch/yaw 链计算相机位姿，不以头部控制命令或头显角度代替机器人实际反馈。保留原头部跟随使能及机器人控制逻辑，不新增独立转头模式。
- 精确配准采用同一视频时刻的臂、头、升降关节状态；左右眼分别依据实际光学外参及 XR 眼位渲染。
- 保留平面模式、62 mm 基座布局、IK、TCP、机械臂及夹爪控制接口。本次不修改夹爪资源或机器人运动控制。

## 时间戳链路与有效性

1. ROS JointState.header.stamp 经 ros_feedback.py 转成整数微秒；feedback.py 在 robot_state 中保留每个关节自己的 joint_stamp_us。接收时间仅用于判断新鲜度，不作为采样时间。
2. OAR3 已携带源图像 ROS header.stamp；保留现有包协议。解码后的 VideoFrame.timestamp 与实际送入沉浸纹理的帧绑定，禁止使用最近收到但尚未显示的图像时间。
3. JointHistory 为每个关节保存有界历史（2 s，最多 180 个采样）。按目标视频时间对完整必要关节分别寻找前后采样并线性插值，允许精确时间命中，不外推、不用最新值冒充匹配结果。机器人关节使用原生弧度/米坐标。
4. 实测路径中每眼克隆只应用匹配结果；头部 FK 和双臂 FK 从同一采样时刻计算。无有效时间戳、缺少必要关节、间隔超限、反馈中断、视频无效或纹理冻结时，回退至名义模型。名义模型继续显示最新已收到的实际关节及头部姿态，但不代表精确配准。
5. 时间戳使用机器人 ROS 系统时钟；显式核实图像与关节消息同一时间基准后才能设置 timestampClock=ros_system。零戳、非系统时钟纪元的时间戳不参与匹配。此配置是人工确认，并不是自动测出的时钟偏差。当前相机驱动的 ROS header.stamp 未必是硬件曝光时刻，仍须现场测量采样时间误差。

## 实测配准配置（默认关闭）

只有在机器人端实际应用了对应实测双目重映射、确认逻辑左右眼顺序并核实采样时间基准后，才可启用实验性逐眼配准。

- head-display.json: source.calibrationId 为已核实的生产端标定标识。
- head-immersive.json: registration.videoCalibrationId 必须一致；headLink 为相机刚性安装所在的实际 URDF link；requiredJoints 需覆盖模型中所有非 mimic 运动关节，包括头部 yaw/pitch、双臂、夹爪、升降等。
- leftHeadFromRectifiedEyeGL、rightHeadFromRectifiedEyeGL：16 项行优先刚体变换，单位米，从矫正后的 GL 光学坐标（右、上、后）到头部 link。若 H_T_C 为实测 OpenCV 光学安装变换，R_rect 将原始光学坐标旋转至矫正光学坐标，则 H_T_rectGL = H_T_C * R_rect^-1 * diag(1,-1,-1,1)。
- timestampClock 默认 unverified；maxJointGapMs 暂设 100 ms（仅软件插值上限，不是实测验收阈值），可配置范围为大于 0 且不超过 250 ms。实测后根据关节更新频率与动态误差调整。
- 不填写估计外参，不用头显 IPD 替代相机基线。矩阵必须为合法 SE(3)，左右光心不同。实际验证后再将 registration.enabled 设为 true。

## 尚未完成及验证要求

近似鱼眼重映射尚未替换成实测标定映射，未提供实际相机内外参；配置标识不是视频包内的标定来源。尚未校验图像硬件采集时间、关节测量时间及跨设备时钟偏差，未新增缓冲等待未来关节样本（没有前后样本时回退）。需验收自由转头与机器人头部跟随使能/禁用及实际运动的视觉连续性、逐眼重投影误差、FOV 边界、动态时延及真实遮挡表现。暂不追求头显任意平移下的严格配准；RGB 图像无完整深度，配准不等于遮挡已解决。不得将未验收的几何一致性用于接触安全判断。

在 MRS_VR 运行 python -m pytest server/tests/test_feedback_timestamps.py；在 MRS_VR/webxr 运行 npm ci、npx vitest run src/xr/__tests__/stereo_registration.test.ts src/xr/__tests__/joint_history.test.ts、npm run build。部署前重新构建网页；本轮不更新 out 快照。真机分别验收静态左右眼重投影、自由转头、真实头部 yaw/pitch 转动、跨越 160°×120° 边界及动态时延。新增测试代码并不代表已经执行测试或通过真机验收。

## 1b34e78 后的沉浸模式专项修复

- L7R 夹爪更新采用独立的显示 URDF 和 GLB 导出/加载链路，平面模式仍使用原资产。见 [immersive-l7r-model.md](immersive-l7r-model.md)。实际 STEP 文件与生成网格不随 Git 自动部署。
- 自由转头不再以 Object3D 父节点的局部朝向作为配准方向：ImmersiveReference 保存进入沉浸模式时的世界朝向，之后仅根据配置更新头显平移；每帧以当前父节点逆矩阵转换视频球面，并把同一个世界矩阵传给机械臂。机器人实际头部关节运动仍由 URDF FK 处理。
- 工作区普通 recenter、跟随或显隐操作不再重新捕获沉浸方向；仅在进入沉浸模式或新的有效 XR 会话时捕获。跟踪无效/共享矩阵缺失时暂停显示沉浸模型，而非回退为头显锁定模型。
- 运行日志标识：`[MRS_VR] immersive-world-anchor-v2 captured`。在静止机器人、关闭头部跟随时左右及上下自由转头，检查双臂相对于视频的方向不变；随后开启实际头部跟随，核对真实头部反馈更新。进出沉浸模式、暂停/恢复跟踪和隐藏/显示工作区也需测试。
- 测试命令：在 webxr 目录运行 `npx vitest run src/xr/__tests__/immersive_reference.test.ts`；必须重新构建前端并验证真机所服务的 out 目录。该修复没有启用实测逐眼配准，也没有完成真机验收。
