# 双臂模型与双目视频 3D–2D 配准 — 第一阶段

原始代码基准：0cdba209，future_vr。

## 已实施的源码修改

沉浸双臂与视频球面共用方向参考系，自由转头时不再独立旋转双臂。零偏移、随头显平移的球面按逐眼方向投影，避免重复引入虚拟眼间距。双臂网格不受视频视域边界裁剪。保留平面模式、62 mm 基座布局、IK、TCP、机械臂及夹爪控制接口。

## 实测配准配置（默认关闭）

仅在机器人端实际应用了对应实测双目重映射、确认逻辑左右眼顺序后，才可启用实验性逐眼配准。

- head-display.json: source.calibrationId 为已核实的生产端标定标识。
- head-immersive.json: registration.videoCalibrationId 必须与上述标识相同；headLink 为实际相机刚性安装所在的 URDF link；requiredJoints 为全部必要的实际臂、头、升降关节名称。
- leftHeadFromRectifiedEyeGL、rightHeadFromRectifiedEyeGL 均为 16 项行优先刚体变换，单位米，从矫正后的 GL 光学坐标（右、上、后）变换到选定头部 link。若 H_T_C 为实测 OpenCV 光学安装变换，R_rect 将原始光学坐标旋转至矫正光学坐标，则 H_T_rectGL = H_T_C * R_rect^-1 * diag(1,-1,-1,1)。
- 不填写估计外参，不用头显 IPD 替代相机基线。矩阵必须为合法 SE(3)，左右光心不同。实际验证后再将 registration.enabled 设为 true。

逐眼模型使用实际 XR 眼位、共享视频方向和实测光学位姿逆变换。视频无效、反馈过期或当前反馈缺失必要关节时回退至名义模型。回退模型不代表精确配准。

## 尚未完成及验证要求

目前使用最新关节反馈，不是按图像采集时间插值。现有近似鱼眼重映射尚未替换成实测标定映射；配置标识仅是操作者的匹配声明，不是视频包内的标定来源。后续仍需实现/验证生产端标定接入、时间戳同步、逐眼关键点重投影误差及机器人头部转动模式的切换逻辑。不得将未验收的几何一致性用于接触安全判断。

在 MRS_VR/webxr 运行 npm ci、npx vitest run src/xr/__tests__/stereo_registration.test.ts、npm run build。部署前重新构建网页；本提交不更新 out 快照。真机分别验收静态左右眼重投影、自由转头、真实头部 yaw/pitch 转动、跨越 160°×120° 边界及动态时延。不宣称已经完成真机实验或通过构建。
