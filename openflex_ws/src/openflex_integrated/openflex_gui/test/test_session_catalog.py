from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openflex_gui.session_catalog import SessionCatalog


class SessionCatalogTest(unittest.TestCase):
    def test_discovers_shared_isaac_lab_capture_tasks_and_compatibility(self):
        repo_root = Path(__file__).resolve().parents[5] / "MRS_ROBOT_sim"
        catalog = SessionCatalog(repo_root / "sim_runtime" / "config")

        self.assertEqual(
            set(catalog.tasks),
            {"navigation_to_goal", "dual_arm_box_transport"},
        )
        self.assertTrue(catalog.compatible("flat_navigation", "navigation_to_goal", "openflex"))
        self.assertFalse(catalog.compatible("flat_navigation", "dual_arm_box_transport", "openflex"))
        detail = catalog.detail("dual_arm_box_tabletop", "dual_arm_box_transport")
        self.assertEqual(detail["maturity"], "draft")
        self.assertIn("base_camera", detail["required_sensors"])

    def test_rejects_task_referencing_unknown_scene(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scenes").mkdir()
            (root / "tasks").mkdir()
            (root / "scenes" / "known.yaml").write_text(
                "spec_version: '1.0'\nscene_id: known\n", encoding="utf-8"
            )
            (root / "tasks" / "capture.yaml").write_text(
                "spec_version: '1.0'\ntask_id: capture\nscene_id: missing\n"
                "capabilities: [capture]\nsupported_backends: [isaac_lab]\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "不存在的场景"):
                SessionCatalog(root)


if __name__ == "__main__":
    unittest.main()
