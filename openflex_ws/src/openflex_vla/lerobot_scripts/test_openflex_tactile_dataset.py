import numpy as np
import pytest

from openflex_tactile_dataset import (
    add_tactile_dataset_features,
    build_tactile_dataset_frame,
)


def test_add_and_build_tactile_matrix() -> None:
    tactile = {
        "observation.tactile.pad_0": {
            "dtype": "float32",
            "shape": (2, 3),
            "names": ["row", "column"],
        }
    }
    features = add_tactile_dataset_features({}, tactile)
    frame = build_tactile_dataset_frame(
        features,
        {"observation.tactile.pad_0": [[1, 2, 3], [4, 5, 6]]},
    )

    assert frame["observation.tactile.pad_0"].dtype == np.float32
    assert frame["observation.tactile.pad_0"].shape == (2, 3)


def test_build_tactile_matrix_rejects_missing_or_wrong_shape() -> None:
    features = add_tactile_dataset_features(
        {},
        {
            "observation.tactile.pad_0": {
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
            {"observation.tactile.pad_0": np.zeros((3, 2), dtype=np.float32)},
        )
