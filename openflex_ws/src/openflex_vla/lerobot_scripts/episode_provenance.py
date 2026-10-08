"""Episode sidecars that preserve command provenance beside LeRobot data.

LeRobot remains the model-training dataset. This JSONL sidecar records which
input produced each aligned frame and what the robot adapter reported after
processing the requested command. It deliberately does not claim that a ROS
message was physically executed or that an episode is Mimic-ready.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import time
from typing import Any
import uuid


class EpisodeProvenanceWriter:
    """Write one temporary sidecar at a time, then publish it without overwrite."""

    def __init__(self, root: str | Path, *, dataset_repo_id: str):
        repo_id = str(dataset_repo_id).strip()
        if not repo_id:
            raise ValueError("dataset_repo_id cannot be empty")
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.dataset_repo_id = repo_id
        self._active: dict[str, Any] | None = None

    @property
    def has_active_episode(self) -> bool:
        return self._active is not None

    def begin_episode(
        self,
        *,
        dataset_episode_index: int,
        task_id: str,
        input_source: str,
        config_sha256: str,
    ) -> str:
        if self._active is not None:
            raise RuntimeError("an episode provenance record is already active")
        if isinstance(dataset_episode_index, bool) or dataset_episode_index < 0:
            raise ValueError("dataset_episode_index must be a non-negative integer")
        task_id = str(task_id or "").strip()
        input_source = str(input_source or "").strip()
        config_sha256 = str(config_sha256 or "").strip()
        if not task_id or not input_source or not config_sha256:
            raise ValueError("task_id, input_source, and config_sha256 are required")

        destination = self.root / f"episode_{dataset_episode_index:06d}.jsonl"
        partial = self.root / f"episode_{dataset_episode_index:06d}.partial.jsonl"
        quarantined = self.root / f"episode_{dataset_episode_index:06d}.quarantined.jsonl"
        discarded = self.root / f"episode_{dataset_episode_index:06d}.discarded.jsonl"
        if any(path.exists() for path in (destination, partial, quarantined, discarded)):
            raise FileExistsError(
                f"provenance already exists for LeRobot episode {dataset_episode_index}"
            )

        episode_id = str(uuid.uuid4())
        stream = partial.open("x", encoding="utf-8")
        self._active = {
            "dataset_episode_index": int(dataset_episode_index),
            "episode_id": episode_id,
            "partial_path": partial,
            "stream": stream,
            "step_count": 0,
            "last_timestamp_s": None,
        }
        self._write({
            "record_type": "episode",
            "schema_version": 1,
            "episode_id": episode_id,
            "dataset_repo_id": self.dataset_repo_id,
            "dataset_episode_index": int(dataset_episode_index),
            "task_id": task_id,
            "input_source": input_source,
            "config_sha256": config_sha256,
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        return episode_id

    def append_step(
        self,
        *,
        observation_timestamp_s: float,
        input_action: Mapping[str, Any],
        robot_command: Mapping[str, Any] | None,
        robot_reported_action: Mapping[str, Any] | None,
        command_dispatch_enabled: bool | None,
    ) -> None:
        active = self._require_active()
        try:
            timestamp = float(observation_timestamp_s)
        except (TypeError, ValueError) as error:
            raise ValueError("observation_timestamp_s must be finite") from error
        if not math.isfinite(timestamp):
            raise ValueError("observation_timestamp_s must be finite")
        previous = active["last_timestamp_s"]
        if previous is not None and timestamp < previous:
            raise ValueError("observation timestamps must be monotonic")
        if not isinstance(input_action, Mapping) or not input_action:
            raise ValueError("input_action must be a non-empty mapping")
        if robot_command is not None and not isinstance(robot_command, Mapping):
            raise ValueError("robot_command must be a mapping or None")
        if robot_reported_action is not None and not isinstance(robot_reported_action, Mapping):
            raise ValueError("robot_reported_action must be a mapping or None")
        if command_dispatch_enabled is not None and not isinstance(command_dispatch_enabled, bool):
            raise ValueError("command_dispatch_enabled must be bool or None")

        step_index = active["step_count"]
        self._write({
            "record_type": "step",
            "step_index": step_index,
            "observation_timestamp_s": timestamp,
            "wall_timestamp_ns": time.time_ns(),
            "input_action": _json_safe(input_action),
            "robot_command": _json_safe(robot_command),
            "robot_reported_action": _json_safe(robot_reported_action),
            "command_dispatch_enabled": command_dispatch_enabled,
        })
        active["step_count"] = step_index + 1
        active["last_timestamp_s"] = timestamp

    def finish_episode(self, *, expected_dataset_frames: int) -> dict[str, Any]:
        active = self._require_active()
        if isinstance(expected_dataset_frames, bool) or expected_dataset_frames < 0:
            raise ValueError("expected_dataset_frames must be a non-negative integer")
        count = active["step_count"]
        aligned = count > 0 and count == int(expected_dataset_frames)
        summary = {
            "record_type": "summary",
            "episode_id": active["episode_id"],
            "dataset_episode_index": active["dataset_episode_index"],
            "sidecar_step_count": count,
            "dataset_frame_count": int(expected_dataset_frames),
            "quality_status": "structure_valid_pending_review" if aligned else "quarantined",
            "quarantine_reason": None if aligned else "dataset_frame_count_mismatch",
            "training_eligible": False,
            "mimic_eligible": False,
            "review_required": True,
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self._write(summary)
        active["stream"].flush()
        os.fsync(active["stream"].fileno())
        active["stream"].close()

        index = active["dataset_episode_index"]
        suffix = "jsonl" if aligned else "quarantined.jsonl"
        destination = self.root / f"episode_{index:06d}.{suffix}"
        self._publish_without_overwrite(active["partial_path"], destination)
        self._active = None
        return summary

    def discard_episode(self, *, reason: str) -> Path:
        active = self._require_active()
        self._write({
            "record_type": "summary",
            "episode_id": active["episode_id"],
            "dataset_episode_index": active["dataset_episode_index"],
            "sidecar_step_count": active["step_count"],
            "quality_status": "discarded",
            "training_eligible": False,
            "mimic_eligible": False,
            "reason": str(reason).strip() or "unspecified",
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        active["stream"].flush()
        os.fsync(active["stream"].fileno())
        active["stream"].close()
        index = active["dataset_episode_index"]
        destination = self.root / f"episode_{index:06d}.discarded.jsonl"
        self._publish_without_overwrite(active["partial_path"], destination)
        self._active = None
        return destination

    def mark_incomplete(self, *, reason: str) -> Path | None:
        """Close and retain a partial sidecar after an unexpected interruption."""
        if self._active is None:
            return None
        active = self._active
        self._write({
            "record_type": "summary",
            "episode_id": active["episode_id"],
            "dataset_episode_index": active["dataset_episode_index"],
            "sidecar_step_count": active["step_count"],
            "quality_status": "incomplete",
            "training_eligible": False,
            "mimic_eligible": False,
            "reason": str(reason).strip() or "unexpected_interruption",
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        active["stream"].flush()
        os.fsync(active["stream"].fileno())
        active["stream"].close()
        self._active = None
        return active["partial_path"]

    def _write(self, value: Mapping[str, Any]) -> None:
        active = self._require_active()
        active["stream"].write(json.dumps(_json_safe(value), sort_keys=True, allow_nan=False) + "\n")

    def _require_active(self) -> dict[str, Any]:
        if self._active is None:
            raise RuntimeError("begin_episode() must be called before writing provenance")
        return self._active

    @staticmethod
    def _publish_without_overwrite(source: Path, destination: Path) -> None:
        # A hard link provides atomic publication while refusing to replace an
        # existing episode. Both paths live in this same sidecar directory.
        os.link(source, destination)
        source.unlink()


def _json_safe(value: Any) -> Any:
    """Convert common scalar/tensor containers to finite JSON values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("provenance values must be finite")
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe(item) for item in value]
    detach = getattr(value, "detach", None)
    if callable(detach):
        return _json_safe(detach().cpu().tolist())
    item = getattr(value, "item", None)
    if callable(item):
        return _json_safe(item())
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return _json_safe(tolist())
    raise TypeError(f"unsupported provenance value: {type(value).__name__}")
