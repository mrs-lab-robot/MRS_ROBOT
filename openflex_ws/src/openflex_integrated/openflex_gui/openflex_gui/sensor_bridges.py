#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
ROS sensor bridges for camera preview, rate monitoring, and topic discovery.
Extracted from main_window.py to reduce coupling.
"""

import subprocess
import threading
import time
from collections import deque

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage


def _parse_ros_domain_id(value) -> int:
    """Parse and clamp ROS_DOMAIN_ID to [0, 232]."""
    try:
        domain_id = int(value)
    except (TypeError, ValueError):
        domain_id = 0
    return max(0, min(232, domain_id))


def _initialize_rclpy_context(rclpy, context, domain_id, *, localhost_only=None):
    """Initialize an isolated rclpy context with explicit domain and DDS isolation."""
    init_options = rclpy.InitOptions(context=context)
    init_options.domain_id = domain_id
    if localhost_only is not None:
        init_options.use_global_arguments = False
        if localhost_only:
            context.init(
                args=['--ros-args', '-p', 'use_sim_time:=false'],
                initialize_logging=False,
                domain_id=domain_id,
            )
            return
    context.init(initialize_logging=False, domain_id=domain_id)


class CameraPreviewBridge(QObject):
    """Receive selected ROS raw image topics without blocking the Qt thread."""

    frame = Signal(str, object)
    tactile_frame = Signal(str, object)
    error = Signal(str)

    def __init__(self, domain_id: int = 0):
        super().__init__()
        self.domain_id = _parse_ros_domain_id(domain_id)
        self.localhost_only = None
        self._thread = None
        self._stop = threading.Event()
        self._active_topics = None
        self._active_tactile_topics = None
        self._active_domain_id = None
        self._active_localhost_only = None

    def set_domain_id(self, domain_id: int):
        """Apply a new ROS domain to the next preview worker instance."""
        self.domain_id = _parse_ros_domain_id(domain_id)

    def set_localhost_only(self, value: bool | None):
        """Match local simulation DDS isolation without constraining hardware ROS."""
        self.localhost_only = None if value is None else bool(value)

    @staticmethod
    def _decode_image_message(msg) -> QImage:
        width, height = int(msg.width), int(msg.height)
        if width <= 0 or height <= 0:
            raise ValueError(f'图像尺寸无效：{width}×{height}')
        encoding = str(msg.encoding).lower()
        formats = {
            'rgb8': (3, QImage.Format_RGB888, False),
            'bgr8': (3, QImage.Format_RGB888, True),
            'rgba8': (4, QImage.Format_RGBA8888, False),
            'bgra8': (4, QImage.Format_RGBA8888, True),
            'mono8': (1, QImage.Format_Grayscale8, False),
        }
        if encoding not in formats:
            raise ValueError(f'不支持的图像编码：{msg.encoding}')
        channels, pixel_format, swap_channels = formats[encoding]
        minimum_step = width * channels
        step = int(getattr(msg, 'step', minimum_step)) or minimum_step
        if step < minimum_step:
            raise ValueError(
                f'图像行步长无效：encoding={msg.encoding}, step={step}, '
                f'minimum={minimum_step}'
            )
        data = bytes(msg.data)
        if len(data) < step * height:
            raise ValueError(
                f'图像数据长度不足：{len(data)} < {step * height}'
            )
        image = QImage(data, width, height, step, pixel_format)
        if swap_channels:
            image = image.rgbSwapped()
        if image.isNull():
            raise ValueError(f'无法解码图像：{width}×{height} {msg.encoding}')
        return image.copy()

    def start(self, topics: dict[str, str], tactile_topics: dict[str, str] | None = None):
        topics = dict(topics)
        tactile_topics = dict(tactile_topics or {})
        if (
            self._thread is not None
            and self._thread.is_alive()
            and not self._stop.is_set()
            and topics == self._active_topics
            and tactile_topics == self._active_tactile_topics
            and self.domain_id == self._active_domain_id
            and self.localhost_only == self._active_localhost_only
        ):
            return
        self.stop()
        if not topics and not tactile_topics:
            return
        self._stop.clear()
        self._active_topics = topics
        self._active_tactile_topics = tactile_topics
        self._active_domain_id = self.domain_id
        self._active_localhost_only = self.localhost_only
        self._thread = threading.Thread(
            target=self._run,
            args=(topics, tactile_topics, self.domain_id, self.localhost_only),
            name='openflex-sensor-preview', daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._active_topics = None
        self._active_tactile_topics = None
        self._active_domain_id = None
        self._active_localhost_only = None

    def _run(self, topics, tactile_topics, domain_id, localhost_only=None):
        node = None
        executor = None
        context = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.node import Node
            from rclpy.qos import qos_profile_sensor_data
            from sensor_msgs.msg import Image
            TactileFrame = None
            if tactile_topics:
                from openflex_tactile_msgs.msg import TactileFrame

            # Use an isolated context so the preview subscriber does not
            # inherit (or alter) another ROS context owned by the GUI.
            # Explicitly passing the domain is essential when the GUI starts
            # camera processes with a non-default ROS_DOMAIN_ID.
            context = Context()
            _initialize_rclpy_context(
                rclpy, context, domain_id, localhost_only=localhost_only
            )
            node = Node('openflex_gui_camera_preview', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)

            def callback(camera, msg):
                try:
                    self.frame.emit(camera, self._decode_image_message(msg))
                except Exception as exc:
                    self.error.emit(f'{camera} 预览解码失败：{exc}')

            for camera, topic in topics.items():
                node.create_subscription(
                    Image, topic, lambda msg, camera=camera: callback(camera, msg),
                    qos_profile_sensor_data,
                )
            def tactile_callback(sensor_id, msg):
                try:
                    rows, cols = int(msg.rows), int(msg.cols)
                    values = list(msg.raw)
                    if rows <= 0 or cols <= 0 or len(values) != rows * cols:
                        return
                    peak = max(1, max(int(value) for value in values))
                    pixels = bytearray()
                    for value in values:
                        level = min(255, int(int(value) * 255 / peak))
                        pixels.extend((level, 40, 255 - level))
                    image = QImage(bytes(pixels), cols, rows, cols * 3, QImage.Format_RGB888)
                    self.tactile_frame.emit(sensor_id, image.copy())
                except Exception as exc:
                    self.error.emit(f'{sensor_id} 触觉预览解码失败：{exc}')

            if tactile_topics:
                for sensor_id, topic in tactile_topics.items():
                    node.create_subscription(
                        TactileFrame, topic,
                        lambda msg, sensor_id=sensor_id: tactile_callback(sensor_id, msg),
                        qos_profile_sensor_data,
                    )
            while not self._stop.is_set() and context.ok():
                executor.spin_once(timeout_sec=0.1)
        except Exception as exc:
            self.error.emit(f'相机预览不可用：{exc}')
        finally:
            if node is not None:
                node.destroy_node()
            if executor is not None:
                executor.shutdown()
            if context is not None and context.ok():
                context.shutdown()


class SensorRateBridge(QObject):
    """Measure sensor topic rates with read-only ROS subscriptions."""

    rates = Signal(object)
    error = Signal(str)

    def __init__(self, domain_id: int = 0):
        super().__init__()
        self.domain_id = _parse_ros_domain_id(domain_id)
        self.localhost_only = None
        self._thread = None
        self._stop = threading.Event()

    def set_domain_id(self, domain_id: int):
        self.domain_id = _parse_ros_domain_id(domain_id)

    def set_localhost_only(self, value: bool | None):
        self.localhost_only = None if value is None else bool(value)

    def start(self, sources: dict[str, tuple[str, str]]):
        self.stop()
        if not sources:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(dict(sources), self.localhost_only),
            name='openflex-sensor-rate-monitor',
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _run(self, sources, localhost_only=None):
        context = node = executor = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.node import Node
            from rclpy.qos import qos_profile_sensor_data
            from nav_msgs.msg import Odometry
            from sensor_msgs.msg import CompressedImage, Image, JointState, PointCloud2
            from std_msgs.msg import Float64MultiArray
            from openflex_tactile_msgs.msg import TactileFrame

            message_types = {
                'image': Image,
                'compressed_image': CompressedImage,
                'joint_state': JointState,
                'pointcloud': PointCloud2,
                'odometry': Odometry,
                'array': Float64MultiArray,
                'tactile': TactileFrame,
            }
            samples = {key: deque(maxlen=240) for key in sources}
            context = Context()
            _initialize_rclpy_context(
                rclpy, context, self.domain_id, localhost_only=localhost_only
            )
            node = Node('openflex_gui_sensor_rate_monitor', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)

            def callback(key):
                samples[key].append(time.monotonic())

            for key, (topic, type_name) in sources.items():
                node.create_subscription(
                    message_types[type_name], topic,
                    lambda _msg, key=key: callback(key),
                    qos_profile_sensor_data,
                )

            last_emit = 0.0
            while not self._stop.is_set() and context.ok():
                executor.spin_once(timeout_sec=0.1)
                now = time.monotonic()
                if now - last_emit < 1.0:
                    continue
                snapshot = {}
                for key, stamps in samples.items():
                    while stamps and now - stamps[0] > 2.5:
                        stamps.popleft()
                    if len(stamps) >= 2:
                        duration = stamps[-1] - stamps[0]
                        snapshot[key] = (len(stamps) - 1) / duration if duration > 0 else 0.0
                    else:
                        snapshot[key] = 0.0
                self.rates.emit(snapshot)
                last_emit = now
        except Exception as exc:
            self.error.emit(f'传感器频率检测不可用：{exc}')
        finally:
            if node is not None:
                node.destroy_node()
            if executor is not None:
                executor.shutdown()
            if context is not None and context.ok():
                context.shutdown()


class TopicSnapshotBridge(QObject):
    """Poll the ROS graph off the Qt GUI thread and publish cached topics."""

    topics = Signal(object)
    error = Signal(str)

    def __init__(self, interval_s: float = 3.0):
        super().__init__()
        self.interval_s = max(1.0, float(interval_s))
        self._thread = None
        self._stop = threading.Event()

    def start(self, command: list[str], environment: dict[str, str]):
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(list(command), dict(environment)),
            name='openflex-topic-snapshot-monitor',
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def _run(self, command: list[str], environment: dict[str, str]):
        while not self._stop.is_set():
            try:
                result = subprocess.run(
                    command,
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                    check=False,
                )
                if result.returncode == 0:
                    topics = {
                        line.strip()
                        for line in result.stdout.splitlines()
                        if line.strip().startswith('/')
                    }
                    self.topics.emit(topics)
                elif not self._stop.is_set():
                    self.error.emit(f'ROS 话题检测失败 (code={result.returncode})')
            except subprocess.TimeoutExpired:
                if not self._stop.is_set():
                    self.error.emit('ROS 话题检测超时')
            except OSError as exc:
                if not self._stop.is_set():
                    self.error.emit(f'ROS 话题检测不可用：{exc}')
            self._stop.wait(self.interval_s)
