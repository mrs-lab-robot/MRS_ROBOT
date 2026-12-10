# openflex_gui

[English](./README.md) | 中文

---

![封面](./image/cover.png)


基于 PySide6 的 OpenFlex 全身 VR 控制系统管理界面。

## 概述

桌面控制面板，用于管理 CAN 总线接口、检查电机状态、启动/停止集成机器人 bringup 和 VR 遥操作启动文件。设计目的是让操作员无需输入终端命令即可启动整个机器人系统。

界面包含整机控制、电机管理、传感器和部署中心四个页面。部署中心的每张任务卡片都对应脚本中的一个入口；需要参数的任务会打开专用配置对话框，确认后再调用脚本，不再提供通用任务输入框。

部署参数按任务区分：VR 安装选择 Pico/Quest 并确认 USB 连接，相机配置填写四个相机序列号，雷达配置填写网络尾段，KCAN 配置选择是否卸载 PCAN。下载与更新、环境安装和编译直接确认执行。任务运行过程中只有检测到 sudo 提示时才会显示专用密码对话框，密码仅写入当前 PTY，不会写入 GUI 日志或配置文件。

## 功能

### 一键切换头部相机与 VR 图传

在 **传感启动 → 相机传感** 中选择帧率和头部相机，再点击 **一键应用相机和 VR 图传**：

- **自动识别**：优先选择支持 USB 双目模板分辨率的 MJPEG 设备；未接入时，匹配当前帧率方案中头部 RealSense 的序列号。不使用手部或底盘相机代替头部。
- **RealSense / USB 双目**：两种相机同时接入时，可以明确指定。RealSense 参数沿用机器相机 profile；USB 双目优先沿用 profile 中已有的双目参数，否则使用 `openflex_ws/src/openflex_vla/config/cameras/head_usb_stereo.example.yaml`。需要自动回退 RealSense 时，保留帧率方案中的 RealSense 头部配置，不必再手动改成双目配置。
- 自动停止旧图传和相机，等待新相机话题后启动已启用通道的图传，并确保 VR 网页服务运行；不启动或重启本体控制、VR 遥操。
- 自动同步数据采集页的相机配置。切换结果只写入工作空间的运行时缓存，不修改原始相机 YAML，也不改变双手、底盘配置。
- USB 识别需要现有驱动使用的 `v4l2-ctl`。采集过程中禁止切换，不进行后台热插拔切换；更换硬件后再次点击一键应用。

原有 **启动相机 / 启动图传 / 停止** 按钮仍可分步使用。

### 高分辨率数据采集

USB 双目的一键选择固定将头部采集设为左眼 RGB、`960×540`；驱动仍输出 `3840×1080` 双目图，VR 的双目分辨率和帧率不变。原始设备是右眼在前，因此采集配置使用 `stereo_eye: left`、`stereo_swap_eyes: true`，实际取原图右半幅，再缩小和转换 RGB。处理只发生在 LeRobot 相机读取端，不改变 ROS 图像话题、手部/底盘相机或已有数据集。采集配置会随数据集保存，部署推理也应使用同样的左眼选取和缩放配置；不要把新格式直接续录到原始双目数据集。

真机采集默认关闭桌面 Rerun 预览，VR 图传仍正常显示；确需桌面预览时，在采集配置中勾选对应选项。录制端限制线程图像写入队列，写盘跟不上时等待而不无限积压内存，不主动丢帧或降低已配置的采集分辨率。若日志持续提示实际频率低于目标 FPS，应先关闭重复预览，再调整相机 profile 的采集 `width` / `height` 或目标 FPS；`launch_width` / `launch_height` 是驱动分辨率，可与采集分辨率分开配置。

每次 GUI 采集的完整日志保存在 `openflex_ws/src/openflex_vla/.cache/openflex_gui/collection_logs/`，启动时也会显示具体路径。持续低于目标频率的数据不能仅根据元数据 FPS 判断时序质量，应结合 provenance 中的实际采样时间审核。

头部 USB 双目 VR 图传优先使用 NVIDIA NVENC H.264 低延迟编码，编码器不可用或初始化失败时使用原有编码器；分辨率、目标帧率和码率仍保持原设置。日志中的 `encoder ready (h264_nvenc)` / `encoder ready (libx264)` 可确认实际编码器。网页端每个场景刷新周期只绘制最新的已解码帧，及时释放被替代的旧帧，不跳过 H.264 参考帧解码，也不改变遥操数据通道。

### 其他功能

- **CAN 总线管理**：启用/禁用全部 6 个 CAN 接口（can0-can5），覆盖手臂、头部、升降台和底盘
- **电机状态检查**：查询所有电机子系统（升降台 CANopen、底盘 RS06 转向、底盘 UM 轮毂电机、双臂、头部）
- **整机控制**：启动完整的机器人控制栈（`integrated_robot_bringup.launch.py`）
- **VR 遥操作**：启动/停止 VR 遥操，可选底盘控制模式
- **组合启动**：独立启动并停止整机控制与 VR 遥操作；不改变 CAN 启用状态，默认使用 `vr_chassis:=true`
- **电量监控**：通过串口接口显示电池电量
- **进程管理**：使用 SIGINT 优雅关闭，超时后强制终止，关闭前失能底盘

## CAN 配置

| 接口 | 波特率 | 功能 |
|------|--------|------|
| `can0` | 1 Mbps | 右臂（Robstride） |
| `can1` | 1 Mbps | 左臂（Robstride） |
| `can2` | 1 Mbps | 头部（Robstride） |
| `can3` | 1 Mbps | 升降台（CANopen） |
| `can4` | 1 Mbps | 底盘驱动（UM 轮毂电机） |
| `can5` | 1 Mbps | 底盘转向（RS06） |

## 使用方法

```bash
# 从仓库根目录启动
./openflex_ws/launch_gui.sh
```

启动脚本会按 `ROS_SETUP` / `ROS_DISTRO` 选择并 source ROS 环境。机器 profile 的目录、字段和仿真依赖见[配置指南](../../../../docs/configuration.md)。

### 真机 / 仿真运行模式

顶部运行模式互斥，切换前需停止当前模式启动的任务：

- **真机** 控制实体 MRS_ROBOT，使用当前机器的 ROS 2/OpenFlex 工作区和硬件流程。
- **仿真** 用于所有仿真后端：可运行经典 ROS 2 + Isaac Sim 流程，也可在同一模式下启动 Arena Kit 与 VR ROS 桥。两种仿真后端互斥，均会锁定真机控制。

### Isaac Sim、RViz 与传感器

1. 顶部切换到 **仿真**，进入左侧 **仿真控制**。先连接并检查环境，通过后点击“启动 Isaac Sim”。Isaac Sim 6 的运行目录由仿真配置中的机器 profile 指定，请按机器配置文档设置，不要写入本机绝对路径。
2. 同一页有独立的 **RViz** 卡片；默认启动仅显示机器人状态和控制面板：左侧“底盘+升降控制”，右侧头部与双臂。相机图像和雷达默认关闭；勾选“相机图像”和/或“雷达点云”后再启动 RViz，才会显示“相机与雷达”页。每路相机仅在收到图像后出现对应标签，Livox 与 `/scan` 也仅在收到数据后出现对应页。显示选项不会启动传感器；仿真升降按钮收到新鲜的 `/joint_states` 中 `lift_joint` 状态后才会启用，并通过 `/lift_manual_position_controller/step_command` 和 `/lift_manual_position_controller/jog_command` 控制仿真升降。
3. 相机、雷达和 IMU 不在“仿真控制”页启动。进入左侧 **传感启动**（Sensors）页，等待 Isaac Sim 与机器人控制核心启动，再按需点击各设备的“创建传感器”；用“刷新仿真状态”检查创建结果，停止时点击对应的销毁按钮。仿真核心未运行时，传感创建控件会保持不可用。
4. 仿真相机创建并输出图像后，可在各相机行勾选“图传”，再点“启动图传”；只会转发选中的相机，头部/左腕/右腕/底盘分别使用 VR UDP 端口 5600/5601/5602/5603。转发器跟随仿真机器配置，在 Isaac Sim 主机的 ROS 2 环境运行；启动日志会列出仿真主机可达的 IPv4。VR 视频接收端必须能访问该地址并使用对应 UDP 端口。停止图传后才能销毁正在使用的相机。Arena 后端不提供此 Isaac Sim 相机图传。

### Isaac Sim 数据采集与模拟 VR

真机与经典 Isaac Sim 使用同一张 **数据采集** 页面和同一个 LeRobot 录制脚本。仿真采集流程是：启动经典 Isaac Sim → 在 **环境/任务配置** 页面加载场景与任务 → 在 **传感启动** 页面创建需要的传感器 → 打开 **数据采集** 页面并点击“开始采集”。页面默认选择“模拟 VR”；它会在当前仿真 ROS Domain 启动 Pico 标准位姿/按键输入，并经过 Isaac 仿真仓库原有的 VR 双臂、头部、底盘和升降控制节点生成动作，不需要接入头显。预检通过后，原有 LeRobot 采集器仍会读取仿真相机、关节状态和这些遥操作动作。

若要接真机头显，在“VR 输入来源”改选“真实 Pico VR”，先在仿真控制页启动 VR 遥操作，再让 Pico 向仿真主机的 UDP 5100 发送数据。模拟输入只用于 Isaac Sim 仿真模式；采集进程不会向真机发送控制指令。

### Arena 场景/任务目录

Arena 区域用于浏览和启动上游 YAML 场景/任务：留空任务会以 `NoTask` 载入所选场景，选择任务则载入该任务 YAML 定义的完整场景/任务图。切换配置前先停止当前 Arena Kit 与 ROS 桥，避免在运行中的 Stage 上叠加场景。Arena 的 Episode 操作及其数据输出仍由 Arena Kit 自身负责；它不是 Isaac Sim/真机共用的 LeRobot 数据采集后端。Arena 与经典 Isaac Sim 互斥，使用仿真页的 ROS Domain ID，不启动实体机器人 bringup。

改完代码后，可从仓库根目录重新运行 `./openflex_ws/launch_gui.sh`。启动环境变量与机器配置说明见[配置指南](../../../../docs/configuration.md)。

切换模式后请重启对应的传感器和推理任务，避免复用另一模式的运行进程。模型推理页会根据所选 checkpoint 自动解析输入传感器；只有当前模式所需的 ROS 话题就绪后，“开始推理”才会启用。

整机控制区域还提供“启动整机控制+VR”和“停止整机控制+VR”。组合启动不会启用或禁用 CAN；它启动整机控制后每 5 秒检查控制器状态，控制器就绪后启动 VR。VR 默认使用已勾选的“VR 控制底盘速度”选项。

## 前置条件

- Python 3、PySide6
- ROS 2 工作空间已 source
- CAN 辅助脚本（`enable_can_helper.sh`、`disable_can_helper.sh`）
- `openarmx_arm_driver` 包（用于电机状态查询）
- `openarmx_integrated_bringup` 包（用于机器人启动）
- `openarmx_teleop_vr`、`openflex_vr_bridge`、`swerve_bringup` 包（用于 VR 遥操启动）

## 许可证

本作品采用知识共享 署名-非商业性使用-相同方式共享 4.0 国际许可协议 (CC BY-NC-SA 4.0) 进行许可。

版权所有 (c) 2026 成都长数机器人有限公司 (Chengdu Changshu Robot Co., Ltd.)

详情请参阅 [LICENSE](LICENSE) 文件或访问：http://creativecommons.org/licenses/by-nc-sa/4.0/

## 致谢

本包是 OpenArmX 机器人平台生态系统的一部分，专为协作机器人领域的研究和工业应用而开发。

---

## 📞 联系我们

### 成都长数机器人有限公司
**Chengdu Changshu Robotics Co., Ltd.**

| 联系方式 | 信息 |
|---------|------|
| 📧 邮箱 | openarmrobot@gmail.com |
| 📱 电话/微信 | +86-17746530375 |
| 🌐 官网 | <https://openarmx.com/> |
| 🌐 文档 | <http://docs.openarmx.com/> |
| 📍 地址 | 天津经济技术开发区西区新业八街11号华诚机械厂 |
| 👤 联系人 | 王先生 |
