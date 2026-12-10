"""Persist tactile output orientation outside the repository and reorder matrices."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile

import numpy as np
import yaml


def orientation_config_path() -> Path:
    configured = os.environ.get("OPENFLEX_TACTILE_ORIENTATION_CONFIG")
    if configured:
        return Path(configured).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "openflex" / "tactile_orientation.yaml"


def load_orientations(path: Path | None = None) -> dict[str, tuple[bool, bool]]:
    path = path or orientation_config_path()
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("sensors"), dict):
        raise ValueError(f"Invalid tactile orientation configuration: {path}")
    result = {}
    for key, value in data["sensors"].items():
        if not isinstance(value, dict) or any(type(value.get(field)) is not bool for field in ("flip_ud", "flip_lr")):
            raise ValueError(f"Invalid orientation for {key}")
        result[key] = (value["flip_ud"], value["flip_lr"])
    return result


def save_orientations(states: dict[str, tuple[bool, bool]], path: Path | None = None) -> None:
    path = path or orientation_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "sensors": {key: {"flip_ud": ud, "flip_lr": lr} for key, (ud, lr) in states.items()}}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=path.name + ".", delete=False, encoding="utf-8") as stream:
            temporary = Path(stream.name)
            yaml.safe_dump(data, stream, allow_unicode=True, sort_keys=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def output_indices(rows: int, cols: int, flip_ud: bool, flip_lr: bool) -> np.ndarray:
    indices = np.arange(rows * cols).reshape(rows, cols)
    return indices[:: -1 if flip_ud else 1, :: -1 if flip_lr else 1].reshape(-1).copy()


def reorder_pair(raw: np.ndarray, normalized: np.ndarray, indices: np.ndarray):
    # One mapping snapshot for both matrices; advanced indexing makes contiguous copies.
    return raw.reshape(-1)[indices].reshape(raw.shape), normalized.reshape(-1)[indices].reshape(normalized.shape)
