#!/usr/bin/env bash
set -eo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source "${ROS_SETUP:-/opt/ros/${ROS_DISTRO:-humble}/setup.bash}"
if [[ -f "$PROJECT_ROOT/openflex_ws/install/setup.bash" ]]; then
  source "$PROJECT_ROOT/openflex_ws/install/setup.bash"
fi
if [[ -f "$PROJECT_ROOT/.runtime/head-calibration/environment.sh" ]]; then
  source "$PROJECT_ROOT/.runtime/head-calibration/environment.sh"
fi
export PYTHONNOUSERSITE=1
exec /usr/bin/python3 "$PROJECT_ROOT/openflex_ws/src/openflex_head/openarmx_head_visio_h264/scripts/calibration/head_handeye_calibration.py" --project-root "$PROJECT_ROOT" "$@"
