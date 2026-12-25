"""F1/F2: read-only TF display poses in head_base_link with saved per-calibration ALIGN.
F2 loads visual geometry exported from the running robot_description.
Rigid transforms are row-major, in metres; no controller or ROS publisher.
"""
import asyncio
import json
import math
from pathlib import Path
import time

from .f2_models import active_manifest
from .model_alignment import (AlignmentSession, calibration_identity, check_nominal,
                              check_matrix, nominal_endpoints, REGISTRATION_KEYS,
                              SIDES, DEFAULT_SPACING_MM, SPACING_SCHEMA, with_spacing, add, distance, mul, pack, rotate, rotation, scale, unpack)


ROOT = Path(__file__).resolve().parents[1]
HEAD_BASE = "head_base_link"
HEAD_LINK = "head_yaw_link"
ARM_PARTS = tuple(f"link{i}" for i in range(1, 8)) + ("hand", "left_finger", "right_finger")
TF_MAX_AGE = .250


def product(a, b):
    ar, ap = unpack(a)
    br, bp = unpack(b)
    return pack(mul(ar, br), add(ap, rotate(ar, bp)))


def inverse(a):
    r, p = unpack(a)
    rt = list(zip(*r))
    return pack(rt, scale(rotate(rt, p), -1))


def turn(axis, degrees):
    return pack(rotation(axis, degrees), [0, 0, 0])


def around(frame, delta):
    return product(product(frame, delta), inverse(frame))


def compact(matrix):
    return [round(v, 9) for v in matrix]


def display_poses(sample, bases, endpoints, registration):
    """Rebase measured arm-relative TF without independently evaluating FK.
    E acts about the measured Link7 joint axis, then the local hand frame.
    Camera registration uses the same TF sample and the selected eye extrinsics.
    """
    head = sample["head"]
    yaw = math.degrees(sample["yaw"])
    correction = product(product(product(turn("z", -yaw),
        pack(rotation("x", 0), [0, registration.get("axisDisplacementMm", 0) / 1000, 0])),
        turn("y", registration.get("axisTiltDeg", 0))), turn("z", yaw))
    head = product(head, correction)
    eyes = {side: compact(inverse(product(head, registration[f"{side}HeadFromRectifiedEyeGL"])))
            for side in SIDES}
    links = {}
    for side in SIDES:
        arm = sample["arms"][side]
        endpoint = endpoints[side]
        wrist = around(arm["link7"], turn("y", endpoint["wristDeg"] * (-1 if side == "left" else 1)))
        hand = product(wrist, arm["hand"])
        gripper = around(hand, endpoint["gripper"])
        for part in ARM_PARTS:
            pose = arm[part]
            if part in ("link7", "hand", "left_finger", "right_finger"):
                pose = product(wrist, pose)
            if part in ("hand", "left_finger", "right_finger"):
                pose = product(gripper, pose)
            links[f"openarmx_{side}_{part}"] = compact(product(bases[side], pose))
    return {"status": "ready", "stamp_us": sample["stamp_us"], "links": links,
            "eyeFromBase": eyes, "display_bases": {side: compact(bases[side]) for side in SIDES},
            "display_base_mm": distance(bases)*1000,
            "ros_base_mm": distance(sample["bases"])*1000}


class ArmTfFeedback:
    """Independent ROS Python subprocess, started only for an F1/F2 feedback client."""
    def __init__(self, topic, executable):
        self.topic, self.executable = topic, executable
        self.task = None
        self.clients = 0
        self.sample = None
        self.received = -math.inf
        self.pose_source = "F2"
        self.model_id = None
        self.calibration_profile = None
        self.calibration_identity = None
        self.detail = "Open WebXR with a selected calibration (F2 default)"
        self.display_status = "idle"
        self.display_base_mm = None
        self.selected_base_mm = None
        self.display_source = None
        self.alignment_revision = None

    def start(self, source="F1"):
        self.pose_source = source
        self.clients += 1
        if self.task is None or self.task.done():
            self.sample = None
            self.received = -math.inf
            self.detail = "Waiting for ROS TF"
            self.task = asyncio.create_task(self.read_ros())

    async def stop(self):
        self.clients -= 1
        if self.clients == 0:
            await self.close()

    async def close(self):
        task, self.task = self.task, None
        if task:
            task.cancel()
        self.sample = None
        self.received = -math.inf
        self.pose_source = "F2"
        self.model_id = None
        self.calibration_profile = None
        self.calibration_identity = None
        self.detail = "Open WebXR with a selected calibration (F2 default)"
        self.display_status = "idle"
        self.display_base_mm = None
        self.selected_base_mm = None
        self.display_source = None
        self.alignment_revision = None
        if task:
            await asyncio.gather(task, return_exceptions=True)

    async def read_ros(self):
        process = None
        try:
            if not self.topic:
                self.detail = "Joint feedback topic is disabled"
                return
            process = await asyncio.create_subprocess_exec(
                self.executable, "-u", "-m", "server.tf_feedback", "--topic", self.topic,
                cwd=str(ROOT), stdout=asyncio.subprocess.PIPE)
            while line := await process.stdout.readline():
                try:
                    value = json.loads(line)
                    if "error" in value:
                        self.detail = value["error"]
                        continue
                    stamp = value["stamp_us"]
                    if self.sample is not None and stamp <= self.sample["stamp_us"]:
                        continue
                    for matrix in [value["head"], *value["bases"].values(),
                                   *(m for side in SIDES for m in value["arms"][side].values())]:
                        check_matrix(matrix)
                    if (not math.isfinite(value["yaw"]) or not 0 <= value["source_age_s"] <= TF_MAX_AGE
                            or set(value["bases"]) != set(SIDES)
                            or any(set(value["arms"][side]) != set(ARM_PARTS) for side in SIDES)):
                        continue
                    self.sample = value
                    self.received = time.monotonic()
                    self.detail = "Common-stamp TF sample received"
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
            self.detail = f"TF reader exited ({await process.wait()})"
        except OSError as exc:
            self.detail = str(exc)
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                await process.wait()

    def current(self):
        if self.sample and time.monotonic() - self.received + self.sample["source_age_s"] <= TF_MAX_AGE:
            return self.sample
        return None

    def status(self):
        sample = self.current()
        return {"source": self.pose_source, "model_id": self.model_id, "mode": "static comparison only",
                "calibration_profile": self.calibration_profile, "calibration_identity": self.calibration_identity,
                "clients": self.clients, "tf_ready": sample is not None,
                "tf_stamp_us": sample["stamp_us"] if sample else None,
                "tf_age_ms": round((time.monotonic() - self.received + self.sample["source_age_s"])*1000, 1) if self.sample else None,
                "ros_base_mm": distance(sample["bases"])*1000 if sample else None,
                "display_base_mm": self.display_base_mm, "selected_base_mm": self.selected_base_mm,
                "display_status": self.display_status,
                "display_source": self.display_source, "alignment_revision": self.alignment_revision,
                "spacing_protocol": SPACING_SCHEMA, "detail": self.detail}


class F1Display:
    """Per feedback socket. Share the current server-owned ALIGN session."""
    def __init__(self, source="F1"):
        self.source = source
        self.model_id = None
        self.nominal = None
        self.reference_bases = None
        self.registration = None
        self.identity = None
        self.saved = None
        self.error = "Waiting for calibrated GLB geometry"

    def setup(self, data):
        self.model_id = None
        self.nominal = None
        self.reference_bases = None
        self.registration = None
        self.identity = None
        try:
            identity, registration = calibration_identity()
            if self.source == "F2":
                manifest = active_manifest()
                if not manifest or data.get("model_id") != manifest["model_id"]:
                    raise ValueError("F2 runtime model missing or changed; prepare models and refresh WebXR")
                self.model_id = manifest["model_id"]
            if registration.get("headLink") != HEAD_LINK:
                raise ValueError("F1/F2 require head_yaw_link registration")
            if any(data.get("registration", {}).get(key) != registration.get(key) for key in REGISTRATION_KEYS):
                raise ValueError("Calibration registration changed; refresh WebXR")
            nominal = data.get("nominal")
            check_nominal(nominal)
            for side in SIDES:
                check_matrix(registration[f"{side}HeadFromRectifiedEyeGL"])
            saved = AlignmentSession()
            saved.restore_applied((identity, registration))
            self.saved = saved.applied
            self.reference_bases = with_spacing(nominal, DEFAULT_SPACING_MM, nominal)
            self.nominal, self.registration, self.identity = nominal, registration, identity
            self.error = None
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            self.error = str(exc)

    def matches(self, nominal):
        return nominal and all(abs(a-b) <= 1e-6
                               for side in SIDES for a, b in zip(nominal[side], self.nominal[side]))

    def snapshot(self, tf, alignment):
        tf.pose_source, tf.model_id = self.source, self.model_id
        tf.calibration_profile = self.registration["calibrationProfile"] if self.registration else None
        tf.calibration_identity = self.identity
        def result(status, detail):
            tf.display_status = detail
            tf.display_base_mm = None
            tf.selected_base_mm = None
            tf.display_source = None
            tf.alignment_revision = None
            return {"status": status, "detail": detail}
        if self.nominal is None:
            return result("waiting", self.error)
        sample = tf.current()
        if sample is None:
            return result("waiting", tf.detail if tf.sample is None else "TF sample stale")
        bases, endpoints = self.reference_bases, nominal_endpoints()
        spacing_mm = DEFAULT_SPACING_MM
        source = "nominal"
        if alignment is not None:
            self.saved = alignment.applied
        if alignment is not None and alignment.active:
            if alignment.identity != self.identity or not self.matches(alignment.nominal):
                return result("waiting", "ALIGN geometry changed; refresh WebXR")
            bases, endpoints, spacing_mm = alignment.active_display()
            source = "compare" if alignment.bypass else "editing"
        else:
            applied = self.saved
            if applied and self.matches(applied["nominal"]) and all(
                    applied["registration"].get(key) == self.registration.get(key) for key in REGISTRATION_KEYS):
                bases = applied["matrices"]
                spacing_mm = applied.get("baseSpacingMm", DEFAULT_SPACING_MM)
                endpoints = applied.get("endpoints", endpoints)
                source = "saved"
        poses = display_poses(sample, bases, endpoints, self.registration)
        tf.display_status, tf.display_base_mm = "ready (static comparison)", poses["display_base_mm"]
        tf.selected_base_mm = spacing_mm
        tf.display_source = source
        tf.alignment_revision = alignment.revision if alignment is not None else None
        poses.update(calibration_profile=tf.calibration_profile, calibration_identity=self.identity,
                     selected_base_mm=spacing_mm, display_source=source,
                     alignment_revision=tf.alignment_revision, spacing_protocol=SPACING_SCHEMA)
        return poses
