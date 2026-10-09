#!/usr/bin/env python3
"""Resolve one immutable real-robot inference configuration before sensors start."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import yaml


LEFT = [f"openarmx_left_joint{i}.pos" for i in range(1, 8)] + ["openarmx_left_finger_joint1.pos"]
RIGHT = [f"openarmx_right_joint{i}.pos" for i in range(1, 8)] + ["openarmx_right_finger_joint1.pos"]
HEAD = ["openarmx_head_yaw_joint.pos", "openarmx_head_pitch_joint.pos"]
LIFT = ["lift_joint.pos"]
JOINT_STATE = LEFT + RIGHT + HEAD + LIFT
LIO_STATE = [
    "chassis.lio_odom_x", "chassis.lio_odom_y", "chassis.lio_odom_theta",
    "chassis.lio_vx", "chassis.lio_vy", "chassis.lio_wz",
]
ACTION = JOINT_STATE + ["chassis.kin_vx", "chassis.kin_vy", "chassis.kin_wz"]
CAMERAS = {"right_wrist", "left_wrist", "head", "base"}


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取 {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"配置必须是 JSON 对象：{path}")
    return value


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _enabled(schema: dict, *keys: str) -> bool:
    value = schema
    for key in keys:
        value = value.get(key, {}) if isinstance(value, dict) else {}
    return isinstance(value, dict) and value.get("enabled") is True


def _fields(schema: dict, section: str, group: str, names: tuple[str, ...]) -> list[str]:
    node = schema[section]["chassis"][group]
    if not node.get("enabled", False):
        return []
    return [name for name in names if node.get("fields", {}).get(name, True)]


def schema_io_names(schema: dict) -> tuple[list[str], list[str]]:
    """Expand the two supported real-robot contracts in robot_bridge order."""
    observation = schema.get("observations", {})
    actions = schema.get("actions", {})
    state: list[str] = []
    action: list[str] = []
    for side, names in (("left", LEFT), ("right", RIGHT)):
        if _enabled(schema, "observations", "arms", side) and observation["arms"][side].get("positions"):
            state.extend(names)
        if _enabled(schema, "actions", "arms", side) and actions["arms"][side].get("positions"):
            action.extend(names)
    if _enabled(schema, "observations", "head") and observation["head"].get("positions"):
        state.extend(HEAD)
    if _enabled(schema, "actions", "head") and actions["head"].get("positions"):
        action.extend(HEAD)
    if _enabled(schema, "observations", "lift"):
        if observation["lift"].get("position"):
            state.extend(LIFT)
        if observation["lift"].get("velocity"):
            state.append("lift_joint.vel")
    if _enabled(schema, "actions", "lift"):
        if actions["lift"].get("position"):
            action.extend(LIFT)
        elif actions["lift"].get("velocity"):
            action.append("lift_joint.vel")
    for group, fields, output in (
        ("lio_pose", ("x", "y", "theta"), LIO_STATE[:3]),
        ("lio_velocity", ("vx", "vy", "wz"), LIO_STATE[3:]),
        ("map_pose", ("x", "y", "theta"), ["chassis.map_x", "chassis.map_y", "chassis.map_theta"]),
        ("fk_velocity", ("vx", "vy", "wz"), ["chassis.fk_vx", "chassis.fk_vy", "chassis.fk_wz"]),
        ("imu", ("angular_vel_x", "angular_vel_y", "angular_vel_z", "linear_acc_x", "linear_acc_y", "linear_acc_z"),
         [f"chassis.imu_{name}" for name in ("angular_vel_x", "angular_vel_y", "angular_vel_z", "linear_acc_x", "linear_acc_y", "linear_acc_z")]),
    ):
        selected = _fields(schema, "observations", group, fields)
        state.extend(output[fields.index(name)] for name in selected)
    selected_action = _fields(schema, "actions", "velocity", ("vx", "vy", "wz"))
    action.extend(f"chassis.kin_{name}" for name in selected_action)
    return state, action


def _dataset_for_checkpoint(model_path: Path, workspace: Path) -> tuple[str, Path]:
    train_path = model_path / "train_config.json"
    repo_id = ""
    source_root = None
    if train_path.is_file():
        train = _read_json(train_path)
        dataset = train.get("dataset") or {}
        repo_id = str(dataset.get("repo_id") or "").strip()
        if dataset.get("root"):
            source_root = Path(dataset["root"]).expanduser()
    if repo_id:
        dataset_name = repo_id.rsplit("/", 1)[-1]
    else:
        experiment = model_path.parent.parent.parent.name
        model_type = str(_read_json(model_path / "config.json").get("type") or "").lower()
        separator = f"__{model_type}__"
        if separator in experiment:
            dataset_name = experiment.split(separator, 1)[0]
        elif model_type and f"_{model_type}_" in experiment:
            dataset_name = experiment.rsplit(f"_{model_type}_", 1)[0]
        else:
            raise ValueError("checkpoint 未记录 dataset.repo_id，且训练目录名无法确定数据集")
        repo_id = dataset_name
    if not dataset_name or dataset_name in {".", ".."} or "/" in dataset_name:
        raise ValueError(f"数据集名称无效：{dataset_name!r}")
    candidates = [workspace / "datasets" / dataset_name]
    if "/" in repo_id:
        candidates.append(workspace / "datasets" / repo_id)
    if source_root is not None:
        candidates.append(source_root)
    available = [path.resolve() for path in candidates if (path / "meta" / "info.json").is_file()]
    available = list(dict.fromkeys(available))
    if not available:
        raise ValueError(f"找不到 checkpoint 对应数据集 {repo_id} 的 meta/info.json")
    if len(available) > 1 and source_root is not None and source_root.resolve() in available:
        return repo_id, source_root.resolve()
    if len(available) > 1:
        raise ValueError(f"数据集 {repo_id} 有多个候选目录：{available}")
    return repo_id, available[0]


def _validate_features(config: dict, info: dict) -> tuple[list[str], list[str], set[str], set[str]]:
    inputs = config.get("input_features")
    outputs = config.get("output_features")
    features = info.get("features")
    if not isinstance(inputs, dict) or not isinstance(outputs, dict) or not isinstance(features, dict):
        raise ValueError("checkpoint 或数据集缺少特征定义")
    state = features.get("observation.state", {})
    action = features.get("action", {})
    state_names = state.get("names")
    action_names = action.get("names")
    if not isinstance(state_names, list) or not isinstance(action_names, list):
        raise ValueError("数据集 meta/info.json 缺少有序状态或动作字段名")
    expected_state = JOINT_STATE if len(state_names) == 19 else JOINT_STATE + LIO_STATE if len(state_names) == 25 else None
    if state_names != expected_state:
        raise ValueError("状态字段不是约定的 19 维关节位置或 25 维关节位置＋LIO 位姿速度")
    if action_names != ACTION:
        raise ValueError("动作字段不是约定的 19 个关节目标＋3 个底盘速度命令")
    if state.get("shape") != [len(state_names)] or action.get("shape") != [22]:
        raise ValueError("数据集的状态或动作 shape 与字段数不符")
    if inputs.get("observation.state", {}).get("shape") != [len(state_names)]:
        raise ValueError("checkpoint 状态 shape 与数据集不一致")
    if outputs.get("action", {}).get("shape") != [22]:
        raise ValueError("checkpoint 动作 shape 不是 [22]")
    if set(outputs) != {"action"}:
        raise ValueError(f"暂不支持其他 checkpoint 输出：{sorted(outputs)}")
    dataset_inputs = {key for key in features if key.startswith("observation.")}
    if set(inputs) != dataset_inputs:
        raise ValueError(f"checkpoint 与数据集输入特征不同：checkpoint={sorted(inputs)} dataset={sorted(dataset_inputs)}")
    camera_names: set[str] = set()
    tactile_names: set[str] = set()
    for key, value in inputs.items():
        shape = value.get("shape") if isinstance(value, dict) else None
        data_shape = features[key].get("shape")
        if key.startswith("observation.images."):
            name = key.removeprefix("observation.images.")
            if name not in CAMERAS:
                raise ValueError(f"不支持相机特征：{key}")
            camera_names.add(name)
            if not isinstance(data_shape, list) or len(data_shape) != 3 or shape != [data_shape[2], data_shape[0], data_shape[1]]:
                raise ValueError(f"相机 {key} 的 checkpoint/data shape 不一致")
        elif key.startswith("observation.tactile."):
            tactile_names.add(key.removeprefix("observation.tactile."))
            if shape != data_shape:
                raise ValueError(f"触觉 {key} 的 checkpoint/data shape 不一致")
        elif key != "observation.state":
            raise ValueError(f"暂不支持输入特征：{key}")
    return state_names, action_names, camera_names, tactile_names


def prepare(model_path: Path, workspace: Path, fps: int) -> dict:
    model_path = model_path.expanduser().resolve()
    workspace = workspace.expanduser().resolve()
    config_path = model_path / "config.json"
    config = _read_json(config_path)
    repo_id, dataset_path = _dataset_for_checkpoint(model_path, workspace)
    info_path = dataset_path / "meta" / "info.json"
    source_manifest = model_path / "openflex_source_dataset.json"
    if source_manifest.is_file():
        source = _read_json(source_manifest)
        if source.get("dataset_repo_id") != repo_id or source.get("dataset_info_sha256") != _digest(info_path):
            raise ValueError("数据集名称或 meta/info.json 内容与 checkpoint 保存的训练来源不同")
    state_names, action_names, cameras, tactile = _validate_features(config, _read_json(info_path))
    schema_name = "no_chassis_lio_act_vel_base.yaml" if len(state_names) == 19 else "chassis_lio_act_vel_base.yaml"
    schema_source = workspace / "src" / "openflex_vla" / "config" / "schemas" / schema_name
    camera_source = workspace / "src" / "openflex_vla" / "config" / "cameras" / "cameras_config_30fps.yaml"
    tactile_source = workspace / "src" / "openflex_vla" / "config" / "tactile" / "tactile_4pad.yaml"
    with schema_source.open(encoding="utf-8") as stream:
        schema = yaml.safe_load(stream)
    for name, camera in schema["observations"]["cameras"].items():
        camera["enabled"] = name in cameras
        camera["rgb"] = name in cameras
        camera["depth"] = False
    selected_state, selected_action = schema_io_names(schema)
    if selected_state != state_names or selected_action != action_names:
        raise ValueError(f"推理 schema 字段与数据集不同：{schema_name}")
    needs_lio = (
        _enabled(schema, "observations", "chassis", "lio_pose")
        or _enabled(schema, "observations", "chassis", "lio_velocity")
    )
    if needs_lio != (len(state_names) == 25):
        raise ValueError("推理 schema 的 LIO 开关与模型状态字段不一致")
    enabled_cameras = {name for name, item in schema["observations"]["cameras"].items() if item.get("enabled") and item.get("rgb")}
    if enabled_cameras != cameras:
        raise ValueError("推理 schema 的相机与 checkpoint 不一致")
    with camera_source.open(encoding="utf-8") as stream:
        camera_config = yaml.safe_load(stream)
    camera_config.setdefault("defaults", {})["fps"] = int(fps)
    for camera in camera_config.get("cameras", {}).values():
        camera["launch_fps"] = int(fps)
    tactile_config = None
    if tactile:
        with tactile_source.open(encoding="utf-8") as stream:
            tactile_config = yaml.safe_load(stream)
        unknown = tactile - set(tactile_config.get("sensors", {}))
        if unknown:
            raise ValueError(f"不支持触觉传感器：{sorted(unknown)}")
        for name, sensor in tactile_config["sensors"].items():
            sensor["enabled"] = name in tactile
        # Preserve the existing hardware setting for this validated checkpoint.
        if model_path.parent.parent.parent.name == "pick_TEST06_act_300":
            tactile_config["max_age_ms"] = 250
    directory = Path(tempfile.mkdtemp(prefix="openflex_infer_config_"))
    schema_path = directory / "schema.yaml"
    camera_path = directory / "cameras.yaml"
    schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True, sort_keys=False), encoding="utf-8")
    camera_path.write_text(yaml.safe_dump(camera_config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tactile_path = directory / "tactile.yaml"
    if tactile_config is not None:
        tactile_path.write_text(yaml.safe_dump(tactile_config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    plan = {
        "version": 1,
        "model_path": str(model_path), "model_type": str(config.get("type") or "").lower(),
        "dataset_repo_id": repo_id, "dataset_path": str(dataset_path),
        "schema_source": str(schema_source), "schema_path": str(schema_path),
        "camera_path": str(camera_path), "tactile_path": str(tactile_path) if tactile_config else None,
        "fps": int(fps), "state_names": state_names, "action_names": action_names,
        "cameras": sorted(cameras), "tactile": sorted(tactile),
        "needs_lio": needs_lio,
        "config_sha256": _digest(config_path), "info_sha256": _digest(info_path),
        "train_config_sha256": (
            _digest(model_path / "train_config.json")
            if (model_path / "train_config.json").is_file() else None
        ),
        "schema_sha256": _digest(schema_path), "camera_sha256": _digest(camera_path),
        "tactile_sha256": _digest(tactile_path) if tactile_config else None,
    }
    plan_path = directory / "plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    plan["plan_path"] = str(plan_path)
    return plan


def load_prepared_plan(path: Path, model_path: Path) -> dict:
    plan = _read_json(path)
    if Path(plan.get("model_path", "")).resolve() != model_path.resolve():
        raise ValueError("预处理配置对应的 checkpoint 已变化")
    checks = (
        (model_path / "config.json", "config_sha256"),
        (Path(plan["dataset_path"]) / "meta" / "info.json", "info_sha256"),
        (Path(plan["schema_path"]), "schema_sha256"),
        (Path(plan["camera_path"]), "camera_sha256"),
    )
    for source, key in checks:
        if not source.is_file() or _digest(source) != plan.get(key):
            raise ValueError(f"推理配置已失效，请重新选择 checkpoint：{source}")
    train_config = model_path / "train_config.json"
    if plan.get("train_config_sha256") and (
        not train_config.is_file() or _digest(train_config) != plan["train_config_sha256"]
    ):
        raise ValueError("训练配置已改变，请重新选择 checkpoint")
    if plan.get("tactile_path"):
        source = Path(plan["tactile_path"])
        if not source.is_file() or _digest(source) != plan.get("tactile_sha256"):
            raise ValueError("触觉配置已失效，请重新选择 checkpoint")
    plan["plan_path"] = str(path)
    return plan


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", required=True, type=Path)
    parser.add_argument("--workspace-root", required=True, type=Path)
    parser.add_argument("--fps", type=int, default=15)
    args = parser.parse_args()
    try:
        plan = prepare(args.model_path, args.workspace_root, args.fps)
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(plan, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
