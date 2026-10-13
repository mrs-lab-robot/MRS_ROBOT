from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from openflex_gui.simulation_machine_profiles import (
    PROFILE_DIRECTORY_ENV,
    SimulationMachineProfileStore,
    _workspace_root,
    default_simulation_profile_directory,
    load_simulation_profiles,
    ros_environment_source_command,
)


class SimulationMachineProfileStoreTest(unittest.TestCase):
    @staticmethod
    def _write_profile(directory: Path, profile: dict) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{profile['id']}.yaml"
        path.write_text(
            yaml.safe_dump(profile, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        return path

    def test_empty_directory_returns_unconfigured_local_profile_without_machine_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            directory = root / "machine-profiles"
            directory.mkdir()
            private_values = {
                "HOME": str(root / "private-home"),
                "USER": "test-user-only",
                "OPENFLEX_WS": str(root / "private-workspace"),
                "MRS_ROBOT_SIM_ROOT": str(root / "private-sim-repo"),
            }
            with patch.dict("os.environ", private_values, clear=True):
                profiles = load_simulation_profiles(directory)
            self.assertEqual(list(directory.iterdir()), [])

        self.assertEqual(set(profiles), {"local"})
        local = profiles["local"]
        self.assertEqual(local["id"], "local")
        self.assertEqual(local["name"], "本机（未配置）")
        self.assertIs(local["local"], True)
        for field in (
            "host",
            "user",
            "key_path",
            "ros_setup",
            "underlay_setup",
            "repo_root",
            "isaac_path",
            "vla_workspace",
            "lerobot_python",
            "dataset_root",
            "isaac_lab_python",
            "episode_root",
            "sim_client_address",
            "arena_repo_root",
            "arena_python_path",
            "arena_client_address",
            "arena_hdf5_root",
        ):
            self.assertEqual(local[field], "", field)

        serialized_values = " ".join(str(value) for value in local.values())
        for value in private_values.values():
            self.assertNotIn(value, serialized_values)
        startup_command = ros_environment_source_command(local)
        self.assertIn("ROS 2 setup.bash", startup_command)
        self.assertIn("exit 2", startup_command)
        configured_ros = {**local, "ros_setup": "/opt/ros/humble/setup.bash"}
        self.assertIn(
            "OpenFleX underlay setup.bash",
            ros_environment_source_command(configured_ros),
        )

    def test_empty_environment_override_loads_without_reading_repository_yaml(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {PROFILE_DIRECTORY_ENV: temp_dir}, clear=True):
                self.assertEqual(default_simulation_profile_directory(), Path(temp_dir))
                profiles = load_simulation_profiles()

        self.assertEqual(set(profiles), {"local"})
        self.assertEqual(profiles["local"]["ros_setup"], "")

    def test_remote_machine_profile_loads_alongside_generated_local_defaults(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                {
                    "id": "lab-node",
                    "name": "Lab node",
                    "local": False,
                    "host": "sim.example.invalid",
                    "user": "robot",
                    "ros_setup": "/opt/ros/humble/setup.bash",
                    "underlay_setup": "/opt/openflex_ws/install/setup.bash",
                },
            )

            profiles = load_simulation_profiles(directory)

        self.assertEqual(set(profiles), {"local", "lab-node"})
        self.assertEqual(profiles["lab-node"]["host"], "sim.example.invalid")
        self.assertEqual(profiles["lab-node"]["user"], "robot")
        self.assertEqual(profiles["local"]["underlay_setup"], "")

    def test_local_templates_follow_the_active_workspace_not_a_stale_shell_variable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                {
                    "id": "local",
                    "name": "Local",
                    "local": True,
                    "underlay_setup": "${OPENFLEX_WS}/install/setup.bash",
                    "repo_root": "${MRS_ROBOT_SIM_ROOT}",
                },
            )
            with patch(
                "openflex_gui.simulation_machine_profiles._workspace_root",
                return_value=None,
            ), patch.dict(
                "os.environ",
                {
                    "OPENFLEX_WS": "/example/workspaces/openflex_ws",
                    "MRS_ROBOT_SIM_ROOT": "/stale/sim-repository",
                },
            ):
                local = load_simulation_profiles(directory)["local"]

        self.assertEqual(
            local["underlay_setup"],
            "/example/workspaces/openflex_ws/install/setup.bash",
        )
        self.assertEqual(local["repo_root"], "/example/workspaces/MRS_ROBOT_sim")

    def test_source_checkout_is_a_workspace_even_before_colcon_install_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir) / "openflex_ws"
            profile_directory = (
                workspace
                / "src"
                / "openflex_integrated"
                / "openflex_gui"
                / "openflex_gui"
                / "config"
                / "simulation_machines"
            )
            profile_directory.mkdir(parents=True)

            discovered = _workspace_root(profile_directory)

        self.assertEqual(discovered, workspace)

    def test_legacy_arena_fields_are_migrated_in_memory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                {
                    "id": "local",
                    "name": "Local",
                    "local": True,
                    "arena_python_path": "/example/arena/bin/python",
                    "arena_hdf5_root": "/example/episodes",
                    "arena_client_address": "192.0.2.9",
                },
            )

            local = load_simulation_profiles(directory)["local"]

        self.assertEqual(local["isaac_lab_python"], "/example/arena/bin/python")
        self.assertEqual(local["episode_root"], "/example/episodes")
        self.assertEqual(local["sim_client_address"], "192.0.2.9")

    def test_profile_store_saves_and_loads_machine_yaml_in_its_own_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir) / "profiles"
            store = SimulationMachineProfileStore(directory)
            profile = {
                "id": "lab-node",
                "name": "Lab node",
                "local": False,
                "host": "sim.example.invalid",
                "user": "robot",
                "port": 22,
                "ros_setup": "/opt/ros/humble/setup.bash",
                "underlay_setup": "/opt/openflex_ws/install/setup.bash",
                "repo_root": "/opt/MRS_ROBOT_sim",
                "arena_client_address": "192.0.2.9",
            }

            saved_path = store.save(profile)
            loaded = store.load()

        self.assertEqual(saved_path.name, "lab-node.yaml")
        self.assertEqual(loaded["lab-node"]["name"], "Lab node")
        self.assertEqual(loaded["lab-node"]["repo_root"], "/opt/MRS_ROBOT_sim")
        self.assertEqual(loaded["lab-node"]["arena_client_address"], "192.0.2.9")
        self.assertIn("local", loaded)

    def test_invalid_profile_reports_which_machine_file_needs_correction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            (directory / "broken.yaml").write_text(
                "name: missing id and connection type\n", encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "broken.yaml"):
                load_simulation_profiles(directory)

    def test_legacy_arena_paths_are_migrated_to_single_entry_names(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                {
                    "id": "local",
                    "name": "Local",
                    "local": True,
                    "repo_root": "/workspace/sim",
                    "arena_python_path": "/workspace/sim/.venv/bin/python",
                    "arena_client_address": "198.51.100.81",
                    "arena_hdf5_root": "/data/episodes",
                    "dataset_root": "/data/lerobot",
                },
            )

            profile = load_simulation_profiles(directory)["local"]

        self.assertEqual(profile["isaac_lab_python"], "/workspace/sim/.venv/bin/python")
        self.assertEqual(profile["sim_client_address"], "198.51.100.81")
        self.assertEqual(profile["episode_root"], "/data/episodes")

    def test_saved_profile_persists_single_entry_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                {"id": "local", "name": "Local", "local": True},
            )
            store = SimulationMachineProfileStore(directory)
            store.save(
                {
                    "id": "local",
                    "name": "Local",
                    "local": True,
                    "isaac_lab_python": "/sim/python",
                    "episode_root": "/data/episodes",
                    "sim_client_address": "127.0.0.1",
                    "control_hz": 20,
                    "gpu_id": 2,
                }
            )

            profile = load_simulation_profiles(directory)["local"]

        self.assertEqual(profile["isaac_lab_python"], "/sim/python")
        self.assertEqual(profile["episode_root"], "/data/episodes")
        self.assertEqual(profile["sim_client_address"], "127.0.0.1")
        self.assertEqual(profile["control_hz"], 20)
        self.assertEqual(profile["gpu_id"], 2)


if __name__ == "__main__":
    unittest.main()
