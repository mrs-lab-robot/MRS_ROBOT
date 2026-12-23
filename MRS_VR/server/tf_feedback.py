"""Read the same TF tree as RViz; never publish TF, joint states or commands."""
import argparse
from collections import deque
import json
import math
import time

import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import JointState
from tf2_ros import Buffer, TransformListener, TransformException

from .tf_pose import ARM_PARTS, HEAD_BASE, HEAD_LINK, SIDES, TF_MAX_AGE


def matrix(transform):
    q, p = transform.rotation, transform.translation
    n = math.sqrt(q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w)
    if not math.isfinite(n) or n < 1e-12:
        raise ValueError("Invalid TF quaternion")
    x, y, z, w = q.x/n, q.y/n, q.z/n, q.w/n
    return [
        1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w), p.x,
        2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w), p.y,
        2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y), p.z,
        0, 0, 0, 1,
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", required=True)
    args = parser.parse_args()
    rclpy.init(args=[])
    node = Node("mrs_vr_display_tf")
    buffer = Buffer()
    listener = TransformListener(buffer, node, spin_thread=False)
    pending = deque(maxlen=32)
    last_stamp = -1
    last_error = 0.

    def on_joint_state(msg):
        if len(msg.name) != len(msg.position):
            return
        try:
            yaw = float(msg.position[msg.name.index("openarmx_head_yaw_joint")])
            stamp = Time.from_msg(msg.header.stamp)
            if stamp.nanoseconds > 0 and math.isfinite(yaw):
                pending.append((stamp, yaw))
        except ValueError:
            pass

    def lookup(parent, child, stamp):
        return matrix(buffer.lookup_transform(parent, child, stamp).transform)

    def publish():
        nonlocal last_stamp, last_error
        # No blocking waits in the executor. TF is often published a few ms
        # after JointState; prefer the newest complete common-time sample.
        error = "Waiting for stamped joint feedback / head yaw / TF"
        now = node.get_clock().now().nanoseconds
        for stamp, yaw in list(reversed(pending))[:8]:
            age = (now-stamp.nanoseconds)/1e9
            if stamp.nanoseconds <= last_stamp or not 0 <= age <= TF_MAX_AGE:
                continue
            try:
                sample = {"stamp_us": stamp.nanoseconds//1000, "yaw": yaw,
                          "head": lookup(HEAD_BASE, HEAD_LINK, stamp), "bases": {}, "arms": {}}
                for side in SIDES:
                    prefix = f"openarmx_{side}_"
                    base = prefix+"link0"
                    sample["bases"][side] = lookup(HEAD_BASE, base, stamp)
                    sample["arms"][side] = {part: lookup(base, prefix+part, stamp) for part in ARM_PARTS}
                sample["source_age_s"] = (node.get_clock().now().nanoseconds-stamp.nanoseconds)/1e9
                if not 0 <= sample["source_age_s"] <= TF_MAX_AGE:
                    continue
                print(json.dumps(sample, separators=(",", ":"), allow_nan=False), flush=True)
                last_stamp = stamp.nanoseconds
                return
            except (TransformException, ValueError) as exc:
                error = str(exc)
        if time.monotonic()-last_error >= 1:
            print(json.dumps({"error": error}), flush=True)
            last_error = time.monotonic()

    subscription = node.create_subscription(JointState, args.topic, on_joint_state, qos_profile_sensor_data)
    timer = node.create_timer(1/30, publish)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_timer(timer)
        node.destroy_subscription(subscription)
        listener.unregister()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
