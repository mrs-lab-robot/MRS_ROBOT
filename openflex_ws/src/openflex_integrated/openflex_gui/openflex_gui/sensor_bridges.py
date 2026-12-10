#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
ROS sensor bridges for camera preview, rate monitoring, and topic discovery.
Extracted from main_window.py to reduce coupling.
"""

import subprocess
import math
import threading
import time
from collections import deque

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .tactile_widgets import TactileDotRenderer

# 共用 utils 中带单测的唯一实现，勿在本模块重建私有副本：
# 旧副本调用了并不存在的 rclpy.InitOptions，导致传感器频率检测等桥在启动时立刻报错。
from .utils import initialize_rclpy_context as _initialize_rclpy_context


def _parse_ros_domain_id(value) -> int:
    """Parse and clamp ROS_DOMAIN_ID to [0, 232]."""
    try:
        domain_id = int(value)
    except (TypeError, ValueError):
        domain_id = 0
    return max(0, min(232, domain_id))


class CameraPreviewBridge(QObject):
    """Keep only the latest frames; decode and display at bounded rates."""

    frame = Signal(str, object)
    tactile_frame = Signal(str, object)
    error = Signal(str)
    DISPLAY_INTERVAL = 0.1

    def __init__(self, domain_id: int = 0):
        super().__init__()
        self.domain_id = _parse_ros_domain_id(domain_id)
        self._thread = None
        self._stop = threading.Event()
        self.localhost_only = None
        self._active_request = None
        self._lock = threading.Lock()
        self._latest_frames = {}
        self._tactile_dot_modes = {}

    def set_domain_id(self, domain_id: int):
        self.domain_id = _parse_ros_domain_id(domain_id)

    def set_localhost_only(self, value: bool | None):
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
        topics, tactile_topics = dict(topics), dict(tactile_topics or {})
        request = (topics, tactile_topics, self.domain_id, self.localhost_only)
        if self._active_request == request and self._thread and self._thread.is_alive() and not self._stop.is_set():
            return
        self.stop()
        if not topics and not tactile_topics:
            return
        stop_event = threading.Event()
        self._stop = stop_event
        self._active_request = request
        self._thread = threading.Thread(
            target=self._run, args=(topics, tactile_topics, stop_event, self.domain_id, self.localhost_only),
            name='openflex-sensor-preview', daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._active_request = None
        with self._lock:
            self._latest_frames.clear()

    def take_frames(self):
        """Called by the GUI timer; a stalled GUI never queues old frames."""
        with self._lock:
            frames, self._latest_frames = self._latest_frames, {}
        return frames

    def _cache_image(self, kind, key, image, stop_event, dot_mode=None):
        with self._lock:
            mode_matches = (kind != 'tactile' or
                            self._tactile_dot_modes.get(key, False) == dot_mode)
            if stop_event is self._stop and not stop_event.is_set() and mode_matches:
                self._latest_frames[(kind, key)] = image

    def discard_tactile_frames(self, key):
        with self._lock:
            self._latest_frames.pop(('tactile', key), None)

    def set_tactile_display_mode(self, key: str, dot_array: bool):
        """Change only the GUI preview renderer for one tactile sensor."""
        with self._lock:
            self._tactile_dot_modes[key] = bool(dot_array)
            self._latest_frames.pop(('tactile', key), None)

    @staticmethod
    def _camera_image(msg):
        width, height = int(msg.width), int(msg.height)
        encoding, step = str(msg.encoding).lower(), int(msg.step)
        formats = {
            'rgb8': (3, QImage.Format_RGB888),
            'bgr8': (3, QImage.Format_RGB888),
            'rgba8': (4, QImage.Format_RGBA8888),
            'bgra8': (4, QImage.Format_RGBA8888),
            'mono8': (1, QImage.Format_Grayscale8),
        }
        if encoding not in formats:
            return None
        channels, image_format = formats[encoding]
        data = bytes(msg.data)
        if width <= 0 or height <= 0 or step < width * channels or len(data) < step * height:
            return None
        image = QImage(data, width, height, step, image_format)
        if encoding in {'bgr8', 'bgra8'}:
            image = image.rgbSwapped()
        return image.copy()

    @staticmethod
    def _tactile_image(msg, dot_renderer=None):
        import numpy as np
        from matplotlib import colormaps

        rows, cols = int(msg.rows), int(msg.cols)
        values = np.asarray(msg.normalized, dtype=np.float32)
        if not msg.valid or rows <= 0 or cols <= 0 or values.size != rows * cols:
            return None
        if dot_renderer is None:
            rgb = (colormaps['viridis'](np.clip(values, 0.0, 1.0))[:, :3] * 255).astype(np.uint8)
            image = QImage(rgb.tobytes(), cols, rows, cols * 3, QImage.Format_RGB888).copy()
        else:
            image = dot_renderer.render(values.reshape(rows, cols), msg.stream_id)
        image.setText('tactile.flip_ud', str(int(msg.flip_ud)))
        image.setText('tactile.flip_lr', str(int(msg.flip_lr)))
        image.setText('tactile.stream_id', msg.stream_id)
        image.setText('tactile.display_mode', 'dot' if dot_renderer else 'heatmap')
        return image

    def _run(self, topics, tactile_topics, stop_event, domain_id, localhost_only=None):
        node = executor = context = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.node import Node
            from rclpy.qos import QoSProfile, qos_profile_sensor_data
            from rclpy.serialization import deserialize_message
            from sensor_msgs.msg import Image, CompressedImage
            TactileFrame = None
            if tactile_topics:
                from openflex_tactile_msgs.msg import TactileFrame

            context = Context()
            _initialize_rclpy_context(
                rclpy, context, domain_id, localhost_only=localhost_only
            )
            node = Node('openflex_gui_camera_preview', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            qos = QoSProfile(
                depth=1, reliability=qos_profile_sensor_data.reliability,
                durability=qos_profile_sensor_data.durability,
            )
            pending = {}
            dot_renderers = {}
            for camera, topic in topics.items():
                node.create_subscription(
                    CompressedImage if topic.endswith('/compressed') else Image, topic,
                    lambda raw, key=camera: pending.__setitem__(('camera', key), raw),
                    qos, raw=True,
                )
            for sensor_id, topic in tactile_topics.items():
                node.create_subscription(
                    TactileFrame, topic,
                    lambda raw, key=sensor_id: pending.__setitem__(('tactile', key), raw),
                    qos, raw=True,
                )
            next_decode = time.monotonic() + self.DISPLAY_INTERVAL
            last_error = {}
            while not stop_event.is_set() and context.ok():
                executor.spin_once(timeout_sec=max(0.0, min(0.1, next_decode - time.monotonic())))
                if time.monotonic() < next_decode:
                    continue
                batch, pending = pending, {}
                # Callback closures refer to this same worker-local pending variable.
                for (kind, key), raw in batch.items():
                    if stop_event.is_set():
                        break
                    try:
                        message_type = (
                            CompressedImage if topics[key].endswith('/compressed') else Image
                        ) if kind == 'camera' else TactileFrame
                        msg = deserialize_message(raw, message_type)
                        if kind == 'camera':
                            if message_type is CompressedImage:
                                image = QImage.fromData(bytes(msg.data))
                                if image.isNull():
                                    raise ValueError('无法解码压缩相机图像')
                            else:
                                image = self._decode_image_message(msg)
                            dot_mode = None
                        else:
                            with self._lock:
                                dot_mode = self._tactile_dot_modes.get(key, False)
                            if dot_mode and key not in dot_renderers:
                                dot_renderers[key] = TactileDotRenderer()
                            renderer = dot_renderers[key] if dot_mode else None
                            image = self._tactile_image(msg, renderer)
                        if image is not None:
                            self._cache_image(kind, key, image, stop_event, dot_mode)
                    except Exception as exc:
                        now = time.monotonic()
                        if now - last_error.get((kind, key), -10.0) >= 5.0:
                            if not stop_event.is_set():
                                self.error.emit(f'{key} 预览解码失败：{exc}')
                            last_error[(kind, key)] = now
                next_decode = time.monotonic() + self.DISPLAY_INTERVAL
        except Exception as exc:
            if not stop_event.is_set():
                self.error.emit(f'相机预览不可用：{exc}')
        finally:
            if executor is not None:
                executor.shutdown()
            if node is not None:
                node.destroy_node()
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
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            args=(dict(sources), self._stop, self.domain_id, self.localhost_only),
            name='openflex-sensor-rate-monitor',
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _run(self, sources, stop_event, domain_id, localhost_only=None):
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
                rclpy, context, domain_id, localhost_only=localhost_only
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
                    qos_profile_sensor_data, raw=True,
                )

            last_emit = 0.0
            while not stop_event.is_set() and context.ok():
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
                if not stop_event.is_set():
                    self.rates.emit(snapshot)
                last_emit = now
        except Exception as exc:
            if not stop_event.is_set():
                self.error.emit(f'传感器频率检测不可用：{exc}')
        finally:
            if node is not None:
                node.destroy_node()
            if executor is not None:
                executor.shutdown()
            if context is not None and context.ok():
                context.shutdown()


def _battery_percentage(msg) -> int | None:
    """Return a displayable SOC, or None for an offline/invalid reading."""
    try:
        value = float(msg.percentage)
        if not msg.present or not math.isfinite(value) or not 0.0 <= value <= 1.0:
            return None
    except (AttributeError, TypeError, ValueError):
        return None
    return round(value * 100)


def _battery_power_label(status: int | None) -> str:
    return {
        1: '充电中',
        2: '放电中',
        3: '未充电',
        4: '已充满',
    }.get(status, '状态未知')


def _battery_power_short_label(status: int | None) -> str:
    return {1: '充', 2: '放', 3: '停', 4: '满'}.get(status, '?')


class BatteryStatusBridge(QObject):
    """Subscribe to the existing battery topic without blocking the Qt thread."""

    reading = Signal(int, object)
    error = Signal(str)

    def __init__(self, domain_id: int = 0):
        super().__init__()
        self.domain_id = _parse_ros_domain_id(domain_id)
        self._thread = None
        self._stop = None
        self.generation = 0

    def set_domain_id(self, domain_id: int):
        self.domain_id = _parse_ros_domain_id(domain_id)

    def start(self):
        self.stop()
        self.generation += 1
        stop = threading.Event()
        self._stop = stop
        generation = self.generation
        self._thread = threading.Thread(
            target=self._run, args=(self.domain_id, generation, stop),
            name='openflex-battery-status', daemon=True,
        )
        self._thread.start()

    def stop(self):
        self.generation += 1
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._stop = None

    def _run(self, domain_id: int, generation: int, stop: threading.Event):
        context = node = executor = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.node import Node
            from sensor_msgs.msg import BatteryState

            context = Context()
            _initialize_rclpy_context(rclpy, context, domain_id)
            node = Node('openflex_gui_battery_status', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            node.create_subscription(
                BatteryState, '/battery_state',
                lambda msg: self.reading.emit(
                    generation, (_battery_percentage(msg), int(msg.power_supply_status)),
                ), 10,
            )
            while not stop.is_set() and context.ok():
                executor.spin_once(timeout_sec=0.1)
        except Exception as exc:
            if not stop.is_set():
                self.error.emit(f'电量订阅不可用：{exc}')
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
