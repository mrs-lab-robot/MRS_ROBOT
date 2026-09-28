#!/usr/bin/env python3
"""Run OpenFlex policy inference through LeRobot's record loop.

This wrapper intentionally delegates to `lerobot-record --policy.path`. The
record loop owns policy loading, preprocess/postprocess, normalization, and
mapping the policy action tensor back into the robot action dictionary.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path

import yaml


def _find_workspace_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "src" / "openflex_vla" / "lerobot_scripts" / "lerobot_record_openflex.py").is_file():
            return candidate
    raise RuntimeError(f"Could not find OpenFlex workspace root from {start}")


def _env_with_openflex_paths(workspace_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    openflex_vla_src = workspace_root / "src" / "openflex_vla"
    paths = [
        openflex_vla_src / "lerobot_robot_openflex_follower_ros2",
        openflex_vla_src / "lerobot_teleoperator_openflex_leader_ros2",
        openflex_vla_src / "openarmx_lerobot",
    ]
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = ":".join(str(p) for p in paths) + (f":{existing}" if existing else "")
    env.setdefault("OPENFLEX_DISABLED_CAMERAS", "")
    env.setdefault("OPENFLEX_CAMERA_WARMUP", "2")
    return env


def _hf_lerobot_home() -> Path:
    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")).expanduser()
    return Path(os.environ.get("HF_LEROBOT_HOME", hf_home / "lerobot")).expanduser()


def _dataset_path(repo_id: str) -> Path | None:
    repo_id = repo_id.strip()
    if not repo_id:
        return None
    path = Path(repo_id).expanduser()
    if path.is_absolute() or repo_id.startswith("."):
        return path
    return _hf_lerobot_home() / repo_id


def _timestamped_repo_id(repo_id: str, suffix: str = "") -> str:
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    if "/" in repo_id and not Path(repo_id).is_absolute():
        namespace, name = repo_id.rsplit("/", 1)
        return f"{namespace}/{name}_{timestamp}{suffix}"
    return f"{repo_id}_{timestamp}{suffix}"


def _resolve_available_dataset_repo_id(repo_id: str) -> str:
    dataset_path = _dataset_path(repo_id)
    if dataset_path is None or not dataset_path.exists():
        return repo_id

    for index in range(1000):
        suffix = "" if index == 0 else f"_{index}"
        candidate = _timestamped_repo_id(repo_id, suffix=suffix)
        candidate_path = _dataset_path(candidate)
        if candidate_path is not None and not candidate_path.exists():
            break
    else:
        raise RuntimeError(f"Could not find an available timestamped dataset repo id for {repo_id!r}")

    print(
        "Requested eval dataset already exists; using a timestamped repo id instead:",
        file=sys.stderr,
    )
    print(f"  requested: {repo_id}", file=sys.stderr)
    print(f"  existing:  {dataset_path}", file=sys.stderr)
    print(f"  selected:  {candidate}", file=sys.stderr)
    return candidate


def _resolve_model_path(value: str) -> Path:
    """Accept a pretrained_model directory, checkpoint directory, or outputs root."""
    path = Path(value).expanduser()
    if not path.is_dir():
        raise FileNotFoundError(f"Model path does not exist: {path}")
    if (path / "config.json").is_file():
        return path
    candidates = [item.parent for item in path.glob("**/pretrained_model/config.json")]
    if not candidates:
        raise FileNotFoundError(
            f"No checkpoint/pretrained_model/config.json found below {path}"
        )
    return max(candidates, key=lambda item: item.stat().st_mtime_ns)


def _load_checkpoint_features(model_path: Path) -> tuple[dict, set[str], set[str], set[str]]:
    try:
        with (model_path / "config.json").open(encoding="utf-8") as stream:
            config = json.load(stream)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read checkpoint config: {model_path / 'config.json'}") from exc
    features = config.get("input_features")
    if not isinstance(features, dict):
        raise ValueError("Checkpoint config.json has no input_features mapping")
    camera_names = {
        name.removeprefix("observation.images.")
        for name in features
        if name.startswith("observation.images.")
    }
    tactile_names = {
        name.removeprefix("observation.tactile.")
        for name in features
        if name.startswith("observation.tactile.")
    }
    return config, set(features), camera_names, tactile_names


def _write_auto_configs(model_path: Path, workspace_root: Path, fps: int) -> tuple[str, str, str | None]:
    """Materialize runtime configs from the checkpoint's feature contract."""
    _config, feature_names, camera_names, tactile_names = _load_checkpoint_features(model_path)
    if not camera_names:
        raise ValueError("Checkpoint contains no observation.images.* features")
    known_cameras = {"right_wrist", "left_wrist", "head", "base"}
    unknown_cameras = camera_names - known_cameras
    if unknown_cameras:
        raise ValueError(f"Unsupported checkpoint camera features: {sorted(unknown_cameras)}")
    schema_source = workspace_root / "src" / "openflex_vla" / "config" / "schemas" / "chassis_lio_act_vel_base.yaml"
    camera_source = workspace_root / "src" / "openflex_vla" / "config" / "cameras" / "cameras_config.yaml"
    if not schema_source.is_file() or not camera_source.is_file():
        raise FileNotFoundError("OpenFlex default schema/camera config is missing")
    with schema_source.open(encoding="utf-8") as stream:
        schema = yaml.safe_load(stream) or {}
    for name, camera in (schema.get("observations", {}).get("cameras", {}) or {}).items():
        if isinstance(camera, dict):
            camera["enabled"] = name in camera_names
    temp_dir = Path(tempfile.mkdtemp(prefix="openflex_infer_config_"))
    schema_path = temp_dir / "schema.yaml"
    camera_path = temp_dir / "cameras.yaml"
    schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with camera_source.open(encoding="utf-8") as stream:
        cameras = yaml.safe_load(stream) or {}
    cameras.setdefault("defaults", {})["fps"] = int(fps)
    for camera in (cameras.get("cameras", {}) or {}).values():
        if isinstance(camera, dict):
            camera["launch_fps"] = int(fps)
    camera_path.write_text(yaml.safe_dump(cameras, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tactile_path = None
    if tactile_names:
        tactile_source = workspace_root / "src" / "openflex_vla" / "config" / "tactile" / "tactile_4pad.yaml"
        if not tactile_source.is_file():
            raise FileNotFoundError("Checkpoint uses tactile inputs but tactile_4pad.yaml is missing")
        with tactile_source.open(encoding="utf-8") as stream:
            tactile = yaml.safe_load(stream) or {}
        sensors = tactile.get("sensors", {})
        unknown_tactile = tactile_names - set(sensors)
        if unknown_tactile:
            raise ValueError(f"Unsupported checkpoint tactile features: {sorted(unknown_tactile)}")
        for name, sensor in sensors.items():
            if isinstance(sensor, dict):
                sensor["enabled"] = name in tactile_names
        tactile_file = temp_dir / "tactile.yaml"
        tactile_file.write_text(yaml.safe_dump(tactile, allow_unicode=True, sort_keys=False), encoding="utf-8")
        tactile_path = str(tactile_file)
    return str(schema_path), str(camera_path), tactile_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run OpenFlex policy inference safely")
    parser.add_argument("--model_path", required=True, help="Checkpoint, job output, or outputs root")
    parser.add_argument(
        "--schema_config",
        default="auto",
        help=(
            "OpenFlex schema YAML, or auto to derive it from checkpoint input features."
        ),
    )
    parser.add_argument(
        "--camera_config",
        default="auto",
        help=(
            "OpenFlex camera YAML, or auto to derive it from checkpoint input features."
        ),
    )
    parser.add_argument("--dataset_repo_id", default="local/eval_openflex_policy")
    parser.add_argument("--task", default="OpenFlex policy deployment")
    parser.add_argument("--run_name", default="", help="Human-readable name for this inference run.")
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--episode_time_s", type=float, default=120.0)
    parser.add_argument("--num_episodes", type=int, default=1)
    parser.add_argument("--odom_topic", default="/fastlio2/lio_odom")
    parser.add_argument("--enable_head", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--enable_lift", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--enable_base", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument(
        "--push_to_hub",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Whether the temporary eval dataset should be pushed to the Hugging Face Hub.",
    )
    parser.add_argument(
        "--save_data",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Whether to keep the evaluation dataset after inference.",
    )
    parser.add_argument(
        "extra_args",
        nargs=argparse.REMAINDER,
        help="Extra arguments forwarded after `--`, for example -- --policy.device=cuda",
    )
    args = parser.parse_args()

    workspace_root = _find_workspace_root(Path(__file__).resolve().parent)
    lerobot_python = os.environ.get(
        "LEROBOT_PYTHON", str(Path.home() / "anaconda3" / "envs" / "lerobot" / "bin" / "python")
    )
    scripts_dir = workspace_root / "src" / "openflex_vla" / "lerobot_scripts"
    record_script = scripts_dir / "lerobot_record_openflex.py"
    model_path = _resolve_model_path(args.model_path)
    auto_schema, auto_camera, auto_tactile = _write_auto_configs(model_path, workspace_root, args.fps)
    schema_config = auto_schema if args.schema_config.strip().lower() == "auto" else args.schema_config
    camera_config = auto_camera if args.camera_config.strip().lower() == "auto" else args.camera_config
    use_schema = schema_config.strip().lower() not in {"", "none", "null", "false"}
    temporary_home = None
    if not args.save_data:
        temporary_home = Path(tempfile.mkdtemp(prefix="openflex_infer_discard_"))
        os.environ["HF_LEROBOT_HOME"] = str(temporary_home)
    dataset_repo_id = _resolve_available_dataset_repo_id(args.dataset_repo_id)

    if args.run_name.strip():
        print(f"Inference run name: {args.run_name.strip()}")

    cmd = [
        lerobot_python,
        str(record_script),
        "--robot.type=openarmx_follower_ros2",
        "--robot.skip_send_action=false",
        f"--policy.path={model_path}",
        f"--dataset.repo_id={dataset_repo_id}",
        f"--dataset.num_episodes={args.num_episodes}",
        f"--dataset.fps={args.fps}",
        f"--dataset.episode_time_s={args.episode_time_s}",
        f"--dataset.single_task={args.task}",
        f"--dataset.push_to_hub={str(args.push_to_hub).lower()}",
    ]
    if auto_tactile:
        cmd.append(f"--robot.tactile_config={auto_tactile}")
    if use_schema:
        cmd.insert(2, f"--schema_config={schema_config}")
        cmd.insert(3, f"--camera_config={camera_config}")
    else:
        cmd.extend([
            f"--robot.ros2.enable_base={str(args.enable_base).lower()}",
            f"--robot.ros2.enable_head={str(args.enable_head).lower()}",
            f"--robot.ros2.enable_lift={str(args.enable_lift).lower()}",
            f"--robot.ros2.odom_topic={args.odom_topic}",
            "--robot.ros2.base_action_mode=pose",
            "--robot.ros2.base_path_coordinate_mode=episode_local",
            "--robot.ros2.base_path_topic=/vla/base_path",
            "--robot.ros2.base_path_frame_id=odom",
        ])
    cmd.extend(arg for arg in args.extra_args if arg != "--")

    print("Run robot hardware before deployment:")
    print("  ros2 launch openarmx_lerobot wholebody_vla_record.launch.py")
    print("Keep VR teleop stopped during deployment:")
    print("  do not run wholebody_vr_teleop.launch.py")
    if use_schema:
        print("Using schema_config:")
        print(f"  {schema_config}")
        print("Using camera_config:")
        print(f"  {camera_config}")
        print("Base actions are chassis.kin_vx/kin_vy/kin_wz and publish directly to /cmd_vel.")
    else:
        print("Legacy pose/path base action mode selected; run base path tracking support first:")
        print("  ./src/openflex_vla/lerobot_scripts/start_vla_replay.sh")
    print("Executing:")
    print("  " + " ".join(cmd))

    try:
        return subprocess.call(cmd, env=_env_with_openflex_paths(workspace_root), cwd=workspace_root)
    finally:
        if temporary_home is not None:
            shutil.rmtree(temporary_home, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
