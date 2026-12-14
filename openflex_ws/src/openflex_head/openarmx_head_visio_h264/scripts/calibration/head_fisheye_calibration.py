#!/usr/bin/env python3
"""Offline fisheye stereo calibration; subscribe only, never control the robot."""

import argparse
from datetime import datetime, timezone
import json
import hashlib
import os
from pathlib import Path
import select
import sys
import time

import cv2
import numpy as np
import yaml


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def read_json(path):
    return json.loads(path.read_text())


def detect(image, config):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    pattern = tuple(config["board"]["inner_corners"])
    found, corners = cv2.findChessboardCornersSB(gray, pattern, flags=cv2.CALIB_CB_NORMALIZE_IMAGE)
    return corners.astype(np.float64) if found else None


def object_points(config):
    cols, rows = config["board"]["inner_corners"]
    points = np.zeros((1, cols * rows, 3), np.float64)
    points[0, :, :2] = np.mgrid[:cols, :rows].T.reshape(-1, 2)
    return points * config["board"]["square_size_m"]


def split_image(image, order):
    first, second = np.split(image, 2, axis=1)
    return (second, first) if order == "right-left" else (first, second)


def save_image(path, image):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), image):
        raise RuntimeError(f"Cannot write image: {path}")


def annotated(image, corners, config, label):
    result = image.copy()
    if corners is not None:
        cv2.drawChessboardCorners(result, tuple(config["board"]["inner_corners"]),
                                 corners.astype(np.float32), True)
        for index in (0, len(corners) - 1):
            x, y = np.round(corners[index, 0]).astype(int)
            cv2.putText(result, str(index), (x + 8, y - 8), cv2.FONT_HERSHEY_SIMPLEX,
                        0.8, (0, 0, 255), 2)
    cv2.putText(result, f"{label}: {str(len(corners)) + ' corners' if corners is not None else 'board not found'}",
                (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)
    return result


def session_path(args, create=False):
    if not args.session or Path(args.session).name != args.session or args.session in (".", ".."):
        raise ValueError("--session must be a single folder name, e.g. metal-10mm-01")
    path = args.project_root / ".runtime/head-calibration" / args.session
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


class Camera:
    def __init__(self, topic):
        import rclpy
        from rclpy.qos import qos_profile_sensor_data
        from sensor_msgs.msg import CompressedImage
        self.rclpy = rclpy
        rclpy.init()
        self.node = rclpy.create_node("head_fisheye_calibration")
        self.latest = None
        self.sequence = 0
        self.sub = self.node.create_subscription(CompressedImage, topic, self.receive,
                                                  qos_profile_sensor_data)

    def receive(self, msg):
        self.latest = (msg, time.time_ns(), time.monotonic())
        self.sequence += 1

    def frame(self, timeout):
        previous = self.sequence
        deadline = time.monotonic() + timeout
        while self.sequence == previous and time.monotonic() < deadline:
            self.rclpy.spin_once(self.node, timeout_sec=0.1)
        if self.sequence == previous:
            raise TimeoutError("No new image. Check camera publisher and ROS_DOMAIN_ID.")
        msg, received_ns, received_monotonic = self.latest
        image = cv2.imdecode(np.frombuffer(msg.data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Camera JPEG decode failed")
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        return image, bytes(msg.data), {"message_stamp_ns": stamp_ns,
                                       "received_unix_ns": received_ns,
                                       "received_monotonic": received_monotonic}

    def close(self):
        self.node.destroy_node()
        self.rclpy.shutdown()


def check_shape(image, config):
    if list(image.shape[1::-1]) != config["camera"]["sbs_size"]:
        raise ValueError(f"Expected SBS {config['camera']['sbs_size']}, got {image.shape[1::-1]}")


def probe(args, config):
    path = session_path(args, True) / "probe"
    path.mkdir(exist_ok=True)
    camera = Camera(config["camera"]["topic"])
    try:
        image, jpeg, stamp = camera.frame(args.timeout)
    finally:
        camera.close()
    check_shape(image, config)
    (path / "sbs.jpg").write_bytes(jpeg)
    checks = {}
    views = []
    for name, half in zip(("source-first", "source-second"), np.split(image, 2, axis=1)):
        corners = detect(half, config)
        checks[name] = {"corners": len(corners) if corners is not None else 0,
                        "mean_gray": float(cv2.cvtColor(half, cv2.COLOR_BGR2GRAY).mean())}
        save_image(path / f"{name}.png", half)
        views.append(annotated(half, corners, config, name))
    save_image(path / "corners.jpg", np.hstack(views))
    result = {"sbs_size": config["camera"]["sbs_size"], "board": config["board"],
              "ros_domain_id": os.environ.get("ROS_DOMAIN_ID", "0"),
              "timestamp_note": "Publisher timestamp is not a hardware exposure timestamp.",
              "stamp": stamp, "detection": checks,
              "eye_order": "unverified; identify physical lenses before capture"}
    write_json(path / "probe.json", result)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Probe images: {path}")


def capture(args, config):
    path = session_path(args, True)
    meta_file = path / "session.json"
    metadata = {"schema_version": 1, "config": config, "source_order": args.source_order,
                "eye_order_basis": "operator-specified; verify by occluding one physical lens",
                "timestamp_note": "Host publication time, not hardware exposure time; capture static poses.",
                "created_utc": datetime.now(timezone.utc).isoformat()}
    if meta_file.exists():
        old = read_json(meta_file)
        if old["config"] != config or old["source_order"] != args.source_order:
            raise ValueError("Session configuration/eye order differs. Use a new session name.")
    else:
        write_json(meta_file, metadata)
    subset = path / args.split
    subset.mkdir(exist_ok=True)
    manifest = subset / "pairs.jsonl"
    records = [json.loads(line) for line in manifest.read_text().splitlines()] if manifest.exists() else []
    number = max((int(record["id"]) for record in records), default=0) + 1
    saved = 0
    started = time.monotonic()
    last_attempt = 0.0
    previous_corners = None
    last_saved_corners = None
    camera = Camera(config["camera"]["topic"])
    print(f"Saving {args.split} pairs to {subset}", flush=True)
    print("Board must be stationary. Enter = attempt save; q + Enter = stop."
          if not args.auto else "AUTO: hold each pose still; near-identical poses are skipped.", flush=True)
    try:
        while not args.count or saved < args.count:
            if args.duration and time.monotonic() - started >= args.duration:
                break
            if not args.auto:
                if not select.select([sys.stdin], [], [], 0.1)[0]:
                    camera.rclpy.spin_once(camera.node, timeout_sec=0.05)
                    continue
                command = sys.stdin.readline()
                if not command or command.strip().lower() == "q":
                    break
            elif time.monotonic() - last_attempt < args.interval:
                camera.rclpy.spin_once(camera.node, timeout_sec=0.05)
                continue
            last_attempt = time.monotonic()
            image, jpeg, stamp = camera.frame(args.timeout)
            check_shape(image, config)
            left, right = split_image(image, args.source_order)
            left_c, right_c = detect(left, config), detect(right, config)
            save_image(subset / "latest-corners.jpg", np.hstack([
                annotated(left, left_c, config, "logical left"),
                annotated(right, right_c, config, "logical right")]))
            if left_c is None or right_c is None:
                previous_corners = None
                print("SKIP: both eyes must detect all configured corners. See latest-corners.jpg.", flush=True)
                continue
            joined = np.concatenate([left_c, right_c])
            if args.auto:
                movement = float("inf") if previous_corners is None else float(
                    np.max(np.linalg.norm(joined - previous_corners, axis=2)))
                previous_corners = joined
                if movement > 2.0:
                    print("WAIT: hold the board still for the next check.", flush=True)
                    continue
                if last_saved_corners is not None and np.median(
                        np.linalg.norm(joined - last_saved_corners, axis=2)) < 8.0:
                    print("WAIT: change board position, tilt or distance.", flush=True)
                    continue
            # Never overwrite an existing pair, including an interrupted write.
            while (subset / "sbs" / f"{number:04d}.jpg").exists():
                number += 1
            pair_id = f"{number:04d}"
            (subset / "sbs").mkdir(exist_ok=True)
            (subset / "sbs" / f"{pair_id}.jpg").write_bytes(jpeg)
            for side, half in (("left", left), ("right", right)):
                save_image(subset / side / f"{pair_id}.png", half)
            record = {"id": pair_id, **stamp,
                      "left": f"left/{pair_id}.png", "right": f"right/{pair_id}.png"}
            with manifest.open("a") as stream:
                stream.write(json.dumps(record) + "\n")
            last_saved_corners = joined
            saved += 1
            number += 1
            print(f"SAVED {pair_id}, {saved} new pairs. Change pose before the next capture.", flush=True)
    finally:
        camera.close()
    print(f"Finished: {saved} new pairs. Dataset: {path}")


def load_pairs(path, split, config, excluded=()):
    subset = path / split
    manifest = subset / "pairs.jsonl"
    if not manifest.exists():
        raise ValueError(f"No captured {split} pairs: {manifest}")
    used, rejected = [], []
    for line in manifest.read_text().splitlines():
        record = json.loads(line)
        if record["id"] in excluded:
            rejected.append({"id": record["id"], "reason": "operator exclusion"})
            continue
        points = []
        for side in ("left", "right"):
            image = cv2.imread(str(subset / record[side]))
            expected = [config["camera"]["sbs_size"][0] // 2, config["camera"]["sbs_size"][1]]
            if image is None or list(image.shape[1::-1]) != expected:
                raise ValueError(f"Missing or wrong-size image: {subset / record[side]}")
            points.append(detect(image, config))
        if any(point is None for point in points):
            rejected.append({"id": record["id"], "reason": "incomplete corner detection"})
        else:
            used.append((record, points[0], points[1]))
    return used, rejected


def rms_points(predicted, observed):
    delta = predicted.reshape(-1, 2) - observed.reshape(-1, 2)
    return float(np.sqrt(np.mean(np.sum(delta * delta, axis=1))))


def solve(args, _config):
    path = session_path(args)
    metadata = read_json(path / "session.json")
    config = metadata["config"]
    pairs, rejected = load_pairs(path, "train", config, args.exclude)
    if len(pairs) < args.min_pairs:
        raise ValueError(f"Need at least {args.min_pairs} usable training pairs, found {len(pairs)}")
    obj = object_points(config)
    objects = [obj.copy() for _ in pairs]
    size = (config["camera"]["sbs_size"][0] // 2, config["camera"]["sbs_size"][1])
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_COUNT, 200, 1e-8)
    flags = cv2.fisheye.CALIB_RECOMPUTE_EXTRINSIC | cv2.fisheye.CALIB_FIX_SKEW
    values = []
    per_view = {}
    for eye, position in (("left", 1), ("right", 2)):
        # OpenCV 4.5.x stereo internals require matching 1xN point layouts.
        points = [pair[position].reshape(1, -1, 2) for pair in pairs]
        rms, K, D, rv, tv = cv2.fisheye.calibrate(objects, points, size,
                                                np.zeros((3, 3)), np.zeros((4, 1)),
                                                flags=flags, criteria=criteria)
        if not np.isfinite(K).all() or not np.isfinite(D).all() or min(K[0, 0], K[1, 1]) <= 0:
            raise ValueError(f"Invalid {eye} intrinsics")
        per_view[eye] = [rms_points(cv2.fisheye.projectPoints(obj, r, t, K, D)[0], p)
                         for r, t, p in zip(rv, tv, points)]
        values.append((rms, K, D))
    rms_l, K1, D1 = values[0]
    rms_r, K2, D2 = values[1]
    result = cv2.fisheye.stereoCalibrate(objects, [p[1].reshape(1, -1, 2) for p in pairs],
                                        [p[2].reshape(1, -1, 2) for p in pairs],
                                        K1, D1, K2, D2, size,
                                        flags=cv2.fisheye.CALIB_FIX_INTRINSIC, criteria=criteria)
    stereo_rms, _, _, _, _, R, T = result[:7]
    if not np.isfinite(R).all() or not np.isfinite(T).all() or np.linalg.norm(T) < 1e-6:
        raise ValueError("Invalid stereo extrinsics")
    R1, R2, _, _, _ = cv2.fisheye.stereoRectify(
        K1, D1, K2, D2, size, R, T, flags=cv2.fisheye.CALIB_ZERO_DISPARITY,
        newImageSize=tuple(config["output"]["eye_size"]))
    # Specify the virtual perspective camera explicitly. An unconstrained automatic
    # FOV can collapse to a near-zero focal length when outer lens regions are underfit.
    width, height = config["output"]["eye_size"]
    fov = config["output"]["perspective_horizontal_fov_deg"]
    if not 10 < fov < 170:
        raise ValueError("Perspective horizontal FOV must lie between 10 and 170 degrees")
    focal = width / (2 * np.tan(np.deg2rad(fov) / 2))
    cx, cy = (width - 1) / 2, (height - 1) / 2
    rectified_translation = R2 @ T
    tx = float(rectified_translation[0, 0])
    if abs(tx) < 1e-6 or np.linalg.norm(rectified_translation[1:]) > abs(tx) * .01:
        raise ValueError("This workflow requires a horizontal rectified stereo baseline")
    P1 = np.array([[focal, 0., cx, 0.], [0., focal, cy, 0.], [0., 0., 1., 0.]])
    P2 = P1.copy()
    P2[0, 3] = focal * tx
    Q = np.array([[1., 0., 0., -cx], [0., 1., 0., -cy],
                  [0., 0., 0., focal], [0., 0., -1. / tx, 0.]])
    matrices = dict(K1=K1, D1=D1, K2=K2, D2=D2, R=R, T=T, R1=R1, R2=R2, P1=P1, P2=P2, Q=Q)
    calibration = {"schema_version": 1, "model": "opencv_fisheye", "units": "m",
                   "extrinsics_convention": "X_right = R @ X_left + T",
                   "pixel_origin": "OpenCV zero-based pixel centers",
                   "source_order": metadata["source_order"], "config": config,
                   "created_utc": datetime.now(timezone.utc).isoformat(),
                   "opencv_version": cv2.__version__,
                   "training_ids": [p[0]["id"] for p in pairs], "excluded": rejected,
                   "rms_px": {"left": rms_l, "right": rms_r, "stereo": stereo_rms},
                   "baseline_m": float(np.linalg.norm(T)),
                   "per_view_rms_px": [{"id": pair[0]["id"], "left": per_view["left"][i],
                                        "right": per_view["right"][i]} for i, pair in enumerate(pairs)],
                   "status": "requires independent validation and physical eye-order/baseline checks",
                   **{key: value.tolist() for key, value in matrices.items()}}
    calibration["corner_coverage"] = {}
    calibration["monotonic_half_fov_deg"] = {}
    for name, position in (("left", 1), ("right", 2)):
        points = np.concatenate([pair[position] for pair in pairs]).reshape(-1, 2)
        calibration["corner_coverage"][name] = {
            "min_xy_px": points.min(axis=0).tolist(), "max_xy_px": points.max(axis=0).tolist(),
            "convex_hull_fraction": float(cv2.contourArea(cv2.convexHull(points.astype(np.float32)))
                                           / (size[0] * size[1]))}
        K, D = (K1, D1) if name == "left" else (K2, D2)
        normalized = cv2.fisheye.undistortPoints(points.reshape(-1, 1, 2), K, D).reshape(-1, 2)
        observed_angle = float(np.rad2deg(np.arctan(np.linalg.norm(normalized, axis=1))).max())
        calibration["corner_coverage"][name]["max_observed_angle_deg"] = observed_angle
        theta = np.linspace(0., np.pi / 2, 4097)
        k = D.ravel()
        derivative = 1 + 3*k[0]*theta**2 + 5*k[1]*theta**4 + 7*k[2]*theta**6 + 9*k[3]*theta**8
        invalid = np.flatnonzero(~np.isfinite(derivative) | (derivative <= 0))
        limit = theta[max(int(invalid[0]) - 1, 0)] if len(invalid) else theta[-1]
        calibration["monotonic_half_fov_deg"][name] = float(np.rad2deg(limit))
    write_json(path / "calibration.json", calibration)
    print(json.dumps({"usable_pairs": len(pairs), "rms_px": calibration["rms_px"],
                      "baseline_m": calibration["baseline_m"]}, indent=2))
    print(f"Result: {path / 'calibration.json'}; run validate before deployment.")


def calibration_digest(path):
    return hashlib.sha256((path / "calibration.json").read_bytes()).hexdigest()


def validated_parameters(path):
    calibration, matrices = parameters(path)
    report = read_json(path / "validation-report.json")
    if not report.get("numeric_checks_passed") or report.get("calibration_sha256") != calibration_digest(path):
        raise ValueError("Run validate successfully on the current calibration before proceeding.")
    if calibration.get("profile") == "immersive-equirectangular-v1":
        if report.get("profile") != calibration["profile"]:
            raise ValueError("Run immersive validation on the current calibration.")
        refinement = calibration["refinement"]
        source_name = refinement["source_session"]
        if Path(source_name).name != source_name or source_name in (".", ".."):
            raise ValueError("Invalid source session")
        source = path.parent / source_name
        if (hashlib.sha256((source / "train/pairs.jsonl").read_bytes()).hexdigest()
                != refinement["training_manifest_sha256"] or
            hashlib.sha256((source / "validation/pairs.jsonl").read_bytes()).hexdigest()
                != report["validation_manifest_sha256"]):
            raise ValueError("Immersive calibration inputs changed; solve/validate again.")
    return calibration, matrices


def parameters(path):
    result = read_json(path / "calibration.json")
    if result["model"] != "opencv_fisheye":
        raise ValueError("Only OpenCV fisheye parameters are supported")
    keys = ("K1", "D1", "K2", "D2", "R", "T", "R1", "R2", "P1", "P2", "Q")
    return result, {key: np.array(result[key], np.float64) for key in keys}


def perspective_maps(calibration, matrices):
    size = tuple(calibration["config"]["output"]["eye_size"])
    maps = []
    y, x = np.indices((size[1], size[0]), dtype=np.float64)
    for eye, name in ((1, "left"), (2, "right")):
        P = matrices[f"P{eye}"]
        rays = np.stack([(x - P[0, 2]) / P[0, 0], (y - P[1, 2]) / P[1, 1],
                         np.ones_like(x)], axis=-1).reshape(-1, 3)
        original = rays @ matrices[f"R{eye}"]
        angle = np.rad2deg(np.arctan2(np.linalg.norm(original[:, :2], axis=1), original[:, 2]))
        valid = (angle <= calibration["monotonic_half_fov_deg"][name]).reshape(size[1], size[0])
        mx, my = cv2.fisheye.initUndistortRectifyMap(matrices[f"K{eye}"], matrices[f"D{eye}"],
                                                   matrices[f"R{eye}"], P, size, cv2.CV_32FC1)
        mx[~valid], my[~valid] = -1, -1
        maps.append((mx, my))
    return maps


def validate(args, _config):
    path = session_path(args)
    calibration, m = parameters(path)
    config = calibration["config"]
    pairs, rejected = load_pairs(path, "validation", config)
    if not pairs:
        raise ValueError("No usable independent validation pairs")
    obj = object_points(config)
    size = config["output"]["eye_size"]
    maps = perspective_maps(calibration, m)
    vertical = []
    rows = []
    for record, left, right in pairs:
        rectified = [cv2.fisheye.undistortPoints(p, m[f"K{i}"], m[f"D{i}"],
                                               R=m[f"R{i}"], P=m[f"P{i}"]).reshape(-1, 2)
                     for i, p in ((1, left), (2, right))]
        valid = np.ones(len(left), bool)
        for points in rectified:
            valid &= np.isfinite(points).all(axis=1)
            valid &= (points[:, 0] >= 0) & (points[:, 0] < size[0])
            valid &= (points[:, 1] >= 0) & (points[:, 1] < size[1])
        differences = np.abs(rectified[0][valid, 1] - rectified[1][valid, 1])
        vertical.extend(differences.tolist())
        normalized = cv2.fisheye.undistortPoints(left, m["K1"], m["D1"])
        ok, rv, tv = cv2.solvePnP(obj.reshape(-1, 3), normalized, np.eye(3), None)
        if not ok:
            raise ValueError(f"Validation pose failed: {record['id']}")
        rotation = cv2.Rodrigues(rv)[0]
        rv_right = cv2.Rodrigues(m["R"] @ rotation)[0]
        tv_right = m["R"] @ tv + m["T"]
        pred_l = cv2.fisheye.projectPoints(obj, rv, tv, m["K1"], m["D1"])[0]
        pred_r = cv2.fisheye.projectPoints(obj, rv_right, tv_right, m["K2"], m["D2"])[0]
        rows.append({"id": record["id"], "visible_corners": int(valid.sum()),
                     "total_corners": len(left),
                     "median_vertical_px": float(np.median(differences)) if len(differences) else None,
                     "left_reprojection_rms_px": rms_points(pred_l, left),
                     "right_prediction_from_left_pose_rms_px": rms_points(pred_r, right)})
        images = [cv2.imread(str(path / "validation" / record[side])) for side in ("left", "right")]
        output = np.hstack([cv2.remap(image, mx, my, cv2.INTER_LINEAR)
                            for image, (mx, my) in zip(images, maps)])
        for y in range(0, size[1], 60):
            cv2.line(output, (0, y), (output.shape[1] - 1, y), (0, 255, 0), 1)
        save_image(path / "validation-results" / f"{record['id']}-rectified.jpg", output)
    median = float(np.median(vertical)) if vertical else None
    p95 = float(np.percentile(vertical, 95)) if vertical else None
    crossview_p95 = float(np.percentile([row["right_prediction_from_left_pose_rms_px"] for row in rows], 95))
    limits = config["validation"]
    checks = bool(median is not None and median <= limits["median_vertical_px"]
                  and p95 <= limits["p95_vertical_px"]
                  and len(pairs) >= limits["minimum_pairs"]
                  and crossview_p95 <= limits["p95_crossview_rms_px"]
                  and all(row["visible_corners"] >= limits["minimum_visible_corners"] for row in rows))
    report = {"calibration_sha256": calibration_digest(path),
              "validation_pairs": len(pairs), "rejected": rejected,
              "evaluated_corners": len(vertical), "median_vertical_px": median,
              "p95_vertical_px": p95, "criteria": limits, "numeric_checks_passed": checks,
              "p95_crossview_rms_px": crossview_p95,
              "manual_checks_required": ["physical eye order and baseline", "edge coverage and residuals",
                                          "parameter stability", "VR playback after integration"],
              "per_pair": rows}
    write_json(path / "validation-report.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "per_pair"}, indent=2))
    print(f"Report and rectified previews: {path}")
    return 0 if checks else 2


def export_maps(args, _config):
    path = session_path(args)
    calibration, m = validated_parameters(path)
    if calibration.get("profile") == "immersive-equirectangular-v1" and args.view != "equirectangular":
        raise ValueError("Immersive candidate is approved only for equirectangular export.")
    config = calibration["config"]
    width, height = config["output"]["eye_size"]
    src_width = config["camera"]["sbs_size"][0] // 2
    src_height = config["camera"]["sbs_size"][1]
    folder = path / "maps"
    folder.mkdir(exist_ok=True)
    exported = {}
    for view in (["perspective", "equirectangular"] if args.view == "both" else [args.view]):
        if view == "perspective":
            maps = perspective_maps(calibration, m)
        else:
            hfov, vfov = np.deg2rad(config["output"]["equirectangular_fov_deg"])
            longitude, latitude = np.meshgrid(((np.arange(width) + .5) / width - .5) * hfov,
                                              (.5 - (np.arange(height) + .5) / height) * vfov)
            rays = np.stack([np.cos(latitude) * np.sin(longitude), -np.sin(latitude),
                             np.cos(latitude) * np.cos(longitude)], axis=-1).reshape(-1, 3)
            maps = []
            for eye in (1, 2):
                # R_i takes original camera rays to rectified rays; inverse is R_i.T.
                original = rays @ m[f"R{eye}"]
                projected = cv2.fisheye.projectPoints(original.reshape(-1, 1, 3), np.zeros(3),
                                                      np.zeros(3), m[f"K{eye}"], m[f"D{eye}"])[0]
                xy = projected.reshape(height, width, 2).astype(np.float32)
                angle = np.rad2deg(np.arctan2(np.linalg.norm(original[:, :2], axis=1), original[:, 2]))
                name = "left" if eye == 1 else "right"
                invalid = (original[:, 2] <= 1e-8) | (angle > calibration["monotonic_half_fov_deg"][name])
                xy[invalid.reshape(height, width)] = -1
                maps.append((xy[:, :, 0].copy(), xy[:, :, 1].copy()))
        map_x = np.full((height, width * 2), -1, np.float32)
        map_y = np.full_like(map_x, -1)
        for index, (mx, my) in enumerate(maps):
            valid = np.isfinite(mx) & np.isfinite(my) & (mx >= 0) & (mx < src_width - 1)
            valid &= (my >= 0) & (my < src_height - 1)
            source_index = 1 - index if calibration["source_order"] == "right-left" else index
            map_x[:, index * width:(index + 1) * width] = np.where(valid, mx + source_index * src_width, -1)
            map_y[:, index * width:(index + 1) * width] = np.where(valid, my, -1)
        fs = cv2.FileStorage(str(folder / f"{view}.yml.gz"), cv2.FILE_STORAGE_WRITE)
        if not fs.isOpened():
            raise RuntimeError("Could not open map output")
        fs.write("map_x", map_x)
        fs.write("map_y", map_y)
        fs.write("input_width", src_width * 2)
        fs.write("input_height", src_height)
        fs.write("output_width", width * 2)
        fs.write("output_height", height)
        fs.write("view", view)
        fs.write("output_eye_order", "left-right")
        fs.write("calibration_sha256", calibration_digest(path))
        fs.release()
        exported[view] = hashlib.sha256((folder / f"{view}.yml.gz").read_bytes()).hexdigest()
        save_image(folder / f"{view}-valid.png", ((map_x >= 0) * 255).astype(np.uint8))
        print(f"Exported {view}: {folder / (view + '.yml.gz')}, valid={np.mean(map_x >= 0):.3f}")
    write_json(folder / "manifest.json", {
        "calibration_sha256": calibration_digest(path), "map_sha256": exported,
        "model": calibration["model"], "source_order": calibration["source_order"],
        "monotonic_half_fov_deg": calibration["monotonic_half_fov_deg"],
        "corner_coverage": calibration["corner_coverage"],
        "output_eye_order": "left-right", "config": config,
        "note": "Offline exports only; current VR node does not yet load these files. Validate before integration."})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Check installed dependencies; does not open camera")
    for command in ("probe", "capture", "solve", "validate", "export-maps"):
        child = sub.add_parser(command)
        child.add_argument("--session", required=True, help="Batch folder name under .runtime/head-calibration")
        if command in ("probe", "capture"):
            child.add_argument("--timeout", type=float, default=10.0)
        if command == "capture":
            child.add_argument("--source-order", required=True, choices=("right-left", "left-right"),
                               help="Physical eye order in the raw SBS; verify by occluding one lens first")
            child.add_argument("--split", choices=("train", "validation"), default="train")
            child.add_argument("--count", type=int, default=0, help="New accepted pairs; 0 means unlimited")
            child.add_argument("--auto", action="store_true")
            child.add_argument("--interval", type=float, default=1.0)
            child.add_argument("--duration", type=float, default=0.0)
        elif command == "solve":
            child.add_argument("--min-pairs", type=int, default=20)
            child.add_argument("--exclude", nargs="*", default=[])
        elif command == "export-maps":
            child.add_argument("--view", choices=("both", "perspective", "equirectangular"), default="both")
    args = parser.parse_args()
    args.project_root = args.project_root.resolve()
    config_path = args.config or args.project_root / "openflex_ws/src/openflex_head/openarmx_head_visio_h264/config/checkerboard_10x9_10mm.example.yaml"
    config = yaml.safe_load(config_path.read_text())
    if args.command == "check":
        import rclpy
        from sensor_msgs.msg import CompressedImage
        del rclpy, CompressedImage
        print(json.dumps({"python": sys.version.split()[0], "opencv": cv2.__version__,
                          "numpy": np.__version__, "yaml": yaml.__version__,
                          "ros_domain_id": os.environ.get("ROS_DOMAIN_ID", "0"),
                          "python_no_user_site": sys.flags.no_user_site,
                          "board": config["board"], "camera": config["camera"]}, indent=2))
        return 0
    cv2.setNumThreads(2)
    if args.command == "capture" and (args.count < 0 or args.interval <= 0 or args.duration < 0):
        raise ValueError("Count/duration must be non-negative; interval must be positive")
    return {"probe": probe, "capture": capture, "solve": solve,
            "validate": validate, "export-maps": export_maps}[args.command](args, config) or 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Stopped. Previously saved pairs are retained.", file=sys.stderr)
        sys.exit(130)
    except (ValueError, OSError, TimeoutError, cv2.error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
