"""Build first-party Arena policy evaluation commands."""

from __future__ import annotations

import os
import shlex
from pathlib import Path, PurePosixPath

from .isaacsim_workflow import IsaacSimCommand


class ArenaEvaluationCommandBuilder:
    @staticmethod
    def _local_command(script: str) -> IsaacSimCommand:
        return IsaacSimCommand("/usr/bin/setsid", ["--wait", "/bin/bash", "-c", script])

    @classmethod
    def build(
        cls,
        *,
        arena_root: str,
        task_id: str,
        checkpoint: str,
        episodes: int = 10,
        seed_start: int = 1000,
        result_path: str = "outputs/evaluations/arena_eval.json",
        device: str = "cuda:0",
        python_path: str | None = None,
        remote_profile: dict | None = None,
    ) -> IsaacSimCommand:
        if not task_id.strip():
            raise ValueError("Arena 评测任务不能为空")
        if not checkpoint.strip():
            raise ValueError("Arena 评测 checkpoint 不能为空")
        if int(episodes) < 1:
            raise ValueError("Arena 评测回合数必须至少为 1")
        if int(seed_start) < 0:
            raise ValueError("Arena 评测起始种子必须是非负整数")
        if remote_profile:
            if not PurePosixPath(arena_root.strip()).is_absolute():
                raise ValueError("远端 Arena 项目目录必须是绝对路径")
            if not PurePosixPath(checkpoint.strip()).is_absolute():
                raise ValueError("远端 checkpoint 必须是绝对路径")
            if not PurePosixPath(result_path.strip()).is_absolute():
                raise ValueError("远端评测结果路径必须是绝对路径")
        root = shlex.quote(arena_root.strip())
        lines = [
            "set -e",
            f"cd {root}",
            'test -f scripts/evaluate_arena_openflex.py || { echo "Arena evaluator 不存在" >&2; exit 6; }',
            f"mkdir -p {shlex.quote(str(PurePosixPath(result_path).parent))}",
        ]
        if python_path:
            lines.append(f"export MRS_ARENA_PYTHON={shlex.quote(python_path.strip())}")
        command = (
            "exec bash scripts/run_native_isaac.sh scripts/evaluate_arena_openflex.py "
            f"--task-id {shlex.quote(task_id.strip())} "
            f"--checkpoint {shlex.quote(checkpoint.strip())} "
            f"--num-episodes {int(episodes)} "
            f"--seed-start {int(seed_start)} "
            f"--result-path {shlex.quote(result_path.strip())} "
            f"--device {shlex.quote(device.strip())} --headless"
        )
        lines.append(command)
        script = "\n".join(lines)
        if not remote_profile:
            return cls._local_command(script)
        host = str(remote_profile.get("host", "")).strip()
        user = str(remote_profile.get("user", "")).strip()
        arguments = ["-p", str(int(remote_profile.get("port", 22))), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-T"]
        key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
        if key_path:
            arguments.extend(("-i", key_path))
        arguments.extend((f"{user}@{host}", f"bash -lc {shlex.quote(script)}"))
        return IsaacSimCommand("ssh", arguments)
