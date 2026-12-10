"""Local HTTP/Unix bridge for predefined robot actions.

Runs inside the ROS 2 workspace and executes head gestures, arm/gripper moves,
short base moves and taught-motion replays. The voice application is only an
HTTP client; it never imports ROS or publishes joint/velocity commands.

HTTP JSON over a Unix socket:
  GET  /status           readiness, capabilities and taught-motion catalog
  POST /actions          {request_id, action} or legacy {request_id, gesture}
  POST /motions          {request_id, motion, speed?}
  POST /cancel           {request_id} (null means the current action)
"""

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
import json
import math
import os
from pathlib import Path
import socketserver
import stat
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from rclpy.qos import qos_profile_sensor_data
from controller_manager_msgs.srv import ListControllers
from geometry_msgs.msg import Twist
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64MultiArray

from . import motions as motion_lib


HEAD_ACTIONS = {"head_nod", "head_shake", "head_home"}
ARM_ACTIONS = {
    "arm_up", "arm_down", "arm_home",
    "arm_up_left", "arm_down_left", "arm_home_left",
    "arm_up_right", "arm_down_right", "arm_home_right",
}
GRIPPER_ACTIONS = {
    "gripper_open", "gripper_close",
    "gripper_open_left", "gripper_close_left",
    "gripper_open_right", "gripper_close_right",
}
BASE_ACTIONS = {
    "move_forward", "move_backward", "move_left", "move_right",
    "turn_left", "turn_right", "move_stop",
    "move_forward_far", "move_backward_far",
}
BODY_ACTIONS = ARM_ACTIONS | GRIPPER_ACTIONS | BASE_ACTIONS
ALL_ACTIONS = HEAD_ACTIONS | BODY_ACTIONS

VR_LOCK_WINDOW = 1.0
VR_LOCK_HOLD = 0.8
VR_LOCK_MIN_MSGS = 5
SELF_PUB_GRACE = 0.15


def _sides_for(action: str) -> tuple[str, ...]:
    if action.endswith("_left"):
        return ("left",)
    if action.endswith("_right"):
        return ("right",)
    return ("left", "right")


@dataclass
class Motion:
    request_id: str
    action: str
    kind: str
    sides: tuple = ("left", "right")
    segments: list = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)
    cancel: bool = False
    stable_since: float = 0.0
    error_since: float = 0.0
    next_waypoint: int = 0
    hold: object | None = None
    result: dict = field(default_factory=dict)
    deadline: float = 0.0
    arm_targets: dict = field(default_factory=dict)
    base_velocity: tuple = (0.0, 0.0, 0.0)
    base_deadline: float = 0.0
    motion_key: str = ""
    motion_arm: str = ""
    motion_frames: list = field(default_factory=list)
    motion_duration: float = 0.0
    motion_speed: float = 1.0
    motion_started: float = 0.0
    paused: bool = False
    pause_started: float = 0.0
    paused_total: float = 0.0


class ActionBridge(Node):
    def __init__(self):
        super().__init__("openflex_actions")
        left_joints = ["openarmx_left_joint%d" % i for i in range(1, 8)]
        left_joints.append("openarmx_left_finger_joint1")
        right_joints = ["openarmx_right_joint%d" % i for i in range(1, 8)]
        right_joints.append("openarmx_right_finger_joint1")
        defaults = {
            "socket_path": "",
            "controller_service": "/controller_manager/list_controllers",
            "joint_state_topic": "/joint_states",
            # head
            "controller": "",          # legacy alias for head_controller
            "command_topic": "",       # legacy alias for head_command_topic
            "head_controller": "head_forward_position_controller",
            "head_command_topic": "/head_forward_position_controller/commands",
            "yaw_joint": "openarmx_head_yaw_joint",
            "pitch_joint": "openarmx_head_pitch_joint",
            "yaw_min": -1.3, "yaw_max": 1.3,
            "pitch_min": -0.8, "pitch_max": 0.3,
            "nod_amplitude": 0.10, "shake_amplitude": 0.15,
            "max_speed": 0.45, "tolerance": 0.025,
            # arms and grippers
            "left_arm_controller": "left_forward_position_controller",
            "right_arm_controller": "right_forward_position_controller",
            "left_arm_command_topic": "/left_forward_position_controller/commands",
            "right_arm_command_topic": "/right_forward_position_controller/commands",
            "left_arm_joints": left_joints,
            "right_arm_joints": right_joints,
            "arm_joint_min": [-1.25, -1.70, -1.57, 0.0, -1.50, -0.75, -1.40],
            "arm_joint_max": [3.00, 1.70, 1.57, 1.80, 1.50, 0.75, 1.40],
            "finger_min": 0.0, "finger_max": 0.044,
            "arm_lift_joint": 1, "arm_lift_step": 0.20, "arm_lift_sign": -1.0,
            "arm_step": 0.01, "gripper_step": 0.002,
            "arm_tolerance": 0.05, "gripper_tolerance": 0.005,
            "arm_timeout": 10.0,
            # base
            "base_controller": "swerve_drive_controller",
            "cmd_vel_topic": "/cmd_vel",
            "max_vx": 0.12, "max_vy": 0.10, "max_wz": 0.5, "max_move_secs": 1.5,
            # taught motions
            "motions_dir": motion_lib.DEFAULT_MOTIONS_DIR,
            "motion_speed_min": 0.25, "motion_speed_max": 3.0,
        }
        self.cfg = {key: self.declare_parameter(key, value).value
                    for key, value in defaults.items()}
        # Legacy head-only configs used controller/command_topic.
        if str(self.cfg["controller"]).strip():
            self.cfg["head_controller"] = str(self.cfg["controller"]).strip()
        if str(self.cfg["command_topic"]).strip():
            self.cfg["head_command_topic"] = str(self.cfg["command_topic"]).strip()
        for key in ("yaw_min", "yaw_max", "pitch_min", "pitch_max", "nod_amplitude",
                    "shake_amplitude", "max_speed", "tolerance", "arm_lift_step",
                    "arm_lift_sign", "arm_step", "gripper_step", "arm_tolerance",
                    "gripper_tolerance", "arm_timeout", "max_vx", "max_vy", "max_wz",
                    "max_move_secs", "finger_min", "finger_max", "motion_speed_min",
                    "motion_speed_max"):
            if not math.isfinite(float(self.cfg[key])):
                raise ValueError(f"Invalid parameter: {key}")
        if not (-1.5708 <= self.cfg["yaw_min"] < 0 < self.cfg["yaw_max"] <= 1.5708
                and -1.086 <= self.cfg["pitch_min"] < 0 < self.cfg["pitch_max"] <= 0.403
                and 0 < self.cfg["max_speed"] <= 0.5
                and 0 < self.cfg["tolerance"] <= 0.05
                and 2 * self.cfg["tolerance"] < self.cfg["nod_amplitude"] <= 0.2
                and 2 * self.cfg["tolerance"] < self.cfg["shake_amplitude"] <= 0.25):
            raise ValueError("Head limits, speed or gesture amplitude are invalid")
        for side in ("left", "right"):
            if len(self.cfg[f"{side}_arm_joints"]) != 8:
                raise ValueError(f"{side}_arm_joints must contain 8 joints")
        if (len(self.cfg["arm_joint_min"]) != 7 or len(self.cfg["arm_joint_max"]) != 7
                or any(lo >= hi for lo, hi in zip(self.cfg["arm_joint_min"],
                                                  self.cfg["arm_joint_max"]))
                or not 0 <= self.cfg["finger_min"] < self.cfg["finger_max"]):
            raise ValueError("Arm or finger limits are invalid")
        if (self.cfg["arm_step"] <= 0 or self.cfg["gripper_step"] <= 0
                or self.cfg["arm_timeout"] <= 0):
            raise ValueError("Arm step or timeout is invalid")
        if not (0 < self.cfg["max_vx"] <= 0.2 and 0 < self.cfg["max_vy"] <= 0.2
                and 0 < self.cfg["max_wz"] <= 1.0 and 0.1 <= self.cfg["max_move_secs"] <= 3.0):
            raise ValueError("Base speed or duration is invalid")
        if not 0 < self.cfg["motion_speed_min"] <= self.cfg["motion_speed_max"] <= 5.0:
            raise ValueError("Motion speed range is invalid")

        self.lock = threading.RLock()
        self.joints: dict[str, float] = {}
        self.pose = None
        self.speed = math.inf
        self.pose_time = 0.0
        self.controller_time = 0.0
        self.active_controllers: set[str] = set()
        self.controller_future = None
        self.controller_future_started = 0.0
        self.active: Motion | None = None
        self.history: OrderedDict[str, Motion] = OrderedDict()
        self._last_base_pub = 0.0
        self._ext_cmd_times: deque[float] = deque()
        self._vr_lock_until = 0.0

        self.head_publisher = self.create_publisher(
            Float64MultiArray, self.cfg["head_command_topic"], 1)
        self.arm_publishers = {
            "left": self.create_publisher(
                Float64MultiArray, self.cfg["left_arm_command_topic"], 1),
            "right": self.create_publisher(
                Float64MultiArray, self.cfg["right_arm_command_topic"], 1),
        }
        self.base_publisher = self.create_publisher(Twist, self.cfg["cmd_vel_topic"], 10)
        self.create_subscription(JointState, self.cfg["joint_state_topic"], self.on_joints,
                                 qos_profile_sensor_data)
        # Observe other /cmd_vel publishers (VR teleoperation). The bridge only
        # publishes on this topic for short base moves.
        self.create_subscription(Twist, self.cfg["cmd_vel_topic"], self.on_cmd_vel,
                                 qos_profile_sensor_data)
        self.controller_client = self.create_client(
            ListControllers, self.cfg["controller_service"])
        self.create_timer(0.5, self.check_controller)
        self.create_timer(0.02, self.tick)

    # ── state ────────────────────────────────────────────────
    def on_joints(self, msg):
        values = dict(zip(msg.name, msg.position))
        now = time.monotonic()
        with self.lock:
            self.joints = {name: float(value) for name, value in values.items()
                           if math.isfinite(value)}
            head = tuple(self.joints.get(self.cfg[key], math.nan)
                         for key in ("yaw_joint", "pitch_joint"))
            if all(math.isfinite(value) for value in head):
                if self.pose is not None and now > self.pose_time:
                    self.speed = max(abs(a - b) for a, b in zip(head, self.pose)) / (
                        now - self.pose_time)
                self.pose = head
            self.pose_time = now

    def on_cmd_vel(self, _msg):
        now = time.monotonic()
        if now - self._last_base_pub < SELF_PUB_GRACE:
            return
        self._ext_cmd_times.append(now)
        while self._ext_cmd_times and now - self._ext_cmd_times[0] > VR_LOCK_WINDOW:
            self._ext_cmd_times.popleft()
        if len(self._ext_cmd_times) >= VR_LOCK_MIN_MSGS:
            self._vr_lock_until = now + VR_LOCK_HOLD

    def vr_locked(self) -> bool:
        return time.monotonic() < self._vr_lock_until

    def check_controller(self):
        now = time.monotonic()
        if self.controller_future is not None:
            if now - self.controller_future_started <= 2.0:
                return
            # The controller manager was restarted or the service call never
            # completed. Drop it so later timer ticks can discover the new one.
            stale = self.controller_future
            self.controller_future = None
            self.controller_future_started = 0.0
            try:
                stale.cancel()
            except Exception:  # noqa: BLE001
                pass
        if not self.controller_client.service_is_ready():
            return
        future = self.controller_client.call_async(ListControllers.Request())
        self.controller_future = future
        self.controller_future_started = now

        def received(done):
            with self.lock:
                if self.controller_future is not done:
                    return
                self.controller_future = None
                self.controller_future_started = 0.0
                try:
                    controllers = done.result().controller
                    self.active_controllers = {
                        item.name for item in controllers if item.state == "active"
                    }
                    self.controller_time = time.monotonic()
                except Exception:  # noqa: BLE001
                    self.active_controllers = set()
        future.add_done_callback(received)

    def controller_active(self, name: str) -> bool:
        return (name in self.active_controllers
                and time.monotonic() - self.controller_time <= 2.0)

    def in_limits(self, pose) -> bool:
        return (self.cfg["yaw_min"] <= pose[0] <= self.cfg["yaw_max"]
                and self.cfg["pitch_min"] <= pose[1] <= self.cfg["pitch_max"])

    def arm_values(self, side: str) -> list[float] | None:
        values = []
        for name in self.cfg[f"{side}_arm_joints"]:
            value = self.joints.get(name)
            if value is None:
                return None
            values.append(value)
        return values

    def problem(self, kind: str, sides=("left", "right")) -> str:
        now = time.monotonic()
        if not self.joints or now - self.pose_time > 0.5:
            return ("未收到最新的关节状态。请打开机器人控制台，点击检查全部状态，"
                    "确认电机连接正常并启动整机控制后再试。")
        if kind == "head":
            if not self.controller_active(self.cfg["head_controller"]):
                return ("头部控制未就绪或状态无法确认。请在机器人控制台启动整机控制，"
                        "并确认头部控制器正常后再试。")
            if self.pose is None:
                return "未收到头部关节状态，请检查头部电机与整机控制。"
            if not self.in_limits(self.pose):
                return "头部当前位置超出允许范围，请在机器人控制台检查头部姿态与标定后再试。"
            publishers = [info for info in self.get_publishers_info_by_topic(
                self.cfg["head_command_topic"])
                if not (info.node_name == "openarmx_head_joint_slider_panel"
                        and info.node_namespace == "/")]
            if len(publishers) != 1:
                return "头部控制权未确认，请在机器人控制台停止其他头部控制、释放控制权后再试。"
            for info in publishers:
                if (info.node_name != self.get_name()
                        or info.node_namespace != self.get_namespace()):
                    return "头部正由其他程序控制，请在机器人控制台停止相应控制、释放控制权后再试。"
            return ""
        if kind in ("arm", "gripper", "motion"):
            if self.vr_locked():
                return "VR 遥操作正在控制本体，请先停止 VR 再试。"
            for side in sides:
                if not self.controller_active(self.cfg[f"{side}_arm_controller"]):
                    return (f"{'左' if side == 'left' else '右'}臂控制器未就绪。"
                            "请在机器人控制台启动整机控制并确认手臂控制器正常。")
                if self.arm_values(side) is None:
                    return (f"未收到{'左' if side == 'left' else '右'}臂关节状态，"
                            "请检查手臂电机与整机控制。")
            return ""
        if kind == "base":
            if not self.controller_active(self.cfg["base_controller"]):
                return "底盘控制器未就绪。请在机器人控制台启动整机控制并确认底盘正常。"
            if self.vr_locked():
                return "VR 遥操作正在占用底盘，请先停止 VR 再试。"
        return ""

    def status(self) -> dict:
        with self.lock:
            stale = ("未收到最新的关节状态。请打开机器人控制台，点击检查全部状态，"
                     "确认电机连接正常并启动整机控制后再试。")
            if not self.joints or time.monotonic() - self.pose_time > 0.5:
                capabilities = {key: False for key in
                                ("head", "arm", "gripper", "base", "motions")}
                detail = stale
            else:
                capabilities = {
                    "head": not self.problem("head"),
                    "arm": (not self.problem("arm", ("left",))
                            or not self.problem("arm", ("right",))),
                    "gripper": (not self.problem("gripper", ("left",))
                                or not self.problem("gripper", ("right",))),
                    "base": not self.problem("base"),
                    "motions": (not self.problem("motion", ("left",))
                                or not self.problem("motion", ("right",))),
                }
                detail = ""
                if not any(capabilities.values()):
                    for kind in ("head", "arm", "base"):
                        detail = self.problem(kind)
                        if detail:
                            break
            ready = any(capabilities.values())
            return {
                "status": "ready" if ready else "unavailable",
                "ready": ready,
                "detail": "" if ready else detail,
                "active_request": self.active.request_id if self.active else None,
                "capabilities": capabilities,
                "vr_locked": self.vr_locked(),
                "motions": motion_lib.list_motions(self.cfg["motions_dir"]),
            }

    # ── submit ──────────────────────────────────────────────
    def submit(self, request_id: str, action: str | None = None,
               gesture: str | None = None, motion: str | None = None,
               speed: float = 1.0) -> Motion:
        with self.lock:
            if gesture is not None:
                if action is not None or motion is not None or gesture not in ("nod", "shake", "home"):
                    raise ValueError("Unsupported head gesture")
                action = "head_" + gesture
            if action is not None and action not in ALL_ACTIONS:
                raise ValueError("Unsupported action")
            if action is None and not motion:
                raise ValueError("Missing action")
            if action is not None and motion is not None:
                raise ValueError("Action and motion are mutually exclusive")
            kind = ("head" if action in HEAD_ACTIONS else
                    "arm" if action in ARM_ACTIONS else
                    "gripper" if action in GRIPPER_ACTIONS else
                    "base" if action in BASE_ACTIONS else "motion")
            sides = _sides_for(action) if action is not None else ("left", "right")

            if request_id in self.history:
                item = self.history[request_id]
                if item.action != (action or "") or item.motion_key != (motion or ""):
                    raise ValueError("同一请求标识不能对应不同动作")
                return item

            problem = self.problem(kind, sides)
            if kind == "motion":
                # The motion file names the arm; check only that arm.
                item = Motion(request_id, action or "", kind, sides=sides)
                problem = self.build_motion(item, motion, speed)
                if not problem:
                    problem = self.problem("motion", item.sides)
            else:
                item = Motion(request_id, action or "", kind, sides=sides)
            if not problem and self.active is not None:
                problem = "已有动作正在执行"
            if not problem:
                if kind == "head":
                    problem = self.build_head(item)
                elif kind in ("arm", "gripper"):
                    problem = self.build_arm(item, action)
                elif kind == "base":
                    problem = self.build_base(item, action)
            self.history[request_id] = item
            while len(self.history) > 32:
                oldest = next((key for key, value in self.history.items()
                               if value is not self.active), None)
                if oldest is None:
                    break
                del self.history[oldest]
            if problem:
                self.get_logger().warning(
                    f"action rejected: {item.action or item.motion_key} {problem}")
                self.finish(item, "rejected", problem)
            else:
                self.get_logger().info(
                    f"action accepted: {item.action or f'motion:{item.motion_key}'} "
                    f"request={item.request_id}")
                self.active = item
            return item

    def build_head(self, item: Motion) -> str:
        yaw, pitch = self.pose
        points = {
            "home": [(0.0, 0.0)],
            "nod": [(yaw, pitch - self.cfg["nod_amplitude"]), (yaw, pitch)] * 2,
            "shake": [(yaw + self.cfg["shake_amplitude"], pitch),
                      (yaw - self.cfg["shake_amplitude"], pitch),
                      (yaw + 0.6 * self.cfg["shake_amplitude"], pitch),
                      (yaw, pitch)],
        }[item.action[5:]]
        previous = self.pose
        for target in points:
            if not self.in_limits(target):
                return "动作将超出头部软件范围，请先回正头部"
            duration = max(0.40, 1.875 * max(abs(a - b) for a, b in zip(target, previous))
                           / self.cfg["max_speed"])
            item.segments.append((previous, target, duration))
            previous = target
        if sum(segment[2] for segment in item.segments) > 12:
            return "动作时长超出允许范围"
        item.started = time.monotonic()
        return ""

    def build_arm(self, item: Motion, action: str) -> str:
        index = int(self.cfg["arm_lift_joint"])
        sign = float(self.cfg["arm_lift_sign"])
        for side in item.sides:
            current = self.arm_values(side)
            if current is None:
                return f"缺少{'左' if side == 'left' else '右'}臂关节状态"
            target = list(current)
            if action.startswith("arm_up"):
                target[index] = current[index] + self.cfg["arm_lift_step"] * sign
            elif action.startswith("arm_down"):
                target[index] = current[index] - self.cfg["arm_lift_step"] * sign
            elif action.startswith("arm_home"):
                target[:7] = [0.0] * 7
            elif action.startswith("gripper_open"):
                target[7] = self.cfg["finger_max"]
            elif action.startswith("gripper_close"):
                target[7] = self.cfg["finger_min"]
            else:
                return "不支持的手臂动作"
            for joint in range(7):
                target[joint] = max(self.cfg["arm_joint_min"][joint],
                                    min(self.cfg["arm_joint_max"][joint], target[joint]))
            target[7] = max(self.cfg["finger_min"], min(self.cfg["finger_max"], target[7]))
            item.arm_targets[side] = target
        item.deadline = time.monotonic() + self.cfg["arm_timeout"]
        item.started = time.monotonic()
        return ""

    def build_base(self, item: Motion, action: str) -> str:
        max_vx = float(self.cfg["max_vx"])
        max_vy = float(self.cfg["max_vy"])
        max_wz = float(self.cfg["max_wz"])
        max_duration = float(self.cfg["max_move_secs"])
        motion = {
            "move_forward": (max_vx, 0.0, 0.0, 1.2),
            "move_backward": (-max_vx, 0.0, 0.0, 1.2),
            "move_forward_far": (max_vx, 0.0, 0.0, max_duration),
            "move_backward_far": (-max_vx, 0.0, 0.0, max_duration),
            "move_left": (0.0, max_vy, 0.0, 1.2),
            "move_right": (0.0, -max_vy, 0.0, 1.2),
            "turn_left": (0.0, 0.0, max_wz, 1.0),
            "turn_right": (0.0, 0.0, -max_wz, 1.0),
            "move_stop": (0.0, 0.0, 0.0, 0.0),
        }[action]
        vx, vy, wz, duration = motion
        duration = max(0.0, min(max_duration, duration))
        item.base_velocity = (vx, vy, wz)
        item.started = time.monotonic()
        item.base_deadline = item.started + duration
        return ""

    def build_motion(self, item: Motion, key: str, speed: float) -> str:
        data = motion_lib.load_motion(self.cfg["motions_dir"], key)
        if not data:
            return f"动作库里找不到 {key}"
        error = motion_lib.validate_motion(data)
        if error:
            return error
        frames = motion_lib.trim_static([
            {"t": float(frame["t"]),
             "joints": [float(value) for value in frame["joints"]],
             "gripper": float(frame.get("gripper", 0.0))}
            for frame in data["keyframes"]
        ])
        if not frames or frames[-1]["t"] <= 0:
            return "动作时长为零"
        clamped = False
        for frame in frames:
            for joint, value in enumerate(frame["joints"]):
                low = self.cfg["arm_joint_min"][joint]
                high = self.cfg["arm_joint_max"][joint]
                if value < low - 0.10 or value > high + 0.10:
                    return "动作超出关节限位"
                bounded = max(low, min(high, value))
                if bounded != value:
                    frame["joints"][joint] = bounded
                    clamped = True
            if not (self.cfg["finger_min"] <= frame["gripper"] <= self.cfg["finger_max"]):
                return "动作夹爪值超出范围"
        if clamped:
            self.get_logger().warning(
                f"motion {key} 有少量超出限位的点，已按 URDF 限位裁剪")
        item.motion_key = key
        item.motion_arm = data.get("arm", "left")
        item.sides = (item.motion_arm,)
        item.motion_frames = frames
        item.motion_duration = float(frames[-1]["t"])
        item.motion_speed = max(float(self.cfg["motion_speed_min"]),
                                min(float(self.cfg["motion_speed_max"]), float(speed)))
        item.motion_started = time.monotonic()
        item.started = item.motion_started
        return ""

    def cancel(self, request_id):
        with self.lock:
            item = self.history.get(request_id) if request_id else self.active
            if item is not None and not item.done.is_set():
                item.cancel = True
                self.get_logger().info(
                    f"action cancel requested: {item.action or item.motion_key} "
                    f"request={item.request_id}")
            return item

    def pause(self, request_id):
        """Hold a taught-motion replay at its current measured position."""
        with self.lock:
            item = self.history.get(request_id) if request_id else self.active
            if item is None or item.done.is_set() or item.kind != "motion":
                return None
            if not item.paused:
                item.paused = True
                item.pause_started = time.monotonic()
                self.publish_current_arms((item.motion_arm,))
                self.get_logger().info(
                    f"action paused: {item.motion_key} request={item.request_id}")
            return item

    def resume(self, request_id):
        """Resume a paused taught-motion replay from its paused point."""
        with self.lock:
            item = self.history.get(request_id) if request_id else self.active
            if item is None or item.done.is_set() or item.kind != "motion":
                return None
            if item.paused:
                item.paused_total += time.monotonic() - item.pause_started
                item.paused = False
                item.pause_started = 0.0
                self.get_logger().info(
                    f"action resumed: {item.motion_key} request={item.request_id}")
            return item

    def finish(self, item: Motion, status: str, detail: str):
        result = {"status": status, "request_id": item.request_id,
                  "action": item.action, "detail": detail}
        if item.action.startswith("head_"):
            result["gesture"] = item.action[5:]
        if item.kind == "motion":
            result["motion"] = item.motion_key
        item.result = result
        if self.active is item:
            self.active = None
        self.get_logger().info(
            f"action finished: {item.action or f'motion:{item.motion_key}'} "
            f"{status} request={item.request_id} {detail}")
        item.done.set()

    # ── publishing / ticking ────────────────────────────────
    def publish_head(self, target):
        message = Float64MultiArray()
        message.data = list(target)
        self.head_publisher.publish(message)

    def publish_arm(self, side: str, values):
        clamped = []
        for joint in range(7):
            clamped.append(max(self.cfg["arm_joint_min"][joint],
                               min(self.cfg["arm_joint_max"][joint], float(values[joint]))))
        clamped.append(max(self.cfg["finger_min"],
                           min(self.cfg["finger_max"], float(values[7]))))
        message = Float64MultiArray()
        message.data = clamped
        self.arm_publishers[side].publish(message)

    def publish_current_arms(self, sides):
        for side in sides:
            current = self.arm_values(side)
            if current is not None:
                self.publish_arm(side, current)

    def publish_base(self, vx: float, vy: float, wz: float):
        message = Twist()
        message.linear.x = float(vx)
        message.linear.y = float(vy)
        message.angular.z = float(wz)
        self._last_base_pub = time.monotonic()
        self.base_publisher.publish(message)

    def tick(self):
        with self.lock:
            item = self.active
            if item is None:
                return
            now = time.monotonic()
            if item.kind == "head":
                self.tick_head(item, now)
            elif item.kind in ("arm", "gripper"):
                self.tick_arm(item, now)
            elif item.kind == "base":
                self.tick_base(item, now)
            else:
                self.tick_motion(item, now)

    def tick_head(self, item: Motion, now: float):
        problem = self.problem("head")
        if problem:
            self.finish(item, "failed", problem + "；已停止下发，未确认本体停稳")
            return
        if item.cancel and item.hold is None:
            item.hold = self.pose
            item.started = now
            item.stable_since = 0.0
        target = item.hold
        if target is None:
            if item.next_waypoint < len(item.segments):
                waypoint = item.segments[item.next_waypoint][1]
                if max(abs(a - b) for a, b in zip(waypoint, self.pose)) <= self.cfg["tolerance"]:
                    item.next_waypoint += 1
            elapsed = now - item.started
            for start, end, duration in item.segments:
                if elapsed <= duration:
                    u = max(0.0, elapsed / duration)
                    blend = 10 * u**3 - 15 * u**4 + 6 * u**5
                    target = tuple(a + (b - a) * blend for a, b in zip(start, end))
                    break
                elapsed -= duration
            else:
                target = item.segments[-1][1]
            if max(abs(a - b) for a, b in zip(target, self.pose)) > 0.25:
                item.error_since = item.error_since or now
                if now - item.error_since > 0.4:
                    self.publish_head(self.pose)
                    self.finish(item, "failed", "关节未跟随动作，已请求保持；未确认动作完成")
                    return
            else:
                item.error_since = 0.0
        self.publish_head(target)
        duration = 0 if item.hold is not None else sum(segment[2] for segment in item.segments)
        if now - item.started < duration:
            return
        at_target = (max(abs(a - b) for a, b in zip(target, self.pose)) <= self.cfg["tolerance"]
                     and self.speed <= 0.05
                     and (item.hold is not None or item.next_waypoint == len(item.segments)))
        item.stable_since = (item.stable_since or now) if at_target else 0.0
        if item.stable_since and now - item.stable_since >= 0.25:
            self.finish(item, "cancelled" if item.cancel else "completed",
                        "头部动作已取消并保持" if item.cancel else "头部动作已完成")
        elif now - item.started > duration + 2:
            self.publish_head(self.pose)
            self.finish(item, "failed", "未确认头部到位，已请求保持；不能声称动作完成")

    def tick_arm(self, item: Motion, now: float):
        problem = self.problem(item.kind, item.sides)
        if problem:
            self.publish_current_arms(item.sides)
            self.finish(item, "failed", problem + "；已停止下发，未确认本体停稳")
            return
        if item.cancel:
            self.publish_current_arms(item.sides)
            item.stable_since = item.stable_since or now
            if now - item.stable_since >= 0.25:
                self.finish(item, "cancelled", "动作已取消并请求保持当前位置；未确认停稳")
            return
        if now > item.deadline:
            self.publish_current_arms(item.sides)
            self.finish(item, "failed", "未确认手臂到位，已请求保持；不能声称动作完成")
            return
        done = True
        for side, target in item.arm_targets.items():
            current = self.arm_values(side)
            if current is None:
                self.finish(item, "failed", "失去关节状态，已停止下发")
                return
            command = []
            for index in range(8):
                step = (self.cfg["gripper_step"] if index == 7 else self.cfg["arm_step"])
                tolerance = (self.cfg["gripper_tolerance"] if index == 7
                             else self.cfg["arm_tolerance"])
                delta = target[index] - current[index]
                if abs(delta) > step:
                    command.append(current[index] + math.copysign(step, delta))
                else:
                    command.append(target[index])
                if abs(delta) > tolerance:
                    done = False
            self.publish_arm(side, command)
        if done:
            item.stable_since = item.stable_since or now
            if now - item.stable_since >= 0.25:
                self.finish(item, "completed", "手臂动作已完成")
        else:
            item.stable_since = 0.0

    def tick_base(self, item: Motion, now: float):
        problem = self.problem("base")
        if problem and not item.cancel:
            self.publish_base(0.0, 0.0, 0.0)
            self.finish(item, "failed", problem + "；已发送零速度")
            return
        if item.cancel or now >= item.base_deadline:
            self.publish_base(0.0, 0.0, 0.0)
            item.stable_since = item.stable_since or now
            if now - item.stable_since >= 0.15:
                self.finish(item, "cancelled" if item.cancel else "completed",
                            "底盘动作已取消（已发送零速度）" if item.cancel
                            else "底盘动作已完成（已发送零速度）")
            return
        self.publish_base(*item.base_velocity)

    def tick_motion(self, item: Motion, now: float):
        problem = self.problem("motion", (item.motion_arm,))
        if problem:
            self.publish_current_arms((item.motion_arm,))
            self.finish(item, "failed", problem + "；已停止下发，未确认本体停稳")
            return
        if item.cancel:
            self.publish_current_arms((item.motion_arm,))
            item.stable_since = item.stable_since or now
            if now - item.stable_since >= 0.25:
                self.finish(item, "cancelled", "回放已取消并请求保持当前位置；未确认停稳")
            return
        if item.paused:
            # Hold the measured pose; do not advance the interpolation.
            self.publish_current_arms((item.motion_arm,))
            return
        active_time = now - item.motion_started - item.paused_total
        if active_time > item.motion_duration / item.motion_speed + 3:
            self.publish_current_arms((item.motion_arm,))
            self.finish(item, "failed", "未确认回放到位，已请求保持；不能声称动作完成")
            return
        elapsed = active_time * item.motion_speed
        if elapsed < item.motion_duration:
            joints, gripper = motion_lib.interp(item.motion_frames, elapsed)
            self.publish_arm(item.motion_arm, joints + [gripper])
            return
        last = item.motion_frames[-1]
        target = list(last["joints"]) + [float(last["gripper"])]
        self.publish_arm(item.motion_arm, target)
        current = self.arm_values(item.motion_arm)
        if current is None:
            self.finish(item, "failed", "失去关节状态，已停止下发")
            return
        at_target = all(
            abs(target[index] - current[index]) <=
            (self.cfg["gripper_tolerance"] if index == 7 else self.cfg["arm_tolerance"])
            for index in range(8)
        )
        if at_target:
            item.stable_since = item.stable_since or now
            if now - item.stable_since >= 0.25:
                self.finish(item, "completed", "示教动作回放已完成")
        else:
            item.stable_since = 0.0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload, code=200):
        data = json.dumps(payload, ensure_ascii=False).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            # The client may close after a timeout or interruption; that is not
            # an action failure and must not produce a handler traceback.
            pass

    def do_GET(self):
        if self.path != "/status":
            self.reply({"status": "rejected", "detail": "Unknown endpoint"}, 404)
            return
        self.reply(self.server.node.status())

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2048:
                raise ValueError("Invalid request size")
            self.connection.settimeout(3)
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Expected JSON object")
            request_id = payload.get("request_id")
            if request_id is not None and (not isinstance(request_id, str)
                                           or not 1 <= len(request_id) <= 128):
                raise ValueError("Invalid request ID")
            if self.path == "/actions":
                if request_id is None:
                    raise ValueError("Missing request ID")
                if "gesture" in payload:
                    if set(payload) != {"request_id", "gesture"}:
                        raise ValueError("Unsupported head gesture request")
                    item = self.server.node.submit(request_id, gesture=payload["gesture"])
                elif "action" in payload:
                    if set(payload) != {"request_id", "action"}:
                        raise ValueError("Unsupported action request")
                    action = payload["action"]
                    if action not in ALL_ACTIONS:
                        raise ValueError("Unsupported action")
                    item = self.server.node.submit(request_id, action=action)
                else:
                    raise ValueError("Missing action")
                wait = (16 if item.kind == "head" else
                        10 if item.kind in ("arm", "gripper") else 5)
            elif self.path == "/motions":
                if (set(payload) - {"request_id", "motion", "speed", "wait"}
                        or request_id is None or not isinstance(payload.get("motion"), str)
                        or not payload["motion"].strip()):
                    raise ValueError("Invalid motion request")
                wait_for_completion = payload.get("wait", True)
                if not isinstance(wait_for_completion, bool):
                    raise ValueError("Invalid wait flag")
                try:
                    speed = float(payload.get("speed", 1.0))
                except (TypeError, ValueError):
                    raise ValueError("Invalid motion speed") from None
                item = self.server.node.submit(
                    request_id, motion=payload["motion"].strip(), speed=speed)
                if not wait_for_completion:
                    if item.done.is_set():
                        self.reply(item.result)
                        return
                    self.reply({"status": "accepted", "request_id": item.request_id,
                                "motion": item.motion_key,
                                "detail": "示教动作已受理"})
                    return
                wait = min(100.0, item.motion_duration / max(item.motion_speed, 0.01) + 10)
            elif self.path == "/cancel":
                if set(payload) != {"request_id"}:
                    raise ValueError("Invalid cancel request")
                item = self.server.node.cancel(request_id)
                wait = 3
                if item is None:
                    self.reply({"status": "not_running",
                                "detail": "没有对应的动作；不代表整机停止"})
                    return
            elif self.path in ("/pause", "/resume"):
                if set(payload) != {"request_id"}:
                    raise ValueError("Invalid pause/resume request")
                item = (self.server.node.pause(request_id)
                        if self.path == "/pause"
                        else self.server.node.resume(request_id))
                if item is None:
                    self.reply({"status": "not_running",
                                "detail": "没有可暂停/继续的长动作"})
                    return
                paused = self.path == "/pause"
                self.reply({
                    "status": "paused" if paused else "resumed",
                    "request_id": item.request_id,
                    "motion": item.motion_key,
                    "detail": "回放已暂停并保持当前位置" if paused else "回放已继续",
                })
                return
            else:
                self.reply({"status": "rejected", "detail": "Unknown endpoint"}, 404)
                return
            if item.done.wait(wait):
                self.reply(item.result)
            else:
                self.server.node.cancel(item.request_id)
                self.reply({"status": "unknown", "request_id": item.request_id,
                            "action": item.action,
                            "detail": "结果未确认，已请求取消"})
        except (ValueError, TypeError, OSError) as exc:
            self.reply({"status": "rejected", "detail": str(exc)}, 400)


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def main(args=None):
    rclpy.init(args=args)
    node = None
    server = None
    path = None
    try:
        node = ActionBridge()
        path = Path(node.cfg["socket_path"])
        if not node.cfg["socket_path"] or not path.is_absolute():
            raise ValueError("socket_path must be configured as an absolute path")
        parent = path.parent.stat()
        if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
            raise ValueError("socket_path parent must be a private directory owned by this user")
        if path.exists():
            raise ValueError("socket_path already exists; check the old bridge before restarting")
        server = Server(str(path), Handler)
        server.node = node
        os.chmod(path, 0o600)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        node.get_logger().info("Action bridge started; no movement until a request is received")
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            with node.lock:
                if node.active is not None:
                    item = node.active
                    if item.kind == "base":
                        node.publish_base(0.0, 0.0, 0.0)
                    elif item.kind == "head" and rclpy.ok() and not node.problem("head"):
                        node.publish_head(node.pose)
                    elif not node.problem(item.kind, item.sides):
                        node.publish_current_arms(item.sides)
                    node.finish(item, "failed", "动作服务退出，未确认本体停稳")
        if server is not None:
            server.shutdown()
            server.server_close()
            path.unlink(missing_ok=True)
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


# Backwards-compatible alias for the original head-only entry point.
HeadBridge = ActionBridge


if __name__ == "__main__":
    main()
