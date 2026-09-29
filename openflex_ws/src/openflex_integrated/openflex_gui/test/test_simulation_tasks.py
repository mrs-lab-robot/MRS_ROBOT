import json
import shlex
import subprocess
import sys
import unittest

from openflex_gui.isaacsim_workflow import IsaacSimConfig
from openflex_gui.simulation_tasks import (
    SimulationTaskCommandBuilder,
    SimulationTaskConfig,
    SimulationTaskRunner,
)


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
            repo_root="/home/1024201092WYH/Robot/isaacsim_robot",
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

    def test_vr_teleop_is_a_separate_long_running_simulation_ros_task(self):
        command = SimulationTaskCommandBuilder.build_vr_teleop(self.config)

        self.assertEqual(command.program, "ssh")
        self.assertIn("-tt", command.arguments)
        self.assertIn("ros2 launch openflex_isaac_bringup vr_teleop.launch.py", command.arguments[-1])
        self.assertIn("ip -4 -o addr show scope global", command.arguments[-1])
        self.assertIn("ROS PC IP Address", command.arguments[-1])
        self.assertIn("5100/UDP", command.arguments[-1])
        self.assertIn("ROS_DOMAIN_ID=49", command.arguments[-1])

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

    def test_topic_preflight_requires_a_live_publisher_not_just_a_graph_name(self):
        checks = SimulationTaskCommandBuilder._topic_checks(("/joint_states",))
        script = "\n".join(checks)

        self.assertIn("ros2 topic info", script)
        self.assertIn("Publisher count:", script)

    def test_live_topic_probe_is_bounded_and_checks_topics_in_small_parallel_batches(self):
        script = "\n".join(SimulationTaskCommandBuilder._live_topic_checks((
            "/joint_states", "/pico_left_controller/pose", "/cmd_vel",
        )))

        self.assertIn("xargs -P 4 -n 1 sh -c", script)
        self.assertIn('timeout 3s ros2 topic echo --once "$0"', script)
        self.assertIn('MISSING_LIVE_STREAMS="$(printf', script)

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

        self.assertIn("timeout 3s ros2 topic echo --once", script)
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
        )
        script = command.arguments[2]

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertIn("lerobot-infer-openflex.py", script)
        self.assertNotIn("OpenFleX underlay", script)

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
                repo_root="/home/user/Robot/isaacsim_robot",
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

    def test_runner_clears_process_after_remote_task_finishes(self):
        from PySide6.QtCore import QProcess

        self.runner.start(self.config, SimulationTaskCommandBuilder.build_vr_teleop(self.config))
        self.process._state = QProcess.NotRunning
        self.process.finished.emit(0, QProcess.NormalExit)

        self.assertFalse(self.runner.is_running)
        self.assertIsNone(self.runner.process)


if __name__ == "__main__":
    unittest.main()
