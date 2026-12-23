import asyncio
import json
import math
from pathlib import Path
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from urllib.parse import urlsplit
from .tf_pose import F1Display


class JointFeedback:
    def __init__(self, topic=None, stale_after=1.0):
        self.topic = topic
        self.stale_after = stale_after
        self.positions = {}
        self.received = {}
        self.joint_stamp_us = {}
        self.arm_targets = {}
        self.arm_targets_received = {}
        self.base_pose = None
        self.base_pose_received = -math.inf
        self.available = False

    def update(self, joints, stamp_us=None):
        if not isinstance(joints, dict):
            return
        now = time.monotonic()
        for name, value in joints.items():
            if isinstance(name, str) and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                self.positions[name] = value
                self.received[name] = now
                # Preserve the source ROS stamp, never replace it with arrival time.
                if type(stamp_us) is int and 946684800000000 <= stamp_us <= 9007199254740991:
                    self.joint_stamp_us[name] = stamp_us
                else:
                    self.joint_stamp_us.pop(name, None)

    def snapshot(self):
        now = time.monotonic()
        fresh = {name: self.positions[name] for name, received in self.received.items()
                 if now - received <= self.stale_after}
        targets = {name: self.arm_targets[name] for name, received in self.arm_targets_received.items()
                   if now - received <= self.stale_after}
        status = ("unavailable" if not self.available else "live" if fresh
                  else "stale" if self.received else "waiting")
        return {"type": "robot_state", "data": {
            "status": status, "topic": self.topic, "joints": fresh, "arm_targets": targets,
            "joint_stamp_us": {name: self.joint_stamp_us[name] for name in fresh if name in self.joint_stamp_us},
            "base_pose": self.base_pose if now - self.base_pose_received <= self.stale_after else None,
        }}

    def update_base_pose(self, pose):
        if not isinstance(pose, dict):
            return
        position, orientation = pose.get('position'), pose.get('orientation')
        if not isinstance(position, list) or len(position) != 3 or not isinstance(orientation, list) or len(orientation) != 4:
            return
        if (not isinstance(pose.get('frame_id'), str)
                or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                       for value in position + orientation)
                or sum(value * value for value in orientation) < 1e-12):
            return
        self.base_pose = pose
        self.base_pose_received = time.monotonic()

    def update_arm_targets(self, targets):
        if not isinstance(targets, dict):
            return
        now = time.monotonic()
        for name, value in targets.items():
            if isinstance(name, str) and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                self.arm_targets[name] = value
                self.arm_targets_received[name] = now

    async def read_ros(self, executable):
        process = await asyncio.create_subprocess_exec(
            executable, "-u", str(Path(__file__).with_name("ros_feedback.py")),
            "--topic", self.topic, stdout=asyncio.subprocess.PIPE,
        )
        self.available = True
        try:
            while line := await process.stdout.readline():
                try:
                    message = json.loads(line)
                    if isinstance(message, dict) and "arm_targets" in message:
                        self.update_arm_targets(message["arm_targets"])
                    elif isinstance(message, dict) and "base_pose" in message:
                        self.update_base_pose(message["base_pose"])
                    elif isinstance(message, dict) and "joint_sample" in message:
                        self.update(message["joint_sample"], message.get("stamp_us"))
                    else:
                        self.update(message)
                except ValueError:
                    continue
            await process.wait()
        finally:
            self.available = False
            if process.returncode is None:
                process.terminate()
                await process.wait()


def create_feedback_router(feedback, tf_feedback=None, alignment_session=lambda: None):
    router = APIRouter()

    @router.get("/api/vr-arm-pose-status")
    async def tf_status():
        return tf_feedback.status() if tf_feedback else {"source": "F0"}

    @router.websocket("/robot-state")
    async def robot_state_socket(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        source = websocket.query_params.get("arm_pose")
        f1 = F1Display(source) if tf_feedback and source in ("F1", "F2") else None
        if f1:
            tf_feedback.start(source)

        async def send_feedback():
            while True:
                snapshot = feedback.snapshot()
                if f1:
                    snapshot["data"]["f1"] = f1.snapshot(tf_feedback, alignment_session())
                await websocket.send_json(snapshot)
                await asyncio.sleep(1 / 30)

        sender = asyncio.create_task(send_feedback())
        try:
            while True:
                raw = await websocket.receive_text()
                if f1:
                    try:
                        message = json.loads(raw)
                        if isinstance(message, dict) and message.get("type") == "f1_setup":
                            f1.setup(message.get("data"))
                    except (ValueError, TypeError):
                        pass
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
            if f1:
                await tf_feedback.stop()

    return router
