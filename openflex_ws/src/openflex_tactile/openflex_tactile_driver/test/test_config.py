from pathlib import Path

import pytest

from openflex_tactile_driver.config import load_driver_config


def test_load_driver_config_skips_disabled_sensors(tmp_path: Path):
    config = tmp_path / "driver.yaml"
    config.write_text(
        """
publish_rate_hz: 20
sensors:
  left:
    enabled: true
    port: /dev/left
    rows: 12
    cols: 32
  right:
    enabled: false
    port: /dev/right
""",
        encoding="utf-8",
    )
    loaded = load_driver_config(config)
    assert loaded.publish_rate_hz == 20
    assert [sensor.sensor_id for sensor in loaded.sensors] == ["left"]
    assert loaded.sensors[0].taxel_count == 384


def test_load_driver_config_rejects_missing_sensor_map(tmp_path: Path):
    config = tmp_path / "driver.yaml"
    config.write_text("publish_rate_hz: 30\n", encoding="utf-8")
    with pytest.raises(ValueError, match="sensors"):
        load_driver_config(config)
