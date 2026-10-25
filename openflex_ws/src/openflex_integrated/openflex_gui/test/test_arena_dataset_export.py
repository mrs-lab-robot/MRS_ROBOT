from __future__ import annotations

import os
import shlex
import tempfile
import unittest
from pathlib import Path
from typing import Any

from openflex_gui.arena_dataset_export import ArenaDatasetExportCommandBuilder


class ArenaDatasetExportCommandBuilderTest(unittest.TestCase):
    @staticmethod
    def shell_script(command) -> str:
        """Return the shell body, unwrapping the `bash -lc` layer used over SSH."""
        if command.program == "ssh":
            return shlex.split(command.arguments[-1])[2]
        return command.arguments[-1]


    def setUp(self):
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary_directory.name)
        self.arena_root = self.root / "arena project"
        self.script = self.arena_root / "scripts" / "export_arena_hdf5_to_lerobot.py"
        self.script.parent.mkdir(parents=True)
        self.script.write_text("", encoding="utf-8")
        self.hdf5_python = self.root / "arena python"
        self.hdf5_python.write_text("#!/bin/sh\n", encoding="utf-8")
        self.hdf5_python.chmod(0o755)
        self.lerobot_python = self.root / "lerobot python"
        self.lerobot_python.write_text("#!/bin/sh\n", encoding="utf-8")
        self.lerobot_python.chmod(0o755)
        self.source_directory = self.root / "arena episodes"
        self.source_directory.mkdir()
        self.output_root = self.root / "datasets"

    def tearDown(self):
        self._temporary_directory.cleanup()

    def local_profile(self, **changes):
        profile = {
            "local": True,
            "arena_repo_root": str(self.arena_root),
            "arena_python_path": str(self.hdf5_python),
            "lerobot_python": str(self.lerobot_python),
            "dataset_root": str(self.output_root),
        }
        profile.update(changes)
        return profile

    def remote_profile(self, **changes):
        profile = {
            "local": False,
            "host": "192.0.2.20",
            "user": "robot",
            "port": 2202,
            "key_path": "/home/robot/.ssh/arena",
            "arena_repo_root": "/home/robot/MRS_ROBOT_sim/arena_benchmark",
            "arena_python_path": "/home/robot/.venv/arena/bin/python",
            "lerobot_python": "/home/robot/.venv/lerobot/bin/python",
            "dataset_root": "/data/lerobot",
        }
        profile.update(changes)
        return profile

    def test_builds_a_local_non_overwriting_export_command_for_a_saved_episode(self):
        """Append-only: an existing dataset is never overwritten, duplicates skip."""
        (self.source_directory / "episode one.hdf5").write_bytes(b"hdf5")

        command = ArenaDatasetExportCommandBuilder.build_append_batch(
            machine_profile=self.local_profile(),
            source_directory=str(self.source_directory),
            source_names=("episode one.hdf5",),
            output_root=str(self.output_root),
            repo_id="openflex/pick_cube_001",
            fps=15,
            task="Pick the cube",
            state_dim=25,
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertEqual(command.arguments[:3], ["--wait", "/bin/bash", "-c"])
        script = self.shell_script(command)

        self.assertIn("set -e", script)
        self.assertIn(
            "staging_root=$(mktemp -d -t mrs-hdf5-lerobot.XXXXXX)", script
        )
        self.assertIn("trap 'rm -rf -- \"$staging_root\"' EXIT", script)
        self.assertIn(
            "HDF5_TO_LEROBOT_PROGRESS 1/1 episode one.hdf5", script
        )
        episode = self.source_directory / "episode one.hdf5"
        self.assertIn(
            f"{shlex.quote(str(self.hdf5_python))} {shlex.quote(str(self.script))} "
            f"--source {shlex.quote(str(episode))} --prepare-only "
            "--prepared-output $staging_root/episode_0001",
            script,
        )
        self.assertIn(
            f"{shlex.quote(str(self.lerobot_python))} {shlex.quote(str(self.script))} "
            "--prepared-dir $staging_root/episode_0001 --append-prepared",
            script,
        )
        self.assertIn(f"--output-root {shlex.quote(str(self.output_root))}", script)
        self.assertIn("--repo-id openflex/pick_cube_001", script)
        self.assertIn("--fps 15", script)
        self.assertIn("--state-dim 25", script)
        self.assertIn(f"--task {shlex.quote('Pick the cube')}", script)
        self.assertIn("HDF5_TO_LEROBOT_DONE 1/1 episode one.hdf5", script)
        self.assertIn(
            "test -f "
            + shlex.quote(
                str(self.output_root / "openflex" / "pick_cube_001" / "meta" / "info.json")
            ),
            script,
        )
        self.assertIn("LeRobot meta/info.json 未生成", script)
        # Append-only semantics: duplicates are skipped by the converter instead
        # of being refused up front with a "test ! -e" guard.
        self.assertNotIn("test ! -e", script)

    def test_builds_remote_export_for_hdf5_and_lerobot_on_the_same_arena_host(self):
        command = ArenaDatasetExportCommandBuilder.build_append_batch(
            machine_profile=self.remote_profile(),
            source_directory="/data/arena episodes",
            source_names=("episode 01.hdf5", "episode 02.hdf5"),
            output_root="/data/lerobot",
            repo_id="openflex/pick_cube_001",
            fps=15,
            task="Pick the cube",
            state_dim=19,
        )

        self.assertEqual(command.program, "ssh")
        self.assertIn("-T", command.arguments)
        self.assertIn("-p", command.arguments)
        self.assertIn("2202", command.arguments)
        self.assertIn("-i", command.arguments)
        self.assertIn("/home/robot/.ssh/arena", command.arguments)
        self.assertIn("robot@192.0.2.20", command.arguments)
        script = self.shell_script(command)
        self.assertIn(
            "test -f /home/robot/MRS_ROBOT_sim/arena_benchmark/scripts/"
            "export_arena_hdf5_to_lerobot.py",
            script,
        )
        self.assertIn("HDF5_TO_LEROBOT_PROGRESS 1/2 episode 01.hdf5", script)
        self.assertIn("HDF5_TO_LEROBOT_PROGRESS 2/2 episode 02.hdf5", script)
        self.assertIn(
            f"--source {shlex.quote('/data/arena episodes/episode 01.hdf5')}", script
        )
        self.assertIn(
            f"--source {shlex.quote('/data/arena episodes/episode 02.hdf5')}", script
        )
        self.assertIn("--prepare-only", script)
        self.assertIn("--append-prepared", script)
        self.assertIn("/home/robot/.venv/arena/bin/python", script)
        self.assertIn("/home/robot/.venv/lerobot/bin/python", script)
        self.assertIn("--output-root /data/lerobot", script)
        self.assertIn("--repo-id openflex/pick_cube_001", script)
        self.assertIn("--state-dim 19", script)
        self.assertIn(
            "test -f /data/lerobot/openflex/pick_cube_001/meta/info.json", script
        )
        self.assertNotIn("test ! -e", script)

    def test_remote_export_requires_absolute_remote_paths_and_valid_ids(self):
        options = dict(
            machine_profile=self.remote_profile(arena_repo_root="relative/arena"),
            source_directory="/data/arena episodes",
            source_names=("episode.hdf5",),
            output_root="/data/lerobot",
            repo_id="openflex/demo",
            fps=15,
            task="task",
            state_dim=25,
        )
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            ArenaDatasetExportCommandBuilder.build_append_batch(**options)

        options["machine_profile"] = self.remote_profile()
        options["source_directory"] = "relative episodes"
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            ArenaDatasetExportCommandBuilder.build_append_batch(**options)

        options["source_directory"] = "/data/arena episodes"
        options["output_root"] = "relative/lerobot"
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            ArenaDatasetExportCommandBuilder.build_append_batch(**options)

        options["output_root"] = "/data/lerobot"
        options["repo_id"] = "../../escape"
        with self.assertRaisesRegex(ValueError, "repo_id"):
            ArenaDatasetExportCommandBuilder.build_append_batch(**options)

        options["repo_id"] = "openflex/demo"
        options["machine_profile"] = self.remote_profile(host="")
        with self.assertRaisesRegex(ValueError, "SSH"):
            ArenaDatasetExportCommandBuilder.build_append_batch(**options)

    def test_rejects_invalid_dataset_ids_and_export_rates_before_launch(self):
        (self.source_directory / "episode.hdf5").write_bytes(b"hdf5")
        arguments: dict[str, Any] = dict(
            machine_profile=self.local_profile(),
            source_directory=str(self.source_directory),
            source_names=("episode.hdf5",),
            output_root=str(self.output_root),
            repo_id="openflex/demo",
            fps=15,
            task="task",
            state_dim=25,
        )

        with self.assertRaisesRegex(ValueError, "repo_id"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "repo_id": "../../outside"}
            )
        for fps in (0, 61):
            with self.subTest(fps=fps), self.assertRaisesRegex(ValueError, "FPS"):
                ArenaDatasetExportCommandBuilder.build_append_batch(
                    **{**arguments, "fps": fps}
                )
        with self.assertRaisesRegex(ValueError, "Schema"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "state_dim": 20}
            )
        with self.assertRaisesRegex(ValueError, "task"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "task": "   "}
            )
        with self.assertRaisesRegex(ValueError, "勾选"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "source_names": ()}
            )
        with self.assertRaisesRegex(ValueError, "执行机器"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "machine_profile": self.local_profile(lerobot_python="")}
            )

    def test_local_export_rejects_missing_episode_and_non_executable_python(self):
        arguments: dict[str, Any] = dict(
            machine_profile=self.local_profile(),
            source_directory=str(self.source_directory),
            source_names=("missing.hdf5",),
            output_root=str(self.output_root),
            repo_id="openflex/demo",
            fps=15,
            task="task",
            state_dim=25,
        )
        with self.assertRaises(FileNotFoundError):
            ArenaDatasetExportCommandBuilder.build_append_batch(**arguments)

        (self.source_directory / "episode.hdf5").write_bytes(b"hdf5")
        (self.source_directory / "notes.txt").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "HDF5 episode"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "source_names": ("notes.txt",)}
            )

        self.lerobot_python.chmod(0o644)
        self.assertFalse(os.access(self.lerobot_python, os.X_OK))
        with self.assertRaisesRegex(ValueError, "LeRobot Python"):
            ArenaDatasetExportCommandBuilder.build_append_batch(
                **{**arguments, "source_names": ("episode.hdf5",)}
            )


if __name__ == "__main__":
    unittest.main()
