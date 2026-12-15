#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
usage() { echo "Usage: $0 --profile A|B|C|D|E [--check | --confirm-static-preview] | --list"; }
PROFILE="" ; CONFIRM=0 ; CHECK=0
while (($#)); do
  case "$1" in
    --profile) [[ $# -ge 2 ]] || { usage; exit 2; }; PROFILE="$2"; shift 2 ;;
    --confirm-static-preview) CONFIRM=1; shift ;;
    --check) CHECK=1; shift ;;
    --list) printf '%s\n' 'A  Tsai' 'B  M3 (30)' 'C  M3-R7' 'D  M3-R8' 'E  M3 (22)'; exit 0 ;;
    *) usage; exit 2 ;;
  esac
done
case "$PROFILE" in A|B|C|D|E) ;; *) usage; exit 2 ;; esac
if (( ! CHECK && ! CONFIRM )); then usage; exit 2; fi
PYTHON="${MRS_VR_PYTHON:-$ROOT/MRS_VR/.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  echo "Missing VR interpreter: $PYTHON. Use existing MRS_VR/.venv or set MRS_VR_PYTHON to its absolute path." >&2; exit 2
fi
export OPENFLEX_HAND_EYE_PROFILE="$PROFILE" OPENFLEX_HAND_EYE_PREVIEW=1
(
  cd "$ROOT/MRS_VR"
  "$PYTHON" -c 'import sys, fastapi, uvicorn, websockets; print("VR Python:", sys.executable)'
  "$PYTHON" -c 'import yaml' || { echo "Install YAML support in the VR venv only: $PYTHON -m pip install PyYAML==6.0.2" >&2; exit 2; }
  "$PYTHON" -m server.handeye_profiles
)
if (( CHECK )); then exit 0; fi
echo "Static visual preview only. Confirm physical eye order, mounting, common clock and safe robot clearance."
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
assert report['numeric_checks_passed'] is True and report['calibration_sha256']==digest
assert manifest['output_eye_order']=='left-right' and manifest['source_order']=='right-left'
assert manifest['map_sha256']['equirectangular']==sha(Path(os.environ['MAP']))=='bbb18a6f7252a1c7c6e064c5963e84c18bd99e7ce7cb183da9016a4aa26321c7'
urdf=Path('openflex_ws/src/openflex_integrated/openarmx_integrated_description/urdf/openarmx_integrated_robot.urdf.xacro')
assert sha(urdf)=='558bae4165ebf44c2018ba25803cc28b0e1ee97ef73355cb744e63390d4fbf37'
print('Map and URDF identity checked; exposure clock remains unverified.')
PY
test -f "$ROOT/MRS_VR/webxr/out/index.html" || { echo "WebXR build required: see prepare-handeye-preview.sh" >&2; exit 2; }
grep -rlF --include='*.js' 'UNVALIDATED hand-eye preview' "$ROOT/MRS_VR/webxr/out/_next" >/dev/null || { echo "Old WebXR build; run prepare-handeye-preview.sh" >&2; exit 2; }
CERT="${MRS_VR_CERT:-$ROOT/MRS_VR/.runtime/robot-cert.pem}"
KEY="${MRS_VR_KEY:-$ROOT/MRS_VR/.runtime/robot-key.pem}"
[[ -r "$CERT" && -r "$KEY" ]] || { echo "Existing robot TLS cert/key required. Set MRS_VR_CERT and MRS_VR_KEY if stored elsewhere." >&2; exit 2; }
/usr/bin/python3 -c 'import rclpy; import sensor_msgs.msg'
timeout 10s ros2 param get /robot_state_publisher use_sim_time | grep -i false
timeout 10s ros2 topic info /cam_head/color/image/compressed | grep -E 'Publisher count: 1$'
timeout 10s ros2 topic info /joint_states | grep -E 'Publisher count: 1$'
if ss -H -lun 'sport = :5613' | grep -q . || ss -H -ltn 'sport = :4444' | grep -q .; then
  echo 'Preview port occupied'; exit 2
fi
NODE="$(ros2 pkg prefix openarmx_head_vision_h264)/lib/openarmx_head_vision_h264/vr_video_forwarder"
test -x "$NODE"
# Refuse an old executable: ROS accepts undeclared override parameters silently.
strings "$NODE" | grep -F 'UNVALIDATED HAND-EYE PREVIEW' >/dev/null || { echo "Old video forwarder; run prepare-handeye-preview.sh" >&2; exit 2; }
export OPENFLEX_HAND_EYE_PREVIEW=1
PIDS=()
cleanup(){ trap - EXIT INT TERM; if (("${#PIDS[@]}")); then kill -TERM "${PIDS[@]}" 2>/dev/null || true; wait "${PIDS[@]}" 2>/dev/null || true; fi; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$NODE" --ros-args -r __node:=vr_video_handeye_preview -p compressed_image_topic:=/cam_head/color/image/compressed -p prefer_compressed_image:=true -p stream_layout:=equirectangular_sbs -p experimental_calibrated_map:="$MAP" -p udp_host:=127.0.0.1 -p udp_port:=5613 -p target_fps:=20 -p video_bitrate_kbps:=12000 -p align_output_to_macroblocks:=false &
PIDS+=("$!")
cd "$ROOT/MRS_VR"
"$PYTHON" -m server.app --host 0.0.0.0 --port 4444 --video-host 127.0.0.1 --joint-state-topic /joint_states --ros-python /usr/bin/python3 --cert "$CERT" --key "$KEY" &
PIDS+=("$!")
echo "UNVALIDATED profile $PROFILE: HTTPS 4444. No VR motion commands. RViz only, assess stationary poses. Ctrl+C stops preview."
wait -n "${PIDS[@]}"
