"""LeRobot 0.4 dataset adapter for OpenFlex 柔电触觉 matrices.

LeRobot 0.4 interprets every tuple-valued hardware feature as an image and its
frame builder only handles one-dimensional float features. Keeping this small
adapter local avoids modifying the external LeRobot checkout.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


TACTILE_PREFIX = "observation.tactile."


def add_tactile_dataset_features(
    dataset_features: dict[str, dict[str, Any]],
    tactile_features: dict[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """Return dataset features with validated tactile matrix fields appended."""

    result = dict(dataset_features)
    for key, feature in (tactile_features or {}).items():
        if not key.startswith(TACTILE_PREFIX):
            raise ValueError(f"Invalid tactile dataset key: {key}")
        normalized = dict(feature)
        shape = tuple(normalized.get("shape", ()))
        expected_dtype = "uint8" if key.endswith(".raw") else "float32" if key.endswith(".normalized") else None
        if expected_dtype is None or normalized.get("dtype") != expected_dtype or len(shape) != 2:
            raise ValueError(f"Tactile feature {key} must be a raw uint8 or normalized float32 matrix")
        normalized["shape"] = shape
        normalized.setdefault("names", ["row", "column"])
        if key in result and result[key] != normalized:
            raise ValueError(f"Dataset feature conflict for {key}")
        result[key] = normalized
    return result


def build_tactile_dataset_frame(
    dataset_features: dict[str, dict[str, Any]],
    observation: dict[str, Any],
) -> dict[str, np.ndarray]:
    """Build the matrix fields omitted by LeRobot 0.4 build_dataset_frame()."""

    frame: dict[str, np.ndarray] = {}
    for key, feature in dataset_features.items():
        if not key.startswith(TACTILE_PREFIX):
            continue
        if key not in observation:
            raise ValueError(f"Missing 柔电触觉 observation: {key}")
        value = np.asarray(observation[key], dtype=np.dtype(feature["dtype"]))
        expected_shape = tuple(feature["shape"])
        if value.shape != expected_shape:
            raise ValueError(
                f"柔电触觉 {key} shape mismatch: {value.shape} != {expected_shape}"
            )
        frame[key] = value
    return frame


def tactile_metadata(tactile_features: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    """Return compact metadata suitable for logs and future dataset manifests."""

    return {
        "representation": "pyflexitac",
        "fields": {
            key.removeprefix(TACTILE_PREFIX): {
                "shape": list(feature["shape"]),
                "dtype": feature["dtype"],
            }
            for key, feature in (tactile_features or {}).items()
        },
    }


def save_tactile_metadata(root, features, orientations, *, resume: bool) -> None:
    """Check direction before resume; never replace an old dataset's unknown direction."""
    path = Path(root) / "meta" / "tactile.json"
    metadata = tactile_metadata(features)
    metadata["orientation"] = orientations
    metadata["matrix_axes"] = {"row": "down", "column": "right"}
    if resume:
        if not path.is_file():
            raise ValueError("原数据集缺少触觉方向元数据，不能安全续录")
        previous = json.loads(path.read_text(encoding="utf-8"))
        if previous != metadata:
            raise ValueError("触觉方向、字段或矩阵定义与原数据集不一致，拒绝续录")
    else:
        path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
