"""Publish a bounded Pico-like input stream for Isaac Sim teleoperation tests."""

from __future__ import annotations

import math
import time
from typing import Callable


def sample_virtual_vr_inputs(elapsed_s: float) -> dict[str, object]:
    """Return one deterministic, low-amplitude whole-body VR input sample."""
    elapsed = max(0.0, float(elapsed_s))
    cycle = elapsed % 12.0
    return {
        "left_position": (
            -0.32 + 0.018 * math.sin(0.7 * elapsed),
            0.018 * math.sin(0.5 * elapsed),
            0.025 * math.sin(0.9 * elapsed),
        ),
        "right_position": (
            0.32 + 0.018 * math.sin(0.7 * elapsed + 0.6),
            0.018 * math.sin(0.5 * elapsed + 0.4),
            0.025 * math.sin(0.9 * elapsed + 0.5),
        ),
        "left_orientation": (0.0, 0.025 * math.sin(0.4 * elapsed), 0.0),
        "right_orientation": (0.0, -0.025 * math.sin(0.4 * elapsed + 0.3), 0.0),
        "head_orientation": (
            0.025 * math.sin(0.45 * elapsed),
            0.07 * math.sin(0.35 * elapsed),
            0.0,
        ),
        "left_grip": 0.8 if elapsed >= 0.8 else 0.0,
        "right_grip": 0.8 if elapsed >= 0.8 else 0.0,
        "left_trigger": 0.2 + 0.15 * (1.0 + math.sin(0.65 * elapsed)) * 0.5,
        "right_trigger": 0.2 + 0.15 * (1.0 + math.sin(0.65 * elapsed + 0.8)) * 0.5,
        "left_joystick_x": 0.22 * math.sin(0.55 * elapsed),
        "left_joystick_y": 0.22 * math.sin(0.5 * elapsed),
        "right_joystick_x": 0.22 * math.sin(0.45 * elapsed + 0.7),
        "right_joystick_y": 0.0,
        "button_a": False,
        "button_b": 1.0 <= elapsed < 1.2,
        "button_x": 5.0 <= cycle < 5.5,
        "button_y": 2.0 <= cycle < 2.5,
        "rate": 0.2,
    }


def quaternion_from_euler(roll: float, pitch: float, yaw: float) -> tuple[float, float, float, float]:
    """Return a normalized XYZW quaternion for a roll-pitch-yaw sample."""
    cr, sr = math.cos(roll / 2.0), math.sin(roll / 2.0)
    cp, sp = math.cos(pitch / 2.0), math.sin(pitch / 2.0)
    cy, sy = math.cos(yaw / 2.0), math.sin(yaw / 2.0)
    return (
        sr * cp * cy - cr * sp * sy,
        cr * sp * cy + sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
        cr * cp * cy + sr * sp * sy,
    )


def spin_until_shutdown(
    spin: Callable[[], object],
    shutdown_exceptions: tuple[type[BaseException], ...],
) -> object | None:
    """Treat ROS executor shutdown signals as normal while preserving real errors."""
    try:
        return spin()
    except shutdown_exceptions:
        return None


def main(args=None) -> None:
    import rclpy
    from geometry_msgs.msg import PoseStamped
    from rclpy.executors import ExternalShutdownException
    from rclpy.node import Node
    from std_msgs.msg import Bool, Float32

    class SimulatedVRInput(Node):
        def __init__(self) -> None:
            super().__init__("openflex_simulated_vr_input")
            self.declare_parameter("publish_rate_hz", 30.0)
            self.started_at = time.monotonic()
            self.ready_logged = False
            self.pose_publishers = {
                name: self.create_publisher(PoseStamped, topic, 10)
                for name, topic in (
                    ("left", "/pico_left_controller/pose"),
                    ("right", "/pico_right_controller/pose"),
                    ("head", "/pico_head/pose"),
                )
            }
            float_topics = (
                "left_grip", "right_grip", "left_trigger", "right_trigger",
                "left_joystick_x", "left_joystick_y", "right_joystick_x",
                "right_joystick_y", "rate",
            )
            self.float_publishers = {
                name: self.create_publisher(
                    Float32,
                    "/pico_left_controller/rate" if name == "rate"
                    else f"/pico_{'right' if name.startswith('right_') else 'left'}_controller/{name.removeprefix('left_').removeprefix('right_')}",
                    10,
                )
                for name in float_topics
            }
            self.button_publishers = {
                name: self.create_publisher(
                    Bool,
                    "/pico_right_controller/button_a" if name == "button_a"
                    else "/pico_right_controller/button_b" if name == "button_b"
                    else f"/pico_left_controller/{name}",
                    10,
                )
                for name in ("button_a", "button_b", "button_x", "button_y")
            }
            rate = max(10.0, float(self.get_parameter("publish_rate_hz").value))
            self.timer = self.create_timer(1.0 / rate, self._publish_sample)

        def _pose_message(self, position, orientation) -> PoseStamped:
            message = PoseStamped()
            message.header.stamp = self.get_clock().now().to_msg()
            message.header.frame_id = "pico_hmd"
            message.pose.position.x, message.pose.position.y, message.pose.position.z = position
            qx, qy, qz, qw = quaternion_from_euler(*orientation)
            message.pose.orientation.x = qx
            message.pose.orientation.y = qy
            message.pose.orientation.z = qz
            message.pose.orientation.w = qw
            return message

        def _publish_sample(self) -> None:
            elapsed = time.monotonic() - self.started_at
            sample = sample_virtual_vr_inputs(elapsed)
            for hand in ("left", "right"):
                self.pose_publishers[hand].publish(self._pose_message(
                    sample[f"{hand}_position"], sample[f"{hand}_orientation"]
                ))
            self.pose_publishers["head"].publish(self._pose_message(
                (0.0, 0.0, 0.0), sample["head_orientation"]
            ))
            for name, publisher in self.float_publishers.items():
                message = Float32()
                message.data = float(sample[name])
                publisher.publish(message)
            for name, publisher in self.button_publishers.items():
                message = Bool()
                message.data = bool(sample[name])
                publisher.publish(message)
            if elapsed >= 3.0 and not self.ready_logged:
                self.ready_logged = True
                self.get_logger().info(
                    "SIMULATED_VR_INPUT_READY: Pico-like poses/buttons are driving the Isaac VR teleop stack"
                )

    rclpy.init(args=args)
    node = SimulatedVRInput()
    try:
        spin_until_shutdown(
            lambda: rclpy.spin(node),
            (KeyboardInterrupt, ExternalShutdownException),
        )
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
