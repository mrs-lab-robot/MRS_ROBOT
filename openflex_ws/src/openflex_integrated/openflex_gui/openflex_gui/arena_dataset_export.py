"""Build a local command that converts one Arena HDF5 episode to LeRobot."""

from __future__ import annotations

import os
import re
import shlex
import tempfile
import uuid
from pathlib import Path
from pathlib import PurePosixPath

from .isaacsim_workflow import IsaacSimCommand


_DATASET_ID_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,62})?$"
)


class ArenaDatasetExportCommandBuilder:
    """Validate paths and build a non-overwriting HDF5-to-LeRobot export command."""

    @classmethod
    def build(
        cls,
        *,
        arena_root: str,
        python_path: str,
        hdf5_python_path: str,
        source_hdf5: str,
        output_root: str,
        repo_id: str,
        fps: int,
        task: str,
    ) -> IsaacSimCommand:
        arena = Path(arena_root).expanduser().resolve(strict=True)
        python = Path(python_path).expanduser().resolve(strict=True)
        hdf5_python = Path(hdf5_python_path).expanduser().resolve(strict=True)
        source = Path(source_hdf5).expanduser().resolve(strict=True)
        output = Path(output_root).expanduser().resolve()
        script = arena / "scripts" / "export_arena_hdf5_to_lerobot.py"
        if not python.is_file() or not os.access(python, os.X_OK):
            raise ValueError(f"LeRobot Python does not exist or is not executable: {python}")
        if not hdf5_python.is_file() or not os.access(hdf5_python, os.X_OK):
            raise ValueError(f"Arena HDF5 Python does not exist or is not executable: {hdf5_python}")
        if not source.is_file() or source.suffix.lower() not in {".h5", ".hdf5"}:
            raise ValueError(f"Arena HDF5 episode does not exist: {source}")
        if not script.is_file():
            raise ValueError(f"Arena LeRobot exporter does not exist: {script}")
        if not _DATASET_ID_PATTERN.fullmatch(repo_id.strip()):
            raise ValueError("invalid LeRobot dataset ID")
        rate = int(fps)
        if not 1 <= rate <= 60:
            raise ValueError("LeRobot export FPS must be between 1 and 60")
        if not str(task).strip():
            raise ValueError("LeRobot task description cannot be empty")

        destination = output.joinpath(*repo_id.strip().split("/"))
        staging = Path(tempfile.gettempdir()) / f"mrs-arena-lerobot-{uuid.uuid4().hex}"
        shared_arguments = f"--fps {rate} --task {shlex.quote(task.strip())}"
        command_script = "\n".join((
            "set -e",
            f"test -x {shlex.quote(str(python))} || {{ echo 'LeRobot Python is not executable' >&2; exit 2; }}",
            f"test -x {shlex.quote(str(hdf5_python))} || {{ echo 'Arena HDF5 Python is not executable' >&2; exit 2; }}",
            f"test -f {shlex.quote(str(source))} || {{ echo 'Arena HDF5 episode is missing' >&2; exit 2; }}",
            f"test -f {shlex.quote(str(script))} || {{ echo 'Arena exporter script is missing' >&2; exit 2; }}",
            f"test ! -e {shlex.quote(str(destination))} || {{ echo 'Refusing to overwrite existing LeRobot dataset' >&2; exit 3; }}",
            f"staging_dir={shlex.quote(str(staging))}",
            "trap 'if test -d \"$staging_dir\"; then rm -rf -- \"$staging_dir\"; fi' EXIT",
            f"{shlex.quote(str(hdf5_python))} {shlex.quote(str(script))} "
            f"--source {shlex.quote(str(source))} --prepare-only "
            f"--prepared-output \"$staging_dir\" {shared_arguments}",
            f"{shlex.quote(str(python))} {shlex.quote(str(script))} "
            f"--prepared-dir \"$staging_dir\" "
            f"--output-root {shlex.quote(str(output))} "
            f"--repo-id {shlex.quote(repo_id.strip())} {shared_arguments}",
            f"test -f {shlex.quote(str(destination / 'meta' / 'info.json'))} "
            "|| { echo 'LeRobot dataset metadata was not created' >&2; exit 4; }",
        ))
        return IsaacSimCommand("/usr/bin/setsid", ["--wait", "/bin/bash", "-c", command_script])

    @classmethod
    def build_remote(
        cls,
        *,
        remote_profile: dict,
        arena_root: str,
        python_path: str,
        hdf5_python_path: str,
        source_hdf5: str,
        output_root: str,
        repo_id: str,
        fps: int,
        task: str,
    ) -> IsaacSimCommand:
        """Export on the Arena host without pulling HDF5 or datasets to the GUI host."""
        remote_paths = {
            "Arena 项目目录": arena_root,
            "LeRobot Python": python_path,
            "Arena HDF5 Python": hdf5_python_path,
            "HDF5 episode": source_hdf5,
            "LeRobot 输出目录": output_root,
        }
        for label, value in remote_paths.items():
            if not str(value).strip() or not PurePosixPath(str(value).strip()).is_absolute():
                raise ValueError(f"{label}必须填写远端绝对路径")
        root = PurePosixPath(arena_root.strip())
        python = python_path.strip()
        hdf5_python = hdf5_python_path.strip()
        source = PurePosixPath(source_hdf5.strip())
        output = PurePosixPath(output_root.strip())
        script = root / "scripts" / "export_arena_hdf5_to_lerobot.py"
        if source.suffix.lower() not in {".h5", ".hdf5"}:
            raise ValueError(f"Arena HDF5 episode does not exist: {source}")
        if not _DATASET_ID_PATTERN.fullmatch(repo_id.strip()):
            raise ValueError("invalid LeRobot dataset ID")
        rate = int(fps)
        if not 1 <= rate <= 60:
            raise ValueError("LeRobot export FPS must be between 1 and 60")
        if not str(task).strip():
            raise ValueError("LeRobot task description cannot be empty")

        host = str(remote_profile.get("host", "")).strip()
        user = str(remote_profile.get("user", "")).strip()
        port = int(remote_profile.get("port", 22))
        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
            raise ValueError("Arena SSH 主机地址格式无效")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\$?", user):
            raise ValueError("Arena SSH 用户名格式无效")
        if not 1 <= port <= 65535:
            raise ValueError("Arena SSH 端口必须在 1 到 65535 之间")
        key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
        destination = output.joinpath(*repo_id.strip().split("/"))
        staging = PurePosixPath("/tmp") / f"mrs-arena-lerobot-{uuid.uuid4().hex}"
        shared_arguments = f"--fps {rate} --task {shlex.quote(task.strip())}"
        script_lines = (
            "set -e",
            f"test -x {shlex.quote(python)} || {{ echo 'LeRobot Python is not executable' >&2; exit 2; }}",
            f"test -x {shlex.quote(hdf5_python)} || {{ echo 'Arena HDF5 Python is not executable' >&2; exit 2; }}",
            f"test -f {shlex.quote(str(source))} || {{ echo 'Arena HDF5 episode is missing' >&2; exit 2; }}",
            f"test -f {shlex.quote(str(script))} || {{ echo 'Arena exporter script is missing' >&2; exit 2; }}",
            f"test ! -e {shlex.quote(str(destination))} || {{ echo 'Refusing to overwrite existing LeRobot dataset' >&2; exit 3; }}",
            f"staging_dir={shlex.quote(str(staging))}",
            "trap 'if test -d \"$staging_dir\"; then rm -rf -- \"$staging_dir\"; fi' EXIT",
            f"{shlex.quote(hdf5_python)} {shlex.quote(str(script))} "
            f"--source {shlex.quote(str(source))} --prepare-only "
            f"--prepared-output \"$staging_dir\" {shared_arguments}",
            f"{shlex.quote(python)} {shlex.quote(str(script))} "
            f"--prepared-dir \"$staging_dir\" --output-root {shlex.quote(str(output))} "
            f"--repo-id {shlex.quote(repo_id.strip())} {shared_arguments}",
            f"test -f {shlex.quote(str(destination / 'meta' / 'info.json'))} "
            "|| { echo 'LeRobot dataset metadata was not created' >&2; exit 4; }",
        )
        command_script = "\n".join(script_lines)
        arguments = [
            "-p", str(port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-T",
        ]
        if key_path:
            arguments.extend(("-i", key_path))
        arguments.extend((f"{user}@{host}", f"bash -lc {shlex.quote(command_script)}"))
        return IsaacSimCommand("ssh", arguments)


__all__ = ["ArenaDatasetExportCommandBuilder"]
