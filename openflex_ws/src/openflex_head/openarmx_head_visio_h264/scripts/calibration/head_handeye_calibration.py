#!/usr/bin/env python3
"""Static, read-only eye-in-hand calibration of the OpenFlex head."""
import argparse
from collections import deque
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import xml.etree.ElementTree as ET

import cv2
import numpy as np

from head_fisheye_calibration import (
    Camera, annotated, calibration_digest, check_shape, detect, object_points,
    read_json, rms_points, save_image, split_image, validated_parameters, write_json,
)

JOINTS = ("openarmx_head_pitch_joint", "openarmx_head_yaw_joint")
BASE = "head_base_link"
HEAD = "head_yaw_link"
METHODS = {"tsai": cv2.CALIB_HAND_EYE_TSAI, "park": cv2.CALIB_HAND_EYE_PARK,
           "horaud": cv2.CALIB_HAND_EYE_HORAUD}
LIMITS = {"pose_rms_px": 2.0, "translation_rms_mm": 3.0,
          "rotation_rms_deg": 0.5, "p95_reprojection_px": 2.0}
DEFAULT_URDF = ("openflex_ws/src/openflex_integrated/openarmx_integrated_description/"
                "urdf/openarmx_integrated_robot.urdf.xacro")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rigid(r, t):
    out = np.eye(4)
    out[:3, :3] = np.asarray(r).reshape(3, 3)
    out[:3, 3] = np.asarray(t).reshape(3)
    if (not np.isfinite(out).all() or
            not np.allclose(out[:3, :3].T @ out[:3, :3], np.eye(3), atol=1e-6) or
            not np.isclose(np.linalg.det(out[:3, :3]), 1, atol=1e-6)):
        raise ValueError("Invalid SE(3) transform")
    return out


def inverse(t):
    return rigid(t[:3, :3].T, -t[:3, :3].T @ t[:3, 3])


def rpy_rotation(rpy):
    r, p, y = rpy
    return (cv2.Rodrigues(np.array([0., 0., y]))[0] @
            cv2.Rodrigues(np.array([0., p, 0.]))[0] @
            cv2.Rodrigues(np.array([r, 0., 0.]))[0])


def load_chain(path):
    root = ET.parse(path).getroot()
    chain = []
    expected = [(BASE, "head_pitch_link"), ("head_pitch_link", HEAD)]
    for name, (parent, child) in zip(JOINTS, expected):
        matches = [j for j in root.iter("joint") if j.get("name") == name and j.find("parent") is not None]
        if len(matches) != 1:
            raise ValueError(f"Expected one actual URDF joint {name}")
        j = matches[0]
        if (j.get("type") != "revolute" or j.find("parent").get("link") != parent
                or j.find("child").get("link") != child):
            raise ValueError(f"Unexpected head chain for {name}")
        origin = j.find("origin")
        xyz = np.array([float(v) for v in origin.get("xyz", "0 0 0").split()])
        rpy = [float(v) for v in origin.get("rpy", "0 0 0").split()]
        axis = np.array([float(v) for v in j.find("axis").get("xyz").split()])
        if axis.shape != (3,) or not np.isfinite(axis).all() or np.linalg.norm(axis) < 1e-9:
            raise ValueError("Invalid URDF joint axis")
        axis /= np.linalg.norm(axis)
        chain.append({"name": name, "parent": parent, "child": child,
                      "origin": rigid(rpy_rotation(rpy), xyz).tolist(), "axis": axis.tolist()})
    return chain


def fk(chain, joints):
    result = np.eye(4)
    for joint in chain:
        q = float(joints[joint["name"]])
        if not math.isfinite(q):
            raise ValueError("Nonfinite joint feedback")
        rotation = cv2.Rodrigues(np.asarray(joint["axis"]) * q)[0]
        result = result @ np.asarray(joint["origin"]) @ rigid(rotation, np.zeros(3))
    return result


def matched_joints(history, stamp, received, max_gap_ms=100., still_rad=0.0035):
    """Require fresh bracketing feedback and a static window for each joint."""
    if stamp <= 0:
        raise ValueError("Image has no usable ROS timestamp")
    result, evidence = {}, {}
    for name in JOINTS:
        samples = sorted({s: (v, rx) for s, v, rx in history[name]
                          if abs(rx - received) <= .65 and abs(s - stamp) <= 500_000_000}.items())
        before = [(s, v) for s, (v, _) in samples if s <= stamp]
        after = [(s, v) for s, (v, _) in samples if s >= stamp]
        if len(samples) < 4 or not before or not after:
            raise ValueError(f"{name}: insufficient fresh bracketing feedback")
        s0, q0 = before[-1]
        s1, q1 = after[0]
        if max(stamp - s0, s1 - stamp) > max_gap_ms * 1e6:
            raise ValueError(f"{name}: feedback/image timestamp gap too large")
        if samples[0][0] > stamp - 150_000_000 or samples[-1][0] < stamp + 150_000_000:
            raise ValueError(f"{name}: static window too short")
        values = [v for _, (v, _) in samples]
        spread = max(values) - min(values)
        if spread > still_rad:
            raise ValueError(f"{name}: head moving; stop and try again")
        result[name] = q0 if s0 == s1 else q0 + (q1 - q0) * (stamp - s0) / (s1 - s0)
        evidence[name] = {"before_ns": s0, "after_ns": s1, "spread_rad": spread,
                          "samples": len(samples)}
    return result, evidence


def board_pose(obj, corners, k, d):
    norm = cv2.fisheye.undistortPoints(corners, k, d)
    if not np.isfinite(norm).all():
        raise ValueError("Invalid fisheye undistortion")
    ok, rv, tv = cv2.solvePnP(obj.reshape(-1, 3), norm, np.eye(3), None,
                              flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok:
        raise ValueError("Board PnP failed")
    pose = rigid(cv2.Rodrigues(rv)[0], tv)
    if np.min((obj.reshape(-1, 3) @ pose[:3, :3].T + pose[:3, 3])[:, 2]) <= 0:
        raise ValueError("Board behind camera")
    return pose


def reprojection(obj, corners, pose, k, d):
    points = obj.reshape(-1, 3) @ pose[:3, :3].T + pose[:3, 3]
    if not np.isfinite(points).all() or np.any(points[:, 2] <= 0):
        raise ValueError("Invalid projected board depth")
    predicted = cv2.fisheye.projectPoints(obj, cv2.Rodrigues(pose[:3, :3])[0],
                                         pose[:3, 3].reshape(3, 1).copy(), k, d)[0]
    return rms_points(predicted, corners)


def stereo_board(obj, left, right, m):
    if m.get("_immersive_profile"):
        from head_immersive_calibration import estimate_pose
        _, x = estimate_pose(obj, left, m["K1"], m["D1"])
        pose = rigid(cv2.Rodrigues(x[:3])[0], x[3:])
    else:
        pose = board_pose(obj, left, m["K1"], m["D1"])
    right_from_left = rigid(m["R"], m["T"])
    errors = [reprojection(obj, left, pose, m["K1"], m["D1"]),
              reprojection(obj, right, right_from_left @ pose, m["K2"], m["D2"])]
    if not np.isfinite(errors).all() or max(errors) > LIMITS["pose_rms_px"]:
        raise ValueError(f"Board PnP/stereo consistency failed: {errors}; check corner order")
    return pose, errors


def folder(root, name):
    if not name or name in (".", "..") or Path(name).name != name:
        raise ValueError("Session must be a single folder name")
    return root / name


def paths(args):
    stereo = folder(args.project_root / ".runtime/head-calibration", args.stereo_session)
    return stereo, folder(stereo / "handeye", args.session)


def capture(args, stereo, path, calibration, m):
    from sensor_msgs.msg import JointState
    from rclpy.qos import qos_profile_sensor_data

    if args.count <= 0 or args.timeout <= 0:
        raise ValueError("Positive count and timeout required")
    if not args.confirm_fixed_board:
        raise ValueError("Confirm rigid board, fixed base/lift, physical corner order, and actual joint feedback")
    urdf = (args.urdf or args.project_root / DEFAULT_URDF).resolve()
    chain = load_chain(urdf)
    config = calibration["config"]
    identity = {"schema_version": 1, "calibration_sha256": calibration_digest(stereo),
                "urdf_sha256": digest(urdf), "chain": chain, "base_link": BASE,
                "head_link": HEAD, "joint_topic": args.joint_topic,
                "source_order": calibration["source_order"],
                "ros_domain_id": __import__("os").environ.get("ROS_DOMAIN_ID", "0"),
                "timestamp_note": "Static pose bracketed by ROS feedback; hardware exposure time unverified"}
    path.mkdir(parents=True, exist_ok=True)
    meta = path / "session.json"
    if meta.exists() and read_json(meta) != identity:
        raise ValueError("Session geometry, calibration or feedback source changed; create a new session")
    write_json(meta, identity)
    subset = path / args.split
    subset.mkdir(exist_ok=True)
    manifest = subset / "pairs.jsonl"
    records = [json.loads(x) for x in manifest.read_text().splitlines()] if manifest.exists() else []
    number = max((int(x["id"]) for x in records), default=0) + 1
    history = {j: deque(maxlen=2000) for j in JOINTS}
    camera = Camera(config["camera"]["topic"])

    def on_joints(msg):
        if len(msg.name) != len(msg.position):
            return
        s = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        rx = time.monotonic()
        for name, val in zip(msg.name, msg.position):
            if name in history and s > 0 and math.isfinite(val):
                history[name].append((s, float(val), rx))

    sub = camera.node.create_subscription(JointState, args.joint_topic, on_joints, qos_profile_sensor_data)

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            camera.rclpy.spin_once(camera.node, timeout_sec=.03)

    try:
        saved = 0
        while saved < args.count:
            print("Stop the head; board/base/lift fixed. Enter = capture, q = quit.", flush=True)
            if input().strip().lower() == "q":
                break
            for h in history.values():
                h.clear()
            pump(.6)
            image, jpeg, stamp = camera.frame(args.timeout)
            pump(.4)
            try:
                joints, evidence = matched_joints(history, stamp["message_stamp_ns"], stamp["received_monotonic"])
                check_shape(image, config)
                left, right = split_image(image, calibration["source_order"])
                lc, rc = detect(left, config), detect(right, config)
                save_image(subset / "latest-corners.jpg", np.hstack([
                    annotated(left, lc, config, "logical left"), annotated(right, rc, config, "logical right")]))
                if lc is None or rc is None:
                    raise ValueError("Both eyes must detect all corners")
                obj = object_points(config)
                _, errors = stereo_board(obj, lc, rc, m)
                # A fixed physical board origin must be used throughout the session.
                base_from_head = fk(chain, joints)
                if any(np.linalg.norm(cv2.Rodrigues(
                        base_from_head[:3, :3].T @ np.asarray(r["base_from_head"])[:3, :3])[0])
                        < np.deg2rad(2.) for r in records):
                    raise ValueError("Head pose too similar to a saved pose in this split")
            except (ValueError, cv2.error) as error:
                print(f"SKIP: {error}", flush=True)
                continue
            while (subset / "sbs" / f"{number:04d}.jpg").exists():
                number += 1
            pair_id = f"{number:04d}"
            (subset / "sbs").mkdir(exist_ok=True)
            (subset / "sbs" / f"{pair_id}.jpg").write_bytes(jpeg)
            for side, frame in (("left", left), ("right", right)):
                save_image(subset / side / f"{pair_id}.png", frame)
            record = {"id": pair_id, **stamp, "joints_rad": joints, "feedback": evidence,
                      "base_from_head": base_from_head.tolist(), "pnp_rms_px": errors,
                      "left": f"left/{pair_id}.png", "right": f"right/{pair_id}.png"}
            with manifest.open("a") as stream:
                stream.write(json.dumps(record, allow_nan=False) + "\n")
            records.append(record)
            saved += 1
            number += 1
            print(f"SAVED {pair_id}: {saved}/{args.count}, joints={joints}", flush=True)
    finally:
        camera.node.destroy_subscription(sub)
        camera.close()


def load_dataset(path, split, meta, config, m):
    subset = path / split
    result = []
    obj = object_points(config)
    for line in (subset / "pairs.jsonl").read_text().splitlines():
        record = json.loads(line)
        g = fk(meta["chain"], record["joints_rad"])
        if not np.allclose(g, record["base_from_head"], atol=1e-8):
            raise ValueError(f"FK provenance mismatch: {split}/{record['id']}")
        corners = []
        for side in ("left", "right"):
            image = cv2.imread(str(subset / record[side]))
            if image is None or list(image.shape[1::-1]) != [config["camera"]["sbs_size"][0] // 2, config["camera"]["sbs_size"][1]]:
                raise ValueError(f"Wrong image size: {split}/{record['id']}/{side}")
            points = detect(image, config)
            if points is None:
                raise ValueError(f"Missing corners: {split}/{record['id']}/{side}")
            corners.append(points)
        pose, errors = stereo_board(obj, *corners, m)
        result.append((record["id"], g, pose, corners, errors))
    if not result:
        raise ValueError(f"Empty {split} dataset")
    return result


def rotation_deg(r):
    return float(np.rad2deg(np.linalg.norm(cv2.Rodrigues(r)[0])))


def diversity(poses):
    vectors = np.array([cv2.Rodrigues(poses[0][:3, :3].T @ p[:3, :3])[0].ravel()
                        for p in poses])
    singular = np.linalg.svd(vectors, compute_uv=False) / np.sqrt(len(vectors))
    if np.linalg.norm(vectors, axis=1).max() < np.deg2rad(15) or singular[1] < np.deg2rad(5):
        raise ValueError("Insufficient independent head rotations; use both yaw and pitch")
    return np.rad2deg(singular).tolist()


def mean_pose(poses):
    u, _, vt = np.linalg.svd(np.mean([p[:3, :3] for p in poses], axis=0))
    correction = np.diag([1., 1., np.linalg.det(u @ vt)])
    return rigid(u @ correction @ vt, np.mean([p[:3, 3] for p in poses], axis=0))


def evaluate(rows, x, fixed_board, obj, m):
    errors = []
    right_from_left = rigid(m["R"], m["T"])
    for pair_id, g, c, corners, _ in rows:
        estimate = g @ x @ c
        predicted = inverse(g @ x) @ fixed_board
        error = {"id": pair_id,
                 "translation_mm": float(np.linalg.norm(estimate[:3, 3] - fixed_board[:3, 3]) * 1000),
                 "rotation_deg": rotation_deg(fixed_board[:3, :3].T @ estimate[:3, :3]),
                 "left_rms_px": reprojection(obj, corners[0], predicted, m["K1"], m["D1"]),
                 "right_rms_px": reprojection(obj, corners[1], right_from_left @ predicted, m["K2"], m["D2"])}
        errors.append(error)
    stats = {"translation_rms_mm": float(np.sqrt(np.mean([e["translation_mm"]**2 for e in errors]))),
             "rotation_rms_deg": float(np.sqrt(np.mean([e["rotation_deg"]**2 for e in errors]))),
             "p95_reprojection_px": float(np.percentile([max(e["left_rms_px"], e["right_rms_px"]) for e in errors], 95))}
    if not all(math.isfinite(v) for v in stats.values()):
        raise ValueError("Nonfinite calibration errors")
    return stats, errors


def solve_handeye(rows, obj, m):
    axes = diversity([r[1] for r in rows])
    candidates = []
    rejected = []
    for name, method in METHODS.items():
        try:
            g, c = [r[1] for r in rows], [r[2] for r in rows]
            r, t = cv2.calibrateHandEye([p[:3, :3] for p in g], [p[:3, 3] for p in g],
                                      [p[:3, :3] for p in c], [p[:3, 3] for p in c], method=method)
            x = rigid(r, t)
            fixed = mean_pose([gi @ x @ ci for gi, ci in zip(g, c)])
            stats, _ = evaluate(rows, x, fixed, obj, m)
            score = sum(stats[k] / LIMITS[k] for k in stats)
            candidates.append((score, name, x, fixed, stats))
        except (ValueError, cv2.error, np.linalg.LinAlgError) as error:
            rejected.append({"method": name, "reason": str(error)})
    if not candidates:
        raise ValueError(f"No valid hand-eye solution: {rejected}")
    candidates.sort(key=lambda x: x[0])
    _, name, x, fixed, stats = candidates[0]
    return x, fixed, {"method": name, "training": stats, "rotation_excitation_deg": axes,
                      "candidates": [{"method": c[1], "training": c[4]} for c in candidates],
                      "rejected": rejected}


def eye_matrices(x, m):
    right = x @ inverse(rigid(m["R"], m["T"]))
    flip = np.diag([1., -1., -1., 1.])
    return {side: pose @ inverse(rigid(m[f"R{i}"], np.zeros(3))) @ flip
            for i, side, pose in ((1, "left", x), (2, "right", right))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("capture", "solve", "validate", "export"):
        p = sub.add_parser(command)
        p.add_argument("--stereo-session", required=True)
        p.add_argument("--session", required=True)
        if command == "capture":
            p.add_argument("--split", choices=("train", "validation"), default="train")
            p.add_argument("--count", type=int, default=30)
            p.add_argument("--timeout", type=float, default=10.)
            p.add_argument("--joint-topic", default="/joint_states")
            p.add_argument("--urdf", type=Path)
            p.add_argument("--confirm-fixed-board", action="store_true")
    args = parser.parse_args()
    cv2.setNumThreads(2)
    stereo, path = paths(args)
    calibration, m = validated_parameters(stereo)
    if calibration.get("profile") == "immersive-equirectangular-v1":
        m["_immersive_profile"] = True
    if args.command == "capture":
        capture(args, stereo, path, calibration, m)
        return 0
    meta = read_json(path / "session.json")
    if meta["calibration_sha256"] != calibration_digest(stereo):
        raise ValueError("Stereo calibration changed; new hand-eye session required")
    config = calibration["config"]
    obj = object_points(config)
    if args.command == "solve":
        rows = load_dataset(path, "train", meta, config, m)
        if len(rows) < 20:
            raise ValueError("At least 20 accepted diverse training poses required")
        x, fixed, report = solve_handeye(rows, obj, m)
        write_json(path / "handeye.json", {**meta, **report, "training_ids": [r[0] for r in rows],
                   "training_manifest_sha256": digest(path / "train/pairs.jsonl"),
                   "head_from_left_cv": x.tolist(),
                   "base_from_board": fixed.tolist(), "status": "unvalidated"})
        print(json.dumps(report, indent=2))
        return 0
    solution = read_json(path / "handeye.json")
    if (any(solution.get(k) != v for k, v in meta.items()) or
            solution["calibration_sha256"] != calibration_digest(stereo) or
            solution["training_manifest_sha256"] != digest(path / "train/pairs.jsonl")):
        raise ValueError("Inputs changed; solve again")
    x = np.asarray(solution["head_from_left_cv"])
    fixed = np.asarray(solution["base_from_board"])
    if args.command == "validate":
        rows = load_dataset(path, "validation", meta, config, m)
        training = load_dataset(path, "train", meta, config, m)
        # Prevent repeated training poses being counted as independent validation.
        for row in rows:
            if any(rotation_deg(t[1][:3, :3].T @ row[1][:3, :3]) < 2. for t in training):
                raise ValueError(f"Validation pose {row[0]} too close to a training pose (<2 deg)")
        stats, errors = evaluate(rows, x, fixed, obj, m)
        passed = len(rows) >= 10 and all(stats[k] <= LIMITS[k] for k in stats)
        report = {"numeric_checks_passed": passed, "validation_count": len(rows),
                  "handeye_sha256": digest(path / "handeye.json"),
                  "validation_manifest_sha256": digest(path / "validation/pairs.jsonl"),
                  "criteria": LIMITS, **stats, "per_pose": errors}
        write_json(path / "handeye-validation.json", report)
        print(json.dumps({k: v for k, v in report.items() if k != "per_pose"}, indent=2))
        return 0 if passed else 2
    report = read_json(path / "handeye-validation.json")
    if (not report["numeric_checks_passed"] or report["handeye_sha256"] != digest(path / "handeye.json")
            or report["validation_manifest_sha256"] != digest(path / "validation/pairs.jsonl")):
        raise ValueError("Run independent validation successfully before export")
    matrices = eye_matrices(x, m)
    cid = calibration_digest(stereo)
    output = {"calibration_sha256": cid, "head_from_left_cv": x.tolist(),
              "head_from_right_cv": (x @ inverse(rigid(m["R"], m["T"]))).tolist(),
              "source": {"calibrationId": cid},
              "registration": {"enabled": False, "videoCalibrationId": cid, "headLink": HEAD,
                               "requiredJoints": [], "timestampClock": "unverified", "maxJointGapMs": 100,
                               "leftHeadFromRectifiedEyeGL": matrices["left"].ravel().tolist(),
                               "rightHeadFromRectifiedEyeGL": matrices["right"].ravel().tolist()},
              "note": "Draft only. Verify physical mount/axes/baseline, load matching maps on robot, verify timestamps and full required joints, then manually enable after real tests."}
    write_json(path / "registration-draft.json", output)
    print(f"Saved disabled registration draft: {path / 'registration-draft.json'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, EOFError, cv2.error, np.linalg.LinAlgError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("Stopped; saved samples retained.", file=sys.stderr)
        sys.exit(130)
