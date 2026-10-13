from pathlib import Path

import numpy as np
import pytest

from openflex_tactile_driver.config import load_driver_config
from openflex_tactile_driver.protocol import FrameParser


def _frame(values):
    return b"\xaa\x55" + np.asarray(values, dtype=np.uint8).tobytes()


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


def test_parser_handles_garbage_and_split_marker():
    parser = FrameParser(2, 2)
    assert parser.feed(b"garbage\xaa") == []
    frames = parser.feed(b"\x55\x01\x02\x03\x04")
    assert len(frames) == 1
    np.testing.assert_array_equal(frames[0], [[1, 2], [3, 4]])


def test_parser_returns_all_complete_frames():
    parser = FrameParser(1, 2)
    frames = parser.feed(_frame([1, 2]) + _frame([3, 4]))
    assert [frame.tolist() for frame in frames] == [[[1, 2]], [[3, 4]]]


def test_parser_handles_uint16_samples_and_frame_sequence():
    parser = FrameParser(2, 2, sample_bytes=2, sequence_bytes=2)
    payload = b"\xaa\x55\x07\x00" + np.asarray(
        [[300, 512], [1023, 7]], dtype="<u2"
    ).tobytes()
    frames = parser.feed(payload)
    assert len(frames) == 1
    assert frames[0].dtype == np.uint16
    np.testing.assert_array_equal(frames[0], [[300, 512], [1023, 7]])
