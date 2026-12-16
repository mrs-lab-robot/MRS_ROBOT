#!/usr/bin/env bash
set -eo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONNOUSERSITE=1
if [[ "${1:-}" == '--list' ]]; then
  exec /usr/bin/python3 "$PROJECT_ROOT/MRS_VR/server/head_display.py" --list-calibrations
fi
if [[ $# != 1 ]]; then
  printf '用法：bash scripts/select-vr-calibration.sh A|B|C|D|E|配置.yaml|off|--list\n' >&2
  exit 1
fi
cd "$PROJECT_ROOT"
exec /usr/bin/python3 "$PROJECT_ROOT/MRS_VR/server/head_display.py" --calibration "$1"
