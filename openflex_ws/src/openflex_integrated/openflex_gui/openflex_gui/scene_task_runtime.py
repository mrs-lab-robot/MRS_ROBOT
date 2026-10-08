"""Build commands that compose YAML-defined scene USD assets in Isaac Sim."""

from __future__ import annotations

import json
import math
import re
import shlex
from pathlib import PurePosixPath

from .isaacsim_workflow import IsaacSimCommand, IsaacSimCommandBuilder, IsaacSimConfig
from .scene_task_configs import resolve_scene_asset_path


ISAACSIM_REST_API_PORT = 8085
_PRIM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_POSE_FIELDS = ("x", "y", "z", "roll", "pitch", "yaw")
_ARENA_PROFILE_ID = re.compile(r"^arena_[a-z0-9_-]{1,58}$")


class ArenaSceneManifestCommandBuilder:
    """Run Arena's graph/relation resolver locally and emit a GUI import manifest."""

    @staticmethod
    def build_export(
        *,
        python_path: str,
        simulation_repo_root: str,
        scene_yaml: str,
        task_yaml: str,
        scene_id: str,
        task_id: str,
        source_scene_yaml: str,
        source_task_yaml: str,
        output_path: str,
        x_offset_m: float = 1.05,
        placement_seed: int = 42,
    ) -> IsaacSimCommand:
        paths = {
            "Arena Python": python_path,
            "MRS_ROBOT_sim root": simulation_repo_root,
            "Arena scene YAML": scene_yaml,
            "Manifest output": output_path,
        }
        if task_yaml.strip():
            paths["Arena task YAML"] = task_yaml
        for label, value in paths.items():
            if not PurePosixPath(value.strip()).is_absolute():
                raise ValueError(f"{label} 必须是绝对路径")
        for label, value in (
            ("scene ID", scene_id),
            ("task ID", task_id),
        ):
            if not _ARENA_PROFILE_ID.fullmatch(value):
                raise ValueError(f"Arena {label} 格式无效：{value}")
        for label, value in (
            ("source scene YAML", source_scene_yaml),
            ("source task YAML", source_task_yaml),
        ):
            if value and (PurePosixPath(value).is_absolute() or ".." in PurePosixPath(value).parts):
                raise ValueError(f"Arena {label} 必须是环境配置目录内的相对路径")
        try:
            offset = float(x_offset_m)
        except (TypeError, ValueError) as exc:
            raise ValueError("Arena scene X offset 必须是有限数值") from exc
        if isinstance(x_offset_m, bool) or not math.isfinite(offset):
            raise ValueError("Arena scene X offset 必须是有限数值")
        if isinstance(placement_seed, bool) or not isinstance(placement_seed, int):
            raise ValueError("Arena placement seed 必须是整数")

        arguments = [
            "-u", "PYTHONPATH",
            "-u", "LD_LIBRARY_PATH",
            "MPLCONFIGDIR=/tmp",
            f"MRS_ROBOT_SIM_ROOT={simulation_repo_root.strip()}",
            python_path.strip(),
            "-m", "mrs_arena.compat.export_scene_manifest",
            "--scene-yaml", scene_yaml.strip(),
            "--scene-id", scene_id,
            "--task-id", task_id,
            "--source-scene-yaml", source_scene_yaml,
            "--output", output_path.strip(),
            "--x-offset-m", str(offset),
            "--placement-seed", str(placement_seed),
        ]
        if task_yaml.strip():
            arguments.extend(("--task-yaml", task_yaml.strip()))
        if source_task_yaml:
            arguments.extend(("--source-task-yaml", source_task_yaml))
        return IsaacSimCommand("/usr/bin/env", arguments)


class SceneTaskCommandBuilder:
    """Replace the GUI-managed environment layer on an active Isaac Sim stage."""

    @classmethod
    def build_import(
        cls,
        simulation: IsaacSimConfig,
        assets: list[dict],
    ) -> IsaacSimCommand:
        IsaacSimCommandBuilder._validate(simulation)
        if not isinstance(assets, list) or not assets:
            raise ValueError("环境配置至少需要一个 USD 资产")

        payloads = []
        seen_prims = set()
        for asset in assets:
            if not isinstance(asset, dict):
                raise ValueError("环境资产配置格式无效")
            prim_name = str(asset.get("prim_name", "")).strip()
            if not _PRIM_NAME.fullmatch(prim_name) or not prim_name.startswith("MRS_"):
                raise ValueError(f"环境 USD prim 名称必须是 MRS_ 前缀标识符：{prim_name}")
            if prim_name in seen_prims:
                raise ValueError(f"环境配置中的 USD prim 名称重复：{prim_name}")
            seen_prims.add(prim_name)
            usd_path = resolve_scene_asset_path(
                simulation.repo_root, str(asset.get("asset", ""))
            )
            pose = asset.get("pose", {})
            if not isinstance(pose, dict):
                raise ValueError(f"{prim_name} 的位姿必须是字典")
            payload = {"usd_path": usd_path, "prim_name": prim_name}
            for key in _POSE_FIELDS:
                value = pose.get(key, 0.0)
                if isinstance(value, bool):
                    raise ValueError(f"{prim_name} 的位姿 {key} 必须是有限数值")
                try:
                    number = float(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"{prim_name} 的位姿 {key} 必须是有限数值"
                    ) from exc
                if not math.isfinite(number):
                    raise ValueError(f"{prim_name} 的位姿 {key} 必须是有限数值")
                payload[key] = number
            if "scale" in asset:
                scale = asset["scale"]
                if not isinstance(scale, (list, tuple)) or len(scale) != 3:
                    raise ValueError(f"{prim_name} 的 scale 必须包含三个正数")
                scale_values = []
                for value in scale:
                    if isinstance(value, bool):
                        raise ValueError(f"{prim_name} 的 scale 必须包含三个正数")
                    try:
                        number = float(value)
                    except (TypeError, ValueError) as exc:
                        raise ValueError(
                            f"{prim_name} 的 scale 必须包含三个正数"
                        ) from exc
                    if not math.isfinite(number) or number <= 0:
                        raise ValueError(f"{prim_name} 的 scale 必须包含三个正数")
                    scale_values.append(number)
                payload["scale"] = scale_values
            payloads.append(payload)

        script = IsaacSimCommandBuilder._runtime_script(simulation)
        rest_root = f"http://127.0.0.1:{ISAACSIM_REST_API_PORT}"
        lines = [
            f'curl --fail --silent --show-error --max-time 5 {shlex.quote(rest_root + "/health")} >/dev/null '
            '|| { echo "Isaac Sim REST API 未就绪；请先启动机器人仿真" >&2; exit 8; }',
        ]
        for payload in payloads:
            usd_path = payload["usd_path"]
            if usd_path.startswith("https://"):
                lines.append(
                    "curl --head --location --fail --silent --show-error "
                    f"--max-time 20 {shlex.quote(usd_path)} >/dev/null "
                    f'|| {{ echo "Arena USD 不可访问：{usd_path}" >&2; exit 7; }}'
                )
            else:
                lines.append(
                    f'test -f {shlex.quote(usd_path)} '
                    f'|| {{ echo "场景 USD 不存在：{usd_path}" >&2; exit 7; }}'
                )
            lines.append(f'echo "[场景加载] {payload["prim_name"]}"')
        encoded = json.dumps(
            {"assets": payloads}, ensure_ascii=False, separators=(",", ":")
        )
        lines.append(
            f'curl --fail --silent --show-error --max-time 180 '
            f'-H "Content-Type: application/json" -d {shlex.quote(encoded)} '
            f'{shlex.quote(rest_root + "/set_environment")}'
        )
        lines.append('echo "SCENE_TASK_ENVIRONMENT_READY"')
        script += "\n" + "\n".join(lines)
        return IsaacSimCommandBuilder._command(simulation, script, tty=False)
