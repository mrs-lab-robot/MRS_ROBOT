"""Integrity and failure tests; run using the robot's LeRobot Python."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from lerobot.datasets.compute_stats import get_feature_stats
from lerobot.datasets.lerobot_dataset import LeRobotDatasetMetadata
from lerobot.datasets.utils import get_hf_features_from_features

import openflex_edit_dataset as edit


def fixture(root, name="source", state_size=3, video=False, recorded=False):
    features = {"action": {"dtype": "float32", "shape": (2,), "names": ["a", "b"]},
                "observation.state": {"dtype": "float32", "shape": (state_size,), "names": None},
                "observation.tactile.test": {"dtype": "float32", "shape": (2, 3), "names": None}}
    if video:
        features["observation.images.test"] = {"dtype": "video", "shape": (32, 32, 3),
                                               "names": ["height", "width", "channels"]}
    meta = LeRobotDatasetMetadata.create(name, 10, features, root=root / name, use_videos=video)
    if video:
        import av
        from fractions import Fraction
        path = root / name / "videos/observation.images.test/chunk-000/file-000.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        with av.open(str(path), "w") as c:
            stream = c.add_stream("libx264", rate=10)
            stream.width = stream.height = 32
            stream.pix_fmt = "yuv420p"
            stream.options = {"crf": "20", "x264-params": "keyint=30:min-keyint=30:scenecut=0:bframes=0"}
            for i in range(7):
                image = np.zeros((32, 32, 3), np.uint8)
                image[:, :, 0] = i * 30
                image[::2, :, 1] = 180
                frame = av.VideoFrame.from_ndarray(image, format="rgb24")
                frame.pts, frame.time_base = i, Fraction(1, 10)
                for packet in stream.encode(frame): c.mux(packet)
            for packet in stream.encode(): c.mux(packet)
        meta.update_video_info()

    meta.save_episode_tasks(["task A", "task B"])
    schema = get_hf_features_from_features(meta.features).arrow_schema
    offset = 0
    for ep, length in enumerate((4, 3)):
        values = {
            "action": np.arange(length * 2, dtype=np.float32).reshape(length, 2) + ep * 100,
            "observation.state": np.arange(length * state_size, dtype=np.float32).reshape(length, state_size),
            "observation.tactile.test": np.arange(length * 6, dtype=np.float32).reshape(length, 2, 3) + ep * 50,
            "index": np.arange(offset, offset + length), "episode_index": np.full(length, ep),
            "frame_index": np.arange(length), "timestamp": np.arange(length, dtype=np.float32) / 10,
            "task_index": np.arange(length) % 2}
        table = pa.Table.from_pydict({k: v.tolist() for k, v in values.items()}, schema=schema)
        path = root / name / "data/chunk-000" / f"file-{ep:03d}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, path)
        stats = {k: get_feature_stats(v.reshape(-1, v.shape[-1]) if v.ndim > 1 else v.reshape(-1, 1), axis=0, keepdims=False)
                 for k, v in values.items()}
        metadata = {"data/chunk_index": 0, "data/file_index": ep}
        if video:
            stats["observation.images.test"] = {k: np.full((3, 1, 1), v) for k, v in
                                                {"min": 0., "max": 1., "mean": .5, "std": .2}.items()}
            stats["observation.images.test"]["count"] = np.array([length])
            prefix = "videos/observation.images.test/"
            metadata.update({prefix + "chunk_index": 0, prefix + "file_index": 0,
                             prefix + "from_timestamp": offset / 10,
                             prefix + "to_timestamp": (offset + length) / 10})
        meta.save_episode(ep, length, ["task A", "task B"], stats, metadata)
        if recorded:
            path = root / name / "openflex_episode_provenance" / f"episode_{ep:06d}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            records = [{"record_type": "episode", "schema_version": 1, "episode_id": f"capture-{ep}",
                        "dataset_episode_index": ep, "dataset_repo_id": name, "task_id": "task A"}]
            records += [{"record_type": "step", "step_index": i, "robot_command": {"original": i},
                         "wall_timestamp_ns": 1000000 + i} for i in range(length)]
            records += [{"record_type": "summary", "episode_id": f"capture-{ep}",
                         "dataset_episode_index": ep, "dataset_frame_count": length, "sidecar_step_count": length,
                         "training_eligible": False, "review_required": True, "quality_status": "pending_review"}]
            path.write_text("".join(json.dumps(r) + "\n" for r in records))
        offset += length
    meta._close_writer()


class SafeEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        fixture(self.root)
        self.before = edit.snapshot(self.root / "source")

    def tearDown(self):
        self.assertEqual(edit.snapshot(self.root / "source"), self.before)
        self.assertFalse(list(self.root.glob(".openflex-edit-*/")))
        self.temp.cleanup()

    def run_edit(self, command, **kwargs):
        args = dict(command=command, root=str(self.root), repo_id="source", new_repo_id="output",
                    repo_ids='["source", "second"]', new_task="renamed task", episode_indices="[0]",
                    splits='{"train": [0], "val": [1]}', seed=42)
        args.update(kwargs)
        return edit.run(argparse.Namespace(**args))

    def test_modify_all_three_task_references(self):
        self.run_edit("modify-task")
        out = edit.Source(self.root, "output")
        self.assertEqual(out.tasks, {0: "renamed task"})
        self.assertEqual([r["tasks"] for r in out.rows], [["renamed task"]] * 2)
        self.assertEqual(out.table(0)["task_index"].to_pylist(), [0] * 4)

    def test_missing_provenance_creates_honest_complete_derived_trace(self):
        self.run_edit("modify-task")
        for ep, length in enumerate((4, 3)):
            records, steps, summaries = edit.provenance_records(
                self.root / "output/openflex_episode_provenance" / f"episode_{ep:06d}.jsonl")
            self.assertEqual(records[0]["provenance_kind"], "derived_dataset")
            self.assertFalse(records[0]["recorded_provenance_available"])
            self.assertEqual(len(steps), length)
            self.assertTrue(all(s["task_id"] == "renamed task" for s in steps))
            self.assertTrue(all("robot_command" not in s and "wall_timestamp_ns" not in s for s in steps))
            self.assertEqual(summaries[0]["dataset_episode_index"], ep)

    def test_recorded_summary_reindexed_and_steps_review_flags_preserved(self):
        fixture(self.root, "captured", recorded=True)
        self.run_edit("delete-episodes", repo_id="captured")
        before, steps, _ = edit.provenance_records(self.root / "captured/openflex_episode_provenance/episode_000001.jsonl")
        after, new_steps, summaries = edit.provenance_records(self.root / "output/openflex_episode_provenance/episode_000000.jsonl")
        self.assertEqual(steps, new_steps)
        self.assertEqual(after[0]["dataset_episode_index"], 0)
        self.assertEqual(summaries[0]["dataset_episode_index"], 0)
        self.assertEqual(summaries[0]["dataset_repo_id"], "output")
        self.assertFalse(summaries[0]["training_eligible"])
        self.assertTrue(summaries[0]["review_required"])
        self.assertEqual(summaries[0]["quality_status"], "pending_review")
        self.assertEqual(summaries[0]["edited_from"]["original_summary"]["dataset_episode_index"], 1)

    def test_recorded_modify_updates_header_and_summary_task(self):
        fixture(self.root, "captured", recorded=True)
        self.run_edit("modify-task", repo_id="captured")
        rows, _, summaries = edit.provenance_records(self.root / "output/openflex_episode_provenance/episode_000001.jsonl")
        self.assertEqual(rows[0]["task_id"], "renamed task")
        self.assertEqual(summaries[0]["task_id"], "renamed task")

    def test_truncated_recorded_trace_never_publishes(self):
        fixture(self.root, "captured", recorded=True)
        path = self.root / "captured/openflex_episode_provenance/episode_000000.jsonl"
        lines = path.read_text().splitlines()
        path.write_text("\n".join([lines[0], *lines[2:]]) + "\n")
        with self.assertRaisesRegex(ValueError, "步索引不连续|步数与帧数不同"):
            self.run_edit("modify-task", repo_id="captured")
        self.assertFalse((self.root / "output").exists())

    def test_missing_data_rejected_before_native_loading(self):
        fixture(self.root, "incomplete")
        shutil.rmtree(self.root / "incomplete/data")
        with self.assertRaisesRegex(ValueError, "缺少 data"):
            self.run_edit("modify-task", repo_id="incomplete")
        self.assertFalse((self.root / "output").exists())

    def test_derived_trace_reedited_updates_current_frame_indices(self):
        self.run_edit("modify-task", new_repo_id="derived")
        self.run_edit("delete-episodes", repo_id="derived")
        _, steps, _ = edit.provenance_records(self.root / "output/openflex_episode_provenance/episode_000000.jsonl")
        self.assertEqual([s["dataset_frame_index"] for s in steps], [0, 1, 2])
        self.assertEqual([s["source_dataset_frame_index"] for s in steps], [4, 5, 6])

    def test_delete_reindexes_and_preserves_tactile(self):
        self.run_edit("delete-episodes")
        out = edit.Source(self.root, "output")
        self.assertEqual(out.table(0)["index"].to_pylist(), [0, 1, 2])
        original = edit.Source(self.root, "source").table(1)
        self.assertTrue(out.table(0)["observation.tactile.test"].equals(original["observation.tactile.test"]))

    def test_split_and_merge_roundtrip_multitask(self):
        self.run_edit("split")
        self.run_edit("merge", repo_ids='["source_train", "source_val"]')
        out = edit.Source(self.root, "output")
        original = edit.Source(self.root, "source")
        for i in range(2):
            self.assertTrue(out.table(i).equals(original.table(i), check_metadata=True))

    def test_invalid_indices_empty_overlap_path(self):
        for deleted in ("[2]", "[-1]", "[0, 0]", "[0, 1]", "[true]", "[]"):
            with self.subTest(deleted=deleted), self.assertRaises(ValueError):
                self.run_edit("delete-episodes", episode_indices=deleted)
        for splits in ('{"train": [0], "val": [0,1]}', '{"train":[0],"val":[]}',
                       '{"train":0.9,"val":0.1}', '{"train": [0], "../val": [1]}'):
            with self.subTest(splits=splits), self.assertRaises(ValueError):
                self.run_edit("split", splits=splits)
        with self.assertRaises(ValueError):
            self.run_edit("modify-task", new_repo_id="../unsafe")
        self.assertFalse((self.root / "output").exists())

    def test_existing_destination_is_preserved(self):
        (self.root / "output").mkdir()
        (self.root / "output/keep.txt").write_text("keep")
        with self.assertRaises(ValueError):
            self.run_edit("modify-task")
        self.assertEqual((self.root / "output/keep.txt").read_text(), "keep")

    def test_split_second_failure_leaves_no_final_output(self):
        original = edit.validate_output
        def fail_second(path, name, selection, task):
            if name.endswith("val"):
                raise RuntimeError("injected validation failure")
            return original(path, name, selection, task)
        edit.validate_output = fail_second
        try:
            with self.assertRaises(RuntimeError):
                self.run_edit("split")
        finally:
            edit.validate_output = original
        self.assertFalse((self.root / "source_train").exists())
        self.assertFalse((self.root / "source_val").exists())

    def test_incompatible_merge_is_rejected(self):
        fixture(self.root, "second", state_size=4)
        with self.assertRaises(ValueError):
            self.run_edit("merge")
        self.assertFalse((self.root / "output").exists())

    def test_non_keyframe_cut_is_pixel_lossless_and_exact_duration(self):
        fixture(self.root, "video_source", video=True)
        self.run_edit("delete-episodes", repo_id="video_source")
        out = edit.Source(self.root, "output")
        key = "observation.images.test"
        row = out.rows[0]
        self.assertEqual(row[f"videos/{key}/from_timestamp"], 0)
        self.assertAlmostEqual(row[f"videos/{key}/to_timestamp"], .3)
        import json
        manifest = json.loads((self.root / "output/meta/openflex_edit.json").read_text())
        self.assertEqual(manifest["video_files"][0]["method"], "lossless_rgb_encode")
        self.assertEqual(manifest["video_files"][0]["frames"], 3)
        self.assertTrue(manifest["video_files"][0]["pixels_equal"])

    def test_video_split_merge_keeps_all_selected_pixels_and_no_extra_frames(self):
        fixture(self.root, "video_source", video=True)
        self.run_edit("split", repo_id="video_source")
        self.run_edit("merge", repo_ids='["video_source_train", "video_source_val"]')
        import json
        manifest = json.loads((self.root / "output/meta/openflex_edit.json").read_text())
        self.assertEqual([v["frames"] for v in manifest["video_files"]], [4, 3])
        self.assertAlmostEqual(sum(v["duration_s"] for v in manifest["video_files"]), .7)
        self.assertTrue(all(v["pixels_equal"] for v in manifest["video_files"]))

    def test_publish_never_replaces_existing_directory(self):
        a, b = self.root / "a", self.root / "b"
        a.mkdir(); b.mkdir()
        with self.assertRaises(OSError):
            edit.publish(a, b)
        self.assertTrue(a.is_dir())
        self.assertTrue(b.is_dir())

    def verify_output(self):
        return edit.verify(argparse.Namespace(root=str(self.root), repo_ids='["output"]'))

    def test_existing_output_full_audit_is_read_only(self):
        fixture(self.root, "video_source", video=True, recorded=True)
        self.run_edit("delete-episodes", repo_id="video_source")
        before = edit.snapshot(self.root / "output")
        results = self.verify_output()
        self.assertTrue(results[0]["all_video_frames_rgb_checked"])
        self.assertEqual(edit.snapshot(self.root / "output"), before)

    def test_audit_rejects_changed_provenance_bytes(self):
        self.run_edit("modify-task")
        path = self.root / "output/openflex_episode_provenance/episode_000000.jsonl"
        path.write_text(path.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "provenance SHA256"):
            self.verify_output()

    def test_audit_rejects_missing_original_capture_archive(self):
        fixture(self.root, "captured", recorded=True)
        self.run_edit("delete-episodes", repo_id="captured")
        (self.root / "output/meta/edit_sources/captured/openflex_episode_provenance/episode_000001.jsonl").unlink()
        with self.assertRaisesRegex(ValueError, "provenance 归档缺失"):
            self.verify_output()

    def test_audit_rejects_unreferenced_nested_data(self):
        self.run_edit("modify-task")
        directory = self.root / "output/data/unexpected/nested"
        directory.mkdir(parents=True)
        shutil.copyfile(self.root / "output/data/chunk-000/file-000.parquet", directory / "extra.parquet")
        with self.assertRaisesRegex(ValueError, "未引用的帧文件"):
            self.verify_output()

    def test_audit_rejects_mislabelled_operation(self):
        self.run_edit("delete-episodes")
        path = self.root / "output/meta/openflex_edit.json"
        manifest = json.loads(path.read_text())
        manifest["operation"] = "merge"
        edit.json_write(path, manifest)
        with self.assertRaisesRegex(ValueError, "遗漏源 episode"):
            self.verify_output()

    def test_audit_rejects_video_with_right_length_but_wrong_pixels(self):
        fixture(self.root, "video_source", video=True)
        self.run_edit("delete-episodes", repo_id="video_source")
        import av
        from fractions import Fraction
        path = self.root / "output/videos/observation.images.test/chunk-000/file-000.mp4"
        with av.open(str(path), "w") as container:
            stream = container.add_stream("libx264rgb", rate=10)
            stream.width = stream.height = 32
            stream.pix_fmt = "rgb24"
            stream.options = {"crf": "0"}
            for i in range(3):
                frame = av.VideoFrame.from_ndarray(np.zeros((32, 32, 3), np.uint8), format="rgb24")
                frame.pts, frame.time_base = i, Fraction(1, 10)
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        with self.assertRaisesRegex(ValueError, "RGB 内容不一致"):
            self.verify_output()


if __name__ == "__main__":
    unittest.main()
