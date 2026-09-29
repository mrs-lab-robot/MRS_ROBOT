import os
from pathlib import Path
import shlex
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QProcess

from openflex_gui.isaacsim_workflow import (
    IsaacSimCommandBuilder,
    IsaacSimConfig,
    IsaacSimRunner,
    SIMULATION_TARGETS,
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
        self.readyReadStandardOutput = FakeSignal()
        self.started = FakeSignal()
        self.finished = FakeSignal()
        self.errorOccurred = FakeSignal()
        self.process_state = QProcess.NotRunning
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
        self.process_state = QProcess.Running
        self.started.emit()

    def state(self):
        return self.process_state

    def processId(self):
        return 1234

    def write(self, data):
        self.writes.append(bytes(data))
        return len(data)

    def terminate(self):
        self.process_state = QProcess.NotRunning

    def kill(self):
        self.process_state = QProcess.NotRunning

    def waitForFinished(self, _timeout_ms):
        self.process_state = QProcess.NotRunning
        return True


class IsaacSimWorkflowTest(unittest.TestCase):

    def test_6000_profile_defaults_to_the_renamed_sim_repository(self):
        self.assertEqual(
            SIMULATION_TARGETS["workstation-6000ada"]["repo_root"],
            "/home/1024201092WYH/Robot/MRS_ROBOT_sim",
        )
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.ros_setup = self.root / "ros setup.bash"
        self.underlay_setup = self.root / "OpenFleX underlay" / "setup.bash"
        self.repo = self.root / "Isaac Sim robot"
        self.ros_setup.parent.mkdir(parents=True, exist_ok=True)
        self.underlay_setup.parent.mkdir(parents=True, exist_ok=True)
        (self.repo / "install").mkdir(parents=True)
        (self.repo / "isaac_sim_core").mkdir()
        (self.repo / "ros2_pkgs/openflex_isaac_sim/openflex_isaac_bringup/launch").mkdir(
            parents=True
        )
        (self.repo / "install/setup.bash").write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}I"\n', encoding="utf-8"
        )
        (self.repo / "ros2_pkgs/openflex_isaac_sim/openflex_isaac_bringup/launch/sim.launch.py").touch()
        self.package_share = (
            self.repo / "install/openflex_isaac_bringup/share/openflex_isaac_bringup"
        )
        (self.package_share / "launch").mkdir(parents=True)
        (self.package_share / "launch/sim.launch.py").touch()
        self.ros_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}R"\n', encoding="utf-8"
        )
        self.underlay_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}U"\n', encoding="utf-8"
        )
        self.isaac = self.root / "Isaac Sim 6.0"
        self.isaac.mkdir()
        bundled_loader = (
            self.isaac / "extscache/omni.gpu_foundation-test/bin/deps/libvulkan.so.1"
        )
        bundled_loader.parent.mkdir(parents=True, exist_ok=True)
        bundled_loader.touch()
        python_sh = self.isaac / "python.sh"
        python_sh.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$VULKAN_PROBE_OUTPUT\"\n"
            "exit \"${VULKAN_PROBE_EXIT:-0}\"\n",
            encoding="utf-8",
        )
        python_sh.chmod(0o755)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        ros2 = self.bin_dir / "ros2"
        ros2.write_text(
            "#!/bin/sh\n"
            "printf '%s:%s\\n' \"$SIM_TEST_ORDER\" \"$*\" > \"$SIM_TEST_MARKER\"\n"
            "if [ -n \"${SIM_TEST_ENV_MARKER:-}\" ]; then "
            "printf '%s|%s\\n' \"${DISPLAY:-}\" \"${XAUTHORITY:-}\" > \"$SIM_TEST_ENV_MARKER\"; fi\n"
            "printf '%s\\n' \"$SIM_TEST_PACKAGE_SHARE\"\n",
            encoding="utf-8",
        )
        ros2.chmod(0o755)

    def tearDown(self):
        self.temp_dir.cleanup()

    def config(self, **changes):
        values = {
            "target_id": "local",
            "host": "",
            "user": "",
            "port": 22,
            "key_path": "",
            "ros_setup": str(self.ros_setup),
            "underlay_setup": str(self.underlay_setup),
            "repo_root": str(self.repo),
            "isaac_path": str(self.isaac),
            "ros_domain_id": 49,
            "sensor_profile": "none",
            "headless": True,
            "render_hz": 30,
            "physics_hz": 120,
        }
        values.update(changes)
        return IsaacSimConfig(**values)

    def test_local_preflight_executes_sources_and_checks_the_real_launch_prerequisites(self):
        command = IsaacSimCommandBuilder.build_preflight(self.config())
        marker = self.root / "preflight marker"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(marker),
            "SIM_TEST_REPO": str(self.repo),
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_ORDER": "",
            "VULKAN_PROBE_OUTPUT": "VULKAN_NVIDIA_GPU vendor=0x10de name=Test RTX",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ISAACSIM_PREFLIGHT_OK", result.stdout)
        self.assertIn("VULKAN_NVIDIA_GPU", result.stdout)
        self.assertEqual(
            marker.read_text(encoding="utf-8"),
            "RUI:pkg prefix --share openflex_isaac_bringup\n",
        )

    def test_preflight_accepts_ros_packages_in_a_separate_workspace_from_asset_repo(self):
        robot_repo = self.root / "Robot" / "MRS_ROBOT_sim"
        (robot_repo / "isaac_sim_core").mkdir(parents=True)
        workspace_install = self.root / "Robot" / "openflex_ws" / "install"
        workspace_setup = workspace_install / "setup.bash"
        workspace_setup.parent.mkdir(parents=True)
        workspace_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}W"\n', encoding="utf-8"
        )
        package_share = (
            workspace_install / "openflex_isaac_bringup/share/openflex_isaac_bringup"
        )
        (package_share / "launch").mkdir(parents=True)
        (package_share / "launch/sim.launch.py").touch()

        command = IsaacSimCommandBuilder.build_preflight(self.config(
            underlay_setup=str(workspace_setup), repo_root=str(robot_repo)
        ))
        marker = self.root / "split workspace marker"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(marker),
            "SIM_TEST_REPO": str(robot_repo),
            "SIM_TEST_PACKAGE_SHARE": str(package_share),
            "SIM_TEST_ORDER": "",
            "VULKAN_PROBE_OUTPUT": "VULKAN_NVIDIA_GPU vendor=0x10de name=Test RTX",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ISAACSIM_PREFLIGHT_OK", result.stdout)
        self.assertEqual(
            marker.read_text(encoding="utf-8"),
            "RW:pkg prefix --share openflex_isaac_bringup\n",
        )

    def test_remote_headless_launch_does_not_inherit_display_authorization(self):
        command = IsaacSimCommandBuilder.build_launch(self.config(
            target_id="workstation-6000ada", host="100.100.2.30",
            user="1024201092WYH", headless=True, display=":0",
        ))
        remote_command = shlex.split(command.arguments[-1])
        marker = self.root / "remote display environment"
        remote_home = self.root / "remote home"
        remote_home.mkdir()
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "HOME": str(remote_home),
            "DISPLAY": ":77",
            "XAUTHORITY": "/tmp/stale-xauthority",
            "SIM_TEST_MARKER": str(self.root / "remote launch marker"),
            "SIM_TEST_ENV_MARKER": str(marker),
            "SIM_TEST_REPO": str(self.repo),
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_ORDER": "",
        })

        result = subprocess.run(
            remote_command, env=environment, text=True,
            capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            marker.read_text(encoding="utf-8"),
            "|\n",
        )

    def test_preflight_fails_when_vulkan_has_no_nvidia_gpu(self):
        command = IsaacSimCommandBuilder.build_preflight(self.config())
        marker = self.root / "preflight marker without RTX"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(marker),
            "SIM_TEST_REPO": str(self.repo),
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_ORDER": "",
            "VULKAN_PROBE_OUTPUT": "VULKAN_NO_NVIDIA_DEVICE found=llvmpipe",
            "VULKAN_PROBE_EXIT": "5",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("VULKAN_NO_NVIDIA_DEVICE", result.stdout)
        self.assertIn("RTX", result.stderr)
        self.assertFalse(marker.exists())

    def test_preflight_fails_closed_when_isaac_python_is_missing(self):
        command = IsaacSimCommandBuilder.build_preflight(
            self.config(isaac_path=str(self.root / "missing Isaac"))
        )
        environment = os.environ.copy()
        environment["PATH"] = f"{self.bin_dir}:{environment['PATH']}"
        environment["SIM_TEST_MARKER"] = str(self.root / "marker")
        environment["SIM_TEST_REPO"] = str(self.repo)
        environment["SIM_TEST_ORDER"] = ""

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("python.sh", result.stderr)

    def test_preflight_checks_headless_rtx_render_device_permissions(self):
        command = IsaacSimCommandBuilder.build_preflight(self.config())
        shell = command.arguments[-1]

        self.assertIn("/dev/dri/renderD*", shell)
        self.assertIn('[ ! -r "$device" ]', shell)
        self.assertIn('[ ! -w "$device" ]', shell)
        self.assertIn("加入 render 组并重新登录", shell)

    def test_local_launch_starts_the_sensor_free_core_and_robot(self):
        command = IsaacSimCommandBuilder.build_launch(
            self.config(headless=False, render_hz=24,
                        physics_hz=100, ros_domain_id=73)
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        shell = command.arguments[-1]
        self.assertIn("ros2 launch openflex_isaac_bringup sim.launch.py", shell)
        self.assertIn("sensor_profile:=none", shell)
        self.assertIn("headless:=false", shell)
        self.assertIn("render_hz:=24", shell)
        self.assertIn("physics_hz:=100", shell)
        self.assertIn("ros_domain_id:=73", shell)
        self.assertIn("sensor_control_port:=8086", shell)
        self.assertIn("ROS_LOCALHOST_ONLY=1", shell)

    def test_sensor_lifecycle_commands_use_loopback_api_and_validate_sensor_id(self):
        status = IsaacSimCommandBuilder.build_sensor_status(self.config())
        create = IsaacSimCommandBuilder.build_sensor_lifecycle(
            self.config(sensor_control_port=8123), "camera_head", "create"
        )
        destroy = IsaacSimCommandBuilder.build_sensor_lifecycle(
            self.config(sensor_control_port=8123), "camera_head", "destroy"
        )

        self.assertEqual(status.program, "/usr/bin/setsid")
        self.assertIn("http://127.0.0.1:8086/v1/sensors", status.arguments[-1])
        self.assertIn("http://127.0.0.1:8123/v1/sensors/camera_head", create.arguments[-1])
        self.assertIn('"action":"create"', create.arguments[-1])
        self.assertIn('"action":"destroy"', destroy.arguments[-1])
        self.assertNotIn("0.0.0.0", create.arguments[-1])
        with self.assertRaisesRegex(ValueError, "sensor"):
            IsaacSimCommandBuilder.build_sensor_lifecycle(
                self.config(), "../camera", "create"
            )
        with self.assertRaisesRegex(ValueError, "action"):
            IsaacSimCommandBuilder.build_sensor_lifecycle(
                self.config(), "camera_head", "restart"
            )

    def test_launch_keeps_generated_urdf_in_user_cache_not_inside_repository(self):
        command = IsaacSimCommandBuilder.build_launch(self.config())
        shell = command.arguments[-1]

        self.assertIn(
            'export ISAACSIM_ROBOT_GENERATED_DIR="${ISAACSIM_ROBOT_GENERATED_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/mrs_robot/isaacsim_generated}"',
            shell,
        )
        self.assertNotIn(str(self.repo / "reports/runtime/generated"), shell)

    def test_remote_launch_uses_ssh_agent_or_key_without_embedding_a_password(self):
        key = self.root / "ssh key"
        key.touch()
        command = IsaacSimCommandBuilder.build_launch(self.config(
            target_id="workstation-4090", host="100.100.2.20", user="1024201092WYH",
            key_path=str(key),
        ))

        self.assertEqual(command.program, "ssh")
        self.assertIn("-tt", command.arguments)
        self.assertIn("BatchMode=yes", command.arguments)
        self.assertIn("-i", command.arguments)
        self.assertIn("1024201092WYH@100.100.2.20", command.arguments)
        self.assertIn("sensor_profile:=none", command.arguments[-1])
        self.assertNotIn("123", " ".join(command.arguments))

    def test_runner_stops_a_remote_ssh_tty_with_ctrl_c_not_a_broad_process_kill(self):
        process = FakeProcess()
        runner = IsaacSimRunner(process_factory=lambda: process)
        with patch("openflex_gui.isaacsim_workflow.QTimer.singleShot"):
            runner.start(self.config(
                target_id="workstation-4090", host="100.100.2.20", user="1024201092WYH"
            ))
            runner.stop()

        self.assertEqual(process.program, "ssh")
        self.assertIn("-tt", process.arguments)
        self.assertEqual(process.writes, [b"\x03"])

    def test_runner_interrupts_only_the_local_launch_process_group(self):
        process = FakeProcess()
        runner = IsaacSimRunner(process_factory=lambda: process)
        with patch("openflex_gui.isaacsim_workflow.QTimer.singleShot"), \
                patch("openflex_gui.isaacsim_workflow.os.getpgid", return_value=1234), \
                patch("openflex_gui.isaacsim_workflow.os.killpg") as kill_group:
            runner.start(self.config())
            runner.stop()

        kill_group.assert_called_once_with(1234, signal.SIGINT)
        self.assertEqual(process.writes, [])

    def test_rejects_shell_injection_invalid_profile_and_out_of_range_ros_domain(self):
        with self.assertRaisesRegex(ValueError, "主机地址"):
            IsaacSimCommandBuilder.build_preflight(self.config(
                target_id="workstation-4090", host="100.100.2.20;touch /tmp/pwned",
                user="trainer",
            ))
        with self.assertRaisesRegex(ValueError, "sensor_profile"):
            IsaacSimCommandBuilder.build_launch(self.config(sensor_profile="everything"))
        with self.assertRaisesRegex(ValueError, "ROS Domain ID"):
            IsaacSimCommandBuilder.build_launch(self.config(ros_domain_id=300))


if __name__ == "__main__":
    unittest.main()
