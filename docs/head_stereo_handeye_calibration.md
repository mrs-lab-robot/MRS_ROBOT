# OpenFlex 20 mm 双目内外参 + 头部手眼标定

基准 8dc59ff。原有鱼眼采集/求解/验证/离线映射程序保留，10 mm 默认配置不变；本机已打印的 10×9 方格、9×8 内角点、实测 20 mm 方格必须显式选择新模板。不要使用旧 10 mm 数据与新板混合。所有真实数据、参数、映射在仓库根目录 .runtime/head-calibration 下，不提交 Git。运行时曝光、图传、遥操作和前端配置不改。

## 1. 双目内外参

```bash
cd ~/openflex_all
source /opt/ros/humble/setup.bash
source openflex_ws/install/setup.bash
export ROS_DOMAIN_ID=2
CFG=openflex_ws/src/openflex_head/openarmx_head_visio_h264/config/checkerboard_10x9_20mm.example.yaml
./scripts/head-calibration.sh --config "$CFG" check
./scripts/head-calibration.sh --config "$CFG" probe --session openflex-20mm-01
# ONLY after physically verifying eye order; change right-left if necessary.
./scripts/head-calibration.sh --config "$CFG" capture --session openflex-20mm-01 --source-order right-left --split train --count 80
./scripts/head-calibration.sh --config "$CFG" capture --session openflex-20mm-01 --source-order right-left --split validation --count 20
./scripts/head-calibration.sh --config "$CFG" solve --session openflex-20mm-01
./scripts/head-calibration.sh --config "$CFG" validate --session openflex-20mm-01
./scripts/head-calibration.sh --config "$CFG" export-maps --session openflex-20mm-01
```

详见 docs/head_fisheye_calibration.md。机器人头部固定，移动板；原始 SBS 3840×1080，实际眼序必须物理验证。检查训练、验证角点顺序、覆盖和基线。数值验证通过且 SHA256 与当前 calibration.json 对应后才允许导出离线映射或进入手眼标定；旧报告需重新 validate。输出 maps/manifest.json 含当前标定文件哈希和本次导出的映射文件哈希（只列本次 view）。这些映射尚未接入实时图传。

## 2. 手眼：固定板，运动头部

使用实际 URDF 数值 joint origin/axis：head_base_link -> openarmx_head_pitch_joint -> head_pitch_link -> openarmx_head_yaw_joint -> head_yaw_link。相机应刚性固定于 head_yaw_link，须现场核验。头部安装基座是本批次的固定参考（等效固定本体），不需要预先测板的本体坐标。底盘、升降、板始终固定；禁止在采集时移动它们。给棋盘边缘做不遮挡角点的物理方向标记，保持角点 0 与末角点在左右眼及各姿态对应同一物理点；检查 latest-corners.jpg。固定板不能在训练和验证之间移动。头部用已有安全控制手动调整，程序只订阅图像和实际 JointState，不发送任何控制命令，不启用新控制器。确认 /joint_states 是实测反馈而非仿真/目标。如果实际话题不同传 --joint-topic。如果模型不同传实际展开的 URDF --urdf；默认读仓库集成 xacro 中两个具有数值 origin/axis 的 head joints，保存来源哈希。

```bash
ros2 topic info /joint_states -v
ros2 topic echo /joint_states --once --full-length
./scripts/head-handeye-calibration.sh capture --stereo-session openflex-20mm-01 --session head-01 --split train --count 30 --confirm-fixed-board
./scripts/head-handeye-calibration.sh capture --stereo-session openflex-20mm-01 --session head-01 --split validation --count 10 --confirm-fixed-board
./scripts/head-handeye-calibration.sh solve --stereo-session openflex-20mm-01 --session head-01
./scripts/head-handeye-calibration.sh validate --stereo-session openflex-20mm-01 --session head-01
./scripts/head-handeye-calibration.sh export --stereo-session openflex-20mm-01 --session head-01
```

每次停稳后 Enter。q 退出，可追加。建议 yaw ±30°、pitch ±20° 内按真实安全限位与可视范围选择非平行转动，至少20个有效训练姿态、10个独立验证姿态，验证与训练姿态至少相差2°。不能只转一轴；求解检查旋转激励。每帧要求两个关节均有前后时间戳包围、最近样本距图像 ≤100ms，且前后至少150ms静止窗口、关节变化≤0.0035rad；不外推，缺反馈或不静止跳过。时间戳仍是 ROS 发布时刻，不证明硬件曝光同步。实际反馈频率不足时先检查反馈，不放宽阈值掩盖问题。

原始左右图、时间戳、实际关节值、插值证据、FK 和 PnP 残差写入独立 handeye/session 目录。求解时重检图片和 FK；左眼鱼眼去畸变后 PnP，右眼用已知双目外参复核，PnP/跨眼 RMS >2px 拒绝。Tsai/Park/Horaud 候选按训练集固定板一致性和左右眼重投影误差选择，不用验证集选算法。训练固定板位姿与手眼矩阵保存到 handeye.json。验证不重新拟合板，独立计算板位姿一致性及左右眼重投影：RMS位置≤3mm、RMS旋转≤0.5°、双眼较大逐图RMS的95分位≤2px。阈值是建议的初始工程门槛，不是已实测精度。若失败先检查角点方向、板/底盘/升降固定、URDF、关节零位和数据分布；不要盲目删除高误差数据。

export 生成 registration-draft.json，包含 head_from_left_cv、head_from_right_cv，及逐眼 OpenGL 矫正坐标行优先矩阵。右眼由左眼和双目 R/T 推导。H_T_rectGL = H_T_C * inverse(R_rect) * diag(1,-1,-1,1)。必须经过独立验证且哈希匹配；草稿 enabled=false、requiredJoints=[]、timestampClock=unverified，绝不自动改生产 JSON。后续需将同一标定映射接入真机视频，核验眼序、安装位置、真实关节链和时钟，再启用实测配准。手眼只校准头部安装外参，不校准机械臂关节零位/臂基座/夹爪几何或动态时延。

## 3. 交付 YAML 标定配置

```bash
bash scripts/export-vr-calibration.sh \
  --stereo-session openflex-20mm-01 \
  --handeye-session head-01
```

生成 `.runtime/head-calibration/exports/openflex-20mm-01/head-01.yaml` 和映射文件。
导出不修改生产配置，不启动 WebXR，也不新增端口；候选默认禁用并保留验证状态。
已有 A～E 候选的批量导出及在 `main` 使用的交接方式见
[VR 标定文件交付](vr_calibration_outputs.md)。
