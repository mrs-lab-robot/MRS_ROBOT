"""Build first-party Arena policy evaluation commands."""

from __future__ import annotations

import os
import shlex
from pathlib import Path, PurePosixPath

from .isaacsim_workflow import IsaacSimCommand


OPENFLEX_BATCH_TASKS = (
    ("openflex_dual_arm_box_transport", "OpenFlex 双臂搬箱"),
    ("openflex_pick_cube", "OpenFlex 抓取方块"),
    ("openflex_navigation_to_goal", "OpenFlex 导航到目标"),
)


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


class BatchEvaluationCommandBuilder:
    @staticmethod
    def _ssh_arguments(remote_profile: dict) -> tuple[list[str], list[str], str]:
        host = str(remote_profile.get("host", "")).strip()
        user = str(remote_profile.get("user", "")).strip()
        port = str(int(remote_profile.get("port", 22)))
        target = f"{user}@{host}"
        key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
        ssh = ["ssh", "-p", port, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-T"]
        scp = ["scp", "-P", port, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
        if key_path:
            ssh.extend(("-i", key_path))
            scp.extend(("-i", key_path))
        return ssh, scp, target

    @classmethod
    def build(
        cls,
        *,
        script_path: str,
        config_path: str,
        result_dir: str,
        run_id: str,
        result_path: str,
        python_path: str = "",
        remote_profile: dict | None = None,
    ) -> IsaacSimCommand:
        script_path = str(Path(script_path).expanduser().resolve())
        config_path = str(Path(config_path).expanduser().resolve())
        if not remote_profile:
            local_result_dir = Path(result_dir).expanduser().resolve()
            local_result = Path(result_path).expanduser().resolve()
            command = (
                "set -e\n"
                + f"export MRS_ARENA_PYTHON={shlex.quote(python_path.strip())}\n"
                + f"export MRS_BATCH_EVAL_PYTHON={shlex.quote(python_path.strip())}\n"
                + f"bash {shlex.quote(script_path)} --config {shlex.quote(config_path)}\n"
                + f"mkdir -p {shlex.quote(str(local_result.parent))}\n"
                + f"cp -- {shlex.quote(str(local_result_dir / run_id / 'batch_eval.json'))} "
                + shlex.quote(str(local_result))
            )
            return ArenaEvaluationCommandBuilder._local_command(command)

        if not PurePosixPath(result_dir.strip()).is_absolute():
            raise ValueError("远端 batch 评测结果目录必须是绝对路径")
        if not PurePosixPath(result_path.strip()).is_absolute():
            raise ValueError("本机 batch 汇总 JSON 路径必须是绝对路径")
        ssh, scp, target = cls._ssh_arguments(remote_profile)
        stage_dir = PurePosixPath(result_dir.strip()) / ".batch_eval_stage"
        remote_config = stage_dir / f"eval-{run_id}.yaml"
        remote_summary = PurePosixPath(result_dir.strip()) / run_id / "batch_eval.json"
        local_result = Path(result_path).expanduser().resolve()
        remote_python = str(python_path).strip()
        remote_lines = [f"mkdir -p {shlex.quote(str(stage_dir))}"]
        remote_lines.append(
            " ".join((
                shlex.join(ssh + [target, f"bash -lc {shlex.quote(remote_lines[0])}"]),
                "&&",
                shlex.join(scp + [config_path, f"{target}:{remote_config}"]),
            ))
        )
        remote_eval = (
            f"export PATH={shlex.quote(str(PurePosixPath(remote_python).parent))}:\"$PATH\"; "
            f"export MRS_ARENA_PYTHON={shlex.quote(remote_python)}; "
            f"export MRS_BATCH_EVAL_PYTHON={shlex.quote(remote_python)}; "
            f"bash -s -- --config {shlex.quote(str(remote_config))}"
        )
        launch = shlex.join(ssh + [target, f"bash -lc {shlex.quote(remote_eval)}"])
        local_result.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "set -e",
            remote_lines[-1],
            f"{launch} < {shlex.quote(script_path)}",
            shlex.join(scp + [f"{target}:{remote_summary}", str(local_result)]),
        ]
        return ArenaEvaluationCommandBuilder._local_command("\n".join(lines))
