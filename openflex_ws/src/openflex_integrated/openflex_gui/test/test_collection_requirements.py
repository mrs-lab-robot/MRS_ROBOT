from pathlib import Path

import pytest

from openflex_gui.collection_requirements import tactile_topics


def test_tactile_topics_returns_all_enabled_streams(tmp_path: Path) -> None:
    path = tmp_path / 'tactile.yaml'
    path.write_text(
        """
version: 1
sensors:
  pad_0: {enabled: true, topic: /tactile/pad_0/frame}
  pad_1: {enabled: true, topic: /tactile/pad_1/frame}
  spare: {enabled: false, topic: /tactile/spare/frame}
""",
        encoding='utf-8',
    )
    assert tactile_topics(path) == {
        '/tactile/pad_0/frame',
        '/tactile/pad_1/frame',
    }


def test_tactile_topics_rejects_empty_selection(tmp_path: Path) -> None:
    path = tmp_path / 'tactile.yaml'
    path.write_text('version: 1\nsensors: {}\n', encoding='utf-8')
    with pytest.raises(ValueError, match='未启用'):
        tactile_topics(path)
