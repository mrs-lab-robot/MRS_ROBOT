# 配置指南

本文说明 `openflex_gui` 的仿真机器 profile 配置。机器配置保存在运行 GUI 的本机，不应提交真实主机、用户名、路径或地址。第一次使用前请先阅读各目录的依赖说明；配置本身不会安装 ROS、Isaac Sim、驱动或仿真仓。

## 配置文件位置与优先级

未设置 `MRS_ROBOT_SIMULATION_CONFIG_DIR` 时，GUI 依次合并随包分发的 `examples/` 模板、仓库内旧配置目录（如存在）和用户配置目录；后出现的同一 `id` profile 会按字段覆盖前面的值。默认用户目录为：

- 设置了 `XDG_CONFIG_HOME`：`$XDG_CONFIG_HOME/openflex_gui/machines/`
- 否则：`~/.config/openflex_gui/machines/`

未设置 `MRS_ROBOT_SIMULATION_CONFIG_DIR` 时，GUI 保存配置到用户配置目录。设置该变量后，指定目录改为读写配置目录；加载顺序为随包模板、指定目录，不再合并上述旧仓库目录和默认用户目录。读取时不存在的指定目录会被跳过；GUI 保存配置时会创建它。

机器文件必须是 YAML 字典，文件名需与 `id` 相同（`<id>.yaml`）；`id` 以小写字母开头，只能包含小写字母、数字、下划线和连字符。每份配置须有非空 `name` 和布尔值 `local`；本机 profile 的 id 固定为 `local`。没有本机 profile 时，GUI 会生成一个“本机（未配置）”条目。

## 首次配置

1. 选择配置目录。默认位置可这样准备：

   ```bash
   CONFIG_DIR="${MRS_ROBOT_SIMULATION_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/openflex_gui/machines}"
   mkdir -p "$CONFIG_DIR"
   ```

2. 配置本机时，将 `openflex_ws/src/openflex_integrated/openflex_gui/openflex_gui/config/simulation_machines/examples/local.yaml` 复制为 `$CONFIG_DIR/local.yaml`（例如使用 `cp -n` 避免覆盖已有文件），再编辑本机 ROS 2 和 OpenFleX 工作区 setup 路径。也可在 GUI 的“机器配置”对话框中编辑并保存。
3. 配置远端机器时，从同目录选择用途相符的模板，复制到配置目录并重命名为 `<id>.yaml`。修改 `id`、`name`、`local: false`、`host`、`user`、SSH 端口和目标机器上的路径。不要直接编辑或提交 `examples/` 内的模板。
4. 重启 GUI；在仿真控制页选择 profile 并执行“连接并检查环境”。只有目标机器已单独安装并配置所需软件时，后续仿真操作才会可用。

模板中的占位主机、用户和路径必须替换。远端路径应按目标机器实际目录填写；本机仓库路径优先使用下文的变量形式。

## 字段说明

| 字段 | 含义 |
| --- | --- |
| `id`、`name`、`local` | profile 标识、界面名称、本机/远端标记；`local` 必须为 YAML 布尔值。`role` 可用于标记用途。 |
| `host`、`user`、`port` | 远端 SSH 主机名或地址、SSH 用户名和端口；端口默认 `22`，保存时范围为 `1`–`65535`。本机 profile 不需要 SSH 信息。 |
| `key_path` | 运行 GUI 的这台机器上的 SSH 私钥文件路径；留空时 SSH 按本机已配置的认证方式连接。仅填写路径，不要复制私钥内容。 |
| `ros_setup`、`underlay_setup` | ROS 2 与 OpenFleX 工作区的 `setup.bash`。ROS 启动任务需要可用的对应脚本；路径缺失或文件不存在时任务会报错。 |
| `isaac_ros2_utils_setup` | Isaac ROS 工具 underlay，可选；仅在相应经典 Isaac Sim/RViz 流程需要时配置。 |
| `repo_root`、`isaac_path` | 经典仿真仓库根目录和 Isaac Sim 安装目录，按使用的流程填写。 |
| `vla_workspace`、`lerobot_python`、`lerobot_pythonpath` | VLA/LeRobot 工作区、Python 解释器和 Python 扩展模块搜索路径。 |
| `dataset_root` | LeRobot 数据集根目录。 |
| `arena_repo_root`、`arena_python_path`、`arena_hdf5_root` | Arena 仓库目录、其 Python 解释器和 Episode/HDF5 数据目录。 |
| `isaac_lab_python`、`episode_root`、`sim_client_address` | Arena Python、Episode 数据目录和仿真端回连地址的当前字段名。旧字段 `arena_python_path`、`arena_hdf5_root`、`arena_client_address` 仍用于迁移；保存界面会同步相关别名。 |
| `display`、`headless` | 目标图形显示环境和无窗口运行开关；默认 `:0` 与 `true`。 |
| `render_hz`、`physics_hz`、`control_hz`、`gpu_id` | 仿真渲染、物理和控制频率，以及目标机上的 GPU 序号；默认值分别为 `30`、`120`、`30`、`0`。 |

ROS Domain ID 是 GUI 的应用级设置，不属于机器 profile。不是每个字段都被每种工作流使用；按实际流程填写即可。

## 路径变量与展开规则

profile 中的路径字段支持 `${变量名}` 形式的环境变量替换。仓库模板使用 `OPENFLEX_WS` 和 `MRS_ROBOT_SIM_ROOT`：程序可从已安装/源码工作区推导 `OPENFLEX_WS`，并在可识别工作区时将 `MRS_ROBOT_SIM_ROOT` 推导为其相邻的 `MRS_ROBOT_sim` 目录；无法识别时可在启动 GUI 的环境中提供 `OPENFLEX_WS`。如果仿真仓放在其他位置，应按实际路径修改 profile。

`~` 会在本机展开 `key_path`，也会展开本机 profile 的路径字段。远端目标路径不会由本机配置加载器按本机 home 展开；远端字段建议写目标机绝对路径。`key_path` 必须指向运行 GUI 一侧可读取的私钥文件，而不是仿真机上的密钥。

`ROS_SETUP` 与 `ROS_DISTRO` 是仓库启动脚本的环境变量，不是机器 profile 字段。启动行为及其默认值见[仓库 README](../README.md)。

## 回连地址与网络

远端 Arena 流程需要仿真机能够直接回连运行 GUI 的机器。程序先尝试 `tailscale ip -4`，再读取系统路由选择的源 IPv4 地址；探测失败时使用所选 profile 的 `sim_client_address`（旧配置字段 `arena_client_address` 仍兼容）作为回退。探测和回退都不可用时，远端启动会明确失败。本机仿真使用本机回环地址，不需要配置回连地址。多网卡或网络隔离环境应在本地 profile 中设置可达的回退地址。

以下是当前集成的默认通信链路；是否需要开放取决于启用的功能。远端仿真仓独立维护，实际部署前还需核对所用仿真版本的端口设置。UDP 图像/状态流不经过 SSH 隧道，网络两端必须能直接互达。

| 默认端口 | 协议与方向 | 用途 / 配置边界 |
| --- | --- | --- |
| profile 的 `port`（默认 `22`） | TCP，GUI → 仿真机 | SSH 控制、进程管理与日志。按目标机 sshd 实际端口配置。 |
| `24105` | TCP/HTTP，经 SSH 本地转发 | Arena 采集控制 API；远端流程通过 SSH 隧道访问仿真机回环接口，无需将该 API 直接暴露到外网。 |
| `8086` | TCP/HTTP，仿真机本机 | 经典 Isaac Sim 传感器 API；由仿真机本地流程访问。 |
| `24102`、`24103` | UDP，控制端与仿真端之间 | VR 控制与状态流；仅在对应 VR 桥接流程使用时需要，端口绑定以独立仿真仓配置为准。 |
| `24104`、`24106` | UDP，双向注册/图像回传 | Arena 相机预览：GUI 接收图像并向仿真机发送预览注册；不走 SSH 隧道。 |

上表为默认集成值，不代表所有流程都需要所有端口。WebRTC 等独立串流方式不属于这条 GUI UDP 预览链路。

## 仿真仓与软件依赖边界

`MRS_ROBOT_sim` 是独立仓库，不是本仓库的子模块，不会随本仓库克隆。Isaac Sim、仿真仓、其 Python/ROS 环境、数据集和真实机器 profile 均须由使用者单独获取或安装。仓库内模板只描述配置格式，不提供这些软件或运行环境。

此指南依据本仓库 GUI 配置加载代码、`examples/` 安全模板和现有机器配置说明整理。它不构成 clean-clone 构建或运行验收；请按目标机器的依赖与网络环境完成验证。

## VLA 推理环境覆盖

VLA 推理入口可按需通过环境变量指定本机解释器和 tokenizer；这些覆盖项均为可选：

- `LEROBOT_PYTHON`：子进程使用的 LeRobot Python。PI0、PI0 legacy、XVLA 和通用 `lerobot-infer-openflex.py`（stage8 脚本调用）未设置时使用当前入口的 `sys.executable`；PI05 未设置或配置不可用时继续按其现有活动环境/系统 Python 发现逻辑选择。
- `PI0_TOKENIZER_PATH`：可选 PI0 tokenizer 路径，PI0 与 PI0 legacy 使用；PI05 也接受它作为回退。
- `PI05_TOKENIZER_PATH`：可选 PI05 tokenizer 路径；若与 `PI0_TOKENIZER_PATH` 同时设置，优先使用本变量。
- `XVLA_TOKENIZER_PATH`：可选 XVLA tokenizer 路径。未提供时由兼容 recorder 使用 checkpoint 原配置；仅显式提供时检查路径并覆盖。

PI0、PI05 未提供对应 tokenizer 覆盖时也保留 checkpoint 自带的 tokenizer 配置。

`openflex_ws/src/openflex_vla/lerobot_scripts/run_stage8_infer_local.sh` 从脚本位置推导工作区；需要时可设置 `OPENFLEX_WS` 覆盖。该脚本要求设置 `MODEL_PATH`（指向模型 checkpoint 的 `pretrained_model` 目录）。`SCHEMA_CONFIG`、`CAMERA_CONFIG`、`DATASET_REPO_ID` 和 `TASK_DESCRIPTION` 均可选，默认分别使用工作区内的 chassis schema、`cameras_config.yaml`、通用本地评估数据集名和通用评估任务描述。模型与数据集不随本仓库提供。可从仓库根目录这样运行：

```bash
export OPENFLEX_WS="/path/to/MRS_ROBOT/openflex_ws"  # 可选；未设置时自动推导
export MODEL_PATH="/path/to/pretrained_model"        # 必填
# export LEROBOT_PYTHON="/path/to/lerobot/bin/python" # 可选
./openflex_ws/src/openflex_vla/lerobot_scripts/run_stage8_infer_local.sh
```

升降驱动契约测试依赖仓库外的 CAN 驱动源码时，可设置 `OPENFLEX_CAN_ROOT` 指向包含 `include/openflex_can/` 与 `src/lift/` 的驱动根目录。未设置时仅跳过依赖这些外部文件的检查；其他本仓测试仍会运行。显式设置后若所需文件缺失，相关检查会报出预期路径。
