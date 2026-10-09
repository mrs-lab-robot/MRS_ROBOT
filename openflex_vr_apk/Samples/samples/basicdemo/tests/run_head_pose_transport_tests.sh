#!/usr/bin/env bash
set -euo pipefail

source_file="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/cpp/BasicDemo.cpp"
dispatch_block="$(sed -n '/头显数据发送/,/体感追踪器数据发送/p' "${source_file}")"

if [[ "${dispatch_block}" == *"head_control_enabled_"* ]]; then
  echo "HEAD pose transport must not be gated by the APK head-control toggle" >&2
  exit 1
fi

if [[ "${dispatch_block}" != *"SendHeadPose(current_frame_in_.head_pose);"* ]]; then
  echo "HEAD pose must be sent from the current headset pose" >&2
  exit 1
fi

echo "HEAD pose transport check passed"
