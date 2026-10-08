from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from openflex_gui.simulation_machine_profiles import (
    SimulationMachineProfileStore,
    load_simulation_profiles,
    _workspace_root,
    default_simulation_profile_directory,
)


class SimulationMachineProfileStoreTest(unittest.TestCase):
    @staticmethod
    def _write_local_profile(directory: Path) -> None:
        SimulationMachineProfileStore(directory).save(load_simulation_profiles()["local"])

    def test_shipped_profiles_are_discovered_from_the_configuration_directory(self):
        profiles = load_simulation_profiles()

        self.assertEqual(
            set(profiles),
            {"local", "workstation-4090", "workstation-6000ada"},
        )
        for profile in profiles.values():
            with self.subTest(profile=profile["id"]):
                self.assertTrue(profile["ros_setup"])
                self.assertIn("underlay_setup", profile)
                self.assertIn("isaac_ros2_utils_setup", profile)
                self.assertIn("repo_root", profile)
                self.assertIn("isaac_path", profile)
                self.assertIn("vla_workspace", profile)
                self.assertIn("lerobot_python", profile)

    def test_new_machine_yaml_is_discovered_without_a_python_profile_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_local_profile(directory)
            profile_path = directory / "lab-node.yaml"
            profile_path.write_text(
                yaml.safe_dump(
                    {
                        "id": "lab-node",
                        "name": "实验室新节点",
                        "local": False,
                        "host": "192.168.10.27",
                        "user": "robot",
                        "ros_setup": "/opt/ros/humble/setup.bash",
                        "underlay_setup": "/home/robot/openflex_ws/install/setup.bash",
                        "repo_root": "/home/robot/MRS_ROBOT_sim",
                        "isaac_path": "/home/robot/isaacsim-6.0",
                        "vla_workspace": "/home/robot/openflex_ws",
                        "lerobot_python": "/home/robot/.venv/bin/python",
                        "dataset_root": "/data/lerobot",
                        "arena_repo_root": "/home/robot/MRS_ROBOT_sim/arena_benchmark",
                        "arena_python_path": "/home/robot/.venv/bin/arena-python",
                        "arena_client_address": "100.100.2.81",
                        "arena_hdf5_root": "/data/arena/hdf5",
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
            )

            profiles = load_simulation_profiles(directory)

        self.assertEqual(set(profiles), {"local", "lab-node"})
        self.assertEqual(profiles["lab-node"]["host"], "192.168.10.27")
        self.assertEqual(profiles["lab-node"]["isaac_path"], "/home/robot/isaacsim-6.0")
        self.assertEqual(profiles["lab-node"]["arena_repo_root"], "/home/robot/MRS_ROBOT_sim/arena_benchmark")
        self.assertEqual(profiles["lab-node"]["arena_client_address"], "100.100.2.81")
        self.assertEqual(profiles["lab-node"]["arena_hdf5_root"], "/data/arena/hdf5")

    def test_local_templates_follow_the_active_workspace_not_a_stale_shell_variable(self):
        with patch.dict(
            "os.environ",
            {
                "OPENFLEX_WS": "/stale/OpenFlex_ws",
                "MRS_ROBOT_SIM_ROOT": "/stale/MRS_ROBOT_sim",
            },
        ):
            local = load_simulation_profiles()["local"]

        workspace = _workspace_root(default_simulation_profile_directory())
        self.assertEqual(local["underlay_setup"], str(workspace / "install/setup.bash"))
        self.assertEqual(local["repo_root"], str(workspace.parent / "MRS_ROBOT_sim"))

    def test_source_checkout_is_a_workspace_even_before_colcon_install_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir) / "openflex_ws"
            profile_directory = (
                workspace / "src" / "openflex_integrated" / "openflex_gui"
                / "openflex_gui" / "config" / "simulation_machines"
            )
            profile_directory.mkdir(parents=True)

            discovered = _workspace_root(profile_directory)

        self.assertEqual(discovered, workspace)

    def test_local_machine_profile_does_not_depend_on_the_legacy_ros_utils_workspace(self):
        local = load_simulation_profiles()["local"]

        self.assertEqual(local["isaac_ros2_utils_setup"], "")

    def test_local_profile_uses_ros_compatible_le_robot_python_and_overlay(self):
        local = load_simulation_profiles()["local"]
        overlay = Path(local["vla_workspace"]) / ".cache/lerobot_runtime_py310/site-packages"

        self.assertEqual(
            local["lerobot_python"],
            "/home/y/miniconda3/envs/unitree_lerobot/bin/python",
        )
        self.assertEqual(local["lerobot_pythonpath"], str(overlay))

    def test_profile_store_saves_yaml_that_can_be_loaded_again(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = SimulationMachineProfileStore(temp_dir)
            store.save(load_simulation_profiles()["local"])
            profile = {
                "id": "lab-node",
                "name": "实验室节点",
                "local": False,
                "host": "192.168.10.27",
                "user": "robot",
                "port": 22,
                "key_path": "",
                "ros_setup": "/opt/ros/humble/setup.bash",
                "isaac_ros2_utils_setup": "/home/robot/isaac_ros2_utils/install/setup.bash",
                "underlay_setup": "/home/robot/openflex_ws/install/setup.bash",
                "repo_root": "/home/robot/MRS_ROBOT_sim",
                "isaac_path": "/home/robot/isaacsim-6.0",
                "vla_workspace": "/home/robot/openflex_ws",
                "lerobot_python": "/home/robot/.venv/bin/python",
                "dataset_root": "/data/lerobot",
                "display": ":0",
                "headless": True,
                "arena_repo_root": "",
                "arena_python_path": "",
                "arena_client_address": "100.100.2.81",
                "arena_hdf5_root": "/data/arena/hdf5",
            }

            saved_path = store.save(profile)
            loaded = store.load()

            self.assertEqual(saved_path.name, "lab-node.yaml")
        self.assertEqual(loaded["lab-node"]["name"], "实验室节点")
        self.assertEqual(loaded["lab-node"]["repo_root"], profile["repo_root"])
        self.assertEqual(
            loaded["lab-node"]["isaac_ros2_utils_setup"],
            profile["isaac_ros2_utils_setup"],
        )
        self.assertEqual(loaded["lab-node"]["arena_client_address"], "100.100.2.81")
        self.assertEqual(loaded["lab-node"]["arena_hdf5_root"], "/data/arena/hdf5")

    def test_invalid_profile_reports_which_machine_file_needs_correction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._write_local_profile(Path(temp_dir))
            profile_path = Path(temp_dir) / "broken.yaml"
            profile_path.write_text("name: 缺少 ID 和连接类型\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "broken.yaml"):
                load_simulation_profiles(temp_dir)


if __name__ == "__main__":
    unittest.main()
