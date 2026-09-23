from __future__ import annotations

import os
import time

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from openflex_tactile_msgs.msg import TactileFrame
from openflex_tactile_msgs.srv import CalibrateTactile
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data

from .config import load_driver_config
from .reader import STATUS_OK, TactileReader


class TactileDriverNode(Node):
    def __init__(self):
        super().__init__("openflex_tactile_driver")
        self.declare_parameter("config", "")
        config_path = str(self.get_parameter("config").value).strip()
        if not config_path:
            raise ValueError("the 'config' parameter is required")
        if not os.path.isfile(config_path):
            raise FileNotFoundError(config_path)
        self.config = load_driver_config(config_path)
        self.readers = {cfg.sensor_id: TactileReader(cfg) for cfg in self.config.sensors}
        self._frame_publishers = {
            cfg.sensor_id: self.create_publisher(TactileFrame, cfg.topic, qos_profile_sensor_data)
            for cfg in self.config.sensors
        }
        self.diagnostic_pub = self.create_publisher(DiagnosticArray, "/diagnostics", 10)
        self.calibration_service = self.create_service(
            CalibrateTactile,
            "/tactile/calibrate",
            self._calibrate_callback,
        )
        self.publish_timer = self.create_timer(1.0 / self.config.publish_rate_hz, self._publish)
        self.diagnostics_timer = self.create_timer(
            1.0 / self.config.diagnostics_rate_hz, self._publish_diagnostics
        )
        for reader in self.readers.values():
            reader.start()
        self.get_logger().info(
            f"柔电触觉驱动已启动，启用 {len(self.readers)} 路传感器，配置：{config_path}"
        )

    def destroy_node(self):
        for reader in self.readers.values():
            reader.stop()
        return super().destroy_node()

    def _publish(self) -> None:
        for sensor_id, reader in self.readers.items():
            snapshot = reader.snapshot()
            cfg = reader.config
            msg = TactileFrame()
            if snapshot.source_time_ns:
                msg.header.stamp.sec = snapshot.source_time_ns // 1_000_000_000
                msg.header.stamp.nanosec = snapshot.source_time_ns % 1_000_000_000
            else:
                msg.header.stamp = self.get_clock().now().to_msg()
            msg.header.frame_id = cfg.frame_id
            msg.sensor_id = sensor_id
            msg.stream_id = snapshot.stream_id
            msg.sequence = snapshot.sequence
            msg.rows = cfg.rows
            msg.cols = cfg.cols
            msg.raw = snapshot.raw.reshape(-1).tolist()
            msg.normalized = snapshot.normalized.reshape(-1).tolist()
            msg.valid = snapshot.valid
            msg.status = snapshot.status
            msg.status_message = snapshot.status_message
            msg.frame_rate_hz = snapshot.frame_rate_hz
            self._frame_publishers[sensor_id].publish(msg)

    def _calibrate_callback(self, request, response):
        requested = list(request.sensor_ids) or list(self.readers)
        unknown = [sensor_id for sensor_id in requested if sensor_id not in self.readers]
        if unknown:
            response.accepted = False
            response.message = f"unknown sensor ids: {unknown}"
            return response
        for sensor_id in requested:
            self.readers[sensor_id].request_calibration(int(request.samples))
        response.accepted = True
        response.message = f"calibration scheduled for {requested}"
        return response

    def _publish_diagnostics(self) -> None:
        array = DiagnosticArray()
        array.header.stamp = self.get_clock().now().to_msg()
        now_ns = time.time_ns()
        for sensor_id, reader in self.readers.items():
            sample = reader.snapshot()
            age_ms = (now_ns - sample.source_time_ns) / 1_000_000 if sample.source_time_ns else -1.0
            status = DiagnosticStatus()
            status.name = f"柔电触觉/{sensor_id}"
            status.hardware_id = reader.config.port
            status.level = DiagnosticStatus.OK if sample.valid and sample.status == STATUS_OK else DiagnosticStatus.ERROR
            status.message = sample.status_message
            status.values = [
                KeyValue(key="valid", value=str(sample.valid).lower()),
                KeyValue(key="sequence", value=str(sample.sequence)),
                KeyValue(key="frame_rate_hz", value=f"{sample.frame_rate_hz:.1f}"),
                KeyValue(key="age_ms", value=f"{age_ms:.1f}"),
                KeyValue(key="stream_id", value=sample.stream_id),
            ]
            array.status.append(status)
        self.diagnostic_pub.publish(array)


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = TactileDriverNode()
        rclpy.spin(node)
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
