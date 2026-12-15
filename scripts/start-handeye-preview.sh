#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
if [[ "${1:-}" != "--confirm-static-preview" ]]; then
  echo "Verify physical eye order, mechanical integrity and common ROS system clock, then pass --confirm-static-preview. No VR motion commands." >&2; exit 2
fi
source /opt/ros/humble/setup.bash
source "$ROOT/openflex_ws/install/setup.bash"
export ROS_DOMAIN_ID=2 ROS_LOCALHOST_ONLY=0
SESSION="$ROOT/.runtime/head-calibration/openflex-20mm-03-immersive-v1"
MAP="$SESSION/maps/equirectangular.yml.gz"
export SESSION MAP
/usr/bin/python3 - <<'PY'
import json, hashlib, os
from pathlib import Path
p=Path(os.environ['SESSION'])
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
digest='ad5a988ab9640bfb949eaf53d3dbee8eab32de1c9e58eb24ce600e9c7d4c1cbc'
manifest=json.loads((p/'maps/manifest.json').read_text())
report=json.loads((p/'validation-report.json').read_text())
assert sha(p/'calibration.json')==digest==manifest['calibration_sha256']
assert report['numeric_checks_passed'] is True
assert manifest['output_eye_order']=='left-right' and manifest['source_order']=='right-left'
assert manifest['map_sha256']['equirectangular']==sha(Path(os.environ['MAP']))
urdf=Path('openflex_ws/src/openflex_integrated/openarmx_integrated_description/urdf/openarmx_integrated_robot.urdf.xacro')
assert sha(urdf)=='558bae4165ebf44c2018ba25803cc28b0e1ee97ef73355cb744e63390d4fbf37'
print('Map and URDF identity checked; exposure clock remains unverified.')
PY
test -f "$ROOT/MRS_VR/webxr/out/index.html"
timeout 10s ros2 param get /robot_state_publisher use_sim_time | grep -i false
timeout 10s ros2 topic info /cam_head/color/image/compressed | grep -E 'Publisher count: 1$'
timeout 10s ros2 topic info /joint_states | grep -E 'Publisher count: 1$'
if ss -H -lun 'sport = :5613' | grep -q . || ss -H -ltn 'sport = :4444' | grep -q .; then
  echo 'Preview port occupied'; exit 2
fi
PYTHON="${MRS_VR_PYTHON:-python3}"
"$PYTHON" -c 'import fastapi, uvicorn'
NODE="$(ros2 pkg prefix openarmx_head_vision_h264)/lib/openarmx_head_vision_h264/vr_video_forwarder"
test -x "$NODE"
# Refuse an old executable: ROS accepts undeclared override parameters silently.
strings "$NODE" | grep -F 'UNVALIDATED HAND-EYE PREVIEW' >/dev/null
export OPENFLEX_HAND_EYE_PREVIEW=1
PIDS=()
cleanup(){ trap - EXIT INT TERM; if (("${#PIDS[@]}")); then kill -TERM "${PIDS[@]}" 2>/dev/null || true; wait "${PIDS[@]}" 2>/dev/null || true; fi; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$NODE" --ros-args -r __node:=vr_video_handeye_preview -p compressed_image_topic:=/cam_head/color/image/compressed -p prefer_compressed_image:=true -p stream_layout:=equirectangular_sbs -p experimental_calibrated_map:="$MAP" -p udp_host:=127.0.0.1 -p udp_port:=5613 -p target_fps:=20 -p video_bitrate_kbps:=12000 -p align_output_to_macroblocks:=false &
PIDS+=("$!")
cd "$ROOT/MRS_VR"
"$PYTHON" -m server.app --host 0.0.0.0 --port 4444 --video-host 127.0.0.1 --joint-state-topic /joint_states --ros-python /usr/bin/python3 &
PIDS+=("$!")
echo 'UNVALIDATED static preview: HTTPS 4444. No VR motion commands. RViz only, assess stationary poses. Ctrl+C stops preview.'
wait -n "${PIDS[@]}"
