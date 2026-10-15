#!/usr/bin/env bash
set -eo pipefail

ROS_SETUP="${ROS_SETUP:-/opt/ros/humble/setup.bash}"
WS_SETUP="${WS_SETUP:-${OPENFLEX_WS:+${OPENFLEX_WS}/install/setup.bash}}"
if [[ -z "${WS_SETUP}" ]]; then
  echo "ERROR: set WS_SETUP or OPENFLEX_WS to the built ROS workspace." >&2
  exit 2
fi
if [[ ! -f "${WS_SETUP}" ]]; then
  echo "ERROR: workspace setup file does not exist: ${WS_SETUP}" >&2
  exit 1
fi

SERIAL_PORT="${SERIAL_PORT:-/dev/ttyACM0}"
SERIAL_PORT_CANDIDATES="${SERIAL_PORT_CANDIDATES:-/dev/ttyACM0,/dev/ttyUSB0,/dev/ttyACM1,/dev/ttyUSB1,/dev/ttyACM2,/dev/ttyUSB2,/dev/ttyACM3,/dev/ttyUSB3}"
SLAVE_ID="${SLAVE_ID:-3}"
BUS_MODE="${BUS_MODE:-controller}"

POLL_HZ="${POLL_HZ:-6.0}"
TIMEOUT_SEC="${TIMEOUT_SEC:-0.5}"
READ_RETRIES="${READ_RETRIES:-1}"
OFFLINE_AFTER_FAILURES="${OFFLINE_AFTER_FAILURES:-3}"
BATTERY_STATE_TOPIC="${BATTERY_STATE_TOPIC:-/battery_state}"

source "${ROS_SETUP}"
source "${WS_SETUP}"

exec ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py \
  start_rviz:=false \
  serial_port:="${SERIAL_PORT}" \
  serial_port_candidates:="${SERIAL_PORT_CANDIDATES}" \
  master_slave_id:="${SLAVE_ID}" \
  bus_mode:="${BUS_MODE}" \
  poll_hz:="${POLL_HZ}" \
  timeout_sec:="${TIMEOUT_SEC}" \
  read_retries:="${READ_RETRIES}" \
  offline_after_failures:="${OFFLINE_AFTER_FAILURES}" \
  battery_topic:="${BATTERY_STATE_TOPIC}"
