from pathlib import Path
import unittest


try:
    from openflex_gui.arena_reset_randomization import ArenaResetRandomizationCatalog
except ImportError:
    ArenaResetRandomizationCatalog = None


PROJECT_ROOT = Path(__file__).resolve().parents[5]
ARENA_PROJECT = PROJECT_ROOT / "MRS_ROBOT_sim" / "arena_benchmark"


class ArenaResetRandomizationCatalogTest(unittest.TestCase):
    def test_banana_scene_declares_only_supported_object_and_light_ranges(self):
        self.assertIsNotNone(ArenaResetRandomizationCatalog)
        catalog = ArenaResetRandomizationCatalog(
            ARENA_PROJECT / "configs" / "environments" / "reset_randomization.yaml"
        )

        declaration = catalog.for_selection(
            scene_id="robolab/scenes/banana_bowl",
            task_id="robolab/tasks/banana_in_bowl",
        )

        self.assertEqual(
            declaration["objects"]["banana"],
            {"position_xy_m": [-0.02, 0.02], "yaw_deg": [-15.0, 15.0]},
        )
        self.assertEqual(
            declaration["light"],
            {"prim_path": "/World/Light", "intensity": [1000.0, 1800.0]},
        )
        self.assertNotIn("bowl", declaration["objects"])

    def test_task_declaration_overrides_scene_declaration_without_mutating_catalog(self):
        catalog = ArenaResetRandomizationCatalog.from_data({
            "scenes": {
                "scene": {
                    "objects": {"banana": {"yaw_deg": [-10, 10]}},
                    "light": {"prim_path": "/World/Light", "intensity": [800, 1200]},
                }
            },
            "tasks": {
                "task": {"objects": {"banana": {"position_xy_m": [-0.01, 0.01]}}}
            },
        })

        merged = catalog.for_selection(scene_id="scene", task_id="task")

        self.assertEqual(
            merged["objects"]["banana"],
            {"yaw_deg": [-10.0, 10.0], "position_xy_m": [-0.01, 0.01]},
        )
        merged["objects"]["banana"]["yaw_deg"][0] = -99
        self.assertEqual(
            catalog.for_selection(scene_id="scene", task_id="task")["objects"]["banana"]["yaw_deg"],
            [-10.0, 10.0],
        )

    def test_invalid_or_unsupported_ranges_are_rejected(self):
        self.assertIsNotNone(ArenaResetRandomizationCatalog)
        with self.assertRaisesRegex(ValueError, "范围"):
            ArenaResetRandomizationCatalog.from_data({
                "scenes": {
                    "scene": {"objects": {"banana": {"yaw_deg": [30, -30]}}}
                }
            })
        with self.assertRaisesRegex(ValueError, "不支持"):
            ArenaResetRandomizationCatalog.from_data({
                "scenes": {"scene": {"objects": {"banana": {"scale": [0.9, 1.1]}}}}
            })


if __name__ == "__main__":
    unittest.main()
