from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openflex_gui.arena_dataset_export import ArenaDatasetExportCommandBuilder


class ArenaDatasetExportCommandBuilderTest(unittest.TestCase):
    def test_builds_a_local_non_overwriting_export_command_for_a_saved_episode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arena_root = root / "arena project"
            script = arena_root / "scripts" / "export_arena_hdf5_to_lerobot.py"
            script.parent.mkdir(parents=True)
            script.write_text("", encoding="utf-8")
            source = root / "episode one.hdf5"
            source.write_bytes(b"hdf5")
            output_root = root / "datasets"

            command = ArenaDatasetExportCommandBuilder.build(
                arena_root=str(arena_root),
                python_path="/usr/bin/python3",
                hdf5_python_path="/usr/bin/python3",
                source_hdf5=str(source),
                output_root=str(output_root),
                repo_id="openflex/pick_cube_001",
                fps=15,
                task="Pick the cube",
            )

            script_text = command.arguments[-1]
            self.assertIn("test ! -e", script_text)
            self.assertIn("--source", script_text)
            self.assertIn("--prepare-only", script_text)
            self.assertIn("--prepared-dir", script_text)
            self.assertIn("Arena HDF5 Python", script_text)
            self.assertIn("episode one.hdf5", script_text)
            self.assertIn("--output-root", script_text)
            self.assertIn("openflex/pick_cube_001", script_text)
            self.assertIn("--fps 15", script_text)
            self.assertIn("Pick the cube", script_text)

    def test_builds_remote_export_for_hdf5_and_lerobot_on_the_same_arena_host(self):
        command = ArenaDatasetExportCommandBuilder.build_remote(
            remote_profile={
                "host": "192.0.2.20", "user": "robot", "port": 2202,
                "key_path": "/home/robot/.ssh/arena",
            },
            arena_root="/home/robot/MRS_ROBOT_sim/arena_benchmark",
            python_path="/home/robot/.venv/lerobot/bin/python",
            hdf5_python_path="/home/robot/.venv/arena/bin/python",
            source_hdf5="/data/arena episodes/episode 01.hdf5",
            output_root="/data/lerobot",
            repo_id="openflex/pick_cube_001",
            fps=15,
            task="Pick the cube",
        )

        self.assertEqual(command.program, "ssh")
        self.assertIn("-T", command.arguments)
        self.assertIn("-p", command.arguments)
        self.assertIn("2202", command.arguments)
        self.assertIn("-i", command.arguments)
        self.assertIn("robot@192.0.2.20", command.arguments)
        script = command.arguments[-1]
        self.assertIn("test -x", script)
        self.assertIn("episode 01.hdf5", script)
        self.assertIn("test ! -e", script)
        self.assertIn("--prepare-only", script)
        self.assertIn("--output-root /data/lerobot", script)
        self.assertIn("openflex/pick_cube_001", script)

    def test_remote_export_requires_absolute_remote_paths_and_valid_ids(self):
        options = dict(
            remote_profile={"host": "arena", "user": "robot"},
            arena_root="relative/arena",
            python_path="/venv/bin/python",
            hdf5_python_path="/venv/bin/python",
            source_hdf5="/data/episode.hdf5",
            output_root="/data/lerobot",
            repo_id="../../escape",
            fps=15,
            task="task",
        )
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            ArenaDatasetExportCommandBuilder.build_remote(**options)

        options["arena_root"] = "/home/robot/arena"
        with self.assertRaisesRegex(ValueError, "dataset ID"):
            ArenaDatasetExportCommandBuilder.build_remote(**options)

    def test_rejects_invalid_dataset_ids_and_export_rates_before_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "scripts" / "export_arena_hdf5_to_lerobot.py"
            script.parent.mkdir(parents=True)
            script.write_text("", encoding="utf-8")
            source = root / "episode.hdf5"
            source.write_bytes(b"hdf5")
            arguments = dict(
                arena_root=str(root),
                python_path="/usr/bin/python3",
                hdf5_python_path="/usr/bin/python3",
                source_hdf5=str(source),
                output_root=str(root / "datasets"),
                task="task",
            )
            with self.assertRaisesRegex(ValueError, "dataset ID"):
                ArenaDatasetExportCommandBuilder.build(
                    **arguments, repo_id="../../outside", fps=15
                )
            with self.assertRaisesRegex(ValueError, "FPS"):
                ArenaDatasetExportCommandBuilder.build(
                    **arguments, repo_id="openflex/demo", fps=0
                )


if __name__ == "__main__":
    unittest.main()
