"""Translate browser XR state into the existing OpenFlex UDP datagrams."""

from dataclasses import dataclass, field
import math
import time


def _number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _bounded(value, minimum, maximum):
    return min(max(_number(value), minimum), maximum)


def _fmt(value):
    return f"{value:g}"


def _pose_fields(pose):
    if not isinstance(pose, dict):
        return None
    try:
        position = pose["position"]
        orientation = pose["orientation"]
        values = tuple(
            float(group[axis])
            for group, axes in ((position, "xyz"), (orientation, "xyzw"))
            for axis in axes
        )
    except (TypeError, ValueError, KeyError):
        return None
    return values if all(math.isfinite(value) for value in values) else None


@dataclass
class _HandState:
    grip_active: bool = False
    trigger_active: bool = False
    joystick_active: bool = False
    buttons: dict = field(default_factory=lambda: {"A": False, "X": False, "Y": False})
    last_xy_ns: dict = field(default_factory=lambda: {"X": 0, "Y": 0})


class LegacyUdpTranslator:
    """Per-controller, per-WebSocket state; no ROS or IK dependency."""

    def __init__(self):
        self.pose_mode = "gripper"
        self.config_accepted = True
        self.head_control = False
        self.b_physical = False
        self.hands = {"LEFT": _HandState(), "RIGHT": _HandState()}

    def process(self, message, *, now_ns=None):
        now_ns = time.monotonic_ns() if now_ns is None else now_ns
        if not isinstance(message, dict):
            return []
        kind = message.get("type")
        if kind == "openflex_release":
            return self.release(now_ns=now_ns)
        data = message.get("data")
        if not isinstance(data, dict):
            return self.release(now_ns=now_ns) if kind == "xr_state" else []
        if kind == "vr_config":
            return self._config(data, now_ns)
        if kind != "xr_state":
            return []
        if not isinstance(data.get("devices"), list):
            return self.release(now_ns=now_ns)

        datagrams = []
        valid_hands = set()
        for device in data["devices"]:
            if not isinstance(device, dict):
                continue
            if device.get("role") == "head":
                pose = _pose_fields(device.get("pose"))
                if pose:
                    datagrams.append(self._pose_packet("HEAD", pose, now_ns))
            elif device.get("role") == "controller":
                hand = {"left": "LEFT", "right": "RIGHT"}.get(device.get("handedness"))
                if hand:
                    result = self._controller(hand, device, now_ns)
                    if result is not None:
                        valid_hands.add(hand)
                        datagrams.extend(result)
        for hand in self.hands:
            if hand not in valid_hands:
                datagrams.extend(self._neutral_hand(hand, now_ns))
        return datagrams

    @staticmethod
    def _pose_packet(label, pose, now_ns):
        return f"{label} {' '.join(_fmt(value) for value in pose)} {now_ns}"

    def _controller(self, hand, device, now_ns):
        pose_key = "aimPose" if self.pose_mode == "gripper" else "gripPose"
        pose = _pose_fields(device.get(pose_key))
        if pose is None:
            return None

        gamepad = device.get("gamepad") or {}
        if not isinstance(gamepad, dict):
            return None
        buttons = gamepad.get("buttons") or []
        axes = gamepad.get("axes") or []
        if not isinstance(buttons, list) or not isinstance(axes, list):
            return None

        def button(index):
            state = buttons[index] if index < len(buttons) else {}
            if not isinstance(state, dict):
                return 0.0, False
            value = _bounded(state.get("value", 0), 0, 1)
            return value, bool(state.get("pressed"))

        trigger, _ = button(0)
        grip, _ = button(1)
        _, primary = button(4)
        _, secondary = button(5)
        joy_x = _bounded(axes[-2], -1, 1) if len(axes) >= 2 else 0.0
        joy_y = _bounded(axes[-1], -1, 1) if len(axes) >= 2 else 0.0
        if hand == "LEFT" and joy_y:
            joy_y = -joy_y
        state = self.hands[hand]
        datagrams = []

        grip_active = grip > 0.5
        if state.grip_active and not grip_active:
            datagrams.append(f"RELEASE {hand} {_fmt(trigger)} 0 1 {now_ns}")
        state.grip_active = grip_active

        if hand == "RIGHT":
            if primary != state.buttons["A"]:
                datagrams.append(f"BTN RIGHT A {int(primary)} {now_ns}")
            state.buttons["A"] = primary
            if secondary and not self.b_physical:
                self.head_control = not self.head_control
                datagrams.append(f"BTN RIGHT B {int(self.head_control)} {now_ns}")
            self.b_physical = secondary
        else:
            for name, pressed in (("X", primary), ("Y", secondary)):
                changed = pressed != state.buttons[name]
                heartbeat = pressed and now_ns - state.last_xy_ns[name] >= 200_000_000
                if changed or heartbeat:
                    datagrams.append(f"BTN LEFT {name} {int(pressed)} {now_ns}")
                    state.last_xy_ns[name] = now_ns
                state.buttons[name] = pressed

        trigger_active = trigger > 0.01
        if not grip_active and (trigger_active or state.trigger_active):
            datagrams.append(f"TRIG {hand} {_fmt(trigger if trigger_active else 0)} {now_ns}")
        state.trigger_active = trigger_active

        joystick_active = abs(joy_x) > 0.05 or abs(joy_y) > 0.05
        if joystick_active or state.joystick_active:
            datagrams.append(f"JOY {hand} {_fmt(joy_x if joystick_active else 0)} "
                             f"{_fmt(joy_y if joystick_active else 0)} {now_ns}")
        state.joystick_active = joystick_active

        values = (*pose, trigger, grip, joy_x, joy_y, 1)
        datagrams.append(f"{hand} {' '.join(_fmt(value) for value in values)} {now_ns}")
        return datagrams

    def _config(self, data, now_ns):
        datagrams = []
        mode = data.get("pose_mode")
        self.config_accepted = True
        if mode is not None:
            self.config_accepted = mode in ("gripper", "hand") and not any(
                hand.grip_active for hand in self.hands.values()
            )
            if self.config_accepted:
                self.pose_mode = mode
                datagrams.append(f"CFG POSE_MODE {int(mode == 'hand')} {now_ns}")
        for key, token in (("linear_speed", "LIN"), ("angular_speed", "ANG")):
            if key in data:
                datagrams.append(f"CFG {token} {_fmt(_bounded(data[key], 0, 2))} {now_ns}")
        return datagrams

    def _neutral_hand(self, hand, now_ns):
        state = self.hands[hand]
        if not (state.grip_active or state.trigger_active or state.joystick_active
                or any(state.buttons.values())
                or (hand == "RIGHT" and (self.head_control or self.b_physical))):
            return []
        datagrams = [f"RELEASE {hand} 0 0 1 {now_ns}",
                     f"TRIG {hand} 0 {now_ns}", f"JOY {hand} 0 0 {now_ns}"]
        for name in (("X", "Y") if hand == "LEFT" else ("A",)):
            if state.buttons[name]:
                datagrams.append(f"BTN {hand} {name} 0 {now_ns}")
        if hand == "RIGHT" and self.head_control:
            datagrams.append(f"BTN RIGHT B 0 {now_ns}")
        if hand == "RIGHT":
            self.head_control = False
            self.b_physical = False
        self.hands[hand] = _HandState()
        return datagrams

    def release(self, *, now_ns=None):
        now_ns = time.monotonic_ns() if now_ns is None else now_ns
        datagrams = []
        for hand in self.hands:
            datagrams.extend(self._neutral_hand(hand, now_ns))
        return datagrams
