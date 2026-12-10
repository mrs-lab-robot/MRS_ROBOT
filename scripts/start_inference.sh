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
    echo "用法：bash scripts/start_inference.sh --config <inference.yaml> [--dry-run]" >&2
    exit 1
fi

PACKAGE_ROOT="$(cd "$(dirname "$0")/../openflex_ws/src/openflex_integrated/openflex_gui" && pwd)"
PYTHONPATH="$PACKAGE_ROOT${PYTHONPATH:+:$PYTHONPATH}" python3 - "$CONFIG_FILE" "$DRY_RUN" <<'PYEND'
import json
import os
import shlex
import sys

import yaml

with open(sys.argv[1], encoding="utf-8") as stream:
    config = yaml.safe_load(stream)
if sys.argv[2]:
    print(f"action: {config['action']}")
    print("config: " + json.dumps(config, ensure_ascii=False, sort_keys=True))
    sys.exit(0)

from openflex_gui.arena_evaluation import (
    ArenaEvaluationCommandBuilder,
    BatchEvaluationCommandBuilder,
)
from openflex_gui.isaacsim_workflow import IsaacSimConfig
from openflex_gui.simulation_tasks import (
    SimulationTaskCommandBuilder,
    SimulationTaskConfig,
)

if config["action"] == "arena_evaluation":
    spec = ArenaEvaluationCommandBuilder.build(
        arena_root=config["arena_root"],
        python_path=config.get("python_path"),
        task_id=config["task_id"],
        checkpoint=config["checkpoint"],
        episodes=config["episodes"],
        seed_start=config["seed_start"],
        result_path=config["result_path"],
        device=config["device"],
        remote_profile=config.get("remote_profile"),
    )
elif config["action"] == "arena_batch_evaluation":
    spec = BatchEvaluationCommandBuilder.build(
        script_path=config["batch_script_path"],
        config_path=config["eval_config_path"],
        result_dir=config["result_dir"],
        run_id=config["run_id"],
        result_path=config["result_path"],
        python_path=config.get("python_path", ""),
        remote_profile=config.get("remote_profile"),
    )
else:
    task_data = dict(config["task_config"])
    task_data["simulation"] = IsaacSimConfig(**task_data["simulation"])
    task_config = SimulationTaskConfig(**task_data)
    inference = dict(config["inference"])
    if config["action"] == "simulation_inference":
        spec = SimulationTaskCommandBuilder.build_inference(task_config, **inference)
    else:
        prepared_config_path = inference.pop("prepared_config_path", "")
        spec = SimulationTaskCommandBuilder.build_real_inference(
            task_config, **inference, prepared_config_path=prepared_config_path
        )

program = spec.program
arguments = list(spec.arguments)
if program == "/usr/bin/setsid":
    if arguments[0] == "--wait":
        arguments.pop(0)
    program = arguments.pop(0)
os.execvp(program, [program, *arguments])
PYEND
