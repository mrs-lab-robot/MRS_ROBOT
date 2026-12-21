"""Server-owned, display-only bilateral registration editor (SI, head_base_link).
No ROS publisher or IK dependency. Matrices are row-major rigid transforms.
"""
import copy
import hashlib
import json
import logging
import math
import os
import tempfile

from .calibration_config import CALIBRATION_ROOT, selected_calibration

LOGGER = logging.getLogger(__name__)
SIDES = ("left", "right")
REGISTRATION_KEYS = ("videoCalibrationId", "leftHeadFromRectifiedEyeGL",
                     "rightHeadFromRectifiedEyeGL")
SLOTS = ("N17", "N18", "N19")
DISTANCE = .062
TOLERANCE = .0001
MAX_TRANSLATION = .050
MAX_ROTATION = 20.0


def add(a, b):
    return [x + y for x, y in zip(a, b)]


def sub(a, b):
    return [x - y for x, y in zip(a, b)]


def scale(a, s):
    return [x * s for x in a]


def norm(a):
    return math.sqrt(sum(x * x for x in a))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def mul(a, b):
    return [[dot(row, col) for col in zip(*b)] for row in a]


def rotate(r, v):
    return [dot(row, v) for row in r]


def rotation(axis, degrees):
    i = "xyz".index(axis)
    j, k = (i + 1) % 3, (i + 2) % 3
    r = [[float(x == y) for y in range(3)] for x in range(3)]
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    r[j][j] = r[k][k] = c
    r[j][k], r[k][j] = -s, s
    return r


def unpack(m):
    return [[m[i * 4 + j] for j in range(3)] for i in range(3)], [m[3], m[7], m[11]]


def pack(r, p):
    return [v for row, x in zip(r, p) for v in [*row, x]] + [0, 0, 0, 1]


def check_matrix(m):
    if (not isinstance(m, list) or len(m) != 16 or
            not all(type(x) in (float, int) and math.isfinite(x) for x in m) or
            any(abs(x - y) > 1e-6 for x, y in zip(m[12:], [0, 0, 0, 1]))):
        raise ValueError("Invalid rigid transform")
    r, p = unpack(m)
    cross = [r[0][(i + 1) % 3] * r[1][(i + 2) % 3] -
             r[0][(i + 2) % 3] * r[1][(i + 1) % 3] for i in range(3)]
    if (any(abs(dot(r[i], r[j]) - (i == j)) > 1e-5 for i in range(3) for j in range(3))
            or norm(sub(cross, r[2])) > 1e-5 or norm(p) > 3):
        raise ValueError("Non-rigid or out-of-range transform")


def distance(poses):
    return norm(sub(unpack(poses["right"])[1], unpack(poses["left"])[1]))


def midpoint(poses):
    return scale(add(unpack(poses["left"])[1], unpack(poses["right"])[1]), .5)


def relative_rotation(current, nominal):
    return mul(unpack(current)[0], list(zip(*unpack(nominal)[0])))


def angle(r):
    return math.degrees(math.acos(max(-1., min(1., (sum(r[i][i] for i in range(3)) - 1) / 2))))


def euler(r):
    # Fixed head-frame XYZ components, equivalent to Rz Ry Rx, for display.
    return [math.degrees(math.atan2(r[2][1], r[2][2])),
            math.degrees(math.asin(max(-1., min(1., -r[2][0])))),
            math.degrees(math.atan2(r[1][0], r[0][0]))]


def shifted(m, axis, step, pivot):
    r, p = unpack(m)
    if axis.startswith("r"):
        delta = rotation(axis[1], step)
        return pack(mul(delta, r), add(pivot, rotate(delta, sub(p, pivot))))
    t = [0., 0., 0.]
    t["xyz".index(axis)] = step / 1000
    return pack(r, add(p, t))


def calibration_identity():
    selected = selected_calibration()
    if not selected or selected[0]["profile_id"] != "N11":
        raise ValueError("Select N11 and restart video before alignment")
    config = selected[0]
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(), config["registration"]


def check_nominal(nominal):
    if not isinstance(nominal, dict) or set(nominal) != set(SIDES):
        raise ValueError("Missing link0 geometry")
    for side in SIDES:
        check_matrix(nominal[side])
    if abs(distance(nominal) - DISTANCE) > TOLERANCE:
        raise ValueError("Nominal base spacing is not 62 mm")
    if unpack(nominal["right"])[1][0] <= unpack(nominal["left"])[1][0]:
        raise ValueError("Head-base lateral axis does not match model")


class AlignmentSession:
    def __init__(self, directory=None):
        self.directory = directory or CALIBRATION_ROOT / "model-alignment"
        self.active = False
        self.applied = None
        self.nominal = None
        self.poses = None
        self.locked = True
        self.bypass = False
        self.identity = None
        self.history = []
        self.revision = 0
        self.message = ""

    def _snapshot(self):
        return copy.deepcopy((self.poses, self.locked, self.bypass))

    def _validate(self, poses, locked, nominal):
        if not isinstance(poses, dict) or set(poses) != set(SIDES):
            raise ValueError("Missing arm transforms")
        for side in SIDES:
            check_matrix(poses[side])
            if norm(sub(unpack(poses[side])[1], unpack(nominal[side])[1])) > MAX_TRANSLATION + 1e-8:
                raise ValueError("Limit: 50 mm from N11")
            if angle(relative_rotation(poses[side], nominal[side])) > MAX_ROTATION + 1e-6:
                raise ValueError("Limit: 20 deg from N11")
        if locked and abs(distance(poses) - DISTANCE) > TOLERANCE:
            raise ValueError("62 mm locked; unlock for differential translation")
        if distance(poses) < .010:
            raise ValueError("Base separation must exceed 10 mm")

    def _replace(self, poses, locked=None, bypass=None):
        locked = self.locked if locked is None else locked
        self._validate(poses, locked, self.nominal)
        self.history.append(self._snapshot())
        self.history = self.history[-100:]
        self.poses, self.locked = copy.deepcopy(poses), locked
        if bypass is not None:
            self.bypass = bypass

    def _slot(self, data):
        slot = data.get("slot")
        if slot not in SLOTS:
            raise ValueError("Unknown saved slot")
        return self.directory / (slot + ".json")

    @staticmethod
    def _write_json(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
            temporary = f.name
            try:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

    def _read_saved(self, path, identity):
        data = json.loads(path.read_text())
        if (not isinstance(data, dict) or data.get("schema") != 1 or
                data.get("identity") != identity or type(data.get("locked")) is not bool):
            raise ValueError("Saved profile does not match N11")
        check_nominal(data.get("nominal"))
        self._validate(data.get("poses"), data["locked"], data["nominal"])
        return data

    @staticmethod
    def _display_snapshot(data, registration):
        return {"slot": data["slot"], "nominal": data["nominal"],
                "matrices": data["poses"], "locked": data["locked"],
                "registration": {key: registration[key] for key in REGISTRATION_KEYS}}

    def restore_applied(self, calibration=None):
        """Restore the last explicit save for rendering when ALIGN is closed."""
        self.applied = None
        path = self.directory / "applied.json"
        if not path.exists():
            return
        try:
            identity, registration = calibration or calibration_identity()
            data = self._read_saved(path, identity)
            if data.get("slot") not in SLOTS:
                raise ValueError("Invalid default display slot")
            self.applied = self._display_snapshot(data, registration)
        except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError) as exc:
            LOGGER.warning("Default model alignment ignored: %s", exc)

    def _matches_nominal(self, nominal):
        return all(abs(a - b) <= 1e-6 for side in SIDES
                   for a, b in zip(nominal[side], self.nominal[side]))

    def command(self, data):
        if not isinstance(data, dict):
            raise ValueError("Invalid alignment command")
        action = data.get("action")
        self.message = ""
        if action == "end":
            self.active = False
            return
        if action == "begin":
            if self.active:
                raise ValueError("Alignment is already active")
            identity, registration = calibration_identity()
            # Check the exact eye transforms and video mapping loaded by this renderer.
            if any(data.get("registration", {}).get(key) != registration.get(key)
                   for key in REGISTRATION_KEYS):
                raise ValueError("N11 changed; refresh WebXR")
            nominal = data.get("nominal")
            check_nominal(nominal)
            self.nominal = copy.deepcopy(nominal)
            self.identity = identity
            self.restore_applied((identity, registration))
            if self.applied and self._matches_nominal(self.applied["nominal"]):
                self.poses = copy.deepcopy(self.applied["matrices"])
                self.locked = self.applied["locked"]
            else:
                self.applied = None
                self.poses = copy.deepcopy(nominal)
                self.locked = True
            self.bypass, self.history = False, []
            self.active = True
            return
        if not self.active:
            raise ValueError("Begin alignment first")
        identity, registration = calibration_identity()
        if identity != self.identity:
            raise ValueError("N11 changed; exit and refresh")
        if action == "step":
            mode, axis, step = data.get("mode"), data.get("axis"), data.get("step")
            if mode not in ("A", "B", "C", "D") or axis not in ("x", "y", "z", "rx", "ry", "rz") or type(step) is not int or step not in (-1, 1):
                raise ValueError("Invalid 1 mm/1 deg step")
            if self.bypass:
                raise ValueError("Turn comparison off before editing")
            result = copy.deepcopy(self.poses)
            if mode == "B" and axis not in ("x", "ry", "rz"):
                raise ValueError("Mirror mode supports X, Rot Y, outward Rot Z")
            for side in SIDES:
                if (mode == "C" and side != "left") or (mode == "D" and side != "right"):
                    continue
                pivot = midpoint(self.poses) if mode == "A" else unpack(self.poses[side])[1]
                sign = 1
                if mode == "B":
                    sign = (1 if side == "right" else -1) * (-1 if axis == "rz" else 1)
                result[side] = shifted(result[side], axis, sign * step, pivot)
            if self.locked and abs(distance(result) - distance(self.poses)) > 1e-8:
                raise ValueError("62 mm locked; unlock for differential translation")
            self._replace(result)
        elif action == "lock":
            self._replace(self.poses, not self.locked)
        elif action == "bypass":
            self._replace(self.poses, bypass=not self.bypass)
        elif action == "reset":
            self._replace(self.nominal, True, False)
        elif action == "undo":
            if not self.history:
                raise ValueError("Nothing to undo")
            self.poses, self.locked, self.bypass = self.history.pop()
        elif action == "restore_distance":
            center = midpoint(self.poses)
            delta = sub(unpack(self.poses["right"])[1], unpack(self.poses["left"])[1])
            direction = scale(delta, 1 / norm(delta))
            self._replace({side: pack(unpack(self.poses[side])[0],
                                      add(center, scale(direction, DISTANCE / 2 * sign)))
                           for side, sign in (("left", -1), ("right", 1))}, True)
        elif action == "restore_layout":
            # Preserve current midpoint and choose the left correction as the common
            # rigid orientation; restore original relative pose (not just distance).
            center = midpoint(self.poses)
            r = relative_rotation(self.poses["left"], self.nominal["left"])
            origin = midpoint(self.nominal)
            self._replace({side: pack(mul(r, unpack(self.nominal[side])[0]),
                                      add(center, rotate(r, sub(unpack(self.nominal[side])[1], origin))))
                           for side in SIDES}, True, False)
        elif action == "save":
            path = self._slot(data)
            snapshot = {"schema": 1, "profile": "N11", "identity": identity, "slot": data["slot"],
                        "nominal": self.nominal, "poses": self.poses, "locked": self.locked}
            applied = self._display_snapshot(snapshot, registration)
            self._write_json(path, snapshot)
            try:
                self._write_json(self.directory / "applied.json", snapshot)
            except OSError as exc:
                raise ValueError(f'Saved {data["slot"]}; default update failed: {exc}') from exc
            self.applied = applied
            self.bypass = False
            self.message = "Saved " + data["slot"] + " as default"
        elif action == "load":
            saved = self._read_saved(self._slot(data), identity)
            if not self._matches_nominal(saved["nominal"]):
                raise ValueError("Saved profile does not match model geometry")
            self._replace(saved["poses"], saved["locked"], False)
            self.message = "Loaded " + data["slot"]
        elif action == "clear_default":
            (self.directory / "applied.json").unlink(missing_ok=True)
            self.applied = None
            self.message = "Default display: N11"
        else:
            raise ValueError("Unknown alignment action")

    def reply(self, error=None):
        self.revision += 1
        reply = {"active": self.active, "revision": self.revision, "error": error, "message": self.message if not error else "",
                 "locked": self.locked, "bypass": self.bypass, "canUndo": bool(self.history),
                 "applied": self.applied}
        if self.active:
            shown = self.nominal if self.bypass else self.poses
            reply.update(matrices=shown, distanceMm=distance(self.poses) * 1000,
                         offsets={side: {"mm": scale(sub(unpack(self.poses[side])[1], unpack(self.nominal[side])[1]), 1000),
                                         "deg": euler(relative_rotation(self.poses[side], self.nominal[side]))}
                                  for side in SIDES})
        return reply
