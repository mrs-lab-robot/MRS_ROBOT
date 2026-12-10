from __future__ import annotations

import os
import time

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from openflex_tactile_msgs.msg import TactileFrame
from openflex_tactile_msgs.srv import CalibrateTactile, TactileControl
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data

from .config import load_driver_config
from .reader import STATUS_OK, STATUS_CALIBRATING, TactileReader
from .orientation import load_orientations, save_orientations, output_indices, reorder_pair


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
        self.readers = {
            cfg.sensor_id: TactileReader(
                cfg,
                on_calibration_warning=self.get_logger().warning,
                on_calibration_success=self.get_logger().info,
            )
            for cfg in self.config.sensors
        }
        self._saved_orientations = load_orientations()
        self._orientations = {key: self._saved_orientations.get(key, (False, False)) for key in self.readers}
        self._orientation_indices = {
            key: output_indices(reader.config.rows, reader.config.cols, *self._orientations[key])
            for key, reader in self.readers.items()
        }
        self._confirmation = None
        self._confirmation_failed = ""
        self._recording_owner = ""
        self.orientation_service = self.create_service(TactileControl, "/tactile/control", self._orientation_control)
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
        self._progress_confirmation()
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
            flags = self._orientations[sensor_id]
            raw, normalized = reorder_pair(snapshot.raw, snapshot.normalized, self._orientation_indices[sensor_id])
            msg.raw = raw.reshape(-1).tolist()
            msg.normalized = normalized.reshape(-1).tolist()
            msg.flip_ud, msg.flip_lr = flags
            msg.orientation_confirmed = self._orientation_confirmed()
            msg.orientation_confirming = self._confirmation is not None
            msg.orientation_locked = bool(self._recording_owner)
            msg.orientation_owner = self._recording_owner
            msg.valid = snapshot.valid
            msg.status = snapshot.status
            msg.status_message = self._confirmation_failed or snapshot.status_message
            msg.frame_rate_hz = snapshot.frame_rate_hz
            self._frame_publishers[sensor_id].publish(msg)

    def _orientation_confirmed(self):
        return self._confirmation is None and not self._confirmation_failed and all(
            flags == self._saved_orientations.get(key, (False, False))
            for key, flags in self._orientations.items()
        )

    def _orientation_control(self, request, response):
        operation = request.operation
        ids = list(request.sensor_ids) or list(self.readers)
        response.accepted = False
        if operation == "unlock":
            if not request.owner or request.owner != self._recording_owner:
                response.message = "录制锁所有者不匹配"
                return response
            self._recording_owner = ""
            response.accepted = True
            response.message = "触觉录制锁已释放"
            self.get_logger().info(response.message)
            return response
        if self._recording_owner:
            response.message = "录制期间方向与基线已锁定"
            return response
        if not ids or any(key not in self.readers for key in ids):
            response.message = "未知或未启用的传感器"
            return response
        if self._confirmation is not None or any(r.snapshot().status == STATUS_CALIBRATING for r in self.readers.values()):
            response.message = "正在建立基线，请等待完成"
            return response
        if operation == "set":
            if len(request.flip_ud) != len(ids) or len(request.flip_lr) != len(ids):
                response.message = "传感器与方向参数数量不匹配"
                return response
            if any(not self.readers[key].snapshot().valid for key in ids):
                response.message = "传感器尚无有效数据，不能调整预览方向"
                return response
            for key, ud, lr in zip(ids, request.flip_ud, request.flip_lr):
                self._orientations[key] = (bool(ud), bool(lr))
                cfg = self.readers[key].config
                self._orientation_indices[key] = output_indices(cfg.rows, cfg.cols, bool(ud), bool(lr))
                self.get_logger().info(f"柔电触觉 {key}：方向已临时调整，上下翻转={bool(ud)}，左右翻转={bool(lr)}")
            self._confirmation_failed = ""
            response.accepted = True
            response.message = "方向已生效" + ("，与已保存方向一致" if self._orientation_confirmed() else "，待确认")
        elif operation == "confirm":
            if self._orientation_confirmed() and all(r.snapshot().valid and not r.calibration_warning for r in self.readers.values()):
                response.accepted = True
                response.message = "方向未改变，无需重复确认"
                return response
            self._confirmation_failed = ""
            tickets = {key: r.request_calibration() for key, r in self.readers.items()}
            self._confirmation = (tickets, time.monotonic() + max(r.config.calibration_timeout_s for r in self.readers.values()) + 1.0)
            response.accepted = True
            response.message = "方向确认中：已固定本次方向，正在重新建立基线，请保持触觉面无接触"
            self.get_logger().info(response.message)
        elif operation == "lock":
            if not request.owner or not self._orientation_confirmed():
                response.message = "方向尚未确认，不能开始录制"
                return response
            now = time.time_ns()
            for key in ids:
                r = self.readers[key]
                sample = r.snapshot()
                if not sample.valid or r.calibration_warning or now - sample.source_time_ns > 500_000_000:
                    response.message = f"{key} 数据无效、标定有警告或数据过期"
                    return response
            self._recording_owner = request.owner
            response.accepted = True
            response.message = "触觉方向和基线已锁定，可开始录制"
            self.get_logger().info(response.message)
        else:
            response.message = "未知方向控制操作"
        return response

    def _progress_confirmation(self):
        if self._confirmation is None:
            return
        tickets, deadline = self._confirmation
        results = {key: self.readers[key].calibration_result(ticket) for key, ticket in tickets.items()}
        failed = [key for key, result in results.items() if result is False]
        if failed or time.monotonic() >= deadline:
            self._confirmation_failed = "方向确认失败：" + (", ".join(failed) if failed else "等待标定结果超时")
        elif not all(result is True and self.readers[key].snapshot().valid for key, result in results.items()):
            return
        else:
            saved = dict(self._saved_orientations)
            saved.update(self._orientations)
            try:
                save_orientations(saved)
            except (OSError, ValueError) as exc:
                self._confirmation_failed = f"方向确认失败：保存配置失败：{exc}"
            else:
                self._saved_orientations = saved
                self._confirmation_failed = ""
                self.get_logger().info("方向确认及基线建立完成，可开始录制")
        self._confirmation = None
        if self._confirmation_failed:
            self.get_logger().warning(self._confirmation_failed)

    def _calibrate_callback(self, request, response):
        if self._recording_owner or self._confirmation is not None:
            response.accepted = False
            response.message = "录制锁定或方向确认期间不能单独标定"
            return response
        requested = list(request.sensor_ids) or list(self.readers)
        unknown = [sensor_id for sensor_id in requested if sensor_id not in self.readers]
        if unknown:
            response.accepted = False
            response.message = f"unknown sensor ids: {unknown}"
            return response
        if int(request.samples) == 1:
            response.accepted = False
            response.message = "baseline stability check requires at least two samples (or 0 for default)"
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
            if not sample.valid or sample.status != STATUS_OK:
                status.level = DiagnosticStatus.ERROR
            elif reader.calibration_warning:
                status.level = DiagnosticStatus.WARN
            else:
                status.level = DiagnosticStatus.OK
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
