#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OPENFLEX_VLA_SRC="$(cd "${SCRIPT_DIR}/.." && pwd)"
WORKSPACE_ROOT="$(cd "${OPENFLEX_VLA_SRC}/../.." && pwd)"

LEROBOT_PYTHON="${LEROBOT_PYTHON:-${HOME}/anaconda3/envs/lerobot/bin/python}"
LEROBOT_REPLAY_SCRIPT="${SCRIPT_DIR}/lerobot_replay_openflex.py"
LEROBOT_BIN_DIR="$(cd "$(dirname "${LEROBOT_PYTHON}")" && pwd)"

if [[ ! -x "${LEROBOT_PYTHON}" ]]; then
    echo "LeRobot Python not found: ${LEROBOT_PYTHON}" >&2
    exit 1
fi

if [[ ! -f "${LEROBOT_REPLAY_SCRIPT}" ]]; then
    echo "OpenFlex replay script not found: ${LEROBOT_REPLAY_SCRIPT}" >&2
    exit 1
fi

if [[ ! -f "${WORKSPACE_ROOT}/install/setup.bash" ]]; then
    echo "Workspace not built: ${WORKSPACE_ROOT}/install/setup.bash is missing" >&2
    exit 1
fi

set +u
source /opt/ros/humble/setup.bash
source "${WORKSPACE_ROOT}/install/setup.bash"
set -u

export PATH="${LEROBOT_BIN_DIR}:${PATH}"
export PYTHONPATH="${OPENFLEX_VLA_SRC}/lerobot_robot_openflex_follower_ros2:${OPENFLEX_VLA_SRC}/lerobot_teleoperator_openflex_leader_ros2:${OPENFLEX_VLA_SRC}/openarmx_lerobot:${PYTHONPATH:-}"
export OPENFLEX_DISABLED_CAMERAS="${OPENFLEX_DISABLED_CAMERAS-head,right_wrist,left_wrist,base}"
export OPENFLEX_CAMERA_WARMUP="${OPENFLEX_CAMERA_WARMUP-0}"

is_truthy() {
    local raw="${1:-}"
    case "${raw,,}" in
        1|true|yes|on)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

extra_args=()
passthrough_args=()
schema_config=""
camera_config=""
has_skip_send_action=false
skip_send_action_value=""
has_base_gate=false
argv=("$@")
argc=$#
i=0
while (( i < argc )); do
    arg="${argv[i]}"
    case "${arg}" in
        --schema_config=*|--schema-config=*)
            schema_config="${arg#*=}"
            ;;
        --schema_config|--schema-config)
            i=$((i + 1))
            if (( i >= argc )); then
                echo "${arg} requires a YAML path" >&2
                exit 1
            fi
            schema_config="${argv[i]}"
            ;;
        --camera_config=*|--camera-config=*)
            camera_config="${arg#*=}"
            ;;
        --camera_config|--camera-config)
            i=$((i + 1))
            if (( i >= argc )); then
                echo "${arg} requires a YAML path" >&2
                exit 1
            fi
            camera_config="${argv[i]}"
            ;;
        --robot.skip_send_action=*)
            has_skip_send_action=true
            skip_send_action_value="${arg#*=}"
            passthrough_args+=("${arg}")
            ;;
        --robot.skip_send_action)
            has_skip_send_action=true
            passthrough_args+=("${arg}")
            if (( i + 1 < argc )) && [[ ! "${argv[i + 1]}" =~ ^-- ]]; then
                i=$((i + 1))
                skip_send_action_value="${argv[i]}"
                passthrough_args+=("${argv[i]}")
            else
                skip_send_action_value="true"
            fi
            ;;
        --robot.base_replay_gate_non_base_until_base_reached=*)
            has_base_gate=true
            passthrough_args+=("${arg}")
            ;;
        --robot.base_replay_gate_non_base_until_base_reached)
            has_base_gate=true
            passthrough_args+=("${arg}")
            if (( i + 1 < argc )) && [[ ! "${argv[i + 1]}" =~ ^-- ]]; then
                i=$((i + 1))
                passthrough_args+=("${argv[i]}")
            fi
            ;;
        *)
            passthrough_args+=("${arg}")
            ;;
    esac
    i=$((i + 1))
done

if [[ -n "${schema_config}" ]]; then
    export OPENFLEX_SCHEMA_CONFIG="${schema_config}"
fi
if [[ -n "${camera_config}" ]]; then
    export OPENFLEX_CAMERA_CONFIG="${camera_config}"
fi

if [[ "${has_skip_send_action}" == false && "${OPENFLEX_REPLAY_DRY_RUN:-0}" != "1" ]]; then
    extra_args+=(--robot.skip_send_action=false)
fi
if [[ "${has_base_gate}" == false && "${OPENFLEX_REPLAY_GATE_BASE_FIRST:-1}" != "0" ]]; then
    extra_args+=(--robot.base_replay_gate_non_base_until_base_reached=true)
fi

if [[ "${has_skip_send_action}" == true ]] && is_truthy "${skip_send_action_value:-false}"; then
    echo "[openflex replay] skip_send_action=true, replay will not send robot actions."
fi

exec "${LEROBOT_PYTHON}" "${LEROBOT_REPLAY_SCRIPT}" "${extra_args[@]}" "${passthrough_args[@]}"
