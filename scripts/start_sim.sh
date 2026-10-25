#!/usr/bin/env bash

set -euo pipefail

CONFIG_FILE=""
DRY_RUN=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --config)
            CONFIG_FILE="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        *)
            echo "未知参数：$1" >&2
            exit 1
            ;;
    esac
done

if [[ -z "$CONFIG_FILE" || ! -f "$CONFIG_FILE" ]]; then
    echo "用法：bash scripts/start_sim.sh --config <run.yaml> [--dry-run]" >&2
    exit 1
fi

PY_OUTPUT="$(python3 - "$CONFIG_FILE" <<'PYEND'
import json
import os
import shlex
import sys
from pathlib import PurePosixPath

import yaml

with open(sys.argv[1], encoding="utf-8") as stream:
    config = yaml.safe_load(stream) or {}
remote = config.get("remote_profile") or {}
arena_root = str(config.get("arena_root", "")).strip()
python_path = str(config.get("python_path", "")).strip()
record_dir = str(config.get("record_dir") or "outputs/datasets").strip()
remote_target = bool(remote.get("host") and remote.get("user") and remote.get("port"))
openflex_ros2_workspace = str(
    config.get("openflex_ros2_workspace")
    or remote.get("openflex_ros2_workspace")
    or ""
).strip()
if not openflex_ros2_workspace and remote.get("underlay_setup"):
    openflex_ros2_workspace = str(
        PurePosixPath(str(remote["underlay_setup"])).parent.parent
    )
command_host = "0.0.0.0" if remote_target else "127.0.0.1"
client_address = str(config.get("arena_client_address", "")).strip()
if remote_target and not client_address:
    raise SystemExit("远程 Arena 启动缺少本机回连地址（需自动探测或配置回退）")
state_host = client_address if remote_target else "127.0.0.1"
camera_host = state_host

command = ["scripts/run_native_isaac.sh", "scripts/teleop_vr_openflex.py"]
if config.get("enable_webrtc", False):
    command.extend(("--livestream", "1"))
elif config.get("headless", False):
    command.append("--headless")
else:
    command.extend(("--viz", "kit"))
command.extend((
    "--device", f"cuda:{int(config.get('gpu_id', 0) or 0)}",
    "--record-dir", record_dir,
    "--render-hz", str(config.get("render_hz", 30)),
    "--physics-hz", str(config.get("physics_hz", 120)),
    "--command-host", command_host,
    "--state-host", state_host,
    "--camera-stream-host", camera_host,
    "--control-host", "127.0.0.1",
    "--control-port", "24105",
    "--record-image-hz", str(config.get("record_image_hz", 15.0)),
    "--episodes", str(config.get("episodes", 1)),
))
if config.get("enable_cameras", False):
    command.extend(("--enable_cameras", "--camera-stream-port", "24104"))
    # 渲染画质只影响 TiledCamera 的渲染分辨率，不改 ROS 话题尺寸；
    # 仅在开启相机时透传，未配置时保持仿真侧 yaml 的默认档位。
    camera_profile = str(config.get("camera_render_profile") or "").strip().lower()
    if camera_profile in {"low", "mid", "high"}:
        command.extend(("--camera-profile", camera_profile))
if config.get("enable_lidar", False):
    command.append("--enable-lidar")
    # RTX lidar render products only get GMO data in a rendering app; the
    # lidar path therefore needs --enable_cameras even without camera streams.
    if not config.get("enable_cameras", False):
        command.append("--enable_cameras")
command.extend(("--data-mode", str(config.get("data_mode", "ground_truth"))))
if config.get("record_mimic_annotation", True) is False:
    command.append("--no-record-mimic-annotation")
if config.get("synthetic_vr", False):
    command.append("--synthetic-vr")
for key, option in (("task_yaml_path", "--task-yaml"), ("scene_yaml_path", "--scene-yaml"),
                    ("task_id", "--task-id"), ("scene_id", "--scene-id"),
                    ("session_metadata_path", "--session-metadata")):
    value = str(config.get(key) or "").strip()
    if value:
        command.extend((option, value))
if config.get("random_seed") is not None:
    command.extend(("--seed", str(config["random_seed"])))
if config.get("reset_randomization"):
    command.extend(("--reset-randomization-json", json.dumps(
        config["reset_randomization"], ensure_ascii=False, separators=(",", ":")
    )))

def assignment(name, value):
    return f"{name}={shlex.quote(str(value))}"

for name, value in {
    "ARENA_ROOT": arena_root,
    "PYTHON_PATH": python_path,
    "RECORD_DIR": record_dir,
    "REMOTE_HOST": remote.get("host", ""),
    "REMOTE_USER": remote.get("user", ""),
    "REMOTE_PORT": remote.get("port", ""),
    "REMOTE_KEY": os.path.expanduser(str(remote.get("key_path", ""))),
    "COMMAND_TEXT": shlex.join(command),
}.items():
    print(assignment(name, value))
if openflex_ros2_workspace:
    print("export " + assignment("OPENFLEX_ROS2_WORKSPACE", openflex_ros2_workspace))
print("COMMAND=(" + " ".join(shlex.quote(str(value)) for value in command) + ")")
PYEND
)"
eval "$PY_OUTPUT"

# 上一次仿真没退干净时端口仍被占用，Kit 里会抛裸的 OSError: Address already in use；
# 这里提前检查并给出可执行的提示。
if [[ -z "$DRY_RUN" ]]; then
    for port in 24102 24103 24105 8086; do
        line="$(ss -H -tulpn 2>/dev/null | grep -E ":${port}[[:space:]]" | head -1 || true)"
        if [[ -n "$line" ]]; then
            holder_pid="$(printf '%s' "$line" | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p')"
            printf '启动失败：端口 %s 已被占用（%s）。\n' "$port" "$line" >&2
            printf '通常是上一次仿真没有退出干净。先执行：\n' >&2
            if [[ -n "$holder_pid" ]]; then
                printf '  kill -9 %s   # 或 pkill -f teleop_vr_openflex.py\n' "$holder_pid" >&2
            else
                printf '  pkill -f teleop_vr_openflex.py\n' >&2
            fi
            exit 2
        fi
    done
fi

IS_REMOTE=0
if [[ -n "$REMOTE_HOST" && -n "$REMOTE_USER" && -n "$REMOTE_PORT" && "${ARENA_SIM_REMOTE_EXEC:-0}" != 1 ]]; then
    IS_REMOTE=1
    REMOTE_CONFIG="/tmp/run-sim-${RANDOM}-$$.yaml"
    REMOTE_SCRIPT="/tmp/start-sim-${RANDOM}-$$.sh"
    SCP_OPTIONS=(scp -P "$REMOTE_PORT" -o BatchMode=yes -o ConnectTimeout=8)
    SSH_OPTIONS=(ssh -p "$REMOTE_PORT" -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -tt -L 127.0.0.1:24105:127.0.0.1:24105)
    if [[ -n "$REMOTE_KEY" ]]; then
        SCP_OPTIONS+=(-i "$REMOTE_KEY")
        SSH_OPTIONS+=(-i "$REMOTE_KEY")
    fi
    SCP_CONFIG_COMMAND=("${SCP_OPTIONS[@]}" "$CONFIG_FILE" "$REMOTE_USER@$REMOTE_HOST:$REMOTE_CONFIG")
    SCP_SCRIPT_COMMAND=("${SCP_OPTIONS[@]}" "$(realpath "$0")" "$REMOTE_USER@$REMOTE_HOST:$REMOTE_SCRIPT")
    SSH_COMMAND=("${SSH_OPTIONS[@]}" "$REMOTE_USER@$REMOTE_HOST" "env ARENA_SIM_REMOTE_EXEC=1 bash $REMOTE_SCRIPT --config $REMOTE_CONFIG")
fi

if [[ -n "$DRY_RUN" ]]; then
    printf 'workdir: %s\ncommand: bash %s\n' "$ARENA_ROOT" "$COMMAND_TEXT"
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
    exec "${SSH_COMMAND[@]}"
fi

cd "$ARENA_ROOT"
mkdir -p "$RECORD_DIR"
export MRS_ARENA_PYTHON="$PYTHON_PATH"
exec bash "${COMMAND[@]}"
