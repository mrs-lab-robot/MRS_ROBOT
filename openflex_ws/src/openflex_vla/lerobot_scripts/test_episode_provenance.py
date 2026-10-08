"""Tests for sidecar provenance linked to LeRobot episode indices."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from episode_provenance import EpisodeProvenanceWriter


class TestEpisodeProvenanceWriter(unittest.TestCase):
    def test_finalized_episode_links_actions_and_dataset_frame_count(self):
        with TemporaryDirectory() as directory:
            writer = EpisodeProvenanceWriter(Path(directory), dataset_repo_id="local/demo")
            episode_id = writer.begin_episode(
                dataset_episode_index=4,
                task_id="box_transport",
                input_source="pico_teleop",
                config_sha256="abc123",
            )
            writer.append_step(
                observation_timestamp_s=0.0,
                input_action={"left_joint.pos": 0.25},
                robot_command={"left_joint.pos": 0.24},
                robot_reported_action={"left_joint.pos": 0.23},
                command_dispatch_enabled=True,
            )
            writer.append_step(
                observation_timestamp_s=0.1,
                input_action={"left_joint.pos": 0.5},
                robot_command={"left_joint.pos": 0.49},
                robot_reported_action={"left_joint.pos": 0.48},
                command_dispatch_enabled=True,
            )

            result = writer.finish_episode(expected_dataset_frames=2)

            self.assertEqual(result["episode_id"], episode_id)
            self.assertEqual(result["dataset_episode_index"], 4)
            self.assertEqual(result["quality_status"], "structure_valid_pending_review")
            self.assertFalse(result["mimic_eligible"])
            self.assertFalse(result["training_eligible"])
            sidecar = Path(directory) / "episode_000004.jsonl"
            records = [json.loads(line) for line in sidecar.read_text().splitlines()]
            self.assertEqual(records[0]["record_type"], "episode")
            self.assertEqual(records[1]["step_index"], 0)
            self.assertEqual(records[2]["step_index"], 1)
            self.assertEqual(records[2]["robot_reported_action"]["left_joint.pos"], 0.48)
            self.assertEqual(records[-1]["record_type"], "summary")

    def test_frame_count_mismatch_is_quarantined_not_valid(self):
        with TemporaryDirectory() as directory:
            writer = EpisodeProvenanceWriter(Path(directory), dataset_repo_id="local/demo")
            writer.begin_episode(
                dataset_episode_index=0,
                task_id="nav",
                input_source="scripted_expert",
                config_sha256="abc123",
            )
            writer.append_step(
                observation_timestamp_s=0.0,
                input_action={"base_vx": 0.1},
                robot_command={"base_vx": 0.1},
                robot_reported_action=None,
                command_dispatch_enabled=False,
            )

            result = writer.finish_episode(expected_dataset_frames=2)

            self.assertEqual(result["quality_status"], "quarantined")
            self.assertEqual(result["quarantine_reason"], "dataset_frame_count_mismatch")
            self.assertTrue((Path(directory) / "episode_000000.quarantined.jsonl").exists())
            self.assertFalse((Path(directory) / "episode_000000.jsonl").exists())

    def test_timestamps_must_be_monotonic_and_finite(self):
        with TemporaryDirectory() as directory:
            writer = EpisodeProvenanceWriter(Path(directory), dataset_repo_id="local/demo")
            writer.begin_episode(
                dataset_episode_index=0,
                task_id="nav",
                input_source="scripted_expert",
                config_sha256="abc123",
            )
            writer.append_step(
                observation_timestamp_s=1.0,
                input_action={"base_vx": 0.1},
                robot_command={"base_vx": 0.1},
                robot_reported_action=None,
                command_dispatch_enabled=False,
            )
            with self.assertRaisesRegex(ValueError, "monotonic"):
                writer.append_step(
                    observation_timestamp_s=0.5,
                    input_action={"base_vx": 0.2},
                    robot_command={"base_vx": 0.2},
                    robot_reported_action=None,
                    command_dispatch_enabled=False,
                )
            partial = writer.mark_incomplete(reason="test_interruption")
            self.assertTrue(partial.is_file())
            records = [json.loads(line) for line in partial.read_text().splitlines()]
            self.assertEqual(records[-1]["quality_status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
