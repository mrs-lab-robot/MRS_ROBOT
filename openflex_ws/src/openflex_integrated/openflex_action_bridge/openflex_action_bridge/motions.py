"""Taught-motion library: read index.json and replay keyframes.

This is the main-repository copy of the former voice-side motion library. The
data directory is configurable and defaults to the existing location used by
the control console, so already recorded motions keep working.
"""

from __future__ import annotations

import json
import os

ARM_JOINTS = 7
DEFAULT_MOTIONS_DIR = os.path.expanduser("~/respeaker_fw/motions")


def index_file(motions_dir: str) -> str:
    return os.path.join(os.path.expanduser(motions_dir), "index.json")


def load_index(motions_dir: str) -> dict:
    try:
        with open(index_file(motions_dir), encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def list_motions(motions_dir: str) -> list[dict]:
    """Return [{'key','name','phrases','arm','duration'}, ...] for the bridge."""
    out = []
    for key, meta in load_index(motions_dir).items():
        if not isinstance(meta, dict):
            continue
        out.append({
            "key": key,
            "name": meta.get("name", key),
            "phrases": meta.get("phrases", []),
            "arm": meta.get("arm", "left"),
            "duration": meta.get("duration", 0.0),
        })
    return out


def load_motion(motions_dir: str, key: str) -> dict | None:
    meta = load_index(motions_dir).get(key)
    if not isinstance(meta, dict):
        return None
    path = os.path.join(os.path.expanduser(motions_dir), meta.get("file", key + ".json"))
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def trim_static(frames: list[dict], eps: float = 0.02, pad: float = 0.3) -> list[dict]:
    """Drop leading/trailing still frames, keeping ``pad`` seconds of margin."""
    if len(frames) < 3:
        return frames
    base = frames[0]["joints"]
    first = last = None
    for index, frame in enumerate(frames):
        dev = max(abs(a - b) for a, b in zip(frame["joints"], base))
        if dev > eps:
            if first is None:
                first = index
            last = index
    if first is None:
        return frames
    t0 = max(0.0, frames[first]["t"] - pad)
    t1 = frames[last]["t"] + pad
    out = [frame for frame in frames if t0 <= frame["t"] <= t1]
    if not out:
        return frames
    base_t = out[0]["t"]
    for frame in out:
        frame["t"] = round(frame["t"] - base_t, 4)
    return out


def interp(frames: list[dict], t: float) -> tuple[list[float], float]:
    """Linear interpolation at time ``t``; returns (joints[7], gripper)."""
    if t <= frames[0]["t"]:
        return list(frames[0]["joints"]), float(frames[0]["gripper"])
    if t >= frames[-1]["t"]:
        return list(frames[-1]["joints"]), float(frames[-1]["gripper"])
    lo, hi = 0, len(frames) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if frames[mid]["t"] <= t:
            lo = mid
        else:
            hi = mid
    a, b = frames[lo], frames[hi]
    span = b["t"] - a["t"]
    weight = 0.0 if span <= 1e-9 else (t - a["t"]) / span
    joints = [a["joints"][i] + (b["joints"][i] - a["joints"][i]) * weight
              for i in range(ARM_JOINTS)]
    gripper = a["gripper"] + (b["gripper"] - a["gripper"]) * weight
    return joints, gripper


def validate_motion(data: dict) -> str:
    """Return an error string, or an empty string when the data is usable."""
    arm = data.get("arm", "left")
    if arm not in ("left", "right"):
        return "动作数据没有指定有效的左右臂"
    frames = data.get("keyframes")
    if not isinstance(frames, list) or not frames:
        return "动作数据没有关键帧"
    last_t = -1.0
    for frame in frames:
        if not isinstance(frame, dict):
            return "动作关键帧格式错误"
        joints = frame.get("joints")
        if not isinstance(joints, list) or len(joints) != ARM_JOINTS:
            return "动作关键帧不是 7 个臂关节"
        if not all(isinstance(value, (int, float)) for value in joints):
            return "动作关键帧包含非数值"
        t = frame.get("t")
        if not isinstance(t, (int, float)) or t < last_t:
            return "动作关键帧时间非递增"
        last_t = t
        gripper = frame.get("gripper", 0.0)
        if not isinstance(gripper, (int, float)):
            return "动作关键帧夹爪值无效"
    return ""
