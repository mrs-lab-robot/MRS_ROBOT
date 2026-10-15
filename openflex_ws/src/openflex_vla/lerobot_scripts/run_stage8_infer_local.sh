#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${MODEL_PATH:-}" ]]; then
  printf 'MODEL_PATH is required; set it to the pretrained_model directory.\n' >&2
  exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OPENFLEX_WS="${OPENFLEX_WS:-$(cd -- "${SCRIPT_DIR}/../../.." && pwd)}"
SCHEMA_CONFIG="${SCHEMA_CONFIG:-${OPENFLEX_WS}/src/openflex_vla/config/schemas/chassis_lio_act_vel.yaml}"
CAMERA_CONFIG="${CAMERA_CONFIG:-${OPENFLEX_WS}/src/openflex_vla/config/cameras/cameras_config.yaml}"
DATASET_REPO_ID="${DATASET_REPO_ID:-local/eval_openflex}"
TASK_DESCRIPTION="${TASK_DESCRIPTION:-OpenFlex policy evaluation}"

cd "${OPENFLEX_WS}"
source install/setup.bash

exec ./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex.py \
  --schema_config="${SCHEMA_CONFIG}" \
  --camera_config="${CAMERA_CONFIG}" \
  --model_path="${MODEL_PATH}" \
  --dataset_repo_id="${DATASET_REPO_ID}" \
  --task "${TASK_DESCRIPTION}" \
  --fps 15 \
  --episode_time_s 120 \
  --num_episodes 1
