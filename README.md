# MRS_ROBOT

MRS_ROBOT 是面向 OpenFleX 实体机器人与 ROS 2 工作流的源码仓库，包含整机集成、驱动与描述、传感器/底盘/机械臂相关 ROS 包，以及基于 PySide6 的 OpenFlex GUI。它提供软件源代码，不等于已配置好的实体机器人或仿真运行环境。

## 仓库范围

- `openflex_ws/`：ROS 2 工作空间，含 OpenFlex GUI、管理器、整机 bringup，以及机械臂、底盘、头部、升降、触觉、VR 和 VLA 等软件包。
- `openflex_drivers/`：仓库内随附的驱动安装资源；硬件与系统环境仍需按设备要求单独准备。
- `MRS_ROBOT_sim/`：独立仿真仓库，不是本仓库的子模块，也不会随本仓库克隆。Isaac Sim 本体同样不包含在这里；仿真仓、Isaac Sim 及各自依赖须单独获取和安装。

真实机器配置、SSH 凭据、数据集和每台机器的绝对路径不属于可提交配置。新用户请先阅读[配置指南](docs/configuration.md)；GUI 的功能范围见 [openflex_gui 说明](openflex_ws/src/openflex_integrated/openflex_gui/README-CN.md)，目录关系见[架构概览](docs/architecture-CN.md)。

## 依赖概览

运行 GUI 的基础环境需要 ROS 2 Humble、Python 3、PySide6、PyYAML 和 h5py。GUI 的 ROS 包依赖见 [`package.xml`](openflex_ws/src/openflex_integrated/openflex_gui/package.xml)，Python 安装依赖见 [`setup.py`](openflex_ws/src/openflex_integrated/openflex_gui/setup.py)。使用 ROS 2 工作空间构建时需要 `colcon`。真机功能还依赖相应工作空间包、驱动和已连接硬件；仿真功能还依赖独立仿真仓及其 Isaac Sim/Python/ROS 环境。

**重要：仿真遥操作与真机共用同一套 ROS 2 控制栈，必须完整构建 `openflex_ws`（全部约 55 个包）。** VR 遥操作时的双臂 IK（`openarmx_teleop_vr`）、底盘（`swerve_*`）、升降（`lift_slide_*`）、头部（`openarmx_head_*`）等控制逻辑全部运行在 `openflex_ws` 的 ROS 2 节点中，仿真只是把控制话题经 `arena_relay` 转 UDP 送进 Isaac Sim——仿真机器人本身不含任何控制算法。因此"只跑仿真"不等于"不需要真机那套包"；`openflex_ws/install` 缺包（常见于旧次构建）时，GUI 的「Arena ROS 桥」会报 `package 'openarmx_integrated_bringup' not found` 并退出，机器人全身失控。唯一的例外是纯 RL 链路（策略网络直接写 action tensor 进仿真），那条路不经过 ROS 2。

## 构建工作空间

`openflex_ws/` 是标准 ROS 2 工作空间。安装 ROS 2 Humble、colcon 及各子包依赖后，在工作空间目录构建：

```bash
cd openflex_ws
colcon build --symlink-install
```

`--symlink-install` 便于直接迭代 Python/GUI 源码；`build/`、`install/`、`log/` 均为构建产物，不纳入版本控制。真机功能还需要按设备补齐驱动与硬件依赖，这些系统软件不随本仓库提供。

本仓库当前没有干净克隆环境的完整构建与运行验收记录，请在目标机器上按实际依赖完成验证。

## 启动 GUI

从仓库根目录运行仓库自带启动脚本：

```bash
./openflex_ws/launch_gui.sh
```

启动脚本的 ROS 环境选择规则如下：

- 设置 `ROS_SETUP` 时，脚本 source 该 setup 文件。
- 否则使用 `/opt/ros/${ROS_DISTRO:-humble}/setup.bash`；`ROS_DISTRO` 未设置时默认 `humble`。
- 若 `openflex_ws/install/setup.bash` 存在，脚本还会 source 该工作空间环境；脚本本身不会执行 `colcon build`。

需要使用非默认 ROS 安装时，可将 `ROS_SETUP` 设为实际 setup 文件路径。上述启动器行为可由源码确认；本仓库尚无干净克隆后的端到端运行验收记录，实际结果取决于安装的 ROS 包、Python 依赖及工作空间构建状态。

## 配置与许可

机器 profile 默认保存在用户配置目录，可通过 `MRS_ROBOT_SIMULATION_CONFIG_DIR` 改为其他读写目录；模板复制、字段、变量展开、回连地址和通信端口见[配置指南](docs/configuration.md)。使用仿真时还需单独准备 `MRS_ROBOT_sim` 和 Isaac Sim。

仓库根目录没有统一许可证。请按组件目录查看其 `LICENSE` 文件及 `package.xml` 中的许可证声明。
