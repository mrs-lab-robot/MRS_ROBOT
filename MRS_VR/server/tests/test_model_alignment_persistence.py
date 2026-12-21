"""Regression coverage for loading, replacing and clearing the default display."""

import json

from server import model_alignment
from server.model_alignment import AlignmentSession


def arm_base(x):
    return [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def test_last_save_persists_after_exit_and_reconnect(tmp_path, monkeypatch):
    registration = {
        "videoCalibrationId": "map",
        "leftHeadFromRectifiedEyeGL": arm_base(-0.03),
        "rightHeadFromRectifiedEyeGL": arm_base(0.03),
    }
    monkeypatch.setattr(model_alignment, "calibration_identity", lambda: ("cal", registration))
    nominal = {"left": arm_base(-0.031), "right": arm_base(0.031)}
    begin = {"action": "begin", "nominal": nominal, "registration": registration}

    edit = AlignmentSession(tmp_path)
    edit.command(begin)
    edit.command({"action": "step", "mode": "A", "axis": "z", "step": -1})
    edit.command({"action": "save", "slot": "N19"})
    edit.command({"action": "step", "mode": "A", "axis": "z", "step": -1})
    edit.command({"action": "save", "slot": "N19"})
    edit.command({"action": "step", "mode": "A", "axis": "z", "step": -1})
    edit.command({"action": "end"})
    reply = edit.reply()
    assert not reply["active"]
    assert reply["applied"]["matrices"]["left"][11] == -0.002

    new_session = AlignmentSession(tmp_path)
    new_session.restore_applied()
    assert new_session.applied == reply["applied"]
    assert not new_session.active
    new_session.command(begin)
    assert new_session.reply()["matrices"] == reply["applied"]["matrices"]
    new_session.command({"action": "clear_default"})
    new_session.command({"action": "end"})
    assert new_session.reply()["applied"] is None
    new_session.command(begin)
    assert new_session.reply()["matrices"] == nominal
    # Previous versions created slot files without a slot field.
    slot_path = tmp_path / "N19.json"
    legacy = json.loads(slot_path.read_text())
    del legacy["slot"]
    slot_path.write_text(json.dumps(legacy))
    new_session.command({"action": "load", "slot": "N19"})
    assert new_session.reply()["matrices"] == reply["applied"]["matrices"]
    assert new_session.reply()["applied"] is None
