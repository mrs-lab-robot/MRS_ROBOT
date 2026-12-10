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

from openflex_inference_contract import load_prepared_plan, prepare, schema_io_names


# The host has a user-site tokenizers that shadows every conda env and is
# incompatible with the env transformers. Keep the inference subprocess
# isolated from user-site packages so the env's own tokenizers is used.
os.environ["PYTHONNOUSERSITE"] = "1"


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
    # Emit machine-readable per-step inference records for the GUI log.
    env.setdefault("OPENFLEX_INFER_LOG", "1")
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
    """Materialize configs from the dataset/checkpoint contract, not a path special case."""
    plan = prepare(model_path, workspace_root, fps)
    return plan["schema_path"], plan["camera_path"], plan["tactile_path"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run OpenFlex policy inference safely")
    parser.add_argument("--model_path", required=True, help="Checkpoint, job output, or outputs root")
    parser.add_argument("--prepared_config", default="", help="GUI-resolved, frozen inference plan JSON")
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
        "--hil_enabled",
        type=lambda value: str(value).strip().lower() in {"1", "true", "yes", "on"},
        default=True,
        help="Enable Phase-1 HIL: policy + teleop in the same episode, with intervention override.",
    )
    parser.add_argument(
        "--hil_topic_prefix",
        default="/intervention",
        help="ROS topic prefix used by the intervention VR source.",
    )
    parser.add_argument(
        "extra_args",
        nargs=argparse.REMAINDER,
        help="Extra arguments forwarded after `--`, for example -- --policy.device=cuda",
    )
    args = parser.parse_args()

    workspace_root = _find_workspace_root(Path(__file__).resolve().parent)
    lerobot_python = os.environ.get("LEROBOT_PYTHON", sys.executable)
    scripts_dir = workspace_root / "src" / "openflex_vla" / "lerobot_scripts"
    record_script = scripts_dir / "lerobot_record_openflex.py"
    model_path = _resolve_model_path(args.model_path)
    plan = (
        load_prepared_plan(Path(args.prepared_config), model_path)
        if args.prepared_config else prepare(model_path, workspace_root, args.fps)
    )
    if args.prepared_config and int(plan["fps"]) != args.fps:
        raise ValueError("GUI 推理帧率已改变，请重新选择 checkpoint 并准备传感器")
    schema_config = plan["schema_path"] if args.schema_config.strip().lower() == "auto" else args.schema_config
    camera_config = plan["camera_path"] if args.camera_config.strip().lower() == "auto" else args.camera_config
    if schema_config.strip().lower() in {"", "none", "null", "false"}:
        raise ValueError("19/25 维真机推理必须使用已核对的 schema")
    if args.prepared_config:
        if Path(schema_config).resolve() != Path(plan["schema_path"]).resolve():
            raise ValueError("推理 schema 与 GUI 已核对的 schema 不同")
        if Path(camera_config).resolve() != Path(plan["camera_path"]).resolve():
            raise ValueError("相机配置与 GUI 已核对的配置不同")
    else:
        with Path(schema_config).open(encoding="utf-8") as stream:
            selected_schema = yaml.safe_load(stream) or {}
        selected_state, selected_action = schema_io_names(selected_schema)
        if selected_state != plan["state_names"] or selected_action != plan["action_names"]:
            raise ValueError("指定 schema 的状态或动作字段与训练数据不一致")
    auto_tactile = plan["tactile_path"]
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
    if args.hil_enabled:
        cmd.extend([
            "--openflex_hil_enabled=true",
            "--teleop.type=openarmx_leader_ros2",
            f"--teleop.ros2.left_command_topic={args.hil_topic_prefix}/left_forward_position_controller/commands",
            f"--teleop.ros2.right_command_topic={args.hil_topic_prefix}/right_forward_position_controller/commands",
            "--teleop.ros2.enable_base=false",
            "--teleop.ros2.enable_head=false",
            "--teleop.ros2.enable_lift=false",
            "--teleop.ros2.require_live_commands=true",
            "--teleop.ros2.require_non_arm_commands=false",
            "--teleop.ros2.require_both_arm_commands=false",
            "--teleop.ros2.connect_timeout_s=25.0",
            "--teleop.ros2.command_timeout_s=1.0",
        ])
        if use_schema:
            cmd.append(f"--teleop.schema_config={schema_config}")
    if model_path.resolve() == (workspace_root / "outputs" / "pick_TEST06_act_300" / "checkpoints" / "000300" / "pretrained_model").resolve():
        cmd.append("--robot.max_relative_target=0.01")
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
    if args.hil_enabled:
        print("Phase-1 HIL enabled: the inference recorder reads VR intervention commands from")
        print(f"  {args.hil_topic_prefix}/left_forward_position_controller/commands")
        print(f"  {args.hil_topic_prefix}/right_forward_position_controller/commands")
        print("Hold the Pico grip to override arm/gripper actions in the same episode.")
    else:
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
