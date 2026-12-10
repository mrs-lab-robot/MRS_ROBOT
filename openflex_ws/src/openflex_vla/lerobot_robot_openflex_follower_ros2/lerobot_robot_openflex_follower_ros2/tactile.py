"""Configuration and runtime value types for optional 柔电触觉 collection."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


TACTILE_CONFIG_ENV = "OPENFLEX_TACTILE_CONFIG"


def tactile_qos_profile():
    """Match the tactile driver's best-effort ROS 2 publisher QoS."""
    from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy

    return QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,
        history=HistoryPolicy.KEEP_LAST,
        depth=10,
    )


@dataclass(frozen=True)
class TactileSensorConfig:
    sensor_id: str
    topic: str
    rows: int
    cols: int


@dataclass(frozen=True)
class TactileConfig:
    source_path: str
    representation: str
    required: bool
    max_age_ms: float
    sensors: dict[str, TactileSensorConfig]


@dataclass(frozen=True)
class TactileSnapshot:
    sensor_id: str
    rows: int
    cols: int
    stream_id: str
    flip_ud: bool
    flip_lr: bool
    orientation_confirmed: bool
    orientation_confirming: bool
    orientation_locked: bool
    orientation_owner: str
    raw: tuple[int, ...]
    normalized: tuple[float, ...]
    valid: bool
    status: int
    status_message: str
    sequence: int
    source_stamp_s: float | None
    received_monotonic_s: float


def _mapping(value: Any, description: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{description} must be a mapping")
    return value


def load_tactile_config(config_value: str | None) -> TactileConfig | None:
    """Load the optional VLA-facing tactile schema.

    This file intentionally contains ROS topics and dataset dimensions only.
    Serial ports and calibration settings remain owned by the driver package.
    """

    value = config_value or os.environ.get(TACTILE_CONFIG_ENV)
    if not value:
        return None

    path = Path(value).expanduser().resolve()
    try:
        with path.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Unable to read tactile config: {path}") from exc

    data = _mapping(data, "tactile config")
    if data.get("version") != 2:
        raise ValueError("PyFlexiTac collection requires version: 2")
    representation = str(data.get("representation", "pyflexitac"))
    if representation != "pyflexitac":
        raise ValueError("Tactile representation must be pyflexitac (raw + normalized)")

    try:
        max_age_ms = float(data.get("max_age_ms", 50.0))
    except (TypeError, ValueError) as exc:
        raise ValueError("Tactile max_age_ms must be numeric") from exc
    if max_age_ms <= 0:
        raise ValueError("Tactile max_age_ms must be positive")

    sensor_data = _mapping(data.get("sensors"), "tactile sensors")
    sensors: dict[str, TactileSensorConfig] = {}
    for sensor_id, raw_config in sensor_data.items():
        if not isinstance(sensor_id, str) or not sensor_id or "." in sensor_id or "/" in sensor_id:
            raise ValueError(f"Invalid tactile sensor id: {sensor_id!r}")
        sensor = _mapping(raw_config, f"tactile sensor {sensor_id}")
        if not bool(sensor.get("enabled", False)):
            continue
        topic = sensor.get("topic")
        if not isinstance(topic, str) or not topic.startswith("/"):
            raise ValueError(f"Tactile sensor {sensor_id} requires an absolute ROS topic")
        try:
            rows = int(sensor.get("rows"))
            cols = int(sensor.get("cols"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Tactile sensor {sensor_id} rows/cols must be integers") from exc
        if rows <= 0 or cols <= 0:
            raise ValueError(f"Tactile sensor {sensor_id} rows/cols must be positive")
        sensors[sensor_id] = TactileSensorConfig(sensor_id, topic, rows, cols)

    if not sensors:
        raise ValueError("Tactile config does not enable any sensors")

    return TactileConfig(
        source_path=str(path),
        representation=representation,
        required=bool(data.get("required", True)),
        max_age_ms=max_age_ms,
        sensors=sensors,
    )
