"""Load backend-neutral Isaac Sim scene and task profiles from YAML."""

from __future__ import annotations

import math
import random
import re
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import yaml


_CONFIG_ROOT = Path(__file__).resolve().parent / "config" / "scene_tasks"
_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_PRIM_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_POSE_KEYS = ("x", "y", "z", "roll", "pitch", "yaw")
_RANDOMIZATION_KEYS = ("x_m", "y_m", "z_m", "yaw_deg")
_ISAAC_ASSET_HOSTS = {
    "omniverse-content-staging.s3-us-west-2.amazonaws.com",
    "omniverse-content-production.s3-us-west-2.amazonaws.com",
}
_ISAAC_ASSET_PREFIX = "/Assets/Isaac/6.0/Isaac/"


def _finite_number(value: object, field: str, path: Path) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{path.name} 的 {field} 必须是有限数值")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{path.name} 的 {field} 必须是有限数值") from exc
    if not math.isfinite(number):
        raise ValueError(f"{path.name} 的 {field} 必须是有限数值")
    return number


def _load_yaml_registry(directory: Path, kind: str) -> dict[str, dict]:
    if not directory.is_dir():
        raise ValueError(f"{kind}配置目录不存在：{directory}")
    registry = {}
    for path in sorted((*directory.glob("*.yaml"), *directory.glob("*.yml"))):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError(f"无法读取{kind}配置 {path.name}：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{kind}配置 {path.name} 必须是 YAML 字典")
        profile_id = str(data.get("id", "")).strip()
        if not _ID_PATTERN.fullmatch(profile_id) or profile_id != path.stem:
            raise ValueError(
                f"{kind}配置 {path.name} 的 id 必须有效且与文件名一致"
            )
        if profile_id in registry:
            raise ValueError(f"{kind}配置 id 重复：{profile_id}")
        if not str(data.get("name", "")).strip():
            raise ValueError(f"{kind}配置 {path.name} 缺少 name")
        if data.get("schema_version") != 1:
            raise ValueError(f"{kind}配置 {path.name} 的 schema_version 必须为 1")
        data["name"] = str(data["name"]).strip()
        registry[profile_id] = data
    if not registry:
        raise ValueError(f"{kind}配置目录没有 YAML 文件：{directory}")
    return registry


def _validate_pose(pose: object, path: Path) -> dict[str, float]:
    if not isinstance(pose, dict):
        raise ValueError(f"{path.name} 的 pose 必须是 YAML 字典")
    return {
        key: _finite_number(pose.get(key, 0.0), f"pose.{key}", path)
        for key in _POSE_KEYS
    }


def _validate_scale(scale: object, path: Path) -> list[float]:
    if not isinstance(scale, (list, tuple)) or len(scale) != 3:
        raise ValueError(f"{path.name} 的 scale 必须包含三个正数")
    values = [
        _finite_number(value, f"scale[{index}]", path)
        for index, value in enumerate(scale)
    ]
    if any(value <= 0 for value in values):
        raise ValueError(f"{path.name} 的 scale 必须包含三个正数")
    return values


def _validate_randomization(value: object, path: Path) -> dict:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 的 randomization 必须是 YAML 字典")
    enabled = value.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(f"{path.name} 的 randomization.enabled 必须为 true 或 false")
    ranges = {"enabled": enabled}
    for key in _RANDOMIZATION_KEYS:
        bounds = value.get(key)
        if bounds is None:
            continue
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError(f"{path.name} 的 randomization.{key} 必须是 [最小值, 最大值]")
        minimum = _finite_number(bounds[0], f"randomization.{key}[0]", path)
        maximum = _finite_number(bounds[1], f"randomization.{key}[1]", path)
        if minimum > maximum:
            raise ValueError(f"{path.name} 的 randomization.{key} 最小值不能大于最大值")
        ranges[key] = [minimum, maximum]
    if enabled and not any(key in ranges for key in _RANDOMIZATION_KEYS):
        raise ValueError(f"{path.name} 启用了随机化但没有配置随机范围")
    return ranges


def resolve_scene_asset_path(simulation_repo_root: str, asset: str) -> str:
    """Resolve a repository path or a versioned Isaac Nucleus USD URL."""
    asset_value = str(asset).strip()
    if not simulation_repo_root.strip() or not asset_value:
        raise ValueError("仿真仓库路径和场景资产路径不能为空")
    parsed = urlsplit(asset_value)
    if parsed.scheme or "://" in asset_value:
        decoded_path = unquote(parsed.path)
        if (
            parsed.scheme != "https"
                or parsed.netloc not in _ISAAC_ASSET_HOSTS
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
                or not decoded_path.startswith(_ISAAC_ASSET_PREFIX)
            or ".." in PurePosixPath(decoded_path).parts
            or PurePosixPath(decoded_path).suffix.lower() not in {".usd", ".usda"}
        ):
            raise ValueError(
                "远程场景资产必须是允许的 HTTPS Arena USD 地址"
            )
        return asset_value

    relative = PurePosixPath(asset_value)
    if not relative.parts:
        raise ValueError("仿真仓库路径和场景资产路径不能为空")
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("场景资产必须位于仿真仓库内，不能使用绝对路径或 ..")
    if any(part in {"", "."} for part in relative.parts):
        raise ValueError("场景资产相对路径格式无效")
    root = PurePosixPath(simulation_repo_root.strip())
    if not root.is_absolute():
        raise ValueError("仿真仓库路径必须是绝对路径")
    return str(root / relative)


class SceneTaskConfigStore:
    """Discover and validate environment/task profiles without importing Kit."""

    def __init__(self, root: str | Path | None = None):
        self.root = Path(root).expanduser().resolve() if root else _CONFIG_ROOT
        self.scenes = _load_yaml_registry(self.root / "environments", "环境")
        self.tasks = _load_yaml_registry(self.root / "tasks", "任务")
        self._validate_scenes()
        self._validate_tasks()

    def _validate_scenes(self) -> None:
        for scene_id, scene in self.scenes.items():
            path = self.root / "environments" / f"{scene_id}.yaml"
            assets = scene.get("assets")
            if not isinstance(assets, list) or not assets:
                raise ValueError(f"环境配置 {path.name} 至少需要一个 USD 资产")
            names = set()
            for asset in assets:
                if not isinstance(asset, dict):
                    raise ValueError(f"环境配置 {path.name} 的 assets 条目必须是字典")
                asset_path = str(asset.get("asset", "")).strip()
                if not asset_path:
                    raise ValueError(f"环境配置 {path.name} 的资产缺少 asset")
                resolve_scene_asset_path("/sim/repository", asset_path)
                if "scale" in asset:
                    asset["scale"] = _validate_scale(asset["scale"], path)
                prim_name = str(asset.get("prim_name", "")).strip()
                if not _PRIM_PATTERN.fullmatch(prim_name) or not prim_name.startswith("MRS_"):
                    raise ValueError(
                        f"环境配置 {path.name} 的 prim_name 必须是 MRS_ 前缀标识符：{prim_name}"
                    )
                if prim_name in names:
                    raise ValueError(f"环境配置 {path.name} 的 prim_name 重复：{prim_name}")
                names.add(prim_name)
                asset["pose"] = _validate_pose(asset.get("pose", {}), path)
                asset["randomization"] = _validate_randomization(
                    asset.get("randomization"), path
                )

    def _validate_tasks(self) -> None:
        for task_id, task in self.tasks.items():
            path = self.root / "tasks" / f"{task_id}.yaml"
            environment_id = str(task.get("environment_id", "")).strip()
            scene = self.scenes.get(environment_id)
            if scene is None:
                raise ValueError(
                    f"任务配置 {path.name} 引用了不存在的环境：{environment_id}"
                )
            for key in ("description", "collection_label", "goal"):
                if not str(task.get(key, "")).strip():
                    raise ValueError(f"任务配置 {path.name} 缺少 {key}")
            target = str(task.get("target_component", "")).strip()
            if target not in {item["prim_name"] for item in scene["assets"]}:
                raise ValueError(f"任务配置 {path.name} 的 target_component 不在环境中")
            task["environment_id"] = environment_id
            task["target_component"] = target
            required_cameras = task.get("required_cameras", [])
            if not isinstance(required_cameras, list) or any(
                camera not in {"base", "head", "left", "right"}
                for camera in required_cameras
            ):
                raise ValueError(f"任务配置 {path.name} 的 required_cameras 无效")

    def tasks_for_scene(self, scene_id: str) -> dict[str, dict]:
        return {
            task_id: task for task_id, task in self.tasks.items()
            if task["environment_id"] == scene_id
        }


def sample_scene_assets(
    scene: dict,
    *,
    randomize: bool,
    rng: random.Random | None = None,
) -> list[dict]:
    """Return concrete USD poses, optionally sampling configured ranges."""
    generator = rng or random.SystemRandom()
    sampled = []
    for source in scene["assets"]:
        pose = _validate_pose(source.get("pose", {}), Path("scene.yaml"))
        randomization = source.get("randomization", {})
        apply_randomization = bool(randomize and randomization.get("enabled", False))
        if apply_randomization:
            for range_key, pose_key in (("x_m", "x"), ("y_m", "y"), ("z_m", "z")):
                if range_key in randomization:
                    low, high = randomization[range_key]
                    pose[pose_key] = generator.uniform(float(low), float(high))
            if "yaw_deg" in randomization:
                low, high = randomization["yaw_deg"]
                pose["yaw"] = math.radians(generator.uniform(float(low), float(high)))
        descriptor = {
            "asset": str(source["asset"]),
            "prim_name": str(source["prim_name"]),
            "pose": pose,
            "randomize_on_reset": apply_randomization,
            "randomization": dict(randomization),
        }
        if "scale" in source:
            descriptor["scale"] = _validate_scale(
                source["scale"], Path("scene.yaml")
            )
        sampled.append(descriptor)
    return sampled


def scene_reset_assets(
    scene: dict,
    simulation_repo_root: str,
    *,
    randomize: bool,
) -> list[dict]:
    """Build remote reset descriptors for only the randomized USD components."""
    result = []
    for source in scene["assets"]:
        randomization = source.get("randomization", {})
        if not (randomize and randomization.get("enabled", False)):
            continue
        result.append({
            "usd_path": resolve_scene_asset_path(simulation_repo_root, source["asset"]),
            "prim_name": source["prim_name"],
            "pose": _validate_pose(source.get("pose", {}), Path("scene.yaml")),
            "randomization": dict(randomization),
        })
    return result
