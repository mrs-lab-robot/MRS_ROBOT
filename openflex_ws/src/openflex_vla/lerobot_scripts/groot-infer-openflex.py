#!/usr/bin/env python3
"""Run GR00T N1.6 policy inference on the OpenFlex real robot.

The GUI inference page writes a YAML config and launches this script with the
local gr00t16 environment. Observations are read through the same ROS robot
bridge used for data collection, and predicted actions are streamed back to the
robot through ``send_action``.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

import numpy as np
import yaml

LEFT_ARM = [f"openarmx_left_joint{i}.pos" for i in range(1, 8)]
LEFT_GRIPPER = ["openarmx_left_finger_joint1.pos"]
RIGHT_ARM = [f"openarmx_right_joint{i}.pos" for i in range(1, 8)]
RIGHT_GRIPPER = ["openarmx_right_finger_joint1.pos"]
HEAD = ["openarmx_head_yaw_joint.pos", "openarmx_head_pitch_joint.pos"]
LIFT = ["lift_joint.pos"]
BASE_POSE = ["chassis.lio_odom_x", "chassis.lio_odom_y", "chassis.lio_odom_theta"]
BASE_VEL = ["chassis.lio_vx", "chassis.lio_vy", "chassis.lio_wz"]

STATE_GROUPS = {
    "left_arm": LEFT_ARM,
    "left_gripper": LEFT_GRIPPER,
    "right_arm": RIGHT_ARM,
    "right_gripper": RIGHT_GRIPPER,
    "head": HEAD,
    "lift": LIFT,
    "base_pose": BASE_POSE,
    "base_velocity": BASE_VEL,
}
ACTION_KEYS = {
    "left_arm": LEFT_ARM,
    "left_gripper": LEFT_GRIPPER,
    "right_arm": RIGHT_ARM,
    "right_gripper": RIGHT_GRIPPER,
    "head": HEAD,
    "lift": LIFT,
    "base_velocity": ["chassis.kin_vx", "chassis.kin_vy", "chassis.kin_wz"],
}
CAMERAS = ("head", "left_wrist", "right_wrist")

_stop = False


def _handle_signal(_signum, _frame):
    global _stop
    _stop = True


def _read_live_task(path: str) -> str:
    """读取语音接收端写入的最新任务文字；文件不存在/为空返回空串。"""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _add_batch_time_dim(value):
    if isinstance(value, dict):
        return {k: _add_batch_time_dim(v) for k, v in value.items()}
    if isinstance(value, np.ndarray):
        return value[np.newaxis, ...]
    return [value]


def _build_policy_observation(observation: dict, task: str) -> dict:
    video = {}
    for name in CAMERAS:
        if name not in observation:
            raise KeyError(f"机器人观测缺少相机 {name!r}")
        frame = np.asarray(observation[name])
        if frame.ndim != 3:
            raise ValueError(f"相机 {name!r} 图像维度异常：{frame.shape}")
        video[name] = frame
    state = {}
    for group, keys in STATE_GROUPS.items():
        missing = [key for key in keys if key not in observation]
        if missing:
            raise KeyError(f"机器人观测缺少状态键：{missing}")
        state[group] = np.asarray([observation[key] for key in keys], dtype=np.float32)
    model_obs = {
        "video": video,
        "state": state,
        "language": {"annotation.human.task_description": task},
    }
    return _add_batch_time_dim(_add_batch_time_dim(model_obs))


def _decode_step(action_chunk: dict, index: int) -> dict:
    action = {}
    for group, keys in ACTION_KEYS.items():
        if group not in action_chunk:
            raise KeyError(f"GR00T 动作缺少分组 {group!r}")
        values = np.asarray(action_chunk[group][0][index]).reshape(-1)
        if values.shape[0] != len(keys):
            raise ValueError(f"动作分组 {group!r} 维度 {values.shape[0]} != {len(keys)}")
        for key, value in zip(keys, values):
            action[key] = float(value)
    return action


def _emit_inference_line(episode: int, step: int, predict_ms: float, action: dict) -> None:
    payload = {
        "ep": int(episode),
        "step": int(step),
        "predict_ms": round(float(predict_ms), 1),
        "action": {key: round(float(value), 4) for key, value in action.items()},
    }
    print("OPENFLEX_INFER " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)


def _load_policy(model_path: str, device: str):
    from gr00t.data.embodiment_tags import EmbodimentTag
    from gr00t.policy.gr00t_policy import Gr00tPolicy

    print(f"[GR00T] 加载模型：{model_path}", flush=True)
    started = time.perf_counter()
    policy = Gr00tPolicy(
        embodiment_tag=EmbodimentTag.NEW_EMBODIMENT,
        model_path=model_path,
        device=device,
        strict=True,
    )
    print(f"[GR00T] 模型加载完成（{time.perf_counter() - started:.1f}s）", flush=True)
    return policy


def _make_robot(schema_path: str, camera_path: str):
    from lerobot_robot_openflex_follower_ros2 import (
        OpenFlexFollowerRos2,
        OpenFlexFollowerRos2Config,
    )

    config = OpenFlexFollowerRos2Config(
        id="groot_infer",
        schema_config=schema_path or None,
        camera_config=camera_path or None,
        tactile_config=None,
        skip_send_action=False,
        max_relative_target=None,
    )
    robot = OpenFlexFollowerRos2(config)
    robot.connect()
    print("[GR00T] 机器人 ROS 接口已连接", flush=True)
    return robot


def _self_test(policy, fps: int) -> int:
    """Validate the observation/action pipeline without robot hardware."""
    observation = {name: np.zeros((240, 320, 3), dtype=np.uint8) for name in CAMERAS}
    for keys in STATE_GROUPS.values():
        for key in keys:
            observation[key] = 0.0
    obs = _build_policy_observation(observation, "pick and place")
    started = time.perf_counter()
    action_chunk, _info = policy.get_action(obs)
    predict_ms = (time.perf_counter() - started) * 1000.0
    horizon = next(iter(action_chunk.values())).shape[1]
    action = _decode_step(action_chunk, 0)
    print(f"[GR00T] 自检通过：horizon={horizon} predict={predict_ms:.1f}ms", flush=True)
    _emit_inference_line(0, 0, predict_ms, action)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="GR00T N1.6 OpenFlex real-robot inference")
    parser.add_argument("--config", required=True, help="GUI-generated inference YAML")
    parser.add_argument("--self-test", action="store_true", help="Validate model pipeline without robot")
    parser.add_argument("--task-file", default="/tmp/openflex_task.txt",
                        help="语音实时任务文件：每帧读取其内容作为语言任务（空=不启用）")
    args = parser.parse_args()

    with open(args.config, encoding="utf-8") as stream:
        config = yaml.safe_load(stream) or {}
    inference = config.get("inference") or {}
    task_config = config.get("task_config") or {}

    model_path = str(inference.get("model_path") or "").strip()
    if not model_path or not Path(model_path).is_dir():
        print(f"[GR00T] 模型目录不存在：{model_path}", file=sys.stderr)
        return 2
    schema_path = str(inference.get("schema_path") or "").strip()
    camera_path = str(inference.get("camera_path") or "").strip()
    task = str(inference.get("task") or "pick and place").strip()
    live_task_file = args.task_file or ""
    if live_task_file:
        # 清掉上次运行残留的语音指令，之后每帧读取最新语音任务（语音接收端会重写）。
        try:
            Path(live_task_file).write_text("", encoding="utf-8")
        except OSError:
            pass
    fps = max(1, int(inference.get("fps") or 15))
    episode_time_s = float(inference.get("episode_time_s") or 120.0)
    episodes = max(1, int(inference.get("episodes") or 1))
    action_horizon = max(1, int(inference.get("action_horizon") or 8))
    requested_device = str(inference.get("device") or "auto").strip().lower()

    import torch

    if requested_device == "cpu":
        device = "cpu"
    elif requested_device == "cuda" or (requested_device == "auto" and torch.cuda.is_available()):
        device = "cuda"
    else:
        device = "cpu"
    print(f"[GR00T] 设备：{device}；任务：{task}；fps={fps}；回合={episodes}", flush=True)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    policy = _load_policy(model_path, device)
    if args.self_test:
        return _self_test(policy, fps)

    robot = _make_robot(schema_path, camera_path)
    period = 1.0 / fps
    global_step = 0
    try:
        for episode in range(1, episodes + 1):
            episode_start = time.perf_counter()
            print(f"[GR00T] ===== 回合 {episode}/{episodes} 开始 =====", flush=True)
            while not _stop and (time.perf_counter() - episode_start) < episode_time_s:
                loop_start = time.perf_counter()
                observation = robot.get_observation()
                if live_task_file:
                    live = _read_live_task(live_task_file)
                    if live and live != task:
                        task = live
                        print(f"[GR00T] 语音任务更新：{task}", flush=True)
                model_obs = _build_policy_observation(observation, task)
                tic = time.perf_counter()
                action_chunk, _info = policy.get_action(model_obs)
                predict_ms = (time.perf_counter() - tic) * 1000.0
                horizon = next(iter(action_chunk.values())).shape[1]
                for index in range(min(action_horizon, horizon)):
                    if _stop or (time.perf_counter() - episode_start) >= episode_time_s:
                        break
                    action = _decode_step(action_chunk, index)
                    robot.send_action(action)
                    global_step += 1
                    _emit_inference_line(episode, global_step, predict_ms, action)
                    predict_ms = 0.0
                    elapsed = time.perf_counter() - loop_start
                    if elapsed < period:
                        time.sleep(period - elapsed)
                    loop_start = time.perf_counter()
            print(f"[GR00T] ===== 回合 {episode}/{episodes} 结束 =====", flush=True)
    finally:
        try:
            robot.disconnect()
        except Exception as exc:
            print(f"[GR00T] 断开机器人失败：{exc}", flush=True)
    print("[GR00T] 推理结束", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
