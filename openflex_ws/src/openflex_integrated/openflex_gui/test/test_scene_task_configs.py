import random
import re
import unittest
from pathlib import Path


try:
    from openflex_gui.scene_task_configs import (
        SceneTaskConfigStore,
        sample_scene_assets,
        resolve_scene_asset_path,
    )
except ImportError:
    SceneTaskConfigStore = None
    sample_scene_assets = None
    resolve_scene_asset_path = None

try:
    from openflex_gui.scene_task_runtime import (
        ArenaSceneManifestCommandBuilder,
        SceneTaskCommandBuilder,
    )
except ImportError:
    ArenaSceneManifestCommandBuilder = None
    SceneTaskCommandBuilder = None


class SceneTaskConfigStoreTest(unittest.TestCase):
    def test_shipped_tasks_resolve_to_their_environment_and_assets(self):
        self.assertIsNotNone(
            SceneTaskConfigStore,
            "scene/task YAML loader must be available to the GUI",
        )
        store = SceneTaskConfigStore()

        self.assertEqual(
            set(store.scenes),
            {
                "simple_room",
                "tabletop_cube",
                "arena_banana_bowl",
                "arena_rubiks_cube_bowl",
            },
        )
        self.assertEqual(
            set(store.tasks),
            {
                "drive_to_waypoint",
                "pick_cube",
                "arena_banana_in_bowl",
                "arena_rubiks_cube_in_bowl",
            },
        )
        self.assertEqual(
            store.tasks["drive_to_waypoint"]["environment_id"], "simple_room"
        )
        self.assertEqual(
            store.tasks["pick_cube"]["environment_id"], "tabletop_cube"
        )
        self.assertTrue(
            all(
                asset["asset"].startswith("sim_runtime/")
                for scene_id, scene in store.scenes.items()
                if scene_id not in {"arena_banana_bowl", "arena_rubiks_cube_bowl"}
                for asset in scene["assets"]
            )
        )

    def test_arena_banana_task_preserves_upstream_source_and_asset_roles(self):
        store = SceneTaskConfigStore()
        scene = store.scenes["arena_banana_bowl"]
        task = store.tasks["arena_banana_in_bowl"]

        self.assertEqual(
            scene["source"]["scene_yaml"], "robolab/scenes/banana_bowl.yaml"
        )
        self.assertEqual(
            task["source"]["task_yaml"], "robolab/tasks/banana_in_bowl.yaml"
        )
        self.assertEqual(
            [asset["role"] for asset in scene["assets"]],
            ["background", "task_object", "destination"],
        )
        self.assertEqual(task["environment_id"], "arena_banana_bowl")
        self.assertEqual(task["target_component"], "MRS_ArenaBanana")

    def test_arena_rubiks_task_is_selectable_for_its_upstream_derived_scene(self):
        store = SceneTaskConfigStore()
        scene = store.scenes["arena_rubiks_cube_bowl"]
        task = store.tasks["arena_rubiks_cube_in_bowl"]

        self.assertEqual(
            store.tasks_for_scene("arena_rubiks_cube_bowl"),
            {"arena_rubiks_cube_in_bowl": task},
        )
        self.assertEqual(
            scene["source"]["scene_yaml"], "robolab/scenes/rubiks_cube_bowl.yaml"
        )
        self.assertEqual(
            task["source"]["task_yaml"], "robolab/tasks/rubiks_cube.yaml"
        )
        self.assertEqual(task["environment_id"], "arena_rubiks_cube_bowl")
        self.assertEqual(task["target_component"], "MRS_ArenaRubiksCube")
        self.assertEqual(
            {asset["role"] for asset in scene["assets"]},
            {"background", "task_object", "destination"},
        )

    def test_tabletop_scene_is_offset_from_robot_and_cube_range_stays_on_table(self):
        scene = SceneTaskConfigStore().scenes["tabletop_cube"]
        table = next(asset for asset in scene["assets"] if asset["role"] == "background")
        cube = next(asset for asset in scene["assets"] if asset["role"] == "task_object")

        self.assertGreaterEqual(table["pose"]["x"], 1.0)
        self.assertGreaterEqual(cube["randomization"]["x_m"][0], table["pose"]["x"] - 0.4)
        self.assertLessEqual(cube["randomization"]["x_m"][1], table["pose"]["x"] + 0.4)

    def test_tabletop_usd_legs_reach_the_ground(self):
        asset = (
            Path(__file__).resolve().parents[5]
            / "MRS_ROBOT_sim/sim_runtime/assets/environments/openflex_tabletop.usda"
        )
        source = asset.read_text(encoding="utf-8")
        table_match = re.search(
            r'def Xform "Table"\s*\{([\s\S]*?)\n    \}', source
        )
        self.assertIsNotNone(table_match, "table asset must expose a Table Xform")
        table_pose = re.search(
            r'xformOp:translate = \([^,]+,\s*[^,]+,\s*(-?[\d.]+)\)',
            table_match.group(1),
        )
        self.assertIsNotNone(table_pose)
        tabletop_z = float(table_pose.group(1))

        legs = re.findall(
            r'def Cube "(Leg[^\"]+)"(?:\s*\([\s\S]*?\))?\s*\{([\s\S]*?)\n        \}',
            table_match.group(1),
        )
        self.assertEqual(len(legs), 4, "table asset must define four legs")
        for name, block in legs:
            translation = re.search(
                r'xformOp:translate = \([^,]+,\s*[^,]+,\s*(-?[\d.]+)\)', block
            )
            scale = re.search(
                r'xformOp:scale = \([^,]+,\s*[^,]+,\s*([\d.]+)\)', block
            )
            self.assertIsNotNone(translation, name)
            self.assertIsNotNone(scale, name)
            leg_bottom = tabletop_z + float(translation.group(1)) - float(scale.group(1)) / 2
            self.assertAlmostEqual(leg_bottom, 0.0, places=5, msg=name)

    def test_navigation_environment_owns_its_obstacle_scene_instead_of_the_startup_stage(self):
        scene = SceneTaskConfigStore().scenes["simple_room"]
        assets_by_prim = {asset["prim_name"]: asset for asset in scene["assets"]}

        self.assertIn("MRS_NavigationObstacles", assets_by_prim)
        self.assertEqual(
            assets_by_prim["MRS_NavigationObstacles"]["asset"],
            "sim_runtime/assets/environments/openflex_navigation_obstacles.usda",
        )
        self.assertIn("MRS_Waypoint", assets_by_prim)

    @unittest.skipIf(SceneTaskConfigStore is None, "scene/task YAML loader is not implemented yet")
    def test_scene_sampling_keeps_default_pose_when_randomization_is_off(self):
        scene = {
            "assets": [{
                "asset": "sim_runtime/assets/environments/openflex_pick_cube.usda",
                "prim_name": "MRS_TargetCube",
                "pose": {"x": 0.4, "y": 0.1, "z": 0.82, "yaw": 0.0},
                "randomization": {
                    "enabled": True,
                    "x_m": [0.3, 0.6],
                    "y_m": [-0.2, 0.2],
                    "yaw_deg": [-20, 20],
                },
            }]
        }

        assets = sample_scene_assets(scene, randomize=False, rng=random.Random(3))

        self.assertEqual(
            assets[0]["pose"],
            {"x": 0.4, "y": 0.1, "z": 0.82, "roll": 0.0, "pitch": 0.0, "yaw": 0.0},
        )
        self.assertFalse(assets[0]["randomize_on_reset"])

    @unittest.skipIf(SceneTaskConfigStore is None, "scene/task YAML loader is not implemented yet")
    def test_scene_sampling_preserves_arena_asset_scale(self):
        scene = {
            "assets": [{
                "asset": "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/Assets/Isaac/6.0/Isaac/IsaacLab/Arena/assets/object.usd",
                "prim_name": "MRS_ArenaObject",
                "pose": {},
                "scale": [0.5, 0.5, 0.5],
                "randomization": {},
            }]
        }

        assets = sample_scene_assets(scene, randomize=False)

        self.assertEqual(assets[0]["scale"], [0.5, 0.5, 0.5])

    @unittest.skipIf(SceneTaskConfigStore is None, "scene/task YAML loader is not implemented yet")
    def test_scene_sampling_randomizes_only_axes_within_declared_bounds(self):
        scene = {
            "assets": [{
                "asset": "sim_runtime/assets/environments/openflex_pick_cube.usda",
                "prim_name": "MRS_TargetCube",
                "pose": {"x": 0.4, "y": 0.0, "z": 0.82},
                "randomization": {
                    "enabled": True,
                    "x_m": [0.3, 0.6],
                    "y_m": [-0.2, 0.2],
                    "yaw_deg": [-20, 20],
                },
            }]
        }

        first = sample_scene_assets(scene, randomize=True, rng=random.Random(3))[0]
        second = sample_scene_assets(scene, randomize=True, rng=random.Random(4))[0]

        self.assertGreaterEqual(first["pose"]["x"], 0.3)
        self.assertLessEqual(first["pose"]["x"], 0.6)
        self.assertGreaterEqual(first["pose"]["y"], -0.2)
        self.assertLessEqual(first["pose"]["y"], 0.2)
        self.assertGreaterEqual(first["pose"]["yaw"], -0.349066)
        self.assertLessEqual(first["pose"]["yaw"], 0.349066)
        self.assertNotEqual(first["pose"], second["pose"])
        self.assertTrue(first["randomize_on_reset"])

    @unittest.skipIf(SceneTaskConfigStore is None, "scene/task YAML loader is not implemented yet")
    def test_asset_resolution_rejects_paths_outside_simulation_repository(self):
        self.assertIsNotNone(resolve_scene_asset_path)
        with self.assertRaisesRegex(ValueError, "仓库内"):
            resolve_scene_asset_path("/opt/MRS_ROBOT_sim", "../secrets/scene.usda")

    @unittest.skipIf(SceneTaskConfigStore is None, "scene/task YAML loader is not implemented yet")
    def test_asset_resolution_accepts_only_arena_staging_usd_urls(self):
        root = "/sim/repository"
        banana = (
            "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/"
            "Assets/Isaac/6.0/Isaac/IsaacLab/Arena/assets/objects/banana.usd"
        )

        self.assertEqual(resolve_scene_asset_path(root, banana), banana)
        with self.assertRaisesRegex(ValueError, "HTTPS Arena USD"):
            resolve_scene_asset_path(root, "https://example.com/banana.usd")
        with self.assertRaisesRegex(ValueError, "HTTPS Arena USD"):
            resolve_scene_asset_path(root, "http://omniverse-content-staging.s3-us-west-2.amazonaws.com/banana.usd")
        with self.assertRaisesRegex(ValueError, "HTTPS Arena USD"):
            resolve_scene_asset_path(
                root,
                "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/"
                "Assets/Isaac/6.0/Isaac/IsaacLab/Arena/../../secret.usd",
            )

    @unittest.skipIf(SceneTaskConfigStore is None, "scene/task YAML loader is not implemented yet")
    def test_asset_resolution_accepts_arena_production_and_isaac_staging_registry_urls(self):
        root = "/sim/repository"
        production_arena_asset = (
            "https://omniverse-content-production.s3-us-west-2.amazonaws.com/"
            "Assets/Isaac/6.0/Isaac/IsaacLab/Arena/assets/objects/banana.usd"
        )
        staging_kitchen_asset = (
            "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/"
            "Assets/Isaac/6.0/Isaac/Environments/replicator_kitchen/kitchen_g_shape.usda"
        )

        self.assertEqual(resolve_scene_asset_path(root, production_arena_asset), production_arena_asset)
        self.assertEqual(resolve_scene_asset_path(root, staging_kitchen_asset), staging_kitchen_asset)

    def test_scene_import_builder_is_available_to_load_profiles_into_running_isaac_sim(self):
        self.assertIsNotNone(
            SceneTaskCommandBuilder,
            "scene/task selection must have a dynamic Isaac Sim loader",
        )

    def test_arena_scene_manifest_builder_runs_a_sanitized_local_arena_python(self):
        self.assertIsNotNone(ArenaSceneManifestCommandBuilder)
        command = ArenaSceneManifestCommandBuilder.build_export(
            python_path="/sim/arena/.venv/bin/python",
            simulation_repo_root="/sim/MRS_ROBOT_sim",
            scene_yaml="/sim/arena/isaaclab_arena_environments/robolab/scenes/banana_bowl.yaml",
            task_yaml="/sim/arena/isaaclab_arena_environments/robolab/tasks/banana_in_bowl.yaml",
            scene_id="arena_robolab_banana_bowl",
            task_id="arena_robolab_banana_in_bowl",
            source_scene_yaml="robolab/scenes/banana_bowl.yaml",
            source_task_yaml="robolab/tasks/banana_in_bowl.yaml",
            output_path="/tmp/openflex-arena-manifest.json",
        )

        self.assertEqual(command.program, "/usr/bin/env")
        self.assertIn("-u", command.arguments)
        self.assertIn("PYTHONPATH", command.arguments)
        self.assertIn("LD_LIBRARY_PATH", command.arguments)
        self.assertIn("MRS_ROBOT_SIM_ROOT=/sim/MRS_ROBOT_sim", command.arguments)
        self.assertIn("mrs_arena.compat.export_scene_manifest", command.arguments)
        self.assertIn("/tmp/openflex-arena-manifest.json", command.arguments)
        self.assertIn(
            "robolab/tasks/banana_in_bowl.yaml",
            command.arguments,
        )
        seed_index = command.arguments.index("--placement-seed")
        self.assertEqual(command.arguments[seed_index + 1], "42")

    def test_arena_scene_manifest_builder_rejects_invalid_profile_ids(self):
        self.assertIsNotNone(ArenaSceneManifestCommandBuilder)
        with self.assertRaisesRegex(ValueError, "scene ID"):
            ArenaSceneManifestCommandBuilder.build_export(
                python_path="/sim/arena/.venv/bin/python",
                simulation_repo_root="/sim/MRS_ROBOT_sim",
                scene_yaml="/sim/scene.yaml",
                task_yaml="",
                scene_id="../scene",
                task_id="arena_task",
                source_scene_yaml="scene.yaml",
                source_task_yaml="",
                output_path="/tmp/manifest.json",
            )

    @unittest.skipIf(SceneTaskCommandBuilder is None, "scene import command is not implemented yet")
    def test_scene_import_command_posts_one_environment_manifest_to_isaac_sim(self):
        import shlex
        import subprocess

        from openflex_gui.isaacsim_workflow import IsaacSimConfig

        simulation = IsaacSimConfig(
            target_id="local",
            host="",
            user="",
            port=22,
            key_path="",
            ros_setup="/opt/ros/setup.bash",
            underlay_setup="/home/robot/openflex_ws/install/setup.bash",
            repo_root="/home/robot/MRS_ROBOT_sim",
            isaac_path="/home/robot/isaacsim",
        )
        command = SceneTaskCommandBuilder.build_import(
            simulation,
            [{
                "asset": "sim_runtime/assets/environments/openflex_pick_cube.usda",
                "prim_name": "MRS_TargetCube",
                "pose": {"x": 0.45, "y": 0.1, "z": 0.78},
            }],
        )
        script = command.arguments[-1]

        self.assertIn("/home/robot/MRS_ROBOT_sim/sim_runtime/assets/environments/openflex_pick_cube.usda", script)
        self.assertIn("http://127.0.0.1:8085/health", script)
        self.assertIn("http://127.0.0.1:8085/set_environment", script)
        self.assertNotIn("http://127.0.0.1:8085/add_usd", script)
        self.assertEqual(script.count("/set_environment"), 1)
        self.assertIn("MRS_TargetCube", script)
        syntax = subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=False
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    @unittest.skipIf(SceneTaskCommandBuilder is None, "scene import command is not implemented yet")
    def test_arena_scene_import_preserves_registry_asset_scale(self):
        from openflex_gui.isaacsim_workflow import IsaacSimConfig

        simulation = IsaacSimConfig(
            target_id="local", host="", user="", port=22, key_path="",
            ros_setup="/opt/ros/setup.bash",
            underlay_setup="/home/robot/openflex_ws/install/setup.bash",
            repo_root="/home/robot/MRS_ROBOT_sim",
            isaac_path="/home/robot/isaacsim",
        )
        command = SceneTaskCommandBuilder.build_import(
            simulation,
            [{
                "asset": (
                    "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/"
                    "Assets/Isaac/6.0/Isaac/Environments/table.usd"
                ),
                "prim_name": "MRS_ArenaTable",
                "pose": {},
                "scale": [1.0, 1.0, 0.7],
            }],
        )

        self.assertIn('"scale":[1.0,1.0,0.7]', command.arguments[-1])

    @unittest.skipIf(SceneTaskCommandBuilder is None, "scene import command is not implemented yet")
    def test_scene_import_rejects_nonpositive_asset_scale(self):
        from openflex_gui.isaacsim_workflow import IsaacSimConfig

        simulation = IsaacSimConfig(
            target_id="local", host="", user="", port=22, key_path="",
            ros_setup="/opt/ros/setup.bash",
            underlay_setup="/home/robot/openflex_ws/install/setup.bash",
            repo_root="/home/robot/MRS_ROBOT_sim",
            isaac_path="/home/robot/isaacsim",
        )

        with self.assertRaisesRegex(ValueError, "scale"):
            SceneTaskCommandBuilder.build_import(
                simulation,
                [{
                    "asset": "sim_runtime/assets/environments/openflex_pick_cube.usda",
                    "prim_name": "MRS_TargetCube",
                    "pose": {},
                    "scale": [1.0, 0.0, 1.0],
                }],
            )

    @unittest.skipIf(SceneTaskCommandBuilder is None, "scene import command is not implemented yet")
    def test_scene_import_checks_remote_arena_usd_before_posting_the_manifest(self):
        import subprocess

        from openflex_gui.isaacsim_workflow import IsaacSimConfig

        simulation = IsaacSimConfig(
            target_id="local", host="", user="", port=22, key_path="",
            ros_setup="/opt/ros/setup.bash",
            underlay_setup="/home/robot/openflex_ws/install/setup.bash",
            repo_root="/home/robot/MRS_ROBOT_sim",
            isaac_path="/home/robot/isaacsim",
        )
        remote_asset = (
            "https://omniverse-content-staging.s3-us-west-2.amazonaws.com/"
            "Assets/Isaac/6.0/Isaac/IsaacLab/Arena/assets/objects/banana.usd"
        )
        command = SceneTaskCommandBuilder.build_import(
            simulation,
            [{"asset": remote_asset, "prim_name": "MRS_ArenaBanana", "pose": {}}],
        )
        script = command.arguments[-1]

        self.assertIn("curl --head --location --fail", script)
        self.assertIn(remote_asset, script)
        self.assertNotIn(f"test -f {remote_asset}", script)
        syntax = subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=False
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    @unittest.skipIf(SceneTaskCommandBuilder is None, "scene import command is not implemented yet")
    def test_scene_switch_uses_replace_endpoint_instead_of_appending_assets(self):
        from openflex_gui.isaacsim_workflow import IsaacSimConfig

        simulation = IsaacSimConfig(
            target_id="local", host="", user="", port=22, key_path="",
            ros_setup="/opt/ros/setup.bash",
            underlay_setup="/home/robot/openflex_ws/install/setup.bash",
            repo_root="/home/robot/MRS_ROBOT_sim",
            isaac_path="/home/robot/isaacsim",
        )
        command = SceneTaskCommandBuilder.build_import(
            simulation,
            [
                {
                    "asset": "sim_runtime/assets/environments/openflex_tabletop.usda",
                    "prim_name": "MRS_Tabletop",
                    "pose": {"x": 1.05, "z": 0.0},
                },
                {
                    "asset": "sim_runtime/assets/environments/openflex_pick_cube.usda",
                    "prim_name": "MRS_TargetCube",
                    "pose": {"x": 1.05, "z": 0.78},
                },
            ],
        )
        script = command.arguments[-1]

        self.assertIn("http://127.0.0.1:8085/set_environment", script)
        self.assertNotIn("http://127.0.0.1:8085/add_usd", script)
        self.assertIn("MRS_Tabletop", script)
        self.assertIn("MRS_TargetCube", script)

    @unittest.skipIf(SceneTaskCommandBuilder is None, "scene import command is not implemented yet")
    def test_scene_import_command_rejects_path_traversal(self):
        from openflex_gui.isaacsim_workflow import IsaacSimConfig

        simulation = IsaacSimConfig(
            target_id="local", host="", user="", port=22, key_path="",
            ros_setup="/opt/ros/setup.bash",
            underlay_setup="/home/robot/openflex_ws/install/setup.bash",
            repo_root="/home/robot/MRS_ROBOT_sim",
            isaac_path="/home/robot/isaacsim",
        )
        with self.assertRaisesRegex(ValueError, "仓库内"):
            SceneTaskCommandBuilder.build_import(
                simulation,
                [{"asset": "../../outside.usda", "prim_name": "MRS_Outside", "pose": {}}],
            )


if __name__ == "__main__":
    unittest.main()
