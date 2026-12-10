import argparse
import json
import math

import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64MultiArray
from nav_msgs.msg import Odometry


def main():
    parser = argparse.ArgumentParser(description="Read-only ROS joint feedback for MRS VR")
    parser.add_argument("--topic", required=True)
    parser.add_argument("--left-command-topic", default="/left_forward_position_controller/commands")
    parser.add_argument("--right-command-topic", default="/right_forward_position_controller/commands")
    parser.add_argument("--odom-topic", default="/odom")
    args = parser.parse_args()
    rclpy.init(args=[])
    node = Node("mrs_vr_joint_feedback")

    def on_joints(message):
        if len(message.name) != len(message.position):
            return
        joints = {name: float(value) for name, value in zip(message.name, message.position)
                  if name and math.isfinite(value)}
        if joints:
            stamp = message.header.stamp
            stamp_us = stamp.sec * 1_000_000 + stamp.nanosec // 1000
            print(json.dumps({"joint_sample": joints, "stamp_us": stamp_us}, separators=(",", ":")), flush=True)

    subscription = node.create_subscription(JointState, args.topic, on_joints, qos_profile_sensor_data)

    def on_command(side, message):
        values = list(message.data[:7])
        if len(values) != 7 or not all(math.isfinite(value) for value in values):
            return
        targets = {f"openarmx_{side}_joint{index + 1}": float(value)
                   for index, value in enumerate(values)}
        print(json.dumps({"arm_targets": targets}, separators=(",", ":")), flush=True)

    command_subscriptions = [
        node.create_subscription(Float64MultiArray, topic,
                                 lambda message, side=side: on_command(side, message), 10)
        for side, topic in [("left", args.left_command_topic), ("right", args.right_command_topic)]
    ]

    def on_odometry(message):
        pose = message.pose.pose
        values = [pose.position.x, pose.position.y, pose.position.z,
                  pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w]
        if not all(math.isfinite(value) for value in values) or sum(value * value for value in values[3:]) < 1e-12:
            return
        print(json.dumps({"base_pose": {"position": values[:3], "orientation": values[3:],
                                        "frame_id": message.header.frame_id}}, separators=(",", ":")), flush=True)

    odometry_subscription = node.create_subscription(Odometry, args.odom_topic, on_odometry, qos_profile_sensor_data)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_subscription(subscription)
        for command_subscription in command_subscriptions:
            node.destroy_subscription(command_subscription)
        node.destroy_subscription(odometry_subscription)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
