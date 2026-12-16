#!/usr/bin/env bash
set -eo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONNOUSERSITE=1
exec /usr/bin/python3 "$PROJECT_ROOT/openflex_ws/src/openflex_head/openarmx_head_visio_h264/scripts/calibration/export_vr_calibration.py" --project-root "$PROJECT_ROOT" "$@"
