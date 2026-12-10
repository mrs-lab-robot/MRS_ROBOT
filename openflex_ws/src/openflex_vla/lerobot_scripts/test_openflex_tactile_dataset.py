import numpy as np
import pytest

from openflex_tactile_dataset import (
    add_tactile_dataset_features,
    build_tactile_dataset_frame,
)


def test_add_and_build_tactile_matrix() -> None:
    tactile = {
        "observation.tactile.pad_0.normalized": {
            "dtype": "float32",
            "shape": (2, 3),
            "names": ["row", "column"],
        }
    }
    features = add_tactile_dataset_features({}, tactile)
    frame = build_tactile_dataset_frame(
        features,
        {"observation.tactile.pad_0.normalized": [[1, 2, 3], [4, 5, 6]]},
    )

    assert frame["observation.tactile.pad_0.normalized"].dtype == np.float32
    assert frame["observation.tactile.pad_0.normalized"].shape == (2, 3)
    raw_key = "observation.tactile.pad_0.raw"
    raw_features = add_tactile_dataset_features({}, {raw_key: {"dtype": "uint8", "shape": (2, 3)}})
    raw = np.arange(6, dtype=np.uint8).reshape(2, 3)
    saved = build_tactile_dataset_frame(raw_features, {raw_key: raw})
    assert saved[raw_key].dtype == np.uint8
    np.testing.assert_array_equal(saved[raw_key], raw)


def test_build_tactile_matrix_rejects_missing_or_wrong_shape() -> None:
    features = add_tactile_dataset_features(
        {},
        {
            "observation.tactile.pad_0.normalized": {
                "dtype": "float32",
                "shape": (2, 3),
            }
        },
    )
    with pytest.raises(ValueError, match="Missing"):
        build_tactile_dataset_frame(features, {})
    with pytest.raises(ValueError, match="shape mismatch"):
        build_tactile_dataset_frame(
            features,
            {"observation.tactile.pad_0.normalized": np.zeros((3, 2), dtype=np.float32)},
        )
