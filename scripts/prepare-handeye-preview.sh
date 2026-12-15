#!/usr/bin/env bash
# Explicit one-time build, never invoked by profile switching.
set -eo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
case "${1:-}" in --ros-only|--web-only|"") ;; *) echo "Usage: $0 [--ros-only|--web-only]"; exit 2;; esac
if [[ "${1:-}" != "--web-only" ]]; then
  source /opt/ros/humble/setup.bash
  source "$ROOT/openflex_ws/install/setup.bash"
  (cd "$ROOT/openflex_ws"; colcon build --packages-select openarmx_head_vision_h264 --symlink-install)
fi
if [[ "${1:-}" != "--ros-only" ]]; then
  cd "$ROOT/MRS_VR/webxr"
  node -e 'const [a,b]=process.versions.node.split(".").map(Number); if(a<20||(a===20&&b<19)) {console.error("Node >=20.19.0 required");process.exit(1)}'
  test -x node_modules/.bin/next || { echo "Frontend dependencies missing: run npm ci in MRS_VR/webxr once." >&2; exit 2; }
  OPENFLEX_SKIP_GLB_OPTIMIZATION=1 npm run build
fi
echo "Preparation finished; use start-handeye-preview.sh --profile A --confirm-static-preview"
