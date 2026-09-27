import os
from pathlib import Path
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
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.ros_setup = self.root / "ros setup.bash"
        self.underlay_setup = self.root / "OpenFleX underlay" / "setup.bash"
        self.repo = self.root / "Isaac Sim robot"
        self.ros_setup.parent.mkdir(parents=True, exist_ok=True)
        self.underlay_setup.parent.mkdir(parents=True, exist_ok=True)
        (self.repo / "install").mkdir(parents=True)
        (self.repo / "ros2_pkgs/openflex_isaac_sim/openflex_isaac_bringup/launch").mkdir(
            parents=True
        )
        (self.repo / "install/setup.bash").write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}I"\n', encoding="utf-8"
        )
        (self.repo / "ros2_pkgs/openflex_isaac_sim/openflex_isaac_bringup/launch/sim.launch.py").touch()
        self.ros_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}R"\n', encoding="utf-8"
        )
        self.underlay_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}U"\n', encoding="utf-8"
        )
        self.isaac = self.root / "Isaac Sim 6.0"
        self.isaac.mkdir()
        python_sh = self.isaac / "python.sh"
        python_sh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        python_sh.chmod(0o755)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        ros2 = self.bin_dir / "ros2"
        ros2.write_text(
            "#!/bin/sh\n"
            "printf '%s:%s\\n' \"$SIM_TEST_ORDER\" \"$*\" > \"$SIM_TEST_MARKER\"\n"
            "printf '%s\\n' \"$SIM_TEST_REPO/install\"\n",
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
            "sensor_profile": "full",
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
            "SIM_TEST_ORDER": "",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ISAACSIM_PREFLIGHT_OK", result.stdout)
        self.assertEqual(marker.read_text(encoding="utf-8"), "RUI:pkg prefix openflex_isaac_bringup\n")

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

    def test_local_launch_uses_selected_sensor_profile_timing_and_domain(self):
        command = IsaacSimCommandBuilder.build_launch(
            self.config(sensor_profile="lidar", headless=False, render_hz=24,
                        physics_hz=100, ros_domain_id=73)
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        shell = command.arguments[-1]
        self.assertIn("ros2 launch openflex_isaac_bringup sim.launch.py", shell)
        self.assertIn("sensor_profile:=lidar", shell)
        self.assertIn("headless:=false", shell)
        self.assertIn("render_hz:=24", shell)
        self.assertIn("physics_hz:=100", shell)
        self.assertIn("ros_domain_id:=73", shell)
        self.assertIn("ROS_LOCALHOST_ONLY=1", shell)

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
        self.assertIn("sensor_profile:=full", command.arguments[-1])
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
