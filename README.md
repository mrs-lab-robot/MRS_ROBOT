# MRS_ROBOT

MRS_ROBOT 是面向 OpenFleX 实体机器人与 ROS 2 工作流的源码仓库，包含整机集成、驱动与描述、传感器/底盘/机械臂相关 ROS 包，以及基于 PySide6 的 OpenFlex GUI。它提供软件源代码，不等于已配置好的实体机器人或仿真运行环境。

## 仓库范围

- `openflex_ws/`：ROS 2 工作空间，含 OpenFlex GUI、管理器、整机 bringup，以及机械臂、底盘、头部、升降、触觉、VR 和 VLA 等软件包。
- `openflex_drivers/`：仓库内随附的驱动安装资源；硬件与系统环境仍需按设备要求单独准备。
- `MRS_ROBOT_sim/`：独立仿真仓库，不是本仓库的子模块，也不会随本仓库克隆。Isaac Sim 本体同样不包含在这里；仿真仓、Isaac Sim 及各自依赖须单独获取和安装。

真实机器配置、SSH 凭据、数据集和每台机器的绝对路径不属于可提交配置。新用户请先阅读[配置指南](docs/configuration.md)；GUI 的功能范围见 [openflex_gui 说明](openflex_ws/src/openflex_integrated/openflex_gui/README-CN.md)，目录关系见[架构概览](docs/architecture-CN.md)。

## 依赖概览

运行 GUI 的基础环境需要 ROS 2 Humble、Python 3、PySide6、PyYAML 和 h5py。GUI 的 ROS 包依赖见 [`package.xml`](openflex_ws/src/openflex_integrated/openflex_gui/package.xml)，Python 安装依赖见 [`setup.py`](openflex_ws/src/openflex_integrated/openflex_gui/setup.py)。使用 ROS 2 工作空间构建时需要 `colcon`。真机功能还依赖相应工作空间包、驱动和已连接硬件；仿真功能还依赖独立仿真仓及其 Isaac Sim/Python/ROS 环境。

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

## 相关独立仓库与当前真机版本

真机现场还使用两个独立仓库，它们不随本仓库克隆，也不随主仓提交：

- `MRS_ROBOT_NAV/`：导航栈、RTAB-Map/Nav2 配置、地图导出与 `openflex_nav_service`；
- `MRS_ROBOT_voice/`：天智语音应用，负责唤醒、识别、LLM 工具调用、任务编排与播报。

当前真机基线提交、已完成功能、验证范围和待验证事项见
[真机与语音集成版本](docs/real-robot-version.md)。导航定位说明见
[MRS_ROBOT_NAV 定位文档](https://github.com/mrs-lab-robot/MRS_ROBOT_NAV/blob/main/docs/localization.md)，
语音任务编排与导航接入见
[MRS_ROBOT_voice 任务编排](https://github.com/mrs-lab-robot/MRS_ROBOT_voice/blob/main/docs/task-orchestrator.md)
和 [语音导航接入](https://github.com/mrs-lab-robot/MRS_ROBOT_voice/blob/main/docs/navigation-integration.md)。

## 配置与许可

机器 profile 默认保存在用户配置目录，可通过 `MRS_ROBOT_SIMULATION_CONFIG_DIR` 改为其他读写目录；模板复制、字段、变量展开、回连地址和通信端口见[配置指南](docs/configuration.md)。使用仿真时还需单独准备 `MRS_ROBOT_sim` 和 Isaac Sim。

仓库根目录没有统一许可证。请按组件目录查看其 `LICENSE` 文件及 `package.xml` 中的许可证声明。
