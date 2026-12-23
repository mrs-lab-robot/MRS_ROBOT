"""Fetch the exact running robot_state_publisher URDF, without changing ROS state."""
import argparse
from pathlib import Path
import xml.etree.ElementTree as ET

import rclpy
from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import GetParameters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", default="/robot_state_publisher")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rclpy.init(args=[])
    node = rclpy.create_node("mrs_vr_f2_read_description")
    try:
        service = "/" + args.node.strip("/") + "/get_parameters"
        client = node.create_client(GetParameters, service)
        if not client.wait_for_service(timeout_sec=8):
            raise SystemExit(f"Cannot reach {service}; start the real robot_state_publisher or pass --node")
        request = GetParameters.Request()
        request.names = ["robot_description"]
        future = client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=10)
        if not future.done() or future.result() is None:
            raise SystemExit("Timed out reading robot_description")
        value = future.result().values[0]
        if value.type != ParameterType.PARAMETER_STRING or ET.fromstring(value.string_value).tag != "robot":
            raise SystemExit("Running robot_description is not a URDF")
        args.output.write_text(value.string_value)
        print(f"Read runtime robot_description from {service}")
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
