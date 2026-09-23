from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class SensorConfig:
    sensor_id: str
    port: str
    topic: str
    frame_id: str
    rows: int = 12
    cols: int = 32
    baud: int = 1_000_000
    sample_bytes: int = 1
    sequence_bytes: int = 0
    init_frames: int = 30
    threshold: float = 25.0
    max_signal: float = 100.0
    read_timeout_s: float = 1.0
    reconnect_interval_s: float = 2.0

    @property
    def taxel_count(self) -> int:
        return self.rows * self.cols


@dataclass(frozen=True)
class DriverConfig:
    sensors: tuple[SensorConfig, ...]
    publish_rate_hz: float = 30.0
    diagnostics_rate_hz: float = 1.0


def _positive(value: Any, name: str, cast):
    parsed = cast(value)
    if parsed <= 0:
        raise ValueError(f"{name} must be positive, got {value!r}")
    return parsed


def load_driver_config(path: str | Path) -> DriverConfig:
    config_path = Path(path).expanduser().resolve()
    with config_path.open("r", encoding="utf-8") as stream:
        data = yaml.safe_load(stream) or {}
    sensor_data = data.get("sensors")
    if not isinstance(sensor_data, dict):
        raise ValueError("driver config must contain a 'sensors' mapping")

    sensors: list[SensorConfig] = []
    for sensor_id, raw in sensor_data.items():
        if not isinstance(raw, dict):
            raise ValueError(f"sensor {sensor_id!r} must be a mapping")
        if not bool(raw.get("enabled", True)):
            continue
        rows = _positive(raw.get("rows", 12), f"{sensor_id}.rows", int)
        cols = _positive(raw.get("cols", 32), f"{sensor_id}.cols", int)
        port = str(raw.get("port", "")).strip()
        if not port:
            raise ValueError(f"sensor {sensor_id!r} has no serial port")
        sensors.append(
            SensorConfig(
                sensor_id=str(sensor_id),
                port=port,
                topic=str(raw.get("topic", f"/tactile/{sensor_id}/frame")),
                frame_id=str(raw.get("frame_id", f"tactile_{sensor_id}")),
                rows=rows,
                cols=cols,
                baud=_positive(raw.get("baud", 1_000_000), f"{sensor_id}.baud", int),
                sample_bytes=_positive(
                    raw.get("sample_bytes", 1), f"{sensor_id}.sample_bytes", int
                ),
                sequence_bytes=(
                    _positive(raw.get("sequence_bytes", 0), f"{sensor_id}.sequence_bytes", int)
                    if int(raw.get("sequence_bytes", 0))
                    else 0
                ),
                init_frames=_positive(raw.get("init_frames", 30), f"{sensor_id}.init_frames", int),
                threshold=float(raw.get("threshold", 25.0)),
                max_signal=_positive(raw.get("max_signal", 100.0), f"{sensor_id}.max_signal", float),
                read_timeout_s=_positive(
                    raw.get("read_timeout_s", 1.0), f"{sensor_id}.read_timeout_s", float
                ),
                reconnect_interval_s=_positive(
                    raw.get("reconnect_interval_s", 2.0),
                    f"{sensor_id}.reconnect_interval_s",
                    float,
                ),
            )
        )
    return DriverConfig(
        sensors=tuple(sensors),
        publish_rate_hz=_positive(data.get("publish_rate_hz", 30.0), "publish_rate_hz", float),
        diagnostics_rate_hz=_positive(
            data.get("diagnostics_rate_hz", 1.0), "diagnostics_rate_hz", float
        ),
    )
