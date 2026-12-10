from pathlib import Path

import pytest

from lerobot_robot_openflex_follower_ros2.tactile import load_tactile_config, tactile_qos_profile


def test_load_tactile_config(tmp_path: Path) -> None:
    path = tmp_path / "tactile.yaml"
    path.write_text(
        """
version: 2
representation: pyflexitac
required: true
max_age_ms: 80
sensors:
  finger:
    enabled: true
    topic: /tactile/finger/frame
    rows: 2
    cols: 3
  disabled:
    enabled: false
""",
        encoding="utf-8",
    )

    config = load_tactile_config(str(path))
    assert config is not None
    assert list(config.sensors) == ["finger"]
    assert config.sensors["finger"].rows == 2
    assert config.max_age_ms == 80


def test_tactile_config_rejects_non_pyflexitac_representation(tmp_path: Path) -> None:
    path = tmp_path / "tactile.yaml"
    path.write_text(
        """
version: 2
representation: normalized
sensors:
  finger: {enabled: true, topic: /tactile/finger/frame, rows: 2, cols: 3}
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="pyflexitac"):
        load_tactile_config(str(path))


def test_tactile_qos_matches_best_effort_driver():
    qos = _tactile_qos_profile()
    assert qos.reliability.name == "BEST_EFFORT"
    assert qos.history.name == "KEEP_LAST"
    assert qos.depth == 10


def test_tactile_qos_matches_best_effort_driver():
    qos = tactile_qos_profile()
    assert qos.reliability.name == "BEST_EFFORT"
    assert qos.history.name == "KEEP_LAST"
    assert qos.depth == 10
