"""Per-episode USD component randomization for Isaac Sim demonstrations."""

from __future__ import annotations

import json
import math
import random
import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen


_PRIM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_POSE_FIELDS = ("x", "y", "z", "roll", "pitch", "yaw")
_RANGE_FIELDS = {"x_m": "x", "y_m": "y", "z_m": "z"}
_ARENA_ASSET_HOST = "omniverse-content-staging.s3-us-west-2.amazonaws.com"
_ARENA_ASSET_PREFIX = "/Assets/Isaac/6.0/Isaac/IsaacLab/Arena/"


def _finite_number(value: object, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须是有限数值")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是有限数值") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} 必须是有限数值")
    return number


def _post_json(url: str, payload: dict, timeout: float) -> dict:
    request = Request(
        url,
        data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("Isaac Sim 返回的场景更新响应格式无效")
    return result


def _validate_api_root(api_root: str) -> str:
    value = str(api_root).strip().rstrip("/")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Isaac Sim 场景 API 必须使用本机回环地址")
    if parsed.port is None or not 1 <= parsed.port <= 65535:
        raise ValueError("Isaac Sim 场景 API 端口无效")
    return value


def _valid_usd_path(value: str) -> bool:
    if value.startswith("/"):
        return True
    try:
        parsed = urlsplit(value)
        decoded_path = unquote(parsed.path)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.netloc == _ARENA_ASSET_HOST
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
        and decoded_path.startswith(_ARENA_ASSET_PREFIX)
        and ".." not in PurePosixPath(decoded_path).parts
        and PurePosixPath(decoded_path).suffix.lower() in {".usd", ".usda"}
    )


def apply_environment_reset(
    assets: str | list[dict] | None,
    api_root: str = "http://127.0.0.1:8085",
    *,
    post_json=None,
    rng: random.Random | None = None,
    timeout: float = 30.0,
) -> list[dict]:
    """Resample and reapply each configured prim before the next episode."""
    if assets is None or assets == "":
        return []
    try:
        profiles = json.loads(assets) if isinstance(assets, str) else assets
    except json.JSONDecodeError as exc:
        raise ValueError(f"回合复位场景配置不是有效 JSON：{exc}") from exc
    if not isinstance(profiles, list):
        raise ValueError("回合复位场景配置必须是列表")
    if not profiles:
        return []

    endpoint = _validate_api_root(api_root) + "/add_usd"
    sender = post_json or _post_json
    generator = rng or random.SystemRandom()
    applied = []
    for profile in profiles:
        if not isinstance(profile, dict):
            raise ValueError("回合复位资产配置必须是字典")
        usd_path = str(profile.get("usd_path", "")).strip()
        prim_name = str(profile.get("prim_name", "")).strip()
        if not _valid_usd_path(usd_path):
            raise ValueError("回合复位 USD 路径必须是绝对路径或允许的 Arena USD 地址")
        if not _PRIM_NAME.fullmatch(prim_name):
            raise ValueError(f"回合复位 USD prim 名称无效：{prim_name}")
        pose = profile.get("pose", {})
        randomization = profile.get("randomization", {})
        if not isinstance(pose, dict) or not isinstance(randomization, dict):
            raise ValueError(f"{prim_name} 的 pose/randomization 配置无效")
        if not randomization.get("enabled", False):
            continue

        payload = {"usd_path": usd_path, "prim_name": prim_name}
        for field in _POSE_FIELDS:
            payload[field] = _finite_number(pose.get(field, 0.0), f"{prim_name}.{field}")
        for range_key, pose_key in _RANGE_FIELDS.items():
            bounds = randomization.get(range_key)
            if bounds is None:
                continue
            if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                raise ValueError(f"{prim_name}.{range_key} 必须是 [最小值, 最大值]")
            low = _finite_number(bounds[0], f"{prim_name}.{range_key}[0]")
            high = _finite_number(bounds[1], f"{prim_name}.{range_key}[1]")
            if low > high:
                raise ValueError(f"{prim_name}.{range_key} 最小值不能大于最大值")
            payload[pose_key] = generator.uniform(low, high)
        yaw_bounds = randomization.get("yaw_deg")
        if yaw_bounds is not None:
            if not isinstance(yaw_bounds, (list, tuple)) or len(yaw_bounds) != 2:
                raise ValueError(f"{prim_name}.yaw_deg 必须是 [最小值, 最大值]")
            low = _finite_number(yaw_bounds[0], f"{prim_name}.yaw_deg[0]")
            high = _finite_number(yaw_bounds[1], f"{prim_name}.yaw_deg[1]")
            if low > high:
                raise ValueError(f"{prim_name}.yaw_deg 最小值不能大于最大值")
            payload["yaw"] = math.radians(generator.uniform(low, high))

        response = sender(endpoint, payload, timeout)
        if not response.get("success"):
            raise RuntimeError(f"仿真拒绝复位场景资产 {prim_name}：{response}")
        applied.append(payload)
    return applied
