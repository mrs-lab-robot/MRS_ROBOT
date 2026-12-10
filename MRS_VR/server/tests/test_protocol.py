import math

from server.protocol import LegacyUdpTranslator


def pose(x=0.1):
    return {
        "position": {"x": x, "y": 0.2, "z": -0.3},
        "orientation": {"x": 0, "y": 0, "z": 0, "w": 1},
    }


def controller(hand="left", *, buttons=None, axes=None, aim=None, grip=None):
    values = buttons if buttons is not None else [0] * 6
    return {
        "role": "controller",
        "handedness": hand,
        "aimPose": aim if aim is not None else pose(0.1),
        "gripPose": grip if grip is not None else pose(0.9),
        "gamepad": {
            "buttons": [{"pressed": bool(v), "value": v} for v in values],
            "axes": axes if axes is not None else [0, 0, 0, 0],
        },
    }


def frame(*devices):
    return {"type": "xr_state", "data": {"devices": list(devices)}}


def test_default_mode_transports_aim_pose_without_ros_axis_conversion():
    bridge = LegacyUdpTranslator()
    messages = bridge.process(frame(controller(axes=[0, 0, 0.2, -0.4])), now_ns=123)
    assert "LEFT 0.1 0.2 -0.3 0 0 0 1 0 0 0.2 0.4 1 123" in messages
    assert "JOY LEFT 0.2 0.4 123" in messages


def test_mode_switch_requires_released_grips_and_uses_grip_pose():
    bridge = LegacyUdpTranslator()
    bridge.process(frame(controller(buttons=[0, 1, 0, 0, 0, 0])), now_ns=100)
    assert bridge.process({"type": "vr_config", "data": {"pose_mode": "hand"}}, now_ns=110) == []
    bridge.process(frame(controller()), now_ns=120)
    assert bridge.process({"type": "vr_config", "data": {"pose_mode": "hand"}}, now_ns=130) == [
        "CFG POSE_MODE 1 130"
    ]
    messages = bridge.process(frame(controller()), now_ns=140)
    assert "LEFT 0.9 0.2 -0.3 0 0 0 1 0 0 0 0 1 140" in messages


def test_a_physical_edges_and_b_latched_head_control_on_press_only():
    bridge = LegacyUdpTranslator()
    both = controller("right", buttons=[0, 0, 0, 0, 1, 1])
    messages = bridge.process(frame(both), now_ns=100)
    assert "BTN RIGHT A 1 100" in messages
    assert "BTN RIGHT B 1 100" in messages
    messages = bridge.process(frame(both), now_ns=110)
    assert all(not value.startswith("BTN RIGHT") for value in messages)
    messages = bridge.process(frame(controller("right")), now_ns=120)
    assert "BTN RIGHT A 0 120" in messages
    assert all(not value.startswith("BTN RIGHT B") for value in messages)
    messages = bridge.process(frame(both), now_ns=130)
    assert "BTN RIGHT B 0 130" in messages


def test_xy_have_hold_heartbeat_every_200_ms_and_release():
    bridge = LegacyUdpTranslator()
    held = controller(buttons=[0, 0, 0, 0, 1, 1])
    assert "BTN LEFT X 1 1000000000" in bridge.process(frame(held), now_ns=1_000_000_000)
    assert not any(s.startswith("BTN LEFT X") for s in bridge.process(frame(held), now_ns=1_190_000_000))
    assert "BTN LEFT X 1 1200000000" in bridge.process(frame(held), now_ns=1_200_000_000)
    messages = bridge.process(frame(controller()), now_ns=1_220_000_000)
    assert "BTN LEFT X 0 1220000000" in messages
    assert "BTN LEFT Y 0 1220000000" in messages


def test_trigger_and_joystick_work_without_squeeze_and_return_to_zero():
    bridge = LegacyUdpTranslator()
    active = controller(buttons=[0.7, 0, 0, 0, 0, 0], axes=[0.25, 0, 0.5, -0.8])
    messages = bridge.process(frame(active), now_ns=100)
    assert "TRIG LEFT 0.7 100" in messages
    assert "JOY LEFT 0.5 0.8 100" in messages
    messages = bridge.process(frame(controller()), now_ns=200)
    assert "TRIG LEFT 0 200" in messages
    assert "JOY LEFT 0 0 200" in messages


def test_head_stream_and_grip_release_are_independent():
    bridge = LegacyUdpTranslator()
    pressed = controller(buttons=[0, 0.8, 0, 0, 0, 0])
    head = {"role": "head", "pose": pose(1.2)}
    assert "HEAD 1.2 0.2 -0.3 0 0 0 1 100" in bridge.process(frame(head, pressed), now_ns=100)
    messages = bridge.process(frame(head, controller()), now_ns=200)
    assert "RELEASE LEFT 0 0 1 200" in messages
    assert "LEFT 0.1 0.2 -0.3 0 0 0 1 0 0 0 0 1 200" in messages


def test_disconnect_neutralizes_all_controller_inputs_and_head_latch():
    bridge = LegacyUdpTranslator()
    bridge.process(frame(controller(buttons=[0.7, 1, 0, 0, 1, 1]), controller("right", buttons=[0, 1, 0, 0, 1, 1], axes=[0, 0, 0.8, 0])), now_ns=100)
    messages = bridge.release(now_ns=200)
    assert "RELEASE LEFT 0 0 1 200" in messages
    assert "RELEASE RIGHT 0 0 1 200" in messages
    assert "JOY RIGHT 0 0 200" in messages
    assert "BTN LEFT X 0 200" in messages
    assert "BTN RIGHT A 0 200" in messages
    assert "BTN RIGHT B 0 200" in messages
    assert bridge.release(now_ns=300) == []


def test_config_speed_is_limited_and_bad_pose_not_forwarded():
    bridge = LegacyUdpTranslator()
    messages = bridge.process({"type": "vr_config", "data": {"linear_speed": 3.5, "angular_speed": -1}}, now_ns=100)
    assert messages == ["CFG LIN 2 100", "CFG ANG 0 100"]
    malformed = controller(aim={"position": {"x": math.nan, "y": 0, "z": 0}, "orientation": {"x": 0, "y": 0, "z": 0, "w": 1}})
    assert bridge.process(frame(malformed), now_ns=200) == []


def test_head_only_frame_neutralizes_missing_active_controllers():
    bridge = LegacyUdpTranslator()
    bridge.process(frame(controller(buttons=[0, 1, 0, 0, 1, 0]),
                         controller("right", buttons=[0, 1, 0, 0, 0, 1],
                                    axes=[0, 0, 0.5, 0])), now_ns=100)
    messages = bridge.process(frame({"role": "head", "pose": pose(1)}), now_ns=200)
    assert "HEAD 1 0.2 -0.3 0 0 0 1 200" in messages
    assert "RELEASE LEFT 0 0 1 200" in messages
    assert "RELEASE RIGHT 0 0 1 200" in messages
    assert "JOY RIGHT 0 0 200" in messages
    assert "BTN LEFT X 0 200" in messages
    assert "BTN RIGHT B 0 200" in messages


def test_malformed_controller_frame_neutralizes_that_hand_only():
    bridge = LegacyUdpTranslator()
    bridge.process(frame(controller(buttons=[0, 1, 0, 0, 0, 0]),
                         controller("right", buttons=[0, 1, 0, 0, 0, 0])), now_ns=100)
    malformed = controller(aim={"position": {"x": math.nan, "y": 0, "z": 0},
                                "orientation": {"x": 0, "y": 0, "z": 0, "w": 1}})
    messages = bridge.process(frame(malformed, controller("right")), now_ns=200)
    assert "RELEASE LEFT 0 0 1 200" in messages
    assert "RELEASE RIGHT 0 0 1 200" in messages
    assert "RIGHT 0.1 0.2 -0.3 0 0 0 1 0 0 0 0 1 200" in messages


def test_invalid_device_list_neutralizes_existing_grip():
    bridge = LegacyUdpTranslator()
    bridge.process(frame(controller(buttons=[0, 1, 0, 0, 0, 0])), now_ns=100)
    assert "RELEASE LEFT 0 0 1 200" in bridge.process(
        {"type": "xr_state", "data": {"devices": None}}, now_ns=200)


def test_missing_right_hand_resets_physical_b_edge_even_when_head_mode_was_off():
    bridge = LegacyUdpTranslator()
    pressed = controller("right", buttons=[0, 0, 0, 0, 0, 1])
    bridge.process(frame(pressed), now_ns=100)
    bridge.process(frame(controller("right")), now_ns=110)
    assert "BTN RIGHT B 0 120" in bridge.process(frame(pressed), now_ns=120)
    bridge.process(frame({"role": "head", "pose": pose()}), now_ns=130)
    assert "BTN RIGHT B 1 140" in bridge.process(frame(pressed), now_ns=140)
