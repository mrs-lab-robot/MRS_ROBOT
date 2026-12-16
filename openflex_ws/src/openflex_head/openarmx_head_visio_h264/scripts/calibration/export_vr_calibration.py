#!/usr/bin/env python3
"""Export offline stereo/hand-eye candidates as portable YAML and map files."""
import argparse
import copy
from pathlib import Path
import shutil

import yaml

from head_fisheye_calibration import calibration_digest, read_json, validated_parameters
from head_handeye_calibration import digest, eye_matrices, folder, inverse, rigid
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--stereo-session", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--profiles-dir", type=Path, help="Existing candidate YAML directory")
    source.add_argument("--handeye-session", help="Solved offline hand-eye session")
    args = parser.parse_args()
    root = args.project_root.resolve() / ".runtime/head-calibration"
    stereo = folder(root, args.stereo_session)
    calibration, matrices = validated_parameters(stereo)
    cid = calibration_digest(stereo)
    output = folder(root / "exports", args.stereo_session)
    manifest = read_json(stereo / "maps/manifest.json")
    if manifest["calibration_sha256"] != cid:
        raise ValueError("Map manifest does not match stereo calibration")
    maps = {}
    for view, expected in manifest["map_sha256"].items():
        filename = folder(stereo / "maps", view + ".yml.gz")
        if digest(filename) != expected:
            raise ValueError(f"Map digest mismatch: {filename}")
        maps[view] = (filename, expected)
    if not maps:
        raise ValueError("Export stereo maps before exporting the VR configuration")

    if args.profiles_dir:
        candidates = [(p.stem, yaml.safe_load(p.read_text()))
                      for p in sorted(args.profiles_dir.glob("*.yaml"))]
        if not candidates:
            raise ValueError("No candidate YAML files found")
    else:
        session = folder(stereo / "handeye", args.handeye_session)
        solution = read_json(session / "handeye.json")
        if (solution["calibration_sha256"] != cid or
                solution["training_manifest_sha256"] != digest(session / "train/pairs.jsonl")):
            raise ValueError("Hand-eye inputs changed; solve again")
        x = np.asarray(solution["head_from_left_cv"])
        eyes = eye_matrices(x, matrices)
        validation = read_json(session / "handeye-validation.json")
        if (validation["handeye_sha256"] != digest(session / "handeye.json") or
                validation["validation_manifest_sha256"] != digest(session / "validation/pairs.jsonl")):
            raise ValueError("Hand-eye inputs changed; validate again")
        candidates = [(args.handeye_session, {
            "profile_id": args.handeye_session, "method": solution["method"],
            "urdf_sha256": solution["urdf_sha256"],
            "training_ids": solution["training_ids"], "validation": validation,
            "head_from_left_cv": x.tolist(),
            "head_from_right_cv": (x @ inverse(rigid(matrices["R"], matrices["T"]))).tolist(),
            "registration": {"videoCalibrationId": cid, "headLink": solution["head_link"],
                             "requiredJoints": [], "maxJointGapMs": 100,
                             "leftHeadFromRectifiedEyeGL": eyes["left"].ravel().tolist(),
                             "rightHeadFromRectifiedEyeGL": eyes["right"].ravel().tolist()},
        })]

    for name, candidate in candidates:
        config = copy.deepcopy(candidate)
        registration = config["registration"]
        if registration["videoCalibrationId"] != cid:
            raise ValueError(f"Candidate {name} belongs to another stereo calibration")
        for side in ("left", "right"):
            matrix = np.asarray(registration[f"{side}HeadFromRectifiedEyeGL"]).reshape(4, 4)
            if not np.allclose(matrix, rigid(matrix[:3, :3], matrix[:3, 3])):
                raise ValueError(f"Invalid {side} rigid matrix in {name}")
        config["status"] = "OFFLINE_CANDIDATE_NOT_DEPLOYED"
        registration["enabled"] = False
        registration["timestampClock"] = "unverified"
        registration.pop("experimentalPreview", None)
        if "previewVariant" in registration:
            config["method"] = registration.pop("previewVariant")
        config["schema_version"] = 1
        config["units"] = {"translation": "metres", "axisDisplacementMm": "millimetres",
                           "axisTiltDeg": "degrees", "matrix_order": "row-major"}
        config["stereo"] = {key: calibration[key] for key in (
            "model", "source_order", "baseline_m", "extrinsics_convention", "pixel_origin",
            "K1", "D1", "K2", "D2", "R", "T", "R1", "R2", "P1", "P2", "Q")}
        config["stereo"]["input_sbs_size"] = calibration["config"]["camera"]["sbs_size"]
        config["stereo"]["output"] = calibration["config"]["output"]
        config["stereo"]["calibration_sha256"] = cid
        config["maps"] = {view: {"path": "maps/" + p.name, "sha256": sha}
                          for view, (p, sha) in maps.items()}
        config["note"] = ("Offline result only. Map paths are relative to this YAML. "
                          "Axis corrections are calibration data, not URDF edits. "
                          "No runtime settings, ports or robot commands are applied.")
        output.mkdir(parents=True, exist_ok=True)
        target = folder(output, name + ".yaml")
        target.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        print(target)
    (output / "maps").mkdir(exist_ok=True)
    for filename, _ in maps.values():
        shutil.copy2(filename, output / "maps" / filename.name)


if __name__ == "__main__":
    main()
