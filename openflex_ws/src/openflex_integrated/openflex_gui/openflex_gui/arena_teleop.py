"""Build Arena VR capture commands for the existing MRS Robot desktop GUI."""

import ipaddress
import json
import os
import re
import shlex
from pathlib import Path, PurePosixPath

from .isaacsim_workflow import IsaacSimCommand


class ArenaTeleopCommandBuilder:
    """Commands for Arena Kit capture and the isolated ROS 2 VR relay."""

    @classmethod
    def build_preflight(
        cls,
        *,
        arena_root: str,
        python_path: str,
        remote_profile: dict | None = None,
    ) -> IsaacSimCommand:
        remote = remote_profile is not None
        if remote:
            if not PurePosixPath(arena_root.strip()).is_absolute():
                raise ValueError("远端 Arena 项目目录必须是绝对路径")
            if not PurePosixPath(python_path.strip()).is_absolute():
                raise ValueError("远端 Arena Python 必须是绝对路径")
        elif not Path(arena_root).expanduser().is_dir():
            raise ValueError(f"Arena 项目目录不存在：{arena_root}")

        root = shlex.quote(arena_root.strip())
        python = shlex.quote(python_path.strip())
        script = "\n".join((
            "set -e",
            f"cd {root}",
            'test -f scripts/teleop_vr_openflex.py || { echo "Arena VR 入口不存在" >&2; exit 6; }',
            'test -x scripts/run_native_isaac.sh || { echo "Arena 原生启动器不存在或不可执行" >&2; exit 6; }',
            f"test -x {python} || {{ echo 'Arena Python 不存在或不可执行' >&2; exit 2; }}",
            f"{python} -c 'import isaaclab.app; import isaaclab_arena; print(\"ARENA_PREFLIGHT_OK\")'",
        ))
        if not remote:
            return cls._local_command(script)

        host = str(remote_profile.get("host", "")).strip()
        user = str(remote_profile.get("user", "")).strip()
        port = int(remote_profile.get("port", 22))
        key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
        if not host or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\$?", user):
            raise ValueError("Arena SSH 主机和用户名必须填写")
        if not 1 <= port <= 65535:
            raise ValueError("Arena SSH 端口必须在 1 到 65535 之间")
        arguments = ["-p", str(port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-T"]
        if key_path:
            arguments.extend(("-i", key_path))
        arguments.extend((f"{user}@{host}", f"bash -lc {shlex.quote(script)}"))
        return IsaacSimCommand("ssh", arguments)

    @staticmethod
    def _local_command(script: str) -> IsaacSimCommand:
        return IsaacSimCommand(
            "/usr/bin/setsid",
            ["--wait", "/bin/bash", "-c", script],
        )

    @classmethod
    def build_arena_capture(
        cls,
        arena_root: str,
        device: str = "cuda:0",
        *,
        python_path: str | None = None,
        task_yaml_path: str | None = None,
        scene_yaml_path: str | None = None,
        enable_cameras: bool = False,
        camera_stream_port: int = 24104,
        synthetic_vr: bool = True,
        control_host: str = "127.0.0.1",
        control_port: int = 24105,
        record_image_hz: float = 15.0,
        headless: bool = False,
        enable_webrtc: bool = False,
        render_hz: int = 30,
        physics_hz: int = 120,
        record_dir: str | None = None,
        arena_client_address: str = "",
        remote_profile: dict | None = None,
        reset_randomization: dict | None = None,
        task_id: str | None = None,
        scene_id: str | None = None,
        random_seed: int | None = None,
        episodes: int = 1,
        session_metadata_path: str | None = None,
    ) -> IsaacSimCommand:
        if task_yaml_path and scene_yaml_path:
            raise ValueError("Arena 启动时只能选择任务 YAML 或仅场景 YAML 之一")
        if not 1 <= int(camera_stream_port) <= 65535:
            raise ValueError("Arena 相机流 UDP 端口必须在 1 到 65535 之间")
        if control_host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("Arena 采集控制 API 只能绑定本机回环地址")
        if not 1 <= int(control_port) <= 65535:
            raise ValueError("Arena 采集控制 API 端口必须在 1 到 65535 之间")
        if not 1.0 <= float(record_image_hz) <= 60.0:
            raise ValueError("Arena 图像采集频率必须在 1 到 60 Hz 之间")
        render_hz = int(render_hz)
        physics_hz = int(physics_hz)
        if not 1 <= render_hz <= 120:
            raise ValueError("Arena 渲染频率必须在 1 到 120 Hz 之间")
        if not 1 <= physics_hz <= 500:
            raise ValueError("Arena 物理频率必须在 1 到 500 Hz 之间")
        if render_hz > physics_hz:
            raise ValueError("Arena 渲染频率不能高于物理频率")
        if enable_webrtc and not headless:
            raise ValueError("WebRTC 串流只能在 Headless 模式下启动")
        destination = (record_dir or "outputs/datasets").strip()
        if not destination:
            raise ValueError("Arena HDF5 保存目录不能为空")
        if int(episodes) < 1:
            raise ValueError("Arena 回合数必须至少为 1")
        if random_seed is not None and int(random_seed) < 0:
            raise ValueError("Arena 随机种子必须是非负整数")
        if task_id and (task_yaml_path or scene_yaml_path):
            raise ValueError("Arena task_id 不能与 YAML 任务/场景同时使用")
        if remote_profile:
            if not PurePosixPath(arena_root.strip()).is_absolute():
                raise ValueError("远端 Arena 项目目录必须是远端绝对路径")
            if python_path and not PurePosixPath(python_path.strip()).is_absolute():
                raise ValueError("远端 Arena Python 必须是远端绝对路径")
        root = shlex.quote(arena_root.strip())
        device = shlex.quote(device.strip())
        command_host = "0.0.0.0" if remote_profile else "127.0.0.1"
        state_host = arena_client_address.strip() if remote_profile else "127.0.0.1"
        camera_stream_host = state_host
        if remote_profile:
            host = str(remote_profile.get("host", "")).strip()
            user = str(remote_profile.get("user", "")).strip()
            port = int(remote_profile.get("port", 22))
            key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
            if not host or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\$?", user):
                raise ValueError("Arena SSH 主机和用户名必须填写")
            if not 1 <= port <= 65535:
                raise ValueError("Arena SSH 端口必须在 1 到 65535 之间")
            if not destination.startswith("/"):
                raise ValueError("远端 Arena HDF5 保存目录必须是绝对路径")
        lines = [
            "set -e",
            f"cd {root}",
            'test -f scripts/teleop_vr_openflex.py || { echo "Arena VR 入口不存在" >&2; exit 6; }',
            f"mkdir -p {shlex.quote(destination)}",
        ]
        if python_path:
            lines.append(f"export MRS_ARENA_PYTHON={shlex.quote(python_path.strip())}")
        if enable_webrtc:
            display_mode_args = "--livestream 1 "
        elif headless:
            display_mode_args = "--headless "
        else:
            display_mode_args = "--viz kit "
        lines.append(
            "exec bash scripts/run_native_isaac.sh scripts/teleop_vr_openflex.py "
            + display_mode_args
            + f"--device {device} --record-dir {shlex.quote(destination)}"
            + f" --render-hz {render_hz} --physics-hz {physics_hz}"
            + (
                f" --enable_cameras --camera-stream-port {int(camera_stream_port)}"
                f" --camera-stream-hz {float(record_image_hz):g}"
                if enable_cameras
                else ""
            )
            + f" --command-host {command_host} --state-host {state_host}"
            + f" --camera-stream-host {camera_stream_host}"
            + f" --control-host {shlex.quote(control_host)} --control-port {int(control_port)}"
            + f" --record-image-hz {float(record_image_hz):g}"
            + (" --synthetic-vr" if synthetic_vr else "")
            + (
                f" --task-yaml {shlex.quote(task_yaml_path.strip())}"
                if task_yaml_path and task_yaml_path.strip()
                else ""
            )
            + (
                f" --scene-yaml {shlex.quote(scene_yaml_path.strip())}"
                if scene_yaml_path and scene_yaml_path.strip()
                else ""
            )
            + (
                f" --task-id {shlex.quote(task_id.strip())}"
                if task_id and task_id.strip()
                else ""
            )
            + (
                f" --scene-id {shlex.quote(scene_id.strip())}"
                if scene_id and scene_id.strip()
                else ""
            )
            + (f" --seed {int(random_seed)}" if random_seed is not None else "")
            + f" --episodes {int(episodes)}"
            + (
                f" --session-metadata {shlex.quote(session_metadata_path.strip())}"
                if session_metadata_path and session_metadata_path.strip()
                else ""
            )
            + (
                " --reset-randomization-json "
                + shlex.quote(json.dumps(reset_randomization, ensure_ascii=False, separators=(",", ":")))
                if reset_randomization
                else ""
            )
        )
        script = "\n".join(lines)
        if remote_profile:
            arguments = [
                "-p", str(int(remote_profile.get("port", 22))),
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
                "-tt", "-L", f"127.0.0.1:{int(control_port)}:127.0.0.1:{int(control_port)}",
            ]
            key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
            if key_path:
                arguments.extend(("-i", key_path))
            arguments.extend((
                f"{str(remote_profile['user']).strip()}@{str(remote_profile['host']).strip()}",
                f"bash -lc {shlex.quote(script)}",
            ))
            return IsaacSimCommand("ssh", arguments)
        return cls._local_command(script)

    @classmethod
    def build_ros_bridge(
        cls,
        arena_root: str,
        openflex_setup: str,
        *,
        ros_setup: str,
        ros_domain_id: int = 49,
        arena_host: str = "127.0.0.1",
        state_bind_host: str = "127.0.0.1",
        camera_bind_host: str = "127.0.0.1",
        remote_profile: dict | None = None,
    ) -> IsaacSimCommand:
        if not 0 <= int(ros_domain_id) <= 232:
            raise ValueError("ROS Domain ID 必须在 0 到 232 之间")
        for label, value in (
            ("Arena 主机", arena_host),
            ("VR 状态绑定地址", state_bind_host),
            ("相机流绑定地址", camera_bind_host),
        ):
            try:
                ipaddress.ip_address(str(value).strip())
            except ValueError as error:
                raise ValueError(f"{label}必须是有效 IP 地址") from error
        root = shlex.quote(arena_root.strip())
        arena_parent = Path(arena_root).expanduser().resolve().parent
        ros_package = shlex.quote(
            str(arena_parent / "sim_runtime" / "ros2" / "mrs_robot_arena_bridge")
        )
        ros_workspace = shlex.quote(str(arena_parent / "sim_runtime" / "ros2"))
        shared_protocol_path = shlex.quote(
            str(arena_parent / "sim_runtime" / "teleoperation" / "src")
        )
        ros_setup = shlex.quote(ros_setup.strip())
        openflex_setup = shlex.quote(openflex_setup.strip())
        script = "\n".join((
            "set -e",
            f'test -f {ros_setup} || {{ echo "ROS 2 setup.bash 不存在" >&2; exit 2; }}',
            f"source {ros_setup}",
            f'test -f {openflex_setup} || {{ echo "OpenFleX setup.bash 不存在" >&2; exit 2; }}',
            f"source {openflex_setup}",
            f"cd {root}",
            f'test -d {ros_package} || {{ echo "Arena ROS bridge 源码不存在" >&2; exit 6; }}',
            f"colcon build --base-paths {ros_package} "
            f"--build-base {ros_workspace}/build --install-base {ros_workspace}/install",
            f"source {ros_workspace}/install/setup.bash",
            f'export PYTHONPATH={shared_protocol_path}:"${{PYTHONPATH:-}}"',
            f"export ROS_DOMAIN_ID={int(ros_domain_id)}",
            "export ROS_LOCALHOST_ONLY=1",
            "exec ros2 launch mrs_robot_arena_bridge arena_vr_teleop.launch.py "
            f"arena_host:={shlex.quote(str(arena_host).strip())} "
            f"state_bind_host:={shlex.quote(str(state_bind_host).strip())} "
            f"camera_bind_host:={shlex.quote(str(camera_bind_host).strip())}",
        ))
        if remote_profile:
            host = str(remote_profile.get("host", "")).strip()
            user = str(remote_profile.get("user", "")).strip()
            port = int(remote_profile.get("port", 22))
            key_path = os.path.expanduser(str(remote_profile.get("key_path", "")).strip())
            if not host or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\$?", user):
                raise ValueError("Arena SSH 主机和用户名必须填写")
            arguments = [
                "-p", str(port),
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
                "-tt",
            ]
            if key_path:
                arguments.extend(("-i", key_path))
            arguments.extend((
                f"{user}@{host}",
                f"bash -lc {shlex.quote(script)}",
            ))
            return IsaacSimCommand("ssh", arguments)
        return cls._local_command(script)
