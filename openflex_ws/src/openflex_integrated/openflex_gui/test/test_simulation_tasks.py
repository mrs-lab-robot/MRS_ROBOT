import json
import inspect
import base64
import signal
import shlex
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from openflex_gui.isaacsim_workflow import IsaacSimConfig
from openflex_gui.simulation_tasks import (
    SimulationTaskCommandBuilder,
    SimulationTaskConfig,
    SimulationTaskRunner,
)
from openflex_gui.arena_teleop import ArenaTeleopCommandBuilder
from openflex_gui.arena_evaluation import ArenaEvaluationCommandBuilder


class SimulationTaskCommandBuilderTest(unittest.TestCase):
    def setUp(self):
        self.simulation = IsaacSimConfig(
            target_id="workstation-6000ada",
            host="100.100.2.30",
            user="1024201092WYH",
            port=22,
            key_path="",
            ros_setup="/opt/ros/humble/setup.bash",
            underlay_setup="/home/1024201092WYH/Robot/openflex_ws/install/setup.bash",
            repo_root="/home/1024201092WYH/Robot/MRS_ROBOT_sim",
            isaac_path="/home/1024201092WYH/isaacsim-6.0",
            ros_domain_id=49,
            sensor_profile="none",
            headless=True,
        )
        self.config = SimulationTaskConfig(
            simulation=self.simulation,
            vla_workspace="/home/1024201092WYH/openflex_all/openflex_ws",
            lerobot_python="/home/1024201092WYH/.conda/envs/lerobot/bin/python",
            dataset_root="/home/1024201092WYH/openflex_all/datasets/lerobot",
        )

    def test_runtime_check_sources_sim_and_vla_overlays_before_checking_lerobot(self):
        command = SimulationTaskCommandBuilder.build_environment_check(self.config)
        script = shlex.split(command.arguments[-1])[-1]

        self.assertEqual(command.program, "ssh")
        self.assertIn("-T", command.arguments)
        self.assertLess(script.index("source /opt/ros/humble/setup.bash"),
                        script.index("source /home/1024201092WYH/Robot/openflex_ws/install/setup.bash"))
        self.assertLess(script.index("source /home/1024201092WYH/Robot/openflex_ws/install/setup.bash"),
                        script.index("source /home/1024201092WYH/openflex_all/openflex_ws/install/setup.bash"))
        self.assertIn("import torch, lerobot", script)
        self.assertIn("/home/1024201092WYH/.conda/envs/lerobot/bin/python", script)

    def test_runtime_check_prepends_optional_le_robot_pythonpath_after_ros_overlays(self):
        pythonpath = "/home/robot/openflex_ws/.cache/lerobot_runtime_py310/site-packages"
        config = replace(self.config, lerobot_pythonpath=pythonpath)

        command = SimulationTaskCommandBuilder.build_environment_check(config)
        script = shlex.split(command.arguments[-1])[-1]
        export = f"export PYTHONPATH={pythonpath}:${{PYTHONPATH:-}}"

        self.assertIn(export, script)
        self.assertLess(
            script.index("source /home/1024201092WYH/openflex_all/openflex_ws/install/setup.bash"),
            script.index(export),
        )
        self.assertLess(script.index(export), script.index("import torch, lerobot"))

    def test_arena_capture_command_uses_existing_kit_episode_panel(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_arena", device="cuda:0"
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertIn("scripts/teleop_vr_openflex.py", command.arguments[-1])
        self.assertIn("--viz kit", command.arguments[-1])
        self.assertIn("--record-dir outputs/datasets", command.arguments[-1])
        self.assertIn("--control-host 127.0.0.1 --control-port 24105", command.arguments[-1])
        self.assertIn("--record-image-hz 15", command.arguments[-1])
        self.assertIn("--synthetic-vr", command.arguments[-1])
        self.assertNotIn("gui_launcher", command.arguments[-1])

    def test_arena_capture_command_can_select_external_vr_without_synthetic_input(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_arena", synthetic_vr=False
        )

        self.assertNotIn("--synthetic-vr", command.arguments[-1])

    def test_arena_capture_command_can_enable_camera_streaming(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_arena", enable_cameras=True
        )

        self.assertIn("--enable_cameras", command.arguments[-1])

    def test_remote_arena_capture_applies_shared_runtime_options_and_private_udp_routes(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/home/robot/MRS_ROBOT_sim/arena_benchmark",
            python_path="/home/robot/.venv/bin/python",
            record_dir="/data/arena episodes",
            headless=True,
            render_hz=45,
            physics_hz=90,
            arena_client_address="100.100.2.81",
            remote_profile={
                "host": "100.100.2.20",
                "user": "robot",
                "port": 2202,
                "key_path": "/home/y/.ssh/arena",
            },
        )

        self.assertEqual(command.program, "ssh")
        self.assertIn("-tt", command.arguments)
        self.assertIn("-L", command.arguments)
        self.assertIn("127.0.0.1:24105:127.0.0.1:24105", command.arguments)
        self.assertIn("-i", command.arguments)
        self.assertIn("/home/y/.ssh/arena", command.arguments)
        self.assertIn("robot@100.100.2.20", command.arguments)
        remote_script = shlex.split(command.arguments[-1])[2]
        self.assertIn("--headless", remote_script)
        self.assertIn("--render-hz 45", remote_script)
        self.assertIn("--physics-hz 90", remote_script)
        self.assertIn("--record-dir '/data/arena episodes'", remote_script)
        self.assertIn("--command-host 0.0.0.0", remote_script)
        self.assertIn("--state-host 100.100.2.81", remote_script)
        self.assertIn("--camera-stream-host 100.100.2.81", remote_script)

    def test_arena_capture_passes_only_selected_reset_randomization_as_json(self):
        randomization = {
            "objects": {
                "banana": {
                    "position_xy_m": [-0.02, 0.02],
                    "yaw_deg": [-15.0, 15.0],
                }
            },
            "light": {
                "prim_path": "/World/Light",
                "intensity": [1000.0, 1800.0],
            },
        }
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_arena",
            reset_randomization=randomization,
        )

        script = command.arguments[-1]
        self.assertIn("--reset-randomization-json", script)
        self.assertIn("position_xy_m", script)
        self.assertIn("/World/Light", script)

    def test_arena_capture_rejects_render_rate_above_physics_rate_before_start(self):
        with self.assertRaisesRegex(ValueError, "不能高于物理频率"):
            ArenaTeleopCommandBuilder.build_arena_capture(
                "/workspace/MRS_ROBOT_sim/arena_benchmark",
                render_hz=60,
                physics_hz=30,
            )

    def test_remote_arena_preflight_checks_target_paths_without_launching_kit(self):
        command = ArenaTeleopCommandBuilder.build_preflight(
            arena_root="/home/robot/MRS_ROBOT_sim/arena_benchmark",
            python_path="/home/robot/.venv/arena/bin/python",
            remote_profile={"host": "100.100.2.20", "user": "robot", "port": 22},
        )

        self.assertEqual(command.program, "ssh")
        self.assertIn("-T", command.arguments)
        remote_script = shlex.split(command.arguments[-1])[2]
        self.assertIn("test -f scripts/teleop_vr_openflex.py", remote_script)
        self.assertIn("test -x /home/robot/.venv/arena/bin/python", remote_script)
        self.assertIn("import isaaclab.app", remote_script)
        self.assertNotIn("run_native_isaac.sh scripts/teleop_vr_openflex.py", remote_script)

    def test_arena_capture_command_passes_the_selected_task_yaml(self):
        task_yaml = "/workspace/Arena configs/robolab/tasks/banana_in_bowl.yaml"

        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_sim/arena_benchmark",
            task_yaml_path=task_yaml,
        )

        self.assertIn("--task-yaml", command.arguments[-1])
        self.assertIn(shlex.quote(task_yaml), command.arguments[-1])

    def test_arena_capture_command_loads_a_selected_scene_without_a_task(self):
        scene_yaml = "/workspace/Arena configs/robolab/scenes/banana_bowl.yaml"

        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_sim/arena_benchmark",
            scene_yaml_path=scene_yaml,
        )

        self.assertIn("--scene-yaml", command.arguments[-1])
        self.assertIn(shlex.quote(scene_yaml), command.arguments[-1])
        self.assertNotIn("--task-yaml", command.arguments[-1])

    def test_arena_capture_command_selects_first_party_openflex_task_and_session_metadata(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/workspace/MRS_ROBOT_sim/arena_benchmark",
            task_id="openflex_dual_arm_box_transport",
            scene_id="openflex_box_transport",
            random_seed=42,
            episodes=10,
            session_metadata_path="/data/arena/session.json",
        )

        script = command.arguments[-1]
        self.assertIn("--task-id openflex_dual_arm_box_transport", script)
        self.assertIn("--scene-id openflex_box_transport", script)
        self.assertIn("--seed 42", script)
        self.assertIn("--episodes 10", script)
        self.assertIn("--session-metadata /data/arena/session.json", script)

    def test_arena_capture_rejects_non_positive_episode_count(self):
        with self.assertRaisesRegex(ValueError, "回合数"):
            ArenaTeleopCommandBuilder.build_arena_capture(
                "/workspace/MRS_ROBOT_sim/arena_benchmark",
                episodes=0,
            )

    def test_arena_evaluation_command_selects_task_checkpoint_seed_range_and_result(self):
        command = ArenaEvaluationCommandBuilder.build(
            arena_root="/workspace/MRS_ROBOT_sim/arena_benchmark",
            task_id="openflex_dual_arm_box_transport",
            checkpoint="/data/checkpoints/box.pt",
            episodes=5,
            seed_start=100,
            result_path="/data/eval/box.json",
            device="cuda:0",
        )

        script = command.arguments[-1]
        self.assertIn("scripts/evaluate_arena_openflex.py", script)
        self.assertIn("--task-id openflex_dual_arm_box_transport", script)
        self.assertIn("--checkpoint /data/checkpoints/box.pt", script)
        self.assertIn("--num-episodes 5", script)
        self.assertIn("--seed-start 100", script)
        self.assertIn("--result-path /data/eval/box.json", script)

    def test_simulation_video_forwarder_command_streams_only_selected_camera_topics(self):
        command = SimulationTaskCommandBuilder.build_video_forwarders(
            self.config, ("head", "right")
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertEqual(command.program, "ssh")
        self.assertIn("-tt", command.arguments)
        self.assertIn("/cam_head/color/image", script)
        self.assertIn("udp_port:=5600", script)
        self.assertIn("/cam_right/color/image", script)
        self.assertIn("udp_port:=5602", script)
        self.assertNotIn("/cam_left/color/image", script)
        self.assertNotIn("/cam_base/color/image", script)
        self.assertIn("openarmx_head_vision_h264", script)
        self.assertIn('FORWARDER_EXECUTABLE="$FORWARDER_PREFIX/lib/openarmx_head_vision_h264/vr_video_forwarder"', script)
        self.assertIn('"$FORWARDER_EXECUTABLE" --ros-args', script)
        self.assertNotIn("ros2 run openarmx_head_vision_h264", script)
        self.assertIn("视频接收端", script)
        self.assertIn("hostname -I", script)
        self.assertIn("awk '{print \"  \" $4 \" dev \" $2}'", script)
        self.assertIn("source /home/1024201092WYH/Robot/openflex_ws/install/setup.bash", script)
        self.assertNotIn("openflex_all/openflex_ws/install/setup.bash", script)
        self.assertIn("http://127.0.0.1:8086/v1/sensors", script)
        self.assertIn("ros2 topic echo --once", script)
        self.assertIn("wait -n", script)
        self.assertIn("trap 'stop_forwarders; exit 130' INT TERM", script)

        syntax = subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=False
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_simulation_video_forwarder_rejects_empty_or_unknown_camera_selection(self):
        for cameras in ((), ("depth",)):
            with self.subTest(cameras=cameras):
                with self.assertRaisesRegex(ValueError, "相机"):
                    SimulationTaskCommandBuilder.build_video_forwarders(self.config, cameras)

    def test_arena_capture_command_uses_selected_python_environment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            arena_root = Path(temp_dir) / "Arena project"
            scripts = arena_root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "teleop_vr_openflex.py").touch()
            launcher = scripts / "run_native_isaac.sh"
            launcher.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$MRS_ARENA_PYTHON"\n')
            launcher.chmod(0o755)
            python_path = "/opt/Isaac Sim/bin/python with spaces"

            command = ArenaTeleopCommandBuilder.build_arena_capture(
                str(arena_root), device="cuda:0", python_path=python_path
            )
            result = subprocess.run(
                ["/bin/bash", "-c", command.arguments[-1]],
                text=True,
                capture_output=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), python_path)

    def test_arena_ros_bridge_command_builds_only_vr_relay_not_robot_bringup(self):
        command = ArenaTeleopCommandBuilder.build_ros_bridge(
            "/workspace/MRS_ROBOT_arena",
            "/workspace/openflex_ws/install/setup.bash",
            ros_setup="/machine/ros/setup.bash",
        )
        script = command.arguments[-1]

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertIn("source /machine/ros/setup.bash", script)
        self.assertIn("source /workspace/openflex_ws/install/setup.bash", script)
        self.assertIn("colcon build --base-paths integrations/ros2/mrs_robot_arena_bridge", script)
        self.assertIn("sim_runtime/teleoperation/src", script)
        self.assertIn("exec ros2 launch mrs_robot_arena_bridge arena_vr_teleop.launch.py", script)
        self.assertNotIn("bringup", script.lower())
        result = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_arena_ros_bridge_exposes_ros_only_on_localhost_in_selected_domain(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            arena_root = Path(temp_dir) / "Arena project"
            bridge_source = arena_root / "integrations/ros2/mrs_robot_arena_bridge"
            bridge_source.mkdir(parents=True)
            ros_setup = Path(temp_dir) / "ros setup.bash"
            openflex_setup = Path(temp_dir) / "openflex setup.bash"
            ros_setup.touch()
            openflex_setup.touch()
            (arena_root / "integrations/ros2/install").mkdir(parents=True)
            (arena_root / "integrations/ros2/install/setup.bash").touch()
            fake_bin = Path(temp_dir) / "bin"
            fake_bin.mkdir()
            fake_colcon = fake_bin / "colcon"
            fake_colcon.write_text("#!/bin/sh\nexit 0\n")
            fake_colcon.chmod(0o755)
            fake_ros2 = fake_bin / "ros2"
            fake_ros2.write_text(
                "#!/bin/sh\nprintf '%s:%s' \"$ROS_DOMAIN_ID\" \"$ROS_LOCALHOST_ONLY\"\n"
            )
            fake_ros2.chmod(0o755)

            command = ArenaTeleopCommandBuilder.build_ros_bridge(
                str(arena_root),
                str(openflex_setup),
                ros_setup=str(ros_setup),
                ros_domain_id=222,
            )
            environment = dict(__import__("os").environ, PATH=f"{fake_bin}:/usr/bin:/bin")
            result = subprocess.run(
                [command.program, *command.arguments],
                text=True,
                capture_output=True,
                env=environment,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "222:1")

    def test_vr_teleop_is_a_separate_long_running_simulation_ros_task(self):
        command = SimulationTaskCommandBuilder.build_vr_teleop(self.config)

        self.assertEqual(command.program, "ssh")
        self.assertIn("-tt", command.arguments)
        self.assertIn("ros2 launch openflex_isaac_bringup vr_teleop.launch.py", command.arguments[-1])
        self.assertIn("ip -4 -o addr show scope global", command.arguments[-1])
        self.assertIn("ROS PC IP Address", command.arguments[-1])
        self.assertIn("5100/UDP", command.arguments[-1])
        self.assertIn("ROS_DOMAIN_ID=49", command.arguments[-1])

    def test_simulated_vr_starts_the_real_isaac_teleop_stack_with_local_synthetic_input(self):
        command = SimulationTaskCommandBuilder.build_simulated_vr(self.config)
        script = command.arguments[-1]

        self.assertEqual(command.program, "ssh")
        self.assertIn("-tt", command.arguments)
        self.assertIn("ros2 launch openflex_isaac_bringup vr_teleop.launch.py", script)
        self.assertIn("listen_address:=127.0.0.1", script)
        self.assertIn("stop_existing_vr:=false", script)
        self.assertIn("simulated_vr_input.py", script)
        self.assertEqual(
            script.count("ros2 node list --no-daemon --spin-time 2"),
            2,
            "simulated VR duplicate detection and readiness must bypass stale ROS CLI daemons",
        )
        self.assertIn("/openarmx_teleop_vr_node", script)
        self.assertIn("/openarmx_head_teleop_vr_pico_node", script)
        syntax = subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=False
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_record_preflight_checks_sensor_and_teleop_topics_on_the_target(self):
        command = SimulationTaskCommandBuilder.build_record_preflight(
            self.config,
            schema_path="/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/schemas/chassis_lio_act_vel_base.yaml",
            camera_path="/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/cameras/cameras_config_30fps.yaml",
        )
        script = shlex.split(command.arguments[-1])[-1]

        for topic in (
            "/joint_states",
            "/fastlio2/lio_odom",
            "/cam_head/color/image",
            "/cam_left/color/image",
            "/cam_right/color/image",
            "/cam_base/color/image",
            "/left_forward_position_controller/commands",
            "/right_forward_position_controller/commands",
            "/head_forward_position_controller/commands",
            "/lift_manual_position_controller/action_position",
            "/cmd_vel",
        ):
            self.assertIn(topic, script)
        self.assertIn("lerobot_record_openflex.py", script)
        self.assertIn("lerobot_record_openflex.py --help", script)
        self.assertIn("遥操作插件初始化失败", script)
        self.assertIn("不存在", script)
        self.assertIn("http://127.0.0.1:8086/v1/sensors", script)
        self.assertIn("camera_head", script)
        self.assertIn("传感器未创建", script)

    def test_record_preflight_supports_selected_cameras_tactile_and_runtime_schema(self):
        payload = base64.b64encode(b"schema: runtime\n").decode("ascii")
        command = SimulationTaskCommandBuilder.build_record_preflight(
            self.config,
            schema_path="/remote/schema.yaml",
            camera_path="/remote/camera.yaml",
            camera_topics=(
                "/cam_head/color/image",
            ),
            sensor_ids=("camera_head",),
            additional_topics=("/tactile/l_l_inner/frame",),
            runtime_files=(("/remote/.cache/runtime.yaml", payload),),
            require_lio=False,
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("/cam_head/color/image", script)
        self.assertIn("/tactile/l_l_inner/frame", script)
        self.assertIn("/remote/.cache/runtime.yaml", script)
        self.assertIn("base64 --decode", script)
        self.assertIn("camera_head", script)
        self.assertNotIn("/cam_left/color/image", script)
        self.assertNotIn("/fastlio2/lio_odom", script)
        self.assertIn("/joint_states", script)
        self.assertIn("/pico_left_controller/pose", script)
        self.assertIn("lerobot_record_openflex.py", script)
        self.assertNotIn("camera_left", script)

    def test_record_preflight_bypasses_stale_ros_cli_daemon_for_live_topic_discovery(self):
        checks = "\n".join(
            SimulationTaskCommandBuilder._topic_checks(("/joint_states",))
        )

        self.assertIn("ros2 topic list --no-daemon", checks)
        self.assertIn(
            'ros2 topic info --no-daemon --spin-time 2 "$REQUIRED_TOPIC"', checks
        )

    def test_record_command_includes_selected_tactile_config_and_materializes_it_remotely(self):
        payload = base64.b64encode(b"sensors: {}\n").decode("ascii")
        command = SimulationTaskCommandBuilder.build_record(
            self.config,
            schema_path="/remote/schema.yaml",
            camera_path="/remote/camera.yaml",
            dataset_repo_id="owner/tactile_data",
            dataset_path="/remote/datasets/tactile_data",
            task="tactile grasp",
            episodes=1,
            fps=10,
            episode_time_s=10,
            reset_time_s=5,
            tactile_config_path="/remote/.cache/tactile.yaml",
            runtime_files=(("/remote/.cache/tactile.yaml", payload),),
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("--robot.tactile_config=/remote/.cache/tactile.yaml", script)
        self.assertIn("base64 --decode > /remote/.cache/tactile.yaml", script)

    def test_topic_preflight_requires_a_live_publisher_not_just_a_graph_name(self):
        checks = SimulationTaskCommandBuilder._topic_checks(("/joint_states",))
        script = "\n".join(checks)

        self.assertIn("ros2 topic info", script)
        self.assertIn("Publisher count:", script)

    def _run_topic_check_with_publisher_after(self, ready_after):
        with tempfile.TemporaryDirectory() as temp_dir:
            fake_bin = Path(temp_dir) / "bin"
            fake_bin.mkdir()
            fake_ros2 = fake_bin / "ros2"
            fake_ros2.write_text(
                "#!/usr/bin/env bash\n"
                "if [ \"$1\" = topic ] && [ \"$2\" = list ]; then\n"
                "  printf '%s\\n' /joint_states\n"
                "  exit 0\n"
                "fi\n"
                "if [ \"$1\" = topic ] && [ \"$2\" = info ]; then\n"
                "  attempt=0\n"
                "  if [ -f \"$ROS2_INFO_ATTEMPTS\" ]; then\n"
                "    attempt=$(<\"$ROS2_INFO_ATTEMPTS\")\n"
                "  fi\n"
                "  attempt=$((attempt + 1))\n"
                "  printf '%s' \"$attempt\" > \"$ROS2_INFO_ATTEMPTS\"\n"
                "  publisher_count=0\n"
                "  if [ \"$attempt\" -ge \"$ROS2_READY_AFTER\" ]; then\n"
                "    publisher_count=1\n"
                "  fi\n"
                "  printf 'Type: sensor_msgs/msg/JointState\\nPublisher count: %s\\nSubscription count: 0\\n' \"$publisher_count\"\n"
                "  exit 0\n"
                "fi\n"
                "exit 2\n",
                encoding="utf-8",
            )
            fake_ros2.chmod(0o755)
            attempts_path = Path(temp_dir) / "info_attempts"
            script = "\n".join((
                "set -e",
                *SimulationTaskCommandBuilder._topic_checks(("/joint_states",)),
                "printf '%s\\n' TOPIC_CHECK_OK",
            ))
            environment = dict(
                __import__("os").environ,
                PATH=f"{fake_bin}:/usr/bin:/bin",
                ROS2_INFO_ATTEMPTS=str(attempts_path),
                ROS2_READY_AFTER=str(ready_after),
            )
            result = subprocess.run(
                ["/bin/bash", "-c", script],
                text=True,
                capture_output=True,
                env=environment,
                check=False,
            )
            attempts = int(attempts_path.read_text(encoding="utf-8"))

        return result, attempts

    def test_topic_preflight_retries_a_transient_empty_publisher_count(self):
        result, attempts = self._run_topic_check_with_publisher_after(2)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("TOPIC_CHECK_OK", result.stdout)
        self.assertEqual(attempts, 2)

    def test_topic_preflight_stops_after_bounded_publisher_discovery_retries(self):
        result, attempts = self._run_topic_check_with_publisher_after(100)

        self.assertEqual(result.returncode, 8, result.stdout + result.stderr)
        self.assertIn("/joint_states (无发布者)", result.stdout + result.stderr)
        self.assertGreater(attempts, 1)
        self.assertLessEqual(attempts, 12)

    def test_live_topic_probe_is_bounded_and_checks_topics_in_small_parallel_batches(self):
        script = "\n".join(SimulationTaskCommandBuilder._live_topic_checks((
            "/joint_states", "/pico_left_controller/pose", "/cmd_vel",
        )))

        self.assertIn("xargs -P 4 -n 1 sh -c", script)
        self.assertIn('timeout 8s ros2 topic echo --once "$0"', script)
        self.assertIn('MISSING_LIVE_STREAMS="$(printf', script)

    def test_live_topic_probe_allows_slow_simulated_camera_streams_to_warm_up(self):
        script = "\n".join(SimulationTaskCommandBuilder._live_topic_checks((
            "/cam_head/color/image", "/cam_left/color/image",
        )))

        self.assertIn('timeout 8s ros2 topic echo --once "$0"', script)

    def test_record_preflight_remote_script_has_valid_bash_syntax(self):
        command = SimulationTaskCommandBuilder.build_record_preflight(
            self.config, schema_path="/remote/schema.yaml", camera_path="/remote/camera.yaml"
        )
        script = shlex.split(command.arguments[-1])[-1]
        result = subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=False
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_record_preflight_requires_recent_pose_messages_from_both_pico_controllers(self):
        command = SimulationTaskCommandBuilder.build_record_preflight(
            self.config,
            schema_path="/remote/schema.yaml",
            camera_path="/remote/camera.yaml",
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("timeout 8s ros2 topic echo --once", script)
        self.assertIn("/pico_left_controller/pose", script)
        self.assertIn("/pico_right_controller/pose", script)
        self.assertIn("Pico 位姿和机器人动作命令", script)

    def test_record_preflight_requires_actual_observation_frames_and_states(self):
        command = SimulationTaskCommandBuilder.build_record_preflight(
            self.config,
            schema_path="/remote/schema.yaml",
            camera_path="/remote/camera.yaml",
        )
        script = shlex.split(command.arguments[-1])[-1]

        for topic in (
            "/joint_states", "/fastlio2/lio_odom",
            "/cam_base/color/image", "/cam_head/color/image",
            "/cam_left/color/image", "/cam_right/color/image",
            "/pico_left_controller/pose", "/pico_right_controller/pose",
            "/left_forward_position_controller/commands",
            "/right_forward_position_controller/commands",
            "/head_forward_position_controller/commands",
            "/lift_manual_position_controller/action_position", "/cmd_vel",
        ):
            self.assertIn(topic, script)
        self.assertIn("当前 ROS Domain 里没有新消息", script)

    def test_sensor_preflight_requires_active_resources_not_an_output_checkbox(self):
        checks = SimulationTaskCommandBuilder._sensor_output_checks(
            self.config, ("camera_head",)
        )
        python_command = shlex.split(checks[1])
        probe = python_command[2]
        active = {"ready": True, "sensors": {"camera_head": {
            "state": "active", "active": True,
        }}}
        inactive = {"ready": True, "sensors": {"camera_head": {
            "state": "inactive", "active": False,
        }}}

        success = subprocess.run(
            [sys.executable, "-c", probe, json.dumps(active), "camera_head"],
            text=True, capture_output=True, check=False,
        )
        failure = subprocess.run(
            [sys.executable, "-c", probe, json.dumps(inactive), "camera_head"],
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(success.returncode, 0, success.stdout + success.stderr)
        self.assertIn("SIM_SENSOR_STREAMS_OK", success.stdout)
        self.assertEqual(failure.returncode, 1)
        self.assertIn("camera_head", failure.stdout)

    def test_record_command_uses_remote_workspace_and_never_deletes_existing_dataset(self):
        dataset_path = "/home/1024201092WYH/openflex_all/datasets/lerobot/pick cube"
        command = SimulationTaskCommandBuilder.build_record(
            self.config,
            schema_path="/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/schemas/chassis_lio_act_vel_base.yaml",
            camera_path="/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/cameras/cameras_config_30fps.yaml",
            dataset_repo_id="1024201092WYH/pick_cube",
            dataset_path=dataset_path,
            task="Pick up the cube",
            episodes=12,
            fps=15,
            episode_time_s=60,
            reset_time_s=5,
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("-tt", command.arguments)
        self.assertIn(shlex.quote(dataset_path), script)
        self.assertIn("--teleop.type=openarmx_leader_ros2", script)
        self.assertIn("--robot.skip_send_action=true", script)
        self.assertIn("--teleop.ros2.connect_timeout_s=60.0", script)
        self.assertIn("--teleop.ros2.command_timeout_s=1.0", script)
        self.assertIn("--dataset.num_episodes=12", script)
        self.assertIn("if [ -e", script)
        self.assertNotIn("rm -rf", script)
        self.assertNotIn("shutil.rmtree", script)

    def test_episode_signal_command_targets_recorder_with_exact_le_robot_signals(self):
        for episode_signal, signal_name in (
            (signal.SIGUSR1, "USR1"),
            (signal.SIGUSR2, "USR2"),
            (signal.SIGINT, "INT"),
        ):
            with self.subTest(signal=signal_name):
                command = SimulationTaskCommandBuilder.build_episode_signal(
                    self.config,
                    target_id=self.simulation.target_id,
                    recorder_pid="24680",
                    episode_signal=episode_signal,
                )
                remote_script = shlex.split(command.arguments[-1])[2]

                self.assertEqual(command.program, "ssh")
                self.assertIn("RECORDER_PID=24680", remote_script)
                self.assertIn(f'kill -SIG{signal_name} -- "$RECORDER_PID"', remote_script)
                self.assertIn("lerobot_record_openflex.py", remote_script)

    def test_episode_signal_command_rejects_untrusted_target_and_pid(self):
        for target_id, recorder_pid in (
            ("another-machine", "24680"),
            (self.simulation.target_id, "24680; touch /tmp/unwanted"),
            (self.simulation.target_id, "0"),
        ):
            with self.subTest(target_id=target_id, recorder_pid=recorder_pid):
                with self.assertRaises(ValueError):
                    SimulationTaskCommandBuilder.build_episode_signal(
                        self.config,
                        target_id=target_id,
                        recorder_pid=recorder_pid,
                        episode_signal=signal.SIGUSR1,
                    )

    def test_record_builder_accepts_environment_assets_for_episode_resets(self):
        self.assertIn(
            "environment_reset_assets",
            inspect.signature(SimulationTaskCommandBuilder.build_record).parameters,
            "the selected task's reset variation must reach the LeRobot robot config",
        )

    @unittest.skipUnless(
        "environment_reset_assets" in inspect.signature(
            SimulationTaskCommandBuilder.build_record
        ).parameters,
        "record builder does not accept environment reset assets yet",
    )
    def test_record_command_passes_reset_assets_to_robot_episode_hook(self):
        assets = [{
            "usd_path": "/home/robot/MRS_ROBOT_sim/sim_runtime/assets/environments/openflex_pick_cube.usda",
            "prim_name": "MRS_TargetCube",
            "pose": {"x": 0.45, "y": 0.0, "z": 0.78},
            "randomization": {
                "enabled": True,
                "x_m": [0.25, 0.65],
                "y_m": [-0.25, 0.25],
                "yaw_deg": [-180, 180],
            },
        }]
        command = SimulationTaskCommandBuilder.build_record(
            self.config,
            schema_path="/home/robot/schema.yaml",
            camera_path="/home/robot/cameras.yaml",
            dataset_repo_id="robot/cube_reset",
            dataset_path="/home/robot/datasets/cube_reset",
            task="Pick up the cube",
            episodes=2,
            fps=15,
            episode_time_s=20,
            reset_time_s=5,
            environment_reset_assets=assets,
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("--robot.environment_reset_assets=", script)
        self.assertIn("MRS_TargetCube", script)
        self.assertIn("/home/robot/MRS_ROBOT_sim/sim_runtime/assets/environments/openflex_pick_cube.usda", script)
        self.assertIn("--robot.environment_reset_api_url=http://127.0.0.1:8085", script)

    def test_inference_command_runs_checkpoint_on_sim_host_and_saves_eval_data(self):
        command = SimulationTaskCommandBuilder.build_inference(
            self.config,
            model_path="/mnt/models/checkpoint 060000/pretrained_model",
            schema_path="/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/schemas/chassis_lio_act_vel_base.yaml",
            camera_path="/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/cameras/cameras_config_30fps.yaml",
            dataset_repo_id="local/eval_openflex_policy",
            task="Move the block",
            fps=15,
            episode_time_s=90,
            episodes=2,
            device="cuda",
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("-tt", command.arguments)
        self.assertIn("lerobot-infer-openflex.py", script)
        self.assertIn("--model_path=/mnt/models/checkpoint 060000/pretrained_model", script)
        self.assertIn("--num_episodes=2", script)
        self.assertIn("--policy.device=cuda", script)
        self.assertIn("HF_LEROBOT_HOME=/home/1024201092WYH/openflex_all/datasets/lerobot", script)

    def test_real_inference_does_not_require_isaac_sim_underlay(self):
        real_simulation = IsaacSimConfig(
            target_id="local",
            host="",
            user="",
            port=22,
            key_path="",
            ros_setup="/opt/ros/humble/setup.bash",
            underlay_setup="",
            repo_root="",
            isaac_path="",
            ros_domain_id=49,
            sensor_profile="none",
            headless=True,
        )
        config = SimulationTaskConfig(
            simulation=real_simulation,
            vla_workspace="/home/1024201092WYH/openflex_all/openflex_ws",
            lerobot_python="/home/1024201092WYH/.conda/envs/lerobot/bin/python",
            dataset_root="/home/1024201092WYH/openflex_all/datasets/inference",
        )
        command = SimulationTaskCommandBuilder.build_real_inference(
            config,
            model_path="/mnt/models/checkpoint/pretrained_model",
            schema_path="auto",
            camera_path="auto",
            dataset_repo_id="local/eval_openflex_policy",
            task="Move the block",
            fps=15,
            episode_time_s=90,
            episodes=1,
            device="auto",
            prepared_config_path="/tmp/openflex_infer_config/plan.json",
        )
        script = command.arguments[2]

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertIn("lerobot-infer-openflex.py", script)
        self.assertNotIn("OpenFleX underlay", script)
        self.assertIn("--prepared_config=/tmp/openflex_infer_config/plan.json", script)

    def test_inference_preflight_checks_lerobot_dependencies_and_cuda_when_selected(self):
        command = SimulationTaskCommandBuilder.build_inference_preflight(
            self.config,
            model_path="/mnt/models/pretrained_model",
            schema_path="/remote/schema.yaml",
            camera_path="/remote/camera.yaml",
            device="cuda",
        )
        script = shlex.split(command.arguments[-1])[-1]

        self.assertIn("import torch, lerobot", script)
        self.assertIn("CUDA_DEVICE_REQUIRED", script)
        self.assertIn("http://127.0.0.1:8086/v1/sensors", script)
        self.assertIn("camera_base", script)
        with self.assertRaisesRegex(ValueError, "推理设备"):
            SimulationTaskCommandBuilder.build_inference_preflight(
                self.config,
                model_path="/mnt/models/pretrained_model",
                schema_path="/remote/schema.yaml",
                camera_path="/remote/camera.yaml",
                device="tpu",
            )

    def test_remote_paths_and_cli_values_are_validated_before_command_build(self):
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            SimulationTaskCommandBuilder.build_record(
                self.config,
                schema_path="schema.yaml",
                camera_path="/remote/camera.yaml",
                dataset_repo_id="openflex/demo",
                dataset_path="/remote/datasets/demo",
                task="demo",
                episodes=1,
                fps=15,
                episode_time_s=30,
                reset_time_s=0,
            )
        with self.assertRaisesRegex(ValueError, "数据集 ID"):
            SimulationTaskCommandBuilder.build_record(
                self.config,
                schema_path="/remote/schema.yaml",
                camera_path="/remote/camera.yaml",
                dataset_repo_id="../bad",
                dataset_path="/remote/datasets/demo",
                task="demo",
                episodes=1,
                fps=15,
                episode_time_s=30,
                reset_time_s=0,
            )
        with self.assertRaisesRegex(ValueError, "模型路径"):
            SimulationTaskCommandBuilder.build_inference(
                self.config,
                model_path="relative/checkpoint",
                schema_path="/remote/schema.yaml",
                camera_path="/remote/camera.yaml",
                dataset_repo_id="local/eval",
                task="demo",
                fps=15,
                episode_time_s=30,
                episodes=1,
                device="auto",
            )

    def test_local_openflex_vla_config_paths_map_to_simulation_workspace(self):
        mapped = SimulationTaskCommandBuilder.map_vla_workspace_path(
            "/media/local/openflex_ws/src/openflex_vla/config/schemas/demo.yaml",
            self.config.vla_workspace,
        )

        self.assertEqual(
            mapped,
            "/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla/config/schemas/demo.yaml",
        )


class FakeSignal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        for callback in tuple(self.callbacks):
            callback(*args)


class FakeProcess:
    def __init__(self):
        from PySide6.QtCore import QProcess

        self.readyReadStandardOutput = FakeSignal()
        self.finished = FakeSignal()
        self.errorOccurred = FakeSignal()
        self.started = FakeSignal()
        self._state = QProcess.NotRunning
        self.program = ""
        self.arguments = []
        self.writes = []

    def setProcessChannelMode(self, _mode):
        pass

    def setWorkingDirectory(self, _path):
        pass

    def setProcessEnvironment(self, _environment):
        pass

    def setProgram(self, program):
        self.program = program

    def setArguments(self, arguments):
        self.arguments = list(arguments)

    def start(self):
        from PySide6.QtCore import QProcess

        self._state = QProcess.Running
        self.started.emit()

    def state(self):
        return self._state

    def processId(self):
        return 12345

    def write(self, data):
        self.writes.append(bytes(data))
        return len(data)

    def terminate(self):
        from PySide6.QtCore import QProcess

        self._state = QProcess.NotRunning

    def kill(self):
        from PySide6.QtCore import QProcess

        self._state = QProcess.NotRunning

    def readAllStandardOutput(self):
        return b""


class SimulationTaskRunnerTest(unittest.TestCase):
    def setUp(self):
        self.config = SimulationTaskConfig(
            simulation=IsaacSimConfig(
                target_id="workstation-6000ada",
                host="100.100.2.30",
                user="1024201092WYH",
                port=22,
                key_path="",
                ros_setup="/opt/ros/humble/setup.bash",
                underlay_setup="/home/user/Robot/openflex_ws/install/setup.bash",
                repo_root="/home/user/Robot/MRS_ROBOT_sim",
                isaac_path="/home/user/isaacsim-6.0",
            ),
            vla_workspace="/home/user/openflex_all/openflex_ws",
            lerobot_python="/home/user/.conda/envs/lerobot/bin/python",
            dataset_root="/home/user/datasets/lerobot",
        )
        self.process = FakeProcess()
        self.runner = SimulationTaskRunner(lambda: self.process)

    def test_runner_owns_one_task_and_stops_remote_tty_with_interrupt(self):
        command = SimulationTaskCommandBuilder.build_vr_teleop(self.config)
        self.runner.start(self.config, command)

        self.assertTrue(self.runner.is_running)
        self.assertIs(self.runner.process, self.process)
        with self.assertRaisesRegex(RuntimeError, "任务仍在运行"):
            self.runner.start(self.config, command)

        self.runner.stop()

        self.assertEqual(self.process.writes, [b"\x03"])

    def test_runner_dispatches_episode_signal_to_active_remote_recorder_target(self):
        signal_process = FakeProcess()
        runner = SimulationTaskRunner(
            lambda: self.process, signal_process_factory=lambda: signal_process
        )
        command = SimulationTaskCommandBuilder.build_vr_teleop(self.config)
        runner.start(self.config, command)

        sent = runner.send_episode_signal(
            target_id=self.config.simulation.target_id,
            recorder_pid="24680",
            episode_signal=signal.SIGUSR2,
        )

        self.assertTrue(sent)
        self.assertEqual(signal_process.program, "ssh")
        self.assertIn("1024201092WYH@100.100.2.30", signal_process.arguments)
        self.assertIn("kill -SIGUSR2", signal_process.arguments[-1])
        self.assertIn("24680", signal_process.arguments[-1])

    def test_runner_does_not_dispatch_episode_signal_after_task_exits(self):
        from PySide6.QtCore import QProcess

        signal_processes = []

        def create_signal_process():
            process = FakeProcess()
            signal_processes.append(process)
            return process

        runner = SimulationTaskRunner(
            lambda: self.process, signal_process_factory=create_signal_process
        )
        runner.start(
            self.config, SimulationTaskCommandBuilder.build_vr_teleop(self.config)
        )
        self.process._state = QProcess.NotRunning
        self.process.finished.emit(0, QProcess.NormalExit)

        sent = runner.send_episode_signal(
            target_id=self.config.simulation.target_id,
            recorder_pid="24680",
            episode_signal=signal.SIGUSR1,
        )

        self.assertFalse(sent)
        self.assertEqual(signal_processes, [])

    def test_runner_rejects_episode_signal_for_a_different_target(self):
        runner = SimulationTaskRunner(
            lambda: self.process, signal_process_factory=FakeProcess
        )
        runner.start(
            self.config, SimulationTaskCommandBuilder.build_vr_teleop(self.config)
        )

        with self.assertRaises(ValueError):
            runner.send_episode_signal(
                target_id="another-machine",
                recorder_pid="24680",
                episode_signal=signal.SIGUSR1,
            )

    def test_runner_can_start_managed_local_command_without_simulation_ssh_config(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture("/workspace/MRS_ROBOT_arena")

        self.runner.start_local(command, "/workspace/MRS_ROBOT_arena")

        self.assertTrue(self.runner.is_running)
        self.assertIs(self.runner.process, self.process)
        self.assertEqual(self.process.program, command.program)
        self.assertEqual(self.process.arguments, command.arguments)

    def test_arena_runner_reports_starting_then_running_after_process_start(self):
        self.runner.report_starting = True
        states = []
        self.runner.state_changed.connect(states.append)
        command = ArenaTeleopCommandBuilder.build_arena_capture("/workspace/Arena")

        self.runner.start_local(command, "/workspace/Arena")

        self.assertEqual(states, ["starting", "running"])

    def test_runner_can_manage_a_remote_arena_ssh_process_with_interrupt_stop(self):
        command = ArenaTeleopCommandBuilder.build_arena_capture(
            "/home/robot/arena",
            record_dir="/data/arena/hdf5",
            remote_profile={"host": "100.100.2.20", "user": "robot", "port": 22},
            arena_client_address="100.100.2.81",
        )

        self.runner.start_remote(command)
        self.runner.stop()

        self.assertTrue(self.runner.is_running)
        self.assertEqual(self.process.program, "ssh")
        self.assertEqual(self.process.writes, [b"\x03"])

    def test_local_stop_signals_launcher_only_for_graceful_child_shutdown(self):
        command = ArenaTeleopCommandBuilder.build_ros_bridge(
            "/workspace/MRS_ROBOT_arena",
            "/workspace/openflex_ws/install/setup.bash",
            ros_setup="/machine/ros/setup.bash",
        )
        self.runner.start_local(command, "/workspace/MRS_ROBOT_arena")

        with (
            patch("openflex_gui.simulation_tasks.os.kill") as kill,
            patch("openflex_gui.simulation_tasks.os.killpg") as killpg,
            patch("openflex_gui.simulation_tasks.os.getpgid") as getpgid,
            patch("openflex_gui.simulation_tasks.QTimer.singleShot"),
        ):
            self.runner.stop()

        kill.assert_called_once_with(12345, signal.SIGINT)
        killpg.assert_not_called()
        getpgid.assert_not_called()

    def test_runner_clears_process_after_remote_task_finishes(self):
        from PySide6.QtCore import QProcess

        self.runner.start(self.config, SimulationTaskCommandBuilder.build_vr_teleop(self.config))
        self.process._state = QProcess.NotRunning
        self.process.finished.emit(0, QProcess.NormalExit)

        self.assertFalse(self.runner.is_running)
        self.assertIsNone(self.runner.process)


if __name__ == "__main__":
    unittest.main()
