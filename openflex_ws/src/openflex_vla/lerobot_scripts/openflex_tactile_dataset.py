"""LeRobot 0.4 dataset adapter for OpenFlex 柔电触觉 matrices.

LeRobot 0.4 interprets every tuple-valued hardware feature as an image and its
frame builder only handles one-dimensional float features. Keeping this small
adapter local avoids modifying the external LeRobot checkout.
"""

from __future__ import annotations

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
        if normalized.get("dtype") != "float32" or len(shape) != 2:
            raise ValueError(f"Tactile feature {key} must be a float32 matrix")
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
        value = np.asarray(observation[key], dtype=np.float32)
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
        "representation": "raw_adc",
        "dtype": "float32",
        "sensors": {
            key.removeprefix(TACTILE_PREFIX): {
                "shape": list(feature["shape"]),
            }
            for key, feature in (tactile_features or {}).items()
        },
    }
