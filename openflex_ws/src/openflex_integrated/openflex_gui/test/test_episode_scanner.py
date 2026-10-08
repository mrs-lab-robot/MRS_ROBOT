"""Test Episode scanner that reads HDF5 metadata without loading full data."""

import json
import tempfile
from pathlib import Path

import h5py
import numpy as np
import pytest


def test_episode_scanner_finds_valid_hdf5_files():
    """Should discover HDF5 files in the given directory."""
    from openflex_gui.episode_scanner import EpisodeScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        # 创建有效的Episode HDF5
        valid = root / "episode_001.h5"
        with h5py.File(valid, "w") as f:
            f.attrs["format"] = "mrs_robot_arena_teleop_v1"
            f.attrs["metadata_json"] = json.dumps({"episode_id": "test-001"})
            f.create_dataset("sim_time_ns", data=np.array([0, 1000], dtype="uint64"))

        # 创建非Episode文件
        (root / "other.h5").write_text("not hdf5")
        (root / "readme.txt").write_text("docs")

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 1
        assert episodes[0].path == valid


def test_episode_scanner_extracts_metadata():
    """Should read metadata from HDF5 attributes."""
    from openflex_gui.episode_scanner import EpisodeScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        episode_path = root / "episode_full.h5"

        metadata = {
            "episode_id": "test-full-001",
            "config_hash": "abc123",
            "contract_hash": "def456",
            "random_seed": 42,
            "input_source": "simulated_vr",
            "task_name": "pick_cube",
        }

        with h5py.File(episode_path, "w") as f:
            f.attrs["format"] = "mrs_robot_arena_teleop_v1"
            f.attrs["metadata_json"] = json.dumps(metadata)
            f.create_dataset("sim_time_ns", data=np.array([0, 1000, 2000], dtype="uint64"))
            f.create_dataset("step_index", data=np.array([0, 1, 2], dtype="int64"))

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 1
        ep = episodes[0]
        assert ep.episode_id == "test-full-001"
        assert ep.config_hash == "abc123"
        assert ep.contract_hash == "def456"
        assert ep.random_seed == 42
        assert ep.input_source == "simulated_vr"
        assert ep.task_name == "pick_cube"
        assert ep.num_steps == 3


def test_episode_scanner_handles_legacy_format():
    """Should handle episodes without schema version (legacy format)."""
    from openflex_gui.episode_scanner import EpisodeScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        legacy = root / "legacy_episode.h5"

        with h5py.File(legacy, "w") as f:
            f.attrs["format"] = "mrs_robot_arena_teleop_v1"
            # 旧格式：没有完整溯源字段
            f.attrs["metadata_json"] = json.dumps({"note": "old format"})
            f.create_dataset("sim_time_ns", data=np.array([0], dtype="uint64"))

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 1
        ep = episodes[0]
        assert ep.episode_id is None
        assert ep.schema_version is None
        assert ep.num_steps == 1


def test_episode_scanner_calculates_duration():
    """Should calculate episode duration from timestamps."""
    from openflex_gui.episode_scanner import EpisodeScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        episode_path = root / "timed_episode.h5"

        # 模拟3秒的Episode（3e9纳秒）
        timestamps = np.array([0, 1_000_000_000, 2_000_000_000, 3_000_000_000], dtype="uint64")

        with h5py.File(episode_path, "w") as f:
            f.attrs["format"] = "mrs_robot_arena_teleop_v1"
            f.attrs["metadata_json"] = json.dumps({"episode_id": "timing-test"})
            f.create_dataset("sim_time_ns", data=timestamps)

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 1
        ep = episodes[0]
        assert ep.num_steps == 4
        assert abs(ep.duration_seconds - 3.0) < 0.001


def test_episode_scanner_skips_invalid_files():
    """Should gracefully skip corrupted or non-episode HDF5 files."""
    from openflex_gui.episode_scanner import EpisodeScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)

        # 有效Episode
        valid = root / "valid.h5"
        with h5py.File(valid, "w") as f:
            f.attrs["format"] = "mrs_robot_arena_teleop_v1"
            f.attrs["metadata_json"] = json.dumps({"episode_id": "valid-001"})
            f.create_dataset("sim_time_ns", data=np.array([0], dtype="uint64"))

        # 缺少format属性
        no_format = root / "no_format.h5"
        with h5py.File(no_format, "w") as f:
            f.create_dataset("data", data=[1, 2, 3])

        # 格式不匹配
        wrong_format = root / "wrong_format.h5"
        with h5py.File(wrong_format, "w") as f:
            f.attrs["format"] = "other_format"
            f.create_dataset("data", data=[1, 2, 3])

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 1
        assert episodes[0].path == valid


def test_episode_scanner_reads_file_size():
    """Should report file size for storage management."""
    from openflex_gui.episode_scanner import EpisodeScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        episode_path = root / "sized_episode.h5"

        with h5py.File(episode_path, "w") as f:
            f.attrs["format"] = "mrs_robot_arena_teleop_v1"
            f.attrs["metadata_json"] = json.dumps({"episode_id": "size-test"})
            f.create_dataset("sim_time_ns", data=np.array([0], dtype="uint64"))

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 1
        ep = episodes[0]
        assert ep.file_size_bytes > 0
        assert ep.file_size_bytes == episode_path.stat().st_size


def test_episode_scanner_sorts_by_creation_time():
    """Should return episodes sorted by creation time (newest first)."""
    from openflex_gui.episode_scanner import EpisodeScanner
    import time

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)

        # 创建3个Episode，有时间间隔
        for i in range(3):
            ep_path = root / f"episode_{i:03d}.h5"
            with h5py.File(ep_path, "w") as f:
                f.attrs["format"] = "mrs_robot_arena_teleop_v1"
                f.attrs["metadata_json"] = json.dumps({"episode_id": f"ep-{i}"})
                f.create_dataset("sim_time_ns", data=np.array([0], dtype="uint64"))
            time.sleep(0.01)  # 确保创建时间不同

        scanner = EpisodeScanner(root)
        episodes = scanner.scan()

        assert len(episodes) == 3
        # 应该按创建时间降序（最新的在前）
        assert episodes[0].episode_id == "ep-2"
        assert episodes[1].episode_id == "ep-1"
        assert episodes[2].episode_id == "ep-0"
