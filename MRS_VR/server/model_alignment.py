"""Server-owned, display-only bilateral registration editor (SI, head_base_link).
No ROS publisher or IK dependency. Matrices are row-major rigid transforms.
"""
import copy
import json
import logging
import math
import os
import tempfile

from .calibration_config import CALIBRATION_ROOT, registration_for_calibration, selected_calibration

LOGGER = logging.getLogger(__name__)
SIDES = ("left", "right")
REGISTRATION_KEYS = ("videoCalibrationId", "leftHeadFromRectifiedEyeGL",
                     "rightHeadFromRectifiedEyeGL", "headLink", "axisTiltDeg",
                     "axisDisplacementMm", "calibrationIdentity", "calibrationProfile")
MAX_UNDO = 100
DEFAULT_SPACING_MM = 150
SPACING_SCHEMA = 2  # Unchanged F1 wire protocol.
SNAPSHOT_SCHEMA = 3  # Native integrated-model nominal geometry; never load old narrow-base snapshots.
DISTANCE = .150  # Integrated robot display reference, in metres.
TOLERANCE = .0001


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
    r, _ = unpack(m)
    cross = [r[0][(i + 1) % 3] * r[1][(i + 2) % 3] -
             r[0][(i + 2) % 3] * r[1][(i + 1) % 3] for i in range(3)]
    if (any(abs(dot(r[i], r[j]) - (i == j)) > 1e-5 for i in range(3) for j in range(3))
            or norm(sub(cross, r[2])) > 1e-5):
        raise ValueError("Non-rigid transform")


def distance(poses):
    return norm(sub(unpack(poses["right"])[1], unpack(poses["left"])[1]))


def midpoint(poses):
    return scale(add(unpack(poses["left"])[1], unpack(poses["right"])[1]), .5)


def check_spacing(value):
    if type(value) is not int or value != DEFAULT_SPACING_MM:
        raise ValueError("Base reference is 150 mm")


def with_spacing(poses, spacing_mm, nominal):
    """Set only the distance between the two origins. Keep midpoint, current
    baseline direction and both rotations."""
    check_spacing(spacing_mm)
    target = spacing_mm / 1000
    if abs(distance(poses) - target) < 1e-9:
        return copy.deepcopy(poses)
    center = midpoint(poses)
    delta = sub(unpack(poses["right"])[1], unpack(poses["left"])[1])
    if norm(delta) < 1e-9:
        delta = sub(unpack(nominal["right"])[1], unpack(nominal["left"])[1])
    direction = scale(delta, 1 / norm(delta))
    return {side: pack(unpack(poses[side])[0], add(center, scale(direction, target / 2 * sign)))
            for side, sign in (("left", -1), ("right", 1))}


def relative_rotation(current, nominal):
    return mul(unpack(current)[0], list(zip(*unpack(nominal)[0])))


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
    if not selected or selected[0]["registration"].get("headLink") != "head_yaw_link":
        raise ValueError("Select a head_yaw_link calibration and restart video before alignment")
    registration = registration_for_calibration(selected[0])
    return registration["calibrationIdentity"], registration


def check_nominal(nominal):
    if not isinstance(nominal, dict) or set(nominal) != set(SIDES):
        raise ValueError("Missing link0 geometry")
    for side in SIDES:
        check_matrix(nominal[side])
    if abs(distance(nominal) - DISTANCE) > TOLERANCE:
        raise ValueError("Nominal base spacing is not 150 mm")
    if unpack(nominal["right"])[1][0] <= unpack(nominal["left"])[1][0]:
        raise ValueError("Head-base lateral axis does not match model")


def nominal_endpoints():
    return {side: {"wristDeg": 0, "gripper": pack(rotation("x", 0), [0, 0, 0])}
            for side in SIDES}


def check_endpoints(endpoints):
    if not isinstance(endpoints, dict) or set(endpoints) != set(SIDES):
        raise ValueError("Missing end-effector corrections")
    for correction in endpoints.values():
        if (not isinstance(correction, dict) or set(correction) != {"wristDeg", "gripper"}
                or type(correction["wristDeg"]) not in (int, float)
                or not math.isfinite(correction["wristDeg"])):
            raise ValueError("Invalid wrist correction")
        check_matrix(correction["gripper"])


class AlignmentSession:
    def __init__(self, directory=None):
        self.directory = directory or CALIBRATION_ROOT / "model-alignment"
        self.active = False
        self.live_arms = False  # Session-only; never persisted or restored.
        self.applied = None
        self.nominal = None
        self.poses = None
        self.endpoints = nominal_endpoints()
        self.base_spacing_mm = DEFAULT_SPACING_MM
        self.locked = False
        self.bypass = False
        self.identity = None
        self.history = []
        self.revision = 0
        self.message = ""

    def reference(self):
        return with_spacing(self.nominal, self.base_spacing_mm, self.nominal)

    def active_display(self):
        """The single active display state for the ALIGN ACK and F1 frame."""
        if self.bypass:
            return self.reference(), nominal_endpoints(), self.base_spacing_mm
        return self.poses, self.endpoints, self.base_spacing_mm

    def _snapshot(self):
        return copy.deepcopy((self.poses, self.locked, self.endpoints, self.base_spacing_mm))

    def _validate(self, poses):
        # Display-only matrices have no translation, rotation or spacing limits.
        # Validate finite rigid transforms; the nominal/registration identity
        # checks still prevent applying an unrelated model or calibration.
        if not isinstance(poses, dict) or set(poses) != set(SIDES):
            raise ValueError("Missing arm transforms")
        for side in SIDES:
            check_matrix(poses[side])

    def _replace(self, poses, bypass=None, endpoints=None, spacing_mm=None):
        self._validate(poses)
        endpoints = self.endpoints if endpoints is None else endpoints
        check_endpoints(endpoints)
        spacing_mm = self.base_spacing_mm if spacing_mm is None else spacing_mm
        check_spacing(spacing_mm)
        if poses != self.poses or endpoints != self.endpoints or spacing_mm != self.base_spacing_mm:
            self.history.append(self._snapshot())
            self.history = self.history[-MAX_UNDO:]
            self.poses = copy.deepcopy(poses)
            self.endpoints = copy.deepcopy(endpoints)
            self.base_spacing_mm = spacing_mm
        if bypass is not None:
            self.bypass = bypass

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
        if (not isinstance(data, dict) or data.get("schema") != SNAPSHOT_SCHEMA or
                data.get("identity") != identity or type(data.get("locked")) is not bool):
            raise ValueError("Previous ALIGN snapshot ignored; start from the 150 mm reference")
        check_nominal(data.get("nominal"))
        self._validate(data.get("poses"))
        data.setdefault("endpoints", nominal_endpoints())
        check_endpoints(data["endpoints"])
        # Accept only saves from this clean 150 mm session generation.
        # Leave the old file untouched until an explicit new Save.
        if data.get("spacing_schema") != SPACING_SCHEMA:
            raise ValueError("Previous ALIGN spacing schema ignored")
        check_spacing(data.get("base_spacing_mm"))
        data["locked"] = False
        return data

    @staticmethod
    def _display_snapshot(data, registration):
        return {"nominal": data["nominal"],
                "matrices": data["poses"], "locked": data["locked"],
                "endpoints": data["endpoints"], "baseSpacingMm": data["base_spacing_mm"],
                "registration": {key: registration[key] for key in REGISTRATION_KEYS}}

    def _applied_path(self, identity, registration):
        # Keep the user's existing N11 save (schema and identity unchanged).
        # All other YAML identities have isolated saves, including Undo history.
        if registration["calibrationProfile"] == "N11":
            return self.directory / "applied.json"
        return self.directory / "profiles" / identity / "applied.json"

    def restore_applied(self, calibration=None):
        """Restore the last explicit save for this calibration when ALIGN is closed."""
        self.applied = None
        try:
            identity, registration = calibration or calibration_identity()
            path = self._applied_path(identity, registration)
            if not path.exists():
                return
            data = self._read_saved(path, identity)
            self.applied = self._display_snapshot(data, registration)
            return data
        except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError) as exc:
            LOGGER.warning("Default model alignment ignored: %s", exc)

    def _saved_history(self, saved):
        entries = saved.get("history", [])
        history = []
        if isinstance(entries, list):
            for entry in entries[-MAX_UNDO:]:
                if not isinstance(entry, list) or len(entry) != 4 or type(entry[1]) is not bool:
                    continue
                poses, locked, endpoints, spacing_mm = entry
                try:
                    self._validate(poses)
                    check_endpoints(endpoints)
                    check_spacing(spacing_mm)
                except (ValueError, TypeError, OverflowError):
                    continue
                history.append((poses, False, endpoints, spacing_mm))
        return history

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
            self.live_arms = False
            return
        if action == "begin":
            if self.active:
                raise ValueError("Alignment is already active")
            identity, registration = calibration_identity()
            # Check the exact eye transforms and video mapping loaded by this renderer.
            if any(data.get("registration", {}).get(key) != registration.get(key)
                   for key in REGISTRATION_KEYS):
                raise ValueError("Calibration changed; refresh WebXR")
            nominal = data.get("nominal")
            check_nominal(nominal)
            self.nominal = copy.deepcopy(nominal)
            self.identity = identity
            saved = self.restore_applied((identity, registration))
            self.history = []
            if saved and self._matches_nominal(saved["nominal"]):
                self.poses = copy.deepcopy(saved["poses"])
                self.endpoints = copy.deepcopy(saved["endpoints"])
                self.base_spacing_mm = saved["base_spacing_mm"]
                self.history = self._saved_history(saved)
            else:
                self.applied = None
                self.base_spacing_mm = DEFAULT_SPACING_MM
                self.poses = self.reference()
                self.endpoints = nominal_endpoints()
                self.locked = False
            self.bypass = False
            self.active = True
            self.live_arms = False
            return
        if not self.active:
            raise ValueError("Begin alignment first")
        identity, registration = calibration_identity()
        if identity != self.identity:
            raise ValueError("Calibration changed; exit and refresh")
        if action == "live_arms":
            if type(data.get("enabled")) is not bool:
                raise ValueError("Invalid live arms option")
            self.live_arms = data["enabled"]
            self.message = "Release grips before moving" if self.live_arms else "Motion paused"
        elif action == "transfer_left":
            if self.bypass:
                raise ValueError("Show edited before transferring")
            # Keep the edited left arm exactly. Apply its global rigid correction
            # T_L @ inverse(T_L0) to the original right base, not a reflection.
            # Preserve each arm's independent E (wrist/tool) correction.
            reference = self.reference()
            left_r, left_p = unpack(self.poses["left"])
            left0_r, left0_p = unpack(reference["left"])
            right0_r, right0_p = unpack(reference["right"])
            delta_r = mul(left_r, list(zip(*left0_r)))
            right_r = mul(delta_r, right0_r)
            right_p = add(left_p, rotate(delta_r, sub(right0_p, left0_p)))
            right = pack(right_r, right_p)
            if all(abs(a - b) <= 1e-10 for a, b in zip(right, self.poses["right"])):
                self.message = "Right already matches left rigid correction"
            else:
                self._replace({"left": self.poses["left"], "right": right})
                self.message = "Left rigid correction applied to right (tools unchanged)"
        elif action == "step":
            mode, axis, step = data.get("mode"), data.get("axis"), data.get("step")
            if mode not in ("A", "B", "C", "D", "E") or axis not in ("x", "y", "z", "rx", "ry", "rz", "j7") or type(step) is not int or step not in (-1, 1):
                raise ValueError("Invalid 1 mm/1 deg step")
            if self.bypass:
                raise ValueError("Turn comparison off before editing")
            if mode == "E":
                side = data.get("side")
                if side not in SIDES:
                    raise ValueError("Select left or right end-effector")
                endpoints = copy.deepcopy(self.endpoints)
                correction = endpoints[side]
                if axis == "j7":
                    correction["wristDeg"] += step
                else:
                    # Fixed Link7 axes, rotation about the current hand origin.
                    # The delta is relative to the nominal hand installation.
                    correction["gripper"] = shifted(correction["gripper"], axis, step,
                                                     unpack(correction["gripper"])[1])
                self._replace(self.poses, endpoints=endpoints)
                return
            if axis == "j7":
                raise ValueError("J7 is only available in mode E")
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
            self._replace(result)
        elif action == "lock":
            self.message = "Position unrestricted"  # Legacy client: no-op.
        elif action == "bypass":
            self.bypass = not self.bypass
        elif action == "set_base_spacing":
            spacing_mm = data.get("spacing_mm")
            check_spacing(spacing_mm)
            self._replace(with_spacing(self.poses, spacing_mm, self.nominal),
                          bypass=False, spacing_mm=spacing_mm)
            self.message = f"Base set to {distance(self.poses)*1000:.2f} mm; Save to keep"
            LOGGER.info("ALIGN spacing selected: %s mm; actual %.3f mm", spacing_mm, distance(self.poses)*1000)
        elif action == "reset":
            self._replace(self.reference(), bypass=False, endpoints=nominal_endpoints())
        elif action == "reset_endpoint":
            side = data.get("side")
            if side not in SIDES:
                raise ValueError("Select left or right end-effector")
            endpoints = copy.deepcopy(self.endpoints)
            endpoints[side] = nominal_endpoints()[side]
            self._replace(self.poses, bypass=False, endpoints=endpoints)
        elif action == "undo":
            if not self.history:
                raise ValueError("Nothing to undo")
            self.poses, _, self.endpoints, self.base_spacing_mm = self.history.pop()
            self.bypass = False
        elif action == "restore_distance":
            self._replace(with_spacing(self.poses, self.base_spacing_mm, self.nominal), bypass=False)
        elif action == "restore_layout":
            # Preserve current midpoint and left orientation, restore the
            # 150 mm reference mounting layout.
            reference = self.reference()
            center = midpoint(self.poses)
            r = relative_rotation(self.poses["left"], reference["left"])
            origin = midpoint(reference)
            self._replace({side: pack(mul(r, unpack(reference[side])[0]),
                                      add(center, rotate(r, sub(unpack(reference[side])[1], origin))))
                           for side in SIDES}, bypass=False)
        elif action == "save":
            if self.bypass:
                raise ValueError("Show edited before saving")
            # The client confirms the last ACK's selected spacing and revision.
            # Do not silently save an older state if the selection is pending.
            if data.get("expected_revision", self.revision) != self.revision or data.get("expected_spacing_mm", self.base_spacing_mm) != self.base_spacing_mm:
                raise ValueError("Alignment changed; check current spacing and Save again")
            snapshot = {"schema": SNAPSHOT_SCHEMA, "profile": registration["calibrationProfile"], "identity": identity,
                        "nominal": self.nominal, "poses": self.poses, "locked": self.locked,
                        "history": self.history, "endpoints": self.endpoints,
                        "base_spacing_mm": self.base_spacing_mm, "spacing_schema": SPACING_SCHEMA}
            applied = self._display_snapshot(snapshot, registration)
            self._write_json(self._applied_path(identity, registration), snapshot)
            self.applied = applied
            self.bypass = False
            self.message = f"Saved: {distance(self.poses)*1000:.2f} mm | Base {self.base_spacing_mm} mm"
            LOGGER.info("ALIGN saved: base %s mm; actual %.3f mm", self.base_spacing_mm, distance(self.poses)*1000)
        else:
            raise ValueError("Unknown alignment action")

    def reply(self, error=None):
        self.revision += 1
        reply = {"active": self.active, "liveArms": self.live_arms, "revision": self.revision, "error": error, "message": self.message if not error else "",
                 "locked": self.locked, "bypass": self.bypass, "canUndo": bool(self.history),
                 "applied": self.applied}
        if self.active:
            reference = self.reference()
            shown, shown_endpoints, spacing_mm = self.active_display()
            saved_poses = self.applied["matrices"] if self.applied else reference
            saved_endpoints = self.applied["endpoints"] if self.applied else nominal_endpoints()
            saved_spacing = self.applied["baseSpacingMm"] if self.applied else DEFAULT_SPACING_MM
            dirty = (self.poses != saved_poses or self.endpoints != saved_endpoints
                     or self.base_spacing_mm != saved_spacing)
            reply.update(matrices=shown, dirty=dirty, distanceMm=distance(shown) * 1000,
                         baseSpacingMm=spacing_mm,
                         endpoints=shown_endpoints,
                         endpointOffsets={side: {
                             "wristDeg": c["wristDeg"],
                             "mm": scale(unpack(c["gripper"])[1], 1000),
                             "deg": euler(unpack(c["gripper"])[0])}
                             for side, c in self.endpoints.items()},
                         offsets={side: {"mm": scale(sub(unpack(self.poses[side])[1], unpack(reference[side])[1]), 1000),
                                         "deg": euler(relative_rotation(self.poses[side], reference[side]))}
                                  for side in SIDES})
        return reply
