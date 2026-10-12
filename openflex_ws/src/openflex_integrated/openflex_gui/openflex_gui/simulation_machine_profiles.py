"""Load editable machine environments from the repository's YAML profile folder."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile

import yaml


PROFILE_DIRECTORY_ENV = "MRS_ROBOT_SIMULATION_CONFIG_DIR"
PROFILE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
PATH_FIELDS = (
    "key_path",
    "ros_setup",
    "isaac_ros2_utils_setup",
    "underlay_setup",
    "repo_root",
    "isaac_path",
    "vla_workspace",
    "lerobot_python",
    "lerobot_pythonpath",
    "dataset_root",
    "isaac_lab_python",
    "episode_root",
    "sim_client_address",
    "arena_repo_root",
    "arena_python_path",
    "arena_hdf5_root",
)
DEFAULT_FIELDS = {
    "host": "",
    "user": "",
    "port": 22,
    "key_path": "",
    "ros_setup": "",
    "isaac_ros2_utils_setup": "",
    "underlay_setup": "",
    "repo_root": "",
    "isaac_path": "",
    "vla_workspace": "",
    "lerobot_python": "",
    "lerobot_pythonpath": "",
    "dataset_root": "",
    "isaac_lab_python": "",
    "episode_root": "",
    "sim_client_address": "",
    "display": ":0",
    "headless": True,
    "render_hz": 30,
    "physics_hz": 120,
    "control_hz": 30,
    "gpu_id": 0,
    "arena_repo_root": "",
    "arena_python_path": "",
    "arena_client_address": "",
    "arena_hdf5_root": "",
}


def default_simulation_profile_directory() -> Path:
    """Prefer the live source-repository config, with an installed-package fallback."""
    override = os.environ.get(PROFILE_DIRECTORY_ENV, "").strip()
    if override:
        return Path(os.path.expanduser(override)).resolve()

    module_path = Path(__file__).resolve()
    for ancestor in module_path.parents:
        source_config = (
            ancestor / "src" / "openflex_integrated" / "openflex_gui"
            / "openflex_gui" / "config" / "simulation_machines"
        )
        if source_config.is_dir():
            return source_config
    return module_path.parent / "config" / "simulation_machines"


def _workspace_root(profile_directory: Path) -> Path | None:
    module_path = Path(__file__).resolve()
    for candidate in (profile_directory.resolve(), *profile_directory.resolve().parents,
                      module_path.parent, *module_path.parents):
        has_colcon_install = (candidate / "install" / "setup.bash").is_file()
        has_openflex_source = (
            (candidate / "src" / "openflex_integrated" / "openflex_gui").is_dir()
            or (candidate / "src" / "openflex_chassis").is_dir()
            or (candidate / "src" / "openflex_armx").is_dir()
        )
        if (candidate / "src").is_dir() and (has_colcon_install or has_openflex_source):
            return candidate
    return None


def _template_context(profile_directory: Path) -> dict[str, str]:
    context = {key: str(value) for key, value in os.environ.items()}
    discovered = _workspace_root(profile_directory)
    workspace = (
        str(discovered)
        if discovered
        else context.get("OPENFLEX_WS", "").strip()
    )
    context["OPENFLEX_WS"] = workspace
    if workspace:
        context["MRS_ROBOT_SIM_ROOT"] = str(Path(workspace).parent / "MRS_ROBOT_sim")
    return context


def _expand_profile(profile: dict, profile_directory: Path) -> dict:
    resolved = dict(DEFAULT_FIELDS)
    resolved.update(profile)
    # Migrate the former Arena-only names in memory. Keep the legacy keys in
    # the loaded mapping so old GUI diagnostics and rollback scripts continue
    # to work until the profile is explicitly saved.
    if not str(resolved.get("isaac_lab_python", "")).strip():
        resolved["isaac_lab_python"] = str(resolved.get("arena_python_path", ""))
    if not str(resolved.get("episode_root", "")).strip():
        resolved["episode_root"] = str(resolved.get("arena_hdf5_root", ""))
    if not str(resolved.get("sim_client_address", "")).strip():
        resolved["sim_client_address"] = str(resolved.get("arena_client_address", ""))
    # Domain ID is a single application-wide ROS setting, not a machine property.
    resolved.pop("ros_domain_id", None)
    context = _template_context(profile_directory)
    local = bool(resolved["local"])
    for field in PATH_FIELDS:
        value = str(resolved.get(field, ""))
        value = Template(value).safe_substitute(context)
        if field == "key_path" or local:
            value = os.path.expanduser(value)
        resolved[field] = value
    return resolved


def ros_environment_source_command(profile: dict) -> str:
    """Build a guarded shell prefix for the ROS environments in one profile."""
    commands = []
    for field, label in (
        ("ros_setup", "ROS 2 setup.bash"),
        ("underlay_setup", "OpenFleX underlay setup.bash"),
    ):
        path = os.path.expanduser(str(profile.get(field, "")).strip())
        if not path:
            message = shlex.quote(f"机器配置缺少 {label} 路径")
            return f"echo {message} >&2; exit 2"
        quoted_path = shlex.quote(path)
        message = shlex.quote(f"{label} 不存在：{path}")
        commands.extend((
            f"test -f {quoted_path} || {{ echo {message} >&2; exit 2; }}",
            f"source {quoted_path}",
        ))
    return " && ".join(commands)


def _validate_profile(profile: object, path: Path) -> dict:
    if not isinstance(profile, dict):
        raise ValueError(f"机器配置 {path.name} 必须是 YAML 字典")
    profile_id = str(profile.get("id", "")).strip()
    if not PROFILE_ID_PATTERN.fullmatch(profile_id):
        raise ValueError(f"机器配置 {path.name} 缺少有效的 id（仅小写字母、数字、_、-）")
    if path.stem != profile_id:
        raise ValueError(f"机器配置 {path.name} 的文件名必须与 id '{profile_id}' 一致")
    if not str(profile.get("name", "")).strip():
        raise ValueError(f"机器配置 {path.name} 缺少 name")
    if not isinstance(profile.get("local"), bool):
        raise ValueError(f"机器配置 {path.name} 的 local 必须是 true 或 false")
    if profile["local"] and profile_id != "local":
        raise ValueError(f"本机配置文件的 id 必须是 local（{path.name}）")
    return profile


def load_simulation_profiles(directory: str | Path | None = None) -> dict[str, dict]:
    """Read machine YAMLs and supply an unconfigured local target when absent."""
    profile_directory = Path(directory).expanduser() if directory else default_simulation_profile_directory()
    if not profile_directory.is_dir():
        raise ValueError(f"仿真机器配置目录不存在：{profile_directory}")

    profiles = {}
    for path in sorted(profile_directory.glob("*.yaml")):
        try:
            profile = _validate_profile(yaml.safe_load(path.read_text(encoding="utf-8")), path)
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError(f"无法读取机器配置 {path.name}：{exc}") from exc
        profile_id = profile["id"]
        if profile_id in profiles:
            raise ValueError(f"机器配置 id 重复：{profile_id}")
        profiles[profile_id] = _expand_profile(profile, profile_directory)

    if "local" not in profiles:
        profiles["local"] = _expand_profile(
            {"id": "local", "name": "本机（未配置）", "local": True},
            profile_directory,
        )
    return profiles


class SimulationMachineProfileStore:
    """Persist machine environments as portable, reviewable YAML files."""

    def __init__(self, directory: str | Path | None = None):
        self.directory = (
            Path(directory).expanduser().resolve()
            if directory is not None else default_simulation_profile_directory()
        )

    def path_for(self, profile_id: str) -> Path:
        if not PROFILE_ID_PATTERN.fullmatch(str(profile_id)):
            raise ValueError("机器配置 id 格式无效")
        return self.directory / f"{profile_id}.yaml"

    def load(self) -> dict[str, dict]:
        return load_simulation_profiles(self.directory)

    def save(self, profile: dict) -> Path:
        profile_id = str(profile.get("id", "")).strip()
        path = self.path_for(profile_id)
        _validate_profile(profile, path)
        normalized = {"id": profile_id}
        normalized["name"] = str(profile["name"]).strip()
        normalized["local"] = bool(profile["local"])
        for field, default in DEFAULT_FIELDS.items():
            value = profile.get(field, default)
            if field == "port":
                value = int(value)
                if not 1 <= value <= 65535:
                    raise ValueError("SSH 端口必须在 1 到 65535 之间")
            elif field in {"render_hz", "physics_hz", "control_hz", "gpu_id"}:
                value = int(value)
            elif field == "headless":
                value = bool(value)
            else:
                value = str(value).strip()
            normalized[field] = value

        self.directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            "w", encoding="utf-8", dir=self.directory, suffix=".tmp", delete=False
        ) as temporary:
            temporary.write(yaml.safe_dump(normalized, allow_unicode=True, sort_keys=False))
            temporary_path = Path(temporary.name)
        temporary_path.replace(path)
        return path
