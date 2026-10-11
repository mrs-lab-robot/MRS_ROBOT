# 仿真机器环境配置

仿真运行环境统一从本目录的 YAML 文件读取。每个文件对应一台可选机器，文件名必须与 `id` 相同，例如 `workstation-lab.yaml`：

全新克隆可以没有任何机器 YAML：GUI 会在内存中提供一个空白的“本机（未配置）”条目，不会替用户猜测主机、用户名或安装路径。首次使用时，在 GUI 的仿真控制/机器配置对话框填写本机环境并保存；运行 ROS 命令所需的 `ros_setup` 和 `underlay_setup` 未配置时，相应启动命令会明确报错，不会自动启动。机器 YAML 被 `.gitignore` 排除，请勿提交个人配置。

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

## 与仿真机的通信端口与数据流（换电脑前必读）

控制台与仿真机之间的链路（端口均为默认值，代码见 `openflex_gui/arena_teleop.py` 与 `arena_benchmark/scripts/teleop_vr_openflex.py`）：

| 端口 | 协议 | 方向 | 谁绑定 | 用途 |
| --- | --- | --- | --- | --- |
| 22 | TCP (SSH) | 控制台 → 仿真机 | 仿真机 sshd | 启动/停止仿真、回传运行日志；远程目标附加 `-L 127.0.0.1:24105:127.0.0.1:24105` 隧道 |
| 24105 | TCP/HTTP | 控制台 → 仿真机 | 仿真机 127.0.0.1 | 采集控制 API（状态、开始/停止采集、停止仿真）；远程经 SSH 隧道映射到控制台的 127.0.0.1:24105 |
| 8086 | TCP/HTTP | 仿真机本机 | 仿真机 127.0.0.1 | 传感器 API（雷达/相机元数据） |
| 24102 | UDP | 控制端 → 仿真机 | 仿真机（远程绑 0.0.0.0） | VR 遥操作指令流（纯 GUI 预览 + 模拟 VR 时无外部流量） |
| 24103 | UDP | 仿真机 → 控制台 | 仿真机发出 | 遥操作状态流（VR 场景使用；GUI 预览不依赖） |
| 24104 | UDP | 仿真机 → 控制台 | 控制台绑 0.0.0.0:24104 收 | 相机图像：四路复用同一端口（MRC1 分片 JPEG；包头 camera_id：1 底盘、2 头部、3 左手、4 右手） |
| 24106 | UDP | 控制台 → 仿真机 | 仿真机绑 0.0.0.0:24106 | 相机预览注册端口；GUI 从 24104 接收 socket 发 `MRSR1` 心跳 |

要点：

- **控制面走 SSH/TCP**（可靠、加密、零安装；由控制台一端发起，可穿 NAT）；**图像与状态是 UDP 直发**，不经过 SSH 隧道。
- **相机图像已支持自动注册（“谁在看寄给谁”）**：勾选预览后，GUI 从 24104 接收 socket 向仿真机 24106 发送注册心跳；仿真端按 UDP 源地址回发图像，3 秒未续租则释放并回退到 `arena_client_address`。因此 `arena_client_address` 对图像只作为兜底值。
- 状态流仍按机器配置里的 `arena_client_address`（兼容别名 `sim_client_address`）发往运行控制台的地址。远程状态流要求该 IP 能被仿真机直接到达；本机自跑仿真走 127.0.0.1（`local.yaml` 留空即可）。
- **换电脑前必读**：换电脑运行控制台后，相机预览无需修改配置；若还希望状态流也指向新机器，再把每台远程机器 YAML 的 `arena_client_address` 改成新控制台可达的 IP（同一 Tailscale 网络内通常为新机器的 Tailscale IP）。同时确保新控制台到各远程机器的 SSH 免密可用（见 `key_path`），然后重启控制台。
- 同一时刻一台仿真机的图像只发往一个回连地址（单一控制台接收）。
- WebRTC 串流显示模式（`--livestream 1`）面向串流客户端，与上述 GUI 内预览的 UDP 链路相互独立。
