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
    baud: int = 2_000_000
    init_frames: int = 30
    warmup_frames: int = 100
    calibration_timeout_s: float = 10.0
    baseline_stability_adc: float = 3.0
    threshold: float = 25.0
    noise_scale: float = 30.0
    read_timeout_s: float = 5.0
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
        init_frames = _positive(raw.get("init_frames", 30), f"{sensor_id}.init_frames", int)
        if init_frames < 2:
            raise ValueError(f"{sensor_id}.init_frames must be at least 2")
        sensors.append(
            SensorConfig(
                sensor_id=str(sensor_id),
                port=port,
                topic=str(raw.get("topic", f"/tactile/{sensor_id}/frame")),
                frame_id=str(raw.get("frame_id", f"tactile_{sensor_id}")),
                rows=rows,
                cols=cols,
                baud=_positive(raw.get("baud", 2_000_000), f"{sensor_id}.baud", int),
                init_frames=init_frames,
                warmup_frames=_positive(raw.get("warmup_frames", 100), f"{sensor_id}.warmup_frames", int),
                calibration_timeout_s=_positive(raw.get("calibration_timeout_s", 10.0), f"{sensor_id}.calibration_timeout_s", float),
                baseline_stability_adc=_positive(raw.get("baseline_stability_adc", 3.0), f"{sensor_id}.baseline_stability_adc", float),
                threshold=float(raw.get("threshold", 25.0)),
                noise_scale=_positive(raw.get("noise_scale", 30.0), f"{sensor_id}.noise_scale", float),
                read_timeout_s=_positive(
                    raw.get("read_timeout_s", 5.0), f"{sensor_id}.read_timeout_s", float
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
