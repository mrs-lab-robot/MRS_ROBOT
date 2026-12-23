#!/usr/bin/env bash
# Read runtime URDF and prepare display-only meshes. Never publish robot commands.
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
source /opt/ros/humble/setup.bash
source "$ROOT/openflex_ws/install/setup.bash"
RUNTIME="$ROOT/MRS_VR/.runtime"
mkdir -p "$RUNTIME"
URDF="$(mktemp "$RUNTIME/f2-robot-description.XXXXXX")"
trap 'rm -f "$URDF"' EXIT
/usr/bin/python3 "$ROOT/MRS_VR/server/read_robot_description.py" --output "$URDF" "$@"
cd "$ROOT/MRS_VR/webxr"
"${MRS_VR_MODEL_PYTHON:-python3}" scripts/export-robot-models.py \
  --runtime-urdf "$URDF" --immersive-l7r "$RUNTIME/l7r-fingers"
