"""Discover task and scene profiles from the pinned IsaacLab-Arena YAMLs.

This module deliberately uses only YAML and pathlib so the GUI can browse the
catalog without importing Kit, Isaac Lab, or the Arena runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from collections.abc import Iterable

import yaml


_TASK_ROOTS = ("robolab/tasks", "maple_table_top", "kitchen_bench")
_SCENE_ROOTS = ("robolab/scenes",)
_IGNORED_DIRECTORY_NAMES = {"experiment_configs"}


@dataclass(frozen=True)
class ArenaSceneProfile:
    scene_id: str
    name: str
    source_path: Path
    source_family: str
    background_registry_name: str
    object_ids: tuple[str, ...]
    bundled_with_task: bool
    source_embodiment: str
    openflex_compatible: bool
    compatibility_note: str
    first_party: bool = False


@dataclass(frozen=True)
class ArenaTaskProfile:
    task_id: str
    name: str
    description: str
    source_path: Path
    scene_id: str
    source_family: str
    source_embodiment: str
    task_kinds: tuple[str, ...]
    openflex_compatible: bool
    compatibility_note: str
    first_party: bool = False
    factory: str = ""
    randomization_keys: tuple[str, ...] = ()


class ArenaYamlCatalog:
    """Read-only catalog of upstream Arena scenes and task graph YAMLs."""

    def __init__(
        self,
        environments_root: str | Path,
        *,
        additional_roots: Iterable[str | Path] = (),
    ):
        self.root = Path(environments_root).expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError(f"Arena 环境 YAML 目录不存在：{self.root}")

        self.scenes: dict[str, ArenaSceneProfile] = {}
        self.tasks: dict[str, ArenaTaskProfile] = {}
        self._discover_standalone_scenes()
        self._discover_tasks()
        for additional_root in additional_roots:
            self._discover_first_party_root(Path(additional_root).expanduser().resolve())
        self._discover_first_party_root(self.root)
        if not self.tasks:
            raise ValueError(f"Arena 配置目录中没有任务 YAML：{self.root}")
        if not self.scenes:
            raise ValueError(f"Arena 配置目录中没有场景 YAML：{self.root}")

    def tasks_for_scene(self, scene_id: str) -> dict[str, ArenaTaskProfile]:
        return {
            task_id: task
            for task_id, task in self.tasks.items()
            if task.scene_id == scene_id
        }

    def _discover_standalone_scenes(self) -> None:
        for relative_root in _SCENE_ROOTS:
            directory = self.root / relative_root
            for path in self._yaml_files(directory):
                data = self._read_yaml(path)
                self._add_scene(path, data, bundled_with_task=False)

    def _discover_tasks(self) -> None:
        for relative_root in _TASK_ROOTS:
            directory = self.root / relative_root
            for path in self._yaml_files(directory):
                data = self._read_yaml(path)
                task_data = data.get("task")
                if task_data is None:
                    continue
                if not isinstance(task_data, dict):
                    raise ValueError(f"{path.name} 的 task 必须是 YAML 字典")

                include = data.get("external_yaml")
                if include is not None:
                    scene_path = self._resolve_external_yaml(path, include)
                    scene_data = self._read_yaml(scene_path)
                    if "external_yaml" in scene_data:
                        raise ValueError(
                            f"{scene_path.name} 不能嵌套 external_yaml 引用"
                        )
                    scene = self._add_scene(
                        scene_path, scene_data, bundled_with_task=False
                    )
                else:
                    scene_data = data
                    scene = self._add_scene(path, data, bundled_with_task=True)

                subtasks = task_data.get("subtasks", [])
                if not isinstance(subtasks, list):
                    raise ValueError(f"{path.name} 的 task.subtasks 必须是列表")
                task_kinds = []
                for subtask in subtasks:
                    if not isinstance(subtask, dict) or not str(
                        subtask.get("kind", "")
                    ).strip():
                        raise ValueError(f"{path.name} 包含无效的 task.subtasks 条目")
                    task_kinds.append(str(subtask["kind"]).strip())

                relative_path = path.relative_to(self.root)
                task_id = relative_path.with_suffix("").as_posix()
                task_name = str(data.get("env_name") or path.stem).strip()
                description = str(task_data.get("description") or task_name).strip()
                embodiment = scene_data.get("embodiment", {})
                if not isinstance(embodiment, dict):
                    raise ValueError(f"{path.name} 的 embodiment 必须是 YAML 字典")
                embodiment_params = embodiment.get("params") or {}
                if not isinstance(embodiment_params, dict):
                    raise ValueError(f"{path.name} 的 embodiment.params 必须是 YAML 字典")
                source_embodiment = str(
                    embodiment.get("registry_name") or embodiment.get("id") or ""
                )
                openflex_compatible = (
                    source_embodiment in {"droid_abs_joint_pos", "openflex"}
                    and not embodiment_params
                )
                if source_embodiment not in {"droid_abs_joint_pos", "openflex"}:
                    compatibility_note = f"当前不支持来源 embodiment：{source_embodiment or '未声明'}"
                elif embodiment_params:
                    compatibility_note = (
                        "包含 Droid 专用参数：" + ", ".join(sorted(embodiment_params))
                    )
                else:
                    compatibility_note = "可将来源 embodiment 替换为 OpenFlex"
                self.tasks[task_id] = ArenaTaskProfile(
                    task_id=task_id,
                    name=task_name,
                    description=description,
                    source_path=path.resolve(),
                    scene_id=scene.scene_id,
                    source_family=relative_path.parts[0],
                    source_embodiment=source_embodiment,
                    task_kinds=tuple(task_kinds),
                    openflex_compatible=openflex_compatible,
                    compatibility_note=compatibility_note,
                )

    def _add_scene(
        self, path: Path, data: dict, *, bundled_with_task: bool
    ) -> ArenaSceneProfile:
        relative_path = path.relative_to(self.root)
        scene_id = relative_path.with_suffix("").as_posix()
        existing = self.scenes.get(scene_id)
        if existing is not None:
            return existing

        background = data.get("background", {})
        if not isinstance(background, dict):
            raise ValueError(f"{path.name} 的 background 必须是 YAML 字典")
        object_ids = []
        for field in ("objects", "object_sets", "object_references"):
            values = data.get(field, []) or []
            if not isinstance(values, list):
                raise ValueError(f"{path.name} 的 {field} 必须是列表")
            for item in values:
                if not isinstance(item, dict) or not str(item.get("id", "")).strip():
                    raise ValueError(f"{path.name} 的 {field} 包含无效条目")
                object_ids.append(str(item["id"]).strip())

        embodiment = data.get("embodiment", {})
        if not isinstance(embodiment, dict):
            raise ValueError(f"{path.name} 的 embodiment 必须是 YAML 字典")
        embodiment_params = embodiment.get("params") or {}
        if not isinstance(embodiment_params, dict):
            raise ValueError(f"{path.name} 的 embodiment.params 必须是 YAML 字典")
        source_embodiment = str(
            embodiment.get("registry_name") or embodiment.get("id") or ""
        )
        openflex_compatible = (
            source_embodiment in {"droid_abs_joint_pos", "openflex"}
            and not embodiment_params
        )
        if source_embodiment not in {"droid_abs_joint_pos", "openflex"}:
            compatibility_note = (
                f"当前不支持来源 embodiment：{source_embodiment or '未声明'}"
            )
        elif embodiment_params:
            compatibility_note = (
                "包含 Droid 专用参数：" + ", ".join(sorted(embodiment_params))
            )
        else:
            compatibility_note = "可将来源 embodiment 替换为 OpenFlex"

        scene_name = str(
            data.get("scene_name")
            or (data.get("env_name") if bundled_with_task else None)
            or path.stem
        ).strip()
        self.scenes[scene_id] = ArenaSceneProfile(
            scene_id=scene_id,
            name=scene_name,
            source_path=path.resolve(),
            source_family=relative_path.parts[0],
            background_registry_name=str(
                background.get("registry_name") or background.get("id") or ""
            ),
            object_ids=tuple(object_ids),
            bundled_with_task=bundled_with_task,
            source_embodiment=source_embodiment,
            openflex_compatible=openflex_compatible,
            compatibility_note=compatibility_note,
        )
        return self.scenes[scene_id]

    def _discover_first_party_root(self, root: Path) -> None:
        """Load first-party OpenFlex profiles from ``configs/{scenes,tasks}``."""
        scenes_root = root / "scenes"
        tasks_root = root / "tasks"
        if not scenes_root.is_dir() and not tasks_root.is_dir():
            return
        for path in self._yaml_files(scenes_root):
            data = self._read_yaml(path)
            scene_id = str(data.get("scene_id") or path.stem).strip()
            if not scene_id:
                raise ValueError(f"{path.name} 的 scene_id 不能为空")
            self.scenes[scene_id] = ArenaSceneProfile(
                scene_id=scene_id,
                name=str(data.get("display_name") or scene_id).strip(),
                source_path=path.resolve(),
                source_family="openflex",
                background_registry_name="",
                object_ids=tuple(str(value) for value in data.get("object_ids", ())),
                bundled_with_task=False,
                source_embodiment="openflex",
                openflex_compatible=True,
                compatibility_note="第一方 OpenFlex 场景",
                first_party=True,
            )
        for path in self._yaml_files(tasks_root):
            data = self._read_yaml(path)
            task_id = str(data.get("task_id") or path.stem).strip()
            scene_id = str(data.get("scene_id") or "").strip()
            if not task_id or not scene_id:
                raise ValueError(f"{path.name} 必须声明 task_id 和 scene_id")
            if scene_id not in self.scenes:
                raise ValueError(f"{path.name} 引用未声明的 OpenFlex 场景：{scene_id}")
            randomization = data.get("randomization_keys", ()) or ()
            if not isinstance(randomization, (list, tuple)):
                raise ValueError(f"{path.name} 的 randomization_keys 必须是列表")
            kind = str(data.get("kind") or "").strip()
            self.tasks[task_id] = ArenaTaskProfile(
                task_id=task_id,
                name=str(data.get("display_name") or task_id).strip(),
                description=str(data.get("description") or task_id).strip(),
                source_path=path.resolve(),
                scene_id=scene_id,
                source_family="openflex",
                source_embodiment="openflex",
                task_kinds=(kind,) if kind else (),
                openflex_compatible=True,
                compatibility_note="第一方 OpenFlex 任务，使用本地 registry factory",
                first_party=True,
                factory=str(data.get("factory") or "").strip(),
                randomization_keys=tuple(str(value) for value in randomization),
            )

    def _resolve_external_yaml(self, task_path: Path, include: object) -> Path:
        if not isinstance(include, str) or not include.strip():
            raise ValueError(f"{task_path.name} 的 external_yaml 必须是相对 YAML 路径")
        relative = Path(include)
        if relative.is_absolute():
            raise ValueError(f"{task_path.name} 的 external_yaml 不能是绝对路径")
        resolved = (task_path.parent / relative).resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError(
                f"{task_path.name} 的 external_yaml 指向 Arena 配置目录之外：{include}"
            )
        if resolved.suffix.lower() not in {".yaml", ".yml"}:
            raise ValueError(f"{task_path.name} 的 external_yaml 必须指向 YAML 文件")
        return resolved

    @staticmethod
    def _yaml_files(directory: Path) -> tuple[Path, ...]:
        if not directory.is_dir():
            return ()
        return tuple(
            path
            for path in sorted((*directory.rglob("*.yaml"), *directory.rglob("*.yml")))
            if not (_IGNORED_DIRECTORY_NAMES & set(path.relative_to(directory).parts[:-1]))
        )

    @staticmethod
    def _read_yaml(path: Path) -> dict:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as error:
            raise ValueError(f"无法读取 Arena YAML {path.name}：{error}") from error
        if not isinstance(data, dict):
            raise ValueError(f"Arena YAML {path.name} 必须是 YAML 字典")
        return data
