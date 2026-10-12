# MRS_ROBOT

MRS_ROBOT 是包含 ROS 2 工作空间和 OpenFlex GUI 的仓库。下面是从仓库根目录构建并启动 GUI 的最小流程；仿真运行环境和机器专属路径需要另行配置。

## 快速开始：ROS 2 GUI

需要 ROS 2 Humble、`colcon`、Python 3 和 GUI 所需的 PySide6/PyYAML 等依赖。GUI 包自己的依赖声明见 [`openflex_gui/package.xml`](openflex_ws/src/openflex_integrated/openflex_gui/package.xml) 和 [`setup.py`](openflex_ws/src/openflex_integrated/openflex_gui/setup.py)。

```bash
# 在仓库根目录执行；如果 ROS 2 安装位置不同，请 source 对应的 setup 文件
source /opt/ros/humble/setup.bash
cd openflex_ws
colcon build --packages-select openflex_gui
source install/setup.bash
ros2 run openflex_gui openflex_gui
```

上述命令只构建并启动 GUI 包。真机控制、传感器、Isaac Sim 或 Arena 的运行还需要各自工作流依赖的 ROS 包、运行时和机器环境；本快速开始不安装这些组件。

## 仿真机器配置

机器配置按本机环境保存在 `openflex_ws/src/openflex_integrated/openflex_gui/openflex_gui/config/simulation_machines/*.yaml`，这些 YAML 已加入忽略规则，不应提交。干净克隆没有机器 YAML 时，GUI 仍可启动并显示空白的“本机（未配置）”；需要在仿真控制页的机器配置对话框填写本机 ROS 2 与 OpenFleX 工作区 setup 路径后，相关启动操作才可用。配置格式、字段说明及独立配置目录用法见[机器配置说明](openflex_ws/src/openflex_integrated/openflex_gui/openflex_gui/config/simulation_machines/README.md)。

## Arena 仓库

`MRS_ROBOT_sim` 是独立仓库，不是本仓库的 Git 子模块，也不会随本仓库克隆。若要使用依赖它的 Arena/仿真流程，请通过你有权限访问的仓库地址单独获取；默认发现位置是本仓库根目录下、与 `openflex_ws` 并列的 `MRS_ROBOT_sim/`：

```bash
# 从 MRS_ROBOT 仓库根目录执行；需要对仿真仓库有 SSH 访问权限
git clone git@github.com:mrs-lab-robot/MRS_ROBOT_sim.git MRS_ROBOT_sim
```

如需把机器配置放在其他可写目录，可设置 `MRS_ROBOT_SIMULATION_CONFIG_DIR` 指向该目录。Arena 仓库自身的依赖和启动步骤请以其独立仓库说明为准。
