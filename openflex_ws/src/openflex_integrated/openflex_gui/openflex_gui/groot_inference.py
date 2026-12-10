"""Command builder for GR00T N1.6 inference on the local machine."""

from __future__ import annotations

from pathlib import PurePosixPath
import shlex

from .isaacsim_workflow import IsaacSimCommand


class GrootInferenceCommandBuilder:
    @staticmethod
    def _groot_python(lerobot_python: str) -> str:
        python_path = str(lerobot_python or "").strip()
        marker = "/envs/"
        if marker in python_path and "/bin/python" in python_path:
            prefix, rest = python_path.split(marker, 1)
            suffix = rest[rest.find("/bin/python"):]
            return f"{prefix}{marker}gr00t16{suffix}"
        return python_path

    @classmethod
    def build(cls, config: dict, config_path: str) -> IsaacSimCommand:
        task = config.get("task_config") or {}
        profile = config.get("machine_profile") or {}
        workspace = str(task.get("vla_workspace") or profile.get("vla_workspace") or "").strip()
        if not workspace:
            raise ValueError("GR00T 推理需要 VLA 工作区路径")
        python_path = cls._groot_python(task.get("lerobot_python") or profile.get("lerobot_python", ""))
        if not python_path:
            raise ValueError("GR00T 推理需要本地 Python 路径")
        script = str(PurePosixPath(workspace) / "src" / "openflex_vla" / "lerobot_scripts" / "groot-infer-openflex.py")
        simulation = task.get("simulation") or {}
        ros_setup = str(simulation.get("ros_setup") or profile.get("ros_setup") or "").strip()
        underlay = str(
            simulation.get("underlay_setup")
            or profile.get("underlay_setup")
            or str(PurePosixPath(workspace) / "install" / "setup.bash")
        ).strip()
        src = str(PurePosixPath(workspace) / "src" / "openflex_vla")
        shell = "\n".join((
            "set -e",
            f"test -f {shlex.quote(ros_setup)} || {{ echo 'ROS setup.bash 不存在' >&2; exit 2; }}",
            f"source {shlex.quote(ros_setup)}",
            f"test -f {shlex.quote(underlay)} || {{ echo 'OpenFlex 工作区 setup.bash 不存在' >&2; exit 6; }}",
            f"source {shlex.quote(underlay)}",
            f"export PYTHONPATH={shlex.quote(src + '/lerobot_robot_openflex_follower_ros2:' + src + '/lerobot_teleoperator_openflex_leader_ros2:' + src + '/openarmx_lerobot')}${{PYTHONPATH:+:$PYTHONPATH}}",
            f"cd {shlex.quote(workspace)}",
            f"exec {shlex.quote(python_path)} {shlex.quote(script)} --config {shlex.quote(config_path)}",
        ))
        return IsaacSimCommand("/usr/bin/setsid", ["--wait", "/bin/bash", "-lc", shell])
