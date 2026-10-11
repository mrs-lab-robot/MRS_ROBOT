"""Regression tests for single-entry simulation machine profile migration."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openflex_gui.simulation_machine_profiles import (
    SimulationMachineProfileStore,
    load_simulation_profiles,
)


class SingleEntryMachineProfileTest(unittest.TestCase):
    def _write_profile(self, directory: Path, content: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "local.yaml").write_text(content, encoding="utf-8")

    def test_legacy_arena_paths_are_migrated_to_single_entry_names(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                """
id: local
name: Local
local: true
repo_root: /workspace/sim
arena_python_path: /workspace/sim/.venv/bin/python
arena_client_address: 198.51.100.81
arena_hdf5_root: /data/episodes
dataset_root: /data/lerobot
""",
            )

            profile = load_simulation_profiles(directory)["local"]

            self.assertEqual(profile["isaac_lab_python"], "/workspace/sim/.venv/bin/python")
            self.assertEqual(profile["sim_client_address"], "198.51.100.81")
            self.assertEqual(profile["episode_root"], "/data/episodes")

    def test_saved_profile_persists_single_entry_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._write_profile(
                directory,
                "id: local\nname: Local\nlocal: true\n",
            )
            store = SimulationMachineProfileStore(directory)
            store.save(
                {
                    "id": "local",
                    "name": "Local",
                    "local": True,
                    "isaac_lab_python": "/sim/python",
                    "episode_root": "/data/episodes",
                    "sim_client_address": "127.0.0.1",
                    "control_hz": 20,
                    "gpu_id": 2,
                }
            )

            profile = load_simulation_profiles(directory)["local"]

            self.assertEqual(profile["isaac_lab_python"], "/sim/python")
            self.assertEqual(profile["episode_root"], "/data/episodes")
            self.assertEqual(profile["sim_client_address"], "127.0.0.1")
            self.assertEqual(profile["control_hz"], 20)
            self.assertEqual(profile["gpu_id"], 2)


if __name__ == "__main__":
    unittest.main()
