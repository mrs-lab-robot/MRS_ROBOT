"""Scan directories for Episode HDF5 files and extract metadata without loading full data."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

import h5py


@dataclass
class EpisodeInfo:
    """Lightweight Episode metadata extracted from HDF5 attributes."""

    path: Path
    episode_id: str | None
    config_hash: str | None
    contract_hash: str | None
    random_seed: int | None
    input_source: str | None
    task_name: str | None
    schema_version: str | None
    num_steps: int
    duration_seconds: float
    file_size_bytes: int
    created_timestamp: float

    @property
    def has_complete_provenance(self) -> bool:
        """Check if episode has full provenance for training."""
        return all(
            field is not None
            for field in [
                self.episode_id,
                self.config_hash,
                self.contract_hash,
                self.random_seed,
                self.input_source,
            ]
        )


class EpisodeScanner:
    """Discover and read Episode HDF5 metadata without loading full datasets."""

    def __init__(self, root_dir: str | Path):
        self.root = Path(root_dir)
        if not self.root.is_dir():
            raise ValueError(f"Episode directory does not exist: {self.root}")

    def scan(self) -> list[EpisodeInfo]:
        """Scan directory for valid Episode HDF5 files, sorted by creation time (newest first)."""
        episodes = []

        for hdf5_path in self.root.glob("*.h5"):
            try:
                info = self._read_episode_info(hdf5_path)
                if info is not None:
                    episodes.append(info)
            except Exception:
                # Skip corrupted or incompatible files
                continue

        # Sort by creation time, newest first
        episodes.sort(key=lambda ep: ep.created_timestamp, reverse=True)
        return episodes

    def _read_episode_info(self, path: Path) -> EpisodeInfo | None:
        """Read metadata from a single HDF5 file."""
        with h5py.File(path, "r") as f:
            # Check format attribute
            format_str = f.attrs.get("format")
            if format_str is None or format_str != "mrs_robot_arena_teleop_v1":
                return None

            # Parse metadata JSON
            metadata_json = f.attrs.get("metadata_json", "{}")
            metadata: dict[str, Any] = json.loads(metadata_json)

            # Read timestamps for duration calculation
            sim_time_ns = f["sim_time_ns"][:]
            num_steps = len(sim_time_ns)
            if num_steps > 0:
                duration_ns = float(sim_time_ns[-1] - sim_time_ns[0])
                duration_seconds = duration_ns / 1e9
            else:
                duration_seconds = 0.0

        # Read file metadata
        stat = path.stat()

        return EpisodeInfo(
            path=path,
            episode_id=metadata.get("episode_id"),
            config_hash=metadata.get("config_hash"),
            contract_hash=metadata.get("contract_hash"),
            random_seed=metadata.get("random_seed"),
            input_source=metadata.get("input_source"),
            task_name=metadata.get("task_name"),
            schema_version=metadata.get("episode_schema_version"),
            num_steps=num_steps,
            duration_seconds=duration_seconds,
            file_size_bytes=stat.st_size,
            created_timestamp=stat.st_ctime,
        )
