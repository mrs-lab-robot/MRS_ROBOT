# OpenFlex 采集页「脚本 + yaml」交付说明

## 完成状态

- LeRobot 采集页会在 `openflex_gui/runtime/capture.yaml` 写入本次采集配置，并通过仓库根 `scripts/start_capture.sh --config <yaml>` 启动。
- `start_capture.sh` 支持本机执行、SSH 远程执行和 `--dry-run`；YAML 中的 `null` 会采用对应默认值，不会拼成字面 `None`。
- 旧 `SimulationTaskCommandBuilder.build_record()` 命令组装保留；当前启动入口已切到脚本。HDF5 仍走现有 Arena 采集 API；没有增加导出逻辑。
- 运行时快照目录由 `.gitignore` 忽略。

## `capture.yaml` 字段

| 字段 | GUI / 用途 | LeRobot 命令或旧 `build_arena_capture` 对应 |
| --- | --- | --- |
| `arena_root`, `python_path` | VLA 工作区、LeRobot Python | 传给 LeRobot 脚本；同名对应旧 builder 的 `arena_root`、`python_path` |
| `schema_path`, `camera_path`, `runtime_files` | 当前 Schema、相机配置及需传到运行机的配置快照 | `--schema_config`、`--camera_config`；旧 Arena builder 无直接字段 |
| `sensors` | 当前勾选的数据源 | LeRobot 通过上述 Schema/相机配置消费；旧 builder 仅以 `enable_cameras` 控制相机开关，无传感器列表一一对应 |
| `arena.rounds` | 采集页总回合 | 对应旧 `build_arena_capture(episodes=...)`；作为 Arena 启动轮数信息，不替代 LeRobot 的集数 |
| `dataset.repo_id`, `dataset.root` | 数据集 ID、最终数据集目录 | `--dataset.repo_id`、`--dataset.root`；旧 `record_dir` 仅是 HDF5 输出目录，路径语义相近但格式不同 |
| `dataset.num_episodes` | LeRobot 采集集数 | `--dataset.num_episodes`；独立于旧 Arena 启动参数 `episodes` |
| `dataset.fps`, `episode_time_s`, `reset_time_s`, `single_task` | 帧率、单集时长、复位时长、任务描述 | 分别传入 LeRobot CLI；旧 builder 只有相近的 `record_image_hz`，不是同一帧率参数 |
| `robot`, `teleop` | 本体/遥操作配置；`teleop.input_source` 记录模拟 VR 或外部 VR | 对应 `--robot.*`、`--teleop.*`；`simulated_vr` / `external_vr` 分别对应旧 `synthetic_vr=true/false` |
| `runtime` | ROS、仿真工作区、显示与运行环境 | 脚本 source 环境后启动；旧 builder 有部分同名运行环境信息 |
| `machine_profile`, `remote_profile` | 当前目标机及 SSH 连接信息 | 对应旧 `remote_profile`；本机目标下 `remote_profile: null` |

## 用法

```bash
bash scripts/start_capture.sh --config /path/to/capture.yaml
bash scripts/start_capture.sh --config /path/to/capture.yaml --dry-run
```

远程目标由 `remote_profile.host/user/port/key_path` 决定。脚本会把 YAML 和自身复制到运行机临时目录，再在运行机 source ROS/仿真/LeRobot 环境并执行采集命令。

## 验证结果

- `python3 -m py_compile`：本次涉及的 GUI Python 文件及工作区中已有改动的 Python 文件通过。
- `bash -n scripts/start_capture.sh`：通过。
- 直接调用 `_build_capture_config()` 生成了 `openflex_gui/runtime/capture.yaml` 样例；无头生成过程可运行。
- 样例 `capture.yaml`（运行路径为 `openflex_gui/runtime/capture.yaml`）：

```yaml
arena_root: /workspace/openflex_vla
python_path: /opt/conda/envs/lerobot/bin/python
lerobot_pythonpath: /workspace/openflex_vla/src
lerobot_home: /data/lerobot
schema_path: /workspace/openflex_vla/config/openflex_effective_schema.yaml
camera_path: /workspace/openflex_vla/config/openflex_camera_config.yaml
sensors:
  - camera_head
  - camera_left
  - fast_lio
  - tactile_proxy_left_inner
arena:
  rounds: 10
robot:
  type: openarmx_follower_ros2
  skip_send_action: true
teleop:
  type: openarmx_leader_ros2
  input_source: simulated_vr
  schema_config: /workspace/openflex_vla/config/openflex_effective_schema.yaml
  ros2:
    command_timeout_s: 1.0
    connect_timeout_s: 60.0
    require_live_commands: true
    require_non_arm_commands: true
    require_both_arm_commands: true
dataset:
  repo_id: openflex/capture_demo
  root: /data/lerobot/capture_demo
  push_to_hub: false
  num_episodes: 5
  fps: 30
  episode_time_s: 60
  reset_time_s: 30
  single_task: Pick up the red block
display_data: false
resume: false
runtime:
  ros_setup: /opt/ros/humble/setup.bash
  underlay_setup: /workspace/openflex_ws/install/setup.bash
  isaac_ros2_utils_setup: ''
  repo_root: /workspace/MRS_ROBOT_sim
  isaac_path: /opt/isaacsim
  ros_domain_id: 7
  ros_localhost_only: true
  headless: true
  display: :0
machine_profile:
  target_id: local
  name: Local
  host: ''
  user: ''
  port: 22
  key_path: ''
remote_profile: null
runtime_files:
  - path: /workspace/openflex_vla/config/openflex_effective_schema.yaml
    content_base64: YWJj
```

- 样例 dry-run 组装结果：

```text
workdir: /workspace/openflex_vla
sensors: camera_head, camera_left, fast_lio, tactile_proxy_left_inner
arena_rounds: 10
record_command: /opt/conda/envs/lerobot/bin/python /workspace/openflex_vla/src/openflex_vla/lerobot_scripts/lerobot_record_openflex.py --schema_config=/workspace/openflex_vla/config/openflex_effective_schema.yaml --camera_config=/workspace/openflex_vla/config/openflex_camera_config.yaml --robot.type=openarmx_follower_ros2 --robot.skip_send_action=true --teleop.type=openarmx_leader_ros2 --teleop.schema_config=/workspace/openflex_vla/config/openflex_effective_schema.yaml --teleop.ros2.command_timeout_s=1.0 --teleop.ros2.connect_timeout_s=60.0 --teleop.ros2.require_live_commands=true --teleop.ros2.require_non_arm_commands=true --teleop.ros2.require_both_arm_commands=true --display_data=false --dataset.repo_id=openflex/capture_demo --dataset.root=/data/lerobot/capture_demo --dataset.push_to_hub=false --dataset.num_episodes=5 --dataset.fps=30 --dataset.episode_time_s=60 --dataset.reset_time_s=30 --dataset.single_task='Pick up the red block' --resume=false
```

- 另用包含多处 YAML `null` 的临时配置做 dry-run；默认值生效，输出未出现字面 `None`。远程 dry-run 输出了 `scp` YAML/脚本及 SSH 命令，未连接远程机器。
- 未运行 pytest、Qt GUI 测试或真实采集。

## 遗留事项

- 尚未在 A6000/4090 上验证真实 SSH、ROS 环境 source 和数据落盘；dry-run 只验证命令组装。
- HDF5 仍使用当前 Arena 采集控制链；本次脚本入口针对 LeRobot 采集。
- 灰度稳定后可移除旧 `build_record()` 命令组装。
