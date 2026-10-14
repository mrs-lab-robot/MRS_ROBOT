#!/usr/bin/env bash
# start_capture.sh - LeRobot 仿真数据采集
# 用法：bash scripts/start_capture.sh --config <capture.yaml> [--dry-run]

set -euo pipefail

CONFIG_FILE=""
DRY_RUN=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --config)
            [[ $# -ge 2 ]] || { echo "错误：--config 后必须指定 YAML 文件" >&2; exit 1; }
            CONFIG_FILE="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        *)
            echo "未知参数：$1" >&2
            echo "用法：bash scripts/start_capture.sh --config <capture.yaml> [--dry-run]" >&2
            exit 1
            ;;
    esac
done

if [[ -z "$CONFIG_FILE" ]]; then
    echo "错误：必须通过 --config 指定 YAML 配置文件" >&2
    exit 1
fi
if [[ ! -f "$CONFIG_FILE" ]]; then
    echo "错误：配置文件不存在：$CONFIG_FILE" >&2
    exit 1
fi

PY_OUTPUT="$(python3 - "$CONFIG_FILE" <<'PYEND'
import json
import os
import shlex
import sys
from pathlib import PurePosixPath

import yaml

def value_or(mapping, key, default):
    value = mapping.get(key)
    return default if value is None else value

try:
    with open(sys.argv[1], encoding="utf-8") as stream:
        config = yaml.safe_load(stream)
except Exception as error:
    print(f"错误：无法解析 YAML 配置文件：{error}", file=sys.stderr)
    sys.exit(1)
if not isinstance(config, dict):
    print("错误：YAML 配置必须是字典类型", file=sys.stderr)
    sys.exit(1)

robot = value_or(config, "robot", {}) or {}
teleop = value_or(config, "teleop", {}) or {}
teleop_ros2 = value_or(teleop, "ros2", {}) or {}
dataset = value_or(config, "dataset", {}) or {}
runtime = value_or(config, "runtime", {}) or {}
remote = value_or(config, "remote_profile", {}) or {}
arena_root = str(value_or(config, "arena_root", "")).strip()
python_path = str(value_or(config, "python_path", "")).strip()
schema_path = str(value_or(config, "schema_path", "")).strip()
camera_path = str(value_or(config, "camera_path", "")).strip()
record_script = str(PurePosixPath(arena_root) / "src/openflex_vla/lerobot_scripts/lerobot_record_openflex.py")
dataset_episodes = int(value_or(dataset, "num_episodes", 1))
dataset_fps = int(value_or(dataset, "fps", 30))
dataset_episode_time = int(value_or(dataset, "episode_time_s", 60))
dataset_reset_time = int(value_or(dataset, "reset_time_s", 30))

command = [
    python_path, record_script,
    f"--schema_config={schema_path}", f"--camera_config={camera_path}",
    f"--robot.type={value_or(robot, 'type', 'openarmx_follower_ros2')}",
    f"--robot.skip_send_action={str(value_or(robot, 'skip_send_action', True)).lower()}",
    f"--teleop.type={value_or(teleop, 'type', 'openarmx_leader_ros2')}",
    f"--teleop.schema_config={value_or(teleop, 'schema_config', schema_path)}",
    f"--teleop.ros2.command_timeout_s={value_or(teleop_ros2, 'command_timeout_s', 1.0)}",
    f"--teleop.ros2.connect_timeout_s={value_or(teleop_ros2, 'connect_timeout_s', 60.0)}",
    f"--teleop.ros2.require_live_commands={str(value_or(teleop_ros2, 'require_live_commands', True)).lower()}",
    f"--teleop.ros2.require_non_arm_commands={str(value_or(teleop_ros2, 'require_non_arm_commands', True)).lower()}",
    f"--teleop.ros2.require_both_arm_commands={str(value_or(teleop_ros2, 'require_both_arm_commands', True)).lower()}",
    f"--display_data={str(value_or(config, 'display_data', False)).lower()}",
    f"--dataset.repo_id={value_or(dataset, 'repo_id', '')}",
    f"--dataset.root={value_or(dataset, 'root', '')}",
    f"--dataset.push_to_hub={str(value_or(dataset, 'push_to_hub', False)).lower()}",
    f"--dataset.num_episodes={dataset_episodes}",
    f"--dataset.fps={dataset_fps}",
    f"--dataset.episode_time_s={dataset_episode_time}",
    f"--dataset.reset_time_s={dataset_reset_time}",
    f"--dataset.single_task={str(value_or(dataset, 'single_task', '')).strip()}",
    f"--resume={str(value_or(config, 'resume', False)).lower()}",
]
tactile_config = str(value_or(robot, "tactile_config", "")).strip()
if tactile_config:
    command.append(f"--robot.tactile_config={tactile_config}")
reset_assets = value_or(robot, "environment_reset_assets", []) or []
if reset_assets:
    command.extend((
        "--robot.environment_reset_assets=" + json.dumps(
            reset_assets, ensure_ascii=False, separators=(",", ":")
        ),
        f"--robot.environment_reset_api_url={value_or(robot, 'environment_reset_api_url', 'http://127.0.0.1:8085')}",
    ))

def assignment(name, value):
    if isinstance(value, bool):
        value = str(value).lower()
    return f"{name}={shlex.quote(str(value))}"

values = {
    "ARENA_ROOT": arena_root,
    "PYTHON_PATH": python_path,
    "LEROBOT_PYTHONPATH": value_or(runtime, "lerobot_pythonpath", value_or(config, "lerobot_pythonpath", "")),
    "LEROBOT_HOME": value_or(config, "lerobot_home", ""),
    "SCHEMA_PATH": schema_path,
    "CAMERA_PATH": camera_path,
    "RECORD_SCRIPT": record_script,
    "DATASET_PATH": value_or(dataset, "root", ""),
    "DATASET_PARENT": str(PurePosixPath(str(value_or(dataset, "root", ""))).parent),
    "ROS_SETUP": value_or(runtime, "ros_setup", ""),
    "UNDERLAY_SETUP": value_or(runtime, "underlay_setup", ""),
    "ISAAC_ROS2_UTILS_SETUP": value_or(runtime, "isaac_ros2_utils_setup", ""),
    "REPO_ROOT": value_or(runtime, "repo_root", ""),
    "ISAAC_PATH": value_or(runtime, "isaac_path", ""),
    "ROS_DOMAIN_ID": value_or(runtime, "ros_domain_id", 0),
    "ROS_LOCALHOST_ONLY": value_or(runtime, "ros_localhost_only", True),
    "HEADLESS": value_or(runtime, "headless", True),
    "DISPLAY_VALUE": value_or(runtime, "display", ":0"),
    "REMOTE_HOST": value_or(remote, "host", ""),
    "REMOTE_USER": value_or(remote, "user", ""),
    "REMOTE_PORT": value_or(remote, "port", ""),
    "REMOTE_KEY": os.path.expanduser(str(value_or(remote, "key_path", ""))),
    "SENSORS_TEXT": ", ".join(map(str, value_or(config, "sensors", []) or [])),
    "ARENA_ROUNDS": value_or(value_or(config, "arena", {}) or {}, "rounds", dataset_episodes),
    "COMMAND_TEXT": shlex.join(command),
}
for name, value in values.items():
    print(assignment(name, value))
print("COMMAND=(" + " ".join(shlex.quote(str(arg)) for arg in command) + ")")
runtime_files = config.get("runtime_files") or []
print("RUNTIME_FILE_PATHS=(" + " ".join(shlex.quote(str(item["path"])) for item in runtime_files) + ")")
print("RUNTIME_FILE_PAYLOADS=(" + " ".join(shlex.quote(str(item["content_base64"])) for item in runtime_files) + ")")
PYEND
)" || {
    echo "错误：YAML 解析失败：$CONFIG_FILE" >&2
    exit 1
}
eval "$PY_OUTPUT"
# 快照 YAML 解析出的原始值：下方 source ROS/colcon setup.bash 会改写
# ROS_LOCALHOST_ONLY（凌晨实测 /proc 证实 record 进程被污染成 0，与
# ROS_LOCALHOST_ONLY=1 的 relay/driver DDS 隔离，joint_states/相机全收不到）。
PARSED_ROS_DOMAIN_ID="$ROS_DOMAIN_ID"
PARSED_ROS_LOCALHOST_ONLY="$ROS_LOCALHOST_ONLY"

REMOTE_CONFIG="/tmp/capture-${RANDOM}-$$.yaml"
REMOTE_SCRIPT="/tmp/start_capture-${RANDOM}-$$.sh"
REMOTE_COMMAND="env CAPTURE_REMOTE_EXEC=1 bash $REMOTE_SCRIPT --config $REMOTE_CONFIG"
IS_REMOTE=0
if [[ -n "$REMOTE_HOST" && -n "$REMOTE_USER" && -n "$REMOTE_PORT" && "${CAPTURE_REMOTE_EXEC:-0}" != 1 ]]; then
    IS_REMOTE=1
    SCP_OPTIONS=(scp -P "$REMOTE_PORT" -o BatchMode=yes -o ConnectTimeout=8)
    SSH_COMMAND=(ssh -p "$REMOTE_PORT" -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -tt)
    if [[ -n "$REMOTE_KEY" ]]; then
        SCP_OPTIONS+=(-i "$REMOTE_KEY")
        SSH_COMMAND+=(-i "$REMOTE_KEY")
    fi
    SCP_CONFIG_COMMAND=("${SCP_OPTIONS[@]}" "$CONFIG_FILE" "$REMOTE_USER@$REMOTE_HOST:$REMOTE_CONFIG")
    SCP_SCRIPT_COMMAND=("${SCP_OPTIONS[@]}" "$0" "$REMOTE_USER@$REMOTE_HOST:$REMOTE_SCRIPT")
    SSH_COMMAND+=("$REMOTE_USER@$REMOTE_HOST" "$REMOTE_COMMAND")
fi

if [[ -n "$DRY_RUN" ]]; then
    printf 'workdir: %s\nsensors: %s\narena_rounds: %s\nrecord_command: %s\n' \
        "$ARENA_ROOT" "$SENSORS_TEXT" "$ARENA_ROUNDS" "$COMMAND_TEXT"
    if [[ "$IS_REMOTE" == 1 ]]; then
        printf 'scp_yaml:'; printf ' %q' "${SCP_CONFIG_COMMAND[@]}"; printf '\n'
        printf 'scp_script:'; printf ' %q' "${SCP_SCRIPT_COMMAND[@]}"; printf '\n'
        printf 'ssh:'; printf ' %q' "${SSH_COMMAND[@]}"; printf '\n'
    fi
    exit 0
fi

if [[ "$IS_REMOTE" == 1 ]]; then
    "${SCP_CONFIG_COMMAND[@]}"
    "${SCP_SCRIPT_COMMAND[@]}"
    "${SSH_COMMAND[@]}"
    exit 0
fi

test -f "$ROS_SETUP" || { echo "ROS setup.bash 不存在：$ROS_SETUP" >&2; exit 2; }
set +u
source "$ROS_SETUP"
if [[ -n "$ISAAC_ROS2_UTILS_SETUP" ]]; then
    test -f "$ISAAC_ROS2_UTILS_SETUP" || { echo "Isaac ROS 工具 underlay setup.bash 不存在：$ISAAC_ROS2_UTILS_SETUP" >&2; exit 2; }
    source "$ISAAC_ROS2_UTILS_SETUP"
fi
test -f "$UNDERLAY_SETUP" || { echo "OpenFleX underlay setup.bash 不存在：$UNDERLAY_SETUP" >&2; exit 2; }
source "$UNDERLAY_SETUP"
if [[ -d "$REPO_ROOT/install" ]]; then
    test -f "$REPO_ROOT/install/local_setup.bash" || { echo "Isaac 仿真 install 目录缺少 local_setup.bash" >&2; exit 2; }
    source "$REPO_ROOT/install/local_setup.bash"
fi
for device in /dev/dri/renderD*; do
    [[ -e "$device" ]] || continue
    if [[ ! -r "$device" || ! -w "$device" ]]; then
        echo "Isaac RTX 渲染设备无读写权限：$device；请将运行账号加入 render 组并重新登录" >&2
        exit 4
    fi
done
export ISAACSIM_ROBOT_ROOT="$REPO_ROOT" ISAACSIM_PATH="$ISAAC_PATH"
export ROS_DOMAIN_ID="$PARSED_ROS_DOMAIN_ID"
export ROS_LOCALHOST_ONLY="$([[ "$PARSED_ROS_LOCALHOST_ONLY" == true ]] && echo 1 || echo 0)"
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
unset ROS_DISCOVERY_SERVER
cd "$REPO_ROOT"
export ISAACSIM_ROBOT_GENERATED_DIR="${ISAACSIM_ROBOT_GENERATED_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/mrs_robot/isaacsim_generated}"
if [[ "${CAPTURE_REMOTE_EXEC:-0}" == 1 ]]; then
    if [[ "$HEADLESS" == true ]]; then
        unset DISPLAY XAUTHORITY
    elif [[ -n "$DISPLAY_VALUE" ]]; then
        export DISPLAY="$DISPLAY_VALUE" XAUTHORITY="$HOME/.Xauthority"
    fi
elif [[ "$HEADLESS" != true && -n "$DISPLAY_VALUE" ]]; then
    export DISPLAY="${DISPLAY:-$DISPLAY_VALUE}"
fi

WORKSPACE_SETUP="$ARENA_ROOT/install/setup.bash"
test -f "$WORKSPACE_SETUP" || { echo "OpenFlex VLA 工作区 install/setup.bash 不存在：$WORKSPACE_SETUP" >&2; exit 6; }
source "$WORKSPACE_SETUP"
set -u
if [[ -n "$LEROBOT_PYTHONPATH" ]]; then
    export PYTHONPATH="$LEROBOT_PYTHONPATH:${PYTHONPATH:-}"
fi
test -x "$PYTHON_PATH" || { echo "LeRobot Python 不存在或不可执行：$PYTHON_PATH" >&2; exit 6; }
export LEROBOT_PYTHON="$PYTHON_PATH" HF_LEROBOT_HOME="$LEROBOT_HOME"
cd "$ARENA_ROOT"

for index in "${!RUNTIME_FILE_PATHS[@]}"; do
    target="${RUNTIME_FILE_PATHS[$index]}"
    mkdir -p "$(dirname "$target")"
    printf %s "${RUNTIME_FILE_PAYLOADS[$index]}" | base64 --decode > "$target"
done
test -f "$RECORD_SCRIPT" || { echo "LeRobot 采集脚本不存在：$RECORD_SCRIPT" >&2; exit 6; }
test -f "$SCHEMA_PATH" || { echo "仿真端 Schema 配置不存在：$SCHEMA_PATH" >&2; exit 6; }
test -f "$CAMERA_PATH" || { echo "仿真端相机配置不存在：$CAMERA_PATH" >&2; exit 6; }
if [[ -e "$DATASET_PATH" ]]; then
    echo "数据集目标已存在，请更换数据集名称或保存路径；不会自动删除已有数据。" >&2
    exit 7
fi
mkdir -p "$DATASET_PARENT"
exec "${COMMAND[@]}"
