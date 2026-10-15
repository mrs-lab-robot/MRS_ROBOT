#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OPENFLEX_WS="${OPENFLEX_WS:-$(cd -- "${SCRIPT_DIR}/../../.." && pwd)}"
cd "${OPENFLEX_WS}"

if [ -f /opt/ros/humble/setup.bash ]; then
  source /opt/ros/humble/setup.bash
fi

source "${OPENFLEX_WS}/install/setup.bash"

exec ros2 run openarmx_gui openarmx_gui
