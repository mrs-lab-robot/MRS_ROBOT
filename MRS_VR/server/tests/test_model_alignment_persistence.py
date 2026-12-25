"""Regression coverage for a single saved display with shared undo."""

import json

from server import model_alignment
from server.model_alignment import AlignmentSession


def arm_base(x):
    return [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def start_alignment(tmp_path, monkeypatch):
    registration = {
        "videoCalibrationId": "map",
        "headLink": "head_yaw_link",
        "calibrationIdentity": "cal", "calibrationProfile": "N11",
        "axisTiltDeg": 0, "axisDisplacementMm": 0,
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


def test_transfer_left_rigid_correction_keeps_left_and_endpoint_edits(tmp_path, monkeypatch):
    edit, begin = start_alignment(tmp_path, monkeypatch)
    edit.command({"action": "step", "mode": "C", "axis": "x", "step": 1})
    edit.command({"action": "step", "mode": "C", "axis": "rz", "step": 1})
    edit.command({"action": "step", "mode": "E", "side": "left", "axis": "x", "step": 1})
    before = edit.reply()
    edit.command({"action": "transfer_left"})
    after = edit.reply()
    assert after["matrices"]["left"] == before["matrices"]["left"]
    assert after["endpoints"] == before["endpoints"]
    assert abs(after["distanceMm"] - 150) < 1e-6
    assert after["matrices"]["right"] != before["matrices"]["right"]
    # The resulting baseline is rotated by the left correction.
    left_r, left_p = model_alignment.unpack(after["matrices"]["left"])
    _, right_p = model_alignment.unpack(after["matrices"]["right"])
    expected = model_alignment.rotate(left_r, [.15, 0., 0.])
    assert model_alignment.norm(model_alignment.sub(model_alignment.sub(right_p, left_p), expected)) < 1e-10
    history_count = len(edit.history)
    edit.command({"action": "transfer_left"})
    assert len(edit.history) == history_count
    edit.command({"action": "undo"})
    assert edit.reply()["matrices"] == before["matrices"]
    edit.command({"action": "transfer_left"})
    edit.command({"action": "live_arms", "enabled": True})
    assert edit.reply()["liveArms"]
    edit.command({"action": "save"})
    assert "liveArms" not in json.loads((tmp_path / "applied.json").read_text())
    edit.command({"action": "end"})
    assert not edit.reply()["liveArms"]
    reopened = AlignmentSession(tmp_path)
    reopened.command(begin)
    assert not reopened.reply()["liveArms"]


def test_alignment_arms_translates_only_held_grips():
    from server.protocol import LegacyUdpTranslator
    translator = LegacyUdpTranslator()
    pose = {"position": dict.fromkeys("xyz", 0), "orientation": {"x": 0, "y": 0, "z": 0, "w": 1}}

    def controller(side, grip, trigger, face=0, axes=None):
        buttons = [{"pressed": bool(v), "value": v} for v in [trigger, grip, 0, 0, face, face]]
        return {"role": "controller", "handedness": side, "aimPose": pose,
                "gamepad": {"axes": axes or [0, 0], "buttons": buttons}}

    def frame(left, right):
        return {"type": "xr_state", "data": {"devices": [left, right, {"role": "head", "pose": pose}]}}

    neutral = translator.alignment_controllers(frame(controller("left", 0, 0), controller("right", 0, 0)))
    assert translator.alignment_neutral(neutral)
    active = translator.alignment_controllers(frame(controller("left", 1, .7, 1, [1, 1]), controller("right", 0, 1)))
    assert not translator.alignment_neutral(active)
    datagrams = translator.process_alignment_arms(active, now_ns=1)
    assert len(datagrams) == 1 and datagrams[0].startswith("LEFT ")
    assert "0.7 1 0 0 1" in datagrams[0]
    idle = translator.alignment_controllers(frame(controller("left", 0, 1), controller("right", 0, 1)))
    release = translator.process_alignment_arms(idle, now_ns=2)
    assert any(p.startswith("RELEASE LEFT") for p in release)
    assert not any(p.startswith("RIGHT ") for p in release)
    assert translator.alignment_controllers({"type": "xr_state", "data": {"devices": [controller("left", 1, 1)]}}) is None
