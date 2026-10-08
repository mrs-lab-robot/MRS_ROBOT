"""Pure-Python model for the GUI's single simulation/collection entry."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
from pathlib import PurePosixPath
import re
from typing import Any, Mapping
from uuid import uuid4


def _integer_ratio(numerator: float, denominator: float) -> bool:
    ratio = numerator / denominator
    return abs(ratio - round(ratio)) < 1e-6


@dataclass(frozen=True)
class UnifiedSessionConfig:
    """All values needed to create one Isaac Lab-managed capture session."""

    machine_id: str
    simulation_repo_root: str
    isaac_lab_python: str
    lerobot_python: str
    episode_root: str
    dataset_root: str
    embodiment_id: str
    scene_id: str
    task_id: str
    sensors: Mapping[str, float] = field(default_factory=dict)
    gpu_id: int = 0
    physics_hz: float = 120.0
    control_hz: float = 30.0
    render_hz: float = 30.0
    output_fps: float = 30.0
    headless: bool = False
    teleop_mode: str = "keyboard"
    sim_client_address: str = ""
    ros_setup: str = ""
    underlay_setup: str = ""
    workspace_root: str = ""
    isaac_urdf_path: str = ""
    ros_domain_id: int = 49
    enable_rviz: bool = False
    enable_rerun: bool = False
    random_seed: int = 0
    dataset_id: str = ""

    def validate(self) -> None:
        """Reject an incomplete or non-deterministic runtime configuration."""
        required_paths = {
            "simulation_repo_root": self.simulation_repo_root,
            "isaac_lab_python": self.isaac_lab_python,
            "lerobot_python": self.lerobot_python,
            "episode_root": self.episode_root,
            "dataset_root": self.dataset_root,
        }
        for name, value in required_paths.items():
            if not str(value).strip() or not Path(value).expanduser().is_absolute():
                raise ValueError(f"{name} 必须是绝对路径")
        if not self.dataset_id.strip():
            raise ValueError("LeRobot 数据集 ID 不能为空")
        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)?",
            self.dataset_id.strip(),
        ):
            raise ValueError("LeRobot 数据集 ID 必须是安全的 repo 或 namespace/repo 标识")
        if self.teleop_mode not in {"vr", "keyboard"}:
            raise ValueError("遥操作方式必须是 vr 或 keyboard")
        if self.teleop_mode == "vr":
            for name, value in (
                ("ROS 2 setup", self.ros_setup),
                ("OpenFleX underlay setup", self.underlay_setup),
            ):
                if not str(value).strip() or not Path(value).is_absolute():
                    raise ValueError(f"VR 遥操作需要有效的{name}绝对路径")
            if (
                isinstance(self.ros_domain_id, bool)
                or not isinstance(self.ros_domain_id, int)
                or not 0 <= self.ros_domain_id <= 232
            ):
                raise ValueError("VR ROS_DOMAIN_ID 必须是 0 到 232 之间的整数")
            if self.task_id == "dual_arm_box_transport" and not Path(
                self.isaac_urdf_path
            ).is_absolute():
                raise ValueError("双臂 VR 遥操作需要 Isaac IK 使用的 URDF 绝对路径")
        if isinstance(self.gpu_id, bool) or not isinstance(self.gpu_id, int) or self.gpu_id < 0:
            raise ValueError("GPU 必须是非负整数")
        if isinstance(self.random_seed, bool) or not isinstance(self.random_seed, int) or self.random_seed < 0:
            raise ValueError("随机种子必须是非负整数")
        for name, value in (
            ("physics_hz", self.physics_hz),
            ("control_hz", self.control_hz),
            ("render_hz", self.render_hz),
            ("output_fps", self.output_fps),
        ):
            if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) <= 0:
                raise ValueError(f"{name} 必须是正数")
        if not _integer_ratio(self.physics_hz, self.control_hz):
            raise ValueError("物理频率必须能被控制频率整除")
        if not _integer_ratio(self.physics_hz, self.render_hz):
            raise ValueError("物理频率必须能被渲染频率整除")
        if self.output_fps > self.render_hz or not _integer_ratio(self.render_hz, self.output_fps):
            raise ValueError("数据集帧率必须不高于渲染频率且能映射到渲染 tick")
        for sensor_id, frequency in self.sensors.items():
            try:
                sensor_frequency = float(frequency)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"传感器 {sensor_id} 频率无效") from exc
            if not math.isfinite(sensor_frequency) or sensor_frequency <= 0:
                raise ValueError(f"传感器 {sensor_id} 频率必须为正数")
            base_frequency = self.render_hz if "camera" in sensor_id.lower() else self.control_hz
            if sensor_frequency > base_frequency or not _integer_ratio(base_frequency, sensor_frequency):
                if not _integer_ratio(self.physics_hz, sensor_frequency):
                    raise ValueError(f"传感器 {sensor_id} 频率无法映射到整数仿真 tick")

    @property
    def config_hash(self) -> str:
        encoded = json.dumps(
            self._payload_without_hash(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def to_payload(self) -> dict[str, Any]:
        """Return the frozen payload sent to the worker/API."""
        payload = self._payload_without_hash()
        payload["config_hash"] = self.config_hash
        return payload

    def to_worker_config(self, *, session_id: str | None = None) -> dict[str, Any]:
        """Translate the GUI model to the shared ``SessionConfig`` wire shape."""
        sensor_types = {
            sensor_id: self._sensor_type(sensor_id)
            for sensor_id in self.sensors
        }
        metadata = {"gui_config_hash": self.config_hash}
        if self.teleop_mode == "vr":
            metadata["ros2_runtime"] = {
                "ros_setup": self.ros_setup,
                "underlay_setup": self.underlay_setup,
                "workspace_root": self.workspace_root,
                "domain_id": self.ros_domain_id,
                "isaac_urdf_path": self.isaac_urdf_path,
            }
        return {
            "schema_version": 1,
            "session_id": session_id or str(uuid4()),
            "embodiment_id": self.embodiment_id,
            "scene_id": self.scene_id,
            "task_id": self.task_id,
            "frequency": {
                "physics_hz": self.physics_hz,
                "control_hz": self.control_hz,
                "render_hz": self.render_hz,
                "output_fps": self.output_fps,
            },
            "sensors": [
                {
                    "sensor_id": sensor_id,
                    "sensor_type": sensor_types[sensor_id],
                    "enabled": True,
                    "frequency_hz": frequency,
                    "params": {},
                }
                for sensor_id, frequency in sorted(self.sensors.items())
            ],
            "headless": self.headless,
            "gpu_id": self.gpu_id,
            "episode_root": self.episode_root,
            "enable_recording": True,
            "metadata": metadata,
            "machine_id": self.machine_id,
            "simulation_repo_root": self.simulation_repo_root,
            "isaac_lab_python": self.isaac_lab_python,
            "lerobot_python": self.lerobot_python,
            "dataset_root": self.dataset_root,
            "dataset_id": self.dataset_id,
            "sim_client_address": self.sim_client_address,
            "teleop_mode": self.teleop_mode,
            "enable_rviz": self.enable_rviz,
            "enable_rerun": self.enable_rerun,
            "random_seed": self.random_seed,
            "capture_fields": ["action", "state", "task"],
        }

    @staticmethod
    def _sensor_type(sensor_id: str) -> str:
        normalized = sensor_id.lower()
        if "camera" in normalized or normalized in {"base_camera", "head_camera"}:
            return "camera"
        if "lidar" in normalized or "mid360" in normalized:
            return "lidar"
        if "imu" in normalized:
            return "imu"
        if "tactile" in normalized or "touch" in normalized:
            return "tactile"
        if "local" in normalized or "odom" in normalized or "fastlio" in normalized:
            return "localization"
        return "state"

    def _payload_without_hash(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "machine": {"id": self.machine_id},
            "robot": {"id": self.embodiment_id},
            "scene": {"id": self.scene_id},
            "task": {"id": self.task_id},
            "runtime": {
                "simulation_repo_root": self.simulation_repo_root,
                "isaac_lab_python": self.isaac_lab_python,
                "lerobot_python": self.lerobot_python,
                "gpu_id": self.gpu_id,
                "physics_hz": self.physics_hz,
                "control_hz": self.control_hz,
                "render_hz": self.render_hz,
                "headless": self.headless,
                "teleop_mode": self.teleop_mode,
                "sim_client_address": self.sim_client_address,
                "ros_setup": self.ros_setup,
                "underlay_setup": self.underlay_setup,
                "workspace_root": self.workspace_root,
                "isaac_urdf_path": self.isaac_urdf_path,
                "ros_domain_id": self.ros_domain_id,
                "enable_rviz": self.enable_rviz,
                "enable_rerun": self.enable_rerun,
                "random_seed": self.random_seed,
            },
            "sensors": {
                sensor_id: {"enabled": True, "frequency_hz": frequency}
                for sensor_id, frequency in sorted(self.sensors.items())
            },
            "capture": {
                "episode_root": self.episode_root,
                "dataset_root": self.dataset_root,
                "dataset_id": self.dataset_id,
                "output_fps": self.output_fps,
            },
        }

    @classmethod
    def from_machine_profile(
        cls,
        profile: Mapping[str, Any],
        *,
        embodiment_id: str,
        scene_id: str,
        task_id: str,
        sensors: Mapping[str, float],
        **overrides: Any,
    ) -> "UnifiedSessionConfig":
        """Construct a session while accepting legacy profile aliases."""
        isaac_lab_python = str(
            profile.get("isaac_lab_python") or profile.get("arena_python_path", "")
        )
        episode_root = str(
            profile.get("episode_root") or profile.get("arena_hdf5_root", "")
        )
        repo_root = str(profile.get("repo_root", ""))
        isaac_urdf_path = str(
            profile.get("isaac_urdf_path")
            or (
                str(PurePosixPath(repo_root) / "reports/runtime/generated/robot_control_only.urdf")
                if repo_root
                else ""
            )
        )
        return cls(
            machine_id=str(profile.get("id", "local")),
            simulation_repo_root=repo_root,
            isaac_lab_python=isaac_lab_python,
            lerobot_python=str(profile.get("lerobot_python", "")),
            episode_root=episode_root,
            dataset_root=str(overrides.pop("dataset_root", profile.get("dataset_root", ""))),
            embodiment_id=embodiment_id,
            scene_id=scene_id,
            task_id=task_id,
            sensors=sensors,
            dataset_id=str(overrides.pop("dataset_id", profile.get("dataset_id", ""))),
            sim_client_address=str(
                overrides.pop(
                    "sim_client_address",
                    profile.get("sim_client_address") or profile.get("arena_client_address", ""),
                )
            ),
            ros_setup=str(overrides.pop("ros_setup", profile.get("ros_setup", ""))),
            underlay_setup=str(
                overrides.pop("underlay_setup", profile.get("underlay_setup", ""))
            ),
            workspace_root=str(
                overrides.pop("workspace_root", profile.get("vla_workspace", ""))
            ),
            isaac_urdf_path=str(
                overrides.pop("isaac_urdf_path", isaac_urdf_path)
            ),
            ros_domain_id=int(overrides.pop("ros_domain_id", profile.get("ros_domain_id", 49))),
            gpu_id=int(overrides.pop("gpu_id", profile.get("gpu_id", 0))),
            physics_hz=float(overrides.pop("physics_hz", profile.get("physics_hz", 120))),
            control_hz=float(overrides.pop("control_hz", profile.get("control_hz", 30))),
            render_hz=float(overrides.pop("render_hz", profile.get("render_hz", 30))),
            **overrides,
        )
