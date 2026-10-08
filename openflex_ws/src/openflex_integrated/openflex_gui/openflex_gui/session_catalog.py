"""Read-only catalog for the shared Isaac Lab scene/task YAML contracts."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


def default_session_config_root() -> Path:
    configured_root = os.environ.get("MRS_ROBOT_SIM_ROOT", "").strip()
    candidates = []
    if configured_root:
        candidates.append(Path(configured_root).expanduser() / "sim_runtime" / "config")
    for parent in Path(__file__).resolve().parents:
        candidates.extend(
            (
                parent / "sim_runtime" / "config",
                parent / "MRS_ROBOT_sim" / "sim_runtime" / "config",
            )
        )
    for candidate in candidates:
        if (candidate / "tasks").is_dir() and (candidate / "scenes").is_dir():
            return candidate.resolve()
    raise FileNotFoundError("无法定位共享 sim_runtime/config 场景与任务目录")


class SessionCatalog:
    """Discover only versioned capture-capable Isaac Lab task combinations."""

    def __init__(self, config_root: str | Path | None = None) -> None:
        self.root = Path(config_root).expanduser().resolve() if config_root else default_session_config_root()
        self.scenes = self._load_directory("scenes")
        all_tasks = self._load_directory("tasks")
        self.tasks: dict[str, dict[str, Any]] = {}
        for task_id, task in all_tasks.items():
            if "capture" not in task.get("capabilities", ()):
                continue
            if "isaac_lab" not in task.get("supported_backends", ()):
                continue
            scene_id = str(task.get("scene_id", ""))
            if scene_id not in self.scenes:
                raise ValueError(f"任务 {task_id} 引用了不存在的场景 {scene_id!r}")
            if task_id != task.get("task_id"):
                raise ValueError(f"任务文件名与 task_id 不匹配：{task_id}")
            if scene_id != task.get("scene_id"):
                raise ValueError(f"任务 {task_id} 的 scene_id 无效")
            task["required_sensors"] = self._string_list(task, "required_sensors", task_id)
            task["allowed_teleop_modes"] = self._string_list(task, "allowed_teleop_modes", task_id)
            self.tasks[task_id] = task

        if not self.tasks:
            raise ValueError(f"没有可用于 Isaac Lab 采集的任务配置：{self.root / 'tasks'}")

    def tasks_for_scene(self, scene_id: str, embodiment_id: str = "openflex") -> dict[str, dict[str, Any]]:
        if embodiment_id != "openflex":
            return {}
        return {
            task_id: task
            for task_id, task in self.tasks.items()
            if task.get("scene_id") == scene_id
        }

    def compatible(self, scene_id: str, task_id: str, embodiment_id: str) -> bool:
        task = self.tasks.get(task_id)
        return bool(
            embodiment_id == "openflex"
            and task
            and task.get("scene_id") == scene_id
        )

    def detail(self, scene_id: str, task_id: str) -> dict[str, Any]:
        if not self.compatible(scene_id, task_id, "openflex"):
            raise ValueError(f"不兼容的 Isaac Lab 场景/任务组合：{scene_id}/{task_id}")
        task = self.tasks[task_id]
        scene = self.scenes[scene_id]
        return {
            "scene": scene,
            "task": task,
            "required_sensors": tuple(task["required_sensors"]),
            "allowed_teleop_modes": tuple(task["allowed_teleop_modes"]),
            "maturity": str(task.get("maturity", "draft")),
            "randomization": {
                **(scene.get("randomization_config") or {}),
                **(task.get("randomization_config") or {}),
            },
        }

    def _load_directory(self, name: str) -> dict[str, dict[str, Any]]:
        directory = self.root / name
        if not directory.is_dir():
            raise FileNotFoundError(f"配置目录不存在：{directory}")
        result: dict[str, dict[str, Any]] = {}
        for path in sorted(directory.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"配置必须是 YAML 字典：{path}")
            item_id = str(data.get("scene_id" if name == "scenes" else "task_id", ""))
            if path.stem != item_id:
                raise ValueError(f"配置文件名必须与 ID 一致：{path}")
            if data.get("spec_version") != "1.0":
                raise ValueError(f"不支持的 spec_version：{path}")
            result[item_id] = data
        if not result:
            raise ValueError(f"没有 YAML 配置文件：{directory}")
        return result

    @staticmethod
    def _string_list(item: dict[str, Any], name: str, item_id: str) -> list[str]:
        value = item.get(name, [])
        if not isinstance(value, list) or any(not isinstance(part, str) or not part.strip() for part in value):
            raise ValueError(f"{item_id}.{name} 必须是字符串列表")
        if len(value) != len(set(value)):
            raise ValueError(f"{item_id}.{name} 不能包含重复项")
        return list(value)
