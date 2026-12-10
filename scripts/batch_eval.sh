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

if [[ -z "$CONFIG_FILE" || ! -r "$CONFIG_FILE" ]]; then
    echo "用法：bash scripts/batch_eval.sh --config <eval.yaml> [--dry-run]" >&2
    exit 1
fi

batch_python="${MRS_BATCH_EVAL_PYTHON:-${MRS_ARENA_PYTHON:-python3}}"
"$batch_python" - "$CONFIG_FILE" "$DRY_RUN" <<'PYEND'
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import yaml

config_path = Path(sys.argv[1]).expanduser()
if not str(config_path).startswith("/dev/fd/"):
    config_path = config_path.resolve()
dry_run = bool(sys.argv[2])
config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
arena_root = Path(config["arena_root"]).expanduser().resolve()
registry_path = arena_root / "src/mrs_arena/environments/openflex_task_registry.py"
registry = ast.parse(registry_path.read_text(encoding="utf-8"))
legal_tasks = {}
for node in ast.walk(registry):
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        continue
    if node.func.id != "OpenFlexTaskProfile":
        continue
    values = {
        keyword.arg: ast.literal_eval(keyword.value)
        for keyword in node.keywords
        if keyword.arg in {"task_id", "scene_id", "display_name"}
    }
    if "task_id" in values:
        legal_tasks[values["task_id"]] = values

tasks = config["tasks"]
invalid_tasks = sorted(set(tasks) - set(legal_tasks))
if invalid_tasks:
    legal = ", ".join(sorted(legal_tasks))
    raise SystemExit(f"非法 task_id：{', '.join(invalid_tasks)}；合法清单：{legal}")

workers = config["workers"]
if len(workers) != 1:
    raise SystemExit("MVP batch 评测要求 workers 恰好配置一台机器和一张 GPU")
worker = workers[0]
gpu_id = str(config["gpu_id"])
run_id = config.get("run_id") or (
    datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
)
run_dir = Path(config["result_dir"]).expanduser().resolve() / run_id
summary_path = run_dir / "batch_eval.json"
python_path = str(config.get("python_path", "")).strip()
device = str(config.get("device", "cuda:0"))
jobs = []
for checkpoint in config["checkpoints"]:
    for task_id in tasks:
        result_path = run_dir / f"job_{len(jobs) + 1:03d}_{task_id}.json"
        command = [
            "bash", "scripts/run_native_isaac.sh", "scripts/evaluate_arena_openflex.py",
            "--task-id", task_id,
            "--checkpoint", str(checkpoint),
            "--num-episodes", str(int(config["episodes_per_job"])),
            "--seed-start", str(int(config["seed_start"])),
            "--result-path", str(result_path),
            "--device", device,
            "--headless",
        ]
        jobs.append({
            "task_id": task_id,
            "scene_id": legal_tasks[task_id].get("scene_id"),
            "checkpoint": str(checkpoint),
            "result_path": str(result_path),
            "command": command,
        })

if dry_run:
    print("BATCH_EVAL_DRY_RUN " + json.dumps({
        "run_id": run_id,
        "gpu_id": gpu_id,
        "worker": worker,
        "summary_path": str(summary_path),
        "jobs": jobs,
    }, ensure_ascii=False))
    sys.exit(0)

run_dir.mkdir(parents=True, exist_ok=False)
(run_dir / "eval.yaml").write_text(
    yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8"
)
environment = os.environ.copy()
environment["CUDA_VISIBLE_DEVICES"] = gpu_id
if python_path:
    environment["MRS_ARENA_PYTHON"] = python_path

completed_jobs = []
for job in jobs:
    subprocess.run(job["command"], cwd=arena_root, env=environment, check=True)
    evaluation = json.loads(Path(job["result_path"]).read_text(encoding="utf-8"))
    completed_jobs.append({
        **evaluation,
        "success_count": sum(bool(episode["success"]) for episode in evaluation["episodes"]),
    })

result = {
    "run_id": run_id,
    "config": config,
    "jobs": completed_jobs,
}
summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"BATCH_EVALUATION_RESULT {summary_path}", flush=True)
PYEND
