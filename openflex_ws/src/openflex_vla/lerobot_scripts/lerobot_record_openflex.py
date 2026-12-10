#!/usr/bin/env python3
# Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International
#
# Copyright (c) 2026 Chengdu Changshu Robot Co., Ltd.
# https://www.openarmx.com
#
# This work is licensed under the Creative Commons Attribution-NonCommercial-ShareAlike
# 4.0 International License (CC BY-NC-SA 4.0).
#
# To view a copy of this license, visit:
# http://creativecommons.org/licenses/by-nc-sa/4.0/
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

"""OpenFlex-local patched LeRobot recorder.

This wrapper keeps using the upstream LeRobot recorder implementation, but
restores the two local behaviors required by the OpenFlex whole-body workflow:

1. Call `begin_episode()` / `begin_reset()` lifecycle hooks on both the robot
   and teleoperator so their episode-local odometry origins stay aligned.
2. During teleop-only recording, build the dataset action schema from
   `teleop.action_features` instead of `robot.action_features`, so base / head /
   lift actions are preserved in the recorded dataset.
3. Show live terminal progress for each recording/reset segment so operators can
   see elapsed time and total episode progress without relying on a GUI.
"""

import os
import signal
import sys
import threading
import time
import traceback
import hashlib
import json
import queue
from dataclasses import dataclass, field
import inspect
import numpy as np
from pathlib import Path
from typing import Any

import lerobot.scripts.lerobot_record as upstream
from lerobot.teleoperators.utils import TeleopEvents
import rerun as rr

from openflex_tactile_dataset import (
    add_tactile_dataset_features,
    build_tactile_dataset_frame,
    tactile_metadata,
    save_tactile_metadata,
)
from episode_provenance import EpisodeProvenanceWriter

SCHEMA_CONFIG_ENV = "OPENFLEX_SCHEMA_CONFIG"
CAMERA_CONFIG_ENV = "OPENFLEX_CAMERA_CONFIG"
HIL_INTERVENTION_KEY = "intervention"

def _hil_merge_arm_actions(policy_action: Any, teleop_action: Any) -> tuple[Any, bool]:
    """Override left/right arm+gripper keys from teleop, keeping policy for other DoF."""
    if not isinstance(policy_action, dict) or not isinstance(teleop_action, dict):
        return teleop_action, True
    override = {
        key: value
        for key, value in teleop_action.items()
        if key in policy_action and ("left" in key or "right" in key)
    }
    if not override:
        return policy_action, False
    return {**policy_action, **override}, True



# Global events dictionary for signal handlers
_global_events = None
_sigint_count = 0
_rerun_frame_index = 0


@dataclass
class OpenFlexDatasetRecordConfig(upstream.DatasetRecordConfig):
    # Enable LeRobot streaming video encoding when the local dataset implementation supports it.
    streaming_encoding: bool = False
    # Upper bound for queued encode jobs. None keeps the dataset implementation default.
    encoder_queue_maxsize: int | None = None
    # Number of worker threads used by streaming video encoding. None keeps the dataset default.
    encoder_threads: int | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.encoder_queue_maxsize is not None and self.encoder_queue_maxsize <= 0:
            raise ValueError("dataset.encoder_queue_maxsize must be positive when provided")
        if self.encoder_threads is not None and self.encoder_threads <= 0:
            raise ValueError("dataset.encoder_threads must be positive when provided")


@dataclass
class OpenFlexRecordConfig(upstream.RecordConfig):
    dataset: OpenFlexDatasetRecordConfig
    openflex_async_policy_server: str | None = None
    openflex_async_policy_type: str | None = None
    openflex_async_policy_path: str | None = None
    openflex_async_policy_device: str = "cuda"
    openflex_async_actions_per_chunk: int = 50
    openflex_async_chunk_size_threshold: float = 0.5
    openflex_async_aggregate_fn: str = "weighted_average"
    # Phase 1 RECAP-style human-in-the-loop: keep the policy and a teleop
    # action stream alive in the same episode. When the teleop reports
    # is_intervention, its arm/gripper actions override the policy action
    # and the frame is tagged with the `intervention` feature.
    openflex_hil_enabled: bool = False

    def __post_init__(self) -> None:
        if self.openflex_hil_enabled:
            if self.policy is None:
                raise ValueError("openflex_hil_enabled requires --policy.path")
            if self.teleop is None:
                raise ValueError("openflex_hil_enabled requires --teleop.type")
        if self.openflex_async_policy_server is None:
            super().__post_init__()
            return

        if not self.openflex_async_policy_type:
            raise ValueError("openflex_async_policy_type is required when openflex_async_policy_server is set")
        if not self.openflex_async_policy_path:
            raise ValueError("openflex_async_policy_path is required when openflex_async_policy_server is set")
        if self.openflex_async_actions_per_chunk <= 0:
            raise ValueError("openflex_async_actions_per_chunk must be positive")
        if self.openflex_async_chunk_size_threshold < 0.0:
            raise ValueError("openflex_async_chunk_size_threshold must be non-negative")


def _policy_config_for_dataset_name_check(cfg: OpenFlexRecordConfig):
    if cfg.policy is not None:
        return cfg.policy
    if cfg.openflex_async_policy_server is None:
        return None
    return type(
        "OpenFlexRemotePolicyNameCheck",
        (),
        {"type": cfg.openflex_async_policy_type or "remote_async"},
    )()


def _dataset_cfg_value(cfg: OpenFlexRecordConfig, name: str, default: Any) -> Any:
    return getattr(cfg.dataset, name, default)


def _supports_kwarg(callable_obj: Any, kwarg_name: str) -> bool:
    try:
        return kwarg_name in inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False


def _make_dataset_open_kwargs(cfg: OpenFlexRecordConfig) -> dict[str, Any]:
    kwargs = {
        "root": cfg.dataset.root,
        "batch_encoding_size": cfg.dataset.video_encoding_batch_size,
        "vcodec": cfg.dataset.vcodec,
    }
    dataset_ctor = upstream.LeRobotDataset
    optional_kwargs = {
        "streaming_encoding": _dataset_cfg_value(cfg, "streaming_encoding", False),
        "encoder_queue_maxsize": _dataset_cfg_value(cfg, "encoder_queue_maxsize", None),
        "encoder_threads": _dataset_cfg_value(cfg, "encoder_threads", None),
    }
    for key, value in optional_kwargs.items():
        if _supports_kwarg(dataset_ctor, key):
            kwargs[key] = value
    return kwargs


def _make_dataset_create_kwargs(
    cfg: OpenFlexRecordConfig,
    robot: Any,
    dataset_features: dict[str, Any],
) -> dict[str, Any]:
    kwargs = {
        "root": cfg.dataset.root,
        "robot_type": robot.name,
        "features": dataset_features,
        "use_videos": cfg.dataset.video,
        "image_writer_processes": cfg.dataset.num_image_writer_processes,
        "image_writer_threads": cfg.dataset.num_image_writer_threads_per_camera * len(robot.cameras),
        "batch_encoding_size": cfg.dataset.video_encoding_batch_size,
        "vcodec": cfg.dataset.vcodec,
    }
    create_fn = upstream.LeRobotDataset.create
    optional_kwargs = {
        "streaming_encoding": _dataset_cfg_value(cfg, "streaming_encoding", False),
        "encoder_queue_maxsize": _dataset_cfg_value(cfg, "encoder_queue_maxsize", None),
        "encoder_threads": _dataset_cfg_value(cfg, "encoder_threads", None),
    }
    for key, value in optional_kwargs.items():
        if _supports_kwarg(create_fn, key):
            kwargs[key] = value
    return kwargs


def _limit_image_writer_queue(dataset: Any, num_cameras: int) -> None:
    writer = dataset.image_writer
    if writer is not None and isinstance(writer.queue, queue.Queue):
        writer.queue.maxsize = max(1, num_cameras * 2)
        upstream.logging.info("Image writer queue limited to %s pending images", writer.queue.maxsize)


def _save_effective_recording_config(dataset: Any, cfg: OpenFlexRecordConfig) -> None:
    """Keep the exact runtime schema beside newly recorded LeRobot features."""
    schema_source = os.environ.get(SCHEMA_CONFIG_ENV, "").strip()
    if not schema_source:
        return
    dataset_root = getattr(dataset, "root", None)
    if dataset_root is None:
        raise ValueError("无法保存采集 schema：数据集没有 root 路径")
    meta = Path(dataset_root) / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    snapshots = ((schema_source, "openflex_effective_schema.yaml"),)
    camera_source = os.environ.get(CAMERA_CONFIG_ENV, "").strip()
    if camera_source:
        snapshots += ((camera_source, "openflex_camera_config.yaml"),)
    checksums = {}
    for source_name, target_name in snapshots:
        content = Path(source_name).expanduser().read_bytes()
        target = meta / target_name
        if target.exists():
            if target.read_bytes() != content:
                raise ValueError(f"数据集已有不同的有效配置：{target}")
        else:
            target.write_bytes(content)
        checksums[target_name] = hashlib.sha256(content).hexdigest()
    manifest = meta / "openflex_capture_manifest.json"
    value = {
        "version": 1,
        "dataset_repo_id": cfg.dataset.repo_id,
        "mode": "inference" if cfg.policy is not None else "collection",
        "config_sha256": checksums,
    }
    if manifest.exists():
        if json.loads(manifest.read_text(encoding="utf-8")) != value:
            raise ValueError(f"数据集已有不同的采集配置记录：{manifest}")
    else:
        manifest.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_streaming_encoding_enabled(cfg: OpenFlexRecordConfig) -> bool:
    return bool(_dataset_cfg_value(cfg, "streaming_encoding", False))


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _log_openflex_rerun_data(
    *,
    observation: upstream.RobotObservation,
    action: upstream.RobotAction | None,
    compress_images: bool,
    episode_index: int,
    loop_index: int,
    elapsed_s: float,
) -> None:
    global _rerun_frame_index

    rr.set_time("frame_index", sequence=_rerun_frame_index)
    _rerun_frame_index += 1
    rr.log("recording/episode", rr.Scalars(float(episode_index)))
    rr.log("recording/segment_frame", rr.Scalars(float(loop_index)))
    rr.log("recording/segment_time_s", rr.Scalars(float(elapsed_s)))
    upstream.log_rerun_data(
        observation=observation,
        action=action,
        compress_images=compress_images,
    )


def _push_dataset_to_hub_if_requested(cfg: OpenFlexRecordConfig, dataset: Any) -> bool:
    if not cfg.dataset.push_to_hub:
        return False
    if dataset is None:
        upstream.logging.warning(
            "Skipping dataset.push_to_hub because dataset creation did not complete successfully."
        )
        return False
    dataset.push_to_hub(tags=cfg.dataset.tags, private=cfg.dataset.private)
    return True


def _format_record_timing_line(
    *,
    loop_index: int,
    phase_label: str,
    total_s: float,
    stage_s: dict[str, float],
) -> str:
    hz = 1.0 / total_s if total_s > 0.0 else 0.0
    parts = [
        f"[TIMING] phase={phase_label} loop={loop_index} total={total_s * 1000.0:.1f}ms hz={hz:.1f}"
    ]
    stage_order = (
        "get_obs",
        "obs_proc",
        "build_obs",
        "predict",
        "action_proc",
        "send",
        "build_action",
        "add_frame",
        "display",
    )
    for name in stage_order:
        if name in stage_s:
            parts.append(f"{name}={stage_s[name] * 1000.0:.1f}ms")
    return " ".join(parts)


def _format_predict_timing_line(
    *,
    loop_index: int,
    phase_label: str,
    total_s: float,
    stage_s: dict[str, float],
    queue_info: dict[str, Any] | None,
) -> str:
    parts = [
        f"[PI05_PREDICT_TIMING] phase={phase_label} loop={loop_index} total={total_s * 1000.0:.1f}ms"
    ]
    stage_order = (
        "prepare_observation",
        "preprocessor",
        "select_action",
        "postprocessor",
    )
    for name in stage_order:
        if name in stage_s:
            parts.append(f"{name}={stage_s[name] * 1000.0:.1f}ms")

    queue_info = queue_info or {}
    if "queue_before" in queue_info:
        parts.append(f"queue_before={queue_info['queue_before']}")
    if "refill" in queue_info:
        refill = "true" if queue_info["refill"] else "false"
        parts.append(f"refill={refill}")
    if queue_info.get("chunk_s") is not None:
        parts.append(f"chunk={float(queue_info['chunk_s']) * 1000.0:.1f}ms")
    if "queue_after_refill" in queue_info and queue_info["queue_after_refill"] is not None:
        parts.append(f"queue_after_refill={queue_info['queue_after_refill']}")
    if "queue_after" in queue_info:
        parts.append(f"queue_after={queue_info['queue_after']}")
    if queue_info.get("async"):
        parts.append("async=true")
        for key in (
            "active_index",
            "active_len",
            "execute_horizon",
            "has_next",
            "is_predicting",
            "refill_started",
        ):
            if key in queue_info:
                value = queue_info[key]
                if isinstance(value, bool):
                    value = "true" if value else "false"
                parts.append(f"{key}={value}")
        if queue_info.get("last_error"):
            parts.append(f"last_error={queue_info['last_error']}")
    return " ".join(parts)


def _should_log_record_timing(
    *,
    loop_index: int,
    trace_loops: int,
    interval_s: float,
    now_t: float,
    last_log_t: float,
    is_slow: bool,
) -> bool:
    if loop_index <= trace_loops:
        return True
    if is_slow:
        return True
    if interval_s == 0.0:
        return True
    return (now_t - last_log_t) >= interval_s


def _should_log_predict_timing(
    *,
    loop_index: int,
    trace_loops: int,
    is_slow: bool,
    queue_refill: bool,
) -> bool:
    if loop_index <= trace_loops:
        return True
    return is_slow or queue_refill


class AsyncChunkedPolicyRunner:
    """Chunk-level double buffer for policy inference.

    The main loop consumes one postprocessed CPU action at a time from the
    active chunk. A background thread prepares a complete next chunk from a
    newer observation and exposes it for an atomic swap at the execution
    horizon.
    """

    def __init__(
        self,
        *,
        policy: Any,
        postprocessor: Any,
        execute_horizon: int,
        chunk_size: int,
        device: Any | None = None,
        use_amp: bool = False,
    ) -> None:
        self.policy = policy
        self.postprocessor = postprocessor
        self.execute_horizon = max(1, int(execute_horizon))
        self.chunk_size = max(1, int(chunk_size))
        self.device = device
        self.use_amp = use_amp
        self.active_chunk: list[Any] = []
        self.active_index = 0
        self.next_chunk: list[Any] | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.is_predicting = False
        self.last_error: BaseException | None = None
        self.last_timing: dict[str, Any] = {}

    def _postprocess_chunk(self, actions: Any) -> list[Any]:
        import torch

        if actions.ndim != 3:
            raise ValueError(f"Expected action chunk shape [B, T, D], got {tuple(actions.shape)}")
        if actions.shape[0] != 1:
            raise ValueError(f"Async chunked inference only supports batch size 1, got {actions.shape[0]}")

        frames: list[Any] = []
        horizon = min(self.chunk_size, int(actions.shape[1]))
        for index in range(horizon):
            action = actions[:, index, :]
            action = self.postprocessor(action)
            if isinstance(action, torch.Tensor):
                action = action.detach().to("cpu")
            frames.append(action)
        return frames

    def _predict_chunk(self, observation: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
        from contextlib import nullcontext

        import torch

        start_s = time.perf_counter()
        outputs = None
        autocast_context = (
            torch.autocast(device_type=self.device.type)
            if self.device is not None and self.device.type == "cuda" and self.use_amp
            else nullcontext()
        )
        try:
            with torch.inference_mode(), autocast_context:
                outputs = self.policy.predict_action_chunk(observation)
                chunk = self._postprocess_chunk(outputs)
            return chunk, {"chunk_s": time.perf_counter() - start_s, "chunk_len": len(chunk)}
        finally:
            del outputs

    def predict_initial(self, observation: dict[str, Any]) -> Any:
        chunk, timing = self._predict_chunk(observation)
        if not chunk:
            raise RuntimeError("Policy returned an empty action chunk")
        with self._lock:
            self.active_chunk = chunk
            self.active_index = 0
            self.next_chunk = None
            self.last_timing = {"mode": "sync_initial", **timing}
        return self.next_action()

    def start_async_refill(self, observation: dict[str, Any]) -> bool:
        with self._lock:
            if self.is_predicting or self.next_chunk is not None:
                return False
            self.is_predicting = True
            self.last_error = None

        def _worker() -> None:
            try:
                chunk, timing = self._predict_chunk(observation)
                with self._lock:
                    self.next_chunk = chunk
                    self.last_timing = {"mode": "async_refill", **timing}
            except BaseException as exc:
                with self._lock:
                    self.last_error = exc
                    self.last_timing = {"mode": "async_refill_error", "error": repr(exc)}
            finally:
                with self._lock:
                    self.is_predicting = False

        thread = threading.Thread(target=_worker, name="openflex_async_policy_refill", daemon=True)
        with self._lock:
            self._thread = thread
        thread.start()
        return True

    def needs_refill(self) -> bool:
        with self._lock:
            return not self.is_predicting and self.next_chunk is None

    def next_action(self) -> Any:
        with self._lock:
            if self.active_index >= len(self.active_chunk):
                if self.next_chunk:
                    self.active_chunk = self.next_chunk
                    self.active_index = 0
                    self.next_chunk = None
                else:
                    raise RuntimeError("No policy action available in active chunk")
            action = self.active_chunk[self.active_index]
            self.active_index += 1
            return action

    def should_swap(self) -> bool:
        with self._lock:
            return self.active_index >= self.execute_horizon

    def active_exhausted(self) -> bool:
        with self._lock:
            return self.active_index >= len(self.active_chunk)

    def swap_if_ready(self) -> bool:
        with self._lock:
            if not self.next_chunk:
                return False
            self.active_chunk = self.next_chunk
            self.active_index = 0
            self.next_chunk = None
            return True

    def wait_for_refill(self, timeout: float | None = None) -> bool:
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lock:
            return self.next_chunk is not None

    def queue_info(self) -> dict[str, Any]:
        with self._lock:
            return {
                "async": True,
                "active_index": self.active_index,
                "active_len": len(self.active_chunk),
                "execute_horizon": self.execute_horizon,
                "has_next": self.next_chunk is not None,
                "is_predicting": self.is_predicting,
                "last_error": repr(self.last_error) if self.last_error is not None else None,
                **self.last_timing,
            }

    def shutdown(self) -> None:
        thread = None
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)


def _predict_action_with_timing(
    *,
    observation: dict[str, Any],
    policy: Any,
    device: Any,
    preprocessor: Any,
    postprocessor: Any,
    use_amp: bool,
    task: str | None,
    robot_type: str | None,
) -> tuple[Any, dict[str, Any]]:
    from contextlib import nullcontext
    from copy import copy

    import torch
    from lerobot.policies.utils import prepare_observation_for_inference

    stage_s: dict[str, float] = {}
    queue_info: dict[str, Any] | None = None
    total_start_s = time.perf_counter()
    observation = copy(observation)
    with (
        torch.inference_mode(),
        torch.autocast(device_type=device.type) if device.type == "cuda" and use_amp else nullcontext(),
    ):
        stage_start_s = time.perf_counter()
        observation = prepare_observation_for_inference(observation, device, task, robot_type)
        stage_s["prepare_observation"] = time.perf_counter() - stage_start_s

        stage_start_s = time.perf_counter()
        observation = preprocessor(observation)
        stage_s["preprocessor"] = time.perf_counter() - stage_start_s

        if hasattr(policy, "_openflex_last_queue_timing"):
            policy._openflex_last_queue_timing = None
        stage_start_s = time.perf_counter()
        action = policy.select_action(observation)
        stage_s["select_action"] = time.perf_counter() - stage_start_s
        queue_info = getattr(policy, "_openflex_last_queue_timing", None)

        stage_start_s = time.perf_counter()
        action = postprocessor(action)
        stage_s["postprocessor"] = time.perf_counter() - stage_start_s

    return action, {
        "total_s": time.perf_counter() - total_start_s,
        "stage_s": stage_s,
        "queue_info": queue_info or {},
    }


def _init_debounced_keyboard_listener() -> tuple[Any, dict[str, Any]]:
    """Mirror LeRobot keyboard controls, but debounce repeated control keys."""
    events = {
        "exit_early": False,
        "rerecord_episode": False,
        "stop_recording": False,
        "discard_current_episode": False,
        "exit_source": None,
        "exit_kind": None,
    }

    if upstream.is_headless():
        upstream.logging.warning(
            "Headless environment detected. On-screen cameras display and keyboard inputs will not be available."
        )
        return None, events

    from pynput import keyboard

    debounce_s = max(0.0, _env_float("OPENFLEX_KEY_DEBOUNCE_S", 2.0))
    min_segment_s = max(0.0, _env_float("OPENFLEX_KEY_MIN_SEGMENT_S", 3.0))
    last_press_t: dict[Any, float] = {}

    def on_press(key):
        try:
            now = time.monotonic()
            last_t = last_press_t.get(key)
            if last_t is not None and (now - last_t) < debounce_s:
                upstream.logging.info(
                    "Ignoring repeated recorder control key %s within %.2fs debounce window",
                    key,
                    debounce_s,
                )
                return
            last_press_t[key] = now

            if key == keyboard.Key.right:
                upstream.logging.info("Recorder control key accepted: right arrow; requesting segment exit")
                events["exit_source"] = "keyboard"
                events["exit_kind"] = "exit_early"
                events["exit_early"] = True
            elif key == keyboard.Key.left:
                upstream.logging.info("Recorder control key accepted: left arrow; requesting episode rerecord")
                events["exit_source"] = "keyboard"
                events["exit_kind"] = "rerecord"
                events["rerecord_episode"] = True
                events["exit_early"] = True
            elif key == keyboard.Key.esc:
                upstream.logging.info("Recorder control key accepted: escape; requesting recording stop")
                events["exit_source"] = "keyboard"
                events["exit_kind"] = "stop"
                events["stop_recording"] = True
                events["exit_early"] = True
        except Exception as exc:
            upstream.logging.exception("Error handling recorder key press: %s", exc)

    listener = keyboard.Listener(on_press=on_press)
    listener.start()
    upstream.logging.info(
        "Debounced keyboard listener enabled: debounce=%.2fs, min_segment=%.2fs",
        debounce_s,
        min_segment_s,
    )
    return listener, events


def _episode_buffer_size(dataset: Any) -> int:
    episode_buffer = getattr(dataset, "episode_buffer", None)
    if not isinstance(episode_buffer, dict):
        return 0
    try:
        return int(episode_buffer.get("size", 0) or 0)
    except Exception:
        return 0


def _make_episode_provenance_writer(dataset: Any, dataset_repo_id: str) -> EpisodeProvenanceWriter:
    dataset_root = getattr(dataset, "root", None)
    if dataset_root is None:
        raise RuntimeError("LeRobot dataset does not expose its root; cannot link episode provenance safely")
    return EpisodeProvenanceWriter(
        Path(dataset_root) / "openflex_episode_provenance",
        dataset_repo_id=dataset_repo_id,
    )


def _record_config_sha256(cfg: Any) -> str:
    config_payload = upstream.asdict(cfg)
    serialized = json.dumps(config_payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _record_input_source(cfg: Any, remote_policy_client: Any | None) -> str:
    if getattr(cfg, "openflex_hil_enabled", False):
        return "hil_policy_with_teleop_intervention"
    if remote_policy_client is not None:
        return "remote_policy"
    if getattr(cfg, "policy", None) is not None:
        return "local_policy"
    teleop = getattr(cfg, "teleop", None)
    teleop_type = getattr(teleop, "type", None) if teleop is not None else None
    return f"teleoperation:{teleop_type}" if teleop_type else "teleoperation"


def _discard_current_episode_buffer(dataset: Any, reason: str) -> None:
    size = _episode_buffer_size(dataset)
    if size <= 0:
        return
    upstream.logging.info(
        "Discarding current unsaved episode buffer (%s frames) after %s. "
        "Skipping save_episode() and removing temporary episode images.",
        size,
        reason,
    )
    # LeRobot waits for the async image writer before deleting the episode
    # directory, preventing queued writes from recreating discarded images.
    dataset.clear_episode_buffer(delete_images=True)


def _setup_signal_handlers(events: dict) -> None:
    """Setup signal handlers for controlling recording via kill commands.

    Usage from another terminal:
        kill -SIGUSR1 <PID>  # Exit early (save current episode)
        kill -SIGUSR2 <PID>  # Rerecord episode (discard and restart)
        kill -SIGINT <PID>   # Stop recording (Ctrl+C)
    """
    global _global_events, _sigint_count
    _global_events = events
    _sigint_count = 0
    _global_events.setdefault("discard_current_episode", False)

    def handle_exit_early(signum, frame):
        print("\n[SIGNAL] SIGUSR1 received: Exiting current episode early...")
        _global_events["exit_source"] = "signal"
        _global_events["exit_kind"] = "exit_early"
        _global_events["exit_early"] = True

    def handle_rerecord(signum, frame):
        print("\n[SIGNAL] SIGUSR2 received: Rerecording current episode...")
        _global_events["exit_source"] = "signal"
        _global_events["exit_kind"] = "rerecord"
        _global_events["rerecord_episode"] = True
        _global_events["exit_early"] = True

    def handle_stop(signum, frame):
        global _sigint_count
        _sigint_count += 1
        if _sigint_count >= 2:
            print("\n[SIGNAL] SIGINT received again: force exiting immediately.")
            os._exit(130)
        print(
            "\n[SIGNAL] SIGINT received: stopping recording and discarding the current unsaved episode. "
            "Press Ctrl+C again to force exit."
        )
        _global_events["exit_source"] = "signal"
        _global_events["exit_kind"] = "stop"
        _global_events["stop_recording"] = True
        _global_events["exit_early"] = True
        _global_events["discard_current_episode"] = True

    signal.signal(signal.SIGUSR1, handle_exit_early)
    signal.signal(signal.SIGUSR2, handle_rerecord)
    signal.signal(signal.SIGINT, handle_stop)

    upstream.logging.info(
        "Signal handlers installed. Control recording with:\n"
        "  kill -SIGUSR1 %d  # Exit episode early\n"
        "  kill -SIGUSR2 %d  # Rerecord episode\n"
        "  kill -SIGINT %d   # Stop recording",
        os.getpid(),
        os.getpid(),
        os.getpid(),
    )


def _extract_global_config_args(argv: list[str]) -> tuple[str | None, str | None]:
    cleaned = [argv[0]]
    schema_config: str | None = None
    camera_config: str | None = None

    def _require_non_empty_path(flag: str, value: str) -> str:
        normalized = str(value).strip()
        if not normalized:
            raise ValueError(
                f"{flag} was provided but expanded to an empty value. "
                "Export the variable first or pass an absolute YAML path."
            )
        return normalized

    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("--schema_config=") or arg.startswith("--schema-config="):
            schema_config = _require_non_empty_path(arg.split("=", 1)[0], arg.split("=", 1)[1])
            i += 1
            continue
        if arg.startswith("--camera_config=") or arg.startswith("--camera-config="):
            camera_config = _require_non_empty_path(arg.split("=", 1)[0], arg.split("=", 1)[1])
            i += 1
            continue
        if arg in {"--schema_config", "--schema-config"}:
            if i + 1 >= len(argv):
                raise ValueError(f"{arg} requires a YAML path")
            schema_config = _require_non_empty_path(arg, argv[i + 1])
            i += 2
            continue
        if arg in {"--camera_config", "--camera-config"}:
            if i + 1 >= len(argv):
                raise ValueError(f"{arg} requires a YAML path")
            camera_config = _require_non_empty_path(arg, argv[i + 1])
            i += 2
            continue
        cleaned.append(arg)
        i += 1

    argv[:] = cleaned
    return schema_config, camera_config


def _call_optional_component_hook(component: Any, component_name: str, hook_name: str) -> None:
    hook = getattr(component, hook_name, None)
    if callable(hook):
        upstream.logging.info(
            "Calling %s lifecycle hook: %s()", component_name, hook_name
        )
        hook()


def _call_optional_teleop_hook(
    teleop: upstream.Teleoperator | list[upstream.Teleoperator] | None,
    hook_name: str,
) -> None:
    if teleop is None:
        return
    if isinstance(teleop, list):
        for index, item in enumerate(teleop):
            _call_optional_component_hook(item, f"teleop[{index}]", hook_name)
        return
    _call_optional_component_hook(teleop, "teleop", hook_name)


def _get_dataset_action_features(
    robot: upstream.Robot,
    teleop: upstream.Teleoperator | list[upstream.Teleoperator] | None,
    policy: upstream.PreTrainedPolicy | None,
) -> dict[str, type]:
    if policy is None and teleop is not None and not isinstance(teleop, list):
        return teleop.action_features
    return robot.action_features


def _get_base_vla_metadata(component: Any) -> dict[str, Any] | None:
    getter = getattr(component, "get_base_vla_metadata", None)
    if callable(getter):
        return getter()
    return None


def _require_matching_base_vla_config(
    robot: upstream.Robot,
    teleop: upstream.Teleoperator | list[upstream.Teleoperator] | None,
) -> None:
    robot_meta = _get_base_vla_metadata(robot)
    teleop_meta = _get_base_vla_metadata(teleop) if not isinstance(teleop, list) else None

    if robot_meta is None:
        return

    upstream.logging.info("OpenFlex base VLA robot config: %s", robot_meta)
    if teleop_meta is not None:
        upstream.logging.info("OpenFlex base VLA teleop config: %s", teleop_meta)

    robot_schema = robot_meta.get("schema_config")
    teleop_schema = teleop_meta.get("schema_config") if teleop_meta is not None else None
    if robot_schema or teleop_schema:
        if teleop_meta is not None and robot_schema != teleop_schema:
            raise ValueError(
                "OpenFlex schema_config mismatch: "
                f"robot={robot_schema!r}, teleop={teleop_schema!r}. "
                "Use one shared schema_config for both observation and action channels."
            )
        return

    if not robot_meta.get("enable_base", False):
        return

    if teleop is not None and teleop_meta is None:
        upstream.logging.warning(
            "Robot base is enabled, but teleop does not expose OpenFlex base VLA metadata; "
            "skipping cross-check."
        )
        return

    if teleop_meta is None or not teleop_meta.get("enable_base", False):
        return

    mismatches: list[str] = []
    for key in ("odom_topic", "base_action_mode", "base_trajectory_points", "base_path_coordinate_mode"):
        if robot_meta.get(key) != teleop_meta.get(key):
            mismatches.append(f"{key}: robot={robot_meta.get(key)!r}, teleop={teleop_meta.get(key)!r}")

    if robot_meta.get("base_action_mode") in {"pose", "trajectory"}:
        coordinate_mode = robot_meta.get("base_path_coordinate_mode", "episode_local")
        if coordinate_mode == "episode_local" and robot_meta.get("relative_odom") is not True:
            mismatches.append("robot.relative_odom must be true for episode-local base pose/path labels")
        if robot_meta.get("base_path_frame_id") != "odom":
            mismatches.append(
                "robot.base_path_frame_id should be 'odom' for first-stage no-map VLA experiments "
                f"(got {robot_meta.get('base_path_frame_id')!r})"
            )

    if mismatches:
        mismatch_text = "\n  - ".join(mismatches)
        raise ValueError(
            "OpenFlex base VLA robot/teleop configuration mismatch:\n"
            f"  - {mismatch_text}\n"
            "Use one odom source and one base action schema for the whole dataset. "
            "For the default no-map workflow use /fastlio2/lio_odom + trajectory + "
            "base_path_coordinate_mode=episode_local + base_path_frame_id=odom. "
            "Use base_path_coordinate_mode=base_delta only for matching delta-path datasets/policies."
        )


class _TerminalProgress:
    def __init__(self, phase: str, episode_index: int, total_episodes: int, duration_s: float | None):
        self.phase = phase
        self.episode_index = episode_index
        self.total_episodes = total_episodes
        self.duration_s = float(duration_s) if duration_s is not None else None
        self.enabled = sys.stdout.isatty()
        self._last_render_t = 0.0
        self._last_line_len = 0

    def update(self, elapsed_s: float, *, force: bool = False) -> None:
        if not self.enabled:
            return

        now = time.monotonic()
        if not force and (now - self._last_render_t) < 0.2:
            return
        self._last_render_t = now

        total_s = self.duration_s
        if total_s is None or total_s <= 0.0:
            ratio = 0.0
            total_part = "--.-"
        else:
            ratio = min(max(elapsed_s / total_s, 0.0), 1.0)
            total_part = f"{total_s:05.1f}"

        line = (
            f"[{self.phase}] episode {self.episode_index}/{self.total_episodes} | "
            f"{elapsed_s:05.1f}/{total_part}s | {ratio * 100.0:05.1f}%"
        )
        padding = " " * max(0, self._last_line_len - len(line))
        sys.stdout.write("\r" + line + padding)
        sys.stdout.flush()
        self._last_line_len = len(line)

    def finish(self, elapsed_s: float) -> None:
        if not self.enabled:
            return
        self.update(elapsed_s, force=True)
        sys.stdout.write("\n")
        sys.stdout.flush()
        self._last_line_len = 0


def _emit_collection_progress(phase: str, saved: int, current: int, total: int) -> None:
    """Emit a machine-readable progress marker for desktop recorder frontends."""
    print(
        f"OPENFLEX_PROGRESS phase={phase} saved={saved} current={current} total={total}",
        flush=True,
    )


def _infer_log_enabled() -> bool:
    return os.environ.get("OPENFLEX_INFER_LOG", "0").strip() == "1"


def _infer_log_every() -> int:
    try:
        return max(1, int(os.environ.get("OPENFLEX_INFER_LOG_EVERY", "1")))
    except ValueError:
        return 1


def _infer_log_number(value: Any) -> Any:
    """Convert tensors/numpy values to JSON-friendly rounded numbers."""
    if hasattr(value, "detach"):
        value = value.detach().cpu().tolist()
    elif hasattr(value, "tolist") and not isinstance(value, (int, float, str, bool)):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        return [_infer_log_number(item) for item in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 4)
    return value


def _infer_log_action_map(action_values: Any, features: dict | None) -> dict[str, Any] | None:
    if action_values is None:
        return None
    if isinstance(action_values, dict):
        return {str(key): _infer_log_number(value) for key, value in action_values.items()}
    values = _infer_log_number(action_values)
    if not isinstance(values, list):
        return {"action": values}
    names = None
    try:
        feature = (features or {}).get(upstream.ACTION)
        if isinstance(feature, dict):
            names = feature.get("names")
    except Exception:
        names = None
    if names and len(names) == len(values):
        return {str(name): value for name, value in zip(names, values)}
    return {f"dim{index}": value for index, value in enumerate(values)}


def _emit_inference_step(
    *,
    episode_index: int,
    loop_index: int,
    elapsed_s: float,
    loop_s: float,
    stage_s: dict[str, float],
    action_values: Any,
    features: dict | None,
) -> None:
    """Emit one machine-readable inference record (robot policy action)."""
    action_map = _infer_log_action_map(action_values, features)
    if action_map is None:
        return
    payload = {
        "ep": int(episode_index),
        "step": int(loop_index),
        "t": round(float(elapsed_s), 3),
        "predict_ms": round(float(stage_s.get("predict", 0.0)) * 1000.0, 1),
        "loop_ms": round(float(loop_s) * 1000.0, 1),
        "action": action_map,
    }
    print(
        "OPENFLEX_INFER " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        flush=True,
    )


@upstream.safe_stop_image_writer
def _record_loop_with_progress(
    robot: upstream.Robot,
    events: dict,
    fps: int,
    teleop_action_processor: upstream.RobotProcessorPipeline[
        tuple[upstream.RobotAction, upstream.RobotObservation], upstream.RobotAction
    ],
    robot_action_processor: upstream.RobotProcessorPipeline[
        tuple[upstream.RobotAction, upstream.RobotObservation], upstream.RobotAction
    ],
    robot_observation_processor: upstream.RobotProcessorPipeline[
        upstream.RobotObservation, upstream.RobotObservation
    ],
    *,
    dataset: upstream.LeRobotDataset | None = None,
    teleop: upstream.Teleoperator | list[upstream.Teleoperator] | None = None,
    policy: upstream.PreTrainedPolicy | None = None,
    remote_policy_client: Any | None = None,
    preprocessor: upstream.PolicyProcessorPipeline[dict[str, Any], dict[str, Any]] | None = None,
    postprocessor: upstream.PolicyProcessorPipeline[upstream.PolicyAction, upstream.PolicyAction]
    | None = None,
    control_time_s: int | float | None = None,
    single_task: str | None = None,
    display_data: bool = False,
    display_compressed_images: bool = False,
    phase_label: str = "REC",
    episode_index: int = 1,
    total_episodes: int = 1,
    record_frames: bool = True,
    require_action: bool = True,
    hil_enabled: bool = False,
    provenance_writer: EpisodeProvenanceWriter | None = None,
) -> None:
    if record_frames and dataset is None:
        raise ValueError("record_frames=True requires a dataset")

    if record_frames and dataset is not None and dataset.fps != fps:
        raise ValueError(f"The dataset fps should be equal to requested fps ({dataset.fps} != {fps}).")

    teleop_arm = teleop_keyboard = None
    if isinstance(teleop, list):
        teleop_keyboard = next((t for t in teleop if isinstance(t, upstream.KeyboardTeleop)), None)
        teleop_arm = next(
            (
                t
                for t in teleop
                if isinstance(
                    t,
                    (
                        upstream.so_leader.SO100Leader
                        | upstream.so_leader.SO101Leader
                        | upstream.koch_leader.KochLeader
                        | upstream.omx_leader.OmxLeader
                    ),
                )
            ),
            None,
        )

        if not (teleop_arm and teleop_keyboard and len(teleop) == 2 and robot.name == "lekiwi_client"):
            raise ValueError(
                "For multi-teleop, the list must contain exactly one KeyboardTeleop and one arm teleoperator. Currently only supported for LeKiwi robot."
            )

    if policy is not None and preprocessor is not None and postprocessor is not None:
        policy.reset()
        preprocessor.reset()
        postprocessor.reset()

    no_action_count = 0
    timestamp = 0.0
    start_episode_t = time.perf_counter()
    progress = _TerminalProgress(phase_label, episode_index, total_episodes, control_time_s)
    key_min_segment_s = (
        max(0.0, _env_float("OPENFLEX_KEY_MIN_SEGMENT_S", 3.0)) if phase_label in {"REC", "RST"} else 0.0
    )
    timing_enabled = _env_bool("OPENFLEX_RECORD_TIMING", False)
    timing_interval_s = max(0.0, _env_float("OPENFLEX_RECORD_TIMING_INTERVAL_S", 1.0))
    timing_trace_loops = max(0, _env_int("OPENFLEX_RECORD_TIMING_TRACE_LOOPS", 0))
    timing_last_log_t = 0.0
    slow_loop_last_log_t = float('-inf')
    predict_timing_enabled = _env_bool("OPENFLEX_PREDICT_TIMING", False)
    predict_timing_trace_loops = max(0, _env_int("OPENFLEX_PREDICT_TIMING_TRACE_LOOPS", 5))
    predict_timing_slow_ms = max(0.0, _env_float("OPENFLEX_PREDICT_TIMING_SLOW_MS", 1000.0 / fps))
    async_policy_enabled = (
        policy is not None
        and preprocessor is not None
        and postprocessor is not None
        and _env_bool("OPENFLEX_ASYNC_POLICY", False)
    )
    async_execute_horizon = max(1, _env_int("OPENFLEX_ASYNC_POLICY_EXECUTE_STEPS", 12))
    async_chunk_size = max(
        async_execute_horizon,
        _env_int(
            "OPENFLEX_ASYNC_POLICY_CHUNK_SIZE",
            int(getattr(getattr(policy, "config", None), "chunk_size", 50)) if policy is not None else 50,
        ),
    )
    async_runner: AsyncChunkedPolicyRunner | None = None
    if async_policy_enabled:
        async_predict_device = upstream.get_safe_torch_device(policy.config.device)
        async_runner = AsyncChunkedPolicyRunner(
            policy=policy,
            postprocessor=postprocessor,
            execute_horizon=async_execute_horizon,
            chunk_size=async_chunk_size,
            device=async_predict_device,
            use_amp=policy.config.use_amp,
        )
        upstream.logging.info(
            "OpenFlex async policy double-buffer enabled: execute_steps=%s chunk_size=%s",
            async_execute_horizon,
            async_chunk_size,
        )
    loop_index = 0
    infer_log_enabled = _infer_log_enabled()
    infer_log_every = _infer_log_every()

    while control_time_s is None or timestamp < control_time_s:
        loop_index += 1
        start_loop_t = time.perf_counter()
        stage_s: dict[str, float] = {}

        if events["exit_early"]:
            elapsed_s = time.perf_counter() - start_episode_t
            if (
                events.get("exit_source") == "keyboard"
                and events.get("exit_kind") in {"exit_early", "rerecord"}
                and key_min_segment_s > 0.0
                and elapsed_s < key_min_segment_s
            ):
                events["exit_early"] = False
                events["rerecord_episode"] = False
                events["exit_source"] = None
                events["exit_kind"] = None
                upstream.logging.info(
                    "Ignoring early keyboard loop-exit %.2fs after %s start; min_segment=%.2fs",
                    elapsed_s,
                    phase_label,
                    key_min_segment_s,
                )
            else:
                upstream.logging.info(
                    "Recorder segment exit accepted after %.2fs in %s; source=%s kind=%s",
                    elapsed_s,
                    phase_label,
                    events.get("exit_source"),
                    events.get("exit_kind"),
                )
                events["exit_early"] = False
                events["exit_source"] = None
                events["exit_kind"] = None
                break

        stage_t = time.perf_counter()
        obs = robot.get_observation()
        observation_timestamp_s = time.perf_counter() - start_episode_t
        stage_s["get_obs"] = time.perf_counter() - stage_t

        stage_t = time.perf_counter()
        obs_processed = robot_observation_processor(obs)
        stage_s["obs_proc"] = time.perf_counter() - stage_t

        if policy is not None or record_frames:
            stage_t = time.perf_counter()
            observation_frame = upstream.build_dataset_frame(
                dataset.features, obs_processed, prefix=upstream.OBS_STR
            )
            observation_frame.update(
                build_tactile_dataset_frame(dataset.features, obs_processed)
            )
            stage_s["build_obs"] = time.perf_counter() - stage_t

        intervention_flag = False
        teleop_action_for_hil = None
        if require_action:
            act_processed_policy = None
            act_processed_teleop = None
            if hil_enabled and isinstance(teleop, upstream.Teleoperator):
                try:
                    teleop_action_for_hil = teleop.get_action()
                    teleop_events = (
                        teleop.get_teleop_events()
                        if callable(getattr(teleop, "get_teleop_events", None))
                        else {}
                    )
                    intervention_flag = bool(
                        teleop_events.get(TeleopEvents.IS_INTERVENTION, False)
                    )
                except Exception as exc:
                    if loop_index == 1 or loop_index % 30 == 0:
                        upstream.logging.warning(
                            "HIL teleop unavailable at step %s: %s; using policy action.",
                            loop_index, exc,
                        )
                    teleop_action_for_hil = None
                    intervention_flag = False
            if remote_policy_client is not None:
                stage_t = time.perf_counter()
                remote_policy_client.maybe_send_observation(
                    obs_processed,
                    task=single_task,
                    timestep=loop_index - 1,
                )
                action_values = remote_policy_client.next_action()
                if action_values is None:
                    remote_policy_client.maybe_send_observation(
                        obs_processed,
                        task=single_task,
                        timestep=loop_index - 1,
                        must_go=True,
                    )
                if action_values is None:
                    upstream.logging.warning("Remote async policy has no action available; skipping frame")
                    continue
                predict_timing = {
                    "total_s": time.perf_counter() - stage_t,
                    "stage_s": {"remote_async": time.perf_counter() - stage_t},
                    "queue_info": {
                        "remote_async": True,
                        "queue_after": remote_policy_client.queue.qsize(),
                    },
                }
                stage_s["predict"] = time.perf_counter() - stage_t
                stage_t = time.perf_counter()
                act_processed_policy = upstream.make_robot_action(
                    action_values, dataset.features
                )
                stage_s["action_proc"] = time.perf_counter() - stage_t
            elif policy is not None and preprocessor is not None and postprocessor is not None:
                stage_t = time.perf_counter()
                predict_device = upstream.get_safe_torch_device(policy.config.device)
                if async_runner is not None:
                    from contextlib import nullcontext
                    from copy import copy

                    import torch
                    from lerobot.policies.utils import prepare_observation_for_inference

                    predict_total_t = time.perf_counter()
                    predict_stage_s: dict[str, float] = {}
                    autocast_context = (
                        torch.autocast(device_type=predict_device.type)
                        if predict_device.type == "cuda" and policy.config.use_amp
                        else nullcontext()
                    )
                    prepared_observation = None
                    refill_started = False

                    def _prepare_current_observation() -> dict[str, Any]:
                        nonlocal prepared_observation
                        if prepared_observation is None:
                            predict_stage_t = time.perf_counter()
                            prepared = prepare_observation_for_inference(
                                copy(observation_frame),
                                predict_device,
                                single_task,
                                robot.robot_type,
                            )
                            predict_stage_s["prepare_observation"] = (
                                time.perf_counter() - predict_stage_t
                            )

                            predict_stage_t = time.perf_counter()
                            prepared = preprocessor(prepared)
                            predict_stage_s["preprocessor"] = time.perf_counter() - predict_stage_t
                            prepared_observation = prepared
                        return prepared_observation

                    with torch.inference_mode(), autocast_context:
                        predict_stage_t = time.perf_counter()
                        if not async_runner.active_chunk:
                            action_values = async_runner.predict_initial(_prepare_current_observation())
                        else:
                            if async_runner.should_swap():
                                swapped = async_runner.swap_if_ready()
                                if not swapped:
                                    upstream.logging.warning(
                                        "Async policy refill not ready at execute horizon; continuing old action chunk"
                                    )
                                    if async_runner.active_exhausted():
                                        upstream.logging.warning(
                                            "Async policy active chunk exhausted; waiting for background refill"
                                        )
                                        if async_runner.wait_for_refill():
                                            async_runner.swap_if_ready()
                            action_values = async_runner.next_action()
                        predict_stage_s["select_action"] = time.perf_counter() - predict_stage_t

                        if async_runner.needs_refill():
                            refill_started = async_runner.start_async_refill(
                                _prepare_current_observation()
                            )
                    queue_info = async_runner.queue_info()
                    queue_info["refill_started"] = refill_started
                    predict_timing = {
                        "total_s": time.perf_counter() - predict_total_t,
                        "stage_s": predict_stage_s,
                        "queue_info": queue_info,
                    }
                elif predict_timing_enabled:
                    action_values, predict_timing = _predict_action_with_timing(
                        observation=observation_frame,
                        policy=policy,
                        device=predict_device,
                        preprocessor=preprocessor,
                        postprocessor=postprocessor,
                        use_amp=policy.config.use_amp,
                        task=single_task,
                        robot_type=robot.robot_type,
                    )
                else:
                    action_values = upstream.predict_action(
                        observation=observation_frame,
                        policy=policy,
                        device=predict_device,
                        preprocessor=preprocessor,
                        postprocessor=postprocessor,
                        use_amp=policy.config.use_amp,
                        task=single_task,
                        robot_type=robot.robot_type,
                    )
                    predict_timing = None
                stage_s["predict"] = time.perf_counter() - stage_t
                if predict_timing_enabled and predict_timing is not None:
                    queue_info = predict_timing.get("queue_info", {})
                    should_log_predict = _should_log_predict_timing(
                        loop_index=loop_index,
                        trace_loops=predict_timing_trace_loops,
                        is_slow=(predict_timing["total_s"] * 1000.0) >= predict_timing_slow_ms,
                        queue_refill=bool(
                            queue_info.get("refill", False)
                            or queue_info.get("refill_started", False)
                        ),
                    )
                    if should_log_predict:
                        upstream.logging.info(
                            _format_predict_timing_line(
                                loop_index=loop_index,
                                phase_label=phase_label,
                                total_s=predict_timing["total_s"],
                                stage_s=predict_timing["stage_s"],
                                queue_info=queue_info,
                            )
                        )
                stage_t = time.perf_counter()
                act_processed_policy = upstream.make_robot_action(
                    action_values, dataset.features
                )
                stage_s["action_proc"] = time.perf_counter() - stage_t
            elif policy is None and isinstance(teleop, upstream.Teleoperator):
                stage_t = time.perf_counter()
                act = teleop.get_action()
                act_processed_teleop = teleop_action_processor((act, obs))
                stage_s["action_proc"] = time.perf_counter() - stage_t
            elif policy is None and isinstance(teleop, list):
                stage_t = time.perf_counter()
                arm_action = teleop_arm.get_action()
                arm_action = {f"arm_{k}": v for k, v in arm_action.items()}
                keyboard_action = teleop_keyboard.get_action()
                base_action = robot._from_keyboard_to_base_action(keyboard_action)
                act = {**arm_action, **base_action} if len(base_action) > 0 else arm_action
                act_processed_teleop = teleop_action_processor((act, obs))
                stage_s["action_proc"] = time.perf_counter() - stage_t
            else:
                no_action_count += 1
                if no_action_count == 1 or no_action_count % 10 == 0:
                    upstream.logging.warning(
                        "No policy or teleoperator provided, skipping action generation. "
                        "This is likely to happen when resetting the environment without a teleop device. "
                        "The robot won't be at its rest position at the start of the next episode."
                    )
                continue

            if hil_enabled and act_processed_policy is None:
                # Pure teleop segment (no policy) is human data by definition.
                intervention_flag = True
            if (
                hil_enabled
                and intervention_flag
                and teleop_action_for_hil is not None
                and act_processed_policy is not None
            ):
                try:
                    teleop_processed = teleop_action_processor((teleop_action_for_hil, obs))
                except Exception as exc:
                    upstream.logging.warning("HIL teleop action processing failed: %s", exc)
                else:
                    # Phase 1 scope: human takes over arms/grippers; head,
                    # lift and base stay on the policy action.
                    act_processed_policy, merged = _hil_merge_arm_actions(
                        act_processed_policy, teleop_processed
                    )
                    if not merged:
                        intervention_flag = False
            elif hil_enabled and intervention_flag and teleop_action_for_hil is None:
                intervention_flag = False
            stage_t = time.perf_counter()
            if act_processed_policy is not None:
                action_values = act_processed_policy
                robot_action_to_send = robot_action_processor((act_processed_policy, obs))
            else:
                action_values = act_processed_teleop
                robot_action_to_send = robot_action_processor((act_processed_teleop, obs))
            stage_s["action_proc"] = stage_s.get("action_proc", 0.0) + (time.perf_counter() - stage_t)
        else:
            action_values = None
            robot_action_to_send = None

        robot_reported_action = None
        if robot_action_to_send is not None:
            stage_t = time.perf_counter()
            robot_reported_action = robot.send_action(robot_action_to_send)
            stage_s["send"] = time.perf_counter() - stage_t

        if infer_log_enabled and action_values is not None and loop_index % infer_log_every == 0:
            _emit_inference_step(
                episode_index=episode_index,
                loop_index=loop_index,
                elapsed_s=time.perf_counter() - start_episode_t,
                loop_s=time.perf_counter() - start_loop_t,
                stage_s=stage_s,
                action_values=action_values,
                features=dataset.features,
            )

        if record_frames:
            stage_t = time.perf_counter()
            action_frame = upstream.build_dataset_frame(dataset.features, action_values, prefix=upstream.ACTION)
            frame = {**observation_frame, **action_frame, "task": single_task}
            if hil_enabled:
                frame[HIL_INTERVENTION_KEY] = np.array([bool(intervention_flag)], dtype=bool)
            stage_s["build_action"] = time.perf_counter() - stage_t
            stage_t = time.perf_counter()
            dataset.add_frame(frame)
            stage_s["add_frame"] = time.perf_counter() - stage_t
            if provenance_writer is not None and action_values is not None:
                command_dispatch_enabled = getattr(
                    getattr(robot, "config", None), "skip_send_action", None
                )
                if command_dispatch_enabled is not None:
                    command_dispatch_enabled = not bool(command_dispatch_enabled)
                provenance_writer.append_step(
                    observation_timestamp_s=observation_timestamp_s,
                    input_action=action_values,
                    robot_command=robot_action_to_send,
                    robot_reported_action=robot_reported_action,
                    command_dispatch_enabled=command_dispatch_enabled,
                )

        if display_data and (action_values is not None or not require_action):
            stage_t = time.perf_counter()
            _log_openflex_rerun_data(
                observation=obs_processed,
                action=action_values,
                compress_images=display_compressed_images,
                episode_index=episode_index,
                loop_index=loop_index,
                elapsed_s=time.perf_counter() - start_episode_t,
            )
            stage_s["display"] = time.perf_counter() - stage_t

        dt_s = time.perf_counter() - start_loop_t
        sleep_time_s: float = 1 / fps - dt_s
        if timing_enabled:
            now_t = time.perf_counter()
            should_log_timing = _should_log_record_timing(
                loop_index=loop_index,
                trace_loops=timing_trace_loops,
                interval_s=timing_interval_s,
                now_t=now_t,
                last_log_t=timing_last_log_t,
                is_slow=sleep_time_s < 0,
            )
            if should_log_timing:
                upstream.logging.info(
                    _format_record_timing_line(
                        loop_index=loop_index,
                        phase_label=phase_label,
                        total_s=dt_s,
                        stage_s=stage_s,
                    )
                )
                timing_last_log_t = now_t
        if sleep_time_s < 0 and time.perf_counter() - slow_loop_last_log_t >= 1.0:
            slow_loop_last_log_t = time.perf_counter()
            upstream.logging.warning(
                f"Record loop is running slower ({1 / dt_s:.1f} Hz) than the target FPS ({fps} Hz). Dataset frames might be dropped and robot control might be unstable. Common causes are: 1) Camera FPS not keeping up 2) Policy inference taking too long 3) CPU starvation"
            )

        upstream.precise_sleep(max(sleep_time_s, 0.0))

        timestamp = time.perf_counter() - start_episode_t
        progress.update(timestamp)

    progress.finish(timestamp)
    if async_runner is not None:
        async_runner.shutdown()


@upstream.parser.wrap()
def record(cfg: OpenFlexRecordConfig) -> upstream.LeRobotDataset:
    upstream.init_logging()
    # The GUI accepts a local directory name; LeRobot requires namespace/name.
    repo_id = cfg.dataset.repo_id.strip()
    if repo_id and "/" not in repo_id and not cfg.dataset.push_to_hub:
        repo_id = f"local/{repo_id}"
    cfg.dataset.repo_id = repo_id
    if not cfg.resume:
        upstream.sanity_check_dataset_name(
            cfg.dataset.repo_id,
            _policy_config_for_dataset_name_check(cfg),
        )
    upstream.logging.info(upstream.pformat(upstream.asdict(cfg)))
    if cfg.display_data:
        upstream.init_rerun(session_name="recording", ip=cfg.display_ip, port=cfg.display_port)
    display_compressed_images = (
        True
        if (cfg.display_data and cfg.display_ip is not None and cfg.display_port is not None)
        else cfg.display_compressed_images
    )

    robot = upstream.make_robot_from_config(cfg.robot)
    teleop = upstream.make_teleoperator_from_config(cfg.teleop) if cfg.teleop is not None else None

    teleop_action_processor, robot_action_processor, robot_observation_processor = (
        upstream.make_default_processors()
    )

    action_features = _get_dataset_action_features(robot, teleop, cfg.policy)
    if action_features is not robot.action_features:
        upstream.logging.info(
            "Using teleop.action_features as dataset action schema for teleop-only recording."
        )
    _require_matching_base_vla_config(robot, teleop)

    dataset_features = upstream.combine_feature_dicts(
        upstream.aggregate_pipeline_dataset_features(
            pipeline=teleop_action_processor,
            initial_features=upstream.create_initial_features(action=action_features),
            use_videos=cfg.dataset.video,
        ),
        upstream.aggregate_pipeline_dataset_features(
            pipeline=robot_observation_processor,
            initial_features=upstream.create_initial_features(observation=robot.observation_features),
            use_videos=cfg.dataset.video,
        ),
    )
    tactile_features = getattr(robot, "tactile_features", {})
    dataset_features = add_tactile_dataset_features(dataset_features, tactile_features)
    if tactile_features:
        upstream.logging.info(
            "柔电触觉 data collection enabled: %s",
            tactile_metadata(tactile_features),
        )
    if cfg.openflex_hil_enabled:
        dataset_features[HIL_INTERVENTION_KEY] = {
            "dtype": "bool",
            "shape": (1,),
            "names": None,
        }
        upstream.logging.info(
            "OpenFlex HIL enabled: recording per-frame '%s' flag; "
            "policy and teleop share the same episode.",
            HIL_INTERVENTION_KEY,
        )

    dataset = None
    listener = None
    provenance_writer: EpisodeProvenanceWriter | None = None
    provenance_config_sha256: str | None = None
    provenance_input_source: str | None = None

    try:
        if cfg.resume:
            dataset = upstream.LeRobotDataset(
                cfg.dataset.repo_id,
                **_make_dataset_open_kwargs(cfg),
            )

            if hasattr(robot, "cameras") and len(robot.cameras) > 0:
                dataset.start_image_writer(
                    num_processes=cfg.dataset.num_image_writer_processes,
                    num_threads=cfg.dataset.num_image_writer_threads_per_camera * len(robot.cameras),
                )
            upstream.sanity_check_dataset_robot_compatibility(
                dataset, robot, cfg.dataset.fps, dataset_features
            )
        else:
            dataset = upstream.LeRobotDataset.create(
                cfg.dataset.repo_id,
                cfg.dataset.fps,
                **_make_dataset_create_kwargs(cfg, robot, dataset_features),
            )

        _limit_image_writer_queue(dataset, len(robot.cameras))
        _save_effective_recording_config(dataset, cfg)

        provenance_writer = _make_episode_provenance_writer(dataset, cfg.dataset.repo_id)
        provenance_config_sha256 = _record_config_sha256(cfg)

        policy = None if cfg.policy is None else upstream.make_policy(cfg.policy, ds_meta=dataset.meta)
        preprocessor = None
        postprocessor = None
        if cfg.policy is not None:
            preprocessor, postprocessor = upstream.make_pre_post_processors(
                policy_cfg=cfg.policy,
                pretrained_path=cfg.policy.pretrained_path,
                dataset_stats=upstream.rename_stats(dataset.meta.stats, cfg.dataset.rename_map),
                preprocessor_overrides={
                    "device_processor": {"device": cfg.policy.device},
                    "rename_observations_processor": {"rename_map": cfg.dataset.rename_map},
                },
            )
        remote_policy_client = None
        if cfg.openflex_async_policy_server is not None:
            from lerobot.datasets.utils import hw_to_dataset_features
            from lerobot.utils.constants import OBS_STR
            from openflex_remote_async_policy import RemoteAsyncPolicyClient

            remote_policy_client = RemoteAsyncPolicyClient(
                server_address=cfg.openflex_async_policy_server,
                policy_type=cfg.openflex_async_policy_type,
                pretrained_name_or_path=cfg.openflex_async_policy_path,
                actions_per_chunk=cfg.openflex_async_actions_per_chunk,
                chunk_size_threshold=cfg.openflex_async_chunk_size_threshold,
                aggregate_fn_name=cfg.openflex_async_aggregate_fn,
                policy_device=cfg.openflex_async_policy_device,
                fps=cfg.dataset.fps,
                lerobot_features=hw_to_dataset_features(robot.observation_features, OBS_STR, use_video=False),
                rename_map=cfg.dataset.rename_map,
            )
            remote_policy_client.start()
            upstream.logging.info(
                "OpenFlex remote async policy enabled: server=%s policy=%s actions_per_chunk=%s threshold=%.2f aggregate=%s",
                cfg.openflex_async_policy_server,
                cfg.openflex_async_policy_type,
                cfg.openflex_async_actions_per_chunk,
                cfg.openflex_async_chunk_size_threshold,
                cfg.openflex_async_aggregate_fn,
            )

        provenance_input_source = _record_input_source(cfg, remote_policy_client)

        robot.connect()
        if tactile_features:
            orientations = robot.begin_tactile_recording()
            save_tactile_metadata(dataset.root, tactile_features, orientations, resume=cfg.resume)
            upstream.logging.info("触觉方向已核对并锁定：%s", orientations)
        if teleop is not None:
            teleop.connect()

        listener, events = _init_debounced_keyboard_listener()

        # Setup signal handlers for remote control
        _setup_signal_handlers(events)

        if not _is_streaming_encoding_enabled(cfg):
            upstream.logging.info(
                "Streaming encoding is disabled. If you have capable hardware, consider enabling it for way faster episode saving. --dataset.streaming_encoding=true --dataset.encoder_threads=2 # --dataset.vcodec=auto. More info in the documentation: https://huggingface.co/docs/lerobot/streaming_video_encoding"
            )

        with upstream.VideoEncodingManager(dataset):
            recorded_episodes = 0
            while recorded_episodes < cfg.dataset.num_episodes and not events["stop_recording"]:
                current_episode = recorded_episodes + 1
                provenance_writer.begin_episode(
                    dataset_episode_index=int(dataset.num_episodes),
                    task_id=cfg.dataset.single_task or "unspecified_task",
                    input_source=provenance_input_source or "unknown",
                    config_sha256=provenance_config_sha256 or "unknown",
                )
                _emit_collection_progress(
                    "recording",
                    recorded_episodes,
                    current_episode,
                    cfg.dataset.num_episodes,
                )
                _call_optional_component_hook(robot, "robot", "begin_episode")
                _call_optional_teleop_hook(teleop, "begin_episode")
                upstream.log_say(f"Recording episode {dataset.num_episodes}", cfg.play_sounds)
                _record_loop_with_progress(
                    robot=robot,
                    events=events,
                    fps=cfg.dataset.fps,
                    teleop_action_processor=teleop_action_processor,
                    robot_action_processor=robot_action_processor,
                    robot_observation_processor=robot_observation_processor,
                    teleop=teleop,
                    policy=policy,
                    remote_policy_client=remote_policy_client,
                    preprocessor=preprocessor,
                    postprocessor=postprocessor,
                    dataset=dataset,
                    control_time_s=cfg.dataset.episode_time_s,
                    single_task=cfg.dataset.single_task,
                    display_data=cfg.display_data,
                    display_compressed_images=display_compressed_images,
                    phase_label="REC",
                    episode_index=recorded_episodes + 1,
                    total_episodes=cfg.dataset.num_episodes,
                    hil_enabled=cfg.openflex_hil_enabled,
                    provenance_writer=provenance_writer,
                )

                if events["stop_recording"] or events.get("discard_current_episode", False):
                    if provenance_writer.has_active_episode:
                        provenance_writer.discard_episode(reason="stop request")
                    _discard_current_episode_buffer(dataset, "stop request")
                    _emit_collection_progress(
                        "stopped",
                        recorded_episodes,
                        current_episode,
                        cfg.dataset.num_episodes,
                    )
                    break

                if not events["stop_recording"] and (
                    (recorded_episodes < cfg.dataset.num_episodes - 1) or events["rerecord_episode"]
                ):
                    _emit_collection_progress(
                        "resetting",
                        recorded_episodes,
                        current_episode,
                        cfg.dataset.num_episodes,
                    )
                    _call_optional_component_hook(robot, "robot", "begin_reset")
                    _call_optional_teleop_hook(teleop, "begin_reset")
                    upstream.log_say("Reset the environment", cfg.play_sounds)

                    if robot.name == "unitree_g1":
                        robot.reset()

                    # Reset is only a timed environment-return phase. It must not
                    # record dataset frames or require live teleop action streams.
                    # Otherwise a stale VR / arm command topic can abort a valid
                    # recording right after an episode is finished.
                    _record_loop_with_progress(
                        robot=robot,
                        events=events,
                        fps=cfg.dataset.fps,
                        teleop_action_processor=teleop_action_processor,
                        robot_action_processor=robot_action_processor,
                        robot_observation_processor=robot_observation_processor,
                        teleop=teleop,
                        control_time_s=cfg.dataset.reset_time_s,
                        single_task=cfg.dataset.single_task,
                        display_data=cfg.display_data,
                        phase_label="RST",
                        episode_index=recorded_episodes + 1,
                        total_episodes=cfg.dataset.num_episodes,
                        record_frames=False,
                        require_action=False,
                    )

                if events["stop_recording"] or events.get("discard_current_episode", False):
                    if provenance_writer.has_active_episode:
                        provenance_writer.discard_episode(reason="stop request")
                    _discard_current_episode_buffer(dataset, "stop request")
                    _emit_collection_progress(
                        "stopped",
                        recorded_episodes,
                        current_episode,
                        cfg.dataset.num_episodes,
                    )
                    break

                if events["rerecord_episode"]:
                    upstream.log_say("Re-record episode", cfg.play_sounds)
                    _emit_collection_progress(
                        "rerecording",
                        recorded_episodes,
                        current_episode,
                        cfg.dataset.num_episodes,
                    )
                    events["rerecord_episode"] = False
                    events["exit_early"] = False
                    if provenance_writer.has_active_episode:
                        provenance_writer.discard_episode(reason="rerecord requested")
                    dataset.clear_episode_buffer()
                    continue

                expected_dataset_frames = _episode_buffer_size(dataset)
                dataset.save_episode()
                provenance_writer.finish_episode(expected_dataset_frames=expected_dataset_frames)
                recorded_episodes += 1
                upstream.logging.info(
                    "Saved episode %s/%s",
                    recorded_episodes,
                    cfg.dataset.num_episodes,
                )
                _emit_collection_progress(
                    "saved",
                    recorded_episodes,
                    min(recorded_episodes + 1, cfg.dataset.num_episodes),
                    cfg.dataset.num_episodes,
                )
    except Exception:
        upstream.logging.exception("OpenFlex recorder failed unexpectedly.")
        traceback.print_exc()
        raise
    finally:
        upstream.log_say("Stop recording", cfg.play_sounds, blocking=True)

        if provenance_writer is not None and provenance_writer.has_active_episode:
            try:
                provenance_writer.mark_incomplete(reason="recorder_shutdown_before_episode_commit")
            except Exception:
                upstream.logging.exception("Failed to close incomplete episode provenance sidecar.")

        if tactile_features:
            try:
                robot.end_tactile_recording()
            except Exception:
                upstream.logging.exception("释放触觉录制锁失败，需检查驱动状态")
        if dataset:
            dataset.finalize()

        if robot.is_connected:
            robot.disconnect()
        if teleop and teleop.is_connected:
            teleop.disconnect()
        if "remote_policy_client" in locals() and remote_policy_client is not None:
            remote_policy_client.close()

        if not upstream.is_headless() and listener:
            listener.stop()

        _push_dataset_to_hub_if_requested(cfg, dataset)

        upstream.log_say("Exiting", cfg.play_sounds)
    return dataset


def main() -> None:
    # These local ROS 2 bridge packages are installed into the colcon workspace,
    # but may not expose entry-point metadata consistently across build modes.
    # Importing them eagerly ensures the `register_subclass()` decorators run.
    import lerobot_robot_openflex_follower_ros2.config  # noqa: F401
    import lerobot_teleoperator_openflex_leader_ros2.config  # noqa: F401

    schema_config, camera_config = _extract_global_config_args(sys.argv)
    if schema_config:
        os.environ[SCHEMA_CONFIG_ENV] = schema_config
    if camera_config:
        os.environ[CAMERA_CONFIG_ENV] = camera_config

    upstream.register_third_party_plugins()
    record()


if __name__ == "__main__":
    main()
