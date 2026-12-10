#!/usr/bin/env bash
set -e
MRS_VR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source /opt/ros/humble/setup.bash
source "$MRS_VR_ROOT/../openflex_ws/install/setup.bash"
cd "$MRS_VR_ROOT"
exec "$MRS_VR_ROOT/.venv/bin/python" -m server.app \
  --host 0.0.0.0 --port 4443 \
  --udp-host 127.0.0.1 --udp-port 5100 \
  --video-host 127.0.0.1 --joint-state-topic /joint_states \
  --ros-python /usr/bin/python3 \
  --cert "$MRS_VR_ROOT/.runtime/robot-cert.pem" \
  --key "$MRS_VR_ROOT/.runtime/robot-key.pem"
