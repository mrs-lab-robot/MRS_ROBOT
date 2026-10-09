"""Discover extended randomization options from Arena YAMLs and catalog.

This module supplements reset_randomization.yaml by inferring additional
randomizable parameters from scene objects and task profiles.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .arena_yaml_catalog import ArenaYamlCatalog, ArenaSceneProfile, ArenaTaskProfile


@dataclass(frozen=True)
class RandomizationOption:
    """A single randomizable parameter."""
    key: str  # unique identifier: "object:cube:xy", "light:intensity", "robot:pose"
    category: str  # "object", "light", "robot", "appearance"
    label: str  # display text: "方块：XY 位置"
    range_text: str  # human-readable range: "±0.03 m"
    default_enabled: bool = False
    range_data: dict[str, Any] | None = None  # structured range for backend


@dataclass(frozen=True)
class RandomizationGroup:
    """A logical group of randomization options."""
    category: str
    title: str  # "物体随机", "光照随机", "机器人初始", "外观随机"
    options: tuple[RandomizationOption, ...]


class ArenaRandomizationDiscovery:
    """Discover all possible randomization options for a scene/task."""

    def __init__(self, catalog: ArenaYamlCatalog):
        self.catalog = catalog

    def discover(
        self,
        scene_id: str | None,
        task_id: str | None,
        declared_randomization: dict,
    ) -> tuple[RandomizationGroup, ...]:
        """
        Discover all randomization options for the given scene/task.

        Args:
            scene_id: Current scene ID
            task_id: Current task ID (can be None)
            declared_randomization: From reset_randomization.yaml

        Returns:
            Tuple of randomization groups
        """
        groups: list[RandomizationGroup] = []

        # 1. 物体随机 - 基于场景中的物体
        object_options = self._discover_object_randomization(
            scene_id, task_id, declared_randomization
        )
        if object_options:
            groups.append(RandomizationGroup(
                category="object",
                title="物体随机",
                options=tuple(object_options),
            ))

        # 2. 光照随机
        light_options = self._discover_light_randomization(
            scene_id, task_id, declared_randomization
        )
        if light_options:
            groups.append(RandomizationGroup(
                category="light",
                title="光照随机",
                options=tuple(light_options),
            ))

        # 3. 机器人初始状态（保守：仅当任务明确支持时）
        robot_options = self._discover_robot_randomization(
            scene_id, task_id, declared_randomization
        )
        if robot_options:
            groups.append(RandomizationGroup(
                category="robot",
                title="机器人初始状态",
                options=tuple(robot_options),
            ))

        # 4. 外观随机（保守：仅当任务keys明确包含"appearance"时）
        appearance_options = self._discover_appearance_randomization(
            scene_id, task_id, declared_randomization
        )
        if appearance_options:
            groups.append(RandomizationGroup(
                category="appearance",
                title="外观随机",
                options=tuple(appearance_options),
            ))

        return tuple(groups)

    def _discover_object_randomization(
        self,
        scene_id: str | None,
        task_id: str | None,
        declared: dict,
    ) -> list[RandomizationOption]:
        """Discover object randomization from scene objects + declared ranges."""
        options = []
        if not scene_id or scene_id not in self.catalog.scenes:
            return options

        scene = self.catalog.scenes[scene_id]
        task = self.catalog.tasks.get(task_id) if task_id else None
        task_keys = set(task.randomization_keys) if task else set()
        declared_objects = declared.get("objects", {})

        # 优先使用已声明的物体
        effective_objects = set(declared_objects.keys())

        # 如果场景有object_ids，使用它们
        if scene.object_ids:
            effective_objects.update(scene.object_ids)

        # 如果任务声明支持"objects"随机但没有具体物体，根据任务类型推断
        if not effective_objects and "objects" in task_keys:
            if task:
                # 从任务类型推断可能的物体
                kind_to_objects = {
                    "pick_cube": ["cube"],
                    "pick": ["target_object"],
                    "dual_arm_box_transport": ["transport_box"],
                    "transport": ["transport_object"],
                    "push": ["push_object"],
                }
                for kind in task.task_kinds:
                    if kind in kind_to_objects:
                        effective_objects.update(kind_to_objects[kind])

        # 如果还是没有，使用通用名称
        if not effective_objects and "objects" in task_keys:
            effective_objects = {"target_object"}

        # 对每个物体生成随机选项
        for obj_id in sorted(effective_objects):
            obj_declared = declared_objects.get(obj_id, {})

            # XY 位置
            has_xy_declared = "position_xy_m" in obj_declared
            if has_xy_declared or "objects" in task_keys:
                xy_range = obj_declared.get("position_xy_m", [-0.03, 0.03])
                low, high = xy_range
                range_text = (
                    f"±{abs(high):.2f} m"
                    if low == -high
                    else f"[{low:+.2f}, {high:+.2f}] m"
                )
                options.append(RandomizationOption(
                    key=f"object:{obj_id}:xy",
                    category="object",
                    label=f"{obj_id}：XY 位置",
                    range_text=range_text,
                    default_enabled=has_xy_declared,
                    range_data={"position_xy_m": list(xy_range)},
                ))

            # 偏航角
            has_yaw_declared = "yaw_deg" in obj_declared
            if has_yaw_declared or "objects" in task_keys:
                yaw_range = obj_declared.get("yaw_deg", [-15, 15])
                low, high = yaw_range
                range_text = f"[{low:+g}°, {high:+g}°]"
                options.append(RandomizationOption(
                    key=f"object:{obj_id}:yaw",
                    category="object",
                    label=f"{obj_id}：偏航角",
                    range_text=range_text,
                    default_enabled=has_yaw_declared,
                    range_data={"yaw_deg": list(yaw_range)},
                ))

            # Z 位置（保守：仅当声明时）
            if "position_z_m" in obj_declared:
                z_range = obj_declared["position_z_m"]
                low, high = z_range
                range_text = f"[{low:+.2f}, {high:+.2f}] m"
                options.append(RandomizationOption(
                    key=f"object:{obj_id}:z",
                    category="object",
                    label=f"{obj_id}：Z 位置",
                    range_text=range_text,
                    default_enabled=True,
                    range_data={"position_z_m": list(z_range)},
                ))

        return options

    def _discover_light_randomization(
        self,
        scene_id: str | None,
        task_id: str | None,
        declared: dict,
    ) -> list[RandomizationOption]:
        """Discover light randomization by detecting real light prims."""
        options = []
        task = self.catalog.tasks.get(task_id) if task_id else None
        task_keys = set(task.randomization_keys) if task else set()
        declared_light = declared.get("light", {})

        # 灯光 prim：优先用一方声明里作者确认的 prim_path；声明没给时才回退扫描场景/任务 YAML
        detected_light_path = declared_light.get("prim_path") or self._detect_light_prim(scene_id, task_id)

        # 只有检测到真实灯光 prim 才列出灯光随机项
        if detected_light_path and (declared_light or "light" in task_keys):
            intensity = declared_light.get("intensity", [1000, 2200])
            low, high = intensity
            options.append(RandomizationOption(
                key="light:intensity",
                category="light",
                label=f"灯光强度",
                range_text=f"{low:g}–{high:g}",
                default_enabled=bool(declared_light),
                range_data={
                    "prim_path": detected_light_path,
                    "intensity": [low, high],
                },
            ))

        # 光照颜色（保守：仅当声明时且检测到灯光）
        if detected_light_path and "color" in declared_light:
            options.append(RandomizationOption(
                key="light:color",
                category="light",
                label="灯光颜色",
                range_text="随机色温",
                default_enabled=True,
                range_data=declared_light.get("color"),
            ))

        return options

    def _detect_light_prim(
        self,
        scene_id: str | None,
        task_id: str | None,
    ) -> str | None:
        """
        检测场景中真实的灯光 prim 路径。

        策略：
        1. 从场景 YAML 中查找 light/dome_light/distant_light 相关配置
        2. 从任务 YAML 中查找（如果任务与场景绑定）
        3. 返回检测到的第一个灯光路径，未检测到返回 None
        """
        if not scene_id or scene_id not in self.catalog.scenes:
            return None

        scene = self.catalog.scenes[scene_id]
        task = self.catalog.tasks.get(task_id) if task_id else None

        # 从场景 YAML 查找灯光定义
        detected_path = self._scan_yaml_for_light(scene.source_path)
        if detected_path:
            return detected_path

        # 从任务 YAML 查找（如果绑定）
        if task and scene.bundled_with_task:
            detected_path = self._scan_yaml_for_light(task.source_path)
            if detected_path:
                return detected_path

        return None

    def _scan_yaml_for_light(self, yaml_path: Path) -> str | None:
        """
        扫描 YAML 文件查找灯光 prim 路径。

        查找模式：
        - lighting: ... 顶层配置
        - lights: [...] 列表
        - background.lighting: ...
        - 任何包含 light/dome_light/distant_light 的 prim_path 或 prim_name
        """
        try:
            with open(yaml_path, encoding='utf-8') as f:
                data = yaml.safe_load(f)
        except (OSError, yaml.YAMLError):
            return None

        if not isinstance(data, dict):
            return None

        # 1. 顶层 lighting 配置
        if "lighting" in data:
            light_config = data["lighting"]
            if isinstance(light_config, dict):
                path = light_config.get("prim_path") or light_config.get("prim_name")
                if path and isinstance(path, str):
                    return self._normalize_light_path(path)

        # 2. 顶层 lights 列表
        if "lights" in data:
            lights = data["lights"]
            if isinstance(lights, list) and lights:
                first_light = lights[0]
                if isinstance(first_light, dict):
                    path = first_light.get("prim_path") or first_light.get("prim_name")
                    if path and isinstance(path, str):
                        return self._normalize_light_path(path)

        # 3. background.lighting
        background = data.get("background", {})
        if isinstance(background, dict) and "lighting" in background:
            light_config = background["lighting"]
            if isinstance(light_config, dict):
                path = light_config.get("prim_path") or light_config.get("prim_name")
                if path and isinstance(path, str):
                    return self._normalize_light_path(path)

        # 4. 递归查找任何包含 light 的 prim_path/prim_name
        def find_light_in_dict(obj: Any, depth: int = 0) -> str | None:
            if depth > 5:  # 防止过深递归
                return None
            if not isinstance(obj, dict):
                return None
            for key, value in obj.items():
                if key in ("prim_path", "prim_name") and isinstance(value, str):
                    lower = value.lower()
                    if any(keyword in lower for keyword in ["light", "dome", "distant"]):
                        return self._normalize_light_path(value)
                if isinstance(value, dict):
                    result = find_light_in_dict(value, depth + 1)
                    if result:
                        return result
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict):
                            result = find_light_in_dict(item, depth + 1)
                            if result:
                                return result
            return None

        return find_light_in_dict(data)

    def _normalize_light_path(self, path: str) -> str:
        """规范化灯光 prim 路径，确保以 / 开头。"""
        path = path.strip()
        if not path.startswith("/"):
            path = f"/World/{path}"
        return path

    def _discover_robot_randomization(
        self,
        scene_id: str | None,
        task_id: str | None,
        declared: dict,
    ) -> list[RandomizationOption]:
        """Discover robot initial state randomization (conservative)."""
        options = []
        task = self.catalog.tasks.get(task_id) if task_id else None
        task_keys = set(task.randomization_keys) if task else set()
        declared_robot = declared.get("robot", {})

        # 机器人初始XY（仅当任务明确支持时）
        if "robot_pose" in task_keys or declared_robot:
            xy_range = declared_robot.get("position_xy_m", [-0.05, 0.05])
            low, high = xy_range
            range_text = f"±{abs(high):.2f} m"
            options.append(RandomizationOption(
                key="robot:xy",
                category="robot",
                label="机器人：基座 XY",
                range_text=range_text,
                default_enabled=bool(declared_robot),
                range_data={"position_xy_m": list(xy_range)},
            ))

        # 机器人初始偏航（仅当任务明确支持时）
        if "robot_pose" in task_keys or "yaw_deg" in declared_robot:
            yaw_range = declared_robot.get("yaw_deg", [-10, 10])
            low, high = yaw_range
            range_text = f"[{low:+g}°, {high:+g}°]"
            options.append(RandomizationOption(
                key="robot:yaw",
                category="robot",
                label="机器人：基座偏航",
                range_text=range_text,
                default_enabled="yaw_deg" in declared_robot,
                range_data={"yaw_deg": list(yaw_range)},
            ))

        return options

    def _discover_appearance_randomization(
        self,
        scene_id: str | None,
        task_id: str | None,
        declared: dict,
    ) -> list[RandomizationOption]:
        """Discover appearance randomization (conservative)."""
        options = []
        task = self.catalog.tasks.get(task_id) if task_id else None
        task_keys = set(task.randomization_keys) if task else set()

        # 外观随机（仅当任务明确支持"appearance"键时）
        if "appearance" in task_keys:
            options.append(RandomizationOption(
                key="appearance:material",
                category="appearance",
                label="物体材质",
                range_text="随机材质库",
                default_enabled=False,
                range_data=None,
            ))
            options.append(RandomizationOption(
                key="appearance:texture",
                category="appearance",
                label="物体纹理",
                range_text="随机纹理库",
                default_enabled=False,
                range_data=None,
            ))

        return options


def generate_scene_summary(scene: ArenaSceneProfile) -> str:
    """Generate a one-sentence summary for a scene."""
    scene_id_lower = scene.scene_id.lower()

    # 特定场景类型识别
    if "navigation" in scene_id_lower:
        return "移动底盘导航场景"
    if "box_transport" in scene_id_lower:
        return "双臂箱子搬运场景"

    # 基于物体生成描述
    if not scene.object_ids:
        bg = scene.background_registry_name or '空白场景'
        return bg

    obj_count = len(scene.object_ids)

    # 物体中文名映射
    object_names = {
        "apple": "苹果", "bagel": "百吉饼", "banana": "香蕉",
        "bbq_sauce_bottle": "烧烤酱瓶", "bowl": "碗", "butter": "黄油",
        "cube": "方块", "fruit": "水果", "mug": "马克杯",
        "mustard": "芥末瓶", "plate": "盘子", "raisin_box": "葡萄干盒",
        "rubiks_cube": "魔方", "transport_box": "搬运箱",
    }

    def get_object_name(obj_id: str) -> str:
        if obj_id in object_names:
            return object_names[obj_id]
        # 处理编号物体 (如 bagel_1, apple_2)
        for prefix in ("bagel_", "apple_", "banana_"):
            if obj_id.startswith(prefix) and obj_id[len(prefix):].isdigit():
                base = prefix[:-1]
                return f"{object_names.get(base, base)} {obj_id[len(prefix):]}"
        return obj_id.replace("_", " ")

    obj_names = [get_object_name(oid) for oid in scene.object_ids[:3]]
    obj_display = "、".join(obj_names)
    if obj_count > 3:
        obj_display += f" 等 {obj_count} 种物体"
    elif obj_count == 1:
        return f"包含 {obj_display}"
    else:
        return f"包含 {obj_display}"

    return f"包含 {obj_display}，供场景任务操作"


def generate_task_summary(task: ArenaTaskProfile) -> str:
    """Generate a one-sentence summary for a task."""
    # 优先使用任务描述
    if task.description and task.description != task.name:
        # 移除末尾的句号
        return task.description.rstrip("。；")

    # 从 task_id 和 task_kinds 自动生成
    task_id_lower = task.task_id.lower()
    combined = f"{task_id_lower} {' '.join(str(k).lower() for k in task.task_kinds)}"

    if "navigation" in combined or "goal" in combined:
        return "驱动移动底盘驶向目标位姿"
    if "box_transport" in combined or "transport_box" in combined:
        return "双臂抓取箱子、搬运到目标位置并释放"
    if "pick_cube" in combined:
        return "从桌面抓取方块并完成抬升"

    # 从 task_kinds 映射
    if task.task_kinds:
        kind = task.task_kinds[0]
        kind_map = {
            "pick": "抓取物体",
            "place": "放置物体",
            "push": "推动物体",
            "navigate": "导航到目标点",
            "transport": "运输物体",
        }
        mapped = kind_map.get(kind)
        if mapped:
            return mapped

    return "执行操作任务"
