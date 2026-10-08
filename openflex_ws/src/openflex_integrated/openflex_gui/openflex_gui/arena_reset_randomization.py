"""Read first-party, per-scene declarations for Arena reset randomization."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml


_RANGE_FIELDS = {"position_xy_m", "yaw_deg"}


class ArenaResetRandomizationCatalog:
    """Validated, read-only reset randomization declarations keyed by YAML id."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, yaml.YAMLError) as error:
            raise ValueError(f"无法读取 Arena 复位随机化配置：{error}") from error
        self._data = self._validate_document(data or {})

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> "ArenaResetRandomizationCatalog":
        catalog = cls.__new__(cls)
        catalog.path = None
        catalog._data = cls._validate_document(data)
        return catalog

    def for_selection(
        self, *, scene_id: str | None, task_id: str | None = None
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {"objects": {}}
        scenes = self._data.get("scenes", {})
        tasks = self._data.get("tasks", {})
        if scene_id:
            self._merge_declaration(merged, scenes.get(scene_id, {}))
        if task_id:
            self._merge_declaration(merged, tasks.get(task_id, {}))
        if not merged["objects"]:
            merged.pop("objects")
        return merged

    @classmethod
    def _validate_document(cls, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("复位随机化 YAML 顶层必须是字典")
        unsupported = set(data) - {"version", "scenes", "tasks"}
        if unsupported:
            raise ValueError(f"复位随机化 YAML 包含不支持字段：{', '.join(sorted(unsupported))}")
        version = data.get("version", 1)
        if version != 1:
            raise ValueError(f"不支持的复位随机化配置版本：{version}")
        normalized: dict[str, Any] = {"version": 1, "scenes": {}, "tasks": {}}
        for section in ("scenes", "tasks"):
            entries = data.get(section, {})
            if not isinstance(entries, dict):
                raise ValueError(f"复位随机化 {section} 必须是字典")
            for profile_id, declaration in entries.items():
                if not isinstance(profile_id, str) or not profile_id.strip():
                    raise ValueError(f"复位随机化 {section} 配置 ID 不能为空")
                normalized[section][profile_id] = cls._validate_declaration(
                    declaration, f"{section}.{profile_id}"
                )
        return normalized

    @classmethod
    def _validate_declaration(cls, declaration: Any, path: str) -> dict[str, Any]:
        if not isinstance(declaration, dict):
            raise ValueError(f"{path} 必须是字典")
        unsupported = set(declaration) - {"objects", "light"}
        if unsupported:
            raise ValueError(f"{path} 包含不支持字段：{', '.join(sorted(unsupported))}")
        result: dict[str, Any] = {}
        objects = declaration.get("objects", {})
        if not isinstance(objects, dict):
            raise ValueError(f"{path}.objects 必须是字典")
        normalized_objects = {}
        for object_id, options in objects.items():
            if not isinstance(object_id, str) or not object_id.strip() or not isinstance(options, dict):
                raise ValueError(f"{path}.objects 包含无效对象声明")
            unsupported_options = set(options) - _RANGE_FIELDS
            if unsupported_options:
                raise ValueError(
                    f"{path}.objects.{object_id} 包含不支持的随机化："
                    f"{', '.join(sorted(unsupported_options))}"
                )
            normalized_options = {}
            for field, bounds in options.items():
                normalized_options[field] = cls._range(bounds, f"{path}.objects.{object_id}.{field}")
                low, high = normalized_options[field]
                if field == "yaw_deg" and (low < -180 or high > 180):
                    raise ValueError(f"{path}.objects.{object_id}.yaw_deg 范围必须位于 [-180, 180]")
                if field == "position_xy_m" and (low < -1 or high > 1):
                    raise ValueError(f"{path}.objects.{object_id}.position_xy_m 范围必须位于 [-1, 1] 米")
            if normalized_options:
                normalized_objects[object_id] = normalized_options
        if normalized_objects:
            result["objects"] = normalized_objects

        light = declaration.get("light")
        if light is not None:
            if not isinstance(light, dict) or set(light) != {"prim_path", "intensity"}:
                raise ValueError(f"{path}.light 必须声明 prim_path 和 intensity")
            prim_path = light.get("prim_path")
            if not isinstance(prim_path, str) or not prim_path.startswith("/"):
                raise ValueError(f"{path}.light.prim_path 必须是绝对 USD Prim 路径")
            intensity = cls._range(light.get("intensity"), f"{path}.light.intensity")
            if intensity[0] < 0 or intensity[1] > 100000:
                raise ValueError(f"{path}.light.intensity 范围必须位于 [0, 100000]")
            result["light"] = {"prim_path": prim_path, "intensity": intensity}
        return result

    @staticmethod
    def _range(value: Any, path: str) -> list[float]:
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError(f"{path} 必须是 [最小值, 最大值] 范围")
        try:
            low, high = float(value[0]), float(value[1])
        except (TypeError, ValueError) as error:
            raise ValueError(f"{path} 范围必须是数字") from error
        if not (-float("inf") < low < float("inf") and -float("inf") < high < float("inf")):
            raise ValueError(f"{path} 范围必须是有限数值")
        if low > high:
            raise ValueError(f"{path} 范围的最小值不能大于最大值")
        return [low, high]

    @staticmethod
    def _merge_declaration(target: dict[str, Any], declaration: dict[str, Any]) -> None:
        for object_id, options in declaration.get("objects", {}).items():
            target.setdefault("objects", {}).setdefault(object_id, {}).update(deepcopy(options))
        if "light" in declaration:
            target["light"] = deepcopy(declaration["light"])
