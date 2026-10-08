"""Tests for the GUI's single-entry session model."""

from __future__ import annotations

import unittest
from dataclasses import replace

from openflex_gui.session_workflow import UnifiedSessionConfig


class UnifiedSessionConfigTest(unittest.TestCase):
    def test_builds_one_payload_for_environment_and_capture(self):
        config = UnifiedSessionConfig(
            machine_id="local",
            simulation_repo_root="/workspace/MRS_ROBOT_sim",
            isaac_lab_python="/workspace/MRS_ROBOT_sim/.venv/bin/python",
            lerobot_python="/opt/lerobot/bin/python",
            episode_root="/data/episodes",
            dataset_root="/data/lerobot",
            dataset_id="openflex_sim/navigation_v1",
            embodiment_id="openflex",
            scene_id="flat_navigation",
            task_id="navigation_to_goal",
            sensors={"base_camera": 30, "odom": 30},
            teleop_mode="keyboard",
        )

        config.validate()
        payload = config.to_payload()

        self.assertEqual(payload["task"]["id"], "navigation_to_goal")
        self.assertEqual(payload["runtime"]["control_hz"], 30)
        self.assertEqual(payload["sensors"]["base_camera"]["frequency_hz"], 30)
        self.assertEqual(payload["capture"]["episode_root"], "/data/episodes")
        self.assertEqual(payload["capture"]["dataset_id"], "openflex_sim/navigation_v1")

    def test_rejects_sensor_frequency_that_is_not_a_render_tick(self):
        config = UnifiedSessionConfig(
            machine_id="local",
            simulation_repo_root="/workspace/sim",
            isaac_lab_python="/workspace/sim/python",
            lerobot_python="/opt/python",
            episode_root="/data/episodes",
            dataset_root="/data/lerobot",
            dataset_id="openflex_sim/navigation_v1",
            embodiment_id="openflex",
            scene_id="flat_navigation",
            task_id="navigation_to_goal",
            sensors={"base_camera": 7},
        )

        with self.assertRaisesRegex(ValueError, "base_camera"):
            config.validate()

    def test_rejects_dataset_ids_that_escape_the_configured_output_root(self):
        config = UnifiedSessionConfig(
            machine_id="local",
            simulation_repo_root="/workspace/sim",
            isaac_lab_python="/workspace/sim/python",
            lerobot_python="/opt/python",
            episode_root="/data/episodes",
            dataset_root="/data/lerobot",
            dataset_id="openflex_sim/navigation_v1",
            embodiment_id="openflex",
            scene_id="flat_navigation",
            task_id="navigation_to_goal",
        )

        with self.assertRaisesRegex(ValueError, "LeRobot 数据集 ID"):
            replace(config, dataset_id="../escape").validate()

    def test_worker_payload_matches_the_shared_session_contract_shape(self):
        config = UnifiedSessionConfig(
            machine_id="local",
            simulation_repo_root="/workspace/MRS_ROBOT_sim",
            isaac_lab_python="/workspace/MRS_ROBOT_sim/.venv/bin/python",
            lerobot_python="/opt/lerobot/bin/python",
            episode_root="/data/episodes",
            dataset_root="/data/lerobot",
            dataset_id="openflex_sim/navigation_v1",
            embodiment_id="openflex",
            scene_id="flat_navigation",
            task_id="navigation_to_goal",
            sensors={"base_camera": 30, "odom": 30},
            sim_client_address="10.0.0.8",
        )

        payload = config.to_worker_config(session_id="session-1")

        self.assertEqual(payload["session_id"], "session-1")
        self.assertEqual(payload["frequency"]["control_hz"], 30)
        self.assertEqual(
            [(sensor["sensor_id"], sensor["sensor_type"]) for sensor in payload["sensors"]],
            [("base_camera", "camera"), ("odom", "localization")],
        )
        self.assertEqual(payload["metadata"]["gui_config_hash"], config.config_hash)
        self.assertEqual(payload["dataset_id"], "openflex_sim/navigation_v1")
        self.assertEqual(payload["sim_client_address"], "10.0.0.8")

    def test_machine_profile_control_frequency_and_gpu_are_inherited(self):
        config = UnifiedSessionConfig.from_machine_profile(
            {
                "id": "workstation",
                "repo_root": "/sim",
                "isaac_lab_python": "/sim/python",
                "lerobot_python": "/data/python",
                "episode_root": "/data/raw",
                "dataset_root": "/data/lerobot",
                "sim_client_address": "10.0.0.9",
                "control_hz": 20,
                "gpu_id": 1,
            },
            embodiment_id="openflex",
            scene_id="flat_navigation",
            task_id="navigation_to_goal",
            sensors={},
        )

        self.assertEqual(config.control_hz, 20)
        self.assertEqual(config.gpu_id, 1)
        self.assertEqual(config.sim_client_address, "10.0.0.9")

    def test_vr_worker_payload_freezes_the_ros_runtime_and_existing_urdf_path(self):
        config = UnifiedSessionConfig.from_machine_profile(
            {
                "id": "local",
                "repo_root": "/sim",
                "isaac_lab_python": "/sim/python",
                "lerobot_python": "/data/python",
                "episode_root": "/data/raw",
                "dataset_root": "/data/lerobot",
                "ros_setup": "/opt/ros/humble/setup.bash",
                "underlay_setup": "/openflex/install/setup.bash",
                "vla_workspace": "/openflex",
            },
            embodiment_id="openflex",
            scene_id="dual_arm_box_tabletop",
            task_id="dual_arm_box_transport",
            sensors={},
            teleop_mode="vr",
            ros_domain_id=49,
        )

        payload = config.to_worker_config(session_id="vr-session")

        self.assertEqual(
            payload["metadata"]["ros2_runtime"],
            {
                "ros_setup": "/opt/ros/humble/setup.bash",
                "underlay_setup": "/openflex/install/setup.bash",
                "workspace_root": "/openflex",
                "domain_id": 49,
                "isaac_urdf_path": "/sim/reports/runtime/generated/robot_control_only.urdf",
            },
        )

    def test_vr_mode_rejects_missing_ros_environment_before_kit_launch(self):
        config = UnifiedSessionConfig(
            machine_id="local",
            simulation_repo_root="/sim",
            isaac_lab_python="/sim/python",
            lerobot_python="/data/python",
            episode_root="/data/raw",
            dataset_root="/data/lerobot",
            dataset_id="openflex_sim/navigation_vr",
            embodiment_id="openflex",
            scene_id="flat_navigation",
            task_id="navigation_to_goal",
            sensors={"base_camera": 30, "odom": 30},
            teleop_mode="vr",
        )

        with self.assertRaisesRegex(ValueError, "ROS 2 setup"):
            config.validate()


if __name__ == "__main__":
    unittest.main()
