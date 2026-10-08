# 仿真机器环境配置

仿真运行环境统一从本目录的 YAML 文件读取。每个文件对应一台可选机器，文件名必须与 `id` 相同，例如 `workstation-lab.yaml`：

```yaml
id: workstation-lab
name: 实验室工作站
local: false
host: 192.168.10.27
user: robot
port: 22
key_path: ~/.ssh/id_ed25519  # SSH 发起端上的私钥路径；不要把私钥内容放进配置文件
ros_setup: /opt/ros/humble/setup.bash
isaac_ros2_utils_setup: /home/robot/isaac_ros2_utils/install/setup.bash  # 可选，含 isaac_ros2_scripts 时填写
underlay_setup: /home/robot/openflex_ws/install/setup.bash
repo_root: /home/robot/MRS_ROBOT_sim
isaac_path: /home/robot/isaacsim-6.0
vla_workspace: /home/robot/openflex_ws
lerobot_python: /home/robot/.venv/bin/python
dataset_root: /data/lerobot
display: :0
headless: true
render_hz: 30
physics_hz: 120
arena_repo_root: ''
arena_python_path: ''
```

新机器只需新增这样的 YAML 文件并重启控制台；程序会自动发现，不需要修改 Python 常量。路径均写运行目标机器上的绝对路径，`key_path` 除外，它是启动 GUI 这一端的 SSH 私钥路径。`local.yaml` 可使用 `${OPENFLEX_WS}` 和 `${MRS_ROBOT_SIM_ROOT}`，分别指向 OpenFleX 工作空间和旁边的 `MRS_ROBOT_sim` 仓库；也可以用普通绝对路径。

所有本机 ROS 2 执行入口（整机/VR 控制、电池监控、传感器、话题诊断和 Arena ROS 桥）都会从 `local.yaml` 读取 `ros_setup`、`underlay_setup` 和 `display`，不再在 Python 启动代码中固定 ROS 安装路径或工作区 setup 路径。缺少 setup 配置或文件不存在时，启动命令会失败并在日志中说明具体路径。

经典 Isaac Sim / RViz 可选读取 `isaac_ros2_utils_setup`，用于先加载提供 `isaac_ros2_scripts` 的工具工作区，再加载 `underlay_setup` 和仿真仓库 overlay。若 `isaac_ros2_scripts` 已包含在现有 underlay 中，可留空。ROS Domain ID 不属于机器环境；所有 ROS 进程统一使用控制台顶部的 Domain ID 设置。

仿真控制页只选择机器并执行“连接并检查环境”。ROS、Isaac Sim、仿真仓库、工作区、Python 和显示环境等稳定配置在“机器配置”对话框编辑并保存回对应 YAML。数据集根目录仍在“数据采集”页设置，因为它会随任务变化。旧版本保存在 QSettings 中的机器路径会在首次启动时迁移到对应 YAML 文件。

若多个开发者共用同一份只读仓库，可通过 `MRS_ROBOT_SIMULATION_CONFIG_DIR` 指向可写的机器配置目录；该目录仍使用相同的 YAML 文件格式。提交配置前检查主机名、用户名和路径是否适合共享环境，并确认文件中没有私钥内容或其他凭据。
