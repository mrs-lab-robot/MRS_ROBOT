"""Build safe commands for LeRobot tasks running beside an Isaac Sim graph."""

from dataclasses import dataclass
import base64
import json
import os
from pathlib import PurePosixPath
import re
import signal
import shlex
import time

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from .isaacsim_workflow import (
    FORCE_STOP_TIMEOUT_MS,
    IsaacSimCommand,
    IsaacSimCommandBuilder,
    IsaacSimConfig,
)


_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_SIMULATION_TARGET_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_RECORDER_PID_RE = re.compile(r"^[1-9][0-9]{0,6}$")
_EPISODE_SIGNAL_NAMES = {
    signal.SIGUSR1: "USR1",
    signal.SIGUSR2: "USR2",
    signal.SIGINT: "INT",
}

# Minimum seconds between a local Kit exit and the next local Kit launch; the
# GPU releases the old Vulkan device asynchronously after the process exits.
GPU_RELAUNCH_COOLDOWN_S = 12.0
_CAMERA_TOPICS = tuple(
    f"/cam_{name}/color/image" for name in ("base", "head", "left", "right")
)
_VIDEO_CAMERAS = (
    ("head", "vr_video_head", "/cam_head/color/image", 5600),
    ("left", "vr_video_left", "/cam_left/color/image", 5601),
    ("right", "vr_video_right", "/cam_right/color/image", 5602),
    ("base", "vr_video_base", "/cam_base/color/image", 5603),
)
_RECORD_ACTION_TOPICS = (
    "/left_forward_position_controller/commands",
    "/right_forward_position_controller/commands",
    "/head_forward_position_controller/commands",
    "/lift_manual_position_controller/action_position",
    "/cmd_vel",
)
_RECORD_TOPICS = (
    "/joint_states",
    "/fastlio2/lio_odom",
    *_CAMERA_TOPICS,
    *_RECORD_ACTION_TOPICS,
)
_VR_POSE_TOPICS = (
    "/pico_left_controller/pose",
    "/pico_right_controller/pose",
)
_RECORD_LIVE_TOPICS = (
    "/joint_states",
    "/fastlio2/lio_odom",
    *_CAMERA_TOPICS,
    *_VR_POSE_TOPICS,
    *_RECORD_ACTION_TOPICS,
)
_INFERENCE_TOPICS = ("/joint_states", "/fastlio2/lio_odom", *_CAMERA_TOPICS)
_LEROBOT_IMPORT_PROBE = 'import torch, lerobot; print("LeRobot dependencies OK")'


@dataclass(frozen=True)
class SimulationTaskConfig:
    """Paths and SSH target for recording/inference on the active sim host."""

    simulation: IsaacSimConfig
    vla_workspace: str
    lerobot_python: str
    dataset_root: str
    lerobot_pythonpath: str = ""


class SimulationTaskCommandBuilder:
    """Create remote/local LeRobot commands that share Isaac Sim's ROS domain."""

    @staticmethod
    def map_vla_workspace_path(path: str, vla_workspace: str) -> str:
        """Map a local openflex_vla source/config path to its remote checkout."""
        source_path = PurePosixPath(path.strip())
        parts = source_path.parts
        for index in range(len(parts) - 1):
            if parts[index:index + 2] == ("src", "openflex_vla"):
                return str(PurePosixPath(vla_workspace).joinpath(*parts[index:]))
        return str(source_path)

    @classmethod
    def build_environment_check(cls, config: SimulationTaskConfig) -> IsaacSimCommand:
        script = cls._runtime_script(config)
        record_script = cls._record_script(config)
        inference_script = cls._inference_script(config)
        probe = 'import torch, lerobot; print("LeRobot:", lerobot.__file__); print("CUDA:", torch.cuda.is_available())'
        script += "\n" + "\n".join((
            f"test -f {shlex.quote(record_script)} || {{ echo 'LeRobot 采集脚本不存在' >&2; exit 6; }}",
            f"test -f {shlex.quote(inference_script)} || {{ echo 'LeRobot 推理脚本不存在' >&2; exit 6; }}",
            f"{shlex.quote(config.lerobot_python)} -c {shlex.quote(probe)}",
            'echo "SIMULATION_TASK_PREFLIGHT_OK"',
        ))
        return cls._command(config, script, tty=False)

    @classmethod
    def build_vr_teleop(cls, config: SimulationTaskConfig) -> IsaacSimCommand:
        script = cls._runtime_script(config)
        script += "\n" + "\n".join((
            'PACKAGE_SHARE="$(ros2 pkg prefix --share openflex_isaac_bringup)"',
            'test -f "$PACKAGE_SHARE/launch/vr_teleop.launch.py" || { echo "仿真 VR 遥操作入口不存在" >&2; exit 6; }',
            "printf '%s\\n' '[VR] Pico 控制应用设置：ROS PC IP Address 填写下列与头显可互通的局域网 IPv4；数据通过 5100/UDP 接收。'",
            "if command -v ip >/dev/null 2>&1; then ip -4 -o addr show scope global | awk '{printf \"  %s dev %s\\n\", $4, $2}'; else hostname -I; fi",
            "exec ros2 launch openflex_isaac_bringup vr_teleop.launch.py",
        ))
        return cls._command(config, script, tty=True)

    @classmethod
    def build_simulated_vr(cls, config: SimulationTaskConfig) -> IsaacSimCommand:
        """Feed synthetic Pico ROS inputs through Isaac's normal VR teleop stack."""
        script = cls._runtime_script(config)
        input_script = str(
            PurePosixPath(config.vla_workspace)
            / "src/openflex_integrated/openflex_gui/openflex_gui/simulated_vr_input.py"
        )
        stack_nodes = (
            "/pico_pose_bridge",
            "/openarmx_teleop_vr_node",
            "/openarmx_head_teleop_vr_pico_node",
            "/vr_teleop_chassis",
            "/vr_lift_control",
        )
        lines = [
            f"SIMULATED_VR_INPUT_SCRIPT={shlex.quote(input_script)}",
            'test -f "$SIMULATED_VR_INPUT_SCRIPT" || { echo "模拟 VR 输入脚本不存在" >&2; exit 6; }',
            'EXISTING_NODES="$(ros2 node list --no-daemon --spin-time 2 2>/dev/null || true)"',
            "for VR_NODE in " + shlex.join(stack_nodes) + "; do",
            '  if printf "%s\\n" "$EXISTING_NODES" | grep -Fxq -- "$VR_NODE"; then',
            '    echo "检测到已运行的 VR 节点 $VR_NODE；请先从仿真控制页停止现有 VR，再启动模拟输入。" >&2',
            "    exit 7",
            "  fi",
            "done",
            "VR_STACK_PID=",
            "SIMULATED_INPUT_PID=",
            "cleanup_simulated_vr() {",
            "  trap - INT TERM EXIT",
            '  for VR_PID in "$SIMULATED_INPUT_PID" "$VR_STACK_PID"; do',
            '    if [ -n "$VR_PID" ]; then kill -INT "$VR_PID" 2>/dev/null || true; fi',
            "  done",
            '  [ -z "$SIMULATED_INPUT_PID" ] || wait "$SIMULATED_INPUT_PID" 2>/dev/null || true',
            '  [ -z "$VR_STACK_PID" ] || wait "$VR_STACK_PID" 2>/dev/null || true',
            "}",
            "trap cleanup_simulated_vr EXIT",
            "trap 'exit 130' INT TERM",
            'ros2 launch openflex_isaac_bringup vr_teleop.launch.py listen_address:=127.0.0.1 stop_existing_vr:=false &',
            "VR_STACK_PID=$!",
            "VR_STACK_READY=false",
            "for ATTEMPT in $(seq 1 90); do",
            '  if ! kill -0 "$VR_STACK_PID" 2>/dev/null; then',
            '    wait "$VR_STACK_PID" || exit $? ',
            "  fi",
            '  NODES="$(ros2 node list --no-daemon --spin-time 2 2>/dev/null || true)"',
            "  VR_STACK_READY=true",
            "  for VR_NODE in " + shlex.join(stack_nodes) + "; do",
            '    if ! printf "%s\\n" "$NODES" | grep -Fxq -- "$VR_NODE"; then VR_STACK_READY=false; break; fi',
            "  done",
            '  [ "$VR_STACK_READY" = true ] && break',
            "  sleep 0.5",
            "done",
            'if [ "$VR_STACK_READY" != true ]; then echo "Isaac VR 控制节点未在 45 秒内全部就绪。" >&2; exit 8; fi',
            'python3 "$SIMULATED_VR_INPUT_SCRIPT" --ros-args -p publish_rate_hz:=30.0 &',
            "SIMULATED_INPUT_PID=$!",
            'echo "模拟 Pico 位姿和按键输入已启动；等待输入节点报告 SIMULATED_VR_INPUT_READY。"',
            'if wait -n "$VR_STACK_PID" "$SIMULATED_INPUT_PID"; then',
            "  CHILD_STATUS=0",
            "else",
            "  CHILD_STATUS=$?",
            "fi",
            'exit "$CHILD_STATUS"',
        ]
        script += "\n" + "\n".join(lines)
        return cls._command(config, script, tty=True)

    @classmethod
    def build_video_forwarders(
        cls, config: SimulationTaskConfig, camera_names: tuple[str, ...]
    ) -> IsaacSimCommand:
        """Forward selected Isaac camera topics to the VR headset over UDP."""
        IsaacSimCommandBuilder._validate(config.simulation)
        selected = set(camera_names)
        if not selected or selected.difference(name for name, *_ in _VIDEO_CAMERAS):
            raise ValueError("VR 图传必须选择至少一路有效相机")

        cameras = tuple(camera for camera in _VIDEO_CAMERAS if camera[0] in selected)
        topics = tuple(camera[2] for camera in cameras)
        ports = ",".join(str(camera[3]) for camera in cameras)
        script = IsaacSimCommandBuilder._runtime_script(config.simulation)
        lines = [
            f'echo "[VR 图传] 请在视频接收端使用下列可达的仿真主机 IPv4；UDP 端口：{ports}"',
            "if command -v ip >/dev/null 2>&1; then ip -4 -o addr show scope global | awk '{print \"  \" $4 \" dev \" $2}'; else hostname -I; fi",
            'FORWARDER_PREFIX="$(ros2 pkg prefix openarmx_head_vision_h264)" '
            '|| { echo "仿真 ROS 环境缺少 openarmx_head_vision_h264" >&2; exit 6; }',
            'FORWARDER_EXECUTABLE="$FORWARDER_PREFIX/lib/openarmx_head_vision_h264/vr_video_forwarder"',
            'test -x "$FORWARDER_EXECUTABLE" '
            '|| { echo "仿真 ROS 环境缺少 vr_video_forwarder 可执行文件" >&2; exit 6; }',
            *cls._sensor_output_checks(
                config, tuple(f"camera_{camera[0]}" for camera in cameras)
            ),
            *cls._topic_checks(topics),
            *cls._image_topic_checks(topics),
            "FORWARDER_PIDS=()",
            "stop_forwarders() {",
            '  trap - INT TERM',
            '  for pid in "${FORWARDER_PIDS[@]}"; do kill -INT "$pid" 2>/dev/null || true; done',
            '  for pid in "${FORWARDER_PIDS[@]}"; do wait "$pid" 2>/dev/null || true; done',
            "}",
            "trap 'stop_forwarders; exit 130' INT TERM",
        ]
        for name, node_name, topic, port in cameras:
            lines.extend((
                f'echo "VR 图传：{name}相机 {topic} -> UDP {port}"',
                f'"$FORWARDER_EXECUTABLE" --ros-args -r __node:={node_name} '
                f"-p image_topic:={shlex.quote(topic)} -p udp_port:={port} "
                "-p flip_vertical:=false &",
                'FORWARDER_PIDS+=("$!")',
            ))
        lines.extend((
            "if wait -n \"${FORWARDER_PIDS[@]}\"; then",
            "  wait_status=0",
            "else",
            "  wait_status=$?",
            "fi",
            "stop_forwarders",
            'exit "$wait_status"',
        ))
        script += "\n" + "\n".join(lines)
        # Keep the remote shell attached to a PTY so SimulationTaskRunner can
        # stop it with Ctrl-C; local targets use the same command under setsid.
        return cls._command(config, script, tty=True)

    @classmethod
    def build_record_preflight(
        cls,
        config: SimulationTaskConfig,
        *,
        schema_path: str,
        camera_path: str,
        dataset_path: str = "",
        camera_topics: tuple[str, ...] = _CAMERA_TOPICS,
        sensor_ids: tuple[str, ...] | None = None,
        additional_topics: tuple[str, ...] = (),
        runtime_files: tuple[tuple[str, str], ...] = (),
        check_sensor_registry: bool = True,
        require_lio: bool = True,
    ) -> IsaacSimCommand:
        schema_path = cls._absolute_target_path(schema_path, "Schema 配置")
        camera_path = cls._absolute_target_path(camera_path, "相机配置")
        dataset_check = ()
        if dataset_path:
            dataset_path = cls._absolute_target_path(dataset_path, "远程数据集路径")
            dataset_check = (
                f"test ! -e {shlex.quote(dataset_path)} || {{ echo '数据集目标已存在，请更换名称或保存路径' >&2; exit 7; }}",
            )
        script = cls._runtime_script(config)
        camera_topics = tuple(camera_topics)
        if any(not topic.startswith("/") or ".." in topic.split("/") for topic in camera_topics):
            raise ValueError("相机话题必须是安全的绝对 ROS 话题名")
        if any(
            not topic.startswith("/") or ".." in topic.split("/")
            for topic in (*camera_topics, *additional_topics)
        ):
            raise ValueError("采集传感器话题必须是安全的绝对 ROS 话题名")
        required_topics = (
            "/joint_states",
            *(("/fastlio2/lio_odom",) if require_lio else ()),
            *camera_topics,
            *additional_topics,
            *_RECORD_ACTION_TOPICS,
        )
        live_topics = (
            "/joint_states",
            *(("/fastlio2/lio_odom",) if require_lio else ()),
            *camera_topics,
            *additional_topics,
            *_VR_POSE_TOPICS,
            *_RECORD_ACTION_TOPICS,
        )
        script += "\n" + "\n".join((
            *cls._runtime_file_lines(runtime_files),
            f"test -f {shlex.quote(cls._record_script(config))} || {{ echo 'LeRobot 采集脚本不存在' >&2; exit 6; }}",
            f"test -f {shlex.quote(schema_path)} || {{ echo '仿真端 Schema 配置不存在' >&2; exit 6; }}",
            f"test -f {shlex.quote(camera_path)} || {{ echo '仿真端相机配置不存在' >&2; exit 6; }}",
            f"{shlex.quote(config.lerobot_python)} -c {shlex.quote(_LEROBOT_IMPORT_PROBE)}",
            *(
                cls._sensor_output_checks(
                    config,
                    sensor_ids or tuple(
                        f"camera_{name}" for name in ("base", "head", "left", "right")
                    ),
                )
                if check_sensor_registry
                else ()
            ),
            *cls._topic_checks(required_topics),
            *cls._live_topic_checks(live_topics),
            f"{shlex.quote(config.lerobot_python)} {shlex.quote(cls._record_script(config))} --help >/dev/null 2>&1 || {{ echo 'LeRobot 遥操作插件初始化失败；请检查仿真工作区安装' >&2; exit 6; }}",
            *dataset_check,
            'echo "SIMULATION_RECORD_PREFLIGHT_OK"',
        ))
        return cls._command(config, script, tty=False)

    @classmethod
    def build_record(
        cls,
        config: SimulationTaskConfig,
        *,
        schema_path: str,
        camera_path: str,
        dataset_repo_id: str,
        dataset_path: str,
        task: str,
        episodes: int,
        fps: int,
        episode_time_s: int,
        reset_time_s: int,
        environment_reset_assets: list[dict] | None = None,
        environment_reset_api_url: str = "http://127.0.0.1:8085",
        tactile_config_path: str = "",
        runtime_files: tuple[tuple[str, str], ...] = (),
    ) -> IsaacSimCommand:
        schema_path = cls._absolute_target_path(schema_path, "Schema 配置")
        camera_path = cls._absolute_target_path(camera_path, "相机配置")
        dataset_path = cls._absolute_target_path(dataset_path, "远程数据集路径")
        cls._validate_repo_id(dataset_repo_id)
        cls._validate_task(task)
        cls._validate_collection_values(episodes, fps, episode_time_s, reset_time_s)
        if environment_reset_assets:
            if not isinstance(environment_reset_assets, list):
                raise ValueError("环境复位资产配置必须是列表")
            if not environment_reset_api_url.startswith("http://127.0.0.1:"):
                raise ValueError("环境复位 API 必须使用仿真主机本地回环地址")

        script_path = cls._record_script(config)
        command = [
            config.lerobot_python,
            script_path,
            f"--schema_config={schema_path}",
            f"--camera_config={camera_path}",
            "--robot.type=openarmx_follower_ros2",
            "--robot.skip_send_action=true",
            "--teleop.type=openarmx_leader_ros2",
            f"--teleop.schema_config={schema_path}",
            "--teleop.ros2.command_timeout_s=1.0",
            "--teleop.ros2.connect_timeout_s=60.0",
            "--teleop.ros2.require_live_commands=true",
            "--teleop.ros2.require_non_arm_commands=true",
            "--teleop.ros2.require_both_arm_commands=true",
            f"--display_data=false",
            f"--dataset.repo_id={dataset_repo_id.strip()}",
            f"--dataset.root={dataset_path}",
            "--dataset.push_to_hub=false",
            f"--dataset.num_episodes={int(episodes)}",
            f"--dataset.fps={int(fps)}",
            f"--dataset.episode_time_s={int(episode_time_s)}",
            f"--dataset.reset_time_s={int(reset_time_s)}",
            f"--dataset.single_task={task.strip()}",
            "--resume=false",
        ]
        if tactile_config_path.strip():
            tactile_config_path = cls._absolute_target_path(
                tactile_config_path, "触觉配置"
            )
            command.append(f"--robot.tactile_config={tactile_config_path}")
        if environment_reset_assets:
            command.extend((
                "--robot.environment_reset_assets=" + json.dumps(
                    environment_reset_assets,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                f"--robot.environment_reset_api_url={environment_reset_api_url}",
            ))
        parent = str(PurePosixPath(dataset_path).parent)
        script = cls._runtime_script(config)
        script += "\n" + "\n".join((
            *cls._runtime_file_lines(runtime_files),
            f"test -f {shlex.quote(schema_path)} || {{ echo '仿真端 Schema 配置不存在' >&2; exit 6; }}",
            f"test -f {shlex.quote(camera_path)} || {{ echo '仿真端相机配置不存在' >&2; exit 6; }}",
            f"if [ -e {shlex.quote(dataset_path)} ]; then echo '数据集目标已存在，请更换数据集名称或保存路径；不会自动删除已有数据。' >&2; exit 7; fi",
            f"mkdir -p {shlex.quote(parent)}",
            "exec " + shlex.join(command),
        ))
        return cls._command(config, script, tty=True)

    @classmethod
    def build_episode_signal(
        cls,
        config: SimulationTaskConfig,
        *,
        target_id: str,
        recorder_pid: str,
        episode_signal: int,
    ) -> IsaacSimCommand:
        """Build a separate SSH command for one validated LeRobot episode signal."""
        if config.simulation.local:
            raise ValueError("本机采集不能使用远程 LeRobot 信号命令")
        if (
            not _SIMULATION_TARGET_ID_RE.fullmatch(str(target_id))
            or target_id != config.simulation.target_id
        ):
            raise ValueError("LeRobot 信号目标与当前仿真采集目标不匹配")
        if not isinstance(recorder_pid, str) or not _RECORDER_PID_RE.fullmatch(recorder_pid):
            raise ValueError("LeRobot 录制进程 PID 无效")
        signal_name = _EPISODE_SIGNAL_NAMES.get(episode_signal)
        if signal_name is None:
            raise ValueError("不支持的 LeRobot Episode 信号")

        script = "\n".join((
            f'RECORDER_PID={recorder_pid}',
            'RECORDER_CMDLINE="/proc/$RECORDER_PID/cmdline"',
            'if [ ! -r "$RECORDER_CMDLINE" ] || '
            '! grep -aFq -- "lerobot_record_openflex.py" "$RECORDER_CMDLINE"; then',
            '  echo "LeRobot recorder PID validation failed" >&2',
            "  exit 3",
            "fi",
            f'kill -SIG{signal_name} -- "$RECORDER_PID"',
        ))
        return cls._command(config, script, tty=False)

    @staticmethod
    def _runtime_file_lines(runtime_files: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
        lines = []
        for path, payload in runtime_files:
            target = SimulationTaskCommandBuilder._absolute_target_path(
                path, "运行时配置"
            )
            try:
                base64.b64decode(payload, validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError("运行时配置内容必须是有效的 Base64") from exc
            lines.extend((
                f"mkdir -p {shlex.quote(str(PurePosixPath(target).parent))}",
                f"printf %s {shlex.quote(payload)} | base64 --decode > {shlex.quote(target)}",
            ))
        return tuple(lines)

    @classmethod
    def build_inference_preflight(
        cls,
        config: SimulationTaskConfig,
        *,
        model_path: str,
        schema_path: str,
        camera_path: str,
        device: str = "auto",
        camera_names: tuple[str, ...] | None = None,
        requires_lio: bool = True,
    ) -> IsaacSimCommand:
        model_path = cls._absolute_target_path(model_path, "模型路径")
        schema_path = cls._absolute_target_path(schema_path, "Schema 配置")
        camera_path = cls._absolute_target_path(camera_path, "相机配置")
        if device not in {"auto", "cpu", "cuda"}:
            raise ValueError("推理设备必须是 auto、cpu 或 cuda")
        script = cls._runtime_script(config)
        camera_names = (
            ("base", "head", "left", "right")
            if camera_names is None else tuple(camera_names)
        )
        sensor_ids = tuple(f"camera_{name}" for name in camera_names)
        required_topics = ["/joint_states"]
        if requires_lio:
            sensor_ids += ("lidar", "imu")
            required_topics.append("/fastlio2/lio_odom")
        required_topics.extend(f"/cam_{name}/color/image" for name in camera_names)
        lines = [
            f"test -f {shlex.quote(cls._inference_script(config))} || {{ echo 'LeRobot 推理脚本不存在' >&2; exit 6; }}",
            cls._model_config_check(model_path),
            cls._optional_config_check(schema_path, 'Schema'),
            cls._optional_config_check(camera_path, '相机'),
            f"{shlex.quote(config.lerobot_python)} -c {shlex.quote(_LEROBOT_IMPORT_PROBE)}",
        ]
        if device == "cuda":
            lines.append(
                f"{shlex.quote(config.lerobot_python)} -c {shlex.quote('import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)')} "
                "|| { echo 'CUDA_DEVICE_REQUIRED: 当前 LeRobot 环境未检测到 CUDA 设备' >&2; exit 9; }"
            )
        lines.extend((
            *cls._sensor_output_checks(config, sensor_ids),
            *cls._topic_checks(tuple(required_topics)),
            'echo "SIMULATION_INFERENCE_PREFLIGHT_OK"',
        ))
        script += "\n" + "\n".join(lines)
        return cls._command(config, script, tty=False)

    @classmethod
    def build_inference(
        cls,
        config: SimulationTaskConfig,
        *,
        model_path: str,
        schema_path: str,
        camera_path: str,
        dataset_repo_id: str,
        task: str,
        fps: int,
        episode_time_s: int,
        episodes: int,
        device: str,
        push_to_hub: bool = False,
        save_data: bool = True,
        run_name: str = "",
    ) -> IsaacSimCommand:
        model_path = cls._absolute_target_path(model_path, "模型路径")
        schema_path = cls._absolute_target_path(schema_path, "Schema 配置")
        camera_path = cls._absolute_target_path(camera_path, "相机配置")
        cls._validate_repo_id(dataset_repo_id)
        cls._validate_task(task)
        if len(run_name.strip()) > 200:
            raise ValueError("推理名称不能超过 200 个字符")
        cls._validate_collection_values(episodes, fps, episode_time_s, 0)
        if device not in {"auto", "cpu", "cuda"}:
            raise ValueError("推理设备必须是 auto、cpu 或 cuda")
        arguments = [
            config.lerobot_python,
            cls._inference_script(config),
            f"--model_path={model_path}",
            f"--schema_config={schema_path}",
            f"--camera_config={camera_path}",
            f"--dataset_repo_id={dataset_repo_id.strip()}",
            f"--task={task.strip()}",
            f"--fps={int(fps)}",
            f"--episode_time_s={int(episode_time_s)}",
            f"--num_episodes={int(episodes)}",
            "--push_to_hub" if push_to_hub else "--no-push_to_hub",
            "--save_data" if save_data else "--no-save_data",
        ]
        if run_name.strip():
            arguments.append(f"--run_name={run_name.strip()}")
        if device != "auto":
            arguments.extend(("--", f"--policy.device={device}"))
        script = cls._runtime_script(config)
        script += "\n" + "\n".join((
            cls._model_config_check(model_path),
            cls._optional_config_check(schema_path, 'Schema'),
            cls._optional_config_check(camera_path, '相机'),
            f"export HF_LEROBOT_HOME={shlex.quote(config.dataset_root)}",
            "exec " + shlex.join(arguments),
        ))
        return cls._command(config, script, tty=True)

    @classmethod
    def build_real_inference(
        cls,
        config: SimulationTaskConfig,
        *,
        model_path: str,
        schema_path: str,
        camera_path: str,
        dataset_repo_id: str,
        task: str,
        fps: int,
        episode_time_s: int,
        episodes: int,
        device: str,
        push_to_hub: bool = False,
        save_data: bool = True,
        run_name: str = "",
        prepared_config_path: str = "",
    ) -> IsaacSimCommand:
        """Build a local hardware inference command without Isaac Sim validation."""
        model_path = cls._absolute_target_path(model_path, "模型路径")
        schema_path = cls._absolute_target_path(schema_path, "Schema 配置")
        camera_path = cls._absolute_target_path(camera_path, "相机配置")
        cls._validate_repo_id(dataset_repo_id)
        cls._validate_task(task)
        if len(run_name.strip()) > 200:
            raise ValueError("推理名称不能超过 200 个字符")
        cls._validate_collection_values(episodes, fps, episode_time_s, 0)
        if device not in {"auto", "cpu", "cuda"}:
            raise ValueError("推理设备必须是 auto、cpu 或 cuda")
        arguments = [
            config.lerobot_python,
            str(PurePosixPath(config.vla_workspace) / "src/openflex_vla/lerobot_scripts/lerobot-infer-openflex.py"),
            f"--model_path={model_path}",
            f"--schema_config={schema_path}",
            f"--camera_config={camera_path}",
            f"--dataset_repo_id={dataset_repo_id.strip()}",
            f"--task={task.strip()}",
            f"--fps={int(fps)}",
            f"--episode_time_s={int(episode_time_s)}",
            f"--num_episodes={int(episodes)}",
            "--push_to_hub" if push_to_hub else "--no-push_to_hub",
            "--save_data" if save_data else "--no-save_data",
        ]
        if prepared_config_path:
            arguments.append(
                f"--prepared_config={cls._absolute_target_path(prepared_config_path, '已核对推理配置')}"
            )
        if run_name.strip():
            arguments.append(f"--run_name={run_name.strip()}")
        if device != "auto":
            arguments.extend(("--", f"--policy.device={device}"))
        ros_setup = config.simulation.ros_setup
        workspace_setup = str(PurePosixPath(config.vla_workspace) / "install" / "setup.bash")
        script = "\n".join((
            "set -e",
            f"test -f {shlex.quote(ros_setup)} || {{ echo 'ROS setup.bash 不存在' >&2; exit 2; }}",
            f"source {shlex.quote(ros_setup)}",
            f"test -f {shlex.quote(workspace_setup)} || {{ echo 'OpenFlex VLA 工作区 install/setup.bash 不存在' >&2; exit 6; }}",
            f"source {shlex.quote(workspace_setup)}",
            f"export LEROBOT_PYTHON={shlex.quote(config.lerobot_python)}",
            f"export HF_LEROBOT_HOME={shlex.quote(config.dataset_root)}",
            f"cd {shlex.quote(config.vla_workspace)}",
            "exec " + shlex.join(arguments),
        ))
        return cls._command(config, script, tty=True)

    @classmethod
    def _runtime_script(cls, config: SimulationTaskConfig) -> str:
        cls._validate_config(config)
        script = IsaacSimCommandBuilder._runtime_script(config.simulation)
        workspace_setup = str(PurePosixPath(config.vla_workspace) / "install" / "setup.bash")
        script += "\n" + "\n".join((
            f"test -f {shlex.quote(workspace_setup)} || {{ echo 'OpenFlex VLA 工作区 install/setup.bash 不存在' >&2; exit 6; }}",
            f"source {shlex.quote(workspace_setup)}",
            *(
                (f"export PYTHONPATH={shlex.quote(config.lerobot_pythonpath)}:${{PYTHONPATH:-}}",)
                if config.lerobot_pythonpath.strip() else ()
            ),
            f"test -x {shlex.quote(config.lerobot_python)} || {{ echo 'LeRobot Python 不存在或不可执行' >&2; exit 6; }}",
            f"export LEROBOT_PYTHON={shlex.quote(config.lerobot_python)}",
            f"export HF_LEROBOT_HOME={shlex.quote(config.dataset_root)}",
            f"cd {shlex.quote(config.vla_workspace)}",
        ))
        return script

    @staticmethod
    def _sensor_output_checks(
        config: SimulationTaskConfig, sensor_ids: tuple[str, ...]
    ) -> tuple[str, ...]:
        url = f"http://127.0.0.1:{config.simulation.sensor_control_port}/v1/sensors"
        probe = (
            "import json,sys; state=json.loads(sys.argv[1]); "
            "sensors=state.get('sensors',{}); required=sys.argv[2:]; "
            "inactive=[key for key in required if sensors.get(key,{}).get('state')!='active' "
            "or not sensors.get(key,{}).get('active',False)]; "
            "problem=(not state.get('ready')) or bool(inactive); "
            "print('传感器未创建/未就绪或控制接口未就绪: '+', '.join(inactive or required) "
            "if problem else 'SIM_SENSOR_STREAMS_OK'); sys.exit(1 if problem else 0)"
        )
        return (
            f"SENSOR_STATE=$(curl --fail --silent --show-error --max-time 5 {shlex.quote(url)}) "
            "|| { echo '无法读取仿真传感器状态' >&2; exit 8; }",
            f"python3 -c {shlex.quote(probe)} \"$SENSOR_STATE\" {shlex.join(sensor_ids)}",
        )

    @staticmethod
    def _topic_checks(topics: tuple[str, ...]) -> tuple[str, ...]:
        lines = [
            'TOPICS="$(timeout 10s ros2 topic list --no-daemon --spin-time 3)" '
            '|| { echo "无法连接仿真 ROS 2 Domain" >&2; exit 8; }'
        ]
        missing_var = "MISSING_TOPICS"
        lines.append(f'{missing_var}=""')
        lines.append("for REQUIRED_TOPIC in " + shlex.join(topics) + "; do")
        lines.extend((
            '  if ! printf "%s\\n" "$TOPICS" | grep -Fxq -- "$REQUIRED_TOPIC"; then',
            f'    {missing_var}="${{{missing_var}}} $REQUIRED_TOPIC"',
            "    continue",
            "  fi",
            '  PUBLISHER_COUNT=0',
            '  for ATTEMPT in 1 2 3 4 5 6 7 8 9 10 11 12; do',
            '    TOPIC_INFO="$(ros2 topic info --no-daemon --spin-time 2 "$REQUIRED_TOPIC" 2>/dev/null || true)"',
            '    PUBLISHER_COUNT="$(printf "%s\\n" "$TOPIC_INFO" | sed -n "s/^Publisher count: //p" | head -n 1)"',
            '    if [ "${PUBLISHER_COUNT:-0}" -ge 1 ] 2>/dev/null; then break; fi',
            '    if [ "$ATTEMPT" -lt 12 ]; then sleep 0.25; fi',
            '  done',
            '  if ! [ "${PUBLISHER_COUNT:-0}" -ge 1 ] 2>/dev/null; then',
            f'    {missing_var}="${{{missing_var}}} $REQUIRED_TOPIC (无发布者)"',
            "  fi",
            "done",
        ))
        lines.extend((
            f'if [ -n "${missing_var}" ]; then echo "仿真话题未就绪：${missing_var}" >&2; exit 8; fi',
        ))
        return tuple(lines)

    @staticmethod
    def _image_topic_checks(topics: tuple[str, ...]) -> tuple[str, ...]:
        lines = [
            'MISSING_IMAGE_STREAMS=""',
            "for IMAGE_TOPIC in " + shlex.join(topics) + "; do",
            '  if ! timeout 5s ros2 topic echo --once "$IMAGE_TOPIC" >/dev/null 2>&1; then',
            '    MISSING_IMAGE_STREAMS="$MISSING_IMAGE_STREAMS $IMAGE_TOPIC"',
            "  fi",
            "done",
            'if [ -n "$MISSING_IMAGE_STREAMS" ]; then',
            '  echo "仿真相机话题没有实时图像：$MISSING_IMAGE_STREAMS" >&2',
            "  exit 8",
            "fi",
        ]
        return tuple(lines)

    @staticmethod
    def _live_topic_checks(topics: tuple[str, ...]) -> tuple[str, ...]:
        topic_probe = (
            'timeout 8s ros2 topic echo --once "$0" >/dev/null 2>&1 '
            '|| printf "%s\\n" "$0"'
        )
        missing_streams = (
            'MISSING_LIVE_STREAMS="$(printf "%s\\n" '
            + shlex.join(topics)
            + " | xargs -P 4 -n 1 sh -c "
            + shlex.quote(topic_probe)
            + ')"'
        )
        lines = [missing_streams]
        lines.extend((
            'if [ -n "$MISSING_LIVE_STREAMS" ]; then',
            '  echo "采集实时消息不完整（关节/定位/相机帧、Pico 位姿和机器人动作命令）；当前 ROS Domain 里没有新消息：$MISSING_LIVE_STREAMS。检查头显目标 IP/5100 UDP、控制节点和追踪状态" >&2',
            "  exit 8",
            "fi",
            'echo "VR_POSE_STREAMS_OK"',
        ))
        return tuple(lines)

    @classmethod
    def _command(cls, config: SimulationTaskConfig, script: str, *, tty: bool) -> IsaacSimCommand:
        return IsaacSimCommandBuilder._command(config.simulation, script, tty=tty)

    @staticmethod
    def _validate_config(config: SimulationTaskConfig) -> None:
        IsaacSimCommandBuilder._validate(config.simulation)
        for label, value in (
            ("OpenFlex VLA 工作区", config.vla_workspace),
            ("LeRobot Python", config.lerobot_python),
            ("仿真端数据目录", config.dataset_root),
        ):
            path = PurePosixPath(value.strip())
            if not path.is_absolute() or ".." in path.parts:
                raise ValueError(f"{label}必须填写安全的绝对路径")

    @staticmethod
    def _absolute_target_path(value: str, label: str) -> str:
        if value.strip().lower() == "auto":
            return "auto"
        path = PurePosixPath(value.strip())
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError(f"{label}必须填写绝对路径，且不能包含 ..")
        return str(path)

    @staticmethod
    def _model_config_check(model_path: str) -> str:
        if model_path == "auto":
            return "echo '模型路径不能为 auto' >&2; exit 6"
        quoted = shlex.quote(model_path)
        return (
            f"test -d {quoted} || {{ echo '模型路径不存在' >&2; exit 6; }}; "
            f"find {quoted} -type f -path '*/pretrained_model/config.json' -print -quit | "
            "grep -q . || { echo '模型路径下没有 checkpoint/pretrained_model/config.json' >&2; exit 6; }"
        )

    @staticmethod
    def _optional_config_check(path: str, label: str) -> str:
        if path == "auto":
            return "true"
        return f"test -f {shlex.quote(path)} || {{ echo '仿真端 {label} 配置不存在' >&2; exit 6; }}"

    @classmethod
    def _validate_repo_id(cls, repo_id: str) -> None:
        if not _REPO_ID_RE.fullmatch(repo_id.strip()):
            raise ValueError("数据集 ID 格式无效，请使用 namespace/dataset_name。")

    @staticmethod
    def _validate_task(task: str) -> None:
        if not task.strip() or len(task.strip()) > 2000:
            raise ValueError("任务描述不能为空，且不能超过 2000 个字符")

    @staticmethod
    def _validate_collection_values(episodes: int, fps: int, episode_time_s: int, reset_time_s: int) -> None:
        if isinstance(episodes, bool) or not 1 <= int(episodes) <= 9999:
            raise ValueError("回合数必须在 1 到 9999 之间")
        if isinstance(fps, bool) or not 1 <= int(fps) <= 120:
            raise ValueError("帧率必须在 1 到 120 之间")
        if isinstance(episode_time_s, bool) or not 1 <= int(episode_time_s) <= 3600:
            raise ValueError("单回合时长必须在 1 到 3600 秒之间")
        if isinstance(reset_time_s, bool) or not 0 <= int(reset_time_s) <= 3600:
            raise ValueError("复位时长必须在 0 到 3600 秒之间")

    @staticmethod
    def _record_script(config: SimulationTaskConfig) -> str:
        return str(PurePosixPath(config.vla_workspace) / "src/openflex_vla/lerobot_scripts/lerobot_record_openflex.py")

    @staticmethod
    def _inference_script(config: SimulationTaskConfig) -> str:
        return str(PurePosixPath(config.vla_workspace) / "src/openflex_vla/lerobot_scripts/lerobot-infer-openflex.py")


class SimulationTaskRunner(QObject):
    """Manage an SSH/local ROS task without interfering with the sim process."""

    output = Signal(str)
    state_changed = Signal(str)
    finished = Signal(int)

    def __init__(self, process_factory=None, signal_process_factory=None):
        super().__init__()
        self._process_factory = process_factory or (lambda: QProcess(self))
        self._signal_process_factory = signal_process_factory or (lambda: QProcess(self))
        self._signal_processes = []
        self._process = None
        self._active_config = None
        self._remote = False
        self._launch_pending = False
        # Monotonic timestamp of the most recent local process exit. A new Kit
        # must not be relaunched until the GPU has released the previous Vulkan
        # device, or it aborts during device creation.
        self._last_finished_monotonic = 0.0
        # When set, stop() first asks the app to shut itself down cleanly over
        # this loopback HTTP endpoint instead of relying on OS signal handlers
        # (Kit is launched with installSignalHandlers=0, so SIGINT/SIGTERM are
        # not handled until the next SIGKILL, which corrupts GPU/lock state).
        self._app_stop_url = ""
        self.report_starting = False

    def set_app_stop_url(self, url: str) -> None:
        self._app_stop_url = str(url or "").strip()

    @property
    def process(self):
        return self._process

    @property
    def is_running(self) -> bool:
        if self._launch_pending:
            return True
        return self._process is not None and self._process.state() != QProcess.NotRunning

    def start(self, config: SimulationTaskConfig, command: IsaacSimCommand) -> None:
        if self.is_running:
            raise RuntimeError("仿真任务仍在运行")
        self._active_config = config
        if config.simulation.local:
            self._start(command, config.simulation.repo_root, remote=False)
        else:
            self._start(command, None, remote=True)

    def start_local(self, command: IsaacSimCommand, working_directory: str) -> None:
        """Start an unrelated local simulation-sidecar under the same process supervisor."""
        if self.is_running:
            raise RuntimeError("仿真任务仍在运行")
        if not working_directory.strip():
            raise ValueError("本地任务工作目录不能为空")
        self._active_config = None
        self._start(command, working_directory, remote=False)

    def start_remote(self, command: IsaacSimCommand) -> None:
        """Start a remote SSH-managed process without an Isaac Sim task config."""
        if self.is_running:
            raise RuntimeError("仿真任务仍在运行")
        if command.program != "ssh":
            raise ValueError("远程任务必须由 SSH 命令启动")
        self._active_config = None
        self._start(command, None, remote=True)

    def _start(self, command: IsaacSimCommand, working_directory: str | None, *, remote: bool) -> None:
        # Wait for the previous Vulkan device to be released before relaunching
        # a local Kit, or Kit aborts during GPU device creation. Defer the real
        # start instead of blocking the GUI thread.
        if not remote and self._last_finished_monotonic:
            elapsed = time.monotonic() - self._last_finished_monotonic
            remaining = GPU_RELAUNCH_COOLDOWN_S - elapsed
            if remaining > 0:
                self._launch_pending = True
                self.state_changed.emit("starting")
                QTimer.singleShot(
                    int(remaining * 1000) + 50,
                    lambda: self._do_start(command, working_directory, remote),
                )
                return
        self._do_start(command, working_directory, remote)

    def _do_start(self, command: IsaacSimCommand, working_directory: str | None, remote: bool) -> None:
        self._launch_pending = False
        process = self._process_factory()
        self._process = process
        self._remote = remote
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(self._read_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        started_signal = getattr(process, "started", None)
        if self.report_starting and started_signal is not None:
            started_signal.connect(self._on_started)
        if not remote:
            process.setWorkingDirectory(working_directory)
            process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        process.setProgram(command.program)
        process.setArguments(command.arguments)
        self.state_changed.emit("starting" if self.report_starting else "running")
        process.start()

    def _on_started(self) -> None:
        if self.report_starting and self._process is not None:
            self.state_changed.emit("running")

    def stop(self) -> None:
        process = self._process
        if process is None or process.state() == QProcess.NotRunning:
            return
        self.state_changed.emit("stopping")
        # Preferred path: application-level graceful shutdown over loopback.
        if self._app_stop_url and self._request_app_stop():
            QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, self.force_stop)
            return
        if self._remote:
            process.write(b"\x03")
        else:
            pid = int(process.processId())
            if pid:
                try:
                    # Let launch supervisors (for example, ros2 launch) forward
                    # SIGINT and reap their children in order. Signalling the
                    # whole group makes each ROS node handle the same interrupt
                    # independently and can trigger duplicate rclpy shutdowns.
                    os.kill(pid, signal.SIGINT)
                except (ProcessLookupError, PermissionError, OSError):
                    process.terminate()
            else:
                process.terminate()
        QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, self.force_stop)

    def send_episode_signal(
        self,
        *,
        target_id: str,
        recorder_pid: str,
        episode_signal: int,
    ) -> bool:
        """Forward an episode key's signal only to this live task's recorder."""
        process = self._process
        config = self._active_config
        if (
            process is None
            or process.state() == QProcess.NotRunning
            or config is None
        ):
            return False
        if (
            not _SIMULATION_TARGET_ID_RE.fullmatch(str(target_id))
            or target_id != config.simulation.target_id
        ):
            raise ValueError("LeRobot 信号目标与当前仿真采集目标不匹配")
        if not isinstance(recorder_pid, str) or not _RECORDER_PID_RE.fullmatch(recorder_pid):
            raise ValueError("LeRobot 录制进程 PID 无效")
        if episode_signal not in _EPISODE_SIGNAL_NAMES:
            raise ValueError("不支持的 LeRobot Episode 信号")

        if config.simulation.local:
            if not self._is_lerobot_recorder_pid(int(recorder_pid)):
                return False
            try:
                os.kill(int(recorder_pid), episode_signal)
            except (ProcessLookupError, PermissionError, OSError):
                return False
            return True

        command = SimulationTaskCommandBuilder.build_episode_signal(
            config,
            target_id=target_id,
            recorder_pid=recorder_pid,
            episode_signal=episode_signal,
        )
        if self._process is not process or process.state() == QProcess.NotRunning:
            return False
        signal_process = self._signal_process_factory()
        signal_process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        signal_process.setProgram(command.program)
        signal_process.setArguments(command.arguments)
        signal_process.finished.connect(
            lambda code, status, process=signal_process:
                self._on_episode_signal_finished(process, code, status)
        )
        self._signal_processes.append(signal_process)
        signal_process.start()
        return True

    @staticmethod
    def _is_lerobot_recorder_pid(pid: int) -> bool:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as cmdline:
                return b"lerobot_record_openflex.py" in cmdline.read()
        except OSError:
            return False

    def _on_episode_signal_finished(self, process, exit_code: int, _status) -> None:
        if process in self._signal_processes:
            self._signal_processes.remove(process)
        raw = process.readAllStandardOutput()
        output = bytes(raw).decode("utf-8", errors="replace").strip()
        if output:
            self.output.emit(output + "\n")
        elif exit_code != 0:
            self.output.emit(f"LeRobot Episode 信号发送失败（退出码 {exit_code}）。\n")
        process.deleteLater()

    def _request_app_stop(self) -> bool:
        """POST the app's loopback stop endpoint; return True if accepted."""
        import urllib.request
        url = self._app_stop_url
        if not url.startswith("http://"):
            return False
        request = urllib.request.Request(
            url, data=b"{}", method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return 200 <= response.status < 300
        except (OSError, ValueError):
            return False

    def _signal_local_group(self, qpid: int, sig) -> bool:
        """Signal the session group started via setsid; return success.

        Handles both setsid layouts: no fork (direct child is leader) and fork
        (a child leader plus the waiting setsid parent).
        """
        try:
            if os.getpgid(qpid) == qpid:
                os.killpg(qpid, sig)
                return True
            leader = self._session_leader_pid(qpid)
            if leader:
                os.killpg(os.getpgid(leader), sig)
                if sig == signal.SIGKILL:
                    os.kill(qpid, signal.SIGKILL)
                return True
            os.kill(qpid, sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    @staticmethod
    def _session_leader_pid(setsid_pid: int) -> int:
        """PID of the session leader forked by setsid (procfs children list)."""
        try:
            with open(f"/proc/{setsid_pid}/task/{setsid_pid}/children") as children:
                parts = children.read().split()
            return int(parts[0]) if parts else 0
        except (OSError, ValueError):
            return 0

    def pause(self) -> None:
        """Suspend a local task process; SSH tasks cannot be paused safely."""
        process = self._process
        if process is None or process.state() == QProcess.NotRunning:
            return
        if self._remote:
            raise RuntimeError("远程仿真任务暂不支持暂停")
        pid = int(process.processId())
        if not pid:
            raise RuntimeError("无法获取仿真任务进程号")
        os.killpg(os.getpgid(pid), signal.SIGSTOP)

    def resume(self) -> None:
        """Resume a locally suspended task process."""
        process = self._process
        if process is None or process.state() == QProcess.NotRunning:
            return
        if self._remote:
            raise RuntimeError("远程仿真任务暂不支持继续")
        pid = int(process.processId())
        if not pid:
            raise RuntimeError("无法获取仿真任务进程号")
        os.killpg(os.getpgid(pid), signal.SIGCONT)

    def force_stop(self) -> None:
        process = self._process
        if process is None or process.state() == QProcess.NotRunning:
            return
        if self._remote:
            process.terminate()
            QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, process.kill)
            return
        pid = int(process.processId())
        if pid:
            if not self._signal_local_group(pid, signal.SIGKILL):
                process.kill()
            return

    def _read_output(self) -> None:
        if self._process is None:
            return
        raw = self._process.readAllStandardOutput()
        data = bytes(raw).decode("utf-8", errors="replace")
        if data:
            self.output.emit(data)

    def _on_finished(self, code: int, _status) -> None:
        self._read_output()
        self._process = None
        self._active_config = None
        self._remote = False
        self._last_finished_monotonic = time.monotonic()
        self.state_changed.emit("idle" if code == 0 else "error")
        self.finished.emit(code)

    def _on_error(self, _error) -> None:
        process = self._process
        if process is None:
            return
        self.output.emit(f"进程启动错误：{process.errorString()}\n")
        if process.state() == QProcess.NotRunning:
            self._process = None
            self._active_config = None
            self._remote = False
            self.state_changed.emit("error")
            self.finished.emit(-1)
