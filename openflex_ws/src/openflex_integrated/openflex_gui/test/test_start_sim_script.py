import json
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[5]
START_SIM = REPO_ROOT / "scripts" / "start_sim.sh"


class StartSimScriptTest(unittest.TestCase):
    def run_dry_run(self, config):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "run.yaml"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            return subprocess.run(
                ["bash", str(START_SIM), "--config", str(config_path), "--dry-run"],
                text=True,
                capture_output=True,
                check=False,
            )

    def test_dry_run_builds_arena_command_from_yaml(self):
        result = self.run_dry_run({
            "arena_root": "/tmp/arena",
            "python_path": "/tmp/arena/.venv/bin/python",
            "scene_yaml_path": "/tmp/arena/scene.yaml",
            "enable_cameras": True,
            "synthetic_vr": True,
            "record_image_hz": 30,
            "headless": True,
            "render_hz": 45,
            "physics_hz": 90,
            "record_dir": "/tmp/arena/data",
            "random_seed": 7,
            "episodes": 3,
            "remote_profile": None,
        })

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("command: bash scripts/run_native_isaac.sh", result.stdout)
        self.assertIn("--scene-yaml /tmp/arena/scene.yaml", result.stdout)
        self.assertIn("--enable_cameras", result.stdout)
        self.assertIn("--seed 7", result.stdout)
        self.assertIn("--episodes 3", result.stdout)

    def test_remote_dry_run_shows_yaml_script_transfer_and_ssh(self):
        result = self.run_dry_run({
            "arena_root": "/home/robot/arena",
            "python_path": "/home/robot/arena/.venv/bin/python",
            "record_dir": "/data/arena",
            "arena_client_address": "198.51.100.81",
            "remote_profile": {
                "host": "192.0.2.20",
                "user": "robot",
                "port": 2222,
                "key_path": "",
            },
        })

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scp_yaml:", result.stdout)
        self.assertIn("scp_script:", result.stdout)
        self.assertIn("ssh:", result.stdout)
        self.assertIn("192.0.2.20", result.stdout)
        self.assertIn("-L 127.0.0.1:24105:127.0.0.1:24105", result.stdout)


if __name__ == "__main__":
    unittest.main()
