import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from openflex_gui.arena_runtime import ArenaRuntimeController

REPO_ROOT = Path(__file__).resolve().parents[5]


class Settings:
    def __init__(self):
        self.values = {}
        self.sync_count = 0

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        self.sync_count += 1


class Runner:
    def __init__(self):
        self.is_running = False
        self.starts = []
        self.remote_starts = []
        self.stop_count = 0
        self.finished = Signal()

    def start_local(self, command, working_directory):
        self.starts.append((command, working_directory))
        self.is_running = True

    def start_remote(self, command):
        self.remote_starts.append(command)
        self.is_running = True

    def stop(self):
        self.stop_count += 1

    def finish(self):
        self.is_running = False
        self.finished.emit(0)


class Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        for callback in self.callbacks:
            callback(*args)


class ArenaRuntimeControllerTest(unittest.TestCase):
    def test_start_all_serializes_arena_options_and_runs_start_script(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "arena"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts/teleop_vr_openflex.py").touch()
            python_path = Path(temp_dir) / "arena-python"
            python_path.touch()
            python_path.chmod(0o755)
            config_path = Path(temp_dir) / "run.yaml"
            runner = Runner()
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(python_path),
                settings=Settings(), kit_runner=runner, ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                task_id_getter=lambda: "openflex_dual_arm_box_transport",
                random_seed_getter=lambda: 17,
                episodes_getter=lambda: 4,
                enable_cameras_getter=lambda: True,
                headless_getter=lambda: True,
                render_hz_getter=lambda: 45,
                physics_hz_getter=lambda: 90,
                record_dir_getter=lambda: str(Path(temp_dir) / "episodes"),
                log=lambda _message: None, refresh_buttons=lambda: None,
            )

            with patch("openflex_gui.arena_runtime.RUN_CONFIG_PATH", config_path, create=True):
                controller.start_all()

            command, working_directory = runner.starts[0]
            config = yaml.safe_load(config_path.read_text(encoding="utf-8"))

        self.assertEqual(command.program, "bash")
        self.assertEqual(Path(command.arguments[0]).name, "start_sim.sh")
        self.assertEqual(working_directory, str(REPO_ROOT))
        self.assertEqual(config["arena_root"], str(root))
        self.assertEqual(config["python_path"], str(python_path))
        self.assertEqual(config["task_id"], "openflex_dual_arm_box_transport")
        self.assertEqual(config["random_seed"], 17)
        self.assertEqual(config["episodes"], 4)
        self.assertEqual(config["enable_cameras"], True)
        self.assertEqual(config["render_hz"], 45)
        self.assertEqual(config["physics_hz"], 90)

    def test_remote_paths_are_validated_as_target_paths_without_local_tilde_expansion(self):
        profile = {"local": False, "host": "192.0.2.20", "user": "robot", "port": 22}
        controller = ArenaRuntimeController(
            repo_path_getter=lambda: profile["repo"],
            python_path_getter=lambda: profile["python"],
            machine_profile_getter=lambda: profile,
            settings=Settings(), kit_runner=Runner(), ros_runner=Runner(),
            openflex_setup_path="/openflex/install/setup.bash",
            ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
            ros_domain_id_getter=lambda: 49,
            log=lambda _message: None, refresh_buttons=lambda: None,
        )
        profile["repo"] = "~/MRS_ROBOT_sim/arena_benchmark"
        profile["python"] = "/home/robot/.venv/arena/bin/python"
        with self.assertRaisesRegex(ValueError, "远端绝对路径"):
            controller.repo_root()

        profile["repo"] = "/home/robot/MRS_ROBOT_sim/arena_benchmark"
        profile["python"] = "~/.venv/arena/bin/python"
        self.assertEqual(controller.repo_root(), profile["repo"])
        with self.assertRaisesRegex(ValueError, "远端绝对路径"):
            controller.python_path()

    def test_remote_arena_uses_shared_runtime_options_and_maps_read_only_yaml(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            sim_root = Path(temp_dir) / "MRS_ROBOT_sim"
            local_arena = sim_root / "arena_benchmark"
            (local_arena / "scripts").mkdir(parents=True)
            (local_arena / "scripts/teleop_vr_openflex.py").touch()
            yaml_root = sim_root / "third_party/IsaacLab-Arena/isaaclab_arena_environments"
            task_yaml = yaml_root / "robolab/tasks/banana_in_bowl.yaml"
            task_yaml.parent.mkdir(parents=True)
            task_yaml.write_text("task: {}\n", encoding="utf-8")
            kit_runner = Runner()
            profile = {
                "id": "arena-remote", "local": False, "host": "192.0.2.20",
                "user": "robot", "port": 22, "key_path": "",
                "arena_repo_root": "/home/robot/MRS_ROBOT_sim/arena_benchmark",
                "arena_python_path": "/home/robot/.venv/arena/bin/python",
                "arena_hdf5_root": "/data/arena/hdf5",
                "arena_client_address": "198.51.100.81",
            }
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: profile["arena_repo_root"],
                python_path_getter=lambda: profile["arena_python_path"],
                machine_profile_getter=lambda: profile,
                yaml_catalog_root_getter=lambda: yaml_root,
                task_yaml_path_getter=lambda: task_yaml,
                settings=Settings(), kit_runner=kit_runner, ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                headless_getter=lambda: True,
                render_hz_getter=lambda: 45,
                physics_hz_getter=lambda: 90,
                record_dir_getter=lambda: profile["arena_hdf5_root"],
                client_address_getter=lambda: profile["arena_client_address"],
                log=lambda _message: None, refresh_buttons=lambda: None,
            )

            controller.start_kit()

        self.assertEqual(kit_runner.starts, [])
        self.assertEqual(len(kit_runner.remote_starts), 1)
        command = kit_runner.remote_starts[0]
        self.assertEqual(command.program, "ssh")
        script = command.arguments[-1]
        self.assertIn("/home/robot/MRS_ROBOT_sim/third_party/IsaacLab-Arena/isaaclab_arena_environments/robolab/tasks/banana_in_bowl.yaml", script)
        self.assertIn("--headless", script)
        self.assertIn("--render-hz 45", script)
        self.assertIn("--physics-hz 90", script)

    def test_arena_kit_is_required_but_vr_udp_bridge_starts_only_when_selected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "arena"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "teleop_vr_openflex.py").touch()
            openflex_setup = Path(temp_dir) / "openflex_setup.bash"
            openflex_setup.touch()
            ros_setup = Path(temp_dir) / "ros_setup.bash"
            ros_setup.touch()
            python_path = Path(temp_dir) / "python"
            python_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python_path.chmod(0o755)
            kit_runner = Runner()
            ros_runner = Runner()
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(python_path),
                settings=Settings(),
                kit_runner=kit_runner,
                ros_runner=ros_runner,
                openflex_setup_path=str(openflex_setup),
                ros_setup_getter=lambda: str(ros_setup),
                ros_domain_id_getter=lambda: 49,
                log=lambda _message: None,
                refresh_buttons=lambda: None,
            )

            controller.start_all()

        self.assertEqual(len(kit_runner.starts), 1)
        self.assertEqual(ros_runner.starts, [])

    def test_arena_start_all_starts_vr_udp_bridge_only_when_selected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "arena"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts/teleop_vr_openflex.py").touch()
            openflex_setup = Path(temp_dir) / "openflex_setup.bash"
            openflex_setup.touch()
            ros_setup = Path(temp_dir) / "ros_setup.bash"
            ros_setup.touch()
            python_path = Path(temp_dir) / "python"
            python_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python_path.chmod(0o755)
            kit_runner = Runner()
            ros_runner = Runner()
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(python_path),
                settings=Settings(),
                kit_runner=kit_runner,
                ros_runner=ros_runner,
                openflex_setup_path=str(openflex_setup),
                ros_setup_getter=lambda: str(ros_setup),
                ros_domain_id_getter=lambda: 49,
                log=lambda _message: None,
                refresh_buttons=lambda: None,
            )

            controller.start_all(enable_vr_udp=True)

        self.assertEqual(len(kit_runner.starts), 1)
        self.assertEqual(len(ros_runner.starts), 1)

    def test_start_kit_uses_the_task_yaml_selected_in_the_gui(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            sim_root = Path(temp_dir) / "MRS_ROBOT_sim"
            arena_root = sim_root / "arena_benchmark"
            scripts = arena_root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "teleop_vr_openflex.py").touch()
            python_path = Path(temp_dir) / "python"
            python_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python_path.chmod(0o755)
            task_yaml = (
                sim_root
                / "third_party/IsaacLab-Arena/isaaclab_arena_environments/robolab/tasks/banana_in_bowl.yaml"
            )
            task_yaml.parent.mkdir(parents=True)
            task_yaml.write_text("task: {}\n", encoding="utf-8")
            runner = Runner()
            logs = []
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(arena_root),
                python_path_getter=lambda: str(python_path),
                task_yaml_path_getter=lambda: str(task_yaml),
                settings=Settings(),
                kit_runner=runner,
                ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                log=logs.append,
                refresh_buttons=lambda: None,
            )

            controller.start_kit()

        self.assertEqual(len(runner.starts), 1)
        command, _working_directory = runner.starts[0]
        self.assertIn("--task-yaml", command.arguments[-1])
        self.assertIn(str(task_yaml), command.arguments[-1])

    def test_start_kit_loads_selected_scene_yaml_when_no_task_is_selected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            sim_root = Path(temp_dir) / "MRS_ROBOT_sim"
            arena_root = sim_root / "arena_benchmark"
            scripts = arena_root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "teleop_vr_openflex.py").touch()
            python_path = Path(temp_dir) / "python"
            python_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python_path.chmod(0o755)
            scene_yaml = (
                sim_root
                / "third_party/IsaacLab-Arena/isaaclab_arena_environments/robolab/scenes/banana_bowl.yaml"
            )
            scene_yaml.parent.mkdir(parents=True)
            scene_yaml.write_text("scene: {}\n", encoding="utf-8")
            runner = Runner()
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(arena_root),
                python_path_getter=lambda: str(python_path),
                scene_yaml_path_getter=lambda: str(scene_yaml),
                settings=Settings(),
                kit_runner=runner,
                ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                log=lambda _message: None,
                refresh_buttons=lambda: None,
            )

            controller.start_kit()

        command, _working_directory = runner.starts[0]
        self.assertIn("--scene-yaml", command.arguments[-1])
        self.assertIn(str(scene_yaml), command.arguments[-1])
        self.assertNotIn("--task-yaml", command.arguments[-1])

    def test_start_kit_uses_first_party_openflex_task_registry_and_session_options(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "arena"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts/teleop_vr_openflex.py").touch()
            python_path = Path(temp_dir) / "python"
            python_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python_path.chmod(0o755)
            runner = Runner()
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(python_path),
                task_id_getter=lambda: "openflex_dual_arm_box_transport",
                scene_id_getter=lambda: "openflex_box_transport",
                random_seed_getter=lambda: 42,
                episodes_getter=lambda: 3,
                session_metadata_path_getter=lambda: str(root / "session.json"),
                settings=Settings(),
                kit_runner=runner,
                ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                log=lambda _message: None,
                refresh_buttons=lambda: None,
            )

            controller.start_kit()

        command = runner.starts[0][0]
        script = command.arguments[-1]
        self.assertIn("--task-id openflex_dual_arm_box_transport", script)
        self.assertIn("--scene-id openflex_box_transport", script)
        self.assertIn("--seed 42", script)
        self.assertIn("--episodes 3", script)
        self.assertIn("--session-metadata", script)

    def test_start_kit_uses_default_record_directory_when_profile_is_empty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "arena"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts/teleop_vr_openflex.py").touch()
            python_path = Path(temp_dir) / "python"
            python_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python_path.chmod(0o755)
            runner = Runner()
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(python_path),
                record_dir_getter=lambda: None,
                settings=Settings(),
                kit_runner=runner,
                ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                log=lambda _message: None,
                refresh_buttons=lambda: None,
            )

            controller.start_kit()

        script = runner.starts[0][0].arguments[-1]
        self.assertIn("--record-dir outputs/datasets", script)
        self.assertNotIn("--record-dir None", script)

    def test_stop_all_waits_for_ros_bridge_before_stopping_kit(self):
        kit_runner = Runner()
        kit_runner.is_running = True
        ros_runner = Runner()
        ros_runner.is_running = True
        controller = ArenaRuntimeController(
            repo_path_getter=lambda: "/arena",
            python_path_getter=lambda: "/python",
            settings=Settings(),
            kit_runner=kit_runner,
            ros_runner=ros_runner,
            openflex_setup_path="/openflex/install/setup.bash",
            ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
            ros_domain_id_getter=lambda: 49,
            log=lambda _message: None,
            refresh_buttons=lambda: None,
        )

        controller.stop_all()

        self.assertEqual(ros_runner.stop_count, 1)
        self.assertEqual(kit_runner.stop_count, 0)
        ros_runner.finish()
        self.assertEqual(kit_runner.stop_count, 1)

    def test_selected_python_is_saved_and_used_to_start_merged_arena(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "merged arena"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "teleop_vr_openflex.py").touch()
            launcher = scripts / "run_native_isaac.sh"
            launcher.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$MRS_ARENA_PYTHON"\n')
            launcher.chmod(0o755)
            python_path = Path(temp_dir) / "python 3.12"
            python_path.write_text("#!/bin/sh\nexit 0\n")
            python_path.chmod(0o755)
            settings = Settings()
            runner = Runner()
            logs = []
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(python_path),
                settings=settings,
                kit_runner=runner,
                ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                log=logs.append,
                refresh_buttons=lambda: None,
            )

            controller.start_kit()
            command, working_directory = runner.starts[0]
            result = subprocess.run(
                ["/bin/bash", "-c", command.arguments[-1]],
                text=True,
                capture_output=True,
                check=False,
            )

        self.assertEqual(working_directory, str(root))
        self.assertEqual(settings.values["arena/repo_root"], str(root))
        self.assertEqual(settings.values["arena/python_path"], str(python_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(python_path))

    def test_non_executable_python_environment_does_not_start_kit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "teleop_vr_openflex.py").touch()
            runner = Runner()
            logs = []
            runtime_states = []
            controller = ArenaRuntimeController(
                repo_path_getter=lambda: str(root),
                python_path_getter=lambda: str(root / "missing-python"),
                settings=Settings(),
                kit_runner=runner,
                ros_runner=Runner(),
                openflex_setup_path="/openflex/install/setup.bash",
                ros_setup_getter=lambda: "/opt/ros/humble/setup.bash",
                ros_domain_id_getter=lambda: 49,
                runtime_state_changed=lambda component, state: runtime_states.append(
                    (component, state)
                ),
                log=logs.append,
                refresh_buttons=lambda: None,
            )

            controller.start_kit()

        self.assertEqual(runner.starts, [])
        self.assertIn("Arena Python", logs[0])
        self.assertIn(("kit", "error"), runtime_states)


if __name__ == "__main__":
    unittest.main()
