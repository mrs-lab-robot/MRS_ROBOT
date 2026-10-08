import os
import importlib.util
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import types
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
            "/home/1024201092WYH/Robot/isaacsim_robot",
        )
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.ros_setup = self.root / "ros setup.bash"
        self.underlay_setup = self.root / "OpenFleX underlay" / "setup.bash"
        self.isaac_ros2_utils_setup = self.root / "Isaac ROS utils" / "setup.bash"
        self.repo = self.root / "Isaac Sim robot"
        self.ros_setup.parent.mkdir(parents=True, exist_ok=True)
        self.underlay_setup.parent.mkdir(parents=True, exist_ok=True)
        self.isaac_ros2_utils_setup.parent.mkdir(parents=True, exist_ok=True)
        (self.repo / "install").mkdir(parents=True)
        (self.repo / "isaac_sim_core").mkdir()
        (self.repo / "ros2_pkgs/openflex_isaac_sim/openflex_isaac_bringup/launch").mkdir(
            parents=True
        )
        (self.repo / "install/setup.bash").write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}I"\n', encoding="utf-8"
        )
        (self.repo / "install/local_setup.bash").write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}I"\n', encoding="utf-8"
        )
        (self.repo / "ros2_pkgs/openflex_isaac_sim/openflex_isaac_bringup/launch/sim.launch.py").touch()
        self.package_share = (
            self.repo / "install/openflex_isaac_bringup/share/openflex_isaac_bringup"
        )
        (self.package_share / "launch").mkdir(parents=True)
        (self.package_share / "launch/sim.launch.py").touch()
        (self.package_share / "launch/rviz_only.launch.py").touch()
        (self.package_share / "rviz").mkdir()
        (self.package_share / "rviz/robot_control_only.rviz").touch()
        (self.package_share / "rviz/sensor_monitor.rviz").touch()
        (self.package_share / "plugins").mkdir()
        (self.package_share / "plugins/rviz_panel_plugin.xml").touch()
        self.description_share = (
            self.repo / "install/openflex_isaac_description/share/openflex_isaac_description"
        )
        (self.description_share / "urdf").mkdir(parents=True)
        (self.description_share / "urdf/openflex_robot.urdf.xacro").touch()
        self.panel_share = self.root / "OpenFleX share/lift_slide_panel"
        (self.panel_share / "config").mkdir(parents=True)
        (self.panel_share / "config/plugin_description.xml").touch()
        self.ros_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}R"\n', encoding="utf-8"
        )
        self.underlay_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}U"\n', encoding="utf-8"
        )
        self.isaac_ros2_utils_setup.write_text(
            'export SIM_TEST_ORDER="${SIM_TEST_ORDER}X"\n', encoding="utf-8"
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
            "if [ \"$1\" = pkg ] && [ \"$2\" = prefix ] && [ \"$4\" = openflex_isaac_description ]; then "
            "printf '%s\\n' \"${SIM_TEST_DESCRIPTION_SHARE:-$SIM_TEST_REPO/install/openflex_isaac_description/share/openflex_isaac_description}\"; exit 0; fi\n"
            "printf '%s:%s\\n' \"$SIM_TEST_ORDER\" \"$*\" > \"$SIM_TEST_MARKER\"\n"
            "if [ -n \"${SIM_TEST_ENV_MARKER:-}\" ]; then "
            "printf '%s|%s\\n' \"${DISPLAY:-}\" \"${XAUTHORITY:-}\" > \"$SIM_TEST_ENV_MARKER\"; fi\n"
            "if [ \"${4:-}\" = lift_slide_panel ]; then "
            "printf '%s\\n' \"$SIM_TEST_PANEL_SHARE\"; "
            "else printf '%s\\n' \"$SIM_TEST_PACKAGE_SHARE\"; fi\n",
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
            "isaac_ros2_utils_setup": "",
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

    def test_localization_launch_uses_selected_mode_and_isolates_estimator_odom(self):
        fast_livo_share = self.root / "fast_livo share"
        (fast_livo_share / "launch").mkdir(parents=True)
        (fast_livo_share / "config").mkdir()
        (fast_livo_share / "launch/swerve_lio.launch.py").touch()
        for mode in ("navigation", "mapping"):
            (fast_livo_share / f"config/livo_{mode}.yaml").write_text(
                "/**:\n  ros__parameters:\n    lidar_en: 1\n", encoding="utf-8"
            )
            (fast_livo_share / f"config/bridge_{mode}.yaml").write_text(
                "/**:\n  ros__parameters:\n    lio_odom_topic: lio_odom\n"
                f"    world_frame: {'map' if mode == 'mapping' else 'odom'}\n",
                encoding="utf-8",
            )
        ros2 = self.bin_dir / "ros2"
        ros2.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = pkg ]; then echo \"$SIM_TEST_FAST_LIVO_SHARE\"; exit 0; fi\n"
            "if [ \"$1\" = topic ]; then\n"
            "  if [ \"$2\" = list ]; then printf '%s\\n' /livox/lidar /livox/imu; exit 0; fi\n"
            "  if [ \"$2\" = info ]; then\n"
            "    if [ \"$3\" = /livox/lidar ]; then type=\"${SIM_TEST_LIVOX_TOPIC_TYPE:-livox_ros_driver2/msg/CustomMsg}\"; "
            "else type=sensor_msgs/msg/Imu; fi\n"
            "    printf 'Type: %s\\nPublisher count: 1\\n' \"$type\"; exit 0\n"
            "  fi\n"
            "fi\n"
            "if [ \"$1\" = launch ]; then\n"
            "  printf '%s\\n' \"$*\" > \"$SIM_TEST_LAUNCH_MARKER\"\n"
            "  for arg in \"$@\"; do case \"$arg\" in bridge_params_file:=*) bridge=\"${arg#*=}\";; esac; done\n"
            "  cat \"$bridge\" >> \"$SIM_TEST_LAUNCH_MARKER\"\n"
            "  exit 0\n"
            "fi\n"
            "exit 23\n",
            encoding="utf-8",
        )
        ros2.chmod(0o755)
        curl = self.bin_dir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' '{\"ready\":true,\"sensors\":{\"lidar\":{\"state\":\"active\",\"active\":true},\"imu\":{\"state\":\"active\",\"active\":true}}}'\n",
            encoding="utf-8",
        )
        curl.chmod(0o755)
        marker = self.root / "fast lio launch marker"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_FAST_LIVO_SHARE": str(fast_livo_share),
            "SIM_TEST_LAUNCH_MARKER": str(marker),
        })
        build_localization = getattr(IsaacSimCommandBuilder, "build_localization", None)
        self.assertTrue(callable(build_localization), "simulation localization command builder is missing")

        for mode in ("navigation", "mapping"):
            with self.subTest(mode=mode):
                command = build_localization(self.config(), mode)
                self.assertIn("livox_ros_driver2/msg/CustomMsg", command.arguments[-1])
                result = subprocess.run(
                    [command.program, *command.arguments], env=environment,
                    text=True, capture_output=True, check=False,
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                launch_record = marker.read_text(encoding="utf-8")
                self.assertIn(f"livo_{mode}.yaml", launch_record)
                expected_world_frame = "map" if mode == "mapping" else "odom"
                self.assertIn(f"world_frame: {expected_world_frame}", launch_record)
                self.assertIn("lio_odom_topic: lio_odom_estimated", launch_record)
                self.assertNotIn("lio_odom_topic: lio_odom\n", launch_record)

        marker.unlink(missing_ok=True)
        environment["SIM_TEST_LIVOX_TOPIC_TYPE"] = "sensor_msgs/msg/PointCloud2"
        command = build_localization(self.config(), "navigation")
        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 8)
        self.assertIn("ROS 类型不匹配", result.stderr)
        self.assertFalse(marker.exists(), "FAST-LIO must not start with an incompatible LiDAR type")

    def test_localization_launch_rejects_unknown_mode(self):
        build_localization = getattr(IsaacSimCommandBuilder, "build_localization", None)
        self.assertTrue(callable(build_localization), "simulation localization command builder is missing")
        with self.assertRaisesRegex(ValueError, "navigation 或 mapping"):
            build_localization(self.config(), "slam")

    def test_rviz_launch_uses_its_own_gui_process_and_simulation_ros_domain(self):
        command = IsaacSimCommandBuilder.build_rviz(
            self.config(ros_domain_id=57, display=":7")
        )
        marker = self.root / "rviz launch marker"
        display_marker = self.root / "rviz display marker"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(marker),
            "SIM_TEST_ENV_MARKER": str(display_marker),
            "SIM_TEST_ORDER": "",
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_PANEL_SHARE": str(self.panel_share),
            "DISPLAY": ":1",
            "XAUTHORITY": "/run/user/1000/gdm/Xauthority",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            marker.read_text(encoding="utf-8"),
                "RUI:launch openflex_isaac_bringup rviz_only.launch.py "
                "simulation_mode:=true joint_states_topic:=/joint_states "
                "position_command_topic:=/lift_position_controller/commands "
                "ros_domain_id:=57 ros_localhost_only:=1 "
                "show_cameras:=false show_lidar:=false\n",
            )
        self.assertEqual(
            display_marker.read_text(encoding="utf-8"),
            ":1|/run/user/1000/gdm/Xauthority\n",
        )

    def test_rviz_command_defaults_to_control_only_and_accepts_optional_sensor_views(self):
        default_command = IsaacSimCommandBuilder.build_rviz(self.config())
        camera_command = IsaacSimCommandBuilder.build_rviz(
            self.config(), show_cameras=True
        )
        lidar_command = IsaacSimCommandBuilder.build_rviz(
            self.config(), show_lidar=True
        )
        both_command = IsaacSimCommandBuilder.build_rviz(
            self.config(), show_cameras=True, show_lidar=True
        )

        self.assertIn("show_cameras:=false", default_command.arguments[-1])
        self.assertIn("show_lidar:=false", default_command.arguments[-1])
        self.assertIn("show_cameras:=true", camera_command.arguments[-1])
        self.assertIn("show_lidar:=false", camera_command.arguments[-1])
        self.assertIn("show_cameras:=false", lidar_command.arguments[-1])
        self.assertIn("show_lidar:=true", lidar_command.arguments[-1])
        self.assertIn("show_cameras:=true", both_command.arguments[-1])
        self.assertIn("show_lidar:=true", both_command.arguments[-1])
        self.assertNotIn("rviz_layout:=", default_command.arguments[-1])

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

    def test_preflight_rejects_description_resolved_from_a_different_workspace(self):
        command = IsaacSimCommandBuilder.build_preflight(self.config())
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(self.root / "stale description marker"),
            "SIM_TEST_REPO": str(self.repo),
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_DESCRIPTION_SHARE": "/home/y/Robot/OpenFlex_ws/install/openflex_isaac_description/share/openflex_isaac_description",
            "SIM_TEST_ORDER": "",
            "VULKAN_PROBE_OUTPUT": "VULKAN_NVIDIA_GPU vendor=0x10de name=Test RTX",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("openflex_isaac_description", result.stderr)
        self.assertIn("所选仿真仓库", result.stderr)

    def test_preflight_sources_optional_isaac_ros_utils_before_openflex_overlay(self):
        command = IsaacSimCommandBuilder.build_preflight(self.config(
            isaac_ros2_utils_setup=str(self.isaac_ros2_utils_setup),
        ))
        marker = self.root / "preflight optional underlay marker"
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
        self.assertEqual(
            marker.read_text(encoding="utf-8"),
            "RXUI:pkg prefix --share openflex_isaac_bringup\n",
        )

    def test_local_preflight_finds_vulkan_loader_for_python_package_install(self):
        launcher_root = self.root / "Isaac Sim shim"
        launcher_root.mkdir()
        package_root = self.root / "python environment" / "site-packages" / "isaacsim"
        bundled_loader = (
            package_root / "extscache/omni.gpu_foundation-test/bin/deps/libvulkan.so.1"
        )
        bundled_loader.parent.mkdir(parents=True)
        bundled_loader.touch()
        python_sh = launcher_root / "python.sh"
        python_sh.write_text(
            "#!/bin/sh\n"
            "case \"${2:-}\" in *isaacsim*) "
            "printf '%s\\n' \"$SIM_TEST_ISAACSIM_PACKAGE_ROOT\"; exit 0;; esac\n"
            "printf '%s\\n' \"$VULKAN_PROBE_OUTPUT\"\n"
            "exit \"${VULKAN_PROBE_EXIT:-0}\"\n",
            encoding="utf-8",
        )
        python_sh.chmod(0o755)

        command = IsaacSimCommandBuilder.build_preflight(
            self.config(isaac_path=str(launcher_root))
        )
        marker = self.root / "pip preflight marker"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(marker),
            "SIM_TEST_REPO": str(self.repo),
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_ISAACSIM_PACKAGE_ROOT": str(package_root),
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
            "RUI:pkg prefix --share openflex_isaac_bringup\n",
        )

    def test_preflight_fails_when_rest_runner_dependency_is_missing(self):
        failing_bin = self.root / "missing dependency bin"
        failing_bin.mkdir()
        ros2 = failing_bin / "ros2"
        ros2.write_text(
            "#!/bin/sh\n"
            "if [ \"$4\" = \"isaac_ros2_scripts\" ]; then "
            "echo 'isaac_ros2_scripts not found' >&2; exit 1; fi\n"
            "printf '%s\\n' \"$SIM_TEST_PACKAGE_SHARE\"\n",
            encoding="utf-8",
        )
        ros2.chmod(0o755)
        command = IsaacSimCommandBuilder.build_preflight(self.config())
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{failing_bin}:{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "VULKAN_PROBE_OUTPUT": "VULKAN_NVIDIA_GPU vendor=0x10de name=Test RTX",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("isaac_ros2_scripts", result.stderr)
        self.assertNotIn("ISAACSIM_PREFLIGHT_OK", result.stdout)

    def test_python_package_install_adds_humble_bridge_libraries_to_runtime_path(self):
        project_root = Path(__file__).resolve().parents[5]
        script_path = (
            project_root / "MRS_ROBOT_sim/ros2_pkgs/openflex_isaac_sim"
            / "openflex_isaac_bringup/scripts/start_robot_control_sim.py"
        )
        spec = importlib.util.spec_from_file_location(
            "test_start_robot_control_sim", script_path
        )
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)

        shim_root = self.root / "Isaac Sim shim"
        shim_root.mkdir()
        (shim_root / "python.sh").touch()
        package_root = self.root / "site-packages" / "isaacsim"
        bridge_lib = package_root / "exts/isaacsim.ros2.bridge/humble/lib"
        bridge_lib.mkdir(parents=True)
        fake_isaacsim = types.ModuleType("isaacsim")
        fake_isaacsim.__file__ = str(package_root / "__init__.py")

        with patch.dict(sys.modules, {"isaacsim": fake_isaacsim}), patch.dict(
            os.environ,
            {
                "ISAACSIM_PATH": str(shim_root),
                "LD_LIBRARY_PATH": "/existing/runtime/libraries",
                "PYTHONPATH": "/opt/ros/humble/lib/python3.10/site-packages",
                "AMENT_PREFIX_PATH": "",
            },
        ):
            runtime._clean_isaac_runtime_environment()
            library_path = os.environ["LD_LIBRARY_PATH"].split(os.pathsep)

        self.assertEqual(library_path[:2], [str(bridge_lib), "/existing/runtime/libraries"])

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
        description_share = (
            workspace_install / "openflex_isaac_description/share/openflex_isaac_description"
        )
        (description_share / "urdf").mkdir(parents=True)
        (description_share / "urdf/openflex_robot.urdf.xacro").touch()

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
            "SIM_TEST_DESCRIPTION_SHARE": str(description_share),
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

    def test_local_gui_launch_preserves_the_active_desktop_display_and_authority(self):
        command = IsaacSimCommandBuilder.build_launch(
            self.config(headless=False, display=":0")
        )
        environment_marker = self.root / "local GUI display environment"
        environment = os.environ.copy()
        environment.update({
            "PATH": f"{self.bin_dir}:{environment['PATH']}",
            "SIM_TEST_MARKER": str(self.root / "local GUI launch marker"),
            "SIM_TEST_ENV_MARKER": str(environment_marker),
            "SIM_TEST_PACKAGE_SHARE": str(self.package_share),
            "SIM_TEST_ORDER": "",
            "DISPLAY": ":1",
            "XAUTHORITY": "/run/user/1000/gdm/Xauthority",
        })

        result = subprocess.run(
            [command.program, *command.arguments], env=environment,
            text=True, capture_output=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            environment_marker.read_text(encoding="utf-8"),
            ":1|/run/user/1000/gdm/Xauthority\n",
        )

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
