import json
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[5]
START_TRAINING = REPO_ROOT / "scripts" / "start_training.sh"


class StartTrainingScriptTest(unittest.TestCase):
    def test_dry_run_dispatches_training_page_actions(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            dataset = temp / "dataset"
            (dataset / "meta").mkdir(parents=True)
            (dataset / "meta/info.json").write_text("{}", encoding="utf-8")
            download_dir = temp / "models"
            download_dir.mkdir()
            remote = {
                "name": "gpu", "local": False, "host": "192.0.2.8",
                "user": "trainer", "port": 22, "remote_root": "/data/lerobot",
                "environment": "lerobot-act",
            }
            cases = (
                ({
                    "action": "environment_check",
                    "server": {"name": "local", "local": True},
                    "local_environment": "",
                }, ("remote: false", "torchrun")),
                ({
                    "action": "train", "server": {"name": "local", "local": True},
                    "local_environment": "", "training": {
                        "dataset_path": str(dataset),
                        "dataset_repo_id": "openflex/pick_cube", "model": "ACT",
                        "steps": 123, "batch_size": 2,
                        "output_dir": str(temp / "output"),
                    },
                }, ("--steps=123", "--policy.type=act")),
                ({
                    "action": "upload", "server": remote,
                    "dataset_path": str(dataset),
                    "dataset_repo_id": "openflex/pick_cube",
                    "dataset_is_remote": False,
                }, ("rsync", "trainer@192.0.2.8:/data/lerobot/openflex/pick_cube/")),
                ({
                    "action": "download", "server": remote,
                    "remote_path": "/data/lerobot/outputs/pick_cube_act",
                    "local_destination": str(download_dir),
                }, ("rsync", "trainer@192.0.2.8:/data/lerobot/outputs/pick_cube_act/")),
            )

            for index, (config, expected) in enumerate(cases):
                with self.subTest(action=config["action"]):
                    config_path = temp / f"training-{index}.yaml"
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    result = subprocess.run(
                        ["bash", str(START_TRAINING), "--config", str(config_path), "--dry-run"],
                        text=True,
                        capture_output=True,
                        check=False,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    for value in expected:
                        self.assertIn(value, result.stdout)


if __name__ == "__main__":
    unittest.main()
