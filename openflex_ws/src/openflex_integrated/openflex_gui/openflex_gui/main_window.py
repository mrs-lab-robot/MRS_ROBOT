#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
MRS_Robot VR 全身控制上位机
管理 CAN 总线、检查电机状态、启动整机控制和 VR 遥操作。
"""

import sys
import os
import signal
import ipaddress
import subprocess
import socket
import struct
import time
import threading
import re
import shlex
import json
import yaml
import tempfile
import shutil
from dataclasses import replace
from pathlib import Path
from collections import deque

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QTextEdit, QLabel, QGroupBox, QSizePolicy, QFrame, QCheckBox,
    QToolButton, QStyle, QStackedWidget, QScrollArea, QSplitter,
    QGridLayout, QInputDialog, QLineEdit, QSpinBox, QComboBox, QFileDialog, QMessageBox,
    QDialog, QDialogButtonBox, QFormLayout, QListWidget, QListWidgetItem,
    QProgressBar, QAbstractSpinBox, QButtonGroup
)
from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QSettings, Signal, QObject, QTimer, QSignalBlocker
from PySide6.QtGui import QFont, QColor, QPalette, QTextCursor, QIcon, QImage, QPixmap

from .motor_manager_adapter import MotorManagerAdapter
from .deployment_runner import DeploymentCommandBuilder, DeploymentRunner, DEPLOYMENT_TASKS
from .deployment_config_dialog import DeploymentConfigDialog
from .training_workflow import TrainingCommandBuilder, TrainingConfig
from .isaacsim_workflow import (
    IsaacSimCommandBuilder, IsaacSimConfig, IsaacSimRunner, SIMULATION_TARGETS,
)
from .simulation_tasks import SimulationTaskCommandBuilder, SimulationTaskConfig, SimulationTaskRunner
from .theme_manager import ThemeManager
from .workflow_ui import workflow_styles
from .collection_requirements import schema_dependencies, collection_requirements, tactile_topics

# ─── 项目路径 ──────────────────────────────────────────────────────
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_ICON_FILE = os.path.join(_SCRIPT_DIR, 'mrs_robot_logo.png')


def _find_workspace_dir(start_dir: str) -> str:
    """Find the Openflex workspace from either source or installed package paths."""
    current = os.path.abspath(start_dir)
    while True:
        if (
            os.path.exists(os.path.join(current, 'install', 'setup.bash'))
            and os.path.isdir(os.path.join(current, 'src'))
        ):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return os.path.abspath(os.path.join(_SCRIPT_DIR, '..', '..', '..', '..'))
        current = parent


_WORKSPACE_DIR = _find_workspace_dir(_SCRIPT_DIR)
_SRC_DIR = os.path.join(_WORKSPACE_DIR, 'src')
_SETUP_BASH = os.path.join(_WORKSPACE_DIR, 'install', 'setup.bash')
_CAN_HELPER = os.path.join(_SCRIPT_DIR, 'enable_can_helper.sh')
_DISABLE_CAN_HELPER = os.path.join(_SCRIPT_DIR, 'disable_can_helper.sh')
_BATTERY_SERIAL_HELPER = os.path.join(_SCRIPT_DIR, 'enable_battery_serial_helper.sh')
_CAMERA_CONFIG = os.path.join(
    _WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'cameras', 'cameras_config_30fps.yaml'
)
_CAMERA_CONFIG_15FPS = os.path.join(
    _WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'cameras', 'cameras_config.yaml'
)
_TACTILE_CONFIG = os.path.join(
    _WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'tactile', 'tactile_4pad.yaml'
)
_TACTILE_DRIVER_CONFIG = os.path.join(
    _WORKSPACE_DIR, 'src', 'openflex_tactile', 'openflex_tactile_driver',
    'config', 'tactile_4pad.yaml'
)


def _simulation_lan_ipv4_addresses(line: str) -> list[str]:
    """Keep headset candidates and discard VPN, container and link-local IPs."""
    addresses = []
    ignored_interfaces = (
        'br-', 'cni', 'docker', 'tailscale', 'tun', 'veth', 'virbr', 'wg',
    )
    for match in re.finditer(
        r'(?P<address>(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?)'
        r'(?:\s+dev\s+(?P<interface>[A-Za-z0-9_.:-]+))?',
        line,
    ):
        try:
            address = ipaddress.ip_interface(match.group('address')).ip
        except ValueError:
            continue
        interface = (match.group('interface') or '').lower()
        if (
            not address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or interface.startswith(ignored_interfaces)
        ):
            continue
        candidate = str(address)
        if candidate not in addresses:
            addresses.append(candidate)
    return addresses
_REALSENSE_VIEWER = '/usr/bin/realsense-viewer'
_DATA_COLLECTION_SCRIPT = os.path.join(
    _SRC_DIR, 'openflex_vla', 'lerobot_scripts', 'lerobot-record-openflex.sh'
)
_DATASET_MANAGER_SCRIPT = os.path.join(
    _SRC_DIR, 'openflex_vla', 'lerobot_scripts', 'lerobot-edit-dataset.sh'
)
_DEPLOYMENT_SCRIPT = os.path.join(
    _SRC_DIR, 'OpenFleX', 'install_openflex_drivers_and_build.sh'
)
FORCE_STOP_TIMEOUT_MS = 8000
DEACTIVATE_TIMEOUT_SECONDS = 4
COMBINED_VR_START_DELAY_MS = 4000
ROS_DOMAIN_ID_SETTING_KEY = 'ros/domain_id'
ROS_DOMAIN_ID_MIN = 0
ROS_DOMAIN_ID_MAX = 232
RUNTIME_MODE_SETTING_KEY = 'runtime/mode'
RUNTIME_MODES = frozenset({'real', 'simulation'})
TRAINING_SERVERS_SETTING_KEY = 'training/servers'
TRAINING_LOCAL_ENV_SETTING_KEY = 'training/local_environment'


class TrainingServerDialog(QDialog):
    """Edit one local or SSH training target without exposing credentials in logs."""

    def __init__(self, server: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('服务器配置')
        self.setMinimumWidth(520)
        server = server or {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(server.get('name', ''))
        self.host_edit = QLineEdit(server.get('host', ''))
        self.port_edit = QSpinBox()
        self.port_edit.setRange(1, 65535)
        try:
            self.port_edit.setValue(int(server.get('port', 22)))
        except (TypeError, ValueError):
            self.port_edit.setValue(22)
        self.user_edit = QLineEdit(server.get('user', ''))
        self.key_edit = QLineEdit(server.get('key_path', ''))
        self.remote_root_edit = QLineEdit(server.get('remote_root', ''))
        self.python_edit = QLineEdit(server.get('python', ''))
        self.env_edit = QLineEdit(server.get('environment', ''))
        self.key_edit.setPlaceholderText('例如 ~/.ssh/train_server（可留空，使用 ssh-agent）')
        self.remote_root_edit.setPlaceholderText('例如 /home/user/data/lerobot')
        self.python_edit.setPlaceholderText('例如 /home/user/miniforge3/envs/lerobot/bin/python')
        self.env_edit.setPlaceholderText('例如 lerobot-pi05')
        for label, widget in (
            ('名称', self.name_edit), ('服务器地址', self.host_edit),
            ('SSH 端口', self.port_edit), ('用户名', self.user_edit),
            ('SSH 私钥路径', self.key_edit), ('远程数据目录', self.remote_root_edit),
            ('Python 路径', self.python_edit), ('Conda 环境', self.env_edit),
        ):
            form.addRow(label, widget)
        layout.addLayout(form)
        hint = QLabel('本机不需要填写 SSH 信息；远程训练建议配置 SSH 密钥或 ssh-agent。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def server(self) -> dict:
        return {
            'name': self.name_edit.text().strip(),
            'host': self.host_edit.text().strip(),
            'port': self.port_edit.value(),
            'user': self.user_edit.text().strip(),
            'key_path': os.path.expanduser(self.key_edit.text().strip()),
            'remote_root': self.remote_root_edit.text().strip(),
            'python': self.python_edit.text().strip(),
            'environment': self.env_edit.text().strip(),
        }

# 页面顺序与机器人操作流程保持一致：先启动整机，再准备传感器和采集，
# 电机调试放在靠后位置，避免日常操作误入直接硬件控制页面。
PAGE_CONTROL = 0
PAGE_SENSORS = 1
PAGE_DATA_COLLECTION = 2
PAGE_DATA_MANAGEMENT = 3
PAGE_TRAINING = 4
PAGE_INFERENCE = 5
PAGE_MOTOR = 6
PAGE_DEPLOYMENT = 7
HARDWARE_BOUND_PAGES = frozenset({
    PAGE_MOTOR,
})

DATA_COLLECTION_PROFILES = (
    {
        'id': 'rate_10hz',
        'label': '10 Hz',
        'fps': 10,
    },
    {
        'id': 'rate_15hz',
        'label': '15 Hz',
        'fps': 15,
    },
    {
        'id': 'rate_30hz',
        'label': '30 Hz',
        'fps': 30,
    },
)

SENSOR_CAMERA_PROFILES = {
    'vla_30fps': {
        'id': 'vla_30fps',
        'fps': 30,
        'camera_config': _CAMERA_CONFIG,
    },
    'stable_15fps': {
        'id': 'stable_15fps',
        'fps': 15,
        'camera_config': _CAMERA_CONFIG_15FPS,
    },
    'stable_10fps': {
        'id': 'stable_10fps',
        'fps': 10,
        'hardware_fps': 15,
        'camera_config': _CAMERA_CONFIG_15FPS,
    },
}


def _parse_ros_domain_id(value) -> int:
    """Validate and normalize the ROS 2 domain ID used by child processes."""
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('ROS_DOMAIN_ID must be an integer from 0 to 232') from exc
    if not ROS_DOMAIN_ID_MIN <= parsed <= ROS_DOMAIN_ID_MAX:
        raise ValueError('ROS_DOMAIN_ID must be an integer from 0 to 232')
    return parsed

# 将 can_utils / check_motor_status 所在目录加入 path
def _find_motor_scripts_dir() -> str:
    candidates = (
        os.path.join(_SRC_DIR, 'openflex_integrated', 'openflex_manager', 'scripts'),
        os.path.join(_SRC_DIR, 'openflex_armx', 'openarmx_motor_manager', 'scripts'),
    )
    for path in candidates:
        if os.path.exists(os.path.join(path, 'can_utils.py')):
            return path
    return candidates[0]


_MOTOR_SCRIPTS_DIR = _find_motor_scripts_dir()
if _MOTOR_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _MOTOR_SCRIPTS_DIR)


# ─── CAN 配置（与 en_all_can.py 一致）──────────────────────────────
ROBOT_CAN_CONFIG = {
    'can0': 1000000,   # 右臂 Robstride
    'can1': 1000000,   # 左臂 Robstride
    'can2': 1000000,   # 头部 Robstride
    'can3': 1000000,   # 升降台 CANopen
    'can4': 1000000,   # 底盘驱动 UM 轮毂电机
    'can5': 1000000,   # 底盘转向 RS06
}


# ─── 信号桥（子线程 → GUI 线程）───────────────────────────────────
class _Signals(QObject):
    log = Signal(str)
    log_html = Signal(str)
    ui = Signal(object)


# ─── 状态指示灯 Widget ────────────────────────────────────────────
class StatusDot(QLabel):
    """小圆点状态指示：灰=空闲  绿=运行  红=异常"""
    _COLORS = {
        'idle':    '#888888',
        'running': '#2ecc71',
        'error':   '#e74c3c',
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.status_label = None
        self._state = 'idle'
        self._state_texts = {
            'idle': '待启动',
            'running': '运行中',
            'error': '异常',
        }
        self.set_state('idle')

    def bind_status_label(self, label: QLabel, state_texts: dict):
        self.status_label = label
        self._state_texts = state_texts
        label.setText(state_texts.get(self._state, self._state))

    def set_state(self, state: str):
        self._state = state
        c = self._COLORS.get(state, self._COLORS['idle'])
        self.setStyleSheet(
            f"background-color: {c}; border-radius: 8px; border: 1px solid #555;"
        )
        if self.status_label is not None:
            self.status_label.setText(self._state_texts.get(state, state))


class CameraPreviewBridge(QObject):
    """Receive selected ROS raw image topics without blocking the Qt thread."""

    frame = Signal(str, object)
    tactile_frame = Signal(str, object)
    error = Signal(str)

    def __init__(self, domain_id: int = 0):
        super().__init__()
        self.domain_id = _parse_ros_domain_id(domain_id)
        self._thread = None
        self._stop = threading.Event()

    def set_domain_id(self, domain_id: int):
        """Apply a new ROS domain to the next preview worker instance."""
        self.domain_id = _parse_ros_domain_id(domain_id)

    def start(self, topics: dict[str, str], tactile_topics: dict[str, str] | None = None):
        self.stop()
        tactile_topics = tactile_topics or {}
        if not topics and not tactile_topics:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(dict(topics), dict(tactile_topics)),
            name='openflex-sensor-preview', daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _run(self, topics, tactile_topics):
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
            from openflex_tactile_msgs.msg import TactileFrame

            # Use an isolated context so the preview subscriber does not
            # inherit (or alter) another ROS context owned by the GUI.
            # Explicitly passing the domain is essential when the GUI starts
            # camera processes with a non-default ROS_DOMAIN_ID.
            context = Context()
            rclpy.init(args=[], context=context, domain_id=self.domain_id)
            node = Node('openflex_gui_camera_preview', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)

            def callback(camera, msg):
                try:
                    width, height = int(msg.width), int(msg.height)
                    encoding = str(msg.encoding).lower()
                    data = bytes(msg.data)
                    if encoding in {'rgb8', 'bgr8'}:
                        image = QImage(data, width, height, width * 3, QImage.Format_RGB888)
                        if encoding == 'bgr8':
                            image = image.rgbSwapped()
                    elif encoding in {'rgba8', 'bgra8'}:
                        image = QImage(data, width, height, width * 4, QImage.Format_RGBA8888)
                        if encoding == 'bgra8':
                            image = image.rgbSwapped()
                    elif encoding == 'mono8':
                        image = QImage(data, width, height, width, QImage.Format_Grayscale8)
                    else:
                        return
                    self.frame.emit(camera, image.copy())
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
        self._thread = None
        self._stop = threading.Event()

    def set_domain_id(self, domain_id: int):
        self.domain_id = _parse_ros_domain_id(domain_id)

    def start(self, sources: dict[str, tuple[str, str]]):
        self.stop()
        if not sources:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(dict(sources),),
            name='openflex-sensor-rate-monitor',
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _run(self, sources):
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
            rclpy.init(args=[], context=context, domain_id=self.domain_id)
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


# ─── 主窗口 ──────────────────────────────────────────────────────
class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None, motor_adapter_factory=None,
                 deployment_runner_factory=None, training_process_factory=None,
                 isaacsim_runner_factory=None, simulation_task_runner_factory=None):
        super().__init__()
        self.setWindowTitle('MRS_Robot VR 全身控制上位机')
        self.setMinimumSize(1024, 700)
        self.resize(1360, 820)
        self.setWindowIcon(QIcon(_ICON_FILE))
        self._signals = _Signals()
        self._signals.log.connect(self._append_log)
        self._signals.log_html.connect(self._append_log_html)
        self._signals.ui.connect(self._run_ui_callback)
        self.settings = settings if settings is not None else QSettings('OpenFlex', 'ControlCenter')
        self.theme_manager = ThemeManager(self.settings)
        saved_runtime_mode = self.settings.value(RUNTIME_MODE_SETTING_KEY, 'real', type=str)
        self.runtime_mode = saved_runtime_mode if saved_runtime_mode in RUNTIME_MODES else 'real'
        self.ros_domain_id = self._load_ros_domain_id()
        self._motor_adapter_factory = motor_adapter_factory or MotorManagerAdapter
        self._deployment_runner_factory = deployment_runner_factory or DeploymentRunner
        self.motor_manager_adapter = None
        self.motor_page = None
        self.deployment_runner = None
        self._deployment_locked_states = None
        self._training_servers = self._load_training_servers()
        self._training_connected = False
        self._training_connection_process: QProcess | None = None
        self._training_connection_server: dict | None = None
        self._training_connection_token = 0
        self._training_process: QProcess | None = None
        self._training_active_action = None
        self._training_process_server: dict | None = None
        self._pending_simulation_dataset_transfer: tuple[str, str] | None = None
        self._training_process_factory = training_process_factory or (lambda: QProcess(self))
        self.isaacsim_runner = isaacsim_runner_factory or IsaacSimRunner
        self.isaacsim_runner = (
            self.isaacsim_runner() if callable(self.isaacsim_runner) else self.isaacsim_runner
        )
        self._isaacsim_preflight_passed = False
        self.isaacsim_runner.output.connect(self._on_isaacsim_output)
        self.isaacsim_runner.state_changed.connect(self._on_isaacsim_state_changed)
        self.isaacsim_runner.preflight_finished.connect(self._on_isaacsim_preflight_finished)
        self.isaacsim_runner.launch_finished.connect(self._on_isaacsim_launch_finished)
        task_runner_factory = simulation_task_runner_factory or SimulationTaskRunner
        self.simulation_vr_runner = task_runner_factory()
        self.simulation_record_preflight_runner = task_runner_factory()
        self.simulation_record_runner = task_runner_factory()
        self.simulation_inference_preflight_runner = task_runner_factory()
        self.simulation_inference_runner = task_runner_factory()
        self.simulation_sensor_runner = task_runner_factory()
        self._simulation_sensor_operation = None
        self._simulation_sensor_output = ''
        self._simulation_sensor_states = {}
        self._simulation_sensor_cleanup_required = set()
        self._simulation_sensor_ready = False
        self._simulation_record_preflight_passed = False
        self._simulation_record_start_pending = False
        self._simulation_record_stop_requested = False
        self._simulation_inference_preflight_passed = False
        self._inference_sensor_prepare_queue = []
        self._inference_sensor_close_queue = []
        self._inference_owned_simulation_sensor_ids = set()
        self._inference_started_real_sensors = set()
        self._inference_sensor_prepare_active = False
        self._inference_sensor_requirements = None
        self._inference_sensor_ready = False
        self._inference_model_catalog = []
        self._inference_selected_experiment = None
        self._inference_selected_model_path = None
        self._inference_paused = False
        self._inference_saved_episodes = 0
        self._inference_current_episode = 0
        self._inference_total_episodes = 0
        self._simulation_stop_pending = False
        self._simulation_vr_output_buffer = ''
        self._simulation_vr_lan_addresses = []
        self.simulation_vr_runner.output.connect(self._on_simulation_control_output)
        self.simulation_vr_runner.finished.connect(self._on_simulation_vr_finished)
        self.simulation_record_preflight_runner.output.connect(self._on_simulation_record_preflight_output)
        self.simulation_record_preflight_runner.finished.connect(self._on_simulation_record_preflight_finished)
        self.simulation_record_runner.output.connect(self._on_simulation_record_output)
        self.simulation_record_runner.finished.connect(self._on_simulation_record_finished)
        self.simulation_inference_runner.output.connect(self._on_simulation_inference_output)
        self.simulation_inference_runner.finished.connect(self._on_simulation_inference_finished)
        self.simulation_sensor_runner.output.connect(self._on_simulation_sensor_output)
        self.simulation_sensor_runner.finished.connect(self._on_simulation_sensor_finished)
        self._training_stop_timer = QTimer(self)
        self._training_stop_timer.setSingleShot(True)
        self._training_stop_timer.timeout.connect(self._force_stop_training)

        # 子进程管理
        self._proc_bringup: QProcess | None = None
        self._proc_battery: QProcess | None = None
        self._battery_stop_requested = False
        self._proc_vr: QProcess | None = None
        self._proc_video: QProcess | None = None
        self._proc_camera: QProcess | None = None
        self._proc_camera_ros: QProcess | None = None
        self._proc_lidar: QProcess | None = None
        self._proc_fast_lio: QProcess | None = None
        self._proc_tactile: QProcess | None = None
        self._proc_data_collection: QProcess | None = None
        self._proc_data_management: QProcess | None = None
        self._active_camera_profile = None
        self._syncing_camera_profile = False
        self.camera_controls = {}
        self.camera_preview_labels = {}
        self._camera_preview_bridge = CameraPreviewBridge(self.ros_domain_id)
        self._camera_preview_bridge.frame.connect(self._on_camera_preview_frame)
        self._camera_preview_bridge.tactile_frame.connect(self._on_tactile_preview_frame)
        self._camera_preview_bridge.error.connect(self._sensor_log_err)
        self.tactile_controls = {}
        self.tactile_preview_labels = {}
        self.data_source_controls = {}
        self._data_source_rates = {}
        self._data_runtime_schema = None
        self._tactile_runtime_config = None
        self._tactile_dataset_runtime_config = None
        self._sensor_rate_bridge = SensorRateBridge(self.ros_domain_id)
        self._sensor_rate_bridge.rates.connect(self._on_data_source_rates)
        self._sensor_rate_bridge.error.connect(self._log_err)
        self._topic_snapshot = set()
        self._topic_snapshot_empty_scans = 0
        self._data_rate_monitor_started_at = 0.0
        self._topic_snapshot_bridge = TopicSnapshotBridge(interval_s=3.0)
        self._topic_snapshot_bridge.topics.connect(self._on_topic_snapshot)
        self._topic_snapshot_bridge.error.connect(self._log_err)
        self._data_collection_saved_episodes = 0
        self._data_collection_current_episode = 0
        self._data_collection_total_episodes = 0
        self._shutdown_all_pending = False
        self._camera_stop_pending = False
        self._video_stop_requested = False
        self._start_sequence_after_can = False
        self._auto_start_vr_pending = False
        self._combined_start_active = False
        self._combined_bringup_owned = False
        self._combined_vr_owned = False
        self._combined_stop_pending = False
        self._o6_mode = False

        # Created before _build_ui because the initial page selection happens
        # while the widget tree is being assembled.
        self._sensor_status_timer = QTimer(self)
        self._sensor_status_timer.setInterval(3000)
        self._sensor_status_timer.timeout.connect(
            lambda: self._refresh_sensor_runtime_statuses(write_log=False)
        )
        self._simulation_sensor_refresh_timer = QTimer(self)
        self._simulation_sensor_refresh_timer.setInterval(3000)
        self._simulation_sensor_refresh_timer.timeout.connect(
            self._refresh_simulation_sensor_status
        )
        self._data_status_timer = QTimer(self)
        self._data_status_timer.setInterval(3000)
        self._data_status_timer.timeout.connect(
            lambda: self._on_data_preflight(prepare_runtime=False)
        )

        self._build_ui()
        self._apply_theme()
        # Reapply the desktop-sized window after building the tall scrollable collection page.
        self.resize(1360, 820)

    # ── UI 构建 ──────────────────────────────────────────────────
    def _build_ui(self):
        central = QWidget()
        central.setObjectName('appRoot')
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        topbar = QFrame()
        topbar.setObjectName('topBar')
        topbar.setFixedHeight(60)
        topbar_layout = QHBoxLayout(topbar)
        topbar_layout.setContentsMargins(20, 0, 22, 0)
        topbar_layout.setSpacing(10)
        brand_icon = QLabel()
        brand_icon.setObjectName('brandIcon')
        brand_icon.setFixedSize(34, 34)
        brand_icon.setAlignment(Qt.AlignCenter)
        brand_icon.setPixmap(QIcon(_ICON_FILE).pixmap(28, 28))
        title = QLabel('MRS_Robot 控制中心')
        title.setObjectName('appTitle')
        title.setFont(QFont('Sans', 12, QFont.Bold))
        health = QLabel('● 控制台就绪')
        health.setObjectName('healthStatus')
        platform = QLabel('ROS 2')
        platform.setObjectName('platformLabel')
        runtime_mode_label = QLabel('运行模式')
        runtime_mode_label.setObjectName('runtimeModeLabel')
        self.btn_runtime_mode_real = QPushButton('真机')
        self.btn_runtime_mode_real.setObjectName('runtimeModeRealButton')
        self.btn_runtime_mode_real.setCheckable(True)
        self.btn_runtime_mode_real.setFixedWidth(56)
        self.btn_runtime_mode_simulation = QPushButton('仿真')
        self.btn_runtime_mode_simulation.setObjectName('runtimeModeSimulationButton')
        self.btn_runtime_mode_simulation.setCheckable(True)
        self.btn_runtime_mode_simulation.setFixedWidth(56)
        self.runtime_mode_button_group = QButtonGroup(self)
        self.runtime_mode_button_group.setExclusive(True)
        self.runtime_mode_button_group.addButton(self.btn_runtime_mode_real)
        self.runtime_mode_button_group.addButton(self.btn_runtime_mode_simulation)
        self.btn_runtime_mode_real.clicked.connect(
            lambda: self._set_runtime_mode('real')
        )
        self.btn_runtime_mode_simulation.clicked.connect(
            lambda: self._set_runtime_mode('simulation')
        )
        self.runtime_mode_status = QLabel()
        self.runtime_mode_status.setObjectName('runtimeModeStatus')
        self.runtime_mode_status.setMinimumWidth(230)
        self.btn_ros_domain = QToolButton()
        self.btn_ros_domain.setObjectName('rosDomainButton')
        self.btn_ros_domain.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_ros_domain.setAutoRaise(True)
        self.btn_ros_domain.clicked.connect(self._on_set_ros_domain_id)
        self._refresh_ros_domain_button()
        self.btn_theme = QToolButton()
        self.btn_theme.setObjectName('themeToggleButton')
        self.btn_theme.setFixedSize(34, 34)
        self.btn_theme.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.btn_theme.clicked.connect(self._toggle_theme)
        avatar = QLabel('OF')
        avatar.setObjectName('avatar')
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setFixedSize(28, 28)
        topbar_layout.addWidget(brand_icon)
        topbar_layout.addWidget(title)
        topbar_layout.addSpacing(12)
        topbar_layout.addWidget(runtime_mode_label)
        topbar_layout.addWidget(self.btn_runtime_mode_real)
        topbar_layout.addWidget(self.btn_runtime_mode_simulation)
        topbar_layout.addWidget(self.runtime_mode_status)
        topbar_layout.addStretch(1)
        topbar_layout.addWidget(health)
        topbar_layout.addSpacing(10)
        topbar_layout.addWidget(platform)
        topbar_layout.addWidget(self.btn_ros_domain)
        topbar_layout.addWidget(self.btn_theme)
        topbar_layout.addWidget(avatar)
        root.addWidget(topbar)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        root.addWidget(body, 1)

        sidebar = QFrame()
        sidebar.setObjectName('sideBar')
        sidebar.setFixedWidth(218)
        self.sidebar = sidebar
        self.sidebar_expanded = True
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 18, 12, 18)
        sidebar_layout.setSpacing(6)

        sidebar_header = QHBoxLayout()
        sidebar_header.setContentsMargins(0, 0, 0, 0)
        workspace_label = QLabel('工作空间')
        workspace_label.setObjectName('workspaceLabel')
        self.workspace_label = workspace_label
        sidebar_header.addWidget(workspace_label)
        sidebar_header.addStretch(1)
        self.sidebar_toggle = QToolButton()
        self.sidebar_toggle.setObjectName('sidebarToggle')
        self.sidebar_toggle.setFixedSize(28, 28)
        self.sidebar_toggle.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.sidebar_toggle.setText('\u2039')
        self.sidebar_toggle.setToolTip('收缩导航栏')
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        sidebar_header.addWidget(self.sidebar_toggle)
        sidebar_layout.addLayout(sidebar_header)

        self.nav_buttons = []
        self._nav_labels = ('整机控制', '传感启动', '数据采集', '数据管理', '模型训练', '模型推理', '电机调试', '部署中心')
        self._nav_visible = [True] * len(self._nav_labels)
        for index, text in enumerate(self._nav_labels):
            button = QPushButton(text)
            button.setObjectName('navButton')
            button.setCheckable(True)
            button.setMinimumHeight(38)
            button.setToolTip(text)
            button.clicked.connect(lambda checked=False, page=index: self._set_page(page))
            self.nav_buttons.append(button)
            sidebar_layout.addWidget(button)
        sidebar_layout.addStretch(1)
        side_footer = QLabel('MRS_Robot VR 全身控制上位机\nROS 后台进程统一管理')
        side_footer.setObjectName('sideFooter')
        side_footer.setWordWrap(True)
        self.side_footer = side_footer
        sidebar_layout.addWidget(side_footer)
        body_layout.addWidget(sidebar)

        self.page_stack = QStackedWidget()
        self.page_stack.setObjectName('pageStack')
        body_layout.addWidget(self.page_stack, 1)

        self.page_stack.addWidget(self._scroll_page(self._build_control_page()))
        self.page_stack.addWidget(self._scroll_page(self._build_sensors_page()))
        # The collection form is taller than the viewport at normal desktop
        # sizes. Keep its natural layout height and let the page scroll instead
        # of compressing form rows until controls overlap.
        self.page_stack.addWidget(self._scroll_page(self._build_data_collection_page()))
        self.page_stack.addWidget(self._scroll_page(self._build_data_management_page()))
        self.page_stack.addWidget(self._scroll_page(self._build_training_page()))
        self.page_stack.addWidget(self._scroll_page(self._build_inference_page()))
        self.motor_page = self._build_motor_management_page()
        self.page_stack.addWidget(self.motor_page)
        self.page_stack.addWidget(self._scroll_page(self._build_deploy_page()))
        self._set_page(PAGE_CONTROL)
        self._apply_runtime_mode_state()

        if self.runtime_mode == 'real':
            self._refresh_can_ui_state()

    def _toggle_sidebar(self):
        self._set_sidebar_collapsed(self.sidebar_expanded)

    def _set_sidebar_collapsed(self, collapsed: bool):
        self.sidebar_expanded = not collapsed
        self.sidebar.setFixedWidth(218 if self.sidebar_expanded else 52)
        self.workspace_label.setVisible(self.sidebar_expanded)
        self.sidebar_toggle.setText('\u2039' if self.sidebar_expanded else '\u203a')
        self.sidebar_toggle.setToolTip(
            '收缩导航栏' if self.sidebar_expanded else '展开导航栏'
        )
        self.side_footer.setVisible(self.sidebar_expanded)
        for index, (label, button) in enumerate(zip(self._nav_labels, self.nav_buttons)):
            button.setVisible(self.sidebar_expanded and self._nav_visible[index])
            button.setText(label)
            button.setToolTip(label)

    def _refresh_navigation_visibility(self):
        """Keep unavailable workflows out of the navigation rail."""
        visible = [True] * len(self.nav_buttons)
        if self.runtime_mode == 'simulation':
            for page_index in HARDWARE_BOUND_PAGES:
                visible[page_index] = False
        self._nav_visible = visible
        self._set_sidebar_collapsed(not self.sidebar_expanded)
        current = self.page_stack.currentIndex()
        if not visible[current]:
            self._set_page(PAGE_CONTROL)

    def _set_page(self, index: int):
        if index == PAGE_MOTOR and self.deployment_runner and self.deployment_runner.is_running:
            self._log_err('部署任务运行期间不可进入电机调试')
            return
        if index == PAGE_DATA_MANAGEMENT and self._process_running(self._proc_data_collection):
            self._log_err('数据采集期间不可进入数据管理')
            return
        if self.page_stack.currentIndex() == PAGE_MOTOR and index != PAGE_MOTOR:
            self._release_motor_management()
        if index == PAGE_MOTOR and self.runtime_mode == 'real':
            self._activate_motor_management()
        self.page_stack.setCurrentIndex(index)
        for button_index, button in enumerate(self.nav_buttons):
            button.setChecked(button_index == index)
        if self.runtime_mode == 'simulation':
            self._sensor_status_timer.stop()
            self._data_status_timer.stop()
            self._topic_snapshot_bridge.stop()
            self._sensor_rate_bridge.stop()
            if index in {PAGE_SENSORS, PAGE_INFERENCE}:
                self._simulation_sensor_refresh_timer.start()
                self._refresh_simulation_sensor_status()
                if index == PAGE_INFERENCE:
                    self._refresh_inference_sensor_readiness()
            else:
                self._simulation_sensor_refresh_timer.stop()
            self._sync_preview_bridge()
            if (
                index == PAGE_DATA_COLLECTION
                and self._isaacsim_launch_is_active()
                and not self._simulation_record_preflight_passed
                and not self.simulation_record_preflight_runner.is_running
            ):
                self._on_data_preflight(prepare_runtime=False)
            return
        self._simulation_sensor_refresh_timer.stop()
        if index == PAGE_SENSORS:
            self._sensor_status_timer.start()
            self._refresh_sensor_runtime_statuses(write_log=False)
        else:
            self._sensor_status_timer.stop()
        if index in {PAGE_SENSORS, PAGE_DATA_COLLECTION, PAGE_INFERENCE}:
            self._topic_snapshot_bridge.start(
                self._topic_snapshot_command(),
                self._ros_subprocess_environment(),
            )
            if index == PAGE_SENSORS:
                self._start_sensor_rate_monitor()
            elif index == PAGE_INFERENCE:
                self._start_sensor_rate_monitor()
        else:
            self._topic_snapshot_bridge.stop()
        if index == PAGE_DATA_COLLECTION:
            self._data_status_timer.start()
            self._start_data_rate_monitor()
            self._on_data_preflight(prepare_runtime=False)
        else:
            self._data_status_timer.stop()
            self._sensor_rate_bridge.stop()

    def _set_runtime_mode(self, mode: str) -> bool:
        """Switch the workspace mode without allowing real-hardware overlap."""
        if mode not in RUNTIME_MODES:
            raise ValueError(f'unsupported runtime mode: {mode}')
        if mode == self.runtime_mode:
            self._apply_runtime_mode_state()
            return True

        if mode == 'simulation':
            active_reason = self._active_real_runtime_reason()
            if active_reason:
                self._apply_runtime_mode_state()
                QMessageBox.warning(
                    self,
                    '无法切换运行模式',
                    f'请先停止真机任务后再切换到仿真模式：{active_reason}',
                )
                return False
        elif self.isaacsim_runner.is_running or any(
            runner.is_running for runner in self._simulation_task_runners()
        ):
            self._apply_runtime_mode_state()
            QMessageBox.warning(
                self,
                '无法切换运行模式',
                '请先停止 Isaac Sim 和所有仿真遥操作、采集、推理任务，再切换回真机模式。',
            )
            return False

        self.runtime_mode = mode
        self.settings.setValue(RUNTIME_MODE_SETTING_KEY, mode)
        self.settings.sync()
        self._apply_runtime_mode_state()
        self._set_page(self.page_stack.currentIndex())
        if mode == 'real':
            self._refresh_can_ui_state()
        self._log(
            '运行模式已切换：仿真（仿真控制页可配置并启动 Isaac Sim）'
            if mode == 'simulation' else '运行模式已切换：真机'
        )
        return True

    def _apply_runtime_mode_state(self):
        is_simulation = self.runtime_mode == 'simulation'
        self.btn_runtime_mode_real.setChecked(not is_simulation)
        self.btn_runtime_mode_simulation.setChecked(is_simulation)
        self.simulation_control_panel.setVisible(is_simulation)
        self.control_splitter.setVisible(not is_simulation)
        if hasattr(self, 'simulation_sensor_panel'):
            self.simulation_sensor_panel.setVisible(is_simulation)
            self.real_sensor_container.setVisible(not is_simulation)
            self.sensors_subtitle.setText(
                '仿真核心与机器人启动后，在此动态创建或销毁传感器，并查看实时 ROS 2 画面。'
                if is_simulation else
                '启动真机相机、雷达、触觉，并查看实时状态。'
            )
        for page_index in HARDWARE_BOUND_PAGES:
            page = self.page_stack.widget(page_index)
            if page is not None:
                page.setEnabled(not is_simulation)
        if hasattr(self, 'nav_buttons'):
            self._refresh_navigation_visibility()
        if hasattr(self, 'btn_shutdown_all'):
            self.btn_shutdown_all.setVisible(not is_simulation)
        if hasattr(self, 'data_collection_subtitle'):
            self.data_collection_subtitle.setText(
                '仿真采集顺序：启动仿真核心 → 在传感器页启用四路相机/所需传感器 → 启动 VR 并确认左右 Pico 控制器位姿实时 → 检查采集条件 → 开始录制。任务和数据均在仿真主机。'
                '动作流超过 1 秒未更新会中止录制，避免写入过期动作。'
                if is_simulation else
                '配置要保存的数据，系统自动检查状态后开始录制。'
            )
        if hasattr(self, 'data_simulation_preflight_button'):
            self.data_simulation_preflight_button.setVisible(is_simulation)
        if hasattr(self, 'btn_training_transfer_sim_dataset'):
            self.btn_training_transfer_sim_dataset.setVisible(is_simulation)
        if hasattr(self, 'data_output_label'):
            self.data_output_label.setVisible(not is_simulation)
            self.data_output_browse_button.setVisible(not is_simulation)
            self.edit_data_output_dir.setVisible(not is_simulation)
            self.data_output_preview.setVisible(is_simulation)
        if hasattr(self, 'data_source_controls'):
            for key, control in self.data_source_controls.items():
                control['checkbox'].setEnabled(
                    not is_simulation and control['supported'] and key != 'robot_state'
                )
        if hasattr(self, 'inference_topology_combo'):
            self._configure_inference_runtime_mode(is_simulation)
        if hasattr(self, 'training_server_combo'):
            self._refresh_training_server_combo()
            self._set_training_controls_enabled(self._training_connected)
        self._update_data_output_preview()
        self._refresh_simulation_task_buttons()
        if is_simulation:
            simulation_running = (
                self.isaacsim_runner.is_running
                and getattr(self.isaacsim_runner, 'operation', 'launch') == 'launch'
            )
            self.runtime_mode_status.setText(
                '仿真运行中 · 真机已锁定' if simulation_running
                else '仿真未启动 · 真机已锁定'
            )
            self.runtime_mode_status.setToolTip(
                '仿真使用独立的 Isaac Sim/ROS 2 进程；真机传感器、数据采集和硬件控制仍保持锁定。'
            )
            self.runtime_mode_status.setProperty('mode', 'simulation')
        else:
            self.runtime_mode_status.setText('机器人控制可用')
            self.runtime_mode_status.setToolTip('真机模式：控制指令发送到当前 ROS 2 环境。')
            self.runtime_mode_status.setProperty('mode', 'real')
        style = self.runtime_mode_status.style()
        style.unpolish(self.runtime_mode_status)
        style.polish(self.runtime_mode_status)

    @staticmethod
    def _bounded_int(value, default: int, minimum: int, maximum: int) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return default
        return parsed if minimum <= parsed <= maximum else default

    def _active_real_runtime_reason(self) -> str | None:
        if (
            getattr(self, 'dot_can', None) is not None
            and self.dot_can._state == 'running'
            and not self.btn_enable_can.isEnabled()
            and not self.btn_disable_can.isEnabled()
        ):
            return 'CAN 配置仍在执行'
        if getattr(self, '_combined_start_active', False):
            return '整机控制与 VR 启动流程仍在执行'
        process_labels = (
            (self._proc_bringup, '整机控制'),
            (self._proc_battery, '电池监控'),
            (self._proc_vr, 'VR 遥操作'),
            (self._proc_video, '视频图传'),
            (self._proc_camera, '相机预览'),
            (self._proc_camera_ros, '相机 ROS 节点'),
            (self._proc_lidar, '雷达节点'),
            (self._proc_fast_lio, 'FAST-LIO 定位'),
            (self._proc_tactile, '触觉传感器'),
            (self._proc_data_collection, '数据采集'),
        )
        for process, label in process_labels:
            if process is not None and process.state() != QProcess.NotRunning:
                return f'{label}仍在运行'
        if self.deployment_runner and self.deployment_runner.is_running:
            return '部署任务仍在运行'
        if self._motor_maintenance_active():
            return '电机维护仍连接硬件'
        return None

    def _release_motor_management(self):
        old_adapter = self.motor_manager_adapter
        old_page = self.motor_page
        if old_adapter is not None:
            old_adapter.shutdown()

        replacement = self._build_motor_management_page()
        self.page_stack.removeWidget(old_page)
        self.page_stack.insertWidget(PAGE_MOTOR, replacement)
        self.motor_page = replacement
        old_page.deleteLater()
        self._log('已退出电机维护模式并释放直接硬件连接')

    def _activate_motor_management(self):
        adapter = self.motor_manager_adapter
        if adapter is None:
            return
        processes = (self._proc_bringup, self._proc_vr)
        if any(
            proc is not None and proc.state() != QProcess.NotRunning
            for proc in processes
        ):
            self._log_err('电机管理暂不可用：请先停止整机控制和 VR 遥操作')
            self._update_motor_page_lock()
            return
        try:
            adapter.initialize_controller()
            # The embedded manager's legacy UIController may apply its own
            # persisted theme during controller construction. The host theme
            # is authoritative for the embedded page, so restore it here.
            adapter.set_theme(self.theme_manager.current_theme)
            self.motor_page.setEnabled(True)
            self.motor_page.setToolTip('')
        except Exception as exc:
            self.motor_page.setEnabled(False)
            self.motor_page.setToolTip(f'电机控制器初始化失败: {exc}')
            self._log_err(f'电机控制器初始化失败: {exc}')

    def _build_motor_management_page(self) -> QWidget:
        manager_dir = os.path.join(
            _SRC_DIR, 'openflex_integrated', 'openflex_manager'
        )
        try:
            adapter = self._motor_adapter_factory(manager_dir)
            adapter.set_theme(self.theme_manager.current_theme)
            page = adapter.create_page()
            if hasattr(page, 'btn_theme_toggle'):
                page.btn_theme_toggle.hide()
            self.motor_manager_adapter = adapter
            return page
        except Exception as exc:
            self.motor_manager_adapter = None
            self._log_err(f'电机管理加载失败: {exc}')
            error_page = self._placeholder_page(
                '电机管理不可用',
                f'无法加载 {manager_dir}\n{exc}',
            )
            error_page.setObjectName('motorManagementErrorPage')
            return error_page

    @staticmethod
    def _scroll_page(page: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName('pageScroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(page)
        return scroll

    @staticmethod
    def _placeholder_page(title: str, description: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 26, 28, 28)
        heading = QLabel(title)
        heading.setFont(QFont('Sans', 18, QFont.Bold))
        layout.addWidget(heading)
        layout.addWidget(QLabel(description))
        layout.addStretch(1)
        return page

    def _apply_theme(self):
        stylesheet = """
            QMainWindow, QWidget#appRoot {
                background: #eef2f7;
                color: #1b2839;
                font-family: "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
                font-size: 12px;
            }
            QFrame#topBar {
                background: #ffffff;
                border-bottom: 1px solid #d4deea;
            }
            QLabel#brandIcon {
                background: #ffffff;
                border: 1px solid #d4deea;
                border-radius: 6px;
            }
            QLabel#appTitle {
                color: #1b2839;
                font-size: 16px;
                font-weight: 700;
            }
            QLabel#healthStatus {
                color: #16836e;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#runtimeModeLabel {
                color: #53647a;
                font-weight: 700;
            }
            QLabel#runtimeModeStatus {
                color: #16836e;
                font-size: 10px;
                font-weight: 700;
            }
            QLabel#runtimeModeStatus[mode="simulation"] {
                color: #a15c00;
            }
            QPushButton#runtimeModeRealButton,
            QPushButton#runtimeModeSimulationButton {
                background: #f2f5fa;
                color: #53647a;
                border-color: #d4deea;
                padding: 0 8px;
                min-height: 28px;
            }
            QPushButton#runtimeModeRealButton:checked,
            QPushButton#runtimeModeSimulationButton:checked {
                background: #1e5bd3;
                color: #ffffff;
                border-color: #1e5bd3;
            }
            QLabel#platformLabel, QLabel#sideFooter, QLabel#pageSubtitle,
            QLabel#panelCopy, QLabel#cardCopy, QLabel#controlStepCopy {
                color: #708096;
            }
            QLabel#avatar {
                background: #e7edf7;
                color: #34527f;
                border-radius: 14px;
                font-size: 10px;
                font-weight: 700;
            }
            QToolButton#themeToggleButton {
                background: transparent;
                color: #53647a;
                border: 1px solid #d4deea;
                border-radius: 5px;
                font-size: 17px;
                font-weight: 600;
            }
            QToolButton#rosDomainButton {
                background: transparent;
                color: #53647a;
                border: 1px solid #d4deea;
                border-radius: 5px;
                padding: 4px 8px;
                font-size: 11px;
            }
            QToolButton#rosDomainButton:hover {
                background: #f2f5fa;
            }
            QToolButton#themeToggleButton:hover {
                background: #f2f5fa;
            }
            QToolButton#sidebarToggle {
                background: transparent;
                color: #53647a;
                border: 1px solid #d4deea;
                border-radius: 5px;
                font-size: 18px;
                font-weight: 600;
                padding: 0;
            }
            QToolButton#sidebarToggle:hover {
                background: #f2f5fa;
            }
            QFrame#sideBar {
                background: #ffffff;
                border-right: 1px solid #d4deea;
            }
            QLabel#workspaceLabel {
                color: #8592a4;
                font-size: 10px;
                font-weight: 700;
                padding: 0 8px 6px 8px;
            }
            QLabel#sideFooter {
                font-size: 10px;
                line-height: 1.5;
                padding: 10px 8px;
            }
            QPushButton#navButton {
                background: transparent;
                color: #607087;
                border: none;
                border-radius: 5px;
                text-align: left;
                padding-left: 14px;
                font-weight: 500;
            }
            QPushButton#navButton:hover {
                background: #f2f5fa;
            }
            QPushButton#navButton:checked {
                background: #e8efff;
                color: #1751c6;
                font-weight: 700;
            }
            QPushButton#navButton[sidebarCollapsed="true"] {
                text-align: center;
                padding-left: 0px;
                padding-right: 0px;
            }
            QStackedWidget#pageStack, QScrollArea#pageScroll,
            QScrollArea#pageScroll > QWidget > QWidget {
                background: #eef2f7;
                border: none;
            }
            QLabel#pageTitle {
                color: #1b2839;
                font-size: 27px;
                font-weight: 700;
            }
            QFrame#controlWorkflow, QFrame#vrCard, QFrame#videoTransferCard, QFrame#sensorCard,
            QFrame#dataCollectionConditions, QFrame#dataCollectionControls,
            QFrame#dataCollectionFrequencyCard, QFrame#dataCollectionSourcesCard,
            QFrame#dataCollectionSaveCard, QFrame#dataConditionCardWholebody,
            QFrame#dataConditionCardSchema,
            QFrame#sensorOverviewCard, QFrame#sensorCameraCard, QFrame#sensorLidarCard,
            QFrame#sensorLocalizationCard, QFrame#sensorTactileCard,
            QFrame#sensorRadarCard, QFrame#dataCollectionFrequencyCard,
            QFrame#dataCollectionSourcesCard, QFrame#dataCollectionSaveCard {
                background: #ffffff;
                border: 1px solid #d4deea;
                border-radius: 7px;
            }
            QGroupBox#inferenceModelCard, QGroupBox#inferenceTopologyCard,
            QGroupBox#inferenceInputsCard, QGroupBox#inferenceTaskCard,
            QGroupBox#inferencePreflightCard, QGroupBox#inferenceRuntimeCard,
            QFrame#inferenceInputsCard {
                background: #ffffff;
                border: 1px solid #d4deea;
                border-radius: 7px;
                margin-top: 9px;
                padding: 12px 14px 12px 14px;
                color: #33465f;
                font-weight: 700;
            }
            QGroupBox#inferenceModelCard::title, QGroupBox#inferenceTopologyCard::title,
            QGroupBox#inferenceInputsCard::title, QGroupBox#inferenceTaskCard::title,
            QGroupBox#inferencePreflightCard::title, QGroupBox#inferenceRuntimeCard::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 4px;
            }
            QFrame[standardLogPanel="true"] {
                background: #172235;
                border-color: #263750;
                border: 1px solid #263750;
                border-radius: 7px;
            }
            QLabel[standardLogTitle="true"] {
                color: #f2f6fb;
                font-size: 16px;
                font-weight: 700;
            }
            QWidget#controlPage QLabel[standardLogTitle="true"],
            QWidget#sensorsPage QLabel[standardLogTitle="true"],
            QWidget#dataCollectionPage QLabel[standardLogTitle="true"],
            QWidget#dataManagementPage QLabel[standardLogTitle="true"],
            QWidget#trainingPage QLabel[standardLogTitle="true"],
            QWidget#inferencePage QLabel[standardLogTitle="true"],
            QWidget#simulationControlPanel QLabel[standardLogTitle="true"],
            QWidget#deployPage QLabel[standardLogTitle="true"] {
                color: #f2f6fb;
                font-size: 16px;
                font-weight: 700;
            }
            QTextEdit[standardLogView="true"] {
                background: #172235;
                color: #e4edf8;
                border: none;
                selection-background-color: #31527e;
                padding: 8px;
                font-family: "Monospace";
                font-size: 12pt;
            }
            QPushButton[variant="text"][standardLogClear="true"] {
                color: #c7d4e5;
                background: transparent;
                border: none;
                min-height: 28px;
                font-size: 12px;
            }
            QPushButton[variant="text"][standardLogClear="true"]:hover {
                background: #29374d;
            }
            QLabel#inferenceHint {
                color: #708096;
                font-weight: 400;
            }
            QLabel#inferenceRuntimeStatus {
                color: #a96814;
                font-weight: 700;
            }
            QFrame#sensorRadarCard QFrame#sensorLidarCard,
            QFrame#sensorRadarCard QFrame#sensorLocalizationCard {
                background: transparent;
                border: none;
            }
            QFrame#dataSourceGroupCamera, QFrame#dataSourceGroupTactile,
            QFrame#dataSourceGroupLidar, QFrame#dataSourceGroupRobot,
            QFrame#dataConditionCardWholebody, QFrame#dataConditionCardSchema {
                background: #f7f9fc;
                border: 1px solid #dbe5f1;
                border-radius: 6px;
            }
            QLabel#deploymentEyebrow {
                color: #708096;
                font-size: 10px;
                letter-spacing: 1px;
            }
            QFrame#deploymentTaskCard, QFrame#deploymentActions {
                background: #ffffff;
                border: 1px solid #d4deea;
                border-radius: 7px;
            }
            QFrame#deploymentTaskCard[selected="true"] {
                background: #f7faff;
                border-color: #9ebbe9;
            }
            QLabel#deploymentCardTitle {
                color: #1b2839;
                font-size: 13px;
                font-weight: 700;
            }
            QLabel#deploymentCardFlag {
                color: #708096;
                font-family: "JetBrains Mono", "Noto Sans Mono", monospace;
                font-size: 10px;
            }
            QLabel#deploymentCardCopy {
                color: #6b7d93;
                font-size: 10px;
            }
            QLabel#deploymentCardStatus {
                color: #16836e;
                font-size: 10px;
                font-weight: 700;
            }
            QFrame#panelHeader {
                background: #ffffff;
                border: none;
                border-bottom: 1px solid #dbe5f1;
            }
            QPushButton#handModeButton {
                min-width: 58px;
                min-height: 28px;
                padding: 0 10px;
                background: #ffffff;
                color: #284568;
                border: 1px solid #b9c8da;
                border-radius: 7px;
                font-size: 11px;
                font-weight: 700;
            }
            QPushButton#handModeButton:hover {
                background: #f1f6ff;
                border-color: #6f96cf;
                color: #1751c6;
            }
            QPushButton#handModeButton:checked {
                background: #eaf1ff;
                border-color: #81a4db;
                color: #1751c6;
            }
            QFrame#controlStep {
                background: #ffffff;
                border: none;
                border-bottom: 1px solid #dbe5f1;
            }
            QFrame#controlStep[primaryStep="true"] {
                background: #f7faff;
            }
            QLabel#panelTitle, QLabel#cardTitle, QLabel#logTitle {
                color: #1b2839;
                font-size: 15px;
                font-weight: 700;
            }
            QLabel#kicker {
                color: #7358a5;
                font-size: 10px;
                font-weight: 700;
            }
            QLabel#stepNumber {
                background: #e8efff;
                color: #1751c6;
                border-radius: 15px;
                font-weight: 700;
            }
            QPushButton {
                min-height: 34px;
                padding: 0 12px;
                background: #ffffff;
                color: #41526a;
                border: 1px solid #d4deea;
                border-radius: 5px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #f2f5fa;
            }
            QPushButton:disabled, QToolButton:disabled {
                color: #a0acbb;
                background: #eef1f5;
                border-color: #dce3eb;
            }
            QPushButton[variant="primary"] {
                background: #1e5bd3;
                color: #ffffff;
                border-color: #1e5bd3;
            }
            QPushButton[variant="primary"]:hover {
                background: #174fb9;
            }
            QPushButton#videoSourceButton:checked {
                background: #1e5bd3;
                color: #ffffff;
                border-color: #1e5bd3;
            }
            QPushButton#videoSourceButton:checked:hover {
                background: #174fb9;
            }
            QPushButton[variant="danger"], QToolButton[variant="danger"] {
                background: #f6e6e6;
                color: #ad3838;
                border: 1px solid #eed3d3;
                border-radius: 5px;
            }
            QPushButton[variant="text"] {
                background: transparent;
                border: none;
                color: #8fa4bb;
                padding: 0 5px;
            }
            QPushButton[variant="primary"]:disabled,
            QPushButton[variant="danger"]:disabled,
            QPushButton[variant="secondary"]:disabled,
            QToolButton[variant="danger"]:disabled {
                color: #a0acbb;
                background: #eef1f5;
                border-color: #dce3eb;
            }
            QCheckBox {
                color: #53647a;
                spacing: 7px;
            }
            QComboBox {
                min-height: 34px;
                padding: 0 10px;
                color: #33465f;
                background: #ffffff;
                border: 1px solid #cbd7e5;
                border-radius: 5px;
            }
            QLabel#deploymentStatus {
                color: #176f60;
                font-weight: 700;
            }
            QSplitter::handle {
                background: transparent;
                width: 12px;
            }
            QScrollBar:vertical {
                width: 10px;
                background: #e7edf4;
                border: none;
            }
            QScrollBar::handle:vertical {
                min-height: 28px;
                background: #aebccd;
                border-radius: 5px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0;
            }
        """
        if self.theme_manager.current_theme == 'night':
            stylesheet += """
                QMainWindow, QWidget#appRoot {
                    background: #111827;
                    color: #e7edf5;
                }
                QFrame#topBar, QFrame#sideBar,
                QFrame#controlWorkflow, QFrame#vrCard, QFrame#videoTransferCard, QFrame#sensorCard,
                QFrame#dataCollectionConditions, QFrame#dataCollectionControls,
                QFrame#dataCollectionFrequencyCard, QFrame#dataCollectionSourcesCard,
                QFrame#dataCollectionSaveCard, QFrame#dataConditionCardWholebody,
                QFrame#dataConditionCardSchema,
                QFrame#sensorOverviewCard, QFrame#sensorCameraCard, QFrame#sensorLidarCard,
                QFrame#sensorLocalizationCard, QFrame#sensorTactileCard,
                QFrame#sensorRadarCard,
                QFrame#dataSourceGroupCamera, QFrame#dataSourceGroupTactile,
                QFrame#dataSourceGroupLidar, QFrame#dataSourceGroupRobot,
                QFrame#dataConditionCardWholebody, QFrame#dataConditionCardSchema,
                QFrame#panelHeader,
                QFrame#controlStep, QFrame#controlStep[primaryStep="true"],
                QFrame#deploymentTaskCard, QFrame#deploymentActions {
                    background: #182235;
                    border-color: #2c3a4f;
                }
                QGroupBox#inferenceModelCard, QGroupBox#inferenceTopologyCard,
                QGroupBox#inferenceInputsCard, QGroupBox#inferenceTaskCard,
                QGroupBox#inferencePreflightCard, QGroupBox#inferenceRuntimeCard,
                QFrame#inferenceInputsCard {
                    background: #182235;
                    border-color: #2c3a4f;
                    color: #d9e3ef;
                }
                QLabel#inferenceHint {
                    color: #9eacc0;
                }
                QLabel#inferenceRuntimeStatus {
                    color: #f2bd72;
                }
                QFrame#deploymentTaskCard[selected="true"] {
                    background: #1e304d;
                    border-color: #4b79c5;
                }
                QFrame#topBar {
                    border-bottom-color: #2c3a4f;
                }
                QFrame#sideBar {
                    border-right-color: #2c3a4f;
                }
                QFrame#panelHeader, QFrame#controlStep {
                    border-bottom-color: #2c3a4f;
                }
                QFrame#dataSourceGroupCamera, QFrame#dataSourceGroupTactile,
                QFrame#dataSourceGroupLidar, QFrame#dataSourceGroupRobot,
                QFrame#dataConditionCardWholebody, QFrame#dataConditionCardSchema {
                    background: #202d42;
                    border-color: #34445c;
                }
                QPushButton#handModeButton {
                    background: #182235;
                    color: #c8d7ed;
                    border-color: #50627d;
                }
                QPushButton#handModeButton:hover {
                    background: #20385f;
                    border-color: #7199d4;
                    color: #9cc0ff;
                }
                QPushButton#handModeButton:checked {
                    background: #20385f;
                    border-color: #7199d4;
                    color: #9cc0ff;
                }
                QLabel#brandIcon {
                    background: #202c40;
                    border-color: #38485f;
                }
                QLabel#appTitle, QLabel#pageTitle, QLabel#panelTitle,
                QLabel#cardTitle, QLabel#controlStepTitle, QLabel#statusText {
                    color: #edf3fa;
                }
                QLabel#runtimeModeLabel {
                    color: #aab7c9;
                }
                QLabel#runtimeModeStatus {
                    color: #70dca5;
                }
                QLabel#runtimeModeStatus[mode="simulation"] {
                    color: #f2bd72;
                }
                QLabel#platformLabel, QLabel#sideFooter, QLabel#pageSubtitle,
                QLabel#panelCopy, QLabel#cardCopy, QLabel#controlStepCopy,
                QCheckBox, QLabel#deploymentEyebrow, QLabel#deploymentCardFlag,
                QLabel#deploymentCardCopy {
                    color: #9eacc0;
                }
                QLabel#deploymentCardTitle {
                    color: #edf3fa;
                }
                QComboBox {
                    color: #d9e3ef;
                    background: #111a29;
                    border-color: #3a4a61;
                }
                QLabel#deploymentStatus {
                    color: #70dca5;
                }
                QLabel#workspaceLabel {
                    color: #8290a5;
                }
                QLabel#avatar {
                    background: #29364b;
                    color: #c9d7ea;
                }
                QPushButton#navButton {
                    color: #aab7c9;
                }
                QPushButton#navButton:hover {
                    background: #202c40;
                }
                QPushButton#navButton:checked {
                    background: #20385f;
                    color: #8eb5ff;
                }
                QToolButton#sidebarToggle {
                    color: #c9d7ea;
                    border-color: #3a4a61;
                }
                QToolButton#sidebarToggle:hover {
                    background: #202c40;
                }
                QStackedWidget#pageStack, QScrollArea#pageScroll,
                QScrollArea#pageScroll > QWidget > QWidget {
                    background: #111827;
                }
                QLabel#stepNumber {
                    background: #233c65;
                    color: #a8c6ff;
                }
                QPushButton, QToolButton#themeToggleButton, QToolButton#rosDomainButton {
                    background: #202c40;
                    color: #d9e3ef;
                    border-color: #3a4a61;
                }
                QPushButton#runtimeModeRealButton,
                QPushButton#runtimeModeSimulationButton {
                    background: #202c40;
                    color: #d9e3ef;
                    border-color: #3a4a61;
                }
                QPushButton#runtimeModeRealButton:checked,
                QPushButton#runtimeModeSimulationButton:checked {
                    background: #3574e8;
                    color: #ffffff;
                    border-color: #3574e8;
                }
                QPushButton:hover, QToolButton#themeToggleButton:hover, QToolButton#rosDomainButton:hover {
                    background: #29374d;
                }
                QPushButton:disabled, QToolButton:disabled {
                    color: #657287;
                    background: #192233;
                    border-color: #2b374a;
                }
                QPushButton[variant="primary"] {
                    background: #3574e8;
                    border-color: #3574e8;
                    color: #ffffff;
                }
                QPushButton[variant="primary"]:hover {
                    background: #2866d5;
                }
                QPushButton[variant="danger"], QToolButton[variant="danger"] {
                    background: #46282f;
                    color: #ffb4b4;
                    border-color: #69404a;
                }
                QPushButton[variant="text"] {
                    background: transparent;
                    color: #9eb0c7;
                    border: none;
                }
                QScrollBar:vertical {
                    background: #182235;
                }
                QScrollBar::handle:vertical {
                    background: #53627a;
                }
            """
        stylesheet += workflow_styles(self.theme_manager.current_theme == 'night')
        self.setStyleSheet(stylesheet)
        placeholder_palette_role = QPalette.ColorRole.PlaceholderText
        for log_view in self.findChildren(QTextEdit):
            if log_view.property('standardLogView'):
                palette = log_view.palette()
                palette.setColor(placeholder_palette_role, QColor('#a9b8cc'))
                log_view.setPalette(palette)
        self._update_theme_button()
        if self.motor_manager_adapter is not None:
            self.motor_manager_adapter.set_theme(self.theme_manager.current_theme)

    def _toggle_theme(self):
        self.theme_manager.toggle()
        self._apply_theme()

    def _update_theme_button(self):
        switching_to_night = self.theme_manager.current_theme == 'day'
        self.btn_theme.setIcon(QIcon())
        self.btn_theme.setText('☾' if switching_to_night else '☀')
        self.btn_theme.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_theme.setToolTip(
            '切换到夜间模式' if switching_to_night else '切换到日间模式'
        )

    def _load_ros_domain_id(self) -> int:
        saved = self.settings.value(ROS_DOMAIN_ID_SETTING_KEY, None)
        raw_value = saved if saved not in (None, '') else os.environ.get('ROS_DOMAIN_ID', 0)
        try:
            return _parse_ros_domain_id(raw_value)
        except ValueError:
            return ROS_DOMAIN_ID_MIN

    def _refresh_ros_domain_button(self):
        self.btn_ros_domain.setText(f'Domain ID: {self.ros_domain_id}')
        self.btn_ros_domain.setToolTip('当前 ROS_DOMAIN_ID；点击修改')

    def _set_ros_domain_id(self, value) -> int:
        parsed = _parse_ros_domain_id(value)
        self.ros_domain_id = parsed
        self._camera_preview_bridge.set_domain_id(parsed)
        self._sensor_rate_bridge.set_domain_id(parsed)
        self.settings.setValue(ROS_DOMAIN_ID_SETTING_KEY, parsed)
        self.settings.sync()
        self._refresh_ros_domain_button()
        if any(self._process_is_running(process) for process in (
            self._proc_bringup,
            self._proc_battery,
            self._proc_vr,
            self._proc_video,
            self._proc_camera_ros,
            self._proc_lidar,
            self._proc_fast_lio,
            self._proc_tactile,
            self._proc_data_collection,
        )):
            self._log(
                f'ROS_DOMAIN_ID 已设置为 {parsed}；已运行的 ROS 节点仍使用旧值，请重启相关节点'
            )
        return parsed

    def _on_set_ros_domain_id(self):
        value, accepted = QInputDialog.getInt(
            self,
            '设置 ROS Domain ID',
            'ROS_DOMAIN_ID（0-232）：',
            self.ros_domain_id,
            ROS_DOMAIN_ID_MIN,
            ROS_DOMAIN_ID_MAX,
            1,
        )
        if accepted:
            self._set_ros_domain_id(value)

    def _ros_process_environment(self):
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('ROS_DOMAIN_ID', str(self.ros_domain_id))
        return environment

    def _ros_subprocess_environment(self):
        environment = os.environ.copy()
        environment['ROS_DOMAIN_ID'] = str(self.ros_domain_id)
        return environment

    def _build_control_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName('controlPage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 24, 28, 28)
        root.setSpacing(18)

        title = QLabel('整机控制')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        subtitle = QLabel('按启动顺序完成 CAN、执行器检查，再启动整机控制。')
        subtitle.setObjectName('pageSubtitle')
        root.addWidget(title)
        root.addWidget(subtitle)

        self.simulation_control_panel = self._build_simulation_control_panel()
        root.addWidget(self.simulation_control_panel, 1)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.control_splitter = splitter
        self._control_layout_vertical = False
        root.addWidget(splitter, 1)

        workflow = QFrame()
        workflow.setObjectName('controlWorkflow')
        workflow.setMinimumWidth(430)
        workflow_layout = QVBoxLayout(workflow)
        workflow_layout.setContentsMargins(0, 0, 0, 0)
        workflow_layout.setSpacing(0)

        workflow_header = QFrame()
        workflow_header.setObjectName('panelHeader')
        workflow_header_layout = QHBoxLayout(workflow_header)
        workflow_header_layout.setContentsMargins(20, 17, 20, 16)
        workflow_header_layout.setSpacing(12)
        workflow_title_layout = QVBoxLayout()
        workflow_title_layout.setContentsMargins(0, 0, 0, 0)
        workflow_title_layout.setSpacing(5)
        workflow_title = QLabel('整机控制')
        workflow_title.setObjectName('panelTitle')
        workflow_title.setFont(QFont('Sans', 15, QFont.Bold))
        workflow_copy = QLabel('按顺序准备底层接口、执行器和控制器')
        workflow_copy.setObjectName('panelCopy')
        workflow_title_layout.addWidget(workflow_title)
        workflow_title_layout.addWidget(workflow_copy)
        workflow_header_layout.addLayout(workflow_title_layout)
        workflow_header_layout.addStretch(1)
        workflow_layout.addWidget(workflow_header)

        self.dot_can = StatusDot()
        self.btn_enable_can = self._button('启用全部 CAN', 'primary')
        self.btn_enable_can.clicked.connect(self._on_enable_can)
        self.btn_disable_can = self._button('禁用全部', 'danger')
        self.btn_disable_can.clicked.connect(self._on_disable_can)
        workflow_layout.addWidget(self._build_control_step(
            '1', 'CAN 总线', '先启用并确认 can0–can5 接口', self.dot_can,
            (self.btn_enable_can, self.btn_disable_can),
            {'idle': '待启动', 'running': '通道在线', 'error': '接口异常'},
        ))

        self.dot_status = StatusDot()
        self.btn_status = self._button('检查全部状态', 'secondary')
        self.btn_status.clicked.connect(self._on_check_status)
        workflow_layout.addWidget(self._build_control_step(
            '2', '电机状态', '检查全部控制器、节点和电机反馈', self.dot_status,
            (self.btn_status,),
            {'idle': '待检查', 'running': '检查中', 'error': '状态异常'},
        ))

        self.dot_bringup = StatusDot()
        self.btn_bringup_start = self._button('启动整机控制', 'primary')
        self.btn_bringup_start.clicked.connect(self._on_start_bringup)
        self.btn_hand_mode = self._button('夹爪', 'secondary')
        self.btn_hand_mode.setObjectName('handModeButton')
        self.btn_hand_mode.setCheckable(True)
        self.btn_hand_mode.setToolTip('切换为灵巧手模式')
        self.btn_hand_mode.toggled.connect(self._on_hand_mode_toggled)
        workflow_header_layout.addWidget(self.btn_hand_mode, 0, Qt.AlignTop)
        self.btn_bringup_stop = self._button('停止整机', 'danger')
        self.btn_bringup_stop.setEnabled(False)
        self.btn_bringup_stop.clicked.connect(self._on_stop_bringup)
        self.btn_bringup_vr_start = self._button('启动整机+VR控制', 'primary')
        self.btn_bringup_vr_start.setToolTip('启动整机控制和 VR 操作；不包含相机图传')
        self.btn_bringup_vr_start.clicked.connect(self._on_start_bringup_vr)
        self.btn_bringup_vr_stop = self._button('停止整机+VR控制', 'danger')
        self.btn_bringup_vr_stop.setEnabled(False)
        self.btn_bringup_vr_stop.clicked.connect(self._on_stop_bringup_vr)
        workflow_layout.addWidget(self._build_control_step(
            '3', '启动整机控制', '加载全部控制器并进入可操作状态', self.dot_bringup,
            (
                self.btn_bringup_start,
                self.btn_bringup_stop,
                self.btn_bringup_vr_start,
                self.btn_bringup_vr_stop,
            ),
            {'idle': '待启动', 'running': '运行中', 'error': '启动异常'},
            primary=True,
        ))
        # Keep the workflow card at its content height; spare column space
        # belongs below the cards so the VR panel stays directly underneath.

        left_column = QFrame()
        left_column.setObjectName('controlLeftColumn')
        left_column.setMinimumWidth(430)
        left_column_layout = QVBoxLayout(left_column)
        left_column_layout.setContentsMargins(0, 0, 0, 0)
        left_column_layout.setSpacing(12)
        left_column_layout.addWidget(workflow)

        right_column = QFrame()
        right_column.setObjectName('controlRightColumn')
        right_column.setMinimumWidth(280)
        right_column_layout = QVBoxLayout(right_column)
        right_column_layout.setContentsMargins(0, 0, 0, 0)
        right_column_layout.setSpacing(0)

        vr_card = QFrame()
        vr_card.setObjectName('vrCard')
        vr_layout = QVBoxLayout(vr_card)
        vr_layout.setContentsMargins(18, 17, 18, 18)
        vr_layout.setSpacing(9)
        vr_kicker = QLabel('OPENXR')
        vr_kicker.setObjectName('kicker')
        vr_title = QLabel('VR 遥操作')
        vr_title.setObjectName('cardTitle')
        vr_copy = QLabel('控制双臂、头部、升降台与可选底盘。')
        vr_copy.setObjectName('cardCopy')
        vr_copy.setWordWrap(True)
        self.dot_vr = StatusDot()
        vr_status_row = QHBoxLayout()
        vr_status = QLabel()
        vr_status.setObjectName('statusText')
        self.dot_vr.bind_status_label(vr_status, {
            'idle': '设备待启动',
            'running': '运行中',
            'error': '连接异常',
        })
        vr_status_row.addWidget(self.dot_vr)
        vr_status_row.addWidget(vr_status)
        vr_status_row.addStretch(1)
        self.chk_vr_chassis = QCheckBox('VR 控制底盘速度')
        self.chk_vr_chassis.setChecked(True)
        self.chk_vr_chassis.setToolTip('勾选后使用 VR 发来的底盘线速度/角速度上限')
        self.btn_vr_start = self._button('启动 VR', 'primary')
        self.btn_vr_start.clicked.connect(self._on_start_vr)
        self.btn_vr_stop = self._button('停止', 'secondary')
        self.btn_vr_stop.setEnabled(False)
        self.btn_vr_stop.clicked.connect(self._on_stop_vr)
        btn_video_settings = self._button('图传设置', 'secondary')
        btn_video_settings.setObjectName('videoSettingsButton')
        btn_video_settings.clicked.connect(lambda: self._set_page(PAGE_SENSORS))
        vr_actions = QHBoxLayout()
        vr_actions.addWidget(self.btn_vr_start)
        vr_actions.addWidget(self.btn_vr_stop)
        vr_actions.addWidget(btn_video_settings)
        vr_actions.addStretch(1)
        vr_layout.addWidget(vr_kicker)
        vr_layout.addWidget(vr_title)
        vr_layout.addWidget(vr_copy)
        vr_layout.addLayout(vr_status_row)
        vr_layout.addWidget(self.chk_vr_chassis)
        vr_layout.addLayout(vr_actions)
        left_column_layout.addWidget(vr_card)

        left_column_layout.addStretch(1)
        self._control_left_layout = left_column_layout
        self._control_left_stretch_item = left_column_layout.takeAt(
            left_column_layout.count() - 1
        )
        left_column_layout.addItem(self._control_left_stretch_item)
        self._control_left_stretch_added = True

        self.btn_control_layout = QToolButton()
        self.btn_control_layout.setObjectName('controlLayoutToggle')
        self.btn_control_layout.setFixedSize(34, 30)
        self.btn_control_layout.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.btn_control_layout.clicked.connect(self._toggle_control_layout)
        log_card, self.log_view, _ = self._build_log_panel(
            '运行诊断', 'runtimeLogCard', 'runtimeLog',
            '整机控制与运行诊断输出将在这里显示。',
            title_name='logTitle', extra_header_widget=self.btn_control_layout,
        )
        right_column_layout.addWidget(log_card, 1)
        splitter.addWidget(left_column)
        splitter.addWidget(right_column)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        self._apply_control_layout(False)
        return page

    def _build_simulation_control_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName('simulationControlPanel')
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        heading = QFrame()
        heading_layout = QVBoxLayout(heading)
        heading_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.setSpacing(4)
        title = QLabel('Isaac Sim 仿真控制')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 19, QFont.Bold))
        hint = QLabel(
            '仿真独立运行于本机或 GPU 工作站；SSH 无窗口运行时也需要可访问的 '
            'DISPLAY/Xauthority 来启用 RTX 传感器。'
        )
        hint.setObjectName('pageSubtitle')
        hint.setWordWrap(True)
        heading_layout.addWidget(title)
        heading_layout.addWidget(hint)
        root.addWidget(heading)

        connection = QGroupBox('1 · 运行目标与 SSH')
        connection.setObjectName('simulationConnectionCard')
        connection_form = QFormLayout(connection)
        self.simulation_target_combo = QComboBox()
        self.simulation_target_combo.setObjectName('simulationTarget')
        for target_id, target in SIMULATION_TARGETS.items():
            self.simulation_target_combo.addItem(target['name'], target_id)
        saved_target = self.settings.value('simulation/target', 'local', type=str)
        target_index = self.simulation_target_combo.findData(saved_target)
        self.simulation_target_combo.setCurrentIndex(max(0, target_index))
        self._active_simulation_target_id = self.simulation_target_combo.currentData()
        self.simulation_host_edit = QLineEdit()
        self.simulation_host_edit.setObjectName('simulationHost')
        self.simulation_host_edit.setPlaceholderText('例如 100.100.2.20')
        self.simulation_user_edit = QLineEdit()
        self.simulation_user_edit.setObjectName('simulationUser')
        self.simulation_port_spin = QSpinBox()
        self.simulation_port_spin.setObjectName('simulationPort')
        self.simulation_port_spin.setRange(1, 65535)
        self.simulation_port_spin.setValue(22)
        self.simulation_key_edit = QLineEdit()
        self.simulation_key_edit.setObjectName('simulationKeyPath')
        self.simulation_key_edit.setPlaceholderText('可留空，使用本机 ssh-agent')
        connection_form.addRow('目标', self.simulation_target_combo)
        connection_form.addRow('主机地址', self.simulation_host_edit)
        connection_form.addRow('SSH 用户', self.simulation_user_edit)
        connection_form.addRow('SSH 端口', self.simulation_port_spin)
        connection_form.addRow('私钥路径（可选）', self.simulation_key_edit)
        root.addWidget(connection)

        paths = QGroupBox('2 · 软件路径（在所选运行目标上）')
        paths.setObjectName('simulationPathsCard')
        paths_form = QFormLayout(paths)
        self.sim_ros_setup_edit = QLineEdit('/opt/ros/humble/setup.bash')
        self.sim_ros_setup_edit.setObjectName('simulationRosSetup')
        self.sim_underlay_edit = QLineEdit()
        self.sim_underlay_edit.setObjectName('simulationUnderlaySetup')
        self.sim_underlay_edit.setPlaceholderText('/绝对路径/OpenFleX工作空间/install/setup.bash')
        self.sim_repo_edit = QLineEdit()
        self.sim_repo_edit.setObjectName('simulationRepoRoot')
        self.sim_repo_edit.setPlaceholderText('/绝对路径/isaacsim_robot')
        self.sim_isaac_edit = QLineEdit()
        self.sim_isaac_edit.setObjectName('simulationIsaacPath')
        self.sim_isaac_edit.setPlaceholderText('/绝对路径/isaacsim-6.0')
        self.sim_vla_workspace_edit = QLineEdit()
        self.sim_vla_workspace_edit.setObjectName('simulationVlaWorkspace')
        self.sim_vla_workspace_edit.setPlaceholderText('/绝对路径/openflex_all/openflex_ws')
        self.sim_lerobot_python_edit = QLineEdit()
        self.sim_lerobot_python_edit.setObjectName('simulationLeRobotPython')
        self.sim_lerobot_python_edit.setPlaceholderText('/绝对路径/conda/envs/lerobot/bin/python')
        self.sim_dataset_root_edit = QLineEdit()
        self.sim_dataset_root_edit.setObjectName('simulationDatasetRoot')
        self.sim_dataset_root_edit.setPlaceholderText('/绝对路径/可用空间充足的数据目录')
        paths_form.addRow('ROS 2 环境', self.sim_ros_setup_edit)
        paths_form.addRow('OpenFleX underlay', self.sim_underlay_edit)
        paths_form.addRow('仿真仓库', self.sim_repo_edit)
        paths_form.addRow('Isaac Sim 安装目录', self.sim_isaac_edit)
        paths_form.addRow('VLA / LeRobot 工作区', self.sim_vla_workspace_edit)
        paths_form.addRow('LeRobot Python', self.sim_lerobot_python_edit)
        paths_form.addRow('仿真数据保存目录', self.sim_dataset_root_edit)
        root.addWidget(paths)

        options = QGroupBox('仿真核心参数')
        options.setObjectName('simulationOptionsCard')
        options_form = QFormLayout(options)
        self.sim_domain_spin = QSpinBox()
        self.sim_domain_spin.setObjectName('simulationDomainId')
        self.sim_domain_spin.setRange(0, 232)
        self.sim_domain_spin.setValue(49)
        self.sim_render_spin = QSpinBox()
        self.sim_render_spin.setObjectName('simulationRenderHz')
        self.sim_render_spin.setRange(1, 120)
        self.sim_render_spin.setValue(30)
        self.sim_physics_spin = QSpinBox()
        self.sim_physics_spin.setObjectName('simulationPhysicsHz')
        self.sim_physics_spin.setRange(1, 500)
        self.sim_physics_spin.setValue(120)
        self.sim_headless_check = QCheckBox('无界面运行（适合 SSH/后台工作站）')
        self.sim_headless_check.setObjectName('simulationHeadless')
        self.sim_headless_check.setChecked(True)
        self.sim_display_edit = QLineEdit(':0')
        self.sim_display_edit.setObjectName('simulationDisplay')
        self.sim_display_edit.setPlaceholderText(':0')
        options_form.addRow('ROS Domain ID', self.sim_domain_spin)
        options_form.addRow('渲染频率（Hz）', self.sim_render_spin)
        options_form.addRow('物理频率（Hz）', self.sim_physics_spin)
        options_form.addRow('显示模式', self.sim_headless_check)
        options_form.addRow('DISPLAY（远程 RTX/有窗口时）', self.sim_display_edit)
        root.addWidget(options)

        launch_card = QGroupBox('3 · 启动仿真核心与机器人')
        launch_card.setObjectName('simulationLaunchCard')
        launch_layout = QVBoxLayout(launch_card)
        action_row = QHBoxLayout()
        self.simulation_status_label = QLabel('请填写运行目标路径，然后执行运行前检查。')
        self.simulation_status_label.setObjectName('simulationStatus')
        self.simulation_status_label.setWordWrap(True)
        self.btn_simulation_preflight = self._button('检查仿真环境', 'secondary')
        self.btn_simulation_preflight.setObjectName('simulationPreflightButton')
        self.btn_simulation_preflight.clicked.connect(self._on_simulation_preflight)
        self.btn_simulation_start = self._button('启动 Isaac Sim', 'primary')
        self.btn_simulation_start.setObjectName('simulationStartButton')
        self.btn_simulation_start.setEnabled(False)
        self.btn_simulation_start.clicked.connect(self._on_simulation_start)
        self.btn_simulation_stop = self._button('停止仿真', 'danger')
        self.btn_simulation_stop.setObjectName('simulationStopButton')
        self.btn_simulation_stop.setEnabled(False)
        self.btn_simulation_stop.clicked.connect(self._on_simulation_stop)
        action_row.addWidget(self.simulation_status_label, 1)
        action_row.addWidget(self.btn_simulation_preflight)
        action_row.addWidget(self.btn_simulation_start)
        action_row.addWidget(self.btn_simulation_stop)
        launch_layout.addLayout(action_row)
        root.addWidget(launch_card)

        control_card = QGroupBox('仿真机器人控制')
        control_card.setObjectName('simulationRobotControlCard')
        control_layout = QVBoxLayout(control_card)
        control_layout.setSpacing(8)
        control_actions = QHBoxLayout()
        self.simulation_vr_status = QLabel('启动仿真后可连接 VR 遥操作。')
        self.simulation_vr_status.setObjectName('simulationVrStatus')
        self.simulation_vr_status.setWordWrap(True)
        control_actions.addWidget(self.simulation_vr_status, 1)
        self.btn_simulation_vr_start = self._button('启动仿真 VR 遥操作', 'primary')
        self.btn_simulation_vr_start.setObjectName('simulationVrStartButton')
        self.btn_simulation_vr_start.setEnabled(False)
        self.btn_simulation_vr_start.clicked.connect(self._on_simulation_vr_start)
        control_actions.addWidget(self.btn_simulation_vr_start)
        self.btn_simulation_vr_stop = self._button('停止 VR 遥操作', 'danger')
        self.btn_simulation_vr_stop.setObjectName('simulationVrStopButton')
        self.btn_simulation_vr_stop.setEnabled(False)
        self.btn_simulation_vr_stop.clicked.connect(self._on_simulation_vr_stop)
        control_actions.addWidget(self.btn_simulation_vr_stop)
        control_layout.addLayout(control_actions)
        self.simulation_vr_setup_hint = QLabel(
            '头显端：打开 Pico 控制应用，将“ROS PC IP Address”设置为启动日志中与 Pico 同一局域网、可互通的 IPv4；'
            '遥操作桥接使用 UDP 5100。仅 SSH/Tailscale 可达的地址不一定能被头显访问。'
        )
        self.simulation_vr_setup_hint.setObjectName('simulationVrSetupHint')
        self.simulation_vr_setup_hint.setWordWrap(True)
        self.simulation_vr_setup_hint.setStyleSheet('color: #708096;')
        control_layout.addWidget(self.simulation_vr_setup_hint)
        root.addWidget(control_card)

        log_panel, self.simulation_log_view, _ = self._build_log_panel(
            '仿真运行日志', 'simulationLogCard', 'simulationLog',
            '环境检查、Isaac Sim 与 ROS 2 启动输出将在这里显示。',
        )
        root.addWidget(log_panel, 1)

        self._load_simulation_profile(self.simulation_target_combo.currentData())
        self.simulation_target_combo.currentIndexChanged.connect(
            self._on_simulation_target_changed
        )
        for edit in (
            self.simulation_host_edit, self.simulation_user_edit,
            self.simulation_key_edit, self.sim_ros_setup_edit,
            self.sim_underlay_edit, self.sim_repo_edit, self.sim_isaac_edit,
            self.sim_vla_workspace_edit, self.sim_lerobot_python_edit,
            self.sim_dataset_root_edit, self.sim_display_edit,
        ):
            edit.editingFinished.connect(self._on_simulation_config_changed)
        for spin in (
            self.simulation_port_spin, self.sim_domain_spin,
            self.sim_render_spin, self.sim_physics_spin,
        ):
            spin.valueChanged.connect(self._on_simulation_config_changed)
        self.sim_headless_check.toggled.connect(self._on_simulation_config_changed)
        return panel

    def _simulation_profile_key(self, target_id: str) -> str:
        return f'simulation/profiles/{target_id}'

    def _load_simulation_profile(self, target_id: str):
        target = SIMULATION_TARGETS.get(target_id, SIMULATION_TARGETS['local'])
        if target['local']:
            vla_workspace_default = _WORKSPACE_DIR
            lerobot_python_default = os.path.expanduser('~/miniconda3/envs/lerobot/bin/python')
            dataset_root_default = os.path.join(_WORKSPACE_DIR, 'datasets', 'lerobot')
        else:
            vla_workspace_default = target.get('vla_workspace', '')
            lerobot_python_default = target.get('lerobot_python', '')
            dataset_root_default = target.get('dataset_root', '')
        values = {
            'host': target['host'],
            'user': target['user'],
            'port': 22,
            'key_path': '',
            'ros_setup': '/opt/ros/humble/setup.bash',
            'underlay_setup': target.get('underlay_setup', '') or (
                os.path.join(_WORKSPACE_DIR, 'install', 'setup.bash')
                if target['local'] else ''
            ),
            'repo_root': target.get('repo_root', ''),
            'isaac_path': (
                os.path.expanduser('~/isaacsim-6.0') if target['local']
                else '/home/1024201092WYH/isaacsim-6.0'
            ),
            'vla_workspace': vla_workspace_default,
            'lerobot_python': lerobot_python_default,
            'dataset_root': dataset_root_default,
            'ros_domain_id': 49,
            'headless': True,
            'render_hz': 30,
            'physics_hz': 120,
            'display': ':0',
        }
        saved = self.settings.value(self._simulation_profile_key(target_id), '', type=str)
        if saved:
            try:
                stored = json.loads(saved)
                if isinstance(stored, dict):
                    values.update(stored)
            except (TypeError, json.JSONDecodeError):
                pass
        for path_key in (
            'underlay_setup', 'repo_root', 'vla_workspace',
            'lerobot_python', 'dataset_root',
        ):
            if not str(values[path_key]).strip():
                values[path_key] = {
                    'underlay_setup': target.get('underlay_setup', '') or (
                        os.path.join(_WORKSPACE_DIR, 'install', 'setup.bash')
                        if target['local'] else ''
                    ),
                    'repo_root': target.get('repo_root', ''),
                    'vla_workspace': vla_workspace_default,
                    'lerobot_python': lerobot_python_default,
                    'dataset_root': dataset_root_default,
                }[path_key]
        self.simulation_host_edit.setText(str(values['host']))
        self.simulation_user_edit.setText(str(values['user']))
        self.simulation_port_spin.setValue(self._bounded_int(values['port'], 22, 1, 65535))
        self.simulation_key_edit.setText(str(values['key_path']))
        self.sim_ros_setup_edit.setText(str(values['ros_setup']))
        self.sim_underlay_edit.setText(str(values['underlay_setup']))
        self.sim_repo_edit.setText(str(values['repo_root']))
        self.sim_isaac_edit.setText(str(values['isaac_path']))
        self.sim_vla_workspace_edit.setText(str(values['vla_workspace']))
        self.sim_lerobot_python_edit.setText(str(values['lerobot_python']))
        self.sim_dataset_root_edit.setText(str(values['dataset_root']))
        self.sim_domain_spin.setValue(self._bounded_int(values['ros_domain_id'], 49, 0, 232))
        self.sim_headless_check.setChecked(bool(values['headless']))
        self.sim_render_spin.setValue(self._bounded_int(values['render_hz'], 30, 1, 120))
        self.sim_physics_spin.setValue(self._bounded_int(values['physics_hz'], 120, 1, 500))
        self.sim_display_edit.setText(str(values['display']))
        remote = not target['local']
        for widget in (
            self.simulation_host_edit, self.simulation_user_edit,
            self.simulation_port_spin, self.simulation_key_edit,
        ):
            widget.setEnabled(remote)
        self._isaacsim_preflight_passed = False
        self.btn_simulation_start.setEnabled(False)

    def _save_simulation_profile(self, target_id: str | None = None):
        target_id = target_id or getattr(
            self, '_active_simulation_target_id', self.simulation_target_combo.currentData()
        )
        if target_id not in SIMULATION_TARGETS:
            return
        values = {
            'host': self.simulation_host_edit.text().strip(),
            'user': self.simulation_user_edit.text().strip(),
            'port': self.simulation_port_spin.value(),
            'key_path': self.simulation_key_edit.text().strip(),
            'ros_setup': self.sim_ros_setup_edit.text().strip(),
            'underlay_setup': self.sim_underlay_edit.text().strip(),
            'repo_root': self.sim_repo_edit.text().strip(),
            'isaac_path': self.sim_isaac_edit.text().strip(),
            'vla_workspace': self.sim_vla_workspace_edit.text().strip(),
            'lerobot_python': self.sim_lerobot_python_edit.text().strip(),
            'dataset_root': self.sim_dataset_root_edit.text().strip(),
            'ros_domain_id': self.sim_domain_spin.value(),
            'headless': self.sim_headless_check.isChecked(),
            'render_hz': self.sim_render_spin.value(),
            'physics_hz': self.sim_physics_spin.value(),
            'display': self.sim_display_edit.text().strip(),
        }
        self.settings.setValue(self._simulation_profile_key(target_id), json.dumps(values))
        self.settings.setValue('simulation/target', target_id)
        self.settings.sync()

    def _simulation_config(self) -> IsaacSimConfig:
        ros_setup = os.path.expanduser(self.sim_ros_setup_edit.text().strip())
        underlay_setup = os.path.expanduser(self.sim_underlay_edit.text().strip())
        repo_root = os.path.expanduser(self.sim_repo_edit.text().strip())
        isaac_path = os.path.expanduser(self.sim_isaac_edit.text().strip())
        return IsaacSimConfig(
            target_id=self.simulation_target_combo.currentData(),
            host=self.simulation_host_edit.text().strip(),
            user=self.simulation_user_edit.text().strip(),
            port=self.simulation_port_spin.value(),
            key_path=self.simulation_key_edit.text().strip(),
            ros_setup=ros_setup,
            underlay_setup=underlay_setup,
            repo_root=repo_root,
            isaac_path=isaac_path,
            ros_domain_id=self.sim_domain_spin.value(),
            # Keep the core launch sensor-free. Sensor prims, render products,
            # and ROS graphs are created later from the Sensors page.
            sensor_profile='none',
            headless=self.sim_headless_check.isChecked(),
            render_hz=self.sim_render_spin.value(),
            physics_hz=self.sim_physics_spin.value(),
            display=self.sim_display_edit.text().strip(),
            sensor_control_port=8086,
        )

    def _simulation_task_config(self) -> SimulationTaskConfig:
        return SimulationTaskConfig(
            simulation=self._simulation_config(),
            vla_workspace=self.sim_vla_workspace_edit.text().strip(),
            lerobot_python=self.sim_lerobot_python_edit.text().strip(),
            dataset_root=self.sim_dataset_root_edit.text().strip(),
        )

    def _inference_task_config(self) -> SimulationTaskConfig:
        """Use the inference page's output directory for the active task."""
        config = self._simulation_task_config()
        output_root = os.path.expanduser(self.inference_output_edit.text().strip())
        if not output_root:
            raise ValueError('评估数据保存目录不能为空')
        return replace(config, dataset_root=output_root)

    def _on_simulation_target_changed(self, _index: int):
        next_target_id = self.simulation_target_combo.currentData()
        self._save_simulation_profile(self._active_simulation_target_id)
        self._active_simulation_target_id = next_target_id
        self.settings.setValue('simulation/target', next_target_id)
        self._load_simulation_profile(next_target_id)
        self._refresh_training_server_combo()
        self._update_data_output_preview()
        self.simulation_status_label.setText('目标已切换；请先运行环境检查。')
        self._refresh_simulation_sensor_controls()
        self._sync_preview_bridge()

    def _on_simulation_config_changed(self, *_args):
        self._isaacsim_preflight_passed = False
        if hasattr(self, 'btn_simulation_start'):
            self.btn_simulation_start.setEnabled(False)
        if hasattr(self, 'simulation_target_combo'):
            self._save_simulation_profile()
        self._simulation_record_preflight_passed = False
        self._simulation_inference_preflight_passed = False
        if hasattr(self, 'training_server_combo'):
            self._refresh_training_server_combo()
        if hasattr(self, 'data_output_preview'):
            self._update_data_output_preview()
        if hasattr(self, 'btn_inference_start'):
            self._refresh_simulation_task_buttons()
        if hasattr(self, 'simulation_status_label'):
            self.simulation_status_label.setText('配置已更改，请重新运行环境检查。')

    def _on_simulation_preflight(self):
        self._save_simulation_profile()
        try:
            self.isaacsim_runner.check(self._simulation_config())
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'环境检查未启动：{exc}')
            self.simulation_status_label.setText(f'配置有误：{exc}')

    def _on_simulation_start(self):
        if not self._isaacsim_preflight_passed:
            self._append_simulation_log('请先通过运行前环境检查。')
            return
        self._save_simulation_profile()
        try:
            self.isaacsim_runner.start(self._simulation_config())
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'仿真未启动：{exc}')
            self.simulation_status_label.setText(f'启动失败：{exc}')

    def _append_simulation_log(self, text: str):
        self.simulation_log_view.append(text)
        self.simulation_log_view.moveCursor(QTextCursor.End)

    def _on_isaacsim_output(self, text: str):
        for line in text.splitlines():
            self._append_simulation_log(line)

    def _on_isaacsim_state_changed(self, state: str):
        status = {
            'checking': '正在检查 ROS 2、工作空间和 Isaac Sim…',
            'ready': '环境检查通过，可以启动仿真。',
            'starting': 'Isaac Sim 与 ROS 2 正在启动…',
            'running': '仿真核心运行中；可按需创建传感器，再启动遥操作、采集或推理。',
            'stopping': '正在停止仿真进程…',
            'idle': '仿真已停止。',
            'error': '仿真流程异常，请查看运行日志。',
        }
        if hasattr(self, 'simulation_status_label'):
            self.simulation_status_label.setText(status.get(state, state))
        if hasattr(self, 'btn_simulation_preflight'):
            running = self.isaacsim_runner.is_running
            self.btn_simulation_preflight.setEnabled(not running)
            self.btn_simulation_start.setEnabled(
                self._isaacsim_preflight_passed and not running
            )
            self.btn_simulation_stop.setEnabled(
                running and getattr(self.isaacsim_runner, 'operation', 'launch') != 'preflight'
            )
        if self.runtime_mode == 'simulation' and hasattr(self, 'runtime_mode_status'):
            mode_status = {
                'checking': '正在检查仿真 · 真机已锁定',
                'ready': '仿真环境就绪 · 真机已锁定',
                'starting': '仿真启动中 · 真机已锁定',
                'running': '仿真运行中 · 真机已锁定',
                'stopping': '仿真停止中 · 真机已锁定',
                'idle': '仿真未启动 · 真机已锁定',
                'error': '仿真异常 · 真机已锁定',
            }
            self.runtime_mode_status.setText(mode_status.get(state, '仿真未启动 · 真机已锁定'))
        if hasattr(self, 'sim_sensor_core_status'):
            if state in {'idle', 'error'}:
                self._simulation_sensor_ready = False
                self._simulation_sensor_states.clear()
                self._simulation_sensor_cleanup_required.clear()
                for preview in getattr(self, 'sim_sensor_preview_checks', {}).values():
                    blocker = QSignalBlocker(preview)
                    preview.setChecked(False)
                    del blocker
                self.sim_sensor_core_status.setText(
                    '仿真已停止。启动核心后，可在此动态创建传感器。'
                    if state == 'idle' else '仿真核心异常；请先查看仿真运行日志。'
                )
            elif state == 'starting':
                self.sim_sensor_core_status.setText('仿真核心启动中，等待机器人和传感器控制接口…')
            elif state == 'running' and not self._simulation_sensor_ready:
                self.sim_sensor_core_status.setText('仿真进程运行中；正在等待机器人传感器控制接口就绪…')
            self._refresh_simulation_sensor_controls()
            if state in {'idle', 'error'}:
                self._sync_preview_bridge()
            if (
                state == 'running' and self.runtime_mode == 'simulation'
                and self.page_stack.currentIndex() == PAGE_SENSORS
            ):
                self._refresh_simulation_sensor_status()
        self._refresh_simulation_task_buttons()

    def _on_isaacsim_preflight_finished(self, passed: bool, code: int):
        self._isaacsim_preflight_passed = passed
        self.btn_simulation_preflight.setEnabled(True)
        self.btn_simulation_start.setEnabled(passed and not self.isaacsim_runner.is_running)
        if passed:
            self._append_simulation_log('环境检查通过。')
        else:
            self._append_simulation_log(f'环境检查失败（退出码 {code}），请按日志修正配置。')

    def _on_isaacsim_launch_finished(self, code: int):
        self.btn_simulation_stop.setEnabled(False)
        self.btn_simulation_preflight.setEnabled(True)
        self.btn_simulation_start.setEnabled(self._isaacsim_preflight_passed)
        self._simulation_record_preflight_passed = False
        self._simulation_inference_preflight_passed = False
        self._simulation_sensor_refresh_timer.stop()
        self._simulation_sensor_ready = False
        self._simulation_sensor_states.clear()
        self._simulation_sensor_cleanup_required.clear()
        for preview in getattr(self, 'sim_sensor_preview_checks', {}).values():
            blocker = QSignalBlocker(preview)
            preview.setChecked(False)
            del blocker
        self._sync_preview_bridge()
        self._refresh_simulation_sensor_controls()
        self._append_simulation_log(
            '仿真进程已退出。' if code == 0 else f'仿真进程异常退出（退出码 {code}）。'
        )
        for runner in self._simulation_task_runners():
            if runner.is_running:
                runner.stop()
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()

    def _simulation_task_runners(self):
        return (
            self.simulation_vr_runner,
            self.simulation_record_preflight_runner,
            self.simulation_record_runner,
            self.simulation_inference_preflight_runner,
            self.simulation_inference_runner,
            self.simulation_sensor_runner,
        )

    def _refresh_simulation_sensor_controls(self):
        if not hasattr(self, 'sim_sensor_controls'):
            return
        active = self.runtime_mode == 'simulation' and self._isaacsim_launch_is_active()
        task_busy = any(runner.is_running for runner in (
            self.simulation_record_preflight_runner,
            self.simulation_record_runner,
            self.simulation_inference_preflight_runner,
            self.simulation_inference_runner,
        ))
        available = active and self._simulation_sensor_ready and not task_busy
        request_busy = self.simulation_sensor_runner.is_running
        local_preview = self.simulation_target_combo.currentData() == 'local'
        for sensor_id, control in self.sim_sensor_controls.items():
            state = self._simulation_sensor_states.get(sensor_id, 'inactive')
            cleanup_required = sensor_id in self._simulation_sensor_cleanup_required
            control.setEnabled(
                available and not request_busy and state != 'unavailable'
            )
            control.setText(
                '销毁传感器' if state == 'active' else
                '重试清理' if cleanup_required else '创建传感器'
            )
            preview = self.sim_sensor_preview_checks.get(sensor_id)
            if preview is not None:
                if not local_preview and preview.isChecked():
                    blocker = QSignalBlocker(preview)
                    preview.setChecked(False)
                    del blocker
                preview.setEnabled(
                    available and not request_busy and state == 'active' and local_preview
                )
                preview.setToolTip(
                    '' if local_preview else
                    '远程仿真使用 ROS_LOCALHOST_ONLY 隔离；暂不支持跨主机实时预览。'
                )
        self.btn_simulation_sensor_refresh.setEnabled(active and not request_busy)

    def _refresh_simulation_sensor_status(self):
        if (
            self.runtime_mode != 'simulation'
            or not self._isaacsim_launch_is_active()
            or self.simulation_sensor_runner.is_running
        ):
            self._refresh_simulation_sensor_controls()
            return
        try:
            config = self._simulation_config()
            command = IsaacSimCommandBuilder.build_sensor_status(config)
            self._start_simulation_sensor_request('status', command)
        except (ValueError, RuntimeError, OSError) as exc:
            self.sim_sensor_core_status.setText(f'传感器状态检查失败：{exc}')
            self._append_simulation_log(f'传感器状态检查失败：{exc}')
        self._refresh_simulation_sensor_controls()

    def _on_simulation_sensor_action(self, sensor_id: str):
        state = self._simulation_sensor_states.get(sensor_id, 'inactive')
        action = (
            'destroy'
            if state == 'active' or sensor_id in self._simulation_sensor_cleanup_required
            else 'create'
        )
        if (
            not self._simulation_sensor_ready
            or not self._isaacsim_launch_is_active()
            or any(runner.is_running for runner in (
                self.simulation_record_preflight_runner,
                self.simulation_record_runner,
                self.simulation_inference_preflight_runner,
                self.simulation_inference_runner,
            ))
        ):
            self._refresh_simulation_sensor_controls()
            return
        # Sensor topology is part of the recording/inference preflight. Any
        # lifecycle mutation invalidates a previously passed topology check.
        self._simulation_record_preflight_passed = False
        self._simulation_inference_preflight_passed = False
        self._invalidate_data_preflight()
        try:
            command = IsaacSimCommandBuilder.build_sensor_lifecycle(
                self._simulation_config(), sensor_id, action
            )
            self._start_simulation_sensor_request(
                {'kind': 'lifecycle', 'sensor_id': sensor_id, 'action': action}, command
            )
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'传感器 {sensor_id} {action} 失败：{exc}')
        self._refresh_simulation_sensor_controls()

    def _start_simulation_sensor_request(self, operation, command):
        if self.simulation_sensor_runner.is_running:
            return
        self._simulation_sensor_operation = operation
        self._simulation_sensor_output = ''
        self.simulation_sensor_runner.start(self._simulation_task_config(), command)
        self._refresh_simulation_sensor_controls()
        self._refresh_simulation_task_buttons()

    def _on_simulation_sensor_output(self, text: str):
        self._simulation_sensor_output += text

    def _on_simulation_sensor_finished(self, code: int):
        operation = self._simulation_sensor_operation
        output = self._simulation_sensor_output.strip()
        self._simulation_sensor_operation = None
        self._simulation_sensor_output = ''
        if code != 0:
            if isinstance(operation, dict) and operation.get('kind') == 'lifecycle':
                self._append_simulation_log(
                    f"传感器 {operation['sensor_id']} {operation['action']} 失败（退出码 {code}）："
                    f"{output or '控制接口暂不可用'}"
                )
            elif isinstance(operation, dict) and operation.get('kind') == 'inference_prepare':
                self._inference_owned_simulation_sensor_ids.discard(
                    operation.get('sensor_id')
                )
                self._inference_sensor_prepare_queue.clear()
                self._inference_sensor_prepare_active = False
                self.inference_sensor_prepare_button.setEnabled(True)
                self._refresh_inference_sensor_readiness()
                self.inference_sensor_status.setText(
                    f"仿真传感器 {operation['sensor_id']} 创建失败，请检查传感器日志。"
                )
            elif isinstance(operation, dict) and operation.get('kind') == 'inference_close':
                self.inference_sensor_status.setText(
                    f"仿真传感器 {operation['sensor_id']} 销毁失败，请检查传感器日志。"
                )
                QTimer.singleShot(100, self._start_next_simulation_inference_close)
            elif not self._simulation_sensor_ready:
                self.sim_sensor_core_status.setText(
                    '等待机器人与传感器控制接口就绪…'
                )
            self._refresh_simulation_sensor_controls()
            return
        try:
            response = json.loads(output)
            if not isinstance(response, dict):
                raise ValueError('控制接口返回格式无效')
        except (json.JSONDecodeError, ValueError) as exc:
            self._append_simulation_log(f'传感器控制接口返回无效数据：{exc}')
            self._refresh_simulation_sensor_controls()
            return

        catalog_error = str(response.get('error', '')).strip()
        self._simulation_sensor_ready = bool(response.get('ready')) and not catalog_error
        if self._simulation_sensor_ready:
            self.sim_sensor_core_status.setText('仿真核心与传感器生命周期接口就绪 · 可动态创建或销毁传感器')
            sensors = response.get('sensors', {})
            for sensor_id, control in self.sim_sensor_controls.items():
                sensor = sensors.get(sensor_id)
                if not isinstance(sensor, dict):
                    self._simulation_sensor_states[sensor_id] = 'unavailable'
                    self._simulation_sensor_cleanup_required.discard(sensor_id)
                    self.sim_sensor_status_labels[sensor_id].setText('● 此仿真未提供')
                    control.setToolTip('当前仿真配置未注册此传感器')
                    continue
                state = str(sensor.get('state', 'inactive'))
                self._simulation_sensor_states[sensor_id] = state
                if sensor.get('resource_present'):
                    self._simulation_sensor_cleanup_required.add(sensor_id)
                else:
                    self._simulation_sensor_cleanup_required.discard(sensor_id)
                state_labels = {
                    'inactive': '● 未创建',
                    'creating': '● 创建中…',
                    'active': '● 已创建 · ROS 2 输出中',
                    'destroying': '● 销毁中…',
                    'error': (
                        '● 清理失败 · 可重试销毁'
                        if sensor.get('resource_present') else '● 创建失败 · 可重试'
                    ),
                }
                error = str(sensor.get('error', '')).strip()
                self.sim_sensor_status_labels[sensor_id].setText(
                    state_labels.get(state, f'● {state}')
                    + (f'：{error}' if error else '')
                )
                control.setToolTip(error or '')
                if state != 'active' and sensor_id in self.sim_sensor_preview_checks:
                    preview = self.sim_sensor_preview_checks[sensor_id]
                    blocker = QSignalBlocker(preview)
                    preview.setChecked(False)
                    del blocker
        elif catalog_error:
            self.sim_sensor_core_status.setText(f'传感器配置不可用：{catalog_error}')
            for sensor_id, control in self.sim_sensor_controls.items():
                self._simulation_sensor_states[sensor_id] = 'unavailable'
                self.sim_sensor_status_labels[sensor_id].setText('● 传感器配置不可用')
                control.setToolTip(catalog_error)
        else:
            self.sim_sensor_core_status.setText(
                'Isaac Sim 正在运行，等待机器人与传感器生命周期接口就绪。'
            )
        self._refresh_simulation_sensor_controls()
        self._sync_preview_bridge()
        self._refresh_inference_sensor_readiness()
        if (
            isinstance(operation, dict)
            and operation.get('kind') == 'inference_prepare'
        ):
            sensor_id = operation.get('sensor_id')
            if self._simulation_sensor_states.get(sensor_id) != 'active':
                self._inference_sensor_prepare_queue.clear()
                self._inference_sensor_prepare_active = False
                self.inference_sensor_prepare_button.setEnabled(True)
                self.inference_sensor_status.setText(
                    f"仿真传感器 {sensor_id} 未进入 active 状态，请检查日志。"
                )
            else:
                QTimer.singleShot(100, self._start_next_simulation_inference_sensor)
        elif (
            isinstance(operation, dict)
            and operation.get('kind') == 'inference_close'
        ):
            sensor_id = operation.get('sensor_id')
            if self._simulation_sensor_states.get(sensor_id) not in {'inactive', 'unavailable'}:
                self.inference_sensor_status.setText(
                    f'仿真传感器 {sensor_id} 未能确认销毁，请检查日志。'
                )
            else:
                self._inference_owned_simulation_sensor_ids.discard(sensor_id)
            QTimer.singleShot(100, self._start_next_simulation_inference_close)

    def _simulation_tasks_busy(self) -> bool:
        return any(runner.is_running for runner in self._simulation_task_runners())

    def _refresh_simulation_task_buttons(self):
        if not hasattr(self, 'btn_simulation_vr_start'):
            return
        simulation_mode = self.runtime_mode == 'simulation'
        simulation_active = simulation_mode and self._isaacsim_launch_is_active()
        inference_runtime_active = simulation_active if simulation_mode else True
        vr_running = self.simulation_vr_runner.is_running
        record_running = self.simulation_record_runner.is_running
        record_checking = self.simulation_record_preflight_runner.is_running
        inference_running = self.simulation_inference_runner.is_running
        inference_checking = self.simulation_inference_preflight_runner.is_running
        sensor_control_busy = self.simulation_sensor_runner.is_running
        task_busy = (
            record_running or record_checking or inference_running
            or inference_checking or sensor_control_busy
            or self._inference_sensor_prepare_active
        )
        real_record_running = self._process_running(self._proc_data_collection)
        if hasattr(self, 'inference_sensor_condition_labels'):
            self._refresh_inference_sensor_readiness()

        self.btn_simulation_vr_start.setEnabled(
            simulation_active and not vr_running and not task_busy
        )
        self.btn_simulation_vr_stop.setEnabled(vr_running and not record_running)
        if hasattr(self, 'btn_data_collection_start'):
            self.btn_data_collection_start.setEnabled(
                simulation_active and not record_running and not record_checking
                and not inference_running and not inference_checking
            )
        if hasattr(self, 'data_simulation_preflight_button'):
            self.data_simulation_preflight_button.setEnabled(
                simulation_active and not task_busy
            )
        if hasattr(self, 'inference_start_button'):
            checkpoint_selected = bool(
                self._inference_selected_model_path and self._inference_sensor_requirements
            )
            inference_allowed = (
                inference_runtime_active and checkpoint_selected and not vr_running and not record_running
                and not real_record_running
                and not record_checking and not inference_running and not inference_checking
                and (
                    not self._inference_sensor_requirements
                    or self._inference_sensor_ready
                )
            )
            self.inference_start_button.setEnabled(
                inference_allowed
            )
            self.inference_pause_button.setEnabled(
                inference_running and not self._inference_paused
            )
            self.inference_resume_button.setEnabled(
                inference_running and self._inference_paused
            )
            self.inference_stop_button.setEnabled(inference_running)
            if not inference_running and not inference_checking:
                if not checkpoint_selected:
                    status = '请选择模型和 checkpoint。'
                elif simulation_mode and not simulation_active:
                    status = '请先在仿真控制页启动 Isaac Sim。'
                elif self._inference_sensor_requirements and not self._inference_sensor_ready:
                    status = '请先启动传感器并等待输入消息就绪。'
                elif vr_running or record_running or real_record_running:
                    status = '请先停止遥操作或数据采集。'
                else:
                    status = '推理条件已满足，可以开始。'
                self.inference_runtime_status.setText(
                    f"{'仿真模式：' if simulation_mode else ''}{status}"
                )
        if hasattr(self, 'inference_sensor_prepare_button'):
            self.inference_sensor_prepare_button.setEnabled(
                not task_busy and (simulation_active or not simulation_mode)
            )
        if hasattr(self, 'simulation_vr_status'):
            if not simulation_mode:
                status = '仅在仿真模式可启动；不会向真机发送控制指令。'
            elif not simulation_active:
                status = '请先启动 Isaac Sim，再启动仿真 VR 遥操作。'
            elif vr_running:
                status = 'VR ROS 接收端运行中，等待头显 UDP 位姿；进程运行不代表 Pico 已连接。'
            else:
                status = 'Isaac Sim 已运行；可连接 VR 并控制仿真机器人。'
            self.simulation_vr_status.setText(status)
        self._refresh_simulation_sensor_controls()

    def _on_simulation_stop(self):
        if self.runtime_mode != 'simulation':
            return
        if not self.isaacsim_runner.is_running:
            self._append_simulation_log('Isaac Sim 当前没有运行。')
            return
        self._simulation_stop_pending = True
        self._append_simulation_log('正在按安全顺序停止仿真子任务，然后停止 Isaac Sim…')
        for runner in self._simulation_task_runners():
            if runner.is_running:
                runner.stop()
        self._continue_simulation_shutdown()

    def _continue_simulation_shutdown(self):
        if not self._simulation_stop_pending:
            return
        if self._simulation_tasks_busy():
            return
        self._simulation_stop_pending = False
        if self.isaacsim_runner.is_running:
            self.isaacsim_runner.stop()

    def _on_simulation_vr_start(self):
        if self.runtime_mode != 'simulation' or not self._isaacsim_launch_is_active():
            self._append_simulation_log('请先启动 Isaac Sim，再启动仿真 VR 遥操作。')
            return
        if any((
            self.simulation_record_preflight_runner.is_running,
            self.simulation_record_runner.is_running,
            self.simulation_inference_preflight_runner.is_running,
            self.simulation_inference_runner.is_running,
        )):
            self._append_simulation_log('采集或推理任务运行期间不能启动 VR 遥操作。')
            return
        try:
            config = self._simulation_task_config()
            command = SimulationTaskCommandBuilder.build_vr_teleop(config)
            self._simulation_vr_output_buffer = ''
            self._simulation_vr_lan_addresses = []
            self.simulation_vr_runner.start(config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'仿真 VR 遥操作启动失败：{exc}')
            return
        self._append_simulation_log(
            'VR 接收端已启动：请在 Pico 控制应用的“ROS PC IP Address”填写日志列出的同一局域网 IPv4；'
            'UDP 端口 5100。随后确认左右控制器位姿实时发布，再执行采集检查。'
        )
        self._refresh_simulation_task_buttons()

    def _on_simulation_vr_stop(self):
        if self.simulation_record_runner.is_running:
            self._append_simulation_log('数据采集中不能停止 VR 控制；请先停止数据采集。')
            return
        if self.simulation_vr_runner.is_running:
            self.simulation_vr_runner.stop()
            self._append_simulation_log('正在停止仿真 VR 遥操作…')
        self._refresh_simulation_task_buttons()

    def _on_simulation_control_output(self, text: str):
        self._simulation_vr_output_buffer += text
        output_lines = self._simulation_vr_output_buffer.splitlines(keepends=True)
        self._simulation_vr_output_buffer = ''
        for output_line in output_lines:
            if output_line.endswith(('\n', '\r')):
                for address in _simulation_lan_ipv4_addresses(output_line):
                    if address not in self._simulation_vr_lan_addresses:
                        self._simulation_vr_lan_addresses.append(address)
            else:
                self._simulation_vr_output_buffer = output_line[-512:]
        if self._simulation_vr_lan_addresses:
            candidates = ', '.join(self._simulation_vr_lan_addresses)
            self.simulation_vr_setup_hint.setText(
                f'仿真主机局域网 IPv4 候选：{candidates}。请确认 Pico 与该网段可互通，'
                '并在 Pico 控制应用“ROS PC IP Address”中填写对应地址；遥操作使用 UDP 5100。'
                '不要填写仅 SSH/Tailscale 可达的地址。'
            )
        for line in text.splitlines():
            self._append_simulation_log(line)

    def _on_simulation_vr_finished(self, code: int):
        self._append_simulation_log(
            '仿真 VR 遥操作已停止。' if code in (0, 130, -2)
            else f'仿真 VR 遥操作退出（退出码 {code}）。'
        )
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()

    def _apply_control_layout(self, vertical: bool):
        self._control_layout_vertical = vertical
        self.control_splitter.setOrientation(
            Qt.Vertical if vertical else Qt.Horizontal
        )
        if vertical:
            if self._control_left_stretch_added:
                self._control_left_stretch_item = self._control_left_layout.takeAt(
                    self._control_left_layout.count() - 1
                )
                self._control_left_stretch_added = False
            self._control_left_layout.activate()
            content_height = self._control_left_layout.sizeHint().height()
            self.control_splitter.setSizes([
                content_height,
                max(0, self.control_splitter.height() - content_height),
            ])
            self.btn_control_layout.setIcon(self._layout_icon(
                'view-split-left-right', QStyle.SP_FileDialogListView
            ))
            self.btn_control_layout.setToolTip('切换为左右布局')
        else:
            if not self._control_left_stretch_added:
                self._control_left_layout.addItem(
                    self._control_left_stretch_item
                )
                self._control_left_stretch_added = True
            self.control_splitter.setSizes([500, 576])
            self.btn_control_layout.setIcon(self._layout_icon(
                'view-split-top-bottom', QStyle.SP_FileDialogDetailedView
            ))
            self.btn_control_layout.setToolTip('切换为上下布局')

    def _layout_icon(self, theme_name: str, fallback: QStyle.StandardPixmap) -> QIcon:
        icon = QIcon.fromTheme(theme_name)
        if not icon.isNull():
            return icon
        return self.style().standardIcon(fallback)

    def _toggle_control_layout(self):
        self._apply_control_layout(not self._control_layout_vertical)

    def _build_data_collection_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName('dataCollectionPage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 24, 28, 28)
        root.setSpacing(12)

        title = QLabel('数据采集')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        subtitle = QLabel('配置要保存的数据，系统自动检查状态后开始录制。')
        subtitle.setObjectName('pageSubtitle')
        subtitle.setWordWrap(True)
        self.data_collection_subtitle = subtitle
        root.addWidget(title)
        root.addWidget(subtitle)

        config_container = QFrame()
        config_container.setObjectName('dataCollectionConfig')
        self.data_config_card = config_container
        config_layout = QVBoxLayout(config_container)
        config_layout.setContentsMargins(0, 0, 0, 0)
        config_layout.setSpacing(12)

        frequency_card = QFrame()
        frequency_card.setObjectName('dataCollectionFrequencyCard')
        frequency_layout = QVBoxLayout(frequency_card)
        frequency_layout.setContentsMargins(12, 10, 12, 10)
        frequency_layout.setSpacing(5)
        frequency_title = QLabel('采集频率')
        frequency_title.setObjectName('cardTitle')
        frequency_layout.addWidget(frequency_title)
        profile_row = QHBoxLayout()
        profile_label = QLabel('数据集帧率')
        self.combo_data_profile = QComboBox()
        self.combo_data_profile.setObjectName('dataCollectionProfile')
        for profile in DATA_COLLECTION_PROFILES:
            self.combo_data_profile.addItem(profile['label'], profile['id'])
        self.combo_data_profile.currentIndexChanged.connect(self._on_data_profile_changed)
        profile_row.addWidget(profile_label)
        profile_row.addWidget(self.combo_data_profile, 1)
        frequency_layout.addLayout(profile_row)
        config_layout.addWidget(frequency_card)

        source_card = QFrame()
        source_card.setObjectName('dataCollectionSourcesCard')
        source_layout = QVBoxLayout(source_card)
        source_layout.setContentsMargins(12, 10, 12, 10)
        source_layout.setSpacing(5)
        source_title = QLabel('采集配置')
        source_title.setObjectName('cardTitle')
        source_layout.addWidget(source_title)

        source_specs = (
            ('camera_head', '头部相机', '/cam_head/color/image', 'image', True),
            ('camera_left', '左手相机', '/cam_left/color/image', 'image', True),
            ('camera_right', '右手相机', '/cam_right/color/image', 'image', True),
            ('camera_base', '底盘相机', '/cam_base/color/image', 'image', True),
            ('lidar', '原始点云（仅监测）', '/livox/lidar', 'pointcloud', False),
            ('fast_lio', 'FAST-LIO 位姿 / 速度', '/fastlio2/lio_odom', 'odometry', True),
            ('tactile_l_l_inner', '左手内侧左', '/tactile/l_l_inner/frame', 'tactile', True),
            ('tactile_l_r_inner', '左手内侧右', '/tactile/l_r_inner/frame', 'tactile', True),
            ('tactile_r_l_inner', '右手内侧左', '/tactile/r_l_inner/frame', 'tactile', True),
            ('tactile_r_r_inner', '右手内侧右', '/tactile/r_r_inner/frame', 'tactile', True),
            ('robot_state', '机器人状态', '/joint_states', 'joint_state', True),
            ('vr', 'VR 输入 / 控制动作', '/left_forward_position_controller/commands', 'array', True),
        )
        source_by_key = {item[0]: item for item in source_specs}
        source_groups = (
            ('camera', '相机传感', ('camera_head', 'camera_left', 'camera_right', 'camera_base')),
            ('tactile', '触觉传感', ('tactile_l_l_inner', 'tactile_l_r_inner', 'tactile_r_l_inner', 'tactile_r_r_inner')),
            ('lidar', '雷达传感', ('fast_lio', 'lidar')),
            ('robot', '机器人状态', ('robot_state',)),
        )
        source_grid = QGridLayout()
        source_grid.setHorizontalSpacing(10)
        source_grid.setVerticalSpacing(6)
        for index, (group_key, group_title, keys) in enumerate(source_groups):
            group_row, group_column = divmod(index, 2)
            group = QFrame()
            group.setObjectName(f'dataSourceGroup{group_key.title()}')
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(12, 10, 12, 8)
            group_layout.setSpacing(3)
            group_title_label = QLabel(group_title)
            group_title_label.setObjectName('dataSourceGroupTitle')
            group_title_label.setStyleSheet('color: #2f80ed; font-weight: 700;')
            group_layout.addWidget(group_title_label)
            for key in keys:
                _, label_text, topic, type_name, supported = source_by_key[key]
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                name = QLabel(label_text)
                name.setObjectName(f'dataSourceLabel{key.title().replace("_", "")}')
                checkbox = QCheckBox()
                checkbox.setObjectName(f'dataSource{key.title().replace("_", "")}')
                fixed = key in {'robot_state', 'vr'}
                checkbox.setChecked(fixed)
                checkbox.setEnabled(supported and not fixed)
                if fixed or not supported:
                    checkbox.setVisible(False)
                status = QLabel('●')
                status.setObjectName(f'dataSourceStatus{key.title().replace("_", "")}')
                status.setAlignment(Qt.AlignCenter)
                status.setStyleSheet('color: #9aa4b2;')
                status.setToolTip('未选择')
                if not supported:
                    checkbox.setToolTip('当前数据集格式不写入原始点云，仅用于状态监测')
                elif fixed:
                    checkbox.setToolTip('该输入由采集器固定写入')
                checkbox.toggled.connect(self._invalidate_data_preflight)
                self.data_source_controls[key] = {
                    'checkbox': checkbox,
                    'status': status,
                    'label': label_text,
                    'topic': topic,
                    'type': type_name,
                    'supported': supported,
                    'fixed': fixed,
                }
                if key == 'vr':
                    checkbox.setVisible(False)
                    status.setVisible(False)
                    name.setVisible(False)
                else:
                    row.addWidget(name, 1)
                    row.addWidget(checkbox)
                    row.addWidget(status)
                    group_layout.addLayout(row)
            source_grid.addWidget(group, group_row, group_column)
        source_layout.addLayout(source_grid)
        config_layout.addWidget(source_card)

        # Keep the recorder's fixed teleoperation source for compatibility,
        # but do not expose VR input as a selectable sensor on this page.
        _, vr_label, vr_topic, vr_type, vr_supported = source_by_key['vr']
        vr_checkbox = QCheckBox()
        vr_checkbox.setObjectName('dataSourceVr')
        vr_checkbox.setChecked(True)
        vr_checkbox.setEnabled(False)
        vr_checkbox.setVisible(False)
        vr_status = QLabel('●')
        vr_status.setObjectName('dataSourceStatusVr')
        vr_status.setVisible(False)
        self.data_source_controls['vr'] = {
            'checkbox': vr_checkbox,
            'status': vr_status,
            'label': vr_label,
            'topic': vr_topic,
            'type': vr_type,
            'supported': vr_supported,
            'fixed': True,
        }

        save_card = QFrame()
        save_card.setObjectName('dataCollectionSaveCard')
        save_layout = QVBoxLayout(save_card)
        save_layout.setContentsMargins(12, 10, 12, 10)
        save_layout.setSpacing(5)
        save_title = QLabel('保存参数')
        save_title.setObjectName('cardTitle')
        save_layout.addWidget(save_title)
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(4)

        schema_label = QLabel('Schema 配置')
        self.edit_data_schema = QLineEdit(os.path.join(_WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'schemas', 'chassis_lio_act_vel_base.yaml'))
        self.edit_data_schema.setObjectName('dataSchemaConfig')
        schema_button = self._button('选择文件', 'secondary')
        schema_button.setObjectName('dataSchemaBrowseButton')
        schema_button.clicked.connect(self._on_choose_data_schema)
        form.addWidget(schema_label, 0, 0)
        form.addWidget(self.edit_data_schema, 0, 1, 1, 2)
        form.addWidget(schema_button, 0, 3)

        camera_label = QLabel('相机配置')
        self.edit_data_camera = QLineEdit(_CAMERA_CONFIG)
        self.edit_data_camera.setObjectName('dataCameraConfig')
        camera_button = self._button('选择文件', 'secondary')
        camera_button.setObjectName('dataCameraBrowseButton')
        camera_button.clicked.connect(self._on_choose_data_camera)
        form.addWidget(camera_label, 1, 0)
        form.addWidget(self.edit_data_camera, 1, 1, 1, 2)
        form.addWidget(camera_button, 1, 3)

        repo_label = QLabel('数据集名称')
        self.edit_data_repo = QLineEdit('1024201092WYH/pick_TEST01')
        self.edit_data_repo.setObjectName('dataRepoId')
        form.addWidget(repo_label, 2, 0)
        form.addWidget(self.edit_data_repo, 2, 1, 1, 3)

        task_label = QLabel('任务描述')
        self.edit_data_task = QLineEdit('grasp_test01')
        self.edit_data_task.setObjectName('dataTask')
        form.addWidget(task_label, 3, 0)
        form.addWidget(self.edit_data_task, 3, 1, 1, 3)

        output_label = QLabel('数据保存父目录')
        self.data_output_label = output_label
        self.edit_data_output_dir = QLineEdit(os.path.join(_WORKSPACE_DIR, 'datasets'))
        self.edit_data_output_dir.setObjectName('dataOutputDirectory')
        self.edit_data_output_dir.textChanged.connect(self._update_data_output_preview)
        output_button = self._button('…', 'secondary')
        self.data_output_browse_button = output_button
        output_button.setFixedWidth(36)
        output_button.setToolTip('选择数据保存父目录')
        output_button.setObjectName('dataOutputBrowseButton')
        output_button.clicked.connect(self._on_choose_data_output_dir)
        form.addWidget(output_label, 4, 0)
        form.addWidget(self.edit_data_output_dir, 4, 1, 1, 2)
        form.addWidget(output_button, 4, 3)

        self.data_output_preview = QLabel()
        self.data_output_preview.setObjectName('dataOutputPreview')
        self.data_output_preview.setWordWrap(True)
        form.addWidget(self.data_output_preview, 5, 0, 1, 4)

        episodes_label = QLabel('回合数')
        self.spin_data_episodes = QSpinBox()
        self.spin_data_episodes.setObjectName('dataEpisodes')
        self.spin_data_episodes.setRange(1, 9999)
        self.spin_data_episodes.setValue(31)
        self.spin_data_fps = QSpinBox()
        self.spin_data_fps.setObjectName('dataFps')
        self.spin_data_fps.setRange(10, 30)
        self.spin_data_fps.setValue(10)
        self.spin_data_fps.setVisible(False)
        self.spin_data_fps.setButtonSymbols(QAbstractSpinBox.PlusMinus)
        form.addWidget(episodes_label, 6, 0)
        form.addWidget(self.spin_data_episodes, 6, 1, 1, 3)

        episode_time_label = QLabel('单回合时长 (s)')
        self.spin_data_episode_time = QSpinBox()
        self.spin_data_episode_time.setObjectName('dataEpisodeTime')
        self.spin_data_episode_time.setRange(1, 3600)
        self.spin_data_episode_time.setValue(70)
        self.spin_data_episode_time.setButtonSymbols(QAbstractSpinBox.PlusMinus)
        reset_time_label = QLabel('复位时长 (s)')
        self.spin_data_reset_time = QSpinBox()
        self.spin_data_reset_time.setObjectName('dataResetTime')
        self.spin_data_reset_time.setRange(0, 3600)
        self.spin_data_reset_time.setValue(50)
        self.spin_data_reset_time.setButtonSymbols(QAbstractSpinBox.PlusMinus)
        self.spin_data_episodes.setButtonSymbols(QAbstractSpinBox.PlusMinus)
        form.addWidget(episode_time_label, 7, 0)
        form.addWidget(self.spin_data_episode_time, 7, 1)
        form.addWidget(reset_time_label, 7, 2)
        form.addWidget(self.spin_data_reset_time, 7, 3)
        main_widgets = [
            repo_label, self.edit_data_repo, task_label, self.edit_data_task,
            output_label, self.edit_data_output_dir, output_button,
            episodes_label, self.spin_data_episodes, episode_time_label,
            self.spin_data_episode_time, reset_time_label, self.spin_data_reset_time,
        ]
        for widget in main_widgets:
            form.removeWidget(widget)
        form.addWidget(repo_label, 0, 0)
        form.addWidget(self.edit_data_repo, 0, 1)
        form.addWidget(task_label, 0, 2)
        form.addWidget(self.edit_data_task, 0, 3)
        form.addWidget(output_label, 1, 0)
        form.addWidget(self.edit_data_output_dir, 1, 1, 1, 2)
        form.addWidget(output_button, 1, 3)
        form.addWidget(episodes_label, 2, 0)
        form.addWidget(self.spin_data_episodes, 2, 1)
        form.addWidget(episode_time_label, 2, 2)
        form.addWidget(self.spin_data_episode_time, 2, 3)
        form.addWidget(reset_time_label, 3, 0)
        form.addWidget(self.spin_data_reset_time, 3, 1)

        advanced_widgets = [
            schema_label, self.edit_data_schema, schema_button,
            camera_label, self.edit_data_camera, camera_button,
        ]
        for widget in advanced_widgets:
            form.removeWidget(widget)
            widget.setVisible(False)
        advanced_form = QGridLayout()
        advanced_form.setHorizontalSpacing(12)
        advanced_form.setVerticalSpacing(8)
        advanced_form.addWidget(schema_label, 0, 0)
        advanced_form.addWidget(self.edit_data_schema, 0, 1, 1, 2)
        advanced_form.addWidget(schema_button, 0, 3)
        advanced_form.addWidget(camera_label, 1, 0)
        advanced_form.addWidget(self.edit_data_camera, 1, 1, 1, 2)
        advanced_form.addWidget(camera_button, 1, 3)
        advanced_container = QFrame()
        advanced_container.setObjectName('dataAdvancedConfig')
        advanced_container.setLayout(advanced_form)
        advanced_container.setVisible(False)
        self.data_output_preview.setVisible(False)
        advanced_toggle = QToolButton()
        advanced_toggle.setObjectName('dataAdvancedToggle')
        advanced_toggle.setText('高级配置（Schema / 相机）')
        advanced_toggle.setCheckable(True)
        advanced_toggle.setChecked(False)
        advanced_toggle.setVisible(False)
        advanced_toggle.setToolButtonStyle(Qt.ToolButtonTextOnly)
        advanced_toggle.toggled.connect(advanced_container.setVisible)
        advanced_toggle.toggled.connect(
            lambda expanded: [widget.setVisible(expanded) for widget in advanced_widgets]
        )
        save_layout.addWidget(advanced_toggle)
        save_layout.addWidget(advanced_container)
        save_layout.addLayout(form)

        self.chk_data_skip_send_action = QCheckBox('仅记录遥操作（不发送动作）')
        self.chk_data_skip_send_action.setObjectName('dataSkipSendAction')
        self.chk_data_skip_send_action.setChecked(True)
        self.chk_data_skip_send_action.setEnabled(False)
        self.chk_data_skip_send_action.setVisible(False)
        action_mode = QLabel('动作记录：遥操作标签（固定）')
        action_mode.setObjectName('dataActionMode')
        action_mode.setStyleSheet('color: #708096;')
        action_mode.setVisible(False)
        save_layout.addWidget(action_mode)
        self.chk_data_display = QCheckBox('显示采集预览')
        self.chk_data_display.setObjectName('dataDisplayPreview')
        self.chk_data_display.setChecked(True)
        self.chk_data_display.setVisible(False)
        save_layout.addWidget(self.chk_data_display)
        config_layout.addWidget(save_card)
        root.addWidget(config_container)

        controls_card = QFrame()
        controls_card.setObjectName('dataCollectionControls')
        controls_layout = QVBoxLayout(controls_card)
        controls_layout.setContentsMargins(12, 10, 12, 10)
        controls_layout.setSpacing(5)
        controls_title = QLabel('采集状态')
        controls_title.setObjectName('cardTitle')
        controls_layout.addWidget(controls_title)

        condition_strip = QHBoxLayout()
        condition_strip.setSpacing(8)
        self.data_condition_labels = {}
        self.data_condition_titles = {}
        for key, label in (
            ('wholebody', '整机控制'),
            ('camera', '相机传感'),
            ('tactile', '触觉传感'),
            ('schema', '数据格式'),
        ):
            cell = QFrame()
            cell.setObjectName(f'dataConditionCard{key.title()}')
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(10, 0, 10, 0)
            cell_layout.setSpacing(8)
            title_label = QLabel(label)
            state = QLabel('●')
            state.setObjectName(f'dataCondition{key.title().replace("_", "")}')
            state.setProperty('state', 'unknown')
            state.setAlignment(Qt.AlignCenter)
            state.setMinimumHeight(24)
            state.setToolTip(label)
            cell_layout.addWidget(title_label)
            cell_layout.addStretch(1)
            cell_layout.addWidget(state)
            condition_strip.addWidget(cell, 1)
            self.data_condition_labels[key] = state
            self.data_condition_titles[key] = label
        controls_layout.addLayout(condition_strip)

        self.data_collection_status = QLabel('尚未开始')
        self.data_collection_status.setObjectName('dataCollectionStatus')
        self.data_collection_status.setVisible(True)
        controls_layout.addWidget(self.data_collection_status)
        self.data_collection_progress = QLabel()
        self.data_collection_progress.setObjectName('dataCollectionProgress')
        controls_layout.addWidget(self.data_collection_progress)
        self.data_progress_bar = QProgressBar()
        self.data_progress_bar.setObjectName('dataProgressBar')
        self.data_progress_bar.setTextVisible(False)
        self.data_progress_bar.setFixedHeight(7)
        controls_layout.addWidget(self.data_progress_bar)
        self._reset_data_collection_progress()

        actions = QHBoxLayout()
        self.btn_data_collection_start = self._button('开始采集', 'primary')
        self.btn_data_collection_start.setObjectName('dataCollectionStartButton')
        self.btn_data_collection_start.setEnabled(False)
        self.btn_data_collection_start.setToolTip('满足最低可采集条件或所选传感数据均可读取时启用')
        self.btn_data_collection_start.clicked.connect(self._on_start_data_collection)
        self.data_simulation_preflight_button = self._button('检查仿真采集', 'secondary')
        self.data_simulation_preflight_button.setObjectName('simulationDataPreflightButton')
        self.data_simulation_preflight_button.setVisible(False)
        self.data_simulation_preflight_button.clicked.connect(
            lambda: self._on_data_preflight(prepare_runtime=False)
        )
        self.btn_data_collection_stop = self._button('停止采集', 'danger')
        self.btn_data_collection_stop.setObjectName('dataCollectionStopButton')
        self.btn_data_collection_stop.setEnabled(False)
        self.btn_data_collection_stop.clicked.connect(self._on_stop_data_collection)
        self.btn_shutdown_all = self._button('全部关闭', 'danger')
        self.btn_shutdown_all.setObjectName('shutdownAllButton')
        self.btn_shutdown_all.setToolTip('停止采集、VR、图传、定位、雷达和相机，最后安全停止整机控制')
        self.btn_shutdown_all.clicked.connect(self._on_shutdown_all)
        actions.addWidget(self.data_simulation_preflight_button)
        actions.addWidget(self.btn_data_collection_start)
        actions.addWidget(self.btn_data_collection_stop)
        actions.addStretch(1)
        actions.addWidget(self.btn_shutdown_all)
        controls_layout.addLayout(actions)

        root.addWidget(controls_card)

        data_log_card, self.data_collection_log, _ = self._build_log_panel(
            '运行日志', 'dataLogCard', 'dataCollectionLog',
            '采集进程输出将在这里显示。', title_name='dataLogTitle',
        )
        root.addWidget(data_log_card, 1)
        root.addStretch(1)

        self.chk_data_camera = self.data_source_controls['camera_head']['checkbox']
        self.chk_data_lidar = self.data_source_controls['lidar']['checkbox']
        self.chk_data_fast_lio = self.data_source_controls['fast_lio']['checkbox']
        self.chk_data_tactile = self.data_source_controls['tactile_l_l_inner']['checkbox']
        self._update_data_output_preview()
        self.spin_data_episodes.valueChanged.connect(self._reset_data_collection_progress)
        for edit in (self.edit_data_schema, self.edit_data_camera, self.edit_data_repo, self.edit_data_task, self.edit_data_output_dir):
            edit.textChanged.connect(self._invalidate_data_preflight)
        self.edit_data_repo.textChanged.connect(self._update_data_output_preview)
        self.edit_data_camera.textChanged.connect(self._restart_data_rate_monitor)
        for spin in (self.spin_data_episodes, self.spin_data_fps, self.spin_data_episode_time, self.spin_data_reset_time):
            spin.valueChanged.connect(self._invalidate_data_preflight)
        self.chk_data_skip_send_action.toggled.connect(self._invalidate_data_preflight)
        self.chk_data_display.toggled.connect(self._invalidate_data_preflight)
        self._on_data_profile_changed(self.combo_data_profile.currentIndex())
        self._reset_data_condition_status()
        self.data_collection_status.setText('尚未开始')
        return page

    def _set_data_collection_running_ui(self, running: bool, *, start_enabled: bool = False):
        """Lock task parameters while the recorder owns the active session."""
        self.data_config_card.setEnabled(not running)
        self.btn_data_collection_start.setEnabled(not running and start_enabled)
        self.btn_data_collection_stop.setEnabled(running)

    def _build_data_management_page(self) -> QWidget:
        """Offline LeRobot dataset operations, kept separate from live recording."""
        page = QWidget()
        page.setObjectName('dataManagementPage')
        root_layout = QVBoxLayout(page)
        root_layout.setContentsMargins(28, 24, 28, 28)
        root_layout.setSpacing(14)

        title = QLabel('数据管理')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        root_layout.addWidget(title)
        subtitle = QLabel('管理已录制的 LeRobot 数据集；本页不启动机器人、不发送控制指令。')
        subtitle.setObjectName('pageSubtitle')
        subtitle.setWordWrap(True)
        root_layout.addWidget(subtitle)

        path_card = QFrame()
        path_card.setObjectName('sensorCard')
        path_layout = QGridLayout(path_card)
        path_layout.setContentsMargins(20, 18, 20, 18)
        path_layout.setHorizontalSpacing(10)
        path_layout.setVerticalSpacing(10)
        path_layout.addWidget(QLabel('数据集根目录'), 0, 0)
        self.edit_manage_root = QLineEdit(os.path.join(_WORKSPACE_DIR, 'datasets'))
        self.edit_manage_root.setObjectName('datasetManagementRoot')
        path_layout.addWidget(self.edit_manage_root, 0, 1, 1, 2)
        browse_root = self._button('浏览', 'secondary')
        browse_root.clicked.connect(self._on_choose_manage_root)
        path_layout.addWidget(browse_root, 0, 3)
        path_layout.addWidget(QLabel('数据集名称'), 1, 0)
        self.edit_manage_repo = QLineEdit('')
        self.edit_manage_repo.setPlaceholderText('例如 pick_cube，或填写绝对路径')
        self.edit_manage_repo.setObjectName('datasetManagementRepo')
        path_layout.addWidget(self.edit_manage_repo, 1, 1, 1, 2)
        browse_dataset = self._button('选择数据集', 'secondary')
        browse_dataset.clicked.connect(self._on_choose_manage_dataset)
        path_layout.addWidget(browse_dataset, 1, 3)
        use_current = self._button('使用当前采集数据集', 'secondary')
        use_current.clicked.connect(self._use_current_collection_dataset)
        path_layout.addWidget(use_current, 2, 1, 1, 2)
        root_layout.addWidget(path_card)

        view_card = QGroupBox('查看')
        view_layout = QHBoxLayout(view_card)
        for text, command in (('查看信息', 'info'), ('查看任务', 'show-tasks'), ('列出 Episodes', 'list-episodes')):
            button = self._button(text, 'secondary')
            button.clicked.connect(lambda _checked=False, cmd=command: self._run_dataset_management(cmd))
            view_layout.addWidget(button)
        root_layout.addWidget(view_card)

        edit_card = QGroupBox('编辑与整理（均输出到新数据集）')
        edit_layout = QGridLayout(edit_card)
        edit_layout.setHorizontalSpacing(10)
        edit_layout.setVerticalSpacing(8)
        edit_layout.addWidget(QLabel('新数据集名称'), 0, 0)
        self.edit_manage_new_repo = QLineEdit()
        self.edit_manage_new_repo.setPlaceholderText('modify/delete 使用')
        edit_layout.addWidget(self.edit_manage_new_repo, 0, 1, 1, 3)
        edit_layout.addWidget(QLabel('新任务描述'), 1, 0)
        self.edit_manage_task = QLineEdit()
        self.edit_manage_task.setPlaceholderText('修改任务时填写')
        edit_layout.addWidget(self.edit_manage_task, 1, 1, 1, 3)
        edit_layout.addWidget(QLabel('删除 Episodes'), 2, 0)
        self.edit_manage_episodes = QLineEdit()
        self.edit_manage_episodes.setPlaceholderText('例如 0,5,10 或 0-9')
        edit_layout.addWidget(self.edit_manage_episodes, 2, 1, 1, 3)
        edit_layout.addWidget(QLabel('分割配置 JSON'), 3, 0)
        self.edit_manage_splits = QLineEdit('{"train": 0.8, "val": 0.2}')
        self.edit_manage_splits.setToolTip('也支持按 episode：{"train": [0,1], "val": [2]}')
        edit_layout.addWidget(self.edit_manage_splits, 3, 1, 1, 3)
        edit_layout.addWidget(QLabel('合并输出名称'), 4, 0)
        self.edit_manage_merge_repo = QLineEdit()
        edit_layout.addWidget(self.edit_manage_merge_repo, 4, 1)
        edit_layout.addWidget(QLabel('输入数据集'), 4, 2)
        self.edit_manage_merge_inputs = QLineEdit()
        self.edit_manage_merge_inputs.setPlaceholderText('dataset_a,dataset_b')
        edit_layout.addWidget(self.edit_manage_merge_inputs, 4, 3)

        buttons = QHBoxLayout()
        for text, command in (
            ('修改任务', 'modify-task'), ('删除 Episodes', 'delete-episodes'),
            ('分割数据集', 'split'), ('合并数据集', 'merge'),
        ):
            button = self._button(text, 'primary' if command == 'modify-task' else 'secondary')
            button.clicked.connect(lambda _checked=False, cmd=command: self._run_dataset_management(cmd))
            buttons.addWidget(button)
        edit_layout.addLayout(buttons, 5, 0, 1, 4)
        root_layout.addWidget(edit_card)

        log_card, self.data_management_log, _ = self._build_log_panel(
            '管理日志', 'dataManagementLogCard', 'dataManagementLog',
            '数据集检查与整理操作的输出将在这里显示。',
        )
        root_layout.addWidget(log_card, 1)
        self._update_data_management_defaults()
        return page

    def _update_data_management_defaults(self):
        if hasattr(self, 'edit_manage_repo') and hasattr(self, 'edit_data_repo'):
            self.edit_manage_repo.setText(self._dataset_directory_name(self.edit_data_repo.text()))

    def _on_choose_manage_root(self):
        path = QFileDialog.getExistingDirectory(self, '选择数据集根目录', self.edit_manage_root.text() or _WORKSPACE_DIR)
        if path:
            self.edit_manage_root.setText(path)

    def _on_choose_manage_dataset(self):
        path = QFileDialog.getExistingDirectory(self, '选择数据集目录', self.edit_manage_root.text() or _WORKSPACE_DIR)
        if path:
            dataset_path = os.path.abspath(path)
            self.edit_manage_root.setText(os.path.dirname(dataset_path))
            self.edit_manage_repo.setText(os.path.basename(dataset_path))

    def _use_current_collection_dataset(self):
        dataset_path = self._data_collection_dataset_root()
        self.edit_manage_root.setText(os.path.dirname(dataset_path))
        self.edit_manage_repo.setText(os.path.basename(dataset_path))
        self._append_data_management_log(f'已选择当前采集数据集：{dataset_path}')

    def _append_data_management_log(self, text: str):
        self.data_management_log.append(text)
        self.data_management_log.moveCursor(QTextCursor.End)

    @staticmethod
    def _management_episode_json(raw: str) -> str:
        values = []
        for part in raw.replace(' ', '').split(','):
            if not part:
                continue
            if '-' in part:
                start, end = (int(value) for value in part.split('-', 1))
                values.extend(range(start, end + 1))
            else:
                values.append(int(part))
        return json.dumps(sorted(set(values)))

    def _run_dataset_management(self, command: str):
        if self._process_running(self._proc_data_collection):
            self._append_data_management_log('错误：请先结束数据采集。')
            return
        if self._process_running(self._proc_data_management):
            self._append_data_management_log('已有数据管理操作正在运行。')
            return
        if not os.path.isfile(_DATASET_MANAGER_SCRIPT):
            self._append_data_management_log(f'错误：数据集管理脚本不存在：{_DATASET_MANAGER_SCRIPT}')
            return
        root = os.path.expanduser(self.edit_manage_root.text().strip())
        repo = self.edit_manage_repo.text().strip()
        if not root:
            self._append_data_management_log('错误：请选择数据集根目录。')
            return
        if command != 'merge' and not repo:
            self._append_data_management_log('错误：请输入数据集名称。')
            return
        if command in {'modify-task', 'delete-episodes', 'split', 'merge'}:
            answer = QMessageBox.question(
                self, '确认数据集操作',
                '该操作可能读取并复制大量数据，是否继续？',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        args = [_DATASET_MANAGER_SCRIPT, command, '--root', root]
        if command != 'merge':
            args += ['--repo_id', repo]
        if command == 'modify-task':
            new_repo = self.edit_manage_new_repo.text().strip()
            task = self.edit_manage_task.text().strip()
            if not new_repo or not task:
                self._append_data_management_log('错误：修改任务需要新数据集名称和任务描述。')
                return
            args += ['--new_repo_id', new_repo, '--new_task', task]
        elif command == 'delete-episodes':
            new_repo = self.edit_manage_new_repo.text().strip()
            try:
                episode_json = self._management_episode_json(self.edit_manage_episodes.text())
            except ValueError:
                self._append_data_management_log('错误：Episodes 格式应为 0,5,10 或 0-9。')
                return
            if not new_repo or episode_json == '[]':
                self._append_data_management_log('错误：删除 Episodes 需要新数据集名称和 episode 列表。')
                return
            args += ['--new_repo_id', new_repo, '--episode_indices', episode_json]
        elif command == 'split':
            try:
                split_json = json.dumps(json.loads(self.edit_manage_splits.text().strip()))
            except (TypeError, ValueError):
                self._append_data_management_log('错误：分割配置不是合法 JSON。')
                return
            args += ['--splits', split_json]
        elif command == 'merge':
            output_repo = self.edit_manage_merge_repo.text().strip()
            repo_ids = [item.strip() for item in self.edit_manage_merge_inputs.text().split(',') if item.strip()]
            if not output_repo or len(repo_ids) < 2:
                self._append_data_management_log('错误：合并需要输出名称和至少两个输入数据集。')
                return
            args = [_DATASET_MANAGER_SCRIPT, 'merge', '--root', root,
                    '--new_repo_id', output_repo, '--repo_ids', json.dumps(repo_ids)]
        self._append_data_management_log('')
        self._append_data_management_log('$ ' + ' '.join(shlex.quote(str(arg)) for arg in args))
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_data_management_output(proc))
        proc.finished.connect(lambda code, status: self._on_data_management_finished(code, status, proc))
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('bash', args)
        if not proc.waitForStarted(5000):
            self._append_data_management_log('错误：无法启动数据管理进程。')
            return
        self._proc_data_management = proc

    def _on_data_management_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        text = data.decode('utf-8', errors='replace').rstrip()
        if text:
            self._append_data_management_log(text)

    def _on_data_management_finished(self, code, _status, proc):
        self._on_data_management_output(proc)
        self._append_data_management_log(f'操作结束：退出码 {code}')
        if self._proc_data_management is proc:
            self._proc_data_management = None

    def _data_profile_by_id(self, profile_id: str):
        return next(
            profile for profile in DATA_COLLECTION_PROFILES
            if profile['id'] == profile_id
        )

    @staticmethod
    def _sensor_camera_profile_by_id(profile_id: str):
        return SENSOR_CAMERA_PROFILES[profile_id]

    def _on_data_profile_changed(self, index: int):
        if not hasattr(self, 'combo_data_profile'):
            return
        profile = self._data_profile_by_id(
            self.combo_data_profile.itemData(index)
        )
        self.spin_data_fps.setValue(profile['fps'])
        if hasattr(self, 'btn_data_collection_start'):
            self._invalidate_data_preflight()

    def _reset_data_condition_status(self):
        for key, state in self.data_condition_labels.items():
            title = self.data_condition_titles.get(key, key)
            state.setText('●')
            state.setToolTip(f'{title} · 未检查')
            state.setProperty('state', 'unknown')
            state.setStyleSheet('color: #9aa4b2;')
            state.style().unpolish(state)
            state.style().polish(state)

    def _invalidate_data_preflight(self, *_args):
        if self._process_running(self._proc_data_collection):
            return
        if self.runtime_mode == 'simulation':
            self._simulation_record_preflight_passed = False
        self._clear_data_runtime_configs()
        self._reset_data_condition_status()
        self.data_collection_status.setText('设置已更改，等待自动检查')
        self.btn_data_collection_start.setEnabled(False)

    def _clear_data_runtime_configs(self):
        for attribute in ('_data_runtime_schema', '_tactile_dataset_runtime_config'):
            path = getattr(self, attribute, None)
            setattr(self, attribute, None)
            if path:
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def _set_data_condition_state(self, key: str, ready: bool | None, detail: str = ''):
        state = self.data_condition_labels[key]
        title = self.data_condition_titles.get(key, key)
        if ready is None:
            status = '未启用'
            state_name = 'unused'
        else:
            status = '已就绪' if ready else '未就绪'
            state_name = 'ready' if ready else 'missing'
        state.setText('●')
        state.setToolTip(f'{title} · {status}{detail}')
        state.setProperty('state', state_name)
        state.setStyleSheet(
            'color: #2f80ed;' if state_name == 'ready'
            else 'color: #9aa4b2;' if state_name in {'missing', 'unknown'}
            else 'color: #63748b;'
        )
        state.style().unpolish(state)
        state.style().polish(state)

    @staticmethod
    def _process_running(process) -> bool:
        state = getattr(process, 'state', None)
        return callable(state) and state() != QProcess.NotRunning

    def _topic_snapshot_command(self) -> list[str]:
        command = (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            'ros2 topic list --no-daemon --spin-time 0.2'
        )
        return ['bash', '-lc', command]

    def _on_topic_snapshot(self, topics: set[str]):
        """Keep the last graph snapshot through short ROS discovery gaps."""
        topics = set(topics)
        if topics:
            self._topic_snapshot = topics
            self._topic_snapshot_empty_scans = 0
        else:
            self._topic_snapshot_empty_scans += 1
            if self._topic_snapshot_empty_scans >= 3:
                self._topic_snapshot = set()
        current_page = self.page_stack.currentIndex() if hasattr(self, 'page_stack') else None
        if current_page == PAGE_DATA_COLLECTION:
            self._on_data_preflight(prepare_runtime=False, topics=self._topic_snapshot)
        elif current_page == PAGE_SENSORS:
            self._refresh_sensor_runtime_statuses(write_log=False, topics=self._topic_snapshot)
        elif current_page == PAGE_INFERENCE:
            self._refresh_inference_sensor_readiness(topics=self._topic_snapshot)

    def _ros_topics(self):
        command = (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            'ros2 topic list --no-daemon --spin-time 0.2'
        )
        try:
            result = subprocess.run(
                ['bash', '-lc', command],
                env=self._ros_subprocess_environment(),
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return set()
        if result.returncode != 0:
            return set()
        return {
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip().startswith('/')
        }

    def _rate_monitor_warming(self) -> bool:
        started_at = float(getattr(self, '_data_rate_monitor_started_at', 0.0))
        return bool(started_at and time.monotonic() - started_at < 5.0)

    def _start_sensor_rate_monitor(self):
        sources = {}
        for key, control in self.camera_controls.items():
            sources[f'camera_{key}'] = (control['topic'], 'image')
        for key, control in self.tactile_controls.items():
            sources[f'tactile_{key}'] = (control['topic'], 'tactile')
        self._data_rate_monitor_started_at = time.monotonic()
        self._sensor_rate_bridge.start(sources)

    def _start_data_rate_monitor(self):
        self._data_rate_monitor_started_at = time.monotonic()
        compressed = self._camera_config_uses_compressed()
        sources = {}
        for key, control in self.data_source_controls.items():
            if key == 'vr':
                continue
            topic = control['topic']
            if key.startswith('camera_') and compressed:
                topic = f'{topic}/compressed'
            type_name = (
                'compressed_image'
                if key.startswith('camera_') and compressed
                else control['type']
            )
            sources[key] = (topic, type_name)
        # Either controller stream may be launched independently. Keep both
        # subscriptions read-only and present one combined VR rate in the UI.
        sources['vr_left'] = (
            '/left_forward_position_controller/commands', 'array'
        )
        sources['vr_right'] = (
            '/right_forward_position_controller/commands', 'array'
        )
        self._sensor_rate_bridge.start(sources)

    def _restart_data_rate_monitor(self, *_args):
        if (
            hasattr(self, 'page_stack')
            and self.page_stack.currentIndex() == PAGE_DATA_COLLECTION
        ):
            self._start_data_rate_monitor()

    def _on_data_source_rates(self, rates: dict):
        measured = dict(rates)
        measured['vr'] = max(
            float(measured.pop('vr_left', 0.0)),
            float(measured.pop('vr_right', 0.0)),
        )
        self._data_source_rates = measured
        self._refresh_data_source_statuses()
        if hasattr(self, 'inference_sensor_status'):
            self._refresh_inference_sensor_readiness()

    def _data_source_enabled_in_sensor_page(self, key: str) -> bool:
        camera_key = key.removeprefix('camera_')
        if key.startswith('camera_'):
            return self.camera_controls[camera_key]['enabled'].isChecked()
        tactile_key = key.removeprefix('tactile_')
        if key.startswith('tactile_'):
            return self.tactile_controls[tactile_key]['enabled'].isChecked()
        return True

    def _data_source_topic_live(self, key: str, topics: set[str]) -> bool:
        control = self.data_source_controls[key]
        if key == 'vr':
            return any(candidate in topics for candidate in (
                '/left_forward_position_controller/commands',
                '/right_forward_position_controller/commands',
            ))
        topic = control['topic']
        if key.startswith('camera_') and self._camera_config_uses_compressed():
            topic = f'{topic}/compressed'
        return topic in topics

    def _refresh_data_source_statuses(self, topics: set[str] | None = None):
        topics = set(self._topic_snapshot) if topics is None else set(topics)
        target_hz = float(self.spin_data_fps.value())
        for key, control in self.data_source_controls.items():
            if key == 'vr':
                continue
            checkbox = control['checkbox']
            if key == 'lidar':
                checkbox.setChecked(False)
                checkbox.setEnabled(False)
                control['status'].setText('●')
                control['status'].setToolTip('原始点云 · 不写入数据集')
                control['status'].setProperty('state', 'unused')
                control['status'].setStyleSheet('color: #9aa4b2;')
                continue
            live = self._data_source_topic_live(key, topics)
            sensor_enabled = self._data_source_enabled_in_sensor_page(key)
            selectable = control['supported'] and not control['fixed'] and live and sensor_enabled
            if control['fixed']:
                checkbox.setChecked(True)
                checkbox.setEnabled(False)
            else:
                checkbox.setEnabled(selectable or checkbox.isChecked())

            selected = checkbox.isChecked()
            rate = float(self._data_source_rates.get(key, 0.0))
            warming = self._rate_monitor_warming()
            if not selected:
                text, color, state = '未选择', '#9aa4b2', 'unused'
            elif not live or not sensor_enabled:
                text, color, state = '无数据', '#e74c3c', 'error'
            elif rate <= 0.0 and warming:
                text, color, state = '检测中', '#d89b18', 'low'
            elif rate <= 0.0:
                text, color, state = '无数据', '#e74c3c', 'error'
            elif rate >= target_hz * 0.9:
                text, color, state = f'{rate:.1f} Hz', '#2eae67', 'full'
            else:
                text, color, state = f'{rate:.1f} Hz', '#d89b18', 'low'
            control['status'].setText('●')
            control['status'].setToolTip(f'{control["label"]} · {text}')
            control['status'].setProperty('state', state)
            control['status'].setStyleSheet(f'color: {color};')

    def _selected_data_source_keys(self) -> set[str]:
        return {
            key for key, control in self.data_source_controls.items()
            if key != 'vr' and control['supported'] and control['checkbox'].isChecked()
        }

    def _camera_config_uses_compressed(self) -> bool:
        try:
            with open(self.edit_data_camera.text().strip(), encoding='utf-8') as stream:
                config = yaml.safe_load(stream) or {}
            return bool((config.get('defaults') or {}).get('use_compressed', False))
        except (OSError, yaml.YAMLError, AttributeError):
            return False

    def _prepare_data_runtime_schema(self) -> str:
        schema_path = self.edit_data_schema.text().strip()
        with open(schema_path, encoding='utf-8') as stream:
            schema = yaml.safe_load(stream) or {}
        selected = self._selected_data_source_keys()
        camera_mapping = {
            'right_wrist': 'camera_right',
            'left_wrist': 'camera_left',
            'head': 'camera_head',
            'base': 'camera_base',
        }
        cameras = (((schema.get('observations') or {}).get('cameras')) or {})
        for schema_key, source_key in camera_mapping.items():
            if schema_key in cameras:
                cameras[schema_key]['enabled'] = source_key in selected
                cameras[schema_key]['rgb'] = source_key in selected
                cameras[schema_key]['depth'] = False
        chassis = (((schema.get('observations') or {}).get('chassis')) or {})
        for key in ('lio_pose', 'lio_velocity'):
            if key in chassis:
                chassis[key]['enabled'] = 'fast_lio' in selected
        schema['schema_name'] = f"{schema.get('schema_name', 'openflex')}_runtime"
        previous_path = self._data_runtime_schema
        handle = tempfile.NamedTemporaryFile(
            mode='w', suffix='.yaml', prefix='openflex_collection_schema_',
            delete=False, encoding='utf-8',
        )
        with handle:
            yaml.safe_dump(schema, handle, allow_unicode=True, sort_keys=False)
        self._data_runtime_schema = handle.name
        if previous_path and previous_path != handle.name:
            try:
                os.unlink(previous_path)
            except OSError:
                pass
        return handle.name

    def _prepare_data_tactile_config(self) -> str | None:
        selected = self._selected_data_source_keys()
        tactile_keys = {
            'l_l_inner': 'tactile_l_l_inner',
            'l_r_inner': 'tactile_l_r_inner',
            'r_l_inner': 'tactile_r_l_inner',
            'r_r_inner': 'tactile_r_r_inner',
        }
        if not any(source_key in selected for source_key in tactile_keys.values()):
            previous_path = self._tactile_dataset_runtime_config
            self._tactile_dataset_runtime_config = None
            if previous_path:
                try:
                    os.unlink(previous_path)
                except OSError:
                    pass
            return None
        with open(_TACTILE_CONFIG, encoding='utf-8') as stream:
            config = yaml.safe_load(stream) or {}
        for key, source_key in tactile_keys.items():
            if key in config.get('sensors', {}):
                config['sensors'][key]['enabled'] = source_key in selected
        previous_path = self._tactile_dataset_runtime_config
        handle = tempfile.NamedTemporaryFile(
            mode='w', suffix='.yaml', prefix='openflex_collection_tactile_',
            delete=False, encoding='utf-8',
        )
        with handle:
            yaml.safe_dump(config, handle, allow_unicode=True, sort_keys=False)
        self._tactile_dataset_runtime_config = handle.name
        if previous_path and previous_path != handle.name:
            try:
                os.unlink(previous_path)
            except OSError:
                pass
        return handle.name

    def _on_choose_data_schema(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            '选择 Schema 配置',
            self.edit_data_schema.text() or _WORKSPACE_DIR,
            'YAML 文件 (*.yaml *.yml);;所有文件 (*)',
        )
        if path:
            self.edit_data_schema.setText(path)

    def _on_choose_data_camera(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            '选择相机配置',
            self.edit_data_camera.text() or _WORKSPACE_DIR,
            'YAML 文件 (*.yaml *.yml);;所有文件 (*)',
        )
        if path:
            self.edit_data_camera.setText(path)

    def _on_choose_data_output_dir(self):
        path = QFileDialog.getExistingDirectory(
            self,
            '选择数据保存目录',
            self.edit_data_output_dir.text() or _WORKSPACE_DIR,
        )
        if path:
            self.edit_data_output_dir.setText(path)

    @staticmethod
    def _dataset_directory_name(repo_id: str) -> str:
        """Return the dataset portion of a LeRobot repo ID (``owner/name``)."""
        return repo_id.strip().rstrip('/').rsplit('/', 1)[-1]

    def _data_collection_dataset_root(self) -> str:
        """Return the final dataset directory selected by the GUI."""
        parent_dir = (
            self.sim_dataset_root_edit.text().strip()
            if self.runtime_mode == 'simulation'
            else os.path.expanduser(self.edit_data_output_dir.text().strip())
        )
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        return os.path.join(parent_dir, dataset_name) if dataset_name else parent_dir

    def _update_data_output_preview(self, *_args):
        if not hasattr(self, 'data_output_preview'):
            return
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        if dataset_name:
            prefix = '仿真主机保存目录：' if self.runtime_mode == 'simulation' else '最终保存目录：'
            self.data_output_preview.setText(f'{prefix}{self._data_collection_dataset_root()}')
        else:
            self.data_output_preview.setText('请输入数据集名称以确定最终保存目录。')

    def _set_data_collection_progress(self, *, saved: int | None = None,
                                      current: int | None = None,
                                      total: int | None = None,
                                      phase: str | None = None):
        if saved is not None:
            self._data_collection_saved_episodes = max(0, saved)
        if current is not None:
            self._data_collection_current_episode = max(0, current)
        if total is not None:
            self._data_collection_total_episodes = max(0, total)

        total_episodes = self._data_collection_total_episodes
        saved_episodes = self._data_collection_saved_episodes
        current_episode = self._data_collection_current_episode
        if total_episodes and saved_episodes >= total_episodes:
            current_text = '已完成'
        elif current_episode and total_episodes:
            current_text = f'第 {current_episode} 集'
        else:
            current_text = '未开始'
        phase_text = f'（{phase}）' if phase else ''
        self.data_collection_progress.setText(
            f'{saved_episodes} / {total_episodes} 集 · {current_text}{phase_text}'
        )
        if hasattr(self, 'data_progress_bar'):
            self.data_progress_bar.setRange(0, max(total_episodes, 1))
            self.data_progress_bar.setValue(min(saved_episodes, max(total_episodes, 1)))

    def _reset_data_collection_progress(self):
        total = self.spin_data_episodes.value() if hasattr(self, 'spin_data_episodes') else 0
        self._set_data_collection_progress(saved=0, current=0, total=total)

    def _isaacsim_launch_is_active(self) -> bool:
        return (
            self.isaacsim_runner.is_running
            and getattr(self.isaacsim_runner, 'operation', 'launch') == 'launch'
        )

    def _simulation_vla_path(self, path: str) -> str:
        return SimulationTaskCommandBuilder.map_vla_workspace_path(
            path,
            self.sim_vla_workspace_edit.text().strip(),
        )

    def _on_simulation_data_preflight(self) -> bool:
        self._simulation_record_preflight_passed = False
        if not self._isaacsim_launch_is_active():
            self._simulation_record_start_pending = False
            self.data_collection_status.setText('请先在仿真控制页启动 Isaac Sim。')
            self.btn_data_collection_start.setEnabled(False)
            return False
        if self.simulation_record_preflight_runner.is_running:
            return False
        try:
            config = self._simulation_task_config()
            command = SimulationTaskCommandBuilder.build_record_preflight(
                config,
                schema_path=self._simulation_vla_path(self.edit_data_schema.text()),
                camera_path=self._simulation_vla_path(self.edit_data_camera.text()),
                dataset_path=self._data_collection_dataset_root(),
            )
        except (ValueError, OSError) as exc:
            self._simulation_record_start_pending = False
            self.data_collection_status.setText(f'仿真采集配置无效：{exc}')
            self._append_data_collection_log(f'[仿真检查] {exc}')
            self.btn_data_collection_start.setEnabled(False)
            return False
        self.data_config_card.setEnabled(False)
        self.data_collection_status.setText('正在检查仿真传感器、关节/定位数据，以及左右 Pico 控制器的实时位姿…')
        self.data_simulation_preflight_button.setEnabled(False)
        self.btn_data_collection_start.setEnabled(False)
        self._append_data_collection_log('[仿真检查] 正在远程检查 LeRobot、配置文件和 ROS 话题…')
        try:
            self.simulation_record_preflight_runner.start(config, command)
        except (RuntimeError, OSError) as exc:
            self._simulation_record_start_pending = False
            self.data_config_card.setEnabled(True)
            self.data_simulation_preflight_button.setEnabled(True)
            self.data_collection_status.setText(f'仿真采集检查未启动：{exc}')
            self._append_data_collection_log(f'[仿真检查] 未启动：{exc}')
        return False

    def _on_simulation_record_preflight_output(self, text: str):
        self._append_data_collection_log(text.rstrip())

    def _on_simulation_record_preflight_finished(self, code: int):
        self.data_config_card.setEnabled(True)
        self.data_simulation_preflight_button.setEnabled(True)
        passed = code == 0
        self._simulation_record_preflight_passed = passed
        self._set_data_condition_state('schema', passed)
        self._set_data_condition_state('wholebody', passed)
        self._set_data_condition_state('camera', passed)
        self._set_data_condition_state('tactile', None)
        self.data_collection_status.setText(
            '仿真采集检查通过。开始后 60 秒连接窗口内请抓握左右手柄，并确认头部、升降和底盘控制流已启动。' if passed
            else f'仿真采集检查失败（退出码 {code}）；请查看下方日志，确认左右 Pico 位姿以及双臂、头部、升降、底盘动作话题均有实时数据。若缺 Pico 位姿，请在 Pico 控制应用的“ROS PC IP Address”填入仿真日志显示的同一局域网 IPv4（UDP 5100）。'
        )
        self._append_data_collection_log(
            '仿真采集检查通过。' if passed else f'仿真采集检查未通过（退出码 {code}）。'
        )
        self.btn_data_collection_start.setEnabled(
            passed and not self._process_running(self._proc_data_collection)
        )
        if self._simulation_record_start_pending:
            self._simulation_record_start_pending = False
            if passed:
                self._begin_simulation_data_collection()
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()

    def _on_data_preflight(self, prepare_runtime: bool = True, topics: set[str] | None = None):
        if self.runtime_mode == 'simulation':
            return self._on_simulation_data_preflight()
        errors = []
        schema_path = self.edit_data_schema.text().strip()
        camera_path = self.edit_data_camera.text().strip()
        repo_id = self.edit_data_repo.text().strip()
        dataset_name = self._dataset_directory_name(repo_id)
        for label, path in (('Schema 配置', schema_path), ('相机配置', camera_path)):
            if not os.path.isfile(path):
                errors.append(f'{label}不存在')
        if not os.path.isfile(_DATA_COLLECTION_SCRIPT):
            errors.append('采集脚本不存在')
        output_dir = os.path.expanduser(self.edit_data_output_dir.text().strip())
        if not repo_id or not dataset_name or dataset_name in {'.', '..'}:
            errors.append('数据集名称无效')
        if output_dir and not os.path.isdir(output_dir):
            parent = os.path.dirname(os.path.abspath(output_dir))
            if not os.path.isdir(parent):
                errors.append('数据保存路径无效')

        topics = set(self._topic_snapshot) if topics is None else set(topics)
        self._refresh_data_source_statuses(topics)
        selected = self._selected_data_source_keys()
        selected_cameras = selected.intersection({
            'camera_head', 'camera_left', 'camera_right', 'camera_base',
        })
        selected_tactile = selected.intersection({
            'tactile_l_l_inner', 'tactile_l_r_inner',
            'tactile_r_l_inner', 'tactile_r_r_inner',
        })
        if not selected_cameras:
            errors.append('至少选择一路相机')
        if selected_tactile and not os.path.isfile(_TACTILE_CONFIG):
            errors.append('柔电触觉配置不存在')

        failed_sources = []
        for key in selected:
            control = self.data_source_controls[key]
            if (
                not self._data_source_enabled_in_sensor_page(key)
                or not self._data_source_topic_live(key, topics)
                or (
                    float(self._data_source_rates.get(key, 0.0)) <= 0.0
                    and not self._rate_monitor_warming()
                )
            ):
                failed_sources.append(control['label'])

        self._set_data_condition_state('schema', os.path.isfile(schema_path))
        wholebody_ready = (
            self._process_running(self._proc_bringup)
            or '/joint_states' in topics
        )
        self._set_data_condition_state('wholebody', wholebody_ready)
        camera_failed = any(key in selected_cameras for key in failed_sources)
        tactile_failed = any(key in selected_tactile for key in failed_sources)
        self._set_data_condition_state(
            'camera', bool(selected_cameras) and not camera_failed
        )
        self._set_data_condition_state(
            'tactile', None if not selected_tactile else not tactile_failed
        )
        if not wholebody_ready:
            errors.append('整机控制未就绪')
        if failed_sources:
            errors.append('无实时数据：' + '、'.join(failed_sources))

        if errors:
            self.data_collection_status.setText(
                '检查未通过 · ' + '；'.join(dict.fromkeys(errors))
            )
            self.btn_data_collection_start.setEnabled(False)
            return False

        if prepare_runtime:
            try:
                self._prepare_data_runtime_schema()
                self._prepare_data_tactile_config()
            except (OSError, ValueError, TypeError, yaml.YAMLError) as exc:
                self.data_collection_status.setText(
                    f'检查未通过 · 运行时配置生成失败：{exc}'
                )
                self.btn_data_collection_start.setEnabled(False)
                return False
        self.data_collection_status.setText(
            '检查通过，可以开始采集'
        )
        self.btn_data_collection_start.setEnabled(
            not self._process_running(self._proc_data_collection)
        )
        return True

    @staticmethod
    def _camera_topics_ready(topics, compressed: bool | None = None) -> bool:
        """Require all four cameras and match the stream format used by the recorder."""
        camera_names = ('cam_left', 'cam_right', 'cam_head', 'cam_base')
        for name in camera_names:
            raw_topic = f'/{name}/color/image'
            compressed_topic = f'{raw_topic}/compressed'
            if compressed is True and compressed_topic not in topics:
                return False
            if compressed is False and raw_topic not in topics:
                return False
            if compressed is None and raw_topic not in topics and compressed_topic not in topics:
                return False
        return True

    def _data_collection_command(self) -> str:
        """Build the recorder command from the data-collection page fields."""
        bool_value = lambda checked: 'true' if checked else 'false'
        schema_path = shlex.quote(
            self._data_runtime_schema or self.edit_data_schema.text().strip()
        )
        camera_path = shlex.quote(self.edit_data_camera.text().strip())
        repo_id = shlex.quote(self.edit_data_repo.text().strip())
        task = shlex.quote(self.edit_data_task.text().strip())
        dataset_root = shlex.quote(self._data_collection_dataset_root())
        tactile_arg = ''
        selected = self._selected_data_source_keys()
        if any(key.startswith('tactile_') for key in selected):
            tactile_arg = (
                '--robot.tactile_config='
                f'{shlex.quote(self._tactile_dataset_runtime_config or _TACTILE_CONFIG)} '
            )
        return (
            f'cd {shlex.quote(_WORKSPACE_DIR)} && '
            'OPENFLEX_KEY_DEBOUNCE_S=2.0 '
            'OPENFLEX_KEY_MIN_SEGMENT_S=3.0 '
            f'{shlex.quote(_DATA_COLLECTION_SCRIPT)} '
            f'--schema_config={schema_path} '
            f'--camera_config={camera_path} '
            '--robot.type=openarmx_follower_ros2 '
            f'{tactile_arg}'
            '--robot.skip_send_action=true '
            '--teleop.type=openarmx_leader_ros2 '
            '--teleop.ros2.command_timeout_s=0.0 '
            f'--display_data={bool_value(self.chk_data_display.isChecked())} '
            f'--dataset.repo_id={repo_id} '
            f'--dataset.root={dataset_root} '
            '--dataset.push_to_hub=false '
            f'--dataset.num_episodes={self.spin_data_episodes.value()} '
            f'--dataset.fps={self.spin_data_fps.value()} '
            f'--dataset.episode_time_s={self.spin_data_episode_time.value()} '
            f'--dataset.reset_time_s={self.spin_data_reset_time.value()} '
            f'--dataset.single_task={task} '
            '--resume=false'
        )

    def _append_data_collection_log(self, text: str):
        self.data_collection_log.append(text)
        self.data_collection_log.moveCursor(QTextCursor.End)

    def _on_data_collection_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        try:
            text = data.decode('utf-8', errors='replace').rstrip()
        except Exception:
            text = str(data)
        if text:
            self._append_data_collection_log(text)
            self._append_log(text)
            self._update_data_collection_progress_from_output(text)

    def _update_data_collection_progress_from_output(self, text: str):
        """Consume progress markers emitted by the recorder process."""
        marker = re.compile(
            r'OPENFLEX_PROGRESS\s+phase=(?P<phase>\w+)\s+'
            r'saved=(?P<saved>\d+)\s+current=(?P<current>\d+)\s+'
            r'total=(?P<total>\d+)'
        )
        phase_labels = {
            'recording': '录制中',
            'resetting': '复位中',
            'rerecording': '正在重录',
            'saved': '已保存',
            'stopped': '已停止',
        }
        for match in marker.finditer(text):
            self._set_data_collection_progress(
                saved=int(match.group('saved')),
                current=int(match.group('current')),
                total=int(match.group('total')),
                phase=phase_labels.get(match.group('phase'), match.group('phase')),
            )

        if 'right arrow; requesting segment exit' in text:
            self._set_data_collection_progress(phase='正在保存当前集')
        elif 'left arrow; requesting episode rerecord' in text:
            self._set_data_collection_progress(phase='正在放弃并重录当前集')

    def _confirm_and_prepare_data_collection_target(self) -> bool:
        """Confirm and remove exactly the selected dataset directory, if present."""
        parent_text = os.path.expanduser(self.edit_data_output_dir.text().strip())
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        if not parent_text or not dataset_name or dataset_name in {'.', '..'}:
            QMessageBox.warning(self, '保存路径无效', '请先填写有效的数据保存目录和数据集名称。')
            return False
        parent = Path(parent_text).resolve(strict=False)
        if parent == Path(parent.anchor):
            QMessageBox.warning(self, '保存路径无效', '不能把文件系统根目录作为数据保存目录。')
            return False
        target = parent / dataset_name
        if target.parent != parent or target.name != dataset_name:
            QMessageBox.warning(self, '保存路径无效', '目标数据集目录不在所选保存目录内。')
            return False
        if not os.path.lexists(target):
            return True
        if target.is_symlink() or not target.is_dir():
            QMessageBox.warning(self, '目标路径不可用', f'目标路径已存在但不是普通文件夹，未进行删除：\n{target}')
            return False
        answer = QMessageBox.question(
            self, '数据集已存在', f'目标数据集目录已存在：\n{target}\n\n是否删除后重新采集？',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            self._append_data_collection_log('已取消采集：目标数据集目录已存在。')
            self.data_collection_status.setText('已取消 · 目标数据集已存在')
            return False
        try:
            shutil.rmtree(target)
        except OSError as exc:
            QMessageBox.warning(self, '删除失败', f'无法删除目标数据集目录：\n{exc}')
            self._append_data_collection_log(f'启动取消：目标目录删除失败：{exc}')
            self.data_collection_status.setText('启动失败 · 无法删除已有数据集')
            return False
        self._append_data_collection_log(f'已删除已有目标目录：{target}')
        return True
    def _on_start_data_collection(self):
        if self._deployment_blocks_action('开始数据采集'):
            return
        if self._process_running(self._proc_data_management):
            self.data_collection_status.setText('请先等待数据管理操作结束')
            return
        if self._process_running(self._proc_data_collection):
            self.data_collection_status.setText('数据采集已在运行中。')
            return
        if self.runtime_mode == 'simulation':
            if self.simulation_inference_runner.is_running:
                self.data_collection_status.setText('请先停止当前仿真推理任务。')
                return
            if self._simulation_record_preflight_passed:
                self._begin_simulation_data_collection()
            else:
                self._simulation_record_start_pending = True
                self._on_simulation_data_preflight()
            return
        if not self._on_data_preflight():
            return
        if not self._confirm_and_prepare_data_collection_target():
            return

        self.data_collection_log.clear()
        self._set_data_collection_progress(
            saved=0,
            current=1,
            total=self.spin_data_episodes.value(),
            phase='正在启动',
        )
        self._append_data_collection_log('正在启动 LeRobot 数据采集进程...')
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda: self._on_data_collection_output(proc)
        )
        proc.finished.connect(
            lambda code, status: self._on_data_collection_finished(code, status)
        )
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('setsid', ['--wait', 'bash', '-c', self._data_collection_command()])
        if not proc.waitForStarted(5000):
            self.data_collection_status.setText('数据采集进程启动失败，请查看采集日志。')
            self._append_data_collection_log('启动失败：无法创建数据采集进程。')
            self._set_data_collection_running_ui(False)
            return
        self._proc_data_collection = proc
        self._set_data_collection_running_ui(True)
        self.data_collection_status.setText('采集中 · 可使用停止按钮结束')
        self._append_data_collection_log(
            f'数据采集已启动 (PID: {proc.processId()})。'
        )

    def _begin_simulation_data_collection(self):
        if self._process_running(self._proc_data_collection):
            return
        try:
            config = self._simulation_task_config()
            command = SimulationTaskCommandBuilder.build_record(
                config,
                schema_path=self._simulation_vla_path(self.edit_data_schema.text()),
                camera_path=self._simulation_vla_path(self.edit_data_camera.text()),
                dataset_repo_id=self.edit_data_repo.text().strip(),
                dataset_path=self._data_collection_dataset_root(),
                task=self.edit_data_task.text(),
                episodes=self.spin_data_episodes.value(),
                fps=self.spin_data_fps.value(),
                episode_time_s=self.spin_data_episode_time.value(),
                reset_time_s=self.spin_data_reset_time.value(),
            )
        except (ValueError, OSError) as exc:
            self.data_collection_status.setText(f'仿真采集配置无效：{exc}')
            self._append_data_collection_log(f'[仿真采集] {exc}')
            return
        self.data_collection_log.clear()
        self._set_data_collection_progress(
            saved=0, current=1, total=self.spin_data_episodes.value(), phase='正在启动'
        )
        self._simulation_record_stop_requested = False
        self._append_data_collection_log(
            f'[仿真采集] 目标：{self.simulation_target_combo.currentText()}；'
            f'数据目录：{self._data_collection_dataset_root()}'
        )
        self._append_data_collection_log(
            '确认使用仿真 VR 控制；采集进程只记录动作，不向真机发送指令。'
        )
        try:
            self.simulation_record_runner.start(config, command)
        except (RuntimeError, OSError) as exc:
            self.data_collection_status.setText(f'仿真采集未启动：{exc}')
            self._append_data_collection_log(f'[仿真采集] 启动失败：{exc}')
            return
        self._proc_data_collection = self.simulation_record_runner.process
        self._set_data_collection_running_ui(True)
        self.data_collection_status.setText(
            '正在等待 VLA 遥操作动作流（最长 60 秒）· 抓握左右手柄，并确认头部、升降和底盘控制已启动。'
        )
        self._append_data_collection_log('[仿真采集] LeRobot 录制进程已启动。')

    def _on_simulation_record_output(self, text: str):
        for line in text.splitlines():
            self._append_data_collection_log(line)
            self._append_log(line)
            self._update_data_collection_progress_from_output(line)

    def _on_simulation_record_finished(self, code: int):
        stopped = self._simulation_record_stop_requested or code in (130, -2)
        message = (
            '仿真数据采集已停止；已保存回合保留。' if stopped
            else '仿真数据采集已完成。' if code == 0
            else f'仿真数据采集失败（退出码 {code}），请检查采集日志。'
        )
        self._simulation_record_stop_requested = False
        self._proc_data_collection = None
        self.data_collection_status.setText(message)
        self._set_data_collection_progress(phase='已结束')
        self._append_data_collection_log(message)
        self._set_data_collection_running_ui(False, start_enabled=self._simulation_record_preflight_passed)
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()
        if self._shutdown_all_pending:
            QTimer.singleShot(0, self._continue_shutdown_all)

    def _on_stop_data_collection(self):
        if self.runtime_mode == 'simulation' and self.simulation_record_runner.is_running:
            self._simulation_record_stop_requested = True
            self.data_collection_status.setText('正在停止仿真数据采集…')
            self.btn_data_collection_stop.setEnabled(False)
            self.simulation_record_runner.stop()
            return
        if not self._process_running(self._proc_data_collection):
            self.data_collection_status.setText('数据采集未在运行。')
            self.btn_data_collection_stop.setEnabled(False)
            return
        self.data_collection_status.setText('正在停止数据采集...')
        self.btn_data_collection_stop.setEnabled(False)
        pid = self._proc_data_collection.processId()
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError, OSError):
                self._proc_data_collection.terminate()
        else:
            self._proc_data_collection.terminate()
        QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, self._force_kill_data_collection)

    def _force_kill_data_collection(self):
        if self.runtime_mode == 'simulation' and self.simulation_record_runner.is_running:
            self._append_data_collection_log('仿真采集进程未响应中断，正在请求强制停止。')
            self.simulation_record_runner.force_stop()
            return
        if self._process_running(self._proc_data_collection):
            self._append_data_collection_log('采集进程未响应 SIGINT，正在强制终止。')
            pid = self._proc_data_collection.processId()
            if pid:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            self._proc_data_collection.kill()

    def _on_data_collection_finished(self, code, status):
        if code == 0:
            message = '数据采集已结束。'
        elif code == -2:
            message = '数据采集已停止。'
        else:
            message = f'数据采集退出 (code={code})，请查看采集日志。'
        self.data_collection_status.setText(message)
        self._set_data_collection_progress(phase='已结束')
        self._append_data_collection_log(message)
        self._set_data_collection_running_ui(False)
        self._reset_data_condition_status()
        self.data_collection_status.setText(f'{message} 等待自动检查后可开始下一次采集。')
        self._proc_data_collection = None
        if self._shutdown_all_pending:
            QTimer.singleShot(0, self._continue_shutdown_all)

    def _on_shutdown_all(self):
        """Stop the complete collection stack in a hardware-safe order."""
        if self._shutdown_all_pending:
            return
        self._shutdown_all_pending = True
        self.btn_shutdown_all.setEnabled(False)
        self._auto_start_vr_pending = False
        self._log('正在关闭数据采集相关服务...')
        self._append_data_collection_log('正在关闭数据采集相关服务...')

        # Let the recorder discard its current unsaved episode before its
        # input topics disappear. The finished callback resumes shutdown.
        if self._process_running(self._proc_data_collection):
            self._on_stop_data_collection()
            return
        self._continue_shutdown_all()

    def _continue_shutdown_all(self):
        if not self._shutdown_all_pending:
            return

        if self._process_running(self._proc_video):
            self._on_stop_video()
        if self._process_running(self._proc_fast_lio):
            self._on_stop_fast_lio()
        if self._process_running(self._proc_lidar):
            self._on_stop_lidar_viewer()
        if self._process_running(self._proc_tactile):
            self._on_stop_tactile()
        if self._camera_process_running():
            self._on_stop_camera_viewer()

        if self._combined_start_active:
            self._on_stop_bringup_vr()
        else:
            if self._process_running(self._proc_vr):
                self._on_stop_vr()
            if self._process_running(self._proc_bringup):
                self._on_stop_bringup()
            elif self._process_running(self._proc_battery):
                self._stop_battery_monitor()

        QTimer.singleShot(250, self._poll_shutdown_all_finished)

    def _poll_shutdown_all_finished(self):
        if not self._shutdown_all_pending:
            return
        processes = (
            self._proc_data_collection,
            self._proc_bringup,
            self._proc_battery,
            self._proc_vr,
            self._proc_video,
            self._proc_camera_ros,
            self._proc_camera,
            self._proc_lidar,
            self._proc_fast_lio,
            self._proc_tactile,
        )
        if any(self._process_running(proc) for proc in processes):
            QTimer.singleShot(250, self._poll_shutdown_all_finished)
            return

        self._shutdown_all_pending = False
        self.btn_shutdown_all.setEnabled(True)
        message = '数据采集相关服务已全部关闭。'
        self._log_ok(message)
        self._append_data_collection_log(message)

    def _build_training_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName('trainingPage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 24, 28, 28)
        root.setSpacing(14)

        title = QLabel('模型训练')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        root.addWidget(title)
        subtitle = QLabel('检查目标训练环境后，可上传本机数据，也可从仿真主机流式复制数据集到当前训练机，再启动训练并取回模型。')
        subtitle.setObjectName('pageSubtitle')
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        target_card = QFrame()
        target_card.setObjectName('sensorCard')
        target_layout = QGridLayout(target_card)
        target_layout.setContentsMargins(20, 18, 20, 18)
        target_layout.setHorizontalSpacing(10)
        target_layout.addWidget(QLabel('训练环境'), 0, 0)
        self.training_server_combo = QComboBox()
        self.training_server_combo.setObjectName('trainingServerCombo')
        self.training_server_combo.currentIndexChanged.connect(self._on_training_server_changed)
        target_layout.addWidget(self.training_server_combo, 0, 1, 1, 2)
        self.btn_training_connect = self._button('连接', 'primary')
        self.btn_training_connect.setObjectName('trainingConnectButton')
        self.btn_training_connect.clicked.connect(self._connect_training_server)
        target_layout.addWidget(self.btn_training_connect, 0, 3)
        self.btn_training_server_settings = self._button('服务器配置', 'secondary')
        self.btn_training_server_settings.clicked.connect(self._configure_training_servers)
        target_layout.addWidget(self.btn_training_server_settings, 0, 4)
        self.training_connection_status = QLabel('未连接')
        self.training_connection_status.setObjectName('trainingConnectionStatus')
        target_layout.addWidget(self.training_connection_status, 1, 1, 1, 4)
        root.addWidget(target_card)

        workflow_card = QGroupBox('训练流程')
        workflow_layout = QGridLayout(workflow_card)
        workflow_layout.setHorizontalSpacing(10)
        workflow_layout.setVerticalSpacing(10)
        workflow_layout.addWidget(QLabel('本地数据集'), 0, 0)
        self.training_dataset_edit = QLineEdit()
        self.training_dataset_edit.setObjectName('trainingDatasetPath')
        self.training_dataset_edit.setPlaceholderText('选择已整理好的 LeRobot 数据集目录')
        workflow_layout.addWidget(self.training_dataset_edit, 0, 1, 1, 3)
        choose_dataset = self._button('选择', 'secondary')
        self.training_dataset_browse_button = choose_dataset
        choose_dataset.clicked.connect(self._choose_training_dataset)
        workflow_layout.addWidget(choose_dataset, 0, 4)
        self.training_dataset_remote_check = QCheckBox('数据已在训练服务器')
        self.training_dataset_remote_check.setObjectName('trainingDatasetRemote')
        self.training_dataset_remote_check.setToolTip(
            '勾选后将直接使用训练服务器上的路径，不再上传或校验本机目录。'
        )
        self.training_dataset_remote_check.toggled.connect(
            self._on_training_dataset_location_changed
        )
        workflow_layout.addWidget(self.training_dataset_remote_check, 0, 5)
        workflow_layout.addWidget(QLabel('数据集 ID'), 1, 0)
        self.training_repo_id_edit = QLineEdit()
        self.training_repo_id_edit.setObjectName('trainingDatasetRepoId')
        self.training_repo_id_edit.setPlaceholderText('例如 your_name/pick_cube')
        workflow_layout.addWidget(self.training_repo_id_edit, 1, 1)
        workflow_layout.addWidget(QLabel('模型类型'), 1, 2)
        self.training_model_combo = QComboBox()
        self.training_model_combo.setObjectName('trainingModelCombo')
        self.training_model_combo.addItems(['ACT', 'Pi0', 'Pi0.5', 'XVLA'])
        self.training_model_combo.currentTextChanged.connect(self._on_training_model_changed)
        workflow_layout.addWidget(self.training_model_combo, 1, 3, 1, 2)
        self.training_pretrained_label = QLabel('预训练模型路径')
        workflow_layout.addWidget(self.training_pretrained_label, 2, 0)
        self.training_pretrained_path_edit = QLineEdit()
        self.training_pretrained_path_edit.setObjectName('trainingPretrainedPath')
        self.training_pretrained_path_edit.setPlaceholderText('Pi0 / Pi0.5 / XVLA 必填')
        workflow_layout.addWidget(self.training_pretrained_path_edit, 2, 1, 1, 4)
        self.training_tokenizer_label = QLabel('XVLA tokenizer')
        workflow_layout.addWidget(self.training_tokenizer_label, 3, 0)
        self.training_tokenizer_path_edit = QLineEdit()
        self.training_tokenizer_path_edit.setObjectName('trainingTokenizerPath')
        self.training_tokenizer_path_edit.setPlaceholderText('仅 XVLA 必填')
        workflow_layout.addWidget(self.training_tokenizer_path_edit, 3, 1, 1, 4)
        workflow_layout.addWidget(QLabel('训练步数'), 4, 0)
        self.training_steps_spin = QSpinBox()
        self.training_steps_spin.setRange(1, 10_000_000)
        self.training_steps_spin.setValue(50_000)
        workflow_layout.addWidget(self.training_steps_spin, 4, 1)
        workflow_layout.addWidget(QLabel('Batch size'), 4, 2)
        self.training_batch_spin = QSpinBox()
        self.training_batch_spin.setRange(1, 4096)
        self.training_batch_spin.setValue(8)
        workflow_layout.addWidget(self.training_batch_spin, 4, 3)
        workflow_layout.addWidget(QLabel('本机 Conda 环境'), 5, 0)
        self.training_local_environment_edit = QLineEdit(
            str(self.settings.value(TRAINING_LOCAL_ENV_SETTING_KEY, '') or '')
        )
        self.training_local_environment_edit.setObjectName('trainingLocalEnvironment')
        self.training_local_environment_edit.setPlaceholderText('例如 lerobot-act；留空使用当前 PATH')
        self.training_local_environment_edit.editingFinished.connect(self._save_training_local_environment)
        workflow_layout.addWidget(self.training_local_environment_edit, 5, 1, 1, 4)
        workflow_layout.addWidget(QLabel('输出目录'), 6, 0)
        self.training_output_edit = QLineEdit()
        self.training_output_edit.setObjectName('trainingOutputPath')
        self.training_output_edit.setPlaceholderText('本地或服务器上的训练输出目录')
        workflow_layout.addWidget(self.training_output_edit, 6, 1, 1, 4)
        self.btn_training_use_sim_dataset = self._button('使用仿真采集数据', 'secondary')
        self.btn_training_use_sim_dataset.setObjectName('trainingUseSimulationDatasetButton')
        self.btn_training_use_sim_dataset.setToolTip(
            '切换到当前仿真主机作为训练环境，并直接读取刚采集的数据集。'
        )
        self.btn_training_use_sim_dataset.clicked.connect(self._use_simulation_dataset_for_training)
        workflow_layout.addWidget(self.btn_training_use_sim_dataset, 6, 5)
        root.addWidget(workflow_card)

        action_card = QGroupBox('操作')
        action_layout = QHBoxLayout(action_card)
        self.btn_training_upload = self._button('上传数据', 'secondary')
        self.btn_training_upload.clicked.connect(self._upload_training_dataset)
        self.btn_training_transfer_sim_dataset = self._button('复制仿真数据到训练机', 'secondary')
        self.btn_training_transfer_sim_dataset.setObjectName('trainingTransferSimulationDatasetButton')
        self.btn_training_transfer_sim_dataset.setVisible(False)
        self.btn_training_transfer_sim_dataset.setToolTip(
            '将仿真主机上的完整 LeRobot 数据集通过本机 SSH 管道复制到当前远程训练机；不占用本机磁盘，目标已存在时拒绝覆盖。'
        )
        self.btn_training_transfer_sim_dataset.clicked.connect(
            self._transfer_simulation_dataset_to_training_server
        )
        self.btn_training_env = self._button('检查环境', 'secondary')
        self.btn_training_env.clicked.connect(self._check_training_environment)
        self.btn_training_start = self._button('开始训练', 'primary')
        self.btn_training_start.clicked.connect(self._start_training)
        self.btn_training_stop = self._button('停止训练', 'danger')
        self.btn_training_stop.clicked.connect(self._stop_training)
        self.btn_training_download = self._button('下载模型', 'secondary')
        self.btn_training_download.clicked.connect(self._download_training_model)
        for button in (self.btn_training_upload, self.btn_training_transfer_sim_dataset,
                       self.btn_training_env, self.btn_training_start,
                       self.btn_training_stop, self.btn_training_download):
            action_layout.addWidget(button)
        root.addWidget(action_card)
        self.training_progress = QProgressBar()
        self.training_progress.setObjectName('trainingProgress')
        self.training_progress.setRange(0, 0)
        self.training_progress.setVisible(False)
        root.addWidget(self.training_progress)
        training_log_card, self.training_log, _ = self._build_log_panel(
            '训练日志', 'trainingLogCard', 'trainingLog',
            '训练进程、检查和数据传输输出将在这里显示。',
        )
        root.addWidget(training_log_card, 1)
        self._on_training_model_changed(self.training_model_combo.currentText())
        self._on_training_dataset_location_changed(self.training_dataset_remote_check.isChecked())
        self._set_training_controls_enabled(False)
        self._refresh_training_server_combo()
        return page

    def _build_inference_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName('inferencePage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 22, 28, 20)
        root.setSpacing(14)

        header = QFrame()
        header.setObjectName('inferenceHeader')
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 2)
        title_stack = QVBoxLayout()
        title = QLabel('模型推理')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        subtitle = QLabel('选择模型、启动输入传感器并运行推理。')
        subtitle.setObjectName('pageSubtitle')
        subtitle.setWordWrap(True)
        title_stack.addWidget(title)
        title_stack.addWidget(subtitle)
        header_layout.addLayout(title_stack, 1)
        root.addWidget(header)

        content = QWidget()
        content.setObjectName('inferenceContent')
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 4, 0)
        content_layout.setSpacing(12)

        model_card = QFrame()
        self.inference_model_card = model_card
        model_card.setObjectName('inferenceModelCard')
        model_card.setProperty('workflowCard', True)
        model_card_layout = QVBoxLayout(model_card)
        model_card_layout.setContentsMargins(14, 12, 14, 14)
        model_card_layout.setSpacing(10)
        model_title = QLabel('模型配置')
        model_title.setObjectName('cardTitle')
        model_card_layout.addWidget(model_title)
        model_layout = QGridLayout()
        model_layout.setHorizontalSpacing(10)
        model_layout.setVerticalSpacing(8)
        model_card_layout.addLayout(model_layout)
        model_layout.addWidget(QLabel('模型目录'), 0, 0)
        self.inference_model_path_edit = QLineEdit(os.path.join(_WORKSPACE_DIR, 'outputs'))
        self.inference_model_path_edit.setObjectName('inferenceModelPath')
        self.inference_model_path_edit.setPlaceholderText('例如：/home/user/openflex_ws/outputs')
        model_layout.addWidget(self.inference_model_path_edit, 0, 1)
        model_browse = self._button('选择目录', 'secondary')
        self.inference_model_browse_button = model_browse
        model_browse.setObjectName('inferenceModelBrowseButton')
        model_browse.clicked.connect(self._choose_inference_model)
        model_layout.addWidget(model_browse, 0, 2)
        refresh_models = self._button('刷新', 'secondary')
        self.inference_model_refresh_button = refresh_models
        refresh_models.setObjectName('inferenceModelRefreshButton')
        refresh_models.setToolTip('重新扫描模型和 checkpoint')
        refresh_models.clicked.connect(self._refresh_inference_model_catalog)
        model_layout.addWidget(refresh_models, 0, 3)

        model_layout.addWidget(QLabel('模型'), 1, 0)
        self.inference_experiment_combo = QComboBox()
        self.inference_experiment_combo.setObjectName('inferenceExperiment')
        self.inference_experiment_combo.addItem('请选择模型', None)
        self.inference_experiment_combo.currentIndexChanged.connect(
            self._on_inference_experiment_changed
        )
        model_layout.addWidget(self.inference_experiment_combo, 1, 1)
        model_layout.addWidget(QLabel('Checkpoint'), 1, 2)
        self.inference_checkpoint_combo = QComboBox()
        self.inference_checkpoint_combo.setObjectName('inferenceCheckpoint')
        self.inference_checkpoint_combo.addItem('请先选择模型', None)
        self.inference_checkpoint_combo.currentIndexChanged.connect(
            self._on_inference_checkpoint_changed
        )
        model_layout.addWidget(self.inference_checkpoint_combo, 1, 3)

        model_type_label = QLabel('请选择模型和 checkpoint')
        model_type_label.setObjectName('inferenceDetectedModel')
        model_type_label.setWordWrap(True)
        self.inference_detected_model = model_type_label
        model_layout.addWidget(model_type_label, 2, 0, 1, 4)

        inputs_card = QFrame()
        self.inference_inputs_card = inputs_card
        inputs_card.setObjectName('inferenceInputsCard')
        inputs_layout = QGridLayout(inputs_card)
        inputs_layout.setContentsMargins(10, 6, 10, 6)
        inputs_layout.setHorizontalSpacing(14)
        inputs_layout.setVerticalSpacing(4)
        inputs_layout.addWidget(QLabel('自动解析的输入'), 0, 0, 1, 4)
        self.inference_input_summary = QLabel('等待选择 checkpoint')
        self.inference_input_summary.setObjectName('inferenceInputSummary')
        self.inference_input_summary.setWordWrap(True)
        inputs_layout.addWidget(self.inference_input_summary, 1, 0, 1, 4)
        self.inference_schema_edit = QLineEdit('auto')
        self.inference_schema_edit.setObjectName('inferenceSchemaPath')
        self.inference_schema_edit.setReadOnly(True)
        self.inference_camera_edit = QLineEdit('auto')
        self.inference_camera_edit.setObjectName('inferenceCameraConfig')
        self.inference_camera_edit.setReadOnly(True)
        model_layout.addWidget(inputs_card, 3, 0, 1, 4)

        model_hint = QLabel('选择 checkpoint 后自动解析输入。')
        model_hint.setObjectName('inferenceHint')
        model_hint.setWordWrap(True)
        model_layout.addWidget(model_hint, 4, 0, 1, 4)

        sensor_card = QFrame()
        sensor_card.setObjectName('inferenceSensorsCard')
        sensor_card.setProperty('workflowCard', True)
        sensor_layout = QVBoxLayout(sensor_card)
        sensor_layout.setContentsMargins(14, 12, 14, 14)
        sensor_layout.setSpacing(8)
        self.inference_sensors_card = sensor_card
        sensor_title = QLabel('推理检查')
        sensor_title.setObjectName('cardTitle')
        sensor_layout.addWidget(sensor_title)
        sensor_hint = QLabel('检查模型、整机控制及当前 checkpoint 所需的输入传感器。')
        sensor_hint.setObjectName('inferenceHint')
        sensor_hint.setWordWrap(True)
        sensor_layout.addWidget(sensor_hint)
        sensor_actions = QHBoxLayout()
        self.inference_sensor_prepare_button = self._button('启动所需传感器', 'primary')
        self.inference_sensor_prepare_button.setObjectName('inferenceSensorPrepareButton')
        self.inference_sensor_prepare_button.setToolTip(
            '启动或创建推理需要的传感器，不启动整机控制'
        )
        self.inference_sensor_prepare_button.clicked.connect(
            self._on_prepare_inference_sensors
        )
        self.inference_sensor_status = QLabel('未准备')
        self.inference_sensor_status.setObjectName('inferenceSensorStatus')
        self.inference_sensor_status.setWordWrap(True)
        sensor_actions.addWidget(self.inference_sensor_prepare_button)
        self.inference_sensor_close_button = self._button('一键关闭', 'secondary')
        self.inference_sensor_close_button.setObjectName('inferenceSensorCloseButton')
        self.inference_sensor_close_button.setToolTip('仅关闭本页启动的传感器，不影响原有运行中的设备')
        self.inference_sensor_close_button.clicked.connect(self._on_close_inference_sensors)
        sensor_actions.addWidget(self.inference_sensor_close_button)
        sensor_actions.addWidget(self.inference_sensor_status, 1)
        sensor_layout.addLayout(sensor_actions)
        self.inference_sensor_condition_labels = {}
        condition_layout = QGridLayout()
        self.inference_sensor_check_grid = condition_layout
        condition_layout.setHorizontalSpacing(10)
        condition_layout.setVerticalSpacing(8)
        for key, title in (
            ('model', '模型 / Checkpoint'),
            ('wholebody', '整机控制'),
            ('camera', '相机'),
            ('tactile', '触觉'),
            ('radar', '雷达'),
            ('localization', '定位'),
        ):
            condition_row = QFrame()
            condition_row.setObjectName(f'inferenceCheckCard{key.title()}')
            condition_row.setProperty('workflowCard', True)
            condition_row_layout = QHBoxLayout(condition_row)
            condition_row_layout.setContentsMargins(10, 6, 10, 6)
            condition_title = QLabel(title)
            condition_title.setObjectName('cardCopy')
            condition_row_layout.addWidget(condition_title, 1)
            condition_state = QLabel('等待 checkpoint')
            condition_state.setObjectName(f'inferenceSensorCondition{key.title()}')
            condition_state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            condition_state.setProperty('state', 'unknown')
            self.inference_sensor_condition_labels[key] = condition_state
            condition_row_layout.addWidget(condition_state)
            row, column = divmod(len(self.inference_sensor_condition_labels) - 1, 2)
            condition_layout.addWidget(condition_row, row, column)
        sensor_layout.addLayout(condition_layout)
        self.inference_sensor_detail = QLabel('等待选择 checkpoint')
        self.inference_sensor_detail.setObjectName('inferenceSensorDetail')
        self.inference_sensor_detail.setWordWrap(True)
        sensor_layout.addWidget(self.inference_sensor_detail)

        task_card = QFrame()
        self.inference_task_card = task_card
        self.inference_topology_card = task_card
        task_card.setObjectName('inferenceTaskCard')
        task_card.setProperty('workflowCard', True)
        task_card_layout = QVBoxLayout(task_card)
        task_card_layout.setContentsMargins(14, 12, 14, 14)
        task_card_layout.setSpacing(10)
        task_title = QLabel('推理配置')
        task_title.setObjectName('cardTitle')
        task_card_layout.addWidget(task_title)
        task_layout = QGridLayout()
        task_layout.setHorizontalSpacing(10)
        task_layout.setVerticalSpacing(8)
        task_card_layout.addLayout(task_layout)
        task_layout.addWidget(QLabel('推理名称'), 0, 0)
        self.inference_name_edit = QLineEdit('inference_run')
        self.inference_name_edit.setObjectName('inferenceName')
        self.inference_name_edit.setPlaceholderText('例如：pick_test06_real_001')
        task_layout.addWidget(self.inference_name_edit, 0, 1, 1, 2)
        task_layout.addWidget(QLabel('任务指令'), 0, 3)
        self.inference_task_edit = QLineEdit()
        self.inference_task_edit.setObjectName('inferenceTask')
        self.inference_task_edit.setPlaceholderText('例如：pick up the object')
        task_layout.addWidget(self.inference_task_edit, 0, 4, 1, 4)
        task_layout.addWidget(QLabel('运行拓扑'), 1, 0)
        self.inference_topology_combo = QComboBox()
        self.inference_topology_combo.setObjectName('inferenceTopologyCombo')
        self.inference_topology_combo.addItem('本机同步', 'sync_local')
        self.inference_topology_combo.addItem('本机异步', 'async_local')
        self.inference_topology_combo.addItem('远程异步', 'async_remote')
        task_layout.addWidget(self.inference_topology_combo, 1, 1, 1, 7)
        self.inference_server_host_label = QLabel('服务主机')
        task_layout.addWidget(self.inference_server_host_label, 2, 0)
        self.inference_server_host_edit = QLineEdit('127.0.0.1')
        self.inference_server_host_edit.setObjectName('inferenceServerHost')
        self.inference_server_host_edit.setPlaceholderText('机器人可访问的主机地址')
        task_layout.addWidget(self.inference_server_host_edit, 2, 1, 1, 2)
        self.inference_server_port_label = QLabel('端口')
        task_layout.addWidget(self.inference_server_port_label, 2, 3)
        self.inference_server_port_spin = QSpinBox()
        self.inference_server_port_spin.setObjectName('inferenceServerPort')
        self.inference_server_port_spin.setRange(1, 65535)
        self.inference_server_port_spin.setValue(8080)
        task_layout.addWidget(self.inference_server_port_spin, 2, 4, 1, 4)
        task_layout.addWidget(QLabel('评估数据集 ID'), 3, 0)
        self.inference_dataset_edit = QLineEdit('local/eval_openflex_policy')
        self.inference_dataset_edit.setObjectName('inferenceDatasetRepo')
        task_layout.addWidget(self.inference_dataset_edit, 3, 1, 1, 7)
        task_layout.addWidget(QLabel('评估数据目录'), 4, 0)
        self.inference_output_edit = QLineEdit(os.path.join(_WORKSPACE_DIR, 'datasets', 'inference'))
        self.inference_output_edit.setObjectName('inferenceOutputDirectory')
        output_browse = self._button('…', 'secondary')
        output_browse.setObjectName('inferenceOutputBrowseButton')
        output_browse.setFixedWidth(36)
        output_browse.setToolTip('选择评估数据保存目录')
        output_browse.clicked.connect(self._choose_inference_output_dir)
        task_layout.addWidget(self.inference_output_edit, 4, 1, 1, 6)
        task_layout.addWidget(output_browse, 4, 7)
        self.inference_save_checkbox = QCheckBox('保存评估数据')
        self.inference_save_checkbox.setObjectName('inferenceSaveData')
        self.inference_save_checkbox.setChecked(True)
        self.inference_save_checkbox.toggled.connect(self._on_inference_save_toggled)
        task_layout.addWidget(self.inference_save_checkbox, 5, 0, 1, 2)
        self.inference_push_checkbox = QCheckBox('上传到 Hugging Face Hub')
        self.inference_push_checkbox.setObjectName('inferencePushToHub')
        self.inference_push_checkbox.setChecked(False)
        task_layout.addWidget(self.inference_push_checkbox, 5, 2, 1, 3)
        task_layout.addWidget(QLabel('策略设备'), 6, 0)
        self.inference_device_combo = QComboBox()
        self.inference_device_combo.setObjectName('inferenceDevice')
        self.inference_device_combo.addItems(['自动选择', 'CPU', 'CUDA'])
        task_layout.addWidget(self.inference_device_combo, 6, 1)
        task_layout.addWidget(QLabel('回合数'), 6, 2)
        self.inference_episodes_spin = QSpinBox()
        self.inference_episodes_spin.setObjectName('inferenceEpisodes')
        self.inference_episodes_spin.setRange(1, 1000)
        self.inference_episodes_spin.setValue(1)
        task_layout.addWidget(self.inference_episodes_spin, 6, 3)
        task_layout.addWidget(QLabel('单回合时长 (s)'), 6, 4)
        self.inference_episode_time_spin = QSpinBox()
        self.inference_episode_time_spin.setObjectName('inferenceEpisodeTime')
        self.inference_episode_time_spin.setRange(1, 3600)
        self.inference_episode_time_spin.setValue(120)
        task_layout.addWidget(self.inference_episode_time_spin, 6, 5)
        task_layout.addWidget(QLabel('FPS'), 6, 6)
        self.inference_fps_spin = QSpinBox()
        self.inference_fps_spin.setObjectName('inferenceFps')
        self.inference_fps_spin.setRange(1, 120)
        self.inference_fps_spin.setValue(15)
        task_layout.addWidget(self.inference_fps_spin, 6, 7)
        content_layout.addWidget(model_card)
        content_layout.addWidget(task_card)
        content_layout.addWidget(sensor_card)

        runtime_card = QFrame()
        self.inference_runtime_card = runtime_card
        runtime_card.setObjectName('inferenceRuntimeCard')
        runtime_card.setProperty('workflowCard', True)
        runtime_layout = QVBoxLayout(runtime_card)
        runtime_layout.setContentsMargins(14, 12, 14, 14)
        runtime_layout.setSpacing(8)
        runtime_title = QLabel('推理进度')
        runtime_title.setObjectName('cardTitle')
        runtime_layout.addWidget(runtime_title)
        self.inference_runtime_status = QLabel('请选择模型并启动所需传感器。')
        self.inference_runtime_status.setObjectName('inferenceRuntimeStatus')
        self.inference_runtime_status.setWordWrap(True)
        runtime_layout.addWidget(self.inference_runtime_status)
        self.inference_start_button = self._button('开始推理', 'primary')
        self.inference_start_button.setObjectName('inferenceStartButton')
        self.inference_pause_button = self._button('暂停', 'secondary')
        self.inference_pause_button.setObjectName('inferencePauseButton')
        self.inference_resume_button = self._button('继续', 'secondary')
        self.inference_resume_button.setObjectName('inferenceResumeButton')
        self.inference_stop_button = self._button('停止推理', 'danger')
        self.inference_stop_button.setObjectName('inferenceStopButton')
        for button in (
            self.inference_start_button,
            self.inference_pause_button, self.inference_resume_button,
            self.inference_stop_button,
        ):
            button.setEnabled(False)
        self.inference_start_button.clicked.connect(self._on_start_simulation_inference)
        self.inference_pause_button.clicked.connect(self._on_pause_simulation_inference)
        self.inference_resume_button.clicked.connect(self._on_resume_simulation_inference)
        self.inference_stop_button.clicked.connect(self._on_stop_simulation_inference)
        inference_controls = QHBoxLayout()
        inference_controls.setSpacing(8)
        for button in (
            self.inference_start_button, self.inference_pause_button,
            self.inference_resume_button, self.inference_stop_button,
        ):
            inference_controls.addWidget(button)
        inference_controls.addStretch(1)
        self.inference_controls_layout = inference_controls
        self.inference_saved_count = QLabel('0 / 1')
        self.inference_saved_count.setObjectName('inferenceSavedCount')
        runtime_layout.addWidget(QLabel('已完成回合'))
        runtime_layout.addWidget(self.inference_saved_count)
        self.inference_progress = QLabel('0 / 0 集 · 未开始')
        self.inference_progress.setObjectName('inferenceProgress')
        runtime_layout.addWidget(self.inference_progress)
        self.inference_progress_bar = QProgressBar()
        self.inference_progress_bar.setObjectName('inferenceProgressBar')
        self.inference_progress_bar.setTextVisible(False)
        self.inference_progress_bar.setFixedHeight(7)
        runtime_layout.addWidget(self.inference_progress_bar)
        runtime_layout.addLayout(inference_controls)
        content_layout.addWidget(runtime_card)

        log_card, self.inference_log, _ = self._build_log_panel(
            '推理日志', 'inferenceLogCard', 'inferenceLog',
            '传感器、策略进程和数据输出会显示在这里。',
        )
        self.inference_log.append('[界面] 推理页已就绪；请选择模型和 checkpoint。')
        content_layout.addWidget(log_card)
        inference_scroll = self._scroll_page(content)
        inference_scroll.setObjectName('inferenceScroll')
        inference_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(inference_scroll, 1)

        for widget in (
            self.inference_task_edit, self.inference_dataset_edit,
            self.inference_name_edit,
            self.inference_output_edit,
        ):
            widget.textChanged.connect(self._invalidate_simulation_inference_preflight)
        for widget in (
            self.inference_fps_spin, self.inference_episode_time_spin,
            self.inference_episodes_spin, self.inference_device_combo,
            self.inference_push_checkbox,
        ):
            signal = getattr(widget, 'valueChanged', None) or getattr(widget, 'currentIndexChanged', None) or getattr(widget, 'toggled', None)
            if signal is not None:
                signal.connect(self._invalidate_simulation_inference_preflight)
        self.inference_episodes_spin.valueChanged.connect(self._reset_inference_progress)
        self.inference_model_path_edit.editingFinished.connect(
            self._refresh_inference_model_catalog
        )
        self.inference_model_path_edit.textChanged.connect(
            self._on_inference_model_path_changed
        )
        self._configure_inference_runtime_mode(self.runtime_mode == 'simulation')
        self._reset_inference_progress()
        self._refresh_inference_model_catalog()
        return page

    def _inference_checkpoint_sort_key(self, model_path: Path):
        name = model_path.parent.name
        try:
            return (1, int(name), model_path.stat().st_mtime_ns)
        except ValueError:
            return (0, -1, model_path.stat().st_mtime_ns)

    def _refresh_inference_model_catalog(self):
        if not hasattr(self, 'inference_experiment_combo'):
            return
        root = Path(os.path.expanduser(self.inference_model_path_edit.text().strip()))
        catalog = []
        if root.is_dir() and (root / 'config.json').is_file():
            catalog.append({
                'name': root.parent.parent.name,
                'path': root.parent.parent,
                'checkpoints': [root],
            })
        elif root.is_dir():
            for experiment in sorted(root.iterdir(), key=lambda item: item.name.lower()):
                if not experiment.is_dir():
                    continue
                checkpoints = [
                    item.parent for item in experiment.glob('checkpoints/*/pretrained_model/config.json')
                ]
                if checkpoints:
                    checkpoints.sort(key=self._inference_checkpoint_sort_key, reverse=True)
                    catalog.append({
                        'name': experiment.name,
                        'path': experiment,
                        'checkpoints': checkpoints,
                    })
        self._inference_model_catalog = catalog
        blocker = QSignalBlocker(self.inference_experiment_combo)
        self.inference_experiment_combo.clear()
        self.inference_experiment_combo.addItem('请选择模型', None)
        for entry in catalog:
            latest = entry['checkpoints'][0].parent.name
            self.inference_experiment_combo.addItem(
                f"{entry['name']} · 最新 {latest}", entry['name']
            )
        del blocker
        self._inference_selected_experiment = None
        self._inference_selected_model_path = None
        self._inference_sensor_requirements = None
        self._inference_sensor_ready = False
        self.inference_checkpoint_combo.clear()
        self.inference_checkpoint_combo.addItem('请先选择模型', None)
        if not catalog:
            self.inference_detected_model.setText(
                '未发现可用模型。请选择包含 checkpoints/*/pretrained_model/config.json 的目录。'
            )
            self.inference_input_summary.setText('等待选择 checkpoint')
            self.inference_sensor_detail.setText('等待选择 checkpoint')
            self._refresh_simulation_task_buttons()
            return
        if len(catalog) == 1:
            self.inference_experiment_combo.setCurrentIndex(1)
        else:
            self.inference_detected_model.setText(
                f'发现 {len(catalog)} 个模型，请选择模型后再选择 checkpoint。'
            )
        self._refresh_simulation_task_buttons()

    def _on_inference_model_path_changed(self, _text: str):
        """Invalidate a previously selected checkpoint when the root changes."""
        self._inference_selected_experiment = None
        self._inference_selected_model_path = None
        blocker = QSignalBlocker(self.inference_experiment_combo)
        self.inference_experiment_combo.setCurrentIndex(0)
        del blocker
        blocker = QSignalBlocker(self.inference_checkpoint_combo)
        self.inference_checkpoint_combo.clear()
        self.inference_checkpoint_combo.addItem('请先选择模型', None)
        del blocker
        self._invalidate_simulation_inference_preflight()

    def _on_inference_experiment_changed(self, index: int):
        entry = self._inference_model_catalog[index - 1] if index > 0 and index <= len(self._inference_model_catalog) else None
        self._inference_selected_experiment = entry
        self._inference_selected_model_path = None
        blocker = QSignalBlocker(self.inference_checkpoint_combo)
        self.inference_checkpoint_combo.clear()
        if entry is None:
            self.inference_checkpoint_combo.addItem('请先选择模型', None)
            del blocker
            self._inference_sensor_requirements = None
            self._inference_sensor_ready = False
            self.inference_detected_model.setText('请选择模型和 checkpoint')
            self.inference_input_summary.setText('等待选择 checkpoint')
            self.inference_sensor_detail.setText('等待选择 checkpoint')
            self._refresh_inference_sensor_readiness()
            self._refresh_simulation_task_buttons()
            return
        for model_path in entry['checkpoints']:
            checkpoint = model_path.parent.name
            label = checkpoint
            if checkpoint.isdigit() and model_path == entry['checkpoints'][0]:
                label += ' · 最新数字 checkpoint'
            self.inference_checkpoint_combo.addItem(label, str(model_path))
        del blocker
        if entry['checkpoints']:
            self.inference_checkpoint_combo.setCurrentIndex(0)
            self._on_inference_checkpoint_changed(0)

    def _on_inference_checkpoint_changed(self, index: int):
        model_path = self.inference_checkpoint_combo.itemData(index)
        self._inference_selected_model_path = model_path or None
        if not model_path:
            self._inference_sensor_requirements = None
            self._inference_sensor_ready = False
            self.inference_detected_model.setText('请选择 checkpoint')
            self.inference_input_summary.setText('等待选择 checkpoint')
            self.inference_sensor_detail.setText('等待选择 checkpoint')
            self._refresh_inference_sensor_readiness()
            self._refresh_simulation_task_buttons()
            return
        try:
            requirements = self._load_inference_sensor_requirements()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._inference_sensor_requirements = None
            self._inference_sensor_ready = False
            self.inference_detected_model.setText(f'checkpoint 配置读取失败：{exc}')
            self.inference_input_summary.setText('配置无效，无法启动传感器')
            self.inference_sensor_detail.setText('配置无效')
            self._refresh_inference_sensor_readiness()
            self._refresh_simulation_task_buttons()
            return
        self._inference_sensor_requirements = requirements
        self._apply_inference_sensor_requirements(requirements)
        self.inference_detected_model.setText(
            f"已选择：{requirements['experiment_name']} / {requirements['checkpoint_name']} · "
            f"{requirements['model_type']} · 训练步数 {requirements['training_steps']}\n"
            f"路径：{requirements['model_path']}"
        )
        self._refresh_inference_sensor_readiness()
        self._refresh_simulation_task_buttons()

    def _choose_inference_output_dir(self):
        path = QFileDialog.getExistingDirectory(
            self, '选择评估数据保存目录', self.inference_output_edit.text() or _WORKSPACE_DIR
        )
        if path:
            self.inference_output_edit.setText(path)

    def _on_inference_save_toggled(self, enabled: bool):
        for widget in (self.inference_output_edit, self.inference_dataset_edit):
            widget.setEnabled(enabled)
        self.inference_push_checkbox.setEnabled(enabled)

    def _reset_inference_progress(self):
        self._inference_saved_episodes = 0
        self._inference_current_episode = 0
        self._inference_total_episodes = self.inference_episodes_spin.value() if hasattr(self, 'inference_episodes_spin') else 0
        self._set_inference_progress()

    def _set_inference_progress(self, phase: str = '未开始'):
        total = self._inference_total_episodes
        saved = self._inference_saved_episodes
        current = self._inference_current_episode
        current_text = '已完成' if total and saved >= total else f'第 {current} 集' if current else '未开始'
        if hasattr(self, 'inference_saved_count'):
            self.inference_saved_count.setText(f'{saved} / {total}')
        self.inference_progress.setText(f'{saved} / {total} 集 · {current_text}（{phase}）')
        self.inference_progress_bar.setRange(0, max(total, 1))
        self.inference_progress_bar.setValue(min(saved, max(total, 1)))

    def _update_inference_progress_from_output(self, text: str):
        marker = re.compile(
            r'OPENFLEX_PROGRESS\s+phase=(?P<phase>\w+)\s+'
            r'saved=(?P<saved>\d+)\s+current=(?P<current>\d+)\s+'
            r'total=(?P<total>\d+)'
        )
        phases = {
            'recording': '推理中', 'resetting': '复位中',
            'saved': '已保存', 'stopped': '已停止',
        }
        for match in marker.finditer(text):
            self._inference_saved_episodes = int(match.group('saved'))
            self._inference_current_episode = int(match.group('current'))
            self._inference_total_episodes = int(match.group('total'))
            self._set_inference_progress(phases.get(match.group('phase'), match.group('phase')))

    def _configure_inference_runtime_mode(self, simulation: bool):
        topology = self.inference_topology_combo
        topology.blockSignals(True)
        model = topology.model()
        for index in range(topology.count()):
            item = model.item(index)
            if item is None:
                continue
            topology_id = topology.itemData(index)
            if simulation and topology_id == 'sync_local':
                item.setText('仿真端同步 · 策略与机器人同机')
                item.setEnabled(True)
                topology.view().setRowHidden(index, False)
            elif simulation:
                item.setText(
                    '本机异步（尚未接入仿真执行器）'
                    if topology_id == 'async_local'
                    else '远程异步（尚未接入仿真执行器）'
                )
                item.setEnabled(False)
                topology.view().setRowHidden(index, False)
            else:
                item.setText({
                    'sync_local': '本机同步 · 策略与机器人在同一台机器',
                    'async_local': '本机异步 · 同机客户端与策略服务',
                    'async_remote': '远程异步 · 机器人连接另一台策略主机',
                }.get(topology_id, topology.itemText(index)))
                item.setEnabled(False)
                topology.view().setRowHidden(index, False)
        topology.setCurrentIndex(0)
        topology.blockSignals(False)
        self.inference_model_browse_button.setVisible(True)
        self.inference_inputs_card.setVisible(True)
        self.inference_task_card.setVisible(True)
        self.inference_runtime_card.setVisible(True)
        topology.setEnabled(simulation)
        self.inference_server_host_edit.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_server_host_label.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_server_port_spin.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_server_port_label.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_runtime_status.setText(
            '仿真模式：启动 Isaac Sim 和所需传感器后运行同步推理。'
            if simulation else
            '真机模式：启动 checkpoint 所需传感器后运行同步推理。'
        )
        self._simulation_inference_preflight_passed = False
        self._refresh_simulation_task_buttons()

    def _invalidate_simulation_inference_preflight(self, *_args, clear_requirements=True):
        if not hasattr(self, 'inference_start_button'):
            return
        if clear_requirements:
            try:
                self._inference_sensor_requirements = self._load_inference_sensor_requirements()
                if hasattr(self, 'inference_detected_model'):
                    self.inference_detected_model.setText(
                        f"已选择 checkpoint：{self._inference_sensor_requirements['model_path']}"
                    )
            except (OSError, ValueError, json.JSONDecodeError):
                self._inference_sensor_requirements = None
                if hasattr(self, 'inference_detected_model'):
                    self.inference_detected_model.setText(
                        '请选择有效的模型和 checkpoint。'
                    )
        self._inference_sensor_ready = False
        self._simulation_inference_preflight_passed = False
        self._refresh_simulation_task_buttons()

    def _on_inference_confirmation_changed(self, _checked: bool):
        self._refresh_simulation_task_buttons()

    def _set_simulation_inference_config_enabled(self, enabled: bool):
        for card_name in (
            'inference_model_card', 'inference_inputs_card', 'inference_task_card',
            'inference_sensors_card',
        ):
            card = getattr(self, card_name, None)
            if card is not None:
                card.setEnabled(enabled)

    def _set_inference_sensor_condition(
        self, key: str, ready: bool | None, detail: str = '', *, starting: bool = False
    ):
        label = self.inference_sensor_condition_labels[key]
        if ready is None:
            text, state = '未启用', 'unused'
        elif ready:
            text, state = '已就绪', 'ready'
        elif starting:
            text, state = '启动中', 'starting'
        else:
            text, state = '未就绪', 'missing'
        label.setText(f'● {text}{detail}')
        label.setProperty('state', state)
        label.setStyleSheet('')
        label.style().unpolish(label)
        label.style().polish(label)

    def _refresh_inference_sensor_readiness(self, topics: set[str] | None = None):
        requirements = self._inference_sensor_requirements
        if not hasattr(self, 'inference_sensor_condition_labels'):
            return False
        topics = set(self._topic_snapshot) if topics is None else set(topics)
        model_ready = bool(requirements)
        wholebody_ready = self._process_running(self._proc_bringup) or '/joint_states' in topics
        self._set_inference_sensor_condition(
            'model', model_ready,
            '（已选择 checkpoint）' if model_ready else '',
        )
        self._set_inference_sensor_condition('wholebody', wholebody_ready)
        if not requirements:
            for key in ('camera', 'tactile', 'radar', 'localization'):
                self._set_inference_sensor_condition(key, None)
            self._inference_sensor_ready = False
            return False
        if self.runtime_mode == 'simulation':
            camera_ready = all(
                self._simulation_sensor_states.get(f'camera_{key}') == 'active'
                for key in requirements['cameras']
            )
            tactile_ready = not requirements['tactile']
            radar_ready = (
                not requirements['lidar']
                or self._simulation_sensor_states.get('lidar') == 'active'
            )
            localization_ready = (
                not requirements['lidar']
                or all(self._simulation_sensor_states.get(sensor_id) == 'active'
                       for sensor_id in ('lidar', 'imu'))
            )
            self._set_inference_sensor_condition(
                'camera',
                camera_ready if requirements['cameras'] else None,
                '（已创建，待消息检查）' if camera_ready and requirements['cameras'] else '',
                starting=self._inference_sensor_prepare_active,
            )
            self._set_inference_sensor_condition(
                'tactile', tactile_ready if requirements['tactile'] else None,
                '（Isaac Sim 未提供）' if requirements['tactile'] else '',
                starting=self._inference_sensor_prepare_active,
            )
            self._set_inference_sensor_condition(
                'radar', radar_ready if requirements['lidar'] else None,
                starting=self._inference_sensor_prepare_active,
            )
            self._set_inference_sensor_condition(
                'localization', localization_ready if requirements['lidar'] else None,
                '（已创建，待消息检查）' if localization_ready and requirements['lidar'] else '',
                starting=self._inference_sensor_prepare_active,
            )
            self._inference_sensor_ready = (
                model_ready and wholebody_ready and camera_ready
                and tactile_ready and radar_ready and localization_ready
            )
            if self._inference_sensor_ready:
                self.inference_sensor_status.setText('所需仿真传感器已就绪，可开始推理。')
            elif self._inference_sensor_prepare_active:
                self.inference_sensor_status.setText('正在启动所需仿真传感器…')
            else:
                self.inference_sensor_status.setText('等待所需仿真传感器就绪。')
            return self._inference_sensor_ready

        def stream_ready(topic: str) -> bool:
            return topic in topics

        camera_ready = all(
            stream_ready(self.camera_controls[key]['topic'])
            for key in requirements['cameras']
        )
        tactile_ready = all(
            stream_ready(self.tactile_controls[key]['topic'])
            for key in requirements['tactile']
        )
        radar_ready = not requirements['lidar'] or '/livox/lidar' in topics
        localization_ready = (
            not requirements['lidar']
            or (
                '/livox/lidar' in topics
                and '/livox/imu' in topics
                and any(topic.startswith('/fastlio2/lio_') for topic in topics)
            )
        )
        self._set_inference_sensor_condition(
            'camera', camera_ready if requirements['cameras'] else None,
            starting=self._inference_sensor_prepare_active,
        )
        self._set_inference_sensor_condition(
            'tactile', tactile_ready if requirements['tactile'] else None,
            starting=self._inference_sensor_prepare_active,
        )
        self._set_inference_sensor_condition(
            'radar', radar_ready if requirements['lidar'] else None,
            starting=self._inference_sensor_prepare_active,
        )
        self._set_inference_sensor_condition(
            'localization', localization_ready if requirements['lidar'] else None,
            starting=self._inference_sensor_prepare_active,
        )
        self._inference_sensor_ready = (
            model_ready and wholebody_ready and camera_ready
            and tactile_ready and radar_ready and localization_ready
        )
        if self._inference_sensor_ready:
            self.inference_sensor_status.setText('所需 ROS 话题已发现，可开始推理。')
        elif self._inference_sensor_prepare_active:
            self.inference_sensor_status.setText('正在启动所需传感器，并等待 ROS 输入消息…')
        elif not self._inference_sensor_prepare_active:
            self.inference_sensor_status.setText('等待所需 ROS 话题出现在当前 Domain。')
        return self._inference_sensor_ready

    def _on_prepare_inference_sensors(self):
        """Start only the sensor graph required by inference."""
        if self._inference_sensor_prepare_active:
            return
        try:
            requirements = self._load_inference_sensor_requirements()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.inference_sensor_status.setText(f'无法读取 checkpoint 传感器配置：{exc}')
            return
        self._inference_sensor_requirements = requirements
        self._inference_sensor_ready = False
        self._apply_inference_sensor_requirements(requirements)
        self.inference_detected_model.setText(
            f"已自动选择 checkpoint：{requirements['model_path']}"
        )
        self._inference_sensor_prepare_active = True
        self.inference_sensor_prepare_button.setEnabled(False)
        self._refresh_inference_sensor_readiness()
        if self.runtime_mode == 'simulation':
            self._prepare_simulation_inference_sensors()
            return
        self._prepare_real_inference_sensors()

    def _load_inference_sensor_requirements(self):
        selected_path = getattr(self, '_inference_selected_model_path', None)
        model_path = Path(selected_path).expanduser() if selected_path else Path('')
        if not selected_path:
            raise ValueError('请先选择模型和 checkpoint')
        if not model_path.is_dir():
            raise ValueError(f'模型目录不存在：{model_path}')
        if not (model_path / 'config.json').is_file():
            candidates = [item.parent for item in model_path.rglob('pretrained_model/config.json')]
            if not candidates:
                raise ValueError(f'目录下没有 checkpoint/pretrained_model/config.json：{model_path}')

            def checkpoint_order(candidate: Path):
                checkpoint_name = candidate.parent.name
                try:
                    checkpoint_step = int(checkpoint_name)
                except ValueError:
                    checkpoint_step = -1
                return checkpoint_step, candidate.stat().st_mtime_ns

            model_path = max(candidates, key=checkpoint_order)
        with (model_path / 'config.json').open(encoding='utf-8') as stream:
            config = json.load(stream)
        features = config.get('input_features')
        if not isinstance(features, dict):
            raise ValueError('checkpoint/config.json 缺少 input_features')
        camera_map = {
            'head': 'head', 'left_wrist': 'left',
            'right_wrist': 'right', 'base': 'base',
        }
        camera_names = {
            name.removeprefix('observation.images.')
            for name in features if name.startswith('observation.images.')
        }
        unknown_cameras = camera_names - set(camera_map)
        if unknown_cameras:
            raise ValueError(f'checkpoint 包含未支持的相机：{sorted(unknown_cameras)}')
        tactile_names = {
            name.removeprefix('observation.tactile.')
            for name in features if name.startswith('observation.tactile.')
        }
        known_tactile = set(self.tactile_controls)
        unknown_tactile = tactile_names - known_tactile
        if unknown_tactile:
            raise ValueError(f'checkpoint 包含未支持的触觉传感器：{sorted(unknown_tactile)}')
        # The automatic schema uses lio_pose/lio_velocity for the robot state.
        needs_lio = 'observation.state' in features
        return {
            'model_path': str(model_path),
            'experiment_name': self._inference_selected_experiment['name'],
            'checkpoint_name': model_path.parent.name,
            'model_type': str(config.get('type', 'unknown')).upper(),
            'training_steps': self._inference_training_steps(model_path),
            'config': config,
            'cameras': {camera_map[name] for name in camera_names},
            'tactile': tactile_names,
            'lidar': needs_lio,
            'fast_lio': needs_lio,
        }

    def _inference_training_steps(self, model_path: Path):
        train_config = model_path / 'train_config.json'
        try:
            with train_config.open(encoding='utf-8') as stream:
                value = json.load(stream).get('steps')
            return int(value) if value is not None else '未知'
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return '未知'

    def _apply_inference_sensor_requirements(self, requirements):
        for key, control in self.camera_controls.items():
            blocker = QSignalBlocker(control['enabled'])
            control['enabled'].setChecked(key in requirements['cameras'])
            del blocker
        for key, control in self.tactile_controls.items():
            blocker = QSignalBlocker(control['enabled'])
            control['enabled'].setChecked(key in requirements['tactile'])
            del blocker
        selected = sorted(requirements['cameras'])
        selected_text = '、'.join(selected) if selected else '无相机'
        tactile_text = '、'.join(sorted(requirements['tactile'])) or '无触觉'
        lio_text = 'Livox + FAST-LIO' if requirements['lidar'] else '无底盘定位'
        config = requirements.get('config', {})
        input_features = config.get('input_features', {})
        output_features = config.get('output_features', {})
        input_shapes = ', '.join(
            f"{name.removeprefix('observation.')}={feature.get('shape', '?')}"
            for name, feature in input_features.items()
        )
        output_shapes = ', '.join(
            f"{name}={feature.get('shape', '?')}"
            for name, feature in output_features.items()
        ) or '未知'
        self.inference_input_summary.setText(
            f"{requirements['model_type']} · 训练步数 {requirements['training_steps']}\n"
            f"输入：{input_shapes or '无'}\n输出：{output_shapes}"
        )
        self.inference_sensor_detail.setText(
            f"相机：{selected_text}  |  触觉：{tactile_text}  |  定位：{lio_text}"
        )
        self.inference_sensor_status.setText(
            f'按 checkpoint：相机 {selected_text}；触觉 {tactile_text}；{lio_text}'
        )
        self._refresh_inference_sensor_readiness()

    def _prepare_real_inference_sensors(self):
        requirements = self._inference_sensor_requirements or {}
        started = []
        if requirements.get('cameras') and not self._camera_process_running():
            self._on_start_camera_ros()
            if self._camera_process_running():
                self._inference_started_real_sensors.add('camera')
                started.append('相机')
        if requirements.get('lidar') and not self._process_running(self._proc_lidar):
            self._on_start_lidar_viewer()
            if self._process_running(self._proc_lidar):
                self._inference_started_real_sensors.add('lidar')
                started.append('雷达')
        if requirements.get('tactile') and not self._process_running(self._proc_tactile):
            self._on_start_tactile()
            if self._process_running(self._proc_tactile):
                self._inference_started_real_sensors.add('tactile')
                started.append('触觉')
        waiting = '；等待 ROS 话题后启动 FAST-LIO…' if requirements.get('fast_lio') else ''
        self.inference_sensor_status.setText(
            '已请求启动：' + '、'.join(started or ['已有传感器进程运行']) + waiting
        )
        QTimer.singleShot(5000, self._finish_real_inference_sensor_prepare)

    def _finish_real_inference_sensor_prepare(self):
        requirements = self._inference_sensor_requirements or {}
        if requirements.get('fast_lio') and not self._process_running(self._proc_fast_lio):
            self._on_start_fast_lio()
            if self._process_running(self._proc_fast_lio):
                self._inference_started_real_sensors.add('fast_lio')
        required = (
            (not requirements.get('cameras') or self._camera_process_running())
            and (not requirements.get('lidar') or self._process_running(self._proc_lidar))
            and (not requirements.get('tactile') or self._process_running(self._proc_tactile))
            and (not requirements.get('fast_lio') or self._process_running(self._proc_fast_lio))
        )
        self._inference_sensor_prepare_active = False
        self.inference_sensor_prepare_button.setEnabled(True)
        self._refresh_inference_sensor_readiness()
        if not required:
            self.inference_sensor_status.setText('部分传感器进程未就绪，请查看“传感启动”日志后重试。')

    def _on_close_inference_sensors(self):
        if self._inference_sensor_prepare_active:
            self.inference_sensor_status.setText('传感器启动流程尚未结束，请稍后再关闭。')
            return
        if self.runtime_mode == 'simulation':
            if self.simulation_sensor_runner.is_running:
                self.inference_sensor_status.setText('传感器生命周期请求运行中，请稍后再关闭。')
                return
            self._inference_sensor_close_queue = [
                sensor_id for sensor_id in reversed(tuple(self.sim_sensor_controls))
                if sensor_id in self._inference_owned_simulation_sensor_ids
                and self._simulation_sensor_states.get(sensor_id) not in {'inactive', 'unavailable'}
            ]
            if not self._inference_sensor_close_queue:
                self.inference_sensor_status.setText('没有由本页启动且仍在运行的仿真传感器。')
                return
            self.inference_sensor_status.setText('正在关闭本页启动的仿真传感器…')
            self._start_next_simulation_inference_close()
            return

        owned = set(self._inference_started_real_sensors)
        self._inference_started_real_sensors.clear()
        if 'fast_lio' in owned:
            self._on_stop_fast_lio()
        if 'tactile' in owned:
            self._on_stop_tactile()
        if 'lidar' in owned:
            self._on_stop_lidar_viewer()
        if 'camera' in owned:
            self._on_stop_camera_viewer()
        self.inference_sensor_status.setText(
            '已请求关闭本页启动的传感器。' if owned else '没有由本页启动且仍在运行的传感器。'
        )
        self._refresh_inference_sensor_readiness()

    def _start_next_simulation_inference_close(self):
        if self.simulation_sensor_runner.is_running:
            return
        if not self._inference_sensor_close_queue:
            remaining = {
                sensor_id for sensor_id in self._inference_owned_simulation_sensor_ids
                if self._simulation_sensor_states.get(sensor_id) not in {'inactive', 'unavailable'}
            }
            self._inference_owned_simulation_sensor_ids.intersection_update(remaining)
            self.inference_sensor_status.setText(
                '本页启动的仿真传感器已关闭。' if not remaining
                else '部分仿真传感器未能关闭，可检查日志后重试。'
            )
            self._refresh_inference_sensor_readiness()
            return
        sensor_id = self._inference_sensor_close_queue.pop(0)
        try:
            command = IsaacSimCommandBuilder.build_sensor_lifecycle(
                self._simulation_config(), sensor_id, 'destroy'
            )
            self._start_simulation_sensor_request(
                {'kind': 'inference_close', 'sensor_id': sensor_id, 'action': 'destroy'},
                command,
            )
        except (ValueError, RuntimeError, OSError) as exc:
            self.inference_sensor_status.setText(f'关闭仿真传感器 {sensor_id} 失败：{exc}')
            QTimer.singleShot(100, self._start_next_simulation_inference_close)

    def _prepare_simulation_inference_sensors(self):
        if not self._isaacsim_launch_is_active() or not self._simulation_sensor_ready:
            self._inference_sensor_prepare_active = False
            self.inference_sensor_prepare_button.setEnabled(True)
            self._refresh_inference_sensor_readiness()
            self.inference_sensor_status.setText('请先启动 Isaac Sim，并等待仿真传感器接口就绪。')
            return
        requirements = self._inference_sensor_requirements or {}
        if requirements.get('tactile'):
            self._inference_sensor_prepare_active = False
            self.inference_sensor_prepare_button.setEnabled(True)
            self._refresh_inference_sensor_readiness()
            self.inference_sensor_status.setText(
                '该 checkpoint 使用触觉输入，但当前 Isaac Sim 未提供触觉传感器。'
            )
            return
        required_ids = {f'camera_{key}' for key in requirements['cameras']}
        if requirements['lidar']:
            required_ids.update({'lidar', 'imu'})
        self._inference_sensor_prepare_queue = [
            sensor_id for sensor_id in self.sim_sensor_controls
            if sensor_id in required_ids
            and self._simulation_sensor_states.get(sensor_id) != 'active'
        ]
        self.inference_sensor_status.setText('正在创建仿真推理传感器…')
        self._start_next_simulation_inference_sensor()

    def _start_next_simulation_inference_sensor(self):
        if not self._inference_sensor_prepare_queue:
            self._inference_sensor_prepare_active = False
            self.inference_sensor_prepare_button.setEnabled(True)
            self._refresh_inference_sensor_readiness()
            if self._inference_sensor_ready:
                self.inference_sensor_status.setText('推理传感器已就绪，可开始推理。')
            self._refresh_simulation_sensor_status()
            return
        sensor_id = self._inference_sensor_prepare_queue.pop(0)
        try:
            command = IsaacSimCommandBuilder.build_sensor_lifecycle(
                self._simulation_config(), sensor_id, 'create'
            )
            self._inference_owned_simulation_sensor_ids.add(sensor_id)
            self._start_simulation_sensor_request(
                {'kind': 'inference_prepare', 'sensor_id': sensor_id, 'action': 'create'}, command
            )
        except (ValueError, RuntimeError, OSError) as exc:
            self._inference_owned_simulation_sensor_ids.discard(sensor_id)
            self._inference_sensor_prepare_active = False
            self.inference_sensor_prepare_button.setEnabled(True)
            self._refresh_inference_sensor_readiness()
            self.inference_sensor_status.setText(f'创建仿真传感器失败：{exc}')

    def _on_start_simulation_inference(self):
        simulation_mode = self.runtime_mode == 'simulation'
        if simulation_mode and not self._isaacsim_launch_is_active():
            self.inference_runtime_status.setText('请先在仿真控制页启动 Isaac Sim。')
            return
        if self._inference_sensor_requirements and not self._inference_sensor_ready:
            self.inference_runtime_status.setText('请先启动并确认 checkpoint 所需传感器消息稳定。')
            return
        if (
            self.simulation_vr_runner.is_running
            or self.simulation_record_runner.is_running
            or self._process_running(self._proc_data_collection)
        ):
            self.inference_runtime_status.setText('请停止 VR 遥操作和数据采集后再开始推理。')
            return
        requirements = self._inference_sensor_requirements or {}
        model_path = requirements.get('model_path', self.inference_model_path_edit.text())
        try:
            device = {0: 'auto', 1: 'cpu', 2: 'cuda'}.get(
                self.inference_device_combo.currentIndex(), 'auto'
            )
            config = self._inference_task_config()
            inference_args = {
                'model_path': model_path,
                'schema_path': self._simulation_vla_path(self.inference_schema_edit.text()),
                'camera_path': self._simulation_vla_path(self.inference_camera_edit.text()),
                'dataset_repo_id': self.inference_dataset_edit.text(),
                'task': self.inference_task_edit.text(),
                'fps': self.inference_fps_spin.value(),
                'episode_time_s': self.inference_episode_time_spin.value(),
                'episodes': self.inference_episodes_spin.value(),
                'device': device,
                'push_to_hub': self.inference_push_checkbox.isChecked(),
                'save_data': self.inference_save_checkbox.isChecked(),
                'run_name': self.inference_name_edit.text(),
            }
            if simulation_mode:
                command = SimulationTaskCommandBuilder.build_inference(
                    config, **inference_args
                )
            else:
                command = SimulationTaskCommandBuilder.build_real_inference(
                    replace(
                        config,
                        simulation=replace(config.simulation, repo_root=_WORKSPACE_DIR),
                    ),
                    **inference_args,
                )
            self._reset_inference_progress()
            self._inference_paused = False
            self._set_simulation_inference_config_enabled(False)
            self.simulation_inference_runner.start(config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._set_simulation_inference_config_enabled(True)
            self.inference_runtime_status.setText(f'推理未启动：{exc}')
            self.inference_log.append(
                f"[{'仿真' if simulation_mode else '真机'}推理] 启动失败：{exc}"
            )
            return
        self.inference_runtime_status.setText(
            '仿真同步推理运行中；可使用停止按钮安全结束。'
            if simulation_mode else
            '真机同步推理运行中；可使用停止按钮安全结束。'
        )
        self.inference_log.append(
            f"[{'仿真' if simulation_mode else '真机'}推理] 已启动：{self.inference_name_edit.text().strip() or '未命名运行'}；"
            f"{'评估数据将写入 ' + self.inference_output_edit.text().strip() if self.inference_save_checkbox.isChecked() else '本次不保存评估数据。'}"
        )
        self._refresh_simulation_task_buttons()

    def _on_simulation_inference_output(self, text: str):
        self._update_inference_progress_from_output(text)
        self.inference_log.moveCursor(QTextCursor.End)
        self.inference_log.insertPlainText(text)
        self.inference_log.ensureCursorVisible()

    def _on_simulation_inference_finished(self, code: int):
        self._inference_paused = False
        if code == 0:
            self._set_inference_progress('已完成')
        elif code in (130, -2):
            self._set_inference_progress('已停止')
        self._set_simulation_inference_config_enabled(True)
        self.inference_runtime_status.setText(
            ('仿真' if self.runtime_mode == 'simulation' else '真机') + '推理已停止。'
            if code in (0, 130, -2)
            else f"{'仿真' if self.runtime_mode == 'simulation' else '真机'}推理失败或退出（退出码 {code}）；请检查日志。"
        )
        self.inference_log.append(self.inference_runtime_status.text())
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()

    def _on_pause_simulation_inference(self):
        if not self.simulation_inference_runner.is_running or self._inference_paused:
            return
        try:
            self.simulation_inference_runner.pause()
        except (RuntimeError, OSError) as exc:
            self.inference_runtime_status.setText(f'推理暂停失败：{exc}')
            self.inference_log.append(
                f"[{'仿真' if self.runtime_mode == 'simulation' else '真机'}推理] 暂停失败：{exc}"
            )
            return
        self._inference_paused = True
        label = '仿真' if self.runtime_mode == 'simulation' else '真机'
        self.inference_runtime_status.setText(f'{label}推理已暂停；可点击“继续”恢复。')
        self.inference_log.append(f'[{label}推理] 已暂停。')
        self._refresh_simulation_task_buttons()

    def _on_resume_simulation_inference(self):
        if not self.simulation_inference_runner.is_running or not self._inference_paused:
            return
        try:
            self.simulation_inference_runner.resume()
        except (RuntimeError, OSError) as exc:
            self.inference_runtime_status.setText(f'推理继续失败：{exc}')
            self.inference_log.append(
                f"[{'仿真' if self.runtime_mode == 'simulation' else '真机'}推理] 继续失败：{exc}"
            )
            return
        self._inference_paused = False
        label = '仿真' if self.runtime_mode == 'simulation' else '真机'
        self.inference_runtime_status.setText(f'{label}同步推理运行中。')
        self.inference_log.append(f'[{label}推理] 已继续。')
        self._refresh_simulation_task_buttons()

    def _on_stop_simulation_inference(self):
        if not self.simulation_inference_runner.is_running:
            return
        self.inference_runtime_status.setText(
            f"正在停止{'仿真' if self.runtime_mode == 'simulation' else '真机'}推理…"
        )
        self._inference_paused = False
        self.simulation_inference_runner.stop()
        self._refresh_simulation_task_buttons()

    def _on_inference_topology_changed(self, index: int):
        topology = self.inference_topology_combo.itemData(index)
        asynchronous = topology in ('async_local', 'async_remote')
        for widget in (
            self.inference_server_host_label,
            self.inference_server_host_edit,
            self.inference_server_port_label,
            self.inference_server_port_spin,
        ):
            widget.setVisible(asynchronous)
        if topology == 'async_local' and not self.inference_server_host_edit.text().strip():
            self.inference_server_host_edit.setText('127.0.0.1')
        elif topology == 'async_remote' and self.inference_server_host_edit.text().strip() == '127.0.0.1':
            self.inference_server_host_edit.clear()

    def _choose_inference_model(self):
        path = QFileDialog.getExistingDirectory(
            self, '选择模型 outputs 目录', self.inference_model_path_edit.text() or _WORKSPACE_DIR
        )
        if path:
            self.inference_model_path_edit.setText(path)
            self._refresh_inference_model_catalog()

    def _choose_inference_file(self, edit: QLineEdit, title: str):
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, title, edit.text() or _WORKSPACE_DIR, 'YAML 配置 (*.yaml *.yml);;所有文件 (*)'
        )
        if path:
            edit.setText(path)

    def _load_training_servers(self) -> list[dict]:
        raw = self.settings.value(TRAINING_SERVERS_SETTING_KEY, '[]')
        try:
            servers = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            servers = []
        return [server for server in servers if isinstance(server, dict) and server.get('name')]

    def _save_training_servers(self):
        self.settings.setValue(TRAINING_SERVERS_SETTING_KEY, json.dumps(self._training_servers, ensure_ascii=False))
        self.settings.sync()

    def _refresh_training_server_combo(self):
        if not hasattr(self, 'training_server_combo'):
            return
        self.training_server_combo.blockSignals(True)
        self.training_server_combo.clear()
        self.training_server_combo.addItem('本机', {'name': '本机', 'local': True})
        for server in self._training_servers:
            self.training_server_combo.addItem(server['name'], server)
        simulation_index = -1
        if self.runtime_mode == 'simulation':
            simulation_server = self._simulation_training_server()
            if simulation_server and not simulation_server.get('local'):
                self.training_server_combo.addItem(simulation_server['name'], simulation_server)
                simulation_index = self.training_server_combo.count() - 1
        self.training_server_combo.setCurrentIndex(
            simulation_index if simulation_index >= 0 else 0
        )
        self.training_server_combo.blockSignals(False)
        self._on_training_server_changed(self.training_server_combo.currentIndex())

    def _simulation_training_server(self) -> dict:
        config = self._simulation_config()
        if config.local:
            return {'name': '本机', 'local': True}
        return {
            'name': f'仿真目标 · {self.simulation_target_combo.currentText()}',
            'host': config.host,
            'port': config.port,
            'user': config.user,
            'key_path': config.key_path,
            'remote_root': self.sim_dataset_root_edit.text().strip(),
            'python': self.sim_lerobot_python_edit.text().strip(),
            'environment': '',
        }

    def _on_training_dataset_location_changed(self, remote: bool):
        if not hasattr(self, 'training_dataset_edit'):
            return
        self.training_dataset_edit.setPlaceholderText(
            '填写训练服务器上的 LeRobot 数据集绝对路径'
            if remote else '选择已整理好的 LeRobot 数据集目录'
        )
        if hasattr(self, 'training_dataset_browse_button'):
            self.training_dataset_browse_button.setEnabled(
                not remote and self._training_process is None
            )
        if hasattr(self, 'btn_training_upload'):
            self.btn_training_upload.setEnabled(
                not remote and self._training_connected and self._training_process is None
            )

    def _use_simulation_dataset_for_training(self):
        if self.runtime_mode != 'simulation':
            self.training_log.append('请先切换到仿真模式，再导入仿真采集数据。')
            return
        try:
            server = self._simulation_training_server()
            dataset_path = self._data_collection_dataset_root()
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[仿真数据集] {exc}')
            return
        if not dataset_path or not self._dataset_directory_name(self.edit_data_repo.text()):
            self.training_log.append('[仿真数据集] 请先在数据采集页设置数据集 ID。')
            return
        server_index = self.training_server_combo.findData(server)
        if server_index < 0:
            self.training_server_combo.addItem(server['name'], server)
            server_index = self.training_server_combo.count() - 1
        self.training_server_combo.setCurrentIndex(server_index)
        remote = not bool(server.get('local'))
        self.training_dataset_remote_check.setChecked(remote)
        self.training_dataset_edit.setText(dataset_path)
        self.training_repo_id_edit.setText(self.edit_data_repo.text().strip())
        self.training_log.append(
            f'[仿真数据集] 已选择 {server["name"]}，训练数据：{dataset_path}'
        )

    def _transfer_simulation_dataset_to_training_server(self):
        if self.runtime_mode != 'simulation':
            self.training_log.append('[仿真数据集] 请先切换到仿真模式。')
            return
        if not self._training_connected:
            self.training_log.append('[仿真数据集] 请先连接并检查目标训练服务器。')
            return
        if self._training_process is not None:
            self.training_log.append('[仿真数据集] 当前训练操作尚未结束。')
            return
        source_server = self._simulation_training_server()
        destination_server = self._selected_training_server()
        repo_id = self.edit_data_repo.text().strip()
        source_path = self._data_collection_dataset_root()
        try:
            destination_path = str(
                TrainingCommandBuilder._remote_root(destination_server) / repo_id
            )
            command = TrainingCommandBuilder.build_remote_transfer(
                source_server, destination_server, source_path, repo_id
            )
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[仿真数据集] {exc}')
            return
        self._pending_simulation_dataset_transfer = (destination_path, repo_id)
        self.training_log.append(
            f'[仿真数据集] 正在将 {source_path} 流式复制到 '
            f'{destination_server.get("name", "训练机")}:{destination_path}；本机不落盘。'
        )
        self._start_training_command(command, '复制仿真数据到训练机')

    def _selected_training_server(self) -> dict:
        data = self.training_server_combo.currentData()
        return dict(data) if isinstance(data, dict) else {'name': '本机', 'local': True}

    def _on_training_server_changed(self, _index: int):
        self._training_connection_token += 1
        old_process = self._training_connection_process
        self._training_connection_process = None
        self._training_connection_server = None
        if old_process is not None and old_process.state() != QProcess.NotRunning:
            try:
                pid = int(old_process.processId())
                if pid > 0:
                    os.killpg(pid, signal.SIGTERM)
                else:
                    old_process.terminate()
            except (OSError, AttributeError):
                old_process.terminate()
        self._training_connected = False
        if hasattr(self, 'training_connection_status'):
            self.training_connection_status.setText('未连接')
            self.training_connection_status.setStyleSheet('color: #9aa4b2;')
        self._set_training_controls_enabled(False)

    def _configure_training_servers(self):
        menu = QMessageBox(self)
        menu.setWindowTitle('服务器配置')
        menu.setText('选择要管理的服务器配置')
        edit = menu.addButton('编辑当前', QMessageBox.AcceptRole)
        add = menu.addButton('新增服务器', QMessageBox.ActionRole)
        remove = menu.addButton('删除当前', QMessageBox.DestructiveRole)
        menu.addButton('取消', QMessageBox.RejectRole)
        menu.exec()
        clicked = menu.clickedButton()
        current = self._selected_training_server()
        if clicked is add:
            dialog = TrainingServerDialog(parent=self)
        elif clicked is edit and not current.get('local'):
            dialog = TrainingServerDialog(current, self)
        elif clicked is remove and not current.get('local'):
            self._training_servers = [server for server in self._training_servers if server.get('name') != current.get('name')]
            self._save_training_servers()
            self._refresh_training_server_combo()
            return
        else:
            return
        if dialog.exec() != QDialog.Accepted:
            return
        server = dialog.server()
        if not server['name'] or not server['host'] or not server['user']:
            QMessageBox.warning(self, '配置不完整', '远程服务器至少需要名称、地址和用户名。')
            return
        try:
            TrainingCommandBuilder._port(server)
            TrainingCommandBuilder._target(server)
            TrainingCommandBuilder._remote_root(server)
            if server.get('environment') and server.get('python'):
                raise ValueError('训练环境请在 Conda 环境名和 Python 路径中二选一。')
            if server.get('python') and not Path(server['python']).is_absolute():
                raise ValueError('远程 Python 路径必须填写绝对路径。')
        except ValueError as exc:
            QMessageBox.warning(self, '配置无效', str(exc))
            return
        self._training_servers = [item for item in self._training_servers if item.get('name') != server['name']]
        self._training_servers.append(server)
        self._save_training_servers()
        self._refresh_training_server_combo()
        self.training_server_combo.setCurrentText(server['name'])

    def _set_training_controls_enabled(self, enabled: bool):
        process_busy = self._training_process is not None
        connection_busy = self._training_connection_process is not None
        busy = process_busy or connection_busy
        for name in (
            'training_dataset_edit', 'training_repo_id_edit', 'training_model_combo',
            'training_pretrained_path_edit', 'training_tokenizer_path_edit',
            'training_steps_spin', 'training_batch_spin', 'training_local_environment_edit',
            'training_output_edit',
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setEnabled(not busy)
        for name in ('btn_training_upload', 'btn_training_env', 'btn_training_start', 'btn_training_download'):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setEnabled(enabled and self._training_connected and not busy)
        if hasattr(self, 'btn_training_stop'):
            self.btn_training_stop.setEnabled(
                process_busy and self._training_active_action == '训练'
            )
        if hasattr(self, 'training_server_combo'):
            self.training_server_combo.setEnabled(not busy)
        if hasattr(self, 'training_dataset_remote_check'):
            self.training_dataset_remote_check.setEnabled(not busy)
        if hasattr(self, 'training_dataset_browse_button'):
            self.training_dataset_browse_button.setEnabled(
                not busy and not self.training_dataset_remote_check.isChecked()
            )
        if hasattr(self, 'btn_training_use_sim_dataset'):
            self.btn_training_use_sim_dataset.setEnabled(
                not busy and self.runtime_mode == 'simulation'
            )
        if hasattr(self, 'btn_training_transfer_sim_dataset'):
            target_server = self._selected_training_server()
            simulation_server = self._simulation_training_server()
            source_is_remote = not simulation_server.get('local', False)
            same_endpoint = (
                str(target_server.get('host', '')).strip().lower()
                == str(simulation_server.get('host', '')).strip().lower()
                and str(target_server.get('port', 22)).strip()
                == str(simulation_server.get('port', 22)).strip()
            )
            self.btn_training_transfer_sim_dataset.setEnabled(
                enabled and self._training_connected and not busy
                and self.runtime_mode == 'simulation'
                and source_is_remote and not target_server.get('local', False)
                and not same_endpoint
            )
        if hasattr(self, 'btn_training_upload'):
            self.btn_training_upload.setEnabled(
                enabled and self._training_connected and not busy
                and not self.training_dataset_remote_check.isChecked()
            )
        if hasattr(self, 'btn_training_server_settings'):
            self.btn_training_server_settings.setEnabled(not busy)
        if hasattr(self, 'btn_training_connect'):
            self.btn_training_connect.setEnabled(not busy)
        if hasattr(self, 'training_local_environment_edit'):
            self.training_local_environment_edit.setEnabled(
                not busy and self._selected_training_server().get('local', False)
            )

    def _on_training_model_changed(self, model: str):
        if hasattr(self, 'training_pretrained_path_edit'):
            needs_pretrained = model in {'Pi0', 'Pi0.5', 'XVLA'}
            needs_tokenizer = model == 'XVLA'
            self.training_pretrained_label.setVisible(needs_pretrained)
            self.training_pretrained_path_edit.setVisible(needs_pretrained)
            self.training_tokenizer_label.setVisible(needs_tokenizer)
            self.training_tokenizer_path_edit.setVisible(needs_tokenizer)

    def _save_training_local_environment(self):
        value = self.training_local_environment_edit.text().strip()
        previous = str(self.settings.value(TRAINING_LOCAL_ENV_SETTING_KEY, '') or '')
        self.settings.setValue(TRAINING_LOCAL_ENV_SETTING_KEY, value)
        self.settings.sync()
        if value != previous and self._training_connected:
            self._training_connected = False
            self.training_connection_status.setText('环境配置已更改，请重新连接')
            self.training_connection_status.setStyleSheet('color: #d69e2e;')
            self.training_log.append('本机训练环境配置已更改，请重新连接并重新检查。')
            self._set_training_controls_enabled(False)

    def _connect_training_server(self):
        if self._training_connection_process is not None or self._training_process is not None:
            return
        server = self._selected_training_server()
        self._start_training_environment_check(server, action='连接')

    def _check_training_environment(self):
        if not self._training_connected:
            self.training_log.append('请先连接训练环境。')
            return
        self._start_training_environment_check(self._selected_training_server(), action='环境检查')

    def _start_training_environment_check(self, server: dict, *, action: str):
        try:
            spec = TrainingCommandBuilder.build_environment_check(
                server, self.training_local_environment_edit.text().strip()
            )
        except (ValueError, OSError) as exc:
            self.training_connection_status.setText('配置无效')
            self.training_connection_status.setStyleSheet('color: #e74c3c;')
            self.training_log.append(f'[{action}] {exc}')
            return
        self._training_connection_token += 1
        token = self._training_connection_token
        snapshot = dict(server)
        proc = self._training_process_factory()
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda p=proc: self._on_training_connection_output(p))
        proc.finished.connect(
            lambda code, status, p=proc, s=snapshot, t=token:
                self._on_training_connection_finished(code, status, p, s, t, action)
        )
        proc.errorOccurred.connect(
            lambda error, p=proc, s=snapshot, t=token:
                self._on_training_connection_error(error, p, s, t, action)
        )
        if not spec.remote:
            proc.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
            proc.setWorkingDirectory(_WORKSPACE_DIR)
        self._training_connection_server = snapshot
        self._training_connection_process = proc
        self.training_connection_status.setText(
            f"正在检查 {server.get('name', '本机')} 的 LeRobot 环境…"
        )
        self.training_connection_status.setStyleSheet('color: #d69e2e;')
        self._set_training_controls_enabled(False)
        self.training_log.append(f"[{action}] 正在验证 Python、PyTorch、LeRobot 和 torchrun。")
        proc.start(spec.program, list(spec.arguments))

    def _on_training_connection_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        text = data.decode('utf-8', errors='replace').strip()
        if text:
            self.training_log.append(text)

    def _on_training_connection_error(self, error, proc, server, token, action):
        if error == QProcess.FailedToStart:
            self._on_training_connection_finished(
                -1, QProcess.CrashExit, proc, server, token, action,
                error_message=proc.errorString(),
            )

    def _on_training_connection_finished(
        self, code, _status, proc, server, token, action, error_message=''
    ):
        if proc is not self._training_connection_process or token != self._training_connection_token:
            return
        self._on_training_connection_output(proc)
        self._training_connection_process = None
        self._training_connection_server = None
        if code == 0:
            self._training_connected = True
            self.training_connection_status.setText(
                f"环境就绪：{server.get('name', '本机')}"
            )
            self.training_connection_status.setStyleSheet('color: #2f80ed;')
            self.training_log.append(f"[{action}] 环境检查通过。")
        else:
            self._training_connected = False
            self.training_connection_status.setText('连接/环境检查失败')
            self.training_connection_status.setStyleSheet('color: #e74c3c;')
            if error_message:
                self.training_log.append(f'[{action}] {error_message}')
            else:
                self.training_log.append(
                    f'[{action}] 失败（退出码 {code}），请检查 SSH、训练环境和日志。'
                )
        self._set_training_controls_enabled(self._training_connected)

    def _training_config(self) -> TrainingConfig:
        return TrainingConfig(
            dataset_path=self.training_dataset_edit.text().strip(),
            dataset_repo_id=self.training_repo_id_edit.text().strip(),
            model=self.training_model_combo.currentText(),
            steps=self.training_steps_spin.value(),
            batch_size=self.training_batch_spin.value(),
            output_dir=self.training_output_edit.text().strip(),
            pretrained_path=self.training_pretrained_path_edit.text().strip(),
            tokenizer_path=self.training_tokenizer_path_edit.text().strip(),
            dataset_is_remote=self.training_dataset_remote_check.isChecked(),
        )

    def _choose_training_dataset(self):
        path = QFileDialog.getExistingDirectory(self, '选择训练数据集', self.training_dataset_edit.text() or _WORKSPACE_DIR)
        if path:
            self.training_dataset_edit.setText(path)
            if not self.training_repo_id_edit.text().strip():
                dataset_name = re.sub(r'[^A-Za-z0-9._-]+', '_', Path(path).name).strip('._-') or 'dataset'
                namespace = re.sub(r'[^A-Za-z0-9._-]+', '_', os.getenv('USER', 'user')).strip('._-') or 'user'
                self.training_repo_id_edit.setText(f'{namespace}/{dataset_name}')

    def _start_training_command(self, spec, action: str):
        if self._training_process is not None:
            self.training_log.append(f'已有训练任务正在运行，无法启动“{action}”。')
            return
        proc = self._training_process_factory()
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda p=proc: self._on_training_process_output(p))
        proc.finished.connect(
            lambda code, status, p=proc: self._on_training_process_finished(p, code, status)
        )
        proc.errorOccurred.connect(
            lambda error, p=proc: self._on_training_process_error(p, error)
        )
        if not spec.remote:
            proc.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
            proc.setWorkingDirectory(_WORKSPACE_DIR)
        self._training_process = proc
        self._training_active_action = action
        self._training_process_server = self._selected_training_server()
        self._training_stop_requested = False
        self.training_progress.setRange(0, 0)
        self.training_progress.setVisible(True)
        self.training_log.append(f'[{action}] 已启动。')
        self._set_training_controls_enabled(self._training_connected)
        proc.start(spec.program, list(spec.arguments))

    def _on_training_process_output(self, proc):
        data = proc.readAllStandardOutput().data()
        text = data.decode('utf-8', errors='replace')
        if text:
            self.training_log.moveCursor(QTextCursor.End)
            self.training_log.insertPlainText(text)
            self.training_log.ensureCursorVisible()

    def _on_training_process_error(self, proc, error):
        if proc is not self._training_process:
            return
        if error == QProcess.FailedToStart:
            self.training_log.append(f'[启动失败] {proc.errorString()}')
            self._finish_training_process(proc, -1)
        else:
            message = proc.errorString()
            if message:
                self.training_log.append(f'[进程错误] {message}')

    def _on_training_process_finished(self, proc, code, _status):
        if proc is self._training_process:
            self._on_training_process_output(proc)
            self._finish_training_process(proc, code)

    def _finish_training_process(self, proc, code):
        if proc is not self._training_process:
            return
        self._training_stop_timer.stop()
        action = self._training_active_action or '任务'
        cancelled = self._training_stop_requested
        self._training_process = None
        self._training_active_action = None
        self._training_process_server = None
        self._training_stop_requested = False
        self.training_progress.setVisible(False)
        if cancelled:
            self.training_log.append(f'[{action}] 已停止。')
        elif code == 0:
            self.training_log.append(f'[{action}] 完成。')
            if action == '复制仿真数据到训练机' and self._pending_simulation_dataset_transfer:
                destination_path, repo_id = self._pending_simulation_dataset_transfer
                self.training_dataset_edit.setText(destination_path)
                self.training_repo_id_edit.setText(repo_id)
                self.training_dataset_remote_check.setChecked(True)
                self.training_log.append(
                    f'[训练数据] 已切换到训练机数据集：{destination_path}。现在可运行环境检查后开始训练。'
                )
        else:
            self.training_log.append(f'[{action}] 失败（退出码 {code}）。')
        if action == '复制仿真数据到训练机':
            self._pending_simulation_dataset_transfer = None
        self._set_training_controls_enabled(self._training_connected)

    def _upload_training_dataset(self):
        if not self._training_connected:
            self.training_log.append('请先连接并检查训练环境。')
            return
        server = self._selected_training_server()
        if server.get('local'):
            try:
                config = self._training_config()
                TrainingCommandBuilder.validate_dataset(config.dataset_path, config.dataset_repo_id)
            except ValueError as exc:
                self.training_log.append(f'[上传数据] {exc}')
                return
            self.training_log.append('[上传数据] 本机训练使用所选数据集，无需上传。')
            return
        try:
            config = self._training_config()
            spec = TrainingCommandBuilder.build_upload(
                server, config.dataset_path, config.dataset_repo_id,
                dataset_is_remote=config.dataset_is_remote,
            )
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[上传数据] {exc}')
            return
        self._start_training_command(spec, '上传数据')

    def _start_training(self):
        if not self._training_connected:
            self.training_log.append('请先连接训练环境。')
            return
        server = self._selected_training_server()
        config = self._training_config()
        try:
            spec = TrainingCommandBuilder.build_training(
                server,
                self.training_local_environment_edit.text().strip(),
                config,
            )
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[开始训练] {exc}')
            return
        try:
            output_dir = self._training_output_directory(server, config)
        except ValueError as exc:
            self.training_log.append(f'[开始训练] {exc}')
            return
        self.training_log.append(f'[训练配置] {config.model}，数据集 {config.dataset_repo_id}，输出目录 {output_dir}')
        self._start_training_command(spec, '训练')

    def _stop_training(self):
        proc = self._training_process
        if proc is None or self._training_active_action != '训练':
            self.training_log.append('当前没有运行中的训练任务。')
            return
        self._training_stop_requested = True
        self.training_log.append('[训练] 正在请求停止…')
        server = self._training_process_server or {}
        try:
            if server.get('local'):
                pid = int(proc.processId())
                if pid > 0:
                    os.killpg(pid, signal.SIGINT)
                else:
                    proc.terminate()
            else:
                proc.write(b'\x03')
        except (OSError, AttributeError):
            proc.terminate()
        self._training_stop_timer.start(FORCE_STOP_TIMEOUT_MS)
        self._set_training_controls_enabled(self._training_connected)

    def _force_stop_training(self):
        proc = self._training_process
        if proc is None:
            return
        server = self._training_process_server or {}
        try:
            if server.get('local'):
                pid = int(proc.processId())
                if pid > 0:
                    os.killpg(pid, signal.SIGKILL)
            else:
                pid = int(proc.processId())
                if pid > 0:
                    os.killpg(pid, signal.SIGKILL)
                else:
                    proc.kill()
        except (OSError, AttributeError):
            proc.kill()

    def _training_output_directory(self, server, config):
        if config.output_dir:
            return config.output_dir
        dataset_name = config.dataset_repo_id.rsplit('/', 1)[-1]
        model_suffix = {'ACT': 'act', 'Pi0': 'pi0', 'Pi0.5': 'pi05', 'XVLA': 'xvla'}.get(config.model, 'model')
        if server.get('local'):
            return str(Path.home() / 'outputs' / f'{dataset_name}_{model_suffix}')
        remote_root = TrainingCommandBuilder._remote_root(server)
        return str(remote_root / 'outputs' / f'{dataset_name}_{model_suffix}')

    def _download_training_model(self):
        if not self._training_connected:
            self.training_log.append('请先连接训练环境。')
            return
        server = self._selected_training_server()
        config = self._training_config()
        try:
            output_dir = self._training_output_directory(server, config)
        except ValueError as exc:
            self.training_log.append(f'[下载模型] {exc}')
            return
        if server.get('local'):
            self.training_log.append(f'[下载模型] 本机训练产物位于：{output_dir}')
            return
        destination = QFileDialog.getExistingDirectory(
            self, '选择模型下载目录', str(Path.home() / 'models')
        )
        if not destination:
            return
        try:
            spec = TrainingCommandBuilder.build_download(server, output_dir, destination)
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[下载模型] {exc}')
            return
        self._start_training_command(spec, '下载模型')

    def _build_sensors_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName('sensorsPage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 22, 28, 24)
        root.setSpacing(12)

        title = QLabel('传感启动')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        subtitle = QLabel('启动相机、雷达、触觉，并查看实时状态。')
        subtitle.setObjectName('pageSubtitle')
        subtitle.setWordWrap(True)
        self.sensors_subtitle = subtitle
        root.addWidget(title)
        root.addWidget(subtitle)

        self.simulation_sensor_panel = self._build_simulation_sensor_panel()
        root.addWidget(self.simulation_sensor_panel)
        self.real_sensor_container = QWidget()
        real_root = QVBoxLayout(self.real_sensor_container)
        real_root.setContentsMargins(0, 0, 0, 0)
        real_root.setSpacing(12)
        root.addWidget(self.real_sensor_container, 1)
        root = real_root

        overview_card = QFrame()
        overview_card.setObjectName('sensorOverviewCard')
        overview_layout = QHBoxLayout(overview_card)
        overview_layout.setContentsMargins(18, 12, 18, 12)
        overview_layout.setSpacing(18)
        overview_title = QLabel('运行状态')
        overview_title.setObjectName('cardTitle')
        overview_layout.addWidget(overview_title)
        self.sensor_runtime_labels = {}
        for key, label in (
            ('camera', '相机'),
            ('video', 'VR 图传'),
            ('lidar', '雷达'),
            ('fast_lio', '定位'),
            ('tactile', '柔电触觉'),
        ):
            status_group = QVBoxLayout()
            status_group.setSpacing(2)
            name_label = QLabel(label)
            name_label.setObjectName('cardCopy')
            status_label = QLabel('● 未检测')
            status_label.setObjectName(
                f"sensorRuntime{key.title().replace('_', '')}"
            )
            status_label.setStyleSheet('color: #9aa4b2;')
            self.sensor_runtime_labels[key] = status_label
            status_group.addWidget(name_label)
            status_group.addWidget(status_label)
            overview_layout.addLayout(status_group)
        overview_layout.addStretch(1)
        refresh_status = QLabel('自动检测 · 每 3 秒')
        refresh_status.setObjectName('sensorStatusAuto')
        refresh_status.setStyleSheet('color: #708096;')
        overview_layout.addWidget(refresh_status)
        # Keep the live status strip at the top of the sensor page so it is
        # visible before scrolling through the four sensor sections.
        root.addWidget(overview_card)

        device_row = QHBoxLayout()
        device_row.setSpacing(12)
        camera_card = QFrame()
        camera_card.setObjectName('sensorCameraCard')
        camera_layout = QVBoxLayout(camera_card)
        camera_layout.setContentsMargins(18, 14, 18, 16)
        camera_layout.setSpacing(8)
        camera_title = QLabel('相机传感')
        camera_title.setObjectName('cardTitle')
        camera_copy = QLabel('选择帧率后启动；图传和预览按每路设置。')
        camera_copy.setObjectName('cardCopy')
        camera_copy.setWordWrap(True)
        self.sensor_camera_profile = QComboBox()
        self.sensor_camera_profile.setObjectName('sensorCameraProfile')
        self.sensor_camera_profile.addItem('四路相机 · 30 Hz', 'vla_30fps')
        self.sensor_camera_profile.addItem('四路相机 · 15 Hz', 'stable_15fps')
        self.sensor_camera_profile.addItem('四路相机 · 10 Hz 采集', 'stable_10fps')
        camera_actions = QHBoxLayout()
        camera_actions.setSpacing(8)
        self.btn_camera_ros = self._button('启动相机', 'primary')
        self.btn_camera_ros.setToolTip('按所选帧率启动四路 ROS2 相机数据')
        self.btn_camera_ros.clicked.connect(self._on_start_camera_ros)
        self.btn_camera = self._button('诊断 Viewer', 'secondary')
        self.btn_camera.setVisible(False)
        self.btn_camera.clicked.connect(self._on_start_camera_viewer)
        self.btn_camera_stop = self._button('停止相机', 'danger')
        self.btn_camera_stop.setEnabled(False)
        self.btn_camera_stop.clicked.connect(self._on_stop_camera_viewer)
        camera_actions.addWidget(self.btn_camera_ros)
        camera_actions.addWidget(self.btn_camera)
        camera_actions.addWidget(self.btn_camera_stop)
        camera_actions.addStretch(1)
        camera_layout.addWidget(camera_title)
        camera_layout.addWidget(camera_copy)
        camera_layout.addWidget(self.sensor_camera_profile)

        camera_grid = QGridLayout()
        camera_grid.setHorizontalSpacing(14)
        camera_grid.setVerticalSpacing(5)
        camera_grid.setColumnStretch(0, 1)
        for column, text in enumerate(('相机', '启用', '图传', '显示', '状态')):
            header = QLabel(text)
            header.setObjectName('cardCopy')
            header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter if column in (0, 4) else Qt.AlignCenter)
            camera_grid.addWidget(header, 0, column)
        for column, width in ((1, 48), (2, 58), (3, 58), (4, 92)):
            camera_grid.setColumnMinimumWidth(column, width)
        camera_specs = (
            ('head', '头部相机', '/cam_head/color/image'),
            ('left', '左手相机', '/cam_left/color/image'),
            ('right', '右手相机', '/cam_right/color/image'),
            ('base', '底盘相机', '/cam_base/color/image'),
        )
        for row, (key, label, topic) in enumerate(camera_specs, start=1):
            name = QLabel(label)
            name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            enabled = QCheckBox()
            enabled.setObjectName(f'camera{key.title()}Enabled')
            enabled.setChecked(True)
            video = QCheckBox('图传')
            video.setObjectName(f'camera{key.title()}Video')
            # These are configuration choices, not runtime-only controls.
            # They must be selectable on the first GUI launch, before the
            # camera process is started.
            video.setEnabled(True)
            preview = QCheckBox('显示')
            preview.setObjectName(f'camera{key.title()}Preview')
            preview.setEnabled(True)
            status = QLabel('● 未检测')
            status.setObjectName(f'camera{key.title()}Status')
            status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            status.setStyleSheet('color: #9aa4b2;')
            self.camera_controls[key] = {
                'enabled': enabled, 'video': video, 'preview': preview,
                'status': status, 'topic': topic,
            }
            enabled.toggled.connect(lambda checked, key=key: self._on_camera_enable_changed(key, checked))
            preview.toggled.connect(lambda _checked: self._sync_camera_preview())
            camera_grid.addWidget(name, row, 0)
            camera_grid.addWidget(enabled, row, 1, alignment=Qt.AlignCenter)
            camera_grid.addWidget(video, row, 2, alignment=Qt.AlignCenter)
            camera_grid.addWidget(preview, row, 3, alignment=Qt.AlignCenter)
            camera_grid.addWidget(status, row, 4)
        camera_layout.addLayout(camera_grid)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(6)
        for key, label, _topic in camera_specs:
            preview_label = QLabel(f'{label}\n未选择预览')
            preview_label.setObjectName(f'camera{key.title()}PreviewImage')
            preview_label.setAlignment(Qt.AlignCenter)
            preview_label.setFixedHeight(92)
            preview_label.setMinimumWidth(150)
            preview_label.setStyleSheet(
                'background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;'
            )
            self.camera_preview_labels[key] = preview_label
            preview_row.addWidget(preview_label, 1)
        camera_layout.addLayout(preview_row)

        camera_layout.addLayout(camera_actions)
        device_row.addWidget(camera_card, 1)

        lidar_card = QFrame()
        lidar_card.setObjectName('sensorLidarCard')
        lidar_layout = QVBoxLayout(lidar_card)
        lidar_layout.setContentsMargins(18, 14, 18, 16)
        lidar_layout.setSpacing(8)
        lidar_title = QLabel('Livox MID360S 雷达')
        lidar_title.setObjectName('cardTitle')
        lidar_copy = QLabel('点云和 IMU 输入。')
        lidar_copy.setObjectName('cardCopy')
        lidar_copy.setWordWrap(True)
        lidar_actions = QHBoxLayout()
        lidar_actions.setSpacing(8)
        self.btn_lidar = self._button('启动雷达', 'primary')
        self.btn_lidar.clicked.connect(self._on_start_lidar_viewer)
        self.btn_lidar_stop = self._button('停止', 'danger')
        self.btn_lidar_stop.setEnabled(False)
        self.btn_lidar_stop.clicked.connect(self._on_stop_lidar_viewer)
        lidar_actions.addWidget(self.btn_lidar)
        lidar_actions.addWidget(self.btn_lidar_stop)
        lidar_actions.addStretch(1)
        lidar_layout.addWidget(lidar_title)
        lidar_layout.addWidget(lidar_copy)
        lidar_layout.addStretch(1)
        lidar_layout.addLayout(lidar_actions)
        tactile_card = QFrame()
        tactile_card.setObjectName('sensorTactileCard')
        tactile_layout = QVBoxLayout(tactile_card)
        tactile_layout.setContentsMargins(18, 14, 18, 16)
        tactile_layout.setSpacing(8)
        tactile_title = QLabel('柔电触觉')
        tactile_title.setObjectName('cardTitle')
        tactile_copy = QLabel('柔电触觉采集与热力图预览。')
        tactile_copy.setObjectName('cardCopy')
        tactile_copy.setWordWrap(True)
        tactile_layout.addWidget(tactile_title)
        tactile_layout.addWidget(tactile_copy)
        self.sensor_tactile_profile = QComboBox()
        self.sensor_tactile_profile.setObjectName('sensorTactileProfile')
        for label, profile_id, rate in (
            ('触觉传感 · 30 Hz', 'rate_30hz', 30),
            ('触觉传感 · 15 Hz', 'rate_15hz', 15),
            ('触觉传感 · 10 Hz', 'rate_10hz', 10),
        ):
            self.sensor_tactile_profile.addItem(label, {'id': profile_id, 'rate': rate})
        self.sensor_tactile_profile.currentIndexChanged.connect(
            self._on_tactile_profile_changed
        )
        tactile_layout.addWidget(self.sensor_tactile_profile)
        tactile_grid = QGridLayout()
        tactile_grid.setHorizontalSpacing(14)
        tactile_grid.setVerticalSpacing(4)
        tactile_grid.setColumnStretch(0, 1)
        for column, text in enumerate(('传感器', '启用', '显示', '状态')):
            header = QLabel(text)
            header.setObjectName('cardCopy')
            header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter if column in (0, 3) else Qt.AlignCenter)
            tactile_grid.addWidget(header, 0, column)
        for column, width in ((1, 48), (2, 58), (3, 92)):
            tactile_grid.setColumnMinimumWidth(column, width)
        tactile_specs = (
            ('l_l_inner', '左手内侧左', '/tactile/l_l_inner/frame', True),
            ('l_r_inner', '左手内侧右', '/tactile/l_r_inner/frame', True),
            ('r_l_inner', '右手内侧左', '/tactile/r_l_inner/frame', True),
            ('r_r_inner', '右手内侧右', '/tactile/r_r_inner/frame', True),
        )
        for row, (key, label, topic, default_enabled) in enumerate(tactile_specs, start=1):
            name = QLabel(label)
            name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            enabled = QCheckBox()
            enabled.setObjectName(f'tactile{key.title().replace("_", "")}Enabled')
            enabled.setChecked(default_enabled)
            display = QCheckBox('显示')
            display.setObjectName(f'tactile{key.title().replace("_", "")}Preview')
            display.setEnabled(default_enabled)
            status = QLabel('● 未检测')
            status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            status.setStyleSheet('color: #9aa4b2;')
            self.tactile_controls[key] = {
                'enabled': enabled, 'display': display, 'status': status,
                'topic': topic,
            }
            enabled.toggled.connect(
                lambda checked, key=key: self._on_tactile_enable_changed(key, checked)
            )
            display.toggled.connect(lambda _checked: self._sync_tactile_preview())
            tactile_grid.addWidget(name, row, 0)
            tactile_grid.addWidget(enabled, row, 1, alignment=Qt.AlignCenter)
            tactile_grid.addWidget(display, row, 2, alignment=Qt.AlignCenter)
            tactile_grid.addWidget(status, row, 3)
        tactile_layout.addLayout(tactile_grid)
        tactile_preview_row = QHBoxLayout()
        tactile_preview_row.setSpacing(6)
        for key, label, _topic, _default_enabled in tactile_specs:
            preview_label = QLabel(f'{label}\n未选择显示')
            preview_label.setObjectName(f'tactile{key.title().replace("_", "")}PreviewImage')
            preview_label.setAlignment(Qt.AlignCenter)
            preview_label.setFixedHeight(72)
            preview_label.setMinimumWidth(150)
            preview_label.setStyleSheet(
                'background: #e7ebf0; color: #7a8797; border: 1px solid #d0d8e2;'
            )
            self.tactile_preview_labels[key] = preview_label
            tactile_preview_row.addWidget(preview_label, 1)
        tactile_layout.addLayout(tactile_preview_row)
        self.dot_tactile = StatusDot()
        tactile_status = QLabel()
        tactile_status.setObjectName('sensorTactileDriverStatus')
        self.dot_tactile.bind_status_label(tactile_status, {
            'idle': '触觉待启动',
            'running': '触觉驱动运行中',
            'error': '触觉驱动异常',
        })
        tactile_actions = QHBoxLayout()
        tactile_actions.setObjectName('sensorTactileActions')
        tactile_actions.addWidget(self.dot_tactile)
        tactile_actions.addWidget(tactile_status)
        tactile_actions.addStretch(1)
        self.btn_tactile_start = self._button('启动触觉', 'primary')
        self.btn_tactile_start.setObjectName('sensorTactileStartButton')
        self.btn_tactile_start.clicked.connect(self._on_start_tactile)
        self.btn_tactile_stop = self._button('停止', 'danger')
        self.btn_tactile_stop.setObjectName('sensorTactileStopButton')
        self.btn_tactile_stop.setEnabled(False)
        self.btn_tactile_stop.clicked.connect(self._on_stop_tactile)
        tactile_actions.addWidget(self.btn_tactile_start)
        tactile_actions.addWidget(self.btn_tactile_stop)
        tactile_layout.addLayout(tactile_actions)
        processing_row = QHBoxLayout()
        processing_row.setSpacing(12)
        processing_row.addWidget(lidar_card, 1)

        video_card = QFrame()
        video_card.setObjectName('videoTransferCard')
        video_layout = QVBoxLayout(video_card)
        video_layout.setContentsMargins(18, 14, 18, 16)
        video_layout.setSpacing(8)
        video_title = QLabel('VR 图传')
        video_title.setObjectName('cardTitle')
        video_copy = QLabel('复用已启动的 ROS 2 相机话题，只负责编码并发送到 VR，不会重复启动相机。')
        video_copy.setObjectName('cardCopy')
        video_copy.setWordWrap(True)
        self.dot_video = StatusDot()
        video_status_row = QHBoxLayout()
        video_status = QLabel()
        video_status.setObjectName('statusText')
        self.dot_video.bind_status_label(video_status, {
            'idle': '图传待启动',
            'running': '图传运行中',
            'error': '图传异常',
        })
        video_status_row.addWidget(self.dot_video)
        video_status_row.addWidget(video_status)
        video_status_row.addStretch(1)

        source_row = QHBoxLayout()
        source_row.setSpacing(7)
        self.btn_video_head = self._button('头部画面', 'secondary')
        self.btn_video_left = self._button('左手画面', 'secondary')
        self.btn_video_right = self._button('右手画面', 'secondary')
        for button in (self.btn_video_head, self.btn_video_left, self.btn_video_right):
            button.setObjectName('videoSourceButton')
            button.setCheckable(True)
            button.setChecked(False)
            source_row.addWidget(button)

        video_actions = QHBoxLayout()
        self.btn_video_start = self._button('启动图传', 'primary')
        self.btn_video_start.setEnabled(False)
        self.btn_video_start.clicked.connect(self._on_start_video)
        self.btn_video_stop = self._button('停止图传', 'danger')
        self.btn_video_stop.setEnabled(False)
        self.btn_video_stop.clicked.connect(self._on_stop_video)
        video_actions.addWidget(self.btn_video_start)
        video_actions.addWidget(self.btn_video_stop)
        video_actions.addStretch(1)
        video_layout.addWidget(video_title)
        video_layout.addWidget(video_copy)
        video_layout.addLayout(video_status_row)
        video_layout.addLayout(source_row)
        video_layout.addLayout(video_actions)
        video_card.setVisible(False)
        video_card.setParent(camera_card)
        camera_layout.addWidget(video_card)
        # Compatibility aliases: VR source controls now live in each camera row.
        self.btn_video_head = self.camera_controls['head']['video']
        self.btn_video_left = self.camera_controls['left']['video']
        self.btn_video_right = self.camera_controls['right']['video']
        self.btn_video_base = self.camera_controls['base']['video']
        camera_actions.addWidget(self.btn_video_start)
        camera_actions.addWidget(self.btn_video_stop)
        device_row.removeWidget(camera_card)
        root.addWidget(camera_card)

        localization_card = QFrame()
        localization_card.setObjectName('sensorLocalizationCard')
        localization_layout = QVBoxLayout(localization_card)
        localization_layout.setContentsMargins(18, 14, 18, 16)
        localization_layout.setSpacing(8)
        localization_title = QLabel('FAST-LIO 定位 / 建图')
        localization_title.setObjectName('cardTitle')
        localization_copy = QLabel('依赖雷达；选择导航定位或建图模式。')
        localization_copy.setObjectName('cardCopy')
        localization_copy.setWordWrap(True)
        localization_actions = QHBoxLayout()
        localization_actions.setSpacing(8)
        self.sensor_localization_mode = QComboBox()
        self.sensor_localization_mode.setObjectName('sensorLocalizationMode')
        self.sensor_localization_mode.addItem('FAST-LIO2 · 导航定位（推荐）', 'navigation')
        self.sensor_localization_mode.addItem('FAST-LIO2 · 建图', 'mapping')
        self.btn_fast_lio_start = self._button('启动定位', 'primary')
        self.btn_fast_lio_start.clicked.connect(self._on_start_fast_lio)
        self.btn_fast_lio_stop = self._button('停止', 'danger')
        self.btn_fast_lio_stop.setEnabled(False)
        self.btn_fast_lio_stop.clicked.connect(self._on_stop_fast_lio)
        localization_actions.addWidget(self.sensor_localization_mode, 1)
        localization_actions.addWidget(self.btn_fast_lio_start)
        localization_actions.addWidget(self.btn_fast_lio_stop)
        localization_layout.addWidget(localization_title)
        localization_layout.addWidget(localization_copy)
        localization_layout.addStretch(1)
        localization_layout.addLayout(localization_actions)
        processing_row.addWidget(localization_card, 1)
        radar_card = QFrame()
        radar_card.setObjectName('sensorRadarCard')
        radar_layout = QVBoxLayout(radar_card)
        radar_layout.setContentsMargins(18, 14, 18, 16)
        radar_layout.setSpacing(8)
        radar_title = QLabel('雷达传感')
        radar_title.setObjectName('cardTitle')
        radar_copy = QLabel('雷达启动后，可启动 FAST-LIO 定位或建图。')
        radar_copy.setObjectName('cardCopy')
        radar_copy.setWordWrap(True)
        radar_layout.addWidget(radar_title)
        radar_layout.addWidget(radar_copy)
        radar_layout.addLayout(processing_row)
        # The two controls share one visual panel; their object names remain
        # stable for integrations and tests.
        root.addWidget(radar_card)
        root.addWidget(tactile_card)

        sensor_log_card, self.sensor_log_view, _ = self._build_log_panel(
            '传感器日志', 'sensorLogCard', 'sensorLog',
            '传感器启动与状态检测输出将在这里显示。', title_name='sensorLogTitle',
        )
        root.addWidget(sensor_log_card, 1)
        return page

    def _build_simulation_sensor_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName('simulationSensorPanel')
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        header = QGroupBox('4 · 仿真传感器（运行时动态创建 / 销毁）')
        header.setObjectName('simulationSensorStatusCard')
        header_layout = QHBoxLayout(header)
        self.sim_sensor_core_status = QLabel('等待 Isaac Sim 与机器人控制核心启动。')
        self.sim_sensor_core_status.setObjectName('simulationSensorCoreStatus')
        self.sim_sensor_core_status.setWordWrap(True)
        header_layout.addWidget(self.sim_sensor_core_status, 1)
        self.btn_simulation_sensor_refresh = self._button('刷新传感器状态', 'secondary')
        self.btn_simulation_sensor_refresh.setObjectName('simulationSensorRefreshButton')
        self.btn_simulation_sensor_refresh.clicked.connect(
            self._refresh_simulation_sensor_status
        )
        header_layout.addWidget(self.btn_simulation_sensor_refresh)
        layout.addWidget(header)

        hint = QLabel(
            '先启动仿真核心和机器人，再按需创建传感器。创建会加载传感器实体、渲染资源及 ROS 2 发布图；销毁会释放对应资源。'
        )
        hint.setObjectName('cardCopy')
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.sim_sensor_controls = {}
        self.sim_sensor_status_labels = {}
        self.sim_sensor_preview_checks = {}
        self.sim_sensor_preview_labels = {}
        self.sim_sensor_topics = {}

        camera_group = QGroupBox('RGB-D 相机')
        camera_grid = QGridLayout(camera_group)
        camera_grid.setHorizontalSpacing(10)
        camera_grid.setVerticalSpacing(8)
        camera_specs = (
            ('camera_head', '头部相机', '/cam_head/color/image'),
            ('camera_left', '左手相机', '/cam_left/color/image'),
            ('camera_right', '右手相机', '/cam_right/color/image'),
            ('camera_base', '底盘相机', '/cam_base/color/image'),
        )
        for index, spec in enumerate(camera_specs):
            camera_grid.addWidget(self._build_simulation_camera_card(*spec), index // 2, index % 2)
        layout.addWidget(camera_group)

        range_group = QGroupBox('距离与惯性传感器')
        range_layout = QVBoxLayout(range_group)
        range_layout.setSpacing(8)
        range_layout.addWidget(
            self._build_simulation_sensor_row(
                'lidar', 'Livox MID360S 雷达', '/openflex/livox_frame/lidar'
            )
        )
        range_layout.addWidget(
            self._build_simulation_sensor_row('imu', 'IMU', '/livox/imu')
        )
        layout.addWidget(range_group)
        layout.addStretch(1)
        self._refresh_simulation_sensor_controls()
        return panel

    def _build_simulation_camera_card(self, sensor_id: str, title: str, topic: str) -> QWidget:
        card = QFrame()
        card.setObjectName('simulationSensorRow')
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        heading = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName('cardTitle')
        status_label = QLabel('● 未创建')
        status_label.setObjectName(f'simSensorStatus_{sensor_id}')
        status_label.setStyleSheet('color: #9aa4b2;')
        heading.addWidget(title_label, 1)
        heading.addWidget(status_label)
        layout.addLayout(heading)

        topic_label = QLabel(topic)
        topic_label.setObjectName('cardCopy')
        topic_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(topic_label)

        preview = QLabel('传感器未创建')
        preview.setObjectName(f'simSensorPreview_{sensor_id}')
        preview.setAlignment(Qt.AlignCenter)
        preview.setMinimumSize(240, 135)
        preview.setMaximumHeight(180)
        preview.setStyleSheet(
            'background: #eef1f5; color: #7a8797; border: 1px solid #d7dee8;'
        )
        layout.addWidget(preview)

        actions = QHBoxLayout()
        preview_check = QCheckBox('显示实时画面')
        preview_check.setObjectName(f'simSensorPreviewEnabled_{sensor_id}')
        preview_check.setChecked(False)
        preview_check.setEnabled(False)
        preview_check.toggled.connect(lambda _enabled: self._sync_preview_bridge())
        button = self._button('创建传感器', 'secondary')
        button.setObjectName(
            'simSensor' + ''.join(part.title() for part in sensor_id.split('_')) + 'Lifecycle'
        )
        button.setEnabled(False)
        button.clicked.connect(
            lambda _checked=False, key=sensor_id: self._on_simulation_sensor_action(key)
        )
        actions.addWidget(preview_check)
        actions.addStretch(1)
        actions.addWidget(button)
        layout.addLayout(actions)

        self.sim_sensor_controls[sensor_id] = button
        self.sim_sensor_status_labels[sensor_id] = status_label
        self.sim_sensor_preview_checks[sensor_id] = preview_check
        self.sim_sensor_preview_labels[sensor_id] = preview
        self.sim_sensor_topics[sensor_id] = topic
        return card

    def _build_simulation_sensor_row(self, sensor_id: str, title: str, topic: str) -> QWidget:
        row = QFrame()
        row.setObjectName('simulationSensorRow')
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(10, 8, 10, 8)
        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        title_label = QLabel(title)
        title_label.setObjectName('cardTitle')
        topic_label = QLabel(topic)
        topic_label.setObjectName('cardCopy')
        topic_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        status_label = QLabel('● 未连接')
        status_label.setObjectName(f'simSensorStatus_{sensor_id}')
        status_label.setStyleSheet('color: #9aa4b2;')
        text_layout.addWidget(title_label)
        text_layout.addWidget(topic_label)
        text_layout.addWidget(status_label)
        button = self._button('创建传感器', 'secondary')
        button.setObjectName(
            'simSensor' + ''.join(part.title() for part in sensor_id.split('_')) + 'Lifecycle'
        )
        button.setEnabled(False)
        button.clicked.connect(
            lambda _checked=False, key=sensor_id: self._on_simulation_sensor_action(key)
        )
        row_layout.addLayout(text_layout, 1)
        row_layout.addWidget(button)
        self.sim_sensor_controls[sensor_id] = button
        self.sim_sensor_status_labels[sensor_id] = status_label
        return row

    def _build_deploy_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName('deployPage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 24, 28, 28)
        root.setSpacing(12)

        heading = QVBoxLayout()
        eyebrow = QLabel('Workspace / Installer')
        eyebrow.setObjectName('deploymentEyebrow')
        title = QLabel('部署中心')
        title.setObjectName('pageTitle')
        title.setFont(QFont('Sans', 22, QFont.Bold))
        subtitle = QLabel('对应 install_openflex_drivers_and_build.sh 的全部安装与编译入口。')
        subtitle.setObjectName('pageSubtitle')
        subtitle.setWordWrap(True)
        heading.addWidget(eyebrow)
        heading.addWidget(title)
        heading.addWidget(subtitle)
        root.addLayout(heading)

        cards = QWidget()
        cards.setObjectName('deploymentCardGrid')
        card_grid = QGridLayout(cards)
        card_grid.setContentsMargins(0, 0, 0, 0)
        card_grid.setHorizontalSpacing(10)
        card_grid.setVerticalSpacing(10)
        self.deployment_card_buttons = []
        self.deployment_card_statuses = {}
        self._deployment_task_id = next(iter(DEPLOYMENT_TASKS))
        for index, task in enumerate(DEPLOYMENT_TASKS.values()):
            card = QFrame()
            card.setObjectName('deploymentTaskCard')
            card.setProperty('taskId', task.task_id)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(14, 13, 14, 13)
            card_layout.setSpacing(7)

            card_title = QLabel(task.label)
            card_title.setObjectName('deploymentCardTitle')
            flag = QLabel(task.script_flag)
            flag.setObjectName('deploymentCardFlag')
            copy = QLabel(task.risk)
            copy.setObjectName('deploymentCardCopy')
            copy.setWordWrap(True)
            card_footer = QHBoxLayout()
            status = QLabel('待执行')
            status.setObjectName('deploymentCardStatus')
            status.setProperty('state', 'idle')
            run_button = self._button('执行', 'primary')
            run_button.setObjectName(f'deploymentRunButton_{task.task_id.replace("-", "_")}')
            run_button.clicked.connect(
                lambda checked=False, task_id=task.task_id: self._on_deployment_card_run(task_id)
            )
            card_footer.addWidget(status)
            card_footer.addStretch(1)
            card_footer.addWidget(run_button)
            card_layout.addWidget(card_title)
            card_layout.addWidget(flag)
            card_layout.addWidget(copy, 1)
            card_layout.addLayout(card_footer)
            card_grid.addWidget(card, index // 2, index % 2)
            self.deployment_card_buttons.append(run_button)
            self.deployment_card_statuses[task.task_id] = status
        card_grid.setColumnStretch(0, 1)
        card_grid.setColumnStretch(1, 1)
        root.addWidget(cards)

        options = QFrame()
        options.setObjectName('deploymentActions')
        options_layout = QVBoxLayout(options)
        options_layout.setContentsMargins(14, 12, 14, 12)
        options_layout.setSpacing(9)

        action_row = QHBoxLayout()
        self.btn_deployment_cancel = self._button('取消任务', 'danger')
        self.btn_deployment_cancel.setEnabled(False)
        self.deployment_status = QLabel('待执行')
        self.deployment_status.setObjectName('deploymentStatus')
        action_row.addWidget(self.btn_deployment_cancel)
        action_row.addStretch(1)
        action_row.addWidget(self.deployment_status)
        options_layout.addLayout(action_row)

        root.addWidget(options)

        log_card, self.deployment_log, _ = self._build_log_panel(
            '部署日志', 'deploymentLogCard', 'deploymentLog',
            '部署和编译命令的实时输出将在这里显示。',
        )

        self.deployment_command_builder = DeploymentCommandBuilder(
            _DEPLOYMENT_SCRIPT, _WORKSPACE_DIR
        )
        self.deployment_runner = self._deployment_runner_factory(
            self.deployment_command_builder
        )
        self._deployment_dialog = None
        self._sudo_prompt_shown = False
        self.deployment_runner.output.connect(self._on_deployment_output)
        self.deployment_runner.state_changed.connect(self._on_deployment_state_changed)
        self.deployment_runner.finished.connect(self._on_deployment_finished)
        self.btn_deployment_cancel.clicked.connect(self.deployment_runner.cancel)

        root.addWidget(log_card, 1)
        return page

    def _select_deployment_task(self, task_id: str):
        if task_id not in DEPLOYMENT_TASKS:
            return False
        self._deployment_task_id = task_id
        for card in self.findChildren(QFrame, 'deploymentTaskCard'):
            selected = card.property('taskId') == task_id
            card.setProperty('selected', selected)
            card.style().unpolish(card)
            card.style().polish(card)
        return True

    def _on_deployment_card_run(self, task_id: str):
        self._select_deployment_task(task_id)
        self._on_deployment_run()

    def _selected_deployment_task_id(self) -> str:
        return self._deployment_task_id

    def _on_deployment_run(self):
        task_id = self._selected_deployment_task_id()
        task = DEPLOYMENT_TASKS[task_id]
        conflict = self._deployment_conflict_reason()
        if conflict:
            self._on_deployment_output(f'[无法启动] {conflict}\n')
            self.deployment_status.setText('存在运行冲突')
            return
        config_dialog = DeploymentConfigDialog(task_id, self)
        self._deployment_dialog = config_dialog
        config_dialog.configuration_ready.connect(
            lambda configuration, task_id=task_id, dialog=config_dialog:
            self._start_deployment_from_dialog(task_id, configuration, dialog)
        )
        config_dialog.cancel_execution.connect(self.deployment_runner.cancel)
        config_dialog.sudo_password_submitted.connect(self.deployment_runner.send_input)
        try:
            config_dialog.exec()
        except Exception as exc:
            self._on_deployment_output(f'[弹窗失败] {exc}\n')
        finally:
            if self._deployment_dialog is config_dialog:
                self._deployment_dialog = None

    def _start_deployment_from_dialog(self, task_id: str, configuration: dict, dialog):
        try:
            self.deployment_runner.start(
                task_id,
                dry_run=False,
                input_lines=configuration.get('input_lines', []),
            )
        except Exception as exc:
            self._on_deployment_output(f'[启动失败] {exc}\n')
            dialog.show_execution_result(False, -1)

    def _on_deployment_output(self, text: str):
        if (
            self.deployment_runner.is_running
            and not self._sudo_prompt_shown
            and re.search(r"(?:password|密码).*[:：]", text, re.IGNORECASE)
        ):
            self._prompt_for_sudo_password()
        cursor = self.deployment_log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.deployment_log.setTextCursor(cursor)
        self.deployment_log.ensureCursorVisible()
        if self._deployment_dialog is not None:
            update_output = getattr(self._deployment_dialog, "update_execution_output", None)
            if update_output is not None:
                update_output(text)

    def _prompt_for_sudo_password(self):
        self._sudo_prompt_shown = True
        if self._deployment_dialog is not None:
            self._deployment_dialog.show_sudo_prompt()

    def _on_deployment_state_changed(self, state: str):
        labels = {
            'running': '执行中',
            'success': '执行成功',
            'failed': '执行失败',
            'cancelled': '已取消',
        }
        running = state == 'running'
        if not running:
            self._sudo_prompt_shown = False
        self.deployment_status.setText(labels.get(state, state))
        self.btn_deployment_cancel.setEnabled(running)
        if self.deployment_card_buttons:
            for button in self.deployment_card_buttons:
                button.setEnabled(not running)
        active_task = self.deployment_runner.active_task if running else None
        for task_id, status_label in self.deployment_card_statuses.items():
            status_label.setText(
                '执行中' if task_id == active_task else labels.get(state, '待执行') if task_id == self._selected_deployment_task_id() else '待执行'
            )
        self._set_robot_actions_locked_for_deployment(running)

    def _on_deployment_finished(self, task_id: str, exit_code: int, success: bool):
        task = DEPLOYMENT_TASKS.get(task_id)
        label = task.label if task else task_id
        result = '完成' if success else '失败'
        self._on_deployment_output(f'\n[{label}] {result}，退出码 {exit_code}\n')
        if self._deployment_dialog is not None:
            detail = ""
            if not success:
                detail = getattr(self.deployment_runner, "output_tail", "").strip()[-1600:]
            self._deployment_dialog.show_execution_result(success, exit_code, detail)

    @staticmethod
    def _process_is_running(process) -> bool:
        return process is not None and process.state() != QProcess.NotRunning

    def _deployment_conflict_reason(self) -> str | None:
        if self._motor_maintenance_active():
            return '电机管理仍占用直接硬件连接，请先退出电机管理'
        process_labels = (
            (self._proc_bringup, '整机控制仍在运行'),
            (self._proc_vr, 'VR 遥操作仍在运行'),
            (self._proc_video, '图传仍在运行'),
            (self._proc_camera_ros, 'RealSense ROS 任务仍在运行'),
            (self._proc_camera, 'RealSense Viewer 仍在运行'),
            (self._proc_lidar, 'Livox 雷达驱动仍在运行'),
            (self._proc_fast_lio, 'FAST-LIO2 仍在运行'),
            (self._proc_tactile, '柔电触觉驱动仍在运行'),
            (self._proc_data_collection, '数据采集仍在运行'),
            (self._proc_data_management, '数据管理操作仍在运行'),
        )
        for process, reason in process_labels:
            if self._process_is_running(process):
                return reason
        return None

    def _deployment_runtime_widgets(self):
        return (
            self.btn_enable_can,
            self.btn_disable_can,
            self.btn_status,
            self.btn_hand_mode,
            self.btn_bringup_start,
            self.btn_bringup_stop,
            self.btn_bringup_vr_start,
            self.btn_bringup_vr_stop,
            self.btn_vr_start,
            self.btn_vr_stop,
            self.btn_video_head,
            self.btn_video_left,
            self.btn_video_right,
            self.btn_video_start,
            self.btn_video_stop,
            self.btn_camera_ros,
            self.btn_camera,
            self.btn_camera_stop,
            self.btn_lidar,
            self.btn_lidar_stop,
            self.btn_fast_lio_start,
            self.btn_fast_lio_stop,
            self.btn_tactile_start,
            self.btn_tactile_stop,
            self.btn_data_collection_start,
            self.btn_data_collection_stop,
            self.btn_shutdown_all,
            self.nav_buttons[1],
            self.motor_page,
        )

    def _set_robot_actions_locked_for_deployment(self, locked: bool):
        widgets = self._deployment_runtime_widgets()
        if locked and self._deployment_locked_states is None:
            self._deployment_locked_states = {
                widget: widget.isEnabled() for widget in widgets
            }
            for widget in widgets:
                widget.setEnabled(False)
        elif not locked and self._deployment_locked_states is not None:
            for widget, was_enabled in self._deployment_locked_states.items():
                widget.setEnabled(was_enabled)
            self._deployment_locked_states = None

    def _deployment_blocks_action(self, action: str) -> bool:
        if self.deployment_runner and self.deployment_runner.is_running:
            self._log_err(f'部署任务运行期间不可{action}')
            return True
        return False

    def _build_log_panel(
        self,
        title: str,
        panel_name: str,
        log_name: str,
        placeholder: str,
        *,
        title_name: str | None = None,
        extra_header_widget: QWidget | None = None,
    ) -> tuple[QFrame, QTextEdit, QPushButton]:
        """Create a consistent, bounded log panel for every control-center page."""
        panel = QFrame()
        panel.setObjectName(panel_name)
        panel.setProperty('standardLogPanel', True)
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(15, 14, 15, 15)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName(title_name or f'{log_name}Title')
        title_label.setProperty('standardLogTitle', True)
        title_label.setMinimumWidth(72)
        header.addWidget(title_label)
        header.addStretch(1)
        if extra_header_widget is not None:
            header.addWidget(extra_header_widget)

        clear_button = self._button('清空', 'text')
        clear_button.setObjectName(f'{log_name}ClearButton')
        clear_button.setProperty('standardLogClear', True)
        header.addWidget(clear_button)

        log = QTextEdit()
        log.setObjectName(log_name)
        log.setProperty('standardLogView', True)
        log.setReadOnly(True)
        log.document().setMaximumBlockCount(4000)
        log.setFont(QFont('Monospace', 12))
        log.setMinimumHeight(180)
        log.setPlaceholderText(placeholder)
        log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        clear_button.clicked.connect(log.clear)

        layout.addLayout(header)
        layout.addWidget(log, 1)
        return panel, log, clear_button

    @staticmethod
    def _button(text: str, variant: str) -> QPushButton:
        button = QPushButton(text)
        button.setProperty('variant', variant)
        button.setMinimumHeight(36)
        return button

    @staticmethod
    def _build_control_step(number: str, title: str, description: str,
                            dot: StatusDot, buttons: tuple,
                            state_texts: dict,
                            primary: bool = False) -> QFrame:
        step = QFrame()
        step.setObjectName('controlStep')
        step.setProperty('primaryStep', primary)
        step.setMinimumHeight(196 if primary else 116)
        if primary:
            step.setMinimumWidth(430)
        layout = QHBoxLayout(step)
        layout.setContentsMargins(20, 15, 20, 15)
        layout.setSpacing(14)

        number_label = QLabel(number)
        number_label.setObjectName('stepNumber')
        number_label.setAlignment(Qt.AlignCenter)
        number_label.setFixedSize(30, 30)
        layout.addWidget(number_label, 0, Qt.AlignTop)

        copy_layout = QVBoxLayout()
        copy_layout.setSpacing(4)
        title_label = QLabel(title)
        title_label.setObjectName('controlStepTitle')
        title_label.setFont(QFont('Sans', 11, QFont.Bold))
        description_label = QLabel(description)
        description_label.setObjectName('controlStepCopy')
        description_label.setWordWrap(True)
        status_layout = QHBoxLayout()
        status_layout.setSpacing(6)
        status_label = QLabel()
        status_label.setObjectName('statusText')
        dot.bind_status_label(status_label, state_texts)
        status_layout.addWidget(dot)
        status_layout.addWidget(status_label)
        status_layout.addStretch(1)
        copy_layout.addWidget(title_label)
        copy_layout.addWidget(description_label)
        copy_layout.addLayout(status_layout)

        layout.addWidget(number_label, 0, Qt.AlignTop)
        layout.addLayout(copy_layout, 1)
        actions = QVBoxLayout()
        actions.setSpacing(6)
        for button in buttons:
            button.setFixedWidth(154)
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)
        return step

    # ── 日志 ─────────────────────────────────────────────────────
    def _append_log(self, text: str):
        self.log_view.append(text)
        self.log_view.moveCursor(QTextCursor.End)

    def _append_log_html(self, html: str):
        self.log_view.append(html)
        self.log_view.moveCursor(QTextCursor.End)

    def _log(self, msg: str):
        """线程安全日志"""
        self._signals.log.emit(msg)

    def _log_ok(self, msg: str):
        self._signals.log_html.emit(f'<span style="color:#2ecc71">{msg}</span>')

    def _log_err(self, msg: str):
        self._signals.log_html.emit(f'<span style="color:#e74c3c">{msg}</span>')

    def _call_ui(self, callback):
        self._signals.ui.emit(callback)

    @staticmethod
    def _run_ui_callback(callback):
        callback()

    # ── 1. CAN 总线 ─────────────────────────────────────────────
    def _on_enable_can(self):
        if self._deployment_blocks_action('启用 CAN'):
            return
        self._start_enable_can()

    def _start_enable_can(self, start_sequence: bool = False):
        self._start_sequence_after_can = start_sequence
        if start_sequence:
            self._auto_start_vr_pending = False
        self._set_can_buttons_enabled(False, False)
        self.dot_can.set_state('running')
        threading.Thread(target=self._enable_can_worker, daemon=True).start()

    def _enable_can_worker(self):
        self._log('=' * 50)
        self._log('启用全部 CAN 通道...')
        if not os.path.exists(_CAN_HELPER):
            self._log_err(f'CAN helper 不存在: {_CAN_HELPER}')
            self._start_sequence_after_can = False
            self._call_ui(self._refresh_can_ui_state)
            return

        try:
            ret = subprocess.run(
                ['bash', _CAN_HELPER],
                capture_output=True, text=True, timeout=60
            )
        except subprocess.TimeoutExpired:
            self._log_err('CAN helper 执行超时')
            self._start_sequence_after_can = False
            self._call_ui(self._refresh_can_ui_state)
            return
        except Exception as e:
            self._log_err(f'执行 CAN helper 异常: {e}')
            self._start_sequence_after_can = False
            self._call_ui(self._refresh_can_ui_state)
            return

        output = (ret.stdout or '').strip()
        err_output = (ret.stderr or '').strip()
        if output:
            for line in output.splitlines():
                self._log(line)
        if err_output:
            for line in err_output.splitlines():
                self._log_err(line)

        if ret.returncode == 0:
            self._log_ok('全部 CAN 通道已启用')
            self._signals.log.emit('')  # trigger UI update
            self._call_ui(self._refresh_can_ui_state)
            if self._start_sequence_after_can:
                self._log('CAN 已就绪，继续启动整机控制...')
                self._call_ui(self._start_bringup_then_wait_for_vr)
        else:
            self._log_err(f'CAN helper 退出失败 (code={ret.returncode})')
            self._call_ui(self._refresh_can_ui_state)

        self._start_sequence_after_can = False

    def _on_disable_can(self):
        if self._deployment_blocks_action('禁用 CAN'):
            return
        self._auto_start_vr_pending = False
        self._start_sequence_after_can = False
        self._set_can_buttons_enabled(False, False)
        self.dot_can.set_state('running')
        threading.Thread(target=self._disable_can_worker, daemon=True).start()

    def _disable_can_worker(self):
        self._log('=' * 50)
        self._log('禁用全部 CAN 通道...')
        if not os.path.exists(_DISABLE_CAN_HELPER):
            self._log_err(f'CAN disable helper 不存在: {_DISABLE_CAN_HELPER}')
            self._call_ui(self._refresh_can_ui_state)
            return

        try:
            ret = subprocess.run(
                ['bash', _DISABLE_CAN_HELPER],
                capture_output=True, text=True, timeout=60
            )
        except subprocess.TimeoutExpired:
            self._log_err('CAN disable helper 执行超时')
            self._call_ui(self._refresh_can_ui_state)
            return
        except Exception as e:
            self._log_err(f'执行 CAN disable helper 异常: {e}')
            self._call_ui(self._refresh_can_ui_state)
            return

        output = (ret.stdout or '').strip()
        err_output = (ret.stderr or '').strip()
        if output:
            for line in output.splitlines():
                self._log(line)
        if err_output:
            for line in err_output.splitlines():
                self._log_err(line)

        if ret.returncode == 0:
            self._log_ok('全部 CAN 通道已禁用')
        else:
            self._log_err(f'CAN disable helper 退出失败 (code={ret.returncode})')
        self._call_ui(self._refresh_can_ui_state)

    def _set_can_buttons_enabled(self, enable_allowed: bool, disable_allowed: bool):
        self.btn_enable_can.setEnabled(enable_allowed)
        self.btn_disable_can.setEnabled(disable_allowed)

    def _refresh_can_ui_state(self):
        existing = [iface for iface in ROBOT_CAN_CONFIG if self._iface_exists(iface)]
        up_ifaces = [iface for iface in existing if self._iface_up(iface)]

        if not existing:
            self.dot_can.set_state('error')
            self._set_can_buttons_enabled(False, False)
        elif len(up_ifaces) == len(existing):
            self.dot_can.set_state('running')
            self._set_can_buttons_enabled(False, True)
        elif up_ifaces:
            self.dot_can.set_state('error')
            self._set_can_buttons_enabled(True, True)
        else:
            self.dot_can.set_state('idle')
            self._set_can_buttons_enabled(True, False)

    # ── 2. 检查电机状态 ──────────────────────────────────────────
    def _on_check_status(self):
        if self._deployment_blocks_action('检查电机状态'):
            return
        self.btn_status.setEnabled(False)
        self.dot_status.set_state('running')
        threading.Thread(target=self._check_status_worker, daemon=True).start()

    def _check_status_worker(self):
        self._log('=' * 50)
        self._log('检查全部电机状态...')

        # 使用 check_motor_status.py 脚本（不依赖 openflex_driver 包）
        script_path = os.path.join(
            _SRC_DIR, 'openflex_integrated', 'openflex_manager', 'scripts', 'check_motor_status.py'
        )

        if not os.path.exists(script_path):
            self._log_err(f'脚本不存在: {script_path}')
            self._call_ui(lambda: self.dot_status.set_state('idle'))
            self._call_ui(lambda: self.btn_status.setEnabled(True))
            return

        try:
            import subprocess
            result = subprocess.run(
                ['python3', script_path],
                capture_output=True,
                text=True,
                timeout=30
            )

            # 输出脚本结果
            if result.stdout:
                self._log(result.stdout.rstrip())
            if result.stderr:
                self._log_err(result.stderr.rstrip())

            all_ok = (result.returncode == 0)
        except subprocess.TimeoutExpired:
            self._log_err('检查超时（30秒）')
            all_ok = False
        except Exception as e:
            self._log_err(f'执行脚本异常: {e}')
            all_ok = False

        self._log('')
        if all_ok:
            self._log_ok('全部电机状态正常')
        else:
            self._log_err('部分电机状态异常或无响应')

        self._call_ui(lambda: self.dot_status.set_state('idle'))
        self._call_ui(lambda: self.btn_status.setEnabled(True))

    @staticmethod
    def _iface_exists(iface: str) -> bool:
        ret = subprocess.run(
            ['ip', 'link', 'show', iface],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return ret.returncode == 0

    @staticmethod
    def _iface_up(iface: str) -> bool:
        ret = subprocess.run(
            ['ip', 'link', 'show', iface],
            capture_output=True,
            text=True,
        )
        if ret.returncode != 0:
            return False
        first_line = ret.stdout.splitlines()[0] if ret.stdout else ''
        flags_start = first_line.find('<')
        flags_end = first_line.find('>', flags_start + 1)
        if flags_start == -1 or flags_end == -1:
            return False
        flags = first_line[flags_start + 1:flags_end].split(',')
        return 'UP' in flags

    def _set_combined_buttons(self, start_enabled: bool, stop_enabled: bool):
        self.btn_bringup_vr_start.setEnabled(start_enabled)
        self.btn_bringup_vr_stop.setEnabled(stop_enabled)

    def _finish_combined_workflow(self):
        self._auto_start_vr_pending = False
        self._combined_start_active = False
        self._combined_bringup_owned = False
        self._combined_vr_owned = False
        self._combined_stop_pending = False
        self._set_combined_buttons(True, False)

    def _begin_combined_ready_poll(self, bringup_owned: bool):
        self._combined_start_active = True
        self._combined_bringup_owned = bringup_owned
        self._combined_vr_owned = False
        self._combined_stop_pending = False
        self._auto_start_vr_pending = True
        self._set_combined_buttons(False, True)
        QTimer.singleShot(COMBINED_VR_START_DELAY_MS, self._start_combined_vr_after_delay)

    def _start_combined_vr_after_delay(self):
        """Start the paired VR process after the fixed startup delay."""
        if not self._auto_start_vr_pending:
            return

        if self._proc_vr and self._proc_vr.state() != QProcess.NotRunning:
            self._auto_start_vr_pending = False
            self._finish_combined_workflow()
            return

        if self._proc_bringup is None or self._proc_bringup.state() == QProcess.NotRunning:
            self._log_err('整机控制未保持运行，已取消自动启动 VR')
            self._finish_combined_workflow()
            return

        self._log_ok('整机控制已启动，等待 4 秒后自动启动 VR 遥操作')
        self._auto_start_vr_pending = False
        self._on_start_vr()
        if self._proc_vr and self._proc_vr.state() != QProcess.NotRunning:
            self._combined_vr_owned = True
        else:
            self._finish_combined_workflow()

    def _on_start_bringup_vr(self):
        if self._deployment_blocks_action('启动整机控制+VR'):
            return
        if self._combined_start_active:
            self._log('整机控制+VR 已在启动或运行中')
            return
        if self._proc_vr and self._proc_vr.state() != QProcess.NotRunning:
            self._log('VR 遥操作已在运行中，请使用独立按钮管理')
            return

        if self._proc_bringup and self._proc_bringup.state() != QProcess.NotRunning:
            self._log('整机控制已在运行中，开始等待控制器就绪...')
            self._begin_combined_ready_poll(bringup_owned=False)
            return

        self._on_start_bringup()
        if self._proc_bringup is None or self._proc_bringup.state() == QProcess.NotRunning:
            self._finish_combined_workflow()
            return
        self._begin_combined_ready_poll(bringup_owned=True)

    def _start_bringup_then_wait_for_vr(self):
        """Compatibility entry point for a combined start without CAN orchestration."""
        self._on_start_bringup_vr()

    def _motor_maintenance_active(self) -> bool:
        return bool(
            self.motor_manager_adapter is not None
            and self.motor_manager_adapter.has_active_connection()
        )

    def _update_motor_page_lock(self):
        processes = (self._proc_bringup, self._proc_vr)
        locked = any(
            proc is not None and proc.state() != QProcess.NotRunning
            for proc in processes
        )
        self.btn_hand_mode.setEnabled(
            not locked
            and not self._combined_start_active
            and self._deployment_locked_states is None
        )
        if self.motor_page is not None:
            self.motor_page.setEnabled(not locked)
            self.motor_page.setToolTip(
                '整机控制或 VR 运行期间不可使用直接电机管理'
                if locked else ''
            )

    def _on_hand_mode_toggled(self, enabled: bool):
        self._o6_mode = bool(enabled)
        if self._o6_mode:
            self.btn_hand_mode.setText('灵巧手')
            self.btn_hand_mode.setToolTip('切换为夹爪模式')
        else:
            self.btn_hand_mode.setText('夹爪')
            self.btn_hand_mode.setToolTip('切换为灵巧手模式')

    # ── 3. 整机控制 ──────────────────────────────────────────────
    def _on_start_bringup(self):
        if self._deployment_blocks_action('启动整机控制'):
            return
        if self._proc_bringup and self._proc_bringup.state() != QProcess.NotRunning:
            self._log('整机控制已在运行中')
            return

        if self._motor_maintenance_active():
            self._log_err('整机控制启动已取消：电机管理仍有直接硬件连接，请先断开')
            self.dot_bringup.set_state('error')
            return

        unavailable_can = [
            iface for iface in ROBOT_CAN_CONFIG
            if not self._iface_exists(iface) or not self._iface_up(iface)
        ]
        if unavailable_can:
            self._log_err(
                '整机控制启动已取消，请先启用全部 CAN。'
                f'未就绪通道: {", ".join(unavailable_can)}'
            )
            self.dot_bringup.set_state('error')
            return

        self._log('=' * 50)
        self._log('启动整机控制...')

        bringup_launch = (
            'integrated_robot_o6_bringup.launch.py'
            if self._o6_mode else 'integrated_robot_bringup.launch.py'
        )
        cmd = (
            f'source {_SETUP_BASH} && '
            f'ros2 launch openarmx_integrated_bringup {bringup_launch} '
            'use_fake_hardware:=false '
            'chassis_steering_can:=can5 '
            'chassis_driving_can:=can4 '
            'left_arm_can:=can1 '
            'right_arm_can:=can0 '
            'lift_can:=can3 '
            'lift_node_id:=16 '
            'head_can:=can2 '
            'use_rviz:=true'
        )

        self._proc_bringup = self._launch_process(
            cmd, self.dot_bringup, self.btn_bringup_start, self.btn_bringup_stop, '整机控制'
        )
        if self._proc_bringup.state() != QProcess.NotRunning:
            self._update_motor_page_lock()
            self._start_battery_monitor()

    def _battery_node_is_running(self) -> bool:
        cmd = f'source {_SETUP_BASH} && ros2 node list'
        try:
            ret = subprocess.run(
                ['bash', '-c', cmd],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False
        if ret.returncode != 0:
            return False
        battery_node_names = {
            'jd_battery_node',
            'jd_battery_multi_node',
            'jd_battery_master_dual_node',
        }
        return any(
            name.rstrip('/').rsplit('/', 1)[-1] in battery_node_names
            for name in ret.stdout.splitlines()
        )

    def _start_battery_monitor(self):
        if self._proc_battery and self._proc_battery.state() != QProcess.NotRunning:
            self._log('电池监控已由本界面启动')
            return
        if self._battery_node_is_running():
            self._log_ok('检测到电池监控节点已在运行，继续使用现有节点')
            return

        self._log('启动电池监控...')
        cmd = (
            f'source {_SETUP_BASH} && '
            'ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py '
            'start_rviz:=false '
            'fix_serial_permission:=false'
        )
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_proc_output(proc))
        proc.finished.connect(
            lambda code, status: self._on_battery_finished(proc, code, status)
        )
        self._proc_battery = proc
        self._battery_stop_requested = False
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('setsid', ['--wait', 'bash', '-c', cmd])
        if not proc.waitForStarted(5000):
            self._log_err('电池监控启动失败，整机控制将继续运行')
            self._proc_battery = None
        else:
            self._log_ok(f'电池监控已启动 (PID: {proc.processId()})')

    def _stop_battery_monitor(self):
        proc = self._proc_battery
        if (
            proc is None
            or proc.state() == QProcess.NotRunning
            or self._battery_stop_requested
        ):
            return
        self._battery_stop_requested = True
        self._log('正在停止电池监控...')
        pid = proc.processId()
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError):
                proc.terminate()
        else:
            proc.terminate()
        QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, lambda: self._force_kill(proc, '电池监控'))

    def _on_battery_finished(self, proc: QProcess, code, status):
        if self._proc_battery is proc:
            self._proc_battery = None
        was_stopping = self._battery_stop_requested
        self._battery_stop_requested = False
        if code == 0 or was_stopping:
            self._log('电池监控已退出')
        else:
            self._log_err(f'电池监控退出 (code={code})，整机控制继续运行')

    def _on_stop_bringup(self):
        self._auto_start_vr_pending = False
        # 先失能底盘（controller_manager 还在），再杀 bringup 进程
        self._log('正在失能底盘...')
        self._deactivate_chassis(then_stop_bringup=True)

    def _deactivate_chassis(self, then_stop_bringup=False):
        """通过 ros2 control 将底盘控制器切为 inactive，停止电机并关闭 CAN"""
        cmd = (
            f'source {_SETUP_BASH} && '
            'ros2 control set_controller_state swerve_drive_controller inactive && '
            'ros2 control set_hardware_component_state swerve_drive_system inactive'
        )
        proc = subprocess.Popen(
            ['bash', '-c', cmd],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=self._ros_subprocess_environment(),
        )
        threading.Thread(
            target=self._wait_deactivate, args=(proc, then_stop_bringup),
            daemon=True
        ).start()

    def _wait_deactivate(self, proc, then_stop_bringup):
        try:
            _, stderr = proc.communicate(timeout=DEACTIVATE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            self._signals.log.emit('[ERR] 底盘失能超时')
            if then_stop_bringup:
                self._call_ui(self._do_stop_bringup)
            return

        if proc.returncode == 0:
            self._signals.log.emit('[OK] 底盘已失能')
        else:
            err = stderr.decode(errors='replace').strip()
            self._signals.log.emit(f'[ERR] 底盘失能失败: {err}')

        if then_stop_bringup:
            self._call_ui(self._do_stop_bringup)

    def _do_stop_bringup(self):
        self._stop_battery_monitor()
        if (
            self._combined_stop_pending
            and (
                self._proc_bringup is None
                or self._proc_bringup.state() == QProcess.NotRunning
            )
        ):
            self._finish_combined_workflow()
            return
        self._stop_process(self._proc_bringup, self.dot_bringup,
                           self.btn_bringup_start, self.btn_bringup_stop, '整机控制')

    def _stop_owned_combined_bringup(self):
        if not self._combined_bringup_owned:
            self._finish_combined_workflow()
            return
        proc = self._proc_bringup
        if proc is None or proc.state() == QProcess.NotRunning:
            self._finish_combined_workflow()
            return
        self._log('正在失能组合启动的底盘...')
        self._deactivate_chassis(then_stop_bringup=True)

    def _on_stop_bringup_vr(self):
        if not self._combined_start_active:
            self._log('整机控制+VR 未在运行')
            return
        self._auto_start_vr_pending = False
        self._combined_stop_pending = True
        self._set_combined_buttons(False, False)
        if self._combined_vr_owned:
            proc = self._proc_vr
            if proc and proc.state() != QProcess.NotRunning:
                self._stop_process(
                    proc, self.dot_vr, self.btn_vr_start, self.btn_vr_stop,
                    '组合启动的 VR 遥操作'
                )
                return
            self._combined_vr_owned = False
        self._stop_owned_combined_bringup()

    # ── 4. VR 遥操作 ─────────────────────────────────────────────
    def _on_start_vr(self):
        if self._deployment_blocks_action('启动 VR 遥操作'):
            return
        self._auto_start_vr_pending = False
        if self._proc_vr and self._proc_vr.state() != QProcess.NotRunning:
            self._log('VR 遥操作已在运行中')
            return


        if self._motor_maintenance_active():
            self._log_err('VR 遥操作启动已取消：电机管理仍有直接硬件连接，请先断开')
            self.dot_vr.set_state('error')
            return

        self._log('=' * 50)
        self._log('启动 VR 遥操作...')

        vr_chassis = 'true' if self.chk_vr_chassis.isChecked() else 'false'
        cmd = (
            f'source {_SETUP_BASH} && '
            'ros2 launch openarmx_integrated_bringup integrated_vr_teleop.launch.py '
            f'vr_chassis:={vr_chassis}'
        )

        self._proc_vr = self._launch_process(
            cmd, self.dot_vr, self.btn_vr_start, self.btn_vr_stop, 'VR 遥操作'
        )
        if self._proc_vr.state() != QProcess.NotRunning:
            self._update_motor_page_lock()

    def _on_stop_vr(self):
        self._auto_start_vr_pending = False
        self._stop_process(self._proc_vr, self.dot_vr,
                           self.btn_vr_start, self.btn_vr_stop, 'VR 遥操作')

    # ── 4.1 VR 图传 ──────────────────────────────────────────────
    def _set_video_source_buttons_enabled(self, enabled: bool):
        for button in (
            self.btn_video_head, self.btn_video_left, self.btn_video_right,
            self.btn_video_base,
        ):
            button.setEnabled(enabled)

    def _on_start_video(self):
        if self._deployment_blocks_action('启动图传'):
            return
        if self._proc_video and self._proc_video.state() != QProcess.NotRunning:
            self._log('图传已在运行中')
            self._sensor_log('VR 图传已在运行中')
            return

        selected = {
            'enable_head_video': self.btn_video_head.isChecked(),
            'enable_left_hand_video': self.btn_video_left.isChecked(),
            'enable_right_hand_video': self.btn_video_right.isChecked(),
            'enable_base_video': self.btn_video_base.isChecked(),
        }
        if not any(selected.values()):
            message = '图传启动已取消：请至少选择一个图传源'
            self._log_err(message)
            self._sensor_log_err(message)
            self.dot_video.set_state('error')
            return

        topics = set(self._topic_snapshot)
        required_topics = {
            'enable_head_video': '/cam_head/color/image',
            'enable_left_hand_video': '/cam_left/color/image',
            'enable_right_hand_video': '/cam_right/color/image',
            'enable_base_video': '/cam_base/color/image',
        }
        missing = [
            name.replace('enable_', '').replace('_video', '')
            for name, topic in required_topics.items()
            if selected[name] and topic not in topics
        ]
        if missing:
            message = (
                '图传启动已取消：请先在“传感启动”启动相机，缺少 '
                + '、'.join(missing) + ' 画面话题'
            )
            self._log_err(message)
            self._sensor_log_err(message)
            self.dot_video.set_state('error')
            self._refresh_sensor_runtime_statuses()
            return

        self._log('=' * 50)
        self._log('启动图传...')
        self._sensor_log('启动 VR 图传，复用已运行的相机话题...')
        forwarders = []
        for name, node_name, topic, port in (
            ('enable_head_video', 'vr_video_head', '/cam_head/color/image', 5600),
            ('enable_left_hand_video', 'vr_video_left', '/cam_left/color/image', 5601),
            ('enable_right_hand_video', 'vr_video_right', '/cam_right/color/image', 5602),
            ('enable_base_video', 'vr_video_base', '/cam_base/color/image', 5603),
        ):
            if selected[name]:
                forwarders.append(
                    'ros2 run openarmx_head_vision_h264 vr_video_forwarder '
                    f'--ros-args -r __node:={node_name} '
                    f'-p image_topic:={shlex.quote(topic)} '
                    f'-p udp_port:={port} -p flip_vertical:=false'
                )
        process_group = '\n'.join(f'  {command} &' for command in forwarders)
        cmd = (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            '{\n'
            f'{process_group}\n'
            '  wait\n'
            '}'
        )
        self._video_stop_requested = False
        self._set_video_source_buttons_enabled(False)
        self._proc_video = self._launch_process(
            cmd, self.dot_video, self.btn_video_start, self.btn_video_stop, '图传'
        )
        if self._proc_video.state() == QProcess.NotRunning:
            self._set_video_source_buttons_enabled(True)
        else:
            self._refresh_sensor_runtime_statuses()

    def _on_stop_video(self):
        if self._process_running(self._proc_video):
            self._video_stop_requested = True
            self._sensor_log('正在停止 VR 图传...')
        self._stop_process(self._proc_video, self.dot_video,
                           self.btn_video_start, self.btn_video_stop, '图传')

    # ── 5. 传感器检测 (Ultra版) ────────────────────────────────────
    def _set_sensor_runtime_state(self, key: str, ready: bool):
        label = self.sensor_runtime_labels[key]
        label.setText(f"● {'已就绪' if ready else '未检测'}")
        label.setProperty('state', 'ready' if ready else 'missing')
        label.setStyleSheet('color: #2f80ed;' if ready else 'color: #9aa4b2;')

    def _refresh_sensor_runtime_statuses(self, write_log: bool = True, topics: set[str] | None = None):
        topics = set(self._topic_snapshot) if topics is None else set(topics)
        compressed = self.sensor_camera_profile.currentData() == 'stable_15fps'
        enabled_cameras = 0
        camera_ready = True
        for key, controls in self.camera_controls.items():
            raw_topic = controls['topic']
            ready = (raw_topic + '/compressed' in topics) if compressed else (raw_topic in topics)
            rate = float(self._data_source_rates.get(f'camera_{key}', 0.0))
            if (
                ready
                and self._data_rate_monitor_started_at
                and rate <= 0.0
                and not self._rate_monitor_warming()
            ):
                ready = False
            if not controls['enabled'].isChecked():
                ready = False
            else:
                enabled_cameras += 1
            controls['status'].setText(f"● {'已就绪' if ready else '未检测'}")
            controls['status'].setStyleSheet('color: #2f80ed;' if ready else 'color: #9aa4b2;')
            if controls['enabled'].isChecked() and not ready:
                camera_ready = False
        camera_ready = bool(enabled_cameras) and camera_ready
        lidar_ready = '/livox/lidar' in topics and '/livox/imu' in topics
        fast_lio_ready = any(
            topic.startswith('/fastlio2/lio_')
            or topic.startswith('/fastlio2/raw/')
            or topic in {'/cloud_registered', '/path', '/aft_mapped_to_init'}
            for topic in topics
        )
        enabled_tactile_topics = {
            control['topic']
            for control in self.tactile_controls.values()
            if control['enabled'].isChecked()
        }
        tactile_ready = bool(enabled_tactile_topics) and enabled_tactile_topics.issubset(topics)
        for key, control in self.tactile_controls.items():
            rate = float(self._data_source_rates.get(f'tactile_{key}', 0.0))
            ready = (
                control['enabled'].isChecked()
                and control['topic'] in topics
                and (
                    not self._data_rate_monitor_started_at
                    or rate > 0.0
                    or self._rate_monitor_warming()
                )
            )
            control['status'].setText(f"● {'已就绪' if ready else '未检测'}")
            control['status'].setStyleSheet('color: #2f80ed;' if ready else 'color: #9aa4b2;')
        self._set_sensor_runtime_state('camera', camera_ready)
        self._set_sensor_runtime_state(
            'video', self._process_running(self._proc_video)
        )
        self._set_sensor_runtime_state('lidar', lidar_ready)
        self._set_sensor_runtime_state('fast_lio', fast_lio_ready)
        self._set_sensor_runtime_state('tactile', tactile_ready)
        if write_log:
            self._sensor_log(
                '状态刷新：相机{}，VR 图传{}，雷达{}，定位{}，柔电触觉{}'.format(
                    '已就绪' if camera_ready else '未检测',
                    '运行中' if self._process_running(self._proc_video) else '未启动',
                    '已就绪' if lidar_ready else '未检测',
                    '已就绪' if fast_lio_ready else '未检测',
                    '已就绪' if tactile_ready else '未检测',
                )
            )

    def _sensor_tactile_command(self) -> str:
        config_path = self._tactile_runtime_config or _TACTILE_DRIVER_CONFIG
        return (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            'ros2 launch openflex_tactile_driver tactile.launch.py '
            f'config:={shlex.quote(config_path)}'
        )

    def _on_tactile_enable_changed(self, key: str, enabled: bool):
        control = self.tactile_controls[key]
        control['display'].setEnabled(enabled)
        if not enabled:
            control['display'].setChecked(False)
        self._sync_tactile_preview()
        if self._process_running(self._proc_tactile):
            self._sensor_log('柔电触觉配置已更改，请停止并重新启动驱动后生效。')

    def _tactile_publish_rate_hz(self) -> float:
        data = self.sensor_tactile_profile.currentData()
        if isinstance(data, dict):
            return float(data.get('rate', 30))
        return 30.0

    def _on_tactile_profile_changed(self, _index: int):
        self._tactile_runtime_config = None
        self._tactile_dataset_runtime_config = None
        if self._process_running(self._proc_tactile):
            self._sensor_log('触觉频率已更改，请停止并重新启动驱动后生效。')

    def _prepare_tactile_runtime_config(self):
        try:
            with open(_TACTILE_DRIVER_CONFIG, encoding='utf-8') as stream:
                config = yaml.safe_load(stream) or {}
            sensors = config.get('sensors', {})
            target_rate = self._tactile_publish_rate_hz()
            changed = float(config.get('publish_rate_hz', 30.0)) != target_rate
            config['publish_rate_hz'] = target_rate
            for key, control in self.tactile_controls.items():
                if key not in sensors:
                    continue
                enabled = bool(control['enabled'].isChecked())
                if bool(sensors[key].get('enabled', False)) != enabled:
                    sensors[key]['enabled'] = enabled
                    changed = True
            if not changed:
                self._tactile_runtime_config = None
            else:
                handle = tempfile.NamedTemporaryFile(
                    mode='w', suffix='.yaml', prefix='openflex_tactile_gui_', delete=False,
                    encoding='utf-8'
                )
                with handle:
                    yaml.safe_dump(config, handle, allow_unicode=True, sort_keys=False)
                self._tactile_runtime_config = handle.name

            with open(_TACTILE_CONFIG, encoding='utf-8') as stream:
                dataset_config = yaml.safe_load(stream) or {}
            dataset_sensors = dataset_config.get('sensors', {})
            dataset_changed = float(dataset_config.get('publish_rate_hz', 30.0)) != target_rate
            dataset_config['publish_rate_hz'] = target_rate
            for key, control in self.tactile_controls.items():
                if key not in dataset_sensors:
                    continue
                enabled = bool(control['enabled'].isChecked())
                if bool(dataset_sensors[key].get('enabled', False)) != enabled:
                    dataset_sensors[key]['enabled'] = enabled
                    dataset_changed = True
            if not dataset_changed:
                self._tactile_dataset_runtime_config = None
            else:
                handle = tempfile.NamedTemporaryFile(
                    mode='w', suffix='.yaml', prefix='openflex_tactile_dataset_gui_', delete=False,
                    encoding='utf-8'
                )
                with handle:
                    yaml.safe_dump(dataset_config, handle, allow_unicode=True, sort_keys=False)
                self._tactile_dataset_runtime_config = handle.name
        except (OSError, yaml.YAMLError) as exc:
            self._tactile_runtime_config = None
            self._tactile_dataset_runtime_config = None
            self._sensor_log_err(f'无法生成柔电触觉运行配置：{exc}')

    @staticmethod
    def _tactile_serial_blocker(required_sensor_ids=None) -> str | None:
        """Explain the common CH340/BRLTTY failure before starting ROS."""
        port_by_sensor = {
            'l_l_inner': 1, 'l_r_inner': 2,
            'r_l_inner': 3, 'r_r_inner': 4,
        }
        selected_ports = [
            port_by_sensor[sensor_id]
            for sensor_id in (required_sensor_ids or port_by_sensor)
            if sensor_id in port_by_sensor
        ]
        configured_ports = [
            f'/dev/serial/by-path/pci-0000:c6:00.3-usb-0:4.{port}:1.0-port0'
            for port in selected_ports
        ]
        missing = [path for path in configured_ports if not os.path.exists(path)]
        inaccessible = [
            path for path in configured_ports
            if os.path.exists(path) and not os.access(path, os.R_OK | os.W_OK)
        ]
        if inaccessible:
            return f'触觉串口存在，但当前用户没有读写权限：{", ".join(inaccessible)}'
        if not missing:
            return None
        usbfs_ports = []
        for port in selected_ports:
            usb_interface = f'/sys/bus/usb/devices/1-4.{port}/1-4.{port}:1.0/driver'
            driver = os.path.basename(os.path.realpath(usb_interface)) if os.path.exists(usb_interface) else ''
            if driver == 'usbfs':
                usbfs_ports.append(f'1-4.{port}')
        if usbfs_ports:
            return (
                f'触觉串口被 BRLTTY/usbfs 占用（USB {", ".join(usbfs_ports)}），'
                '请先停止 brltty.service 并重新插拔传感器'
            )
        return f'未找到所需柔电触觉串口，缺失：{", ".join(missing)}'

    def _on_start_tactile(self):
        if self._deployment_blocks_action('启动柔电触觉'):
            return
        if self._process_running(self._proc_tactile):
            self._sensor_log('柔电触觉驱动已在运行中')
            return
        if not os.path.isfile(_TACTILE_DRIVER_CONFIG):
            message = f'柔电触觉驱动配置不存在：{_TACTILE_DRIVER_CONFIG}'
            self._log_err(message)
            self._sensor_log_err(message)
            self.dot_tactile.set_state('error')
            return
        required_tactile = {
            key for key, control in self.tactile_controls.items()
            if control['enabled'].isChecked()
        }
        blocker = self._tactile_serial_blocker(required_tactile)
        if blocker:
            message = f'柔电触觉未启动：{blocker}'
            self._log_err(message)
            self._sensor_log_err(message)
            self.dot_tactile.set_state('error')
            return

        self._prepare_tactile_runtime_config()
        rate = self._tactile_publish_rate_hz()
        self._log(f'启动柔电触觉驱动（{rate:g} Hz）...')
        self._sensor_log(f'启动柔电触觉驱动（{rate:g} Hz）...')
        self._proc_tactile = self._launch_process(
            self._sensor_tactile_command(),
            self.dot_tactile,
            self.btn_tactile_start,
            self.btn_tactile_stop,
            '柔电触觉',
        )
        if self._process_running(self._proc_tactile):
            self._clear_tactile_previews('等待触觉数据')
            self._sync_tactile_preview()
            QTimer.singleShot(2000, self._refresh_sensor_runtime_statuses)
            for control in self.tactile_controls.values():
                control['enabled'].setEnabled(False)
                control['display'].setEnabled(control['enabled'].isChecked())

    def _on_stop_tactile(self):
        self._clear_tactile_previews()
        self._camera_preview_bridge.stop()
        self._stop_process(
            self._proc_tactile,
            self.dot_tactile,
            self.btn_tactile_start,
            self.btn_tactile_stop,
            '柔电触觉',
        )
        for control in self.tactile_controls.values():
            control['enabled'].setEnabled(True)
            control['display'].setEnabled(control['enabled'].isChecked())
        self._sync_preview_bridge()

    def _sensor_camera_command(self) -> str:
        profile = self._sensor_camera_profile_by_id(
            self.sensor_camera_profile.currentData()
        )
        compressed = 'true' if profile['id'] in {'stable_15fps', 'stable_10fps'} else 'false'
        camera_flags = ' '.join(
            f"enable_{key}_camera:={'true' if controls['enabled'].isChecked() else 'false'}"
            for key, controls in self.camera_controls.items()
        )
        return (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            'ros2 launch openarmx_lerobot camera_publisher.launch.py '
            f"camera_config:={shlex.quote(profile['camera_config'])} "
            'enable_depth:=false '
            f'enable_compressed:={compressed} {camera_flags}'
        )

    def _sensor_localization_command(self) -> str:
        mode = self.sensor_localization_mode.currentData()
        config_dir = os.path.join(
            _SRC_DIR, 'openflex_chassis', 'mapping_localization_layer',
            'fast_livo', 'config',
        )
        core_config = os.path.join(
            config_dir,
            'livo_mapping.yaml' if mode == 'mapping' else 'livo_navigation.yaml',
        )
        bridge_config = os.path.join(
            config_dir,
            'bridge_mapping.yaml' if mode == 'mapping' else 'bridge_navigation.yaml',
        )
        return (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            'ros2 launch fast_livo swerve_lio.launch.py '
            f'core_params_file:={shlex.quote(core_config)} '
            f'bridge_params_file:={shlex.quote(bridge_config)}'
        )

    def _camera_process_running(self) -> bool:
        return any(
            proc is not None and proc.state() != QProcess.NotRunning
            for proc in (self._proc_camera_ros, self._proc_camera)
        )

    def _on_camera_enable_changed(self, key: str, enabled: bool):
        controls = self.camera_controls[key]
        controls['video'].setEnabled(enabled and not self._process_running(self._proc_video))
        controls['preview'].setEnabled(enabled)
        if not enabled:
            controls['video'].setChecked(False)
            controls['preview'].setChecked(False)
        self._update_camera_placeholder(key)
        if self._camera_process_running():
            self._sensor_log('相机配置已更改，请停止并重新启动相机后生效。')

    def _update_camera_placeholder(self, key: str):
        controls = self.camera_controls[key]
        label = self.camera_preview_labels[key]
        if not controls['enabled'].isChecked():
            label.clear()
            label.setText('相机未启用')
            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
        elif not controls['preview'].isChecked():
            label.clear()
            label.setText('未选择预览')
            label.setStyleSheet('background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;')

    def _clear_camera_previews(self, message: str = '相机未启动'):
        for key, label in self.camera_preview_labels.items():
            label.setPixmap(QPixmap())
            label.setText(message if self.camera_controls[key]['enabled'].isChecked() else '相机未启用')
            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')

    def _clear_tactile_previews(self, message: str = '触觉未启动'):
        for key, label in self.tactile_preview_labels.items():
            label.setPixmap(QPixmap())
            label.setText(message if self.tactile_controls[key]['enabled'].isChecked() else '未启用')
            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')

    def _sync_camera_preview(self):
        topics = {
            key: controls['topic']
            for key, controls in self.camera_controls.items()
            if self._camera_process_running()
            and controls['enabled'].isChecked() and controls['preview'].isChecked()
        }
        self._sync_preview_bridge(topics)

    def _sync_tactile_preview(self):
        self._sync_preview_bridge()

    def _sync_preview_bridge(self, camera_topics: dict[str, str] | None = None):
        if self.runtime_mode == 'simulation':
            sim_preview_checks = getattr(self, 'sim_sensor_preview_checks', {})
            sim_preview_labels = getattr(self, 'sim_sensor_preview_labels', {})
            sim_topics = getattr(self, 'sim_sensor_topics', {})
            remote_preview_unavailable = (
                self.simulation_target_combo.currentData() != 'local'
            )
            camera_topics = {
                sensor_id: sim_topics[sensor_id]
                for sensor_id, preview in sim_preview_checks.items()
                if not remote_preview_unavailable
                if preview.isChecked()
                and self._simulation_sensor_states.get(sensor_id) == 'active'
                and self.page_stack.currentIndex() == PAGE_SENSORS
            }
            tactile_topics = {}
            for sensor_id, label in sim_preview_labels.items():
                state = self._simulation_sensor_states.get(sensor_id, 'inactive')
                preview = sim_preview_checks[sensor_id]
                label.setPixmap(QPixmap())
                label.setText(
                    '远程 DDS 已隔离\n本机暂不可预览'
                    if remote_preview_unavailable and state == 'active'
                    else '等待 ROS 2 图像…' if preview.isChecked() and state == 'active'
                    else '未选择显示' if state == 'active'
                    else '传感器未创建'
                )
        else:
            if camera_topics is None:
                camera_topics = {
                    key: controls['topic']
                    for key, controls in self.camera_controls.items()
                    if self._camera_process_running()
                    and controls['enabled'].isChecked() and controls['preview'].isChecked()
                }
            tactile_topics = {
                key: control['topic']
                for key, control in self.tactile_controls.items()
                if self._process_running(self._proc_tactile)
                and control['enabled'].isChecked() and control['display'].isChecked()
            }
        for key in self.camera_preview_labels:
            self._update_camera_placeholder(key)
        for key, label in self.tactile_preview_labels.items():
            control = self.tactile_controls[key]
            if not control['enabled'].isChecked():
                label.setText('未启用')
                label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
            elif not control['display'].isChecked():
                label.setText('未选择显示')
                label.setStyleSheet('background: #e7ebf0; color: #7a8797; border: 1px solid #d0d8e2;')
        if self._camera_process_running() or camera_topics or tactile_topics:
            self._camera_preview_bridge.start(camera_topics, tactile_topics)
        else:
            self._camera_preview_bridge.stop()

    def _on_camera_preview_frame(self, key: str, image: QImage):
        if self.runtime_mode == 'simulation':
            label = self.sim_sensor_preview_labels.get(key)
            preview = self.sim_sensor_preview_checks.get(key)
            if label is None or preview is None or not preview.isChecked():
                return
            label.setText('')
            label.setPixmap(QPixmap.fromImage(image).scaled(
                label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
            ))
            return
        label = self.camera_preview_labels.get(key)
        if label is None or not self.camera_controls[key]['preview'].isChecked():
            return
        label.setText('')
        label.setPixmap(QPixmap.fromImage(image).scaled(
            label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        ))

    def _on_tactile_preview_frame(self, key: str, image: QImage):
        label = self.tactile_preview_labels.get(key)
        if label is None or not self.tactile_controls[key]['display'].isChecked():
            return
        label.setText('')
        label.setPixmap(QPixmap.fromImage(image).scaled(
            label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        ))


    def _set_camera_buttons_enabled(self, enabled: bool):
        self.btn_camera_ros.setEnabled(enabled)
        self.btn_camera.setEnabled(enabled)
        self.btn_camera_stop.setEnabled(not enabled)

    def _set_camera_options_running(self, running: bool):
        for controls in self.camera_controls.values():
            controls['enabled'].setEnabled(not running)
            controls['video'].setEnabled(
                controls['enabled'].isChecked()
                and not self._process_running(self._proc_video)
            )
            controls['preview'].setEnabled(controls['enabled'].isChecked())
        self.btn_video_start.setEnabled(running)

    @staticmethod
    def _terminate_camera_process(proc: QProcess, process_group: bool):
        if proc.state() == QProcess.NotRunning:
            return
        if process_group and proc.processId() > 0:
            try:
                os.killpg(os.getpgid(proc.processId()), signal.SIGTERM)
                return
            except ProcessLookupError:
                return
            except OSError:
                pass
        proc.terminate()

    @staticmethod
    def _force_stop_camera_process(proc: QProcess, process_group: bool):
        if proc.state() == QProcess.NotRunning:
            return
        if process_group and proc.processId() > 0:
            try:
                os.killpg(os.getpgid(proc.processId()), signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except OSError:
                pass
        proc.kill()

    def _on_stop_camera_viewer(self):
        if self._process_running(self._proc_data_collection):
            message = '数据采集仍在运行，不能停止相机；请先停止采集。'
            self._log_err(message)
            self._sensor_log_err(message)
            return

        # Remove stale frames immediately; ros2 launch may take a few
        # seconds to finish all child processes after SIGINT.
        self._camera_preview_bridge.stop()
        self._clear_camera_previews()

        if self._process_running(self._proc_video):
            self._camera_stop_pending = True
            self._log('相机停止请求：先停止依赖相机话题的 VR 图传...')
            self._sensor_log('相机停止请求：先停止 VR 图传...')
            self._on_stop_video()
            return

        processes = (
            (self._proc_camera_ros, True),
            (self._proc_camera, False),
        )
        active = [
            (proc, process_group)
            for proc, process_group in processes
            if proc is not None and proc.state() != QProcess.NotRunning
        ]
        if not active:
            self._set_camera_buttons_enabled(True)
            self._clear_camera_previews()
            self._sync_preview_bridge()
            return

        self._log('正在停止 RealSense 相机任务...')
        self._sensor_log('正在停止 RealSense 相机任务...')
        self.btn_camera_stop.setEnabled(False)
        for proc, process_group in active:
            self._terminate_camera_process(proc, process_group)
            QTimer.singleShot(
                FORCE_STOP_TIMEOUT_MS,
                lambda proc=proc, process_group=process_group:
                    self._force_stop_camera_process(proc, process_group),
            )

    def _on_start_camera_ros(self):
        if self._deployment_blocks_action('启动 RealSense 相机驱动'):
            return
        if self._camera_process_running():
            self._log('已有 RealSense 相机任务在运行；请先停止')
            return
        profile = self._sensor_camera_profile_by_id(
            self.sensor_camera_profile.currentData()
        )
        if not os.path.exists(profile['camera_config']):
            self._log_err(f"相机配置不存在: {profile['camera_config']}")
            return

        self._log('=' * 50)
        hardware_fps = profile.get('hardware_fps', profile['fps'])
        rate_text = (
            f"采集目标 {profile['fps']} Hz（相机输出 {hardware_fps} FPS）"
            if hardware_fps != profile['fps'] else f"{profile['fps']} Hz"
        )
        self._log(f'启动四路 RealSense 相机驱动（{rate_text}）...')
        self._sensor_log(f'启动四路 RealSense 相机驱动（{rate_text}）...')
        self._set_camera_buttons_enabled(False)
        cmd = self._sensor_camera_command()
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_sensor_proc_output(proc))
        proc.finished.connect(
            lambda code, status: self._on_camera_ros_finished(proc, code, status)
        )
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('setsid', ['--wait', 'bash', '-c', cmd])
        if not proc.waitForStarted(5000):
            self._log_err('RealSense 相机驱动启动失败')
            self._sensor_log_err('RealSense 相机驱动启动失败')
            self._set_camera_buttons_enabled(True)
        else:
            self._proc_camera_ros = proc
            self._set_camera_options_running(True)
            self._clear_camera_previews('等待相机画面')
            self._sync_camera_preview()
            self._log_ok(f'RealSense 相机驱动已启动 (PID: {proc.processId()})')
            self._sensor_log(f'RealSense 相机驱动已启动 (PID: {proc.processId()})')
            QTimer.singleShot(3000, self._refresh_sensor_runtime_statuses)

    def _on_camera_ros_finished(self, proc: QProcess, code, status):
        if self._proc_camera_ros is proc:
            self._proc_camera_ros = None
        if code == 0:
            self._log('RealSense 相机驱动已退出')
            self._sensor_log('RealSense 相机驱动已退出')
        else:
            self._log_err(f'RealSense 相机驱动退出 (code={code})')
            self._sensor_log_err(f'RealSense 相机驱动退出 (code={code})')
        self._set_camera_buttons_enabled(True)
        self._set_camera_options_running(False)
        self._camera_preview_bridge.stop()
        self._clear_camera_previews()
        self._sync_preview_bridge()
        QTimer.singleShot(500, self._refresh_sensor_runtime_statuses)

    def _on_start_camera_viewer(self):
        if self._deployment_blocks_action('启动 RealSense Viewer'):
            return
        if self._camera_process_running():
            self._log('已有 RealSense 查看器在运行；请先关闭其窗口')
            return
        if not os.path.isfile(_REALSENSE_VIEWER):
            self._log_err(f'RealSense Viewer 不存在: {_REALSENSE_VIEWER}')
            return

        self._log('=' * 50)
        self._log('启动 RealSense 相机查看器（ROS Humble 版本）...')
        self._sensor_log('启动 RealSense 相机查看器（ROS Humble 版本）...')
        self._set_camera_buttons_enabled(False)

        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_sensor_proc_output(proc))
        proc.finished.connect(lambda code, status: self._on_camera_finished(code, status))

        # The console inherits ROS library paths. Keep this standalone Viewer
        # on its matching system SDK instead of loading the ROS SDK copy.
        viewer_env = self._ros_process_environment()
        viewer_env.remove('LD_LIBRARY_PATH')
        proc.setProcessEnvironment(viewer_env)
        proc.start(_REALSENSE_VIEWER)
        if not proc.waitForStarted(5000):
            self._log_err('RealSense Viewer 启动失败')
            self._sensor_log_err('RealSense Viewer 启动失败')
            self._set_camera_buttons_enabled(True)
        else:
            self._log_ok('RealSense Viewer 已启动')
            self._sensor_log('RealSense Viewer 已启动')
            self._proc_camera = proc

    def _on_camera_finished(self, code, status):
        if code == 0:
            self._log('RealSense Viewer 已退出')
            self._sensor_log('RealSense Viewer 已退出')
        else:
            self._log_err(f'RealSense Viewer 退出 (code={code})')
            self._sensor_log_err(f'RealSense Viewer 退出 (code={code})')
        self._set_camera_buttons_enabled(True)
        self._proc_camera = None

    def _on_start_lidar_viewer(self):
        if self._deployment_blocks_action('启动 Livox 雷达驱动'):
            return
        if self._proc_lidar and self._proc_lidar.state() != QProcess.NotRunning:
            self._log('Livox 雷达驱动已在运行中')
            return

        self._log('=' * 50)
        self._log('启动 Livox Mid-360S 雷达驱动...')
        self._sensor_log('启动 Livox Mid-360S 雷达驱动...')
        self.btn_lidar.setEnabled(False)
        self.btn_lidar_stop.setEnabled(True)

        cmd = (
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(_SETUP_BASH)} && '
            'ros2 launch livox_ros_driver2 msg_MID360_launch.py'
        )

        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_sensor_proc_output(proc))
        proc.finished.connect(lambda code, status: self._on_lidar_finished(code, status))

        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('setsid', ['--wait', 'bash', '-c', cmd])
        if not proc.waitForStarted(5000):
            self._log_err('Livox 雷达驱动启动失败')
            self._sensor_log_err('Livox 雷达驱动启动失败')
            self.btn_lidar.setEnabled(True)
            self.btn_lidar_stop.setEnabled(False)
        else:
            self._log_ok(f'Livox 雷达驱动已启动 (PID: {proc.processId()})')
            self._sensor_log(f'Livox 雷达驱动已启动 (PID: {proc.processId()})')
            self._proc_lidar = proc
            QTimer.singleShot(3000, self._refresh_sensor_runtime_statuses)

    def _on_stop_lidar_viewer(self):
        if self._proc_lidar is None or self._proc_lidar.state() == QProcess.NotRunning:
            self._log('Livox 雷达驱动未在运行')
            return

        self._log('正在停止 Livox 雷达驱动...')
        # 向整个进程组发 SIGINT（让 ros2 launch 优雅退出）
        pid = self._proc_lidar.processId()
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError):
                self._proc_lidar.terminate()
        else:
            self._proc_lidar.terminate()

        # 如果 8 秒内没退出就强制结束整个进程组
        QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, lambda: self._force_kill_lidar())

    def _force_kill_lidar(self):
        if self._proc_lidar and self._proc_lidar.state() != QProcess.NotRunning:
            self._log('Livox 雷达驱动未响应 SIGINT，强制终止')
            pid = self._proc_lidar.processId()
            if pid:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            self._proc_lidar.kill()

    def _on_lidar_finished(self, code, status):
        if code == 0:
            self._log('Livox 雷达驱动已退出')
            self._sensor_log('Livox 雷达驱动已退出')
        else:
            self._log_err(f'Livox 雷达驱动退出 (code={code})')
            self._sensor_log_err(f'Livox 雷达驱动退出 (code={code})')
        self.btn_lidar.setEnabled(True)
        self.btn_lidar_stop.setEnabled(False)
        self._proc_lidar = None
        QTimer.singleShot(500, self._refresh_sensor_runtime_statuses)

    def _on_start_fast_lio(self):
        if self._deployment_blocks_action('启动 FAST-LIO2'):
            return
        if self._process_running(self._proc_fast_lio):
            self._log('FAST-LIO2 已在运行中')
            return
        topics = set(self._topic_snapshot)
        if not {'/livox/lidar', '/livox/imu'}.issubset(topics):
            message = 'FAST-LIO2 未启动：请先启动雷达，并确认点云与 IMU 都已就绪'
            self._log_err(message)
            self._sensor_log_err(message)
            self._refresh_sensor_runtime_statuses()
            return

        mode_label = self.sensor_localization_mode.currentText()
        self._log('=' * 50)
        self._log(f'启动 {mode_label}...')
        self._sensor_log(f'启动 {mode_label}...')
        self.btn_fast_lio_start.setEnabled(False)
        self.btn_fast_lio_stop.setEnabled(True)

        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_sensor_proc_output(proc))
        proc.finished.connect(lambda code, status: self._on_fast_lio_finished(code, status))
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('setsid', ['--wait', 'bash', '-c', self._sensor_localization_command()])
        if not proc.waitForStarted(5000):
            self._log_err('FAST-LIO2 启动失败')
            self._sensor_log_err('FAST-LIO2 启动失败')
            self.btn_fast_lio_start.setEnabled(True)
            self.btn_fast_lio_stop.setEnabled(False)
            return
        self._proc_fast_lio = proc
        self._log_ok(f'FAST-LIO2 已启动 (PID: {proc.processId()})')
        self._sensor_log(f'FAST-LIO2 已启动 (PID: {proc.processId()})')
        QTimer.singleShot(3000, self._refresh_sensor_runtime_statuses)

    def _on_stop_fast_lio(self):
        if not self._process_running(self._proc_fast_lio):
            self._log('FAST-LIO2 未在运行')
            return
        self._log('正在停止 FAST-LIO2...')
        self._sensor_log('正在停止 FAST-LIO2...')
        self.btn_fast_lio_stop.setEnabled(False)
        pid = self._proc_fast_lio.processId()
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError, OSError):
                self._proc_fast_lio.terminate()
        else:
            self._proc_fast_lio.terminate()
        QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, self._force_kill_fast_lio)

    def _force_kill_fast_lio(self):
        if self._process_running(self._proc_fast_lio):
            self._log('FAST-LIO2 未响应 SIGINT，强制终止')
            pid = self._proc_fast_lio.processId()
            if pid:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            self._proc_fast_lio.kill()

    def _on_fast_lio_finished(self, code, status):
        if code == 0:
            self._log('FAST-LIO2 已退出')
            self._sensor_log('FAST-LIO2 已退出')
        else:
            self._log_err(f'FAST-LIO2 退出 (code={code})')
            self._sensor_log_err(f'FAST-LIO2 退出 (code={code})')
        self.btn_fast_lio_start.setEnabled(True)
        self.btn_fast_lio_stop.setEnabled(False)
        self._proc_fast_lio = None
        QTimer.singleShot(500, self._refresh_sensor_runtime_statuses)

    # ── QProcess 辅助 ────────────────────────────────────────────
    def _launch_process(self, cmd: str, dot: StatusDot, btn_start: QPushButton,
                        btn_stop: QPushButton, label: str) -> QProcess:
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)

        output_handler = (
            self._on_video_proc_output if label in {'图传', '柔电触觉'}
            else self._on_proc_output
        )
        proc.readyReadStandardOutput.connect(lambda: output_handler(proc))
        proc.finished.connect(
            lambda code, status: self._on_proc_finished(code, status, dot, btn_start, btn_stop, label)
        )

        dot.set_state('running')
        btn_start.setEnabled(False)
        btn_stop.setEnabled(True)

        proc.setProcessEnvironment(self._ros_process_environment())
        proc.start('setsid', ['--wait', 'bash', '-c', cmd])
        if not proc.waitForStarted(5000):
            self._log_err(f'{label} 启动失败')
            dot.set_state('error')
            btn_start.setEnabled(True)
            btn_stop.setEnabled(False)
        else:
            self._log_ok(f'{label} 已启动 (PID: {proc.processId()})')
        return proc

    def _on_proc_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        try:
            text = data.decode('utf-8', errors='replace').rstrip()
        except Exception:
            text = str(data)
        if text:
            self._append_log(text)

    def _on_video_proc_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        try:
            text = data.decode('utf-8', errors='replace').rstrip()
        except Exception:
            text = str(data)
        if text:
            self._append_log(text)
            self._append_sensor_log(text)

    def _on_sensor_proc_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        try:
            text = data.decode('utf-8', errors='replace').rstrip()
        except Exception:
            text = str(data)
        if text:
            self._append_sensor_log(text)

    def _append_sensor_log(self, text: str):
        self.sensor_log_view.append(text)
        self.sensor_log_view.moveCursor(QTextCursor.End)

    def _sensor_log(self, msg: str):
        self._append_sensor_log(msg)

    def _sensor_log_err(self, msg: str):
        self._append_sensor_log(f'<span style="color:#e74c3c">{msg}</span>')

    def _on_proc_finished(self, code, status, dot, btn_start, btn_stop, label):
        stopped_by_user = label == '图传' and self._video_stop_requested
        if label == '整机控制':
            self._auto_start_vr_pending = False
            self._stop_battery_monitor()
            if self._combined_bringup_owned:
                self._combined_bringup_owned = False
                if self._combined_vr_owned:
                    self._combined_stop_pending = True
                    self._log_err('整机控制已退出，正在停止组合启动的 VR 遥操作')
                    self._stop_process(
                        self._proc_vr, self.dot_vr, self.btn_vr_start,
                        self.btn_vr_stop, '组合启动的 VR 遥操作'
                    )
                elif self._combined_start_active:
                    self._finish_combined_workflow()
        elif label == 'VR 遥操作' and self._combined_vr_owned:
            self._combined_vr_owned = False
            if self._combined_stop_pending:
                self._stop_owned_combined_bringup()
        elif label == '图传':
            self._video_stop_requested = False
            self._set_video_source_buttons_enabled(True)
            self._proc_video = None
            if code == 0 or stopped_by_user:
                self._sensor_log('VR 图传已退出')
            else:
                self._sensor_log_err(f'VR 图传退出 (code={code})')
            QTimer.singleShot(0, self._refresh_sensor_runtime_statuses)
            if self._camera_stop_pending:
                self._camera_stop_pending = False
                QTimer.singleShot(0, self._on_stop_camera_viewer)
        elif label == '柔电触觉':
            self._proc_tactile = None
            self._camera_preview_bridge.stop()
            self._clear_tactile_previews()
            for control in self.tactile_controls.values():
                control['enabled'].setEnabled(True)
                control['display'].setEnabled(control['enabled'].isChecked())
            self._sync_preview_bridge()
            QTimer.singleShot(0, self._refresh_sensor_runtime_statuses)
        if code == 0 or stopped_by_user:
            self._log(f'{label} 已正常退出')
            dot.set_state('idle')
        else:
            self._log_err(f'{label} 退出 (code={code})')
            dot.set_state('error')
        btn_start.setEnabled(True)
        btn_stop.setEnabled(False)
        self._update_motor_page_lock()

    def _stop_process(self, proc: QProcess | None, dot: StatusDot,
                      btn_start: QPushButton, btn_stop: QPushButton, label: str):
        if proc is None or proc.state() == QProcess.NotRunning:
            self._log(f'{label} 未在运行')
            return
        self._log(f'正在停止 {label}...')
        # 向整个进程组发 SIGINT（让 ros2 launch 优雅退出）
        pid = proc.processId()
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError):
                proc.terminate()
        else:
            proc.terminate()

        # 如果 8 秒内没退出就强制结束整个进程组
        QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, lambda: self._force_kill(proc, label))

    def _force_kill(self, proc: QProcess, label: str):
        if proc.state() != QProcess.NotRunning:
            self._log(f'{label} 未响应 SIGINT，强制终止')
            pid = proc.processId()
            if pid:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            proc.kill()

    # ── 窗口关闭 ─────────────────────────────────────────────────
    def closeEvent(self, event):
        self._camera_preview_bridge.stop()
        self._sensor_rate_bridge.stop()
        self._topic_snapshot_bridge.stop()
        self._clear_data_runtime_configs()
        self._training_stop_timer.stop()
        if self._training_process and self._training_process.state() != QProcess.NotRunning:
            if self._training_active_action == '训练':
                self._stop_training()
            else:
                pid = self._training_process.processId()
                if pid:
                    try:
                        os.killpg(int(pid), signal.SIGINT)
                    except (OSError, ValueError):
                        self._training_process.terminate()
                else:
                    self._training_process.terminate()
        if self._training_connection_process and self._training_connection_process.state() != QProcess.NotRunning:
            pid = self._training_connection_process.processId()
            if pid:
                try:
                    os.killpg(int(pid), signal.SIGTERM)
                except (OSError, ValueError):
                    self._training_connection_process.terminate()
            else:
                self._training_connection_process.terminate()
        if self.deployment_runner and self.deployment_runner.is_running:
            self.deployment_runner.cancel()
            if hasattr(self.deployment_runner, 'wait_for_finished'):
                self.deployment_runner.wait_for_finished()
        simulation_runners = self._simulation_task_runners()
        for runner in simulation_runners:
            if runner.is_running:
                runner.stop()
        for runner in simulation_runners:
            process = runner.process
            wait_for_finished = getattr(process, 'waitForFinished', None)
            if callable(wait_for_finished) and runner.is_running:
                if not wait_for_finished(2500):
                    runner.force_stop()
                    wait_for_finished(1000)
        if self.isaacsim_runner.is_running:
            self.isaacsim_runner.cancel()
            if hasattr(self.isaacsim_runner, 'wait_for_finished'):
                self.isaacsim_runner.wait_for_finished(10000)
        # 关窗前先同步失能底盘（controller_manager 还活着）
        if self._proc_bringup and self._proc_bringup.state() != QProcess.NotRunning:
            cmd = (
                f'source {_SETUP_BASH} && '
                'ros2 control set_controller_state swerve_drive_controller inactive && '
                'ros2 control set_hardware_component_state swerve_drive_system inactive'
            )
            try:
                subprocess.run(['bash', '-c', cmd], timeout=8,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        processes = [
            self._training_process,
            self._training_connection_process,
            self._proc_data_management,
            self._proc_data_collection,
            self._proc_battery,
            self._proc_bringup,
            self._proc_vr,
            self._proc_video,
            self._proc_lidar,
            self._proc_fast_lio,
            self._proc_tactile,
        ]
        for proc in processes:
            if proc and proc.state() != QProcess.NotRunning:
                pid = proc.processId()
                if pid:
                    try:
                        os.killpg(os.getpgid(pid), signal.SIGINT)
                    except Exception:
                        proc.kill()
                else:
                    proc.kill()
                if not proc.waitForFinished(FORCE_STOP_TIMEOUT_MS):
                    self._force_kill(proc, '窗口关闭')

        for proc, process_group in (
            (self._proc_camera_ros, True),
            (self._proc_camera, False),
        ):
            if proc and proc.state() != QProcess.NotRunning:
                self._terminate_camera_process(proc, process_group)
                if not proc.waitForFinished(FORCE_STOP_TIMEOUT_MS):
                    self._force_stop_camera_process(proc, process_group)
        if self.motor_manager_adapter is not None:
            self.motor_manager_adapter.shutdown()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
