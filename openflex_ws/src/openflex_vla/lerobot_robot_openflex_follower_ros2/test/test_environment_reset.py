import json
import random
import unittest


try:
    from lerobot_robot_openflex_follower_ros2.environment_reset import (
        apply_environment_reset,
    )
except ImportError:
    apply_environment_reset = None


class EnvironmentResetTest(unittest.TestCase):
    def test_cli_parses_episode_reset_assets_as_structured_profiles(self):
        import draccus
        from lerobot_robot_openflex_follower_ros2.config import (
            OpenFlexFollowerRos2Config,
        )

        assets = [{
            "usd_path": "/sim/cube.usd",
            "prim_name": "MRS_TargetCube",
            "pose": {"x": 0.4, "y": 0.0, "z": 0.78},
            "randomization": {"enabled": True, "x_m": [0.25, 0.65]},
        }]
        config = draccus.parse(
            OpenFlexFollowerRos2Config,
            args=[
                "--environment_reset_assets="
                + json.dumps(assets, separators=(",", ":"))
            ],
        )

        self.assertEqual(config.environment_reset_assets, assets)

    def test_follower_config_accepts_sim_episode_reset_options(self):
        from lerobot_robot_openflex_follower_ros2.config import (
            OpenFlexFollowerRos2Config,
        )

        config = OpenFlexFollowerRos2Config(
            environment_reset_assets=[],
            environment_reset_api_url="http://127.0.0.1:8085",
        )

        self.assertEqual(config.environment_reset_assets, [])
        self.assertEqual(
            config.environment_reset_api_url, "http://127.0.0.1:8085"
        )

    def test_episode_reset_applies_a_new_pose_inside_the_scene_profile_bounds(self):
        self.assertIsNotNone(
            apply_environment_reset,
            "the LeRobot robot lifecycle needs an Isaac Sim scene reset adapter",
        )

    @unittest.skipIf(apply_environment_reset is None, "scene reset adapter is not implemented yet")
    def test_episode_reset_posts_sampled_usd_pose_to_isaac_sim(self):
        asset = {
            "usd_path": "/sim/MRS_ROBOT_sim/cube.usda",
            "prim_name": "MRS_TargetCube",
            "pose": {"x": 0.4, "y": 0.0, "z": 0.78},
            "randomization": {
                "enabled": True,
                "x_m": [0.25, 0.65],
                "y_m": [-0.2, 0.2],
                "yaw_deg": [-90, 90],
            },
        }
        posts = []

        def post_json(url, payload, timeout):
            posts.append((url, payload, timeout))
            return {"success": True, "data": {"prim_path": "/World/MRS_TargetCube"}}

        first = apply_environment_reset(
            json.dumps([asset]),
            "http://127.0.0.1:8085",
            post_json=post_json,
            rng=random.Random(11),
        )
        second = apply_environment_reset(
            json.dumps([asset]),
            "http://127.0.0.1:8085",
            post_json=post_json,
            rng=random.Random(12),
        )

        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][0], "http://127.0.0.1:8085/add_usd")
        self.assertEqual(posts[0][1]["prim_name"], "MRS_TargetCube")
        self.assertGreaterEqual(first[0]["x"], 0.25)
        self.assertLessEqual(first[0]["x"], 0.65)
        self.assertGreaterEqual(first[0]["y"], -0.2)
        self.assertLessEqual(first[0]["y"], 0.2)
        self.assertGreaterEqual(first[0]["yaw"], -1.570797)
        self.assertLessEqual(first[0]["yaw"], 1.570797)
        self.assertNotEqual(first[0], second[0])

    @unittest.skipIf(apply_environment_reset is None, "scene reset adapter is not implemented yet")
    def test_episode_reset_accepts_allowlisted_arena_usd_urls(self):
        usd_url = (
            "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/"
            "Assets/Isaac/6.0/Isaac/IsaacLab/Arena/assets/object_library/"
            "srl_robolab_assets/objects/hot3d/rubiks_cube.usd"
        )
        asset = {
            "usd_path": usd_url,
            "prim_name": "MRS_ArenaRubiksCube",
            "pose": {"x": 1.05, "y": 0.16, "z": 0.76},
            "randomization": {"enabled": True, "x_m": [0.9, 1.2]},
        }
        posts = []

        applied = apply_environment_reset(
            [asset],
            post_json=lambda url, payload, timeout: (
                posts.append((url, payload, timeout))
                or {"success": True, "data": {"prim_path": "/World/MRS_ArenaRubiksCube"}}
            ),
            rng=random.Random(7),
        )

        self.assertEqual(len(applied), 1)
        self.assertEqual(posts[0][1]["usd_path"], usd_url)

    @unittest.skipIf(apply_environment_reset is None, "scene reset adapter is not implemented yet")
    def test_episode_reset_rejects_a_failed_simulator_response(self):
        asset = {
            "usd_path": "/sim/cube.usda",
            "prim_name": "MRS_TargetCube",
            "pose": {"x": 0.4, "y": 0.0, "z": 0.78},
            "randomization": {"enabled": True, "x_m": [0.3, 0.5]},
        }

        with self.assertRaisesRegex(RuntimeError, "仿真拒绝"):
            apply_environment_reset(
                json.dumps([asset]),
                "http://127.0.0.1:8085",
                post_json=lambda *_args, **_kwargs: {"success": False},
            )

    @unittest.skipIf(apply_environment_reset is None, "scene reset adapter is not implemented yet")
    def test_episode_reset_with_no_randomized_components_does_not_call_the_simulator(self):
        response = apply_environment_reset("[]", "http://127.0.0.1:8085")
        self.assertEqual(response, [])


if __name__ == "__main__":
    unittest.main()
