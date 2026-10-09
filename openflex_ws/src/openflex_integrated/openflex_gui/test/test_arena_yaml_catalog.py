from pathlib import Path
import tempfile
import unittest

import yaml


try:
    from openflex_gui.arena_yaml_catalog import ArenaYamlCatalog
except ImportError:
    ArenaYamlCatalog = None


PROJECT_ROOT = Path(__file__).resolve().parents[5]
UPSTREAM_ENVIRONMENTS = (
    PROJECT_ROOT
    / "MRS_ROBOT_sim"
    / "third_party"
    / "IsaacLab-Arena"
    / "isaaclab_arena_environments"
)


class ArenaYamlCatalogTest(unittest.TestCase):
    def _catalog(self, root=UPSTREAM_ENVIRONMENTS):
        self.assertIsNotNone(
            ArenaYamlCatalog,
            "the GUI must discover Arena task and scene YAMLs without starting Kit",
        )
        return ArenaYamlCatalog(root)

    def test_upstream_robolab_task_resolves_its_scene_and_task_metadata(self):
        catalog = self._catalog()

        task = catalog.tasks["robolab/tasks/banana_in_bowl"]
        scene = catalog.scenes[task.scene_id]

        self.assertEqual(task.description, "pick up the banana and place it in the bowl")
        self.assertEqual(task.task_kinds, ("PickAndPlaceTask",))
        self.assertEqual(task.source_embodiment, "droid_abs_joint_pos")
        self.assertEqual(scene.scene_id, "robolab/scenes/banana_bowl")
        self.assertEqual(scene.background_registry_name, "maple_table_robolab")
        self.assertEqual(scene.object_ids, ("banana", "bowl"))
        self.assertTrue(task.openflex_compatible)

    def test_bundled_kitchen_graph_is_discoverable_as_one_scene_task_profile(self):
        catalog = self._catalog()

        task_id = "kitchen_bench/kitchen_bench_replicator_g_shape_banana_bowl"
        task = catalog.tasks[task_id]
        scene = catalog.scenes[task.scene_id]

        self.assertEqual(task.scene_id, task_id)
        self.assertEqual(scene.source_path, task.source_path)
        self.assertEqual(scene.background_registry_name, "replicator_kitchen_g_shape")
        self.assertEqual(task.task_kinds, ("PickAndPlaceTask",))
        self.assertFalse(task.openflex_compatible)
        self.assertIn("Droid 专用参数", task.compatibility_note)

    def test_upstream_catalog_exposes_all_scene_and_task_profiles(self):
        catalog = self._catalog()

        self.assertEqual(len(catalog.scenes), 51)
        self.assertEqual(len(catalog.tasks), 72)

    def test_external_scene_reference_cannot_escape_the_arena_environment_catalog(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            tasks = root / "robolab" / "tasks"
            tasks.mkdir(parents=True)
            (root / "outside.yaml").write_text(
                "background: {id: table, registry_name: table}\n", encoding="utf-8"
            )
            (tasks / "unsafe.yaml").write_text(
                yaml.safe_dump(
                    {
                        "env_name": "unsafe",
                        "external_yaml": "../../../outside.yaml",
                        "task": {
                            "description": "unsafe reference",
                            "subtasks": [{"kind": "PickAndPlaceTask", "params": {}}],
                        },
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "目录之外"):
                self._catalog(root)

    def test_standalone_graph_uses_its_own_embodiment_without_prior_external_yaml(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            catalog_root = Path(temp_dir)
            task_directory = catalog_root / "maple_table_top"
            task_directory.mkdir()
            (task_directory / "pick.yaml").write_text(
                yaml.safe_dump(
                    {
                        "env_name": "openflex_pick",
                        "embodiment": {
                            "id": "openflex",
                            "registry_name": "openflex",
                            "params": {},
                        },
                        "background": {"id": "table", "registry_name": "table"},
                        "objects": [{"id": "cube", "registry_name": "cube"}],
                        "task": {
                            "description": "pick the cube",
                            "subtasks": [{"kind": "PickAndPlaceTask", "params": {}}],
                        },
                    }
                ),
                encoding="utf-8",
            )

            task = self._catalog(catalog_root).tasks["maple_table_top/pick"]

        self.assertEqual(task.source_embodiment, "openflex")

    def test_first_party_openflex_tasks_are_available_without_upstream_yaml(self):
        catalog = self._catalog(
            PROJECT_ROOT / "MRS_ROBOT_sim" / "arena_benchmark" / "configs"
        )

        self.assertIn("openflex_dual_arm_box_transport", catalog.tasks)
        profile = catalog.tasks["openflex_dual_arm_box_transport"]
        self.assertEqual(profile.scene_id, "openflex_box_transport")
        self.assertTrue(profile.openflex_compatible)
        self.assertIn("openflex_pick_cube", catalog.tasks)


if __name__ == "__main__":
    unittest.main()
