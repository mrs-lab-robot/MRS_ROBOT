"""Safe local/SSH command construction for the unified Isaac Lab worker."""

from __future__ import annotations

import json
import os
from pathlib import PurePosixPath
import re
import shlex

from .isaacsim_workflow import IsaacSimCommand


_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_USER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class IsaacLabWorkerCommandBuilder:
    """Build one-shot preflight or long-running worker commands."""

    DEFAULT_API_PORT = 24105

    @classmethod
    def build(
        cls,
        profile: dict,
        worker_config: dict,
        *,
        preflight_only: bool = False,
        api_port: int = DEFAULT_API_PORT,
    ) -> IsaacSimCommand:
        repo_root = str(profile.get("repo_root", "")).strip()
        python_path = str(
            profile.get("isaac_lab_python") or profile.get("arena_python_path", "")
        ).strip()
        if not cls._absolute(repo_root):
            raise ValueError("仿真仓库路径必须是目标机器上的绝对路径")
        if not cls._absolute(python_path):
            raise ValueError("Isaac Lab Python 必须是目标机器上的绝对路径")
        if not isinstance(worker_config, dict):
            raise ValueError("Worker 配置必须是 JSON 对象")
        configured_root = str(worker_config.get("simulation_repo_root", "")).strip()
        configured_python = str(worker_config.get("isaac_lab_python", "")).strip()
        if configured_root != repo_root or configured_python != python_path:
            raise ValueError("Worker 配置中的运行路径必须与当前机器配置一致")
        if not 1 <= int(api_port) <= 65535:
            raise ValueError("Worker API 端口必须在 1 到 65535 之间")
        if not profile.get("local", True):
            return cls._remote(
                profile,
                repo_root,
                python_path,
                worker_config,
                preflight_only=preflight_only,
                api_port=int(api_port),
            )
        return cls._local(
            repo_root,
            python_path,
            worker_config,
            preflight_only=preflight_only,
            api_port=int(api_port),
        )

    @classmethod
    def _local(
        cls,
        repo_root: str,
        python_path: str,
        worker_config: dict,
        *,
        preflight_only: bool,
        api_port: int,
    ) -> IsaacSimCommand:
        paths = cls._python_paths(repo_root)
        arguments = [
            f"PYTHONPATH={os.pathsep.join(paths)}",
            f"MRS_ROBOT_SIM_ROOT={repo_root}",
            python_path,
            "-m",
            "mrs_robot_lab.worker_cli",
            "--config-json",
            json.dumps(worker_config, ensure_ascii=False, separators=(",", ":")),
        ]
        if preflight_only:
            arguments.append("--preflight-only")
        else:
            arguments.extend(("--api-port", str(api_port)))
        return IsaacSimCommand("env", arguments)

    @classmethod
    def _remote(
        cls,
        profile: dict,
        repo_root: str,
        python_path: str,
        worker_config: dict,
        *,
        preflight_only: bool,
        api_port: int,
    ) -> IsaacSimCommand:
        host = str(profile.get("host", "")).strip()
        user = str(profile.get("user", "")).strip()
        if not _HOST_RE.fullmatch(host) or host.startswith("-"):
            raise ValueError("SSH 主机地址无效")
        if not _USER_RE.fullmatch(user):
            raise ValueError("SSH 用户名无效")
        try:
            port = int(profile.get("port", 22))
        except (TypeError, ValueError) as error:
            raise ValueError("SSH 端口无效") from error
        if not 1 <= port <= 65535:
            raise ValueError("SSH 端口必须在 1 到 65535 之间")

        config_json = json.dumps(
            worker_config, ensure_ascii=False, separators=(",", ":")
        )
        script_parts = [f"cd {shlex.quote(repo_root)}"]
        pythonpath = ":".join(cls._python_paths(repo_root))
        command = [
            "env",
            f"PYTHONPATH={pythonpath}",
            f"MRS_ROBOT_SIM_ROOT={repo_root}",
            python_path,
            "-m",
            "mrs_robot_lab.worker_cli",
            "--config-json",
            config_json,
        ]
        if preflight_only:
            command.append("--preflight-only")
        else:
            command.extend(("--api-port", str(api_port)))
        script_parts.append("exec " + shlex.join(command))

        arguments = ["-p", str(port), "-o", "ExitOnForwardFailure=yes"]
        key_path = str(profile.get("key_path", "")).strip()
        if key_path:
            if not cls._absolute(key_path):
                raise ValueError("SSH 私钥路径必须是启动端绝对路径")
            arguments.extend(("-i", key_path))
        if not preflight_only:
            arguments.extend(("-tt", "-L", f"127.0.0.1:{api_port}:127.0.0.1:{api_port}"))
        else:
            arguments.append("-T")
        remote_command = shlex.join(("bash", "-lc", " && ".join(script_parts)))
        arguments.extend((f"{user}@{host}", remote_command))
        return IsaacSimCommand("ssh", arguments)

    @staticmethod
    def _python_paths(repo_root: str) -> tuple[str, str, str]:
        root = PurePosixPath(repo_root)
        return (
            str(root / "isaaclab_ext" / "src"),
            str(
                root
                / "sim_runtime"
                / "ros2"
                / "openflex_isaac_sim"
                / "openflex_isaac_contract"
            ),
            str(root / "sim_runtime" / "teleoperation" / "src"),
        )

    @staticmethod
    def _absolute(value: str) -> bool:
        return bool(value) and PurePosixPath(value).is_absolute()
