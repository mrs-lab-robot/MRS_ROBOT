import json
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[5]
START_INFERENCE = REPO_ROOT / "scripts" / "start_inference.sh"


class StartInferenceScriptTest(unittest.TestCase):
    def test_dry_run_accepts_arena_simulation_and_real_inference_configs(self):
        task_config = {
            "simulation": {"target_id": "local", "local": True},
            "vla_workspace": "/tmp/openflex_vla",
            "lerobot_python": "/tmp/lerobot/bin/python",
            "dataset_root": "/tmp/datasets",
            "lerobot_pythonpath": "",
        }
        cases = (
            ({
                "action": "arena_evaluation", "arena_root": "/tmp/arena",
                "python_path": "/tmp/arena/.venv/bin/python",
                "task_id": "openflex_dual_arm_box_transport",
                "checkpoint": "/tmp/model/checkpoints/100/pretrained_model",
                "episodes": 3, "seed_start": 11,
                "result_path": "/tmp/evaluation.json", "device": "cuda:0",
                "remote_profile": None,
            }, ("action: arena_evaluation", "openflex_dual_arm_box_transport")),
            ({
                "action": "simulation_inference", "task_config": task_config,
                "inference": {
                    "model_path": "/tmp/model/checkpoints/100/pretrained_model",
                    "schema_path": "/tmp/schema.yaml", "camera_path": "/tmp/cameras.yaml",
                    "dataset_repo_id": "openflex/evaluation", "task": "pick object",
                    "fps": 15, "episode_time_s": 20, "episodes": 2, "device": "auto",
                },
            }, ("action: simulation_inference", "openflex/evaluation")),
            ({
                "action": "real_inference", "task_config": task_config,
                "inference": {
                    "model_path": "/tmp/model/checkpoints/100/pretrained_model",
                    "schema_path": "/tmp/schema.yaml", "camera_path": "/tmp/cameras.yaml",
                    "dataset_repo_id": "openflex/evaluation", "task": "pick object",
                    "fps": 15, "episode_time_s": 20, "episodes": 2, "device": "cpu",
                    "prepared_config_path": "/tmp/plan.json",
                },
            }, ("action: real_inference", "/tmp/plan.json")),
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "inference.yaml"
            for config, expected in cases:
                with self.subTest(action=config["action"]):
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    result = subprocess.run(
                        ["bash", str(START_INFERENCE), "--config", str(config_path), "--dry-run"],
                        text=True,
                        capture_output=True,
                        check=False,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    for value in expected:
                        self.assertIn(value, result.stdout)


if __name__ == "__main__":
    unittest.main()
