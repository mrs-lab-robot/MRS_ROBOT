"""Regression coverage for a single saved display with shared undo."""

import json

from server import model_alignment
from server.model_alignment import AlignmentSession


def arm_base(x):
    return [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def start_alignment(tmp_path, monkeypatch):
    registration = {
        "videoCalibrationId": "map",
        "leftHeadFromRectifiedEyeGL": arm_base(-0.03),
        "rightHeadFromRectifiedEyeGL": arm_base(0.03),
    }
    monkeypatch.setattr(model_alignment, "calibration_identity", lambda: ("cal", registration))
    nominal = {"left": arm_base(-0.075), "right": arm_base(0.075)}
    begin = {"action": "begin", "nominal": nominal, "registration": registration}
    session = AlignmentSession(tmp_path)
    session.command(begin)
    return session, begin


def test_save_and_undo_share_one_model_across_modes_and_reconnect(tmp_path, monkeypatch):
    edit, begin = start_alignment(tmp_path, monkeypatch)
    edit.command({"action": "step", "mode": "A", "axis": "z", "step": -1})
    first = edit.reply()["matrices"]
    edit.command({"action": "step", "mode": "C", "axis": "rz", "step": 1})
    edit.command({"action": "save"})
    assert not edit.reply()["dirty"]
    assert edit.reply()["applied"]["matrices"]["left"] != first["left"]
    saved = edit.reply()["applied"]
    assert [file.name for file in tmp_path.iterdir()] == ["applied.json"]

    edit.command({"action": "step", "mode": "D", "axis": "rz", "step": 1})
    assert edit.reply()["dirty"]
    edit.command({"action": "end"})
    assert not edit.reply()["active"]
    assert edit.reply()["applied"] == saved

    reopened = AlignmentSession(tmp_path)
    reopened.restore_applied()
    assert reopened.applied == saved
    reopened.command(begin)
    assert reopened.reply()["matrices"] == saved["matrices"]
    reopened.command({"action": "bypass"})
    reopened.command({"action": "undo"})
    assert reopened.reply()["matrices"] == first
    assert reopened.reply()["applied"] == saved
    reopened.command({"action": "save"})
    assert reopened.reply()["applied"]["matrices"] == first


def test_previous_applied_snapshot_is_ignored(tmp_path, monkeypatch):
    edit, begin = start_alignment(tmp_path, monkeypatch)
    edit.command({"action": "step", "mode": "A", "axis": "z", "step": -1})
    edit.command({"action": "save"})
    path = tmp_path / "applied.json"
    old = json.loads(path.read_text())
    old["schema"] = 2
    old["nominal"] = {"left": arm_base(-0.031), "right": arm_base(0.031)}
    path.write_text(json.dumps(old))
    original = path.read_text()

    reopened = AlignmentSession(tmp_path)
    assert reopened.restore_applied() is None
    reopened.command(begin)
    state = reopened.reply()
    assert state["baseSpacingMm"] == 150
    assert abs(state["distanceMm"] - 150) < 1e-6
    assert all(v == {"mm": [0., 0., 0.], "deg": [0., 0., 0.]} for v in state["offsets"].values())
    assert not state["dirty"]
    assert not state["canUndo"]
    assert path.read_text() == original
    reopened.command({"action": "save"})
    assert json.loads(path.read_text())["schema"] == model_alignment.SNAPSHOT_SCHEMA
