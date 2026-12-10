#!/usr/bin/env bash
set -eo pipefail

MRS_VR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
MRS_PROJECT_ROOT="$(cd -- "$MRS_VR_ROOT/.." && pwd)"
if [[ "${1:-}" == '--help' || "${1:-}" == '-h' ]]; then
    cat <<'HELP'
用法：./MRS_VR/start-head-camera-debug.sh [auto|/dev/video设备]

只启动本地头部双目采集、曝光控制、H.264 图传和 VR 网页；Ctrl+C 停止。
默认 3840x1080 MJPEG 采集 60 fps，VR 图传目标 30 fps，网页 https://localhost:4443/。
头显通过当前电脑的局域网 HTTPS 地址访问，选择头部视角。

MRS_HEAD_CAMERA_PARAMS   相机参数 YAML（默认 config/head-camera-debug.example.yaml）
MRS_CAMERA_DEBUG_DOMAIN_ID  本地 ROS Domain（默认 92，ROS_LOCALHOST_ONLY 固定为 1）
MRS_CAMERA_DEBUG_ROS_SETUP  额外 ROS 依赖环境（默认 .runtime/ros-deps/setup.bash，如存在）
MRS_VR_PYTHON            网页 Python（沿用 start-webxr.sh 的选择规则）
MRS_VR_DEBUG_PORT        HTTPS 端口（默认 4443）
HELP
    exit 0
fi

source "${ROS_SETUP:-/opt/ros/${ROS_DISTRO:-humble}/setup.bash}"
if [[ -n "${MRS_CAMERA_DEBUG_ROS_SETUP:-}" ]]; then
    source "$MRS_CAMERA_DEBUG_ROS_SETUP"
elif [[ -f "$MRS_VR_ROOT/.runtime/ros-deps/setup.bash" ]]; then
    source "$MRS_VR_ROOT/.runtime/ros-deps/setup.bash"
fi
if [[ ! -f "$MRS_PROJECT_ROOT/openflex_ws/install/setup.bash" ]]; then
    printf '请先构建 openarmx_head_vision_h264，见 docs/head_usb_stereo.md。\n' >&2
    exit 1
fi
source "$MRS_PROJECT_ROOT/openflex_ws/install/setup.bash"

# 相机和曝光 API 在同一局部 ROS 图中，控制 UDP 只发往本机调试端口。
export ROS_LOCALHOST_ONLY=1
export ROS_DOMAIN_ID="${MRS_CAMERA_DEBUG_DOMAIN_ID:-92}"
export OPENFLEX_VR_COLLECTION_SOCKET="$MRS_VR_ROOT/.runtime/head-camera-debug-collection.sock"
export ROS_LOG_DIR="$MRS_VR_ROOT/.runtime/head-camera-debug-logs"

MRS_PARAMS="${MRS_HEAD_CAMERA_PARAMS:-$MRS_VR_ROOT/config/head-camera-debug.example.yaml}"
MRS_PARAMS="$(realpath -- "$MRS_PARAMS")"
read -r MRS_WIDTH MRS_HEIGHT < <(/usr/bin/python3 - "$MRS_PARAMS" <<'PY'
import sys
import yaml
with open(sys.argv[1]) as stream:
    params = yaml.safe_load(stream)['cam_head']['ros__parameters']
print(params['image_width'], params['image_height'])
PY
)

MRS_DEVICE="${1:-auto}"
if [[ "$MRS_DEVICE" == 'auto' ]]; then
    MRS_DEVICE=''
    for candidate in /dev/v4l/by-id/*-video-index0 /dev/video*; do
        [[ -e "$candidate" ]] || continue
        if v4l2-ctl -d "$candidate" --list-formats-ext 2>/dev/null | \
            awk -v width="$MRS_WIDTH" -v height="$MRS_HEIGHT" '
                /\047/ { mjpeg = /\047MJPG\047/ }
                mjpeg && /Size: Discrete/ && $3 == width "x" height { found = 1 }
                END { exit !found }
            '; then
            MRS_DEVICE="$candidate"
            break
        fi
    done
fi
if [[ -z "$MRS_DEVICE" || ! -e "$MRS_DEVICE" ]]; then
    printf '未找到支持 %sx%s MJPEG 的相机，请接入 USB 双目相机，或显式指定设备。\n' \
        "$MRS_WIDTH" "$MRS_HEIGHT" >&2
    exit 1
fi

MRS_NODE_DIR="$(ros2 pkg prefix openarmx_head_vision_h264)/lib/openarmx_head_vision_h264"
MRS_HEAD_LENS_TEXT="$(/usr/bin/python3 "$MRS_VR_ROOT/server/head_display.py" --ros-args)"
mapfile -t MRS_HEAD_LENS_ARGS <<< "$MRS_HEAD_LENS_TEXT"
MRS_PIDS=()
cleanup() {
    trap - EXIT INT TERM
    if ((${#MRS_PIDS[@]})); then
        kill -TERM "${MRS_PIDS[@]}" 2>/dev/null || true
        wait "${MRS_PIDS[@]}" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$MRS_NODE_DIR/v4l2_mjpeg_camera" --ros-args -r __node:=cam_head \
    --params-file "$MRS_PARAMS" -p "video_device:=$MRS_DEVICE" &
MRS_PIDS+=("$!")
"$MRS_NODE_DIR/v4l2_auto_exposure_controller" --ros-args -r __node:=head_stereo_exposure \
    --params-file "$MRS_PARAMS" -p "video_device:=$MRS_DEVICE" &
MRS_PIDS+=("$!")
"$MRS_NODE_DIR/vr_video_forwarder" --ros-args -r __node:=vr_video_head \
    --params-file "$MRS_PARAMS" "${MRS_HEAD_LENS_ARGS[@]}" &
MRS_PIDS+=("$!")
"$MRS_VR_ROOT/start-webxr.sh" --port "${MRS_VR_DEBUG_PORT:-4443}" \
    --joint-state-topic '' --udp-host 127.0.0.1 --udp-port 15100 \
    --video-host 127.0.0.1 &
MRS_PIDS+=("$!")

printf '头部相机：%s；ROS Domain：%s（仅本机）\n' "$MRS_DEVICE" "$ROS_DOMAIN_ID"
printf '网页：https://localhost:%s/；头显访问当前电脑的局域网地址。\n' "${MRS_VR_DEBUG_PORT:-4443}"
printf '选择头部视角；按 Ctrl+C 停止全部调试进程。\n'
wait -n "${MRS_PIDS[@]}"
