#!/usr/bin/env bash

set -euo pipefail

CONFIG_FILE=""
DRY_RUN=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --config)
            CONFIG_FILE="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        *)
            echo "未知参数：$1" >&2
            exit 1
            ;;
    esac
done

if [[ -z "$CONFIG_FILE" || ! -f "$CONFIG_FILE" ]]; then
    echo "用法：bash scripts/start_training.sh --config <training.yaml> [--dry-run]" >&2
    exit 1
fi

PACKAGE_ROOT="$(cd "$(dirname "$0")/../openflex_ws/src/openflex_integrated/openflex_gui" && pwd)"
PYTHONPATH="$PACKAGE_ROOT${PYTHONPATH:+:$PYTHONPATH}" python3 - "$CONFIG_FILE" "$DRY_RUN" <<'PYEND'
import os
import shlex
import sys

import yaml

from openflex_gui.training_workflow import TrainingCommandBuilder, TrainingConfig

with open(sys.argv[1], encoding="utf-8") as stream:
    config = yaml.safe_load(stream)
action = config["action"]
server = config["server"]
if action == "environment_check":
    spec = TrainingCommandBuilder.build_environment_check(
        server, config.get("local_environment", "")
    )
elif action == "train":
    profile = config.get("machine_profile", server.get("machine_profile", server))
    spec = TrainingCommandBuilder.build_training(
        server,
        config.get("local_environment", ""),
        TrainingConfig(**config["training"]),
        machine_profile=profile,
        runmon_task_name=config.get("runmon_task_name", ""),
        gpu_id=config.get("gpu_id", profile.get("gpu_id", "")),
    )
elif action == "upload":
    if config.get("dataset_is_remote", False):
        spec = TrainingCommandBuilder.build_remote_transfer(
            config["source_server"],
            config.get("destination_server", server),
            config.get("source_dataset_path") or config.get("dataset_path", ""),
            config["dataset_repo_id"],
            destination_dataset_path=config.get(
                "destination_dataset_path", config.get("target_path", "")
            ),
        )
    else:
        spec = TrainingCommandBuilder.build_upload(
            server,
            config["dataset_path"],
            config["dataset_repo_id"],
            dataset_is_remote=False,
        )
elif action == "download":
    spec = TrainingCommandBuilder.build_download(
        server, config["remote_path"], config["local_destination"]
    )

program = spec.program
arguments = list(spec.arguments)
if program == "/usr/bin/setsid":
    program = arguments.pop(0)

if sys.argv[2]:
    print(f"remote: {str(spec.remote).lower()}")
    print(f"command: {shlex.join([program, *arguments])}")
else:
    os.execvp(program, [program, *arguments])
PYEND
