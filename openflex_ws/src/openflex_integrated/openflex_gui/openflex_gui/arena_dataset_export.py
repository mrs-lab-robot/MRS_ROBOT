"""HDF5 inventory and append-only LeRobot conversion commands."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path, PurePosixPath

from .isaacsim_workflow import IsaacSimCommand


_DATASET_ID_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,62})?$"
)
_LIST_HDF5_SCRIPT = """
import glob, json, os, sys, h5py
root = sys.argv[1]
paths = sorted(set(glob.glob(os.path.join(root, '*.h5')) + glob.glob(os.path.join(root, '*.hdf5'))))
episodes = []
for path in paths:
    with h5py.File(path, 'r') as episode:
        times = episode['sim_time_ns'][:]
        duration = (int(times[-1]) - int(times[0])) / 1e9 if len(times) > 1 else 0.0
        has_mimic = 'mimic_annotation' in episode
        episodes.append({'name': os.path.basename(path), 'steps': len(times), 'duration': duration, 'size': os.path.getsize(path), 'mimic_annotation': bool(has_mimic)})
print(json.dumps(episodes))
""".strip()


class ArenaDatasetExportCommandBuilder:
    @staticmethod
    def list_hdf5_episodes(machine_profile: dict, source_directory: str) -> list[dict]:
        python = str(machine_profile.get("arena_python_path", "")).strip()
        if not python:
            raise ValueError("执行机器配置缺少 Arena HDF5 Python 路径")
        source = str(source_directory).strip()
        if not source:
            raise ValueError("请选择 HDF5 数据集目录")

        if machine_profile.get("local", True):
            python_path = Path(python).expanduser().resolve(strict=True)
            directory = Path(source).expanduser().resolve(strict=True)
            result = subprocess.run(
                [str(python_path), "-c", _LIST_HDF5_SCRIPT, str(directory)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        else:
            profile = machine_profile
            host = str(profile.get("host", "")).strip()
            user = str(profile.get("user", "")).strip()
            port = int(profile.get("port", 22))
            if not host or not user or not 1 <= port <= 65535:
                raise ValueError("执行机器 SSH 配置不完整")
            remote_script = (
                f"{shlex.quote(python)} -c {shlex.quote(_LIST_HDF5_SCRIPT)} "
                f"{shlex.quote(source)}"
            )
            arguments = [
                "ssh", "-p", str(port), "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=8", "-T",
            ]
            key_path = str(profile.get("key_path", "")).strip()
            if key_path:
                arguments.extend(("-i", str(Path(key_path).expanduser())))
            arguments.extend((f"{user}@{host}", f"bash -lc {shlex.quote(remote_script)}"))
            result = subprocess.run(
                arguments, capture_output=True, text=True, timeout=45, check=False
            )

        if result.returncode:
            detail = (result.stderr or result.stdout or "HDF5 扫描失败").strip()
            raise RuntimeError(detail[-2000:])
        episodes = json.loads(result.stdout.strip())
        return episodes

    @classmethod
    def build_append_batch(
        cls,
        *,
        machine_profile: dict,
        source_directory: str,
        source_names: tuple[str, ...],
        output_root: str,
        repo_id: str,
        fps: int,
        task: str,
        state_dim: int,
    ) -> IsaacSimCommand:
        if not source_names:
            raise ValueError("请至少勾选一个 HDF5 episode")
        if not _DATASET_ID_PATTERN.fullmatch(repo_id.strip()):
            raise ValueError("LeRobot repo_id 格式无效")
        if not 1 <= int(fps) <= 60:
            raise ValueError("LeRobot FPS 必须在 1 到 60 之间")
        if int(state_dim) not in (19, 25):
            raise ValueError("Schema 必须为 19 维或 25 维")
        if not task.strip():
            raise ValueError("LeRobot task 描述不能为空")

        remote = not bool(machine_profile.get("local", True))
        arena_root = str(machine_profile.get("arena_repo_root", "")).strip()
        hdf5_python = str(machine_profile.get("arena_python_path", "")).strip()
        lerobot_python = str(machine_profile.get("lerobot_python", "")).strip()
        if not arena_root or not hdf5_python or not lerobot_python or not output_root.strip():
            raise ValueError("执行机器需配置 Arena 项目、HDF5 Python、LeRobot Python 和数据集根目录")

        if remote:
            root = PurePosixPath(arena_root)
            source_root = PurePosixPath(source_directory)
            output = PurePosixPath(output_root)
            sources = [source_root / name for name in source_names]
            if not root.is_absolute() or not source_root.is_absolute() or not output.is_absolute():
                raise ValueError("远程 Arena、HDF5 和 LeRobot 路径必须是绝对路径")
            script = root / "scripts" / "export_arena_hdf5_to_lerobot.py"
            hdf5_python_arg = hdf5_python
            lerobot_python_arg = lerobot_python
            output_arg = str(output)
        else:
            root = Path(arena_root).expanduser().resolve(strict=True)
            source_root = Path(source_directory).expanduser().resolve(strict=True)
            output = Path(output_root).expanduser().resolve()
            sources = [(source_root / name).resolve(strict=True) for name in source_names]
            script = root / "scripts" / "export_arena_hdf5_to_lerobot.py"
            hdf5_python_path = Path(hdf5_python).expanduser().resolve(strict=True)
            lerobot_python_path = Path(lerobot_python).expanduser().resolve(strict=True)
            if not hdf5_python_path.is_file() or not os.access(hdf5_python_path, os.X_OK):
                raise ValueError("Arena HDF5 Python 不存在或不可执行")
            if not lerobot_python_path.is_file() or not os.access(lerobot_python_path, os.X_OK):
                raise ValueError("LeRobot Python 不存在或不可执行")
            if any(not path.is_file() or path.suffix.lower() not in {".h5", ".hdf5"} for path in sources):
                raise ValueError("所选 HDF5 episode 已不存在或格式不受支持")
            if not script.is_file():
                raise ValueError(f"Arena LeRobot 转换脚本不存在：{script}")
            hdf5_python_arg = str(hdf5_python_path)
            lerobot_python_arg = str(lerobot_python_path)
            output_arg = str(output)

        lines = [
            "set -e",
            f"test -f {shlex.quote(str(script))} || {{ echo 'Arena LeRobot 转换脚本不存在' >&2; exit 2; }}",
            f"staging_root=$(mktemp -d -t mrs-hdf5-lerobot.XXXXXX)",
            "trap 'rm -rf -- \"$staging_root\"' EXIT",
        ]
        for index, source in enumerate(sources, start=1):
            name = source.name
            staging = f"$staging_root/episode_{index:04d}"
            common = (
                f"--fps {int(fps)} --state-dim {int(state_dim)} "
                f"--task {shlex.quote(task.strip())}"
            )
            lines.extend((
                f"echo 'HDF5_TO_LEROBOT_PROGRESS {index}/{len(sources)} {name}'",
                f"{shlex.quote(hdf5_python_arg)} {shlex.quote(str(script))} "
                f"--source {shlex.quote(str(source))} --prepare-only "
                f"--prepared-output {staging} {common}",
                f"{shlex.quote(lerobot_python_arg)} {shlex.quote(str(script))} "
                f"--prepared-dir {staging} --append-prepared "
                f"--output-root {shlex.quote(output_arg)} "
                f"--repo-id {shlex.quote(repo_id.strip())} {common}",
                f"echo 'HDF5_TO_LEROBOT_DONE {index}/{len(sources)} {name}'",
            ))
        destination = PurePosixPath(output_arg).joinpath(*repo_id.strip().split("/"))
        lines.append(
            f"test -f {shlex.quote(str(destination / 'meta' / 'info.json'))} "
            "|| { echo 'LeRobot meta/info.json 未生成' >&2; exit 4; }"
        )
        command_script = "\n".join(lines)

        if not remote:
            return IsaacSimCommand(
                "/usr/bin/setsid", ["--wait", "/bin/bash", "-c", command_script]
            )

        host = str(machine_profile.get("host", "")).strip()
        user = str(machine_profile.get("user", "")).strip()
        port = int(machine_profile.get("port", 22))
        if not host or not user or not 1 <= port <= 65535:
            raise ValueError("执行机器 SSH 配置不完整")
        arguments = ["-p", str(port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-T"]
        key_path = str(machine_profile.get("key_path", "")).strip()
        if key_path:
            arguments.extend(("-i", str(Path(key_path).expanduser())))
        arguments.extend((f"{user}@{host}", f"bash -lc {shlex.quote(command_script)}"))
        return IsaacSimCommand("ssh", arguments)


__all__ = ["ArenaDatasetExportCommandBuilder"]
