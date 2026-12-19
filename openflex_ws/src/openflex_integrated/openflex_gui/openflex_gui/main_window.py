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
import html
import math
import yaml
import tempfile
import shutil
import urllib.error
import urllib.request
import uuid
from dataclasses import replace
from copy import deepcopy
from pathlib import Path, PurePosixPath
from collections import deque

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QTextEdit, QLabel, QGroupBox, QSizePolicy, QFrame, QCheckBox,
    QToolButton, QStyle, QStackedWidget, QScrollArea, QSplitter, QButtonGroup,
    QGridLayout, QInputDialog, QLineEdit, QSpinBox, QComboBox, QFileDialog, QMessageBox,
    QDialog, QDialogButtonBox, QFormLayout, QListWidget, QListWidgetItem, QAbstractItemView,
    QProgressBar, QAbstractSpinBox, QDoubleSpinBox, QPlainTextEdit
)
from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QSettings, Signal, QObject, QTimer, QSignalBlocker, QRectF, QEvent
from PySide6.QtGui import QFont, QColor, QPalette, QTextCursor, QIcon, QImage, QPixmap, QPainter, QPen, QKeyEvent

from .motor_manager_adapter import MotorManagerAdapter
from .deployment_runner import DeploymentCommandBuilder, DeploymentRunner, DEPLOYMENT_TASKS
from .deployment_config_dialog import DeploymentConfigDialog
from .training_workflow import TrainingCommandBuilder, TrainingConfig
from .isaacsim_workflow import (
    IsaacSimCommandBuilder, IsaacSimConfig, IsaacSimRunner, SIMULATION_TARGETS,
)
from .config_dialogs import TrainingServerDialog, SimulationMachineConfigDialog
from .simulation_machine_profiles import (
    SimulationMachineProfileStore,
    load_simulation_profiles,
    ros_environment_source_command,
)
from .simulation_tasks import SimulationTaskCommandBuilder, SimulationTaskConfig, SimulationTaskRunner
from .isaaclab_worker_workflow import IsaacLabWorkerCommandBuilder
from .scene_task_configs import sample_scene_assets, scene_reset_assets
from .scene_task_runtime import SceneTaskCommandBuilder
from .arena_runtime import ArenaRuntimeController
from .arena_control_panel import ArenaControlPanel
from .arena_teleop import ArenaTeleopCommandBuilder
from .arena_dataset_export import ArenaDatasetExportCommandBuilder
from .runtime_mode_selector import RuntimeModeSelector
from .runtime_modes import RUNTIME_MODES, SIM_MODE, is_simulated_mode
from .session_workflow import UnifiedSessionConfig
from .theme_manager import ThemeManager
from .theme_styles import apply_theme_to_window
from .collection_requirements import schema_dependencies, collection_requirements, tactile_topics
from .ui_kit import StatusDot, button as ui_button, build_log_panel as ui_build_log_panel, build_control_step as ui_build_control_step
from .tactile_orientation_bridge import TactileOrientationBridge
from .vr_reference_bridge import VRReferenceBridge
from .sensor_bridges import (
    CameraPreviewBridge, SensorRateBridge, TopicSnapshotBridge,
    BatteryStatusBridge, _battery_power_label, _battery_power_short_label,
)
from .constants import (
    WORKSPACE_DIR, SRC_DIR, ICON_FILE, CAN_HELPER, DISABLE_CAN_HELPER,
    BATTERY_SERIAL_HELPER, CAMERA_CONFIG, CAMERA_CONFIG_15FPS, TACTILE_CONFIG,
    TACTILE_DRIVER_CONFIG, ROS_DOMAIN_ID_MIN, ROS_DOMAIN_ID_MAX, ROBOT_CAN_CONFIG,
    PAGE_CONTROL, PAGE_SENSORS, PAGE_DATA_COLLECTION, PAGE_DATA_MANAGEMENT,
    PAGE_TRAINING, PAGE_INFERENCE, PAGE_MOTOR, PAGE_DEPLOYMENT,
    PAGE_SIMULATION_CONFIG, PAGE_SCENE_TASK, PAGE_TASK_CENTER,
    SIMULATION_NAV_ITEMS, SIMULATION_WORKFLOW_PAGES, SIMULATION_ONLY_PAGES,
    HARDWARE_BOUND_PAGES, DATA_COLLECTION_PROFILES, SENSOR_CAMERA_PROFILES,
    SIMULATION_BACKENDS, ARENA_BACKEND,
    ARENA_CAPTURE_API_HOST, ARENA_CAPTURE_API_PORT,
    SIMULATION_RUNTIME_SETTING_FIELDS, SIMULATION_MACHINE_ENV_FIELDS,
    TRAINING_SERVERS_SETTING_KEY, TRAINING_LOCAL_ENV_SETTING_KEY,
    SIMULATION_PROFILE_MIGRATION_KEY,
)
from .utils import (
    parse_ros_domain_id as _parse_ros_domain_id,
    initialize_rclpy_context as _initialize_rclpy_context,
    simulation_lan_ipv4_addresses as _simulation_lan_ipv4_addresses,
)
from .helpers import (
    parse_cuda_devices, parse_proc_cuda_devices,
    bounded_int, available_cuda_devices, gpu_query_command,
    scroll_page, placeholder_page, management_episode_json,
    sensor_camera_profile_by_id, dataset_directory_name,
    process_running, process_is_running, camera_topics_ready,
    iface_exists, iface_up, run_ui_callback, tactile_serial_blocker,
    terminate_camera_process, force_stop_camera_process,
)
from .motor_mixin import MotorMixin
from .sensor_mixin import SensorMixin
from .scene_arena_mixin import SceneArenaMixin
from .simulation_mixin import SimulationMixin
from .training_mixin import TrainingMixin
from .data_collection_mixin import DataCollectionMixin

# Backward compatibility aliases
_WORKSPACE_DIR = WORKSPACE_DIR
_SRC_DIR = SRC_DIR
_ICON_FILE = ICON_FILE
_CAN_HELPER = CAN_HELPER
_DISABLE_CAN_HELPER = DISABLE_CAN_HELPER
_BATTERY_SERIAL_HELPER = BATTERY_SERIAL_HELPER
_CAMERA_CONFIG = CAMERA_CONFIG
_CAMERA_CONFIG_15FPS = CAMERA_CONFIG_15FPS
_TACTILE_CONFIG = TACTILE_CONFIG
_TACTILE_DRIVER_CONFIG = TACTILE_DRIVER_CONFIG

# 采集模式（观测/状态维度）→ schema 模板映射。
# 动作恒为 22 维（19 关节 + 3 底盘速度）；差异只在观测是否含 6 维 LIO。
COLLECTION_SCHEMA_DIR = os.path.join(
    _SRC_DIR, 'openflex_vla', 'config', 'schemas'
)
COLLECTION_MODES = (
    ('no_chassis_lio', '无底盘 LIO（19 维状态 / 22 动作）'),
    ('chassis_lio', '含底盘 LIO（25 维状态 / 22 动作）'),
)
_COLLECTION_MODE_SCHEMAS = {
    'no_chassis_lio': os.path.join(
        COLLECTION_SCHEMA_DIR, 'no_chassis_lio_act_vel_base.yaml'
    ),
    'chassis_lio': os.path.join(
        COLLECTION_SCHEMA_DIR, 'chassis_lio_act_vel_base.yaml'
    ),
}
_COLLECTION_MODE_HINT = (
    '采集模式决定观测/状态维度（动作恒为 22 维：19 关节 + 3 底盘速度）。\n'
    '· 无底盘 LIO：观测不含 LIO 位姿/速度（19 维）；动作仍含底盘速度，并非不用底盘。\n'
    '· 含底盘 LIO：观测额外包含 6 维 LIO 位姿/速度（25 维）。'
)

# ─── 项目路径 ──────────────────────────────────────────────────────
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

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
BATTERY_SERIAL_PORT_SETTING_KEY = 'battery/serial_port'
RUNTIME_MODE_SETTING_KEY = 'runtime/mode'
SIMULATION_BACKEND_SETTING_KEY = 'simulation/backend'
# Arena 是唯一的仿真后端
ARENA_BACKEND = 'arena'
SIMULATION_BACKENDS = frozenset({ARENA_BACKEND})
ARENA_CAPTURE_API_HOST = '127.0.0.1'
ARENA_CAPTURE_API_PORT = 24105
TRAINING_SERVERS_SETTING_KEY = 'training/servers'
TRAINING_LOCAL_ENV_SETTING_KEY = 'training/local_environment'
SIMULATION_PROFILE_MIGRATION_KEY = 'simulation/machine_profiles_migrated_v1'
SIMULATION_MACHINE_ENV_FIELDS = (
    'host', 'user', 'port', 'key_path', 'ros_setup',
    'isaac_ros2_utils_setup', 'underlay_setup',
    'repo_root', 'isaac_path', 'vla_workspace', 'lerobot_python',
    'lerobot_pythonpath', 'display',
    'isaac_lab_python', 'episode_root', 'sim_client_address',
    'arena_repo_root', 'arena_python_path', 'arena_client_address',
    'arena_hdf5_root',
)
SIMULATION_RUNTIME_SETTING_FIELDS = (
    'dataset_root', 'dataset_id', 'output_fps', 'headless',
    'render_hz', 'physics_hz', 'control_hz', 'gpu_id',
)


GPU_QUERY_ARGUMENTS = ('--query-gpu=index,name', '--format=csv,noheader')
GPU_QUERY_TIMEOUT_MS = 5000




def process_failure_reason(process: QProcess, exit_code: int) -> str:
    stderr_lines = bytes(process.readAllStandardError()).decode(errors='replace').strip().splitlines()
    return stderr_lines[-1] if stderr_lines else f'退出码 {exit_code}'


# ─── 信号桥（子线程 → GUI 线程）───────────────────────────────────
class _Signals(QObject):
    log = Signal(str)
    log_html = Signal(str)
    ui = Signal(object)


# ─── 主窗口 ──────────────────────────────────────────────────────
class MainWindow(SceneArenaMixin, SensorMixin, MotorMixin, DataCollectionMixin, TrainingMixin, SimulationMixin, QMainWindow):
    def __init__(self, settings: QSettings | None = None, motor_adapter_factory=None,
                 deployment_runner_factory=None, training_process_factory=None,
                 isaacsim_runner_factory=None, simulation_task_runner_factory=None,
                 arena_task_runner_factory=None, simulation_profile_directory=None,
                 isaaclab_worker_runner_factory=None):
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
        self._battery_bus_mode = 'passive'
        self._battery_last_mode_switch_at = time.monotonic()
        self._battery_manual_mode_until = 0.0
        self._battery_last_start_attempt = 0.0
        self.simulation_profile_store = SimulationMachineProfileStore(
            simulation_profile_directory
        )
        self.simulation_targets = self.simulation_profile_store.load()
        self._simulation_profile_migration_warning = ''
        self._migrate_legacy_simulation_profiles()
        self.theme_manager = ThemeManager(self.settings)
        saved_runtime_mode = self.settings.value(RUNTIME_MODE_SETTING_KEY, 'real', type=str)
        if saved_runtime_mode in {'simulation', 'arena'}:
            saved_runtime_mode = SIM_MODE
            self.settings.setValue(RUNTIME_MODE_SETTING_KEY, saved_runtime_mode)
            self.settings.sync()
        self.runtime_mode = saved_runtime_mode if saved_runtime_mode in RUNTIME_MODES else 'real'
        # 统一使用 Arena 作为唯一仿真后端
        self.simulation_backend = ARENA_BACKEND
        self.settings.setValue(SIMULATION_BACKEND_SETTING_KEY, ARENA_BACKEND)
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
        self.simulation_rviz_runner = task_runner_factory()
        self.simulation_video_runner = task_runner_factory()
        self.simulation_localization_runner = task_runner_factory()
        self.simulation_sensor_runner = task_runner_factory()
        # Scene loading is a short-lived sidecar and does not share the sensor
        # batch runner, so users cannot accidentally interleave USD and sensor
        # lifecycle requests on the same process supervisor.
        self.scene_task_runner = SimulationTaskRunner()
        self._pending_scene_task = None
        self._pending_arena_scene_export = None
        self._active_scene_task = None
        arena_runner_factory = arena_task_runner_factory or SimulationTaskRunner
        self.arena_kit_runner = arena_runner_factory()
        self.arena_ros_runner = arena_runner_factory()
        self.arena_kit_runner.report_starting = True
        self.arena_ros_runner.report_starting = True
        self._arena_component_states = {"kit": "idle", "ros": "idle"}
        self.arena_preflight_runner = SimulationTaskRunner()
        self.hdf5_to_lerobot_runner = SimulationTaskRunner()
        isaaclab_runner_factory = isaaclab_worker_runner_factory or SimulationTaskRunner
        self.isaaclab_preflight_runner = isaaclab_runner_factory()
        self.isaaclab_worker_runner = isaaclab_runner_factory()
        self.isaaclab_preflight_runner.report_starting = True
        self.isaaclab_worker_runner.report_starting = True
        self.isaaclab_status_timer = QTimer(self)
        self.isaaclab_status_timer.setInterval(1000)
        self.isaaclab_status_timer.timeout.connect(self._poll_isaaclab_worker_status)
        self._isaaclab_preflight_output = ''
        self._isaaclab_preflight_result = None
        self._pending_isaaclab_worker_config = None
        self._active_isaaclab_worker_config = None
        self._isaaclab_worker_status = {}
        self._isaaclab_session_ready = False
        self._arena_preflight_passed = False
        self._arena_capture_status = {}
        self._arena_running_selection = None
        self._arena_restart_pending = False
        self._arena_restart_enable_vr_udp = False
        self._isaacsim_optional_services_started = False
        self._simulation_sensor_operation = None
        self._simulation_sensor_output = ''
        self._simulation_sensor_batch_action = None
        self._simulation_sensor_batch_queue = []
        self._simulation_sensor_batch_failures = []
        self._simulation_sensor_batch_label = ''
        self._simulation_localization_error = ''
        self._simulation_localization_stop_requested = False
        self._simulation_sensor_states = {}
        self._simulation_sensor_cleanup_required = set()
        self._simulation_sensor_ready = False
        self._simulation_record_preflight_passed = False
        self._simulation_record_start_pending = False
        self._simulation_record_stop_requested = False
        self._simulation_inference_preflight_passed = False
        self._inference_sensor_requirements = None
        self._inference_sensor_ready = False
        self._inference_sensor_prepare_active = False
        self._inference_started_real_sensors = set()
        self._inference_publisher_ready = False
        self._inference_publisher_probe_active = False
        self._inference_publisher_probe_busy = False
        self._inference_publisher_generation = 0
        self._inference_publisher_issue = None
        self._inference_model_catalog = []
        self._inference_selected_experiment = None
        self._inference_selected_model_path = None
        self._inference_paused = False
        self._inference_saved_episodes = 0
        self._inference_current_episode = 0
        self._inference_total_episodes = 0
        self._simulation_stop_pending = False
        self._single_entry_launch_pending = False
        self._simulation_video_stop_requested = False
        self._simulation_vr_output_buffer = ''
        self._simulation_vr_lan_addresses = []
        self._simulation_vr_input_mode = None
        self._simulation_vr_input_ready = False
        self._local_isaacsim_probe_checked_at = 0.0
        self._local_isaacsim_probe_ready = False
        self.simulation_vr_runner.output.connect(self._on_simulation_control_output)
        self.simulation_vr_runner.finished.connect(self._on_simulation_vr_finished)
        self.simulation_record_preflight_runner.output.connect(self._on_simulation_record_preflight_output)
        self.simulation_record_preflight_runner.finished.connect(self._on_simulation_record_preflight_finished)
        self.simulation_record_runner.output.connect(self._on_simulation_record_output)
        self.simulation_record_runner.finished.connect(self._on_simulation_record_finished)
        self.simulation_inference_runner.output.connect(self._on_simulation_inference_output)
        self.simulation_inference_runner.finished.connect(self._on_simulation_inference_finished)
        self.simulation_rviz_runner.output.connect(self._on_simulation_rviz_output)
        self.simulation_rviz_runner.state_changed.connect(self._on_simulation_rviz_state_changed)
        self.simulation_rviz_runner.finished.connect(self._on_simulation_rviz_finished)
        self.simulation_video_runner.output.connect(self._on_simulation_video_output)
        self.simulation_video_runner.finished.connect(self._on_simulation_video_finished)
        self.simulation_localization_runner.output.connect(
            self._on_simulation_localization_output
        )
        self.simulation_localization_runner.finished.connect(
            self._on_simulation_localization_finished
        )
        self.simulation_sensor_runner.output.connect(self._on_simulation_sensor_output)
        self.simulation_sensor_runner.finished.connect(self._on_simulation_sensor_finished)
        self.scene_task_runner.output.connect(self._on_scene_task_output)
        self.scene_task_runner.finished.connect(self._on_scene_task_import_finished)
        self.arena_kit_runner.output.connect(
            lambda text: self._on_arena_task_output('Arena Kit', text)
        )
        self.arena_ros_runner.output.connect(
            lambda text: self._on_arena_task_output('Arena ROS 桥', text)
        )
        self.arena_kit_runner.state_changed.connect(
            lambda state: self._on_arena_task_state_changed('Arena Kit', state)
        )
        self.arena_ros_runner.state_changed.connect(
            lambda state: self._on_arena_task_state_changed('Arena ROS 桥', state)
        )
        self.arena_kit_runner.finished.connect(
            lambda code: self._on_arena_task_finished('Arena Kit', code)
        )
        self.arena_ros_runner.finished.connect(
            lambda code: self._on_arena_task_finished('Arena ROS 桥', code)
        )
        self.arena_preflight_runner.output.connect(
            lambda text: self._on_arena_task_output('Arena 环境检查', text)
        )
        self.arena_preflight_runner.state_changed.connect(
            self._on_arena_preflight_state_changed
        )
        self.arena_preflight_runner.finished.connect(
            self._on_arena_preflight_finished
        )
        self.hdf5_to_lerobot_runner.output.connect(self._on_hdf5_to_lerobot_output)
        self.hdf5_to_lerobot_runner.state_changed.connect(
            self._on_hdf5_to_lerobot_state_changed
        )
        self.hdf5_to_lerobot_runner.finished.connect(self._on_hdf5_to_lerobot_finished)
        self.isaaclab_preflight_runner.output.connect(self._on_isaaclab_preflight_output)
        self.isaaclab_preflight_runner.state_changed.connect(
            self._on_isaaclab_preflight_state_changed
        )
        self.isaaclab_preflight_runner.finished.connect(
            self._on_isaaclab_preflight_finished
        )
        self.isaaclab_worker_runner.output.connect(self._on_isaaclab_worker_output)
        self.isaaclab_worker_runner.state_changed.connect(
            self._on_isaaclab_worker_state_changed
        )
        self.isaaclab_worker_runner.finished.connect(
            self._on_isaaclab_worker_finished
        )
        self._training_stop_timer = QTimer(self)
        self._training_stop_timer.setSingleShot(True)
        self._training_stop_timer.timeout.connect(self._force_stop_training)

        # 子进程管理
        self._proc_bringup: QProcess | None = None
        # 'navigation': swerve listens /rtabmap/cmd_vel_final and EKF owns
        # odom->base_link; 'vr': manual VR/joystick keeps /cmd_vel and odom TF.
        self._bringup_mode: str | None = None
        self._bringup_auto_for_navigation = False
        # A GUI restart loses the QProcess that launched bringup.  Keep the
        # detached process group so the new GUI can adopt it instead of
        # refusing to start a duplicate controller_manager.
        self._external_bringup_pid: int | None = None
        self._external_bringup_pgid: int | None = None
        self._external_bringup_watch = QTimer(self)
        self._external_bringup_watch.setInterval(2000)
        self._external_bringup_watch.timeout.connect(self._check_external_bringup)
        self._proc_battery: QProcess | None = None
        self._battery_stop_requested = False
        self._battery_status_bridge = BatteryStatusBridge(self.ros_domain_id)
        self._battery_status_bridge.reading.connect(self._on_battery_reading)
        self._battery_status_bridge.error.connect(self._log_err)
        self._battery_subscription_running = False
        self._battery_monitor_owned = False
        self._battery_mode_switch_pending = False
        self._battery_level = None
        self._battery_power_status = None
        self._battery_last_reading_at = None
        self._battery_last_charging_at = 0.0
        self._battery_last_active_yield_at = 0.0
        self._low_battery_warned = False
        self._low_battery_popup = None
        self._battery_timeout_timer = QTimer(self)
        self._battery_timeout_timer.setInterval(1000)
        self._battery_timeout_timer.timeout.connect(self._check_battery_timeout)
        self._proc_vr: QProcess | None = None
        self._proc_higvr: QProcess | None = None
        self._proc_hand_bridge: QProcess | None = None
        self._proc_video: QProcess | None = None
        self._proc_vr_web: QProcess | None = None
        self._vr_web_wait_attempts = 0
        self._vr_web_ready = False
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
        self._tactile_display_logged = set()
        self._tactile_orientation_states = {}
        self._tactile_orientation_busy = False
        self._pending_tactile_control = None
        self._tactile_orientation_ack_at = {}
        self._tactile_orientation_bridge = TactileOrientationBridge()
        self._tactile_orientation_bridge.states.connect(self._on_tactile_orientation_states)
        self._tactile_orientation_bridge.result.connect(self._on_tactile_orientation_result)
        self._tactile_orientation_bridge.error.connect(self._sensor_log_err)
        self._vr_reference_bridge = VRReferenceBridge()
        self._vr_reference_bridge.result.connect(self._on_vr_reference_result)
        self._vr_reference_bridge.error.connect(self._log_err)
        self._camera_preview_bridge = CameraPreviewBridge(self.ros_domain_id)
        self._camera_preview_bridge.frame.connect(self._on_camera_preview_frame)
        self._camera_preview_bridge.tactile_frame.connect(self._on_tactile_preview_frame)
        self._camera_preview_bridge.error.connect(self._on_camera_preview_error)
        self._preview_display_timer = QTimer(self)
        self._preview_display_timer.setInterval(100)
        self._preview_display_timer.timeout.connect(self._flush_preview_frames)
        self._sensor_log_pending = deque(maxlen=2000)
        self._sensor_log_flush_timer = QTimer(self)
        self._sensor_log_flush_timer.setInterval(250)
        self._sensor_log_flush_timer.timeout.connect(self._flush_sensor_log)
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
        self._data_collection_closed = True
        self._camera_stop_pending = False
        self._video_stop_requested = False
        self._tactile_stop_requested = False
        self._start_sequence_after_can = False
        self._auto_start_vr_pending = False
        self._combined_start_active = False
        self._combined_preflight_active = False
        self._combined_preflight_waiting_status = False
        self._combined_bringup_owned = False
        self._combined_vr_owned = False
        self._combined_vr_web_owned = False
        self._combined_stop_pending = False
        self._o6_mode = False

        # Created before _build_ui because the initial page selection happens
        # while the widget tree is being assembled.
        self._sensor_status_timer = QTimer(self)
        self._sensor_status_timer.setInterval(1000)
        self._sensor_status_timer.timeout.connect(
            lambda: self._refresh_sensor_runtime_statuses(write_log=False)
        )
        self._simulation_sensor_refresh_timer = QTimer(self)
        self._simulation_sensor_refresh_timer.setInterval(3000)
        self._simulation_sensor_refresh_timer.timeout.connect(
            self._refresh_simulation_sensor_status
        )
        self._data_status_timer = QTimer(self)
        self._data_status_timer.setInterval(1000)
        self._data_status_timer.timeout.connect(
            lambda: self._on_data_preflight(prepare_runtime=False)
        )
        self.arena_capture_api_timer = QTimer(self)
        self.arena_capture_api_timer.setInterval(500)
        self.arena_capture_api_timer.timeout.connect(self._refresh_arena_capture_status)

        self._build_ui()
        self._apply_theme()
        # Reapply the desktop-sized window after building the tall scrollable collection page.
        self.resize(1360, 820)
        self._last_episode_switch_key_at = 0.0
        QApplication.instance().installEventFilter(self)
        # If the previous GUI was closed while bringup kept running, adopt it.
        QTimer.singleShot(1200, self._adopt_external_bringup_on_start)
        from .vr_collection_bridge import VrCollectionBridge
        try:
            self._vr_collection = VrCollectionBridge(self)
        except OSError as error:
            self._log_err(f'VR 采集连接未启用：{error}')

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
        self.battery_status = QWidget()
        self.battery_status.setObjectName('batteryStatus')
        battery_layout = QHBoxLayout(self.battery_status)
        battery_layout.setContentsMargins(0, 0, 0, 0)
        battery_layout.setSpacing(8)
        battery_readout = QVBoxLayout()
        battery_readout.setContentsMargins(0, 20, 0, 0)
        battery_readout.setSpacing(0)
        battery_value_row = QHBoxLayout()
        battery_value_row.setContentsMargins(0, 0, 0, 0)
        battery_value_row.setSpacing(3)
        self.battery_icon = QLabel()
        self.battery_icon.setObjectName('batteryIcon')
        self.battery_icon.setFixedSize(28, 18)
        self.battery_text = QLabel('--%')
        self.battery_text.setObjectName('batteryText')
        self.battery_text.setMinimumWidth(42)
        battery_value_row.addWidget(self.battery_icon)
        battery_value_row.addWidget(self.battery_text)
        battery_readout.addLayout(battery_value_row)
        self.battery_state_text = QLabel('无数据')
        self.battery_state_text.setObjectName('batteryStateText')
        self.battery_state_text.setAlignment(Qt.AlignCenter)
        battery_readout.addWidget(self.battery_state_text)
        battery_layout.addLayout(battery_readout)
        self.battery_status.setToolTip('等待 /battery_state 电量数据')
        self.btn_battery_mode = QToolButton()
        self.btn_battery_mode.setObjectName('batteryModeButton')
        self.btn_battery_mode.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_battery_mode.setAutoRaise(True)
        self.btn_battery_mode.clicked.connect(self._switch_battery_bus_mode)
        self._refresh_battery_mode_button()
        platform = QLabel('ROS 2')
        platform.setObjectName('platformLabel')
        self.runtime_mode_selector = RuntimeModeSelector(self)
        self.runtime_mode_selector.mode_selected.connect(self._set_runtime_mode)
        self.runtime_mode_button_group = self.runtime_mode_selector.button_group
        self.btn_runtime_mode_real = self.runtime_mode_selector.btn_real
        self.btn_runtime_mode_sim = self.runtime_mode_selector.btn_sim
        self.btn_runtime_mode_simulation = self.btn_runtime_mode_sim
        self.runtime_mode_status = QLabel()
        self.runtime_mode_status.setObjectName('runtimeModeStatus')
        self.runtime_mode_status.setMinimumWidth(208)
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
        topbar_layout.addWidget(self.runtime_mode_selector)
        topbar_layout.addWidget(self.runtime_mode_status)
        topbar_layout.addStretch(1)
        topbar_layout.addWidget(self.battery_status)
        topbar_layout.addWidget(self.btn_battery_mode)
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
        self.simulation_nav_buttons = []
        for label, page_index in SIMULATION_NAV_ITEMS:
            button = QPushButton(label)
            button.setObjectName('simulationNavButton')
            button.setCheckable(True)
            button.setMinimumHeight(38)
            button.setToolTip(label)
            button.clicked.connect(
                lambda checked=False, page=page_index: self._set_page(page)
            )
            button.setVisible(False)
            self.simulation_nav_buttons.append(button)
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
        self.page_stack.addWidget(
            self._scroll_page(self._build_simulation_configuration_page())
        )
        self.page_stack.addWidget(self._scroll_page(self._build_scene_task_page()))
        self.page_stack.addWidget(self._scroll_page(self._build_task_center_page()))
        self._set_page(PAGE_CONTROL)
        self._apply_runtime_mode_state()
        self._apply_simulation_backend_state()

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
        for (label, _page_index), button in zip(
            SIMULATION_NAV_ITEMS, self.simulation_nav_buttons
        ):
            button.setVisible(
                self.sidebar_expanded and self.runtime_mode == SIM_MODE
            )
            button.setText(label)
            button.setToolTip(label)

    def _refresh_navigation_visibility(self):
        """Keep unavailable workflows out of the navigation rail."""
        if self.runtime_mode == SIM_MODE:
            self._nav_visible = [False] * len(self.nav_buttons)
            for button in self.nav_buttons:
                button.setVisible(False)
            for button in self.simulation_nav_buttons:
                button.setVisible(self.sidebar_expanded)
            if self.page_stack.currentIndex() not in SIMULATION_WORKFLOW_PAGES:
                self._set_page(PAGE_SIMULATION_CONFIG)
            return

        for button in self.simulation_nav_buttons:
            button.setVisible(False)
        visible = [True] * len(self.nav_buttons)
        self._nav_visible = visible
        self._set_sidebar_collapsed(not self.sidebar_expanded)
        current = self.page_stack.currentIndex()
        if current >= len(visible) or not visible[current]:
            self._set_page(PAGE_CONTROL)

    def _set_page(self, index: int):
        if index in SIMULATION_ONLY_PAGES and self.runtime_mode != SIM_MODE:
            index = PAGE_CONTROL
        if index == PAGE_CONTROL and self.runtime_mode == SIM_MODE:
            index = PAGE_SIMULATION_CONFIG
        if index == PAGE_MOTOR and self.deployment_runner and self.deployment_runner.is_running:
            self._log_err('部署任务运行期间不可进入电机调试')
            return
        if index == PAGE_DATA_MANAGEMENT and self._process_running(self._proc_data_collection):
            self._log_err('数据采集期间不可进入数据管理')
            return
        if self.page_stack.currentIndex() == PAGE_MOTOR and index != PAGE_MOTOR:
            self._release_motor_management()
        if index == PAGE_MOTOR and self.runtime_mode == 'real':
            if self._proc_bringup is not None and self._process_is_running(self._proc_bringup):
                self.motor_page.setEnabled(False)
                self._append_log('[Motor] 整机控制运行中，电机维护暂不可用')
            else:
                self.motor_page.setEnabled(True)
                self._activate_motor_management()
        self.page_stack.setCurrentIndex(index)
        for button_index, button in enumerate(self.nav_buttons):
            button.setChecked(self.runtime_mode != SIM_MODE and button_index == index)
        for (_label, page_index), button in zip(
            SIMULATION_NAV_ITEMS, self.simulation_nav_buttons
        ):
            button.setChecked(self.runtime_mode == SIM_MODE and page_index == index)
        if self.runtime_mode == SIM_MODE:
            self._sensor_status_timer.stop()
            self._data_status_timer.stop()
            self._topic_snapshot_bridge.stop()
            self._sensor_rate_bridge.stop()
            # Arena 传感器刷新（删除了 IsaacSim 后端判断）
            if index in {PAGE_SENSORS, PAGE_INFERENCE}:
                self._simulation_sensor_refresh_timer.start()
                self._refresh_simulation_sensor_status()
                if index == PAGE_SENSORS and hasattr(self, 'sim_sensor_core_status'):
                    self.sim_sensor_core_status.setVisible(False)
                if index == PAGE_INFERENCE:
                    self._refresh_inference_sensor_readiness()
            else:
                self._simulation_sensor_refresh_timer.stop()
            self._sync_preview_bridge()
            # Arena 数据采集预检查（删除了 IsaacSim 后端判断）
            if (
                index == PAGE_DATA_COLLECTION
                and self._isaacsim_launch_is_active()
                and not self._simulation_record_preflight_passed
                and not self.simulation_record_preflight_runner.is_running
                and (
                    not self._arena_synthetic_input()
                    or self._simulation_vr_input_ready
                )
            ):
                self._on_data_preflight(prepare_runtime=False)
            if index == PAGE_DATA_COLLECTION:
                self._refresh_simulation_task_buttons()
                self._start_data_rate_monitor()
            return
        self._simulation_sensor_refresh_timer.stop()
        if index == PAGE_SENSORS:
            self._sensor_status_timer.start()
            self._refresh_sensor_runtime_statuses(write_log=False)
            if hasattr(self, 'sim_sensor_core_status'):
                self.sim_sensor_core_status.setVisible(False)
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
            if index not in {PAGE_SENSORS, PAGE_INFERENCE}:
                self._sensor_rate_bridge.stop()
        self._sync_preview_bridge()

    def _set_runtime_mode(self, mode: str) -> bool:
        """Switch the workspace mode without allowing real-hardware overlap."""
        if mode not in RUNTIME_MODES:
            raise ValueError(f'unsupported runtime mode: {mode}')
        if mode == self.runtime_mode:
            self._apply_runtime_mode_state()
            return True

        if mode == SIM_MODE:
            active_reason = self._active_real_runtime_reason()
            if active_reason:
                self._apply_runtime_mode_state()
                QMessageBox.warning(
                    self,
                    '无法切换运行模式',
                    f'请先停止真机任务后再切换到 {mode}：{active_reason}',
                )
                return False
        if self.runtime_mode == SIM_MODE and (
            self._isaacsim_launch_is_active() or any(
            runner.is_running for runner in self._simulation_task_runners()
            )
        ):
            self._apply_runtime_mode_state()
            QMessageBox.warning(
                self,
                '无法切换运行模式',
                '请先停止当前模式中的仿真、遥操作、采集和 ROS 桥任务，再切换运行模式。',
            )
            return False

        self._invalidate_inference_publisher_probe()
        self.runtime_mode = mode
        self.settings.setValue(RUNTIME_MODE_SETTING_KEY, mode)
        self.settings.sync()
        self._apply_runtime_mode_state()
        self._set_page(self.page_stack.currentIndex())
        if mode == 'real':
            self._refresh_can_ui_state()
        self._log(f'运行模式已切换：{mode}')
        return True

    def _apply_runtime_mode_state(self):
        is_simulation = self.runtime_mode == SIM_MODE
        self.battery_status.setVisible(not is_simulation)
        self.inference_sensor_prepare_button.setVisible(not is_simulation)
        self.inference_sensor_close_button.setVisible(not is_simulation)
        self._sync_battery_subscription()
        is_simulated = is_simulated_mode(self.runtime_mode)
        self.runtime_mode_selector.set_mode(self.runtime_mode)
        if hasattr(self, 'sensors_page_title'):
            self.sensors_page_title.setText('传感启动')
        if hasattr(self, 'simulation_sensors_page_title'):
            self.simulation_sensors_page_title.setText('传感启动')
        if hasattr(self, 'inference_page_title'):
            self.inference_page_title.setText(
                '模型评测' if is_simulation else '模型推理'
            )
        if hasattr(self, 'control_page_title'):
            self.control_page_title.setText(
                '仿真配置' if is_simulation
                else '整机控制'
            )
            self.control_page_subtitle.setText(
                '正式采集由 Isaac Lab 单入口管理；真机控制在仿真模式下锁定。'
                if is_simulation else
                '按启动顺序完成 CAN、执行器检查，再启动整机控制。'
            )
        self.simulation_control_panel.setVisible(False)
        self.arena_control_panel.setVisible(False)
        self.arena_control_panel.configuration_panel.setVisible(False)
        self.arena_control_panel.runtime_panel.setVisible(False)
        self.simulation_launch_card.setVisible(False)
        self.simulation_rviz_launch_card.setVisible(False)
        self.simulation_robot_control_card.setVisible(False)
        self.simulation_log_panel.setVisible(is_simulated)
        self.control_splitter.setVisible(not is_simulated)
        if hasattr(self, 'sensor_runtime_pages'):
            self._apply_sensor_runtime_mode(is_simulation, not is_simulated)
            if is_simulation:
                self.simulation_sensors_subtitle.setText(
                    '配置相机、雷达、定位、触觉 · 等待 Isaac Sim 与控制核心'
                )
            else:
                self.sensors_subtitle.setText(
                    '配置相机、雷达、定位、触觉 · 等待 Isaac Sim 与控制核心'
                )
        for page_index in HARDWARE_BOUND_PAGES:
            page = self.page_stack.widget(page_index)
            if page is not None:
                page.setEnabled(not is_simulated)
        if is_simulation:
            for page_index in range(self.page_stack.count()):
                page = self.page_stack.widget(page_index)
                if page is not None and page_index != PAGE_MOTOR:
                    page.setEnabled(True)
        else:
            for page_index in range(self.page_stack.count()):
                page = self.page_stack.widget(page_index)
                if page is not None:
                    page.setEnabled(True)
        if hasattr(self, 'nav_buttons'):
            self._refresh_navigation_visibility()
        if hasattr(self, 'btn_shutdown_all'):
            self.btn_shutdown_all.setVisible(not is_simulated)
        if hasattr(self, 'dataset_conversion_panel'):
            self.dataset_conversion_panel.setVisible(is_simulation)
        if hasattr(self, 'real_collection_segment'):
            self.real_collection_segment.setVisible(not is_simulation)
            self.sim_collection_segment.setVisible(is_simulation)
        if hasattr(self, 'btn_training_transfer_sim_dataset'):
            self.btn_training_transfer_sim_dataset.setVisible(is_simulation)
        if hasattr(self, 'data_output_label'):
            self.data_output_label.setVisible(not is_simulated)
            self.data_output_browse_button.setVisible(not is_simulated)
            self.edit_data_output_dir.setVisible(not is_simulated)
            self.data_output_preview.setVisible(is_simulation)
            self.sim_dataset_root_label.setVisible(is_simulation)
            self.sim_dataset_root_edit.setVisible(is_simulation)
        if hasattr(self, 'data_source_controls'):
            for control in self.data_source_controls.values():
                control['checkbox'].setEnabled(
                    not is_simulation and control['supported'] and not control['fixed']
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
                self.isaaclab_worker_runner.is_running
                or self._isaacsim_launch_is_active()
                or self.arena_kit_runner.is_running
            )
            self.runtime_mode_status.setText(
                ('Isaac Lab 采集环境运行中 · 真机已锁定'
                 if self.isaaclab_worker_runner.is_running else '仿真进程运行中 · 真机已锁定')
                if simulation_running else '仿真未启动 · 真机已锁定'
            )
            self.runtime_mode_status.setToolTip(
                '正式仿真示教由 Isaac Lab Worker 管理唯一的 Isaac Sim/Kit 进程；'
                'Arena backend 可用于任务采集与策略评测。'
                + '真机硬件控制保持锁定。'
            )
            self.runtime_mode_status.setProperty('mode', 'sim')
        else:
            self.runtime_mode_status.setText('机器人控制可用')
            self.runtime_mode_status.setToolTip('真机模式：控制指令发送到当前 ROS 2 环境。')
            self.runtime_mode_status.setProperty('mode', 'real')
        style = self.runtime_mode_status.style()
        style.unpolish(self.runtime_mode_status)
        style.polish(self.runtime_mode_status)
        self._apply_simulation_backend_state()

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

    def _apply_theme(self):
        apply_theme_to_window(self, self.theme_manager.current_theme == 'night')
        self._update_theme_button()
        self._update_battery_display()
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
        domain_label = getattr(self, 'sim_domain_value_label', None)
        if domain_label is not None:
            domain_label.setText(f'统一使用顶部设置：ROS_DOMAIN_ID={self.ros_domain_id}')

    def _set_ros_domain_id(self, value) -> int:
        parsed = _parse_ros_domain_id(value)
        previous = self.ros_domain_id
        self.ros_domain_id = parsed
        self._camera_preview_bridge.set_domain_id(parsed)
        self._sensor_rate_bridge.set_domain_id(parsed)
        if parsed != previous:
            self._invalidate_inference_publisher_probe()
            self._battery_status_bridge.set_domain_id(parsed)
            self._sync_battery_subscription(restart=True)
        self.settings.setValue(ROS_DOMAIN_ID_SETTING_KEY, parsed)
        self.settings.sync()
        self._refresh_ros_domain_button()
        self._sync_preview_bridge()
        if parsed != previous and hasattr(self, 'simulation_target_combo'):
            self._on_simulation_config_changed()
            if self.isaacsim_runner.is_running:
                self._append_simulation_log(
                    'ROS Domain ID 已更改；已运行的仿真节点仍使用旧值，请停止并重新启动 Isaac Sim/RViz。'
                )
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

    def _build_control_page(self) -> QWidget:
        from .pages.control_page import build
        return build(self)

    def _refresh_single_entry_output_summary(self):
        dataset_id_edit = getattr(self, 'single_entry_dataset_id_edit', None)
        if dataset_id_edit is None:
            return
        if dataset_id_edit.property('autoDatasetId'):
            # 从 Arena 控件读取任务 ID
            task_id = str(
                self.arena_control_panel.task_combo.currentData()
                if hasattr(self, 'arena_control_panel')
                else 'navigation_to_goal'
            )
            generated_id = f'openflex_sim/{task_id or "navigation_to_goal"}'
            if dataset_id_edit.text() != generated_id:
                blocker = QSignalBlocker(dataset_id_edit)
                dataset_id_edit.setText(generated_id)
                del blocker

        target_id = (
            self.simulation_target_combo.currentData()
            if hasattr(self, 'simulation_target_combo')
            else getattr(self, '_active_simulation_target_id', 'local')
        ) or 'local'
        profile = getattr(self, 'simulation_targets', {}).get(target_id, {})
        episode_root = str(
            profile.get('episode_root') or profile.get('arena_hdf5_root') or '未配置'
        )
        episode_label = getattr(self, 'single_entry_episode_root_path', None)
        if episode_label is not None:
            episode_label.setText(episode_root)

        dataset_root = str(getattr(self, 'sim_dataset_root_value', '') or '').strip()
        dataset_id = dataset_id_edit.text().strip()
        preview = getattr(self, 'single_entry_output_preview', None)
        if preview is not None:
            if dataset_root and dataset_id:
                preview.setText(f'LeRobot 导出目录：{os.path.join(dataset_root, dataset_id)}')
            else:
                preview.setText('请填写 LeRobot 根目录和数据集 ID。')

    def _on_single_entry_session_start(self):
        """Start the one formal Isaac Lab-managed capture environment."""
        if self.runtime_mode != SIM_MODE:
            self.single_entry_session_status.setText('请先切换到仿真模式。')
            return
        if self.isaaclab_worker_runner.is_running:
            self.single_entry_session_status.setText('Isaac Lab Worker 正在运行；请使用“关闭仿真”。')
            return
        if self.isaaclab_preflight_runner.is_running:
            self.single_entry_session_status.setText('统一 Session 预检正在运行…')
            return
        if self._isaacsim_launch_is_active():
            self.single_entry_session_status.setText(
                '检测到旧 Isaac Sim 进程；请先停止它，避免启动第二个 Kit。'
            )
            return
        if self.arena_kit_runner.is_running:
            self.single_entry_session_status.setText(
                '检测到 Arena Kit 正在运行；请先停止评测环境，再启动 Isaac Lab 采集。'
            )
            return
        if self._simulation_tasks_busy():
            self.single_entry_session_status.setText(
                '检测到仿真 sidecar 或评测任务仍在运行；请先关闭仿真后再启动。'
            )
            return
        self._save_simulation_profile()
        try:
            session = self._build_unified_session_config()
            session.validate()
            worker_config = session.to_worker_config()
            if session.teleop_mode == 'vr' and self.single_entry_teleop_combo.currentData() == 'simulated_vr':
                worker_config['metadata']['simulated_vr'] = True
            if self.sim_localization_enabled.isChecked():
                worker_config['metadata']['localization_source'] = str(
                    self.sim_localization_source_combo.currentData() or 'ground_truth'
                )
            if any(
                control['enabled'].isChecked()
                for control in self.sim_tactile_controls.values()
            ):
                worker_config['metadata']['tactile_source'] = 'sim_contact_proxy_v1'
            target_id = self.simulation_target_combo.currentData()
            profile = self.simulation_machine_config_dialog.profile(
                self.simulation_targets[target_id]
            )
            command = IsaacLabWorkerCommandBuilder.build(
                profile, worker_config, preflight_only=True
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            message = f'Session 配置未通过：{exc}'
            self.single_entry_session_status.setText(message)
            self._append_simulation_log(message)
            self._refresh_simulation_task_buttons()
            return

        self._pending_isaaclab_worker_config = {
            'profile': profile,
            'worker_config': worker_config,
        }
        self._single_entry_launch_pending = True
        self._isaaclab_preflight_output = ''
        self._isaaclab_preflight_result = None
        self.single_entry_session_status.setText('正在检查共享配置、传感器和遥操作适配…')
        self.simulation_status_label.setText('Isaac Lab Session 预检中')
        self._append_simulation_log(
            f"[Isaac Lab 预检] {session.scene_id} / {session.task_id} · "
            f"配置哈希 {session.config_hash[:12]}"
        )
        try:
            if profile.get('local', True):
                self.isaaclab_preflight_runner.start_local(
                    command, str(profile['repo_root'])
                )
            else:
                self.isaaclab_preflight_runner.start_remote(command)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._single_entry_launch_pending = False
            self._pending_isaaclab_worker_config = None
            self.single_entry_session_status.setText(f'预检进程未启动：{exc}')
            self._append_simulation_log(f'[Isaac Lab 预检] 未启动：{exc}')
        self._refresh_simulation_task_buttons()

    def _build_unified_session_config(self) -> UnifiedSessionConfig:
        """
        旧的 Isaac Lab Worker 配置构建方法（已废弃）。
        数据采集页现在走 Arena 启动路径，不再调用此方法。
        保留此方法仅为兼容性，但已改为从 Arena 控件读取场景/任务。
        """
        target_id = self.simulation_target_combo.currentData()
        profile = self.simulation_targets.get(target_id)
        if profile is None:
            raise ValueError('请选择有效的运行机器')

        # 从 Arena 控件读取场景和任务（旧的 scene_embodiment_combo 等控件已不存在）
        arena_panel = self.arena_control_panel
        scene_id = str(arena_panel.scene_combo.currentData() or '')
        task_id = str(arena_panel.task_combo.currentData() or '')
        embodiment_id = 'openflex_v1'  # Arena 场景隐含机器人，这里硬编码默认值

        # session_catalog 已废弃，跳过兼容性检查
        # if not self.session_catalog.compatible(scene_id, task_id, embodiment_id):
        #     raise ValueError('当前机器人、场景和任务组合不兼容')

        # task_detail = self.session_catalog.detail(scene_id, task_id)
        # required_sensors = set(task_detail['required_sensors'])
        required_sensors = set()  # Arena 模式下传感器由配置页决定，不从 catalog 读取
        camera_ids = {
            'base': 'base_camera',
            'head': 'head_camera',
            'left': 'left_wrist_camera',
            'right': 'right_wrist_camera',
        }
        camera_rate = {
            'vla_30fps': 30.0,
            'stable_15fps': 15.0,
            'stable_10fps': 10.0,
        }.get(self.sim_camera_profile.currentData(), 30.0)
        sensors = {}
        for camera_key, sensor_id in camera_ids.items():
            controls = self.sim_camera_controls[camera_key]
            if controls['enabled'].isChecked():
                sensors[sensor_id] = camera_rate
        for sensor_id, controls in self.sim_sensor_configuration_controls.items():
            if (
                sensor_id.startswith('camera_')
                or not controls['enabled'].isChecked()
            ):
                continue
            sensors[sensor_id] = float(self.sim_control_spin.value())
        tactile_profile = self.sim_tactile_profile.currentData()
        if isinstance(tactile_profile, dict):
            tactile_profile = tactile_profile.get('id')
        tactile_rate = {
            'rate_30hz': 30.0,
            'rate_15hz': 15.0,
            'rate_10hz': 10.0,
        }.get(tactile_profile, 30.0)
        if self.sim_tactile_enabled.isChecked():
            for sensor_id in self.sim_tactile_controls:
                sensors[sensor_id] = tactile_rate
        localization_source = str(
            self.sim_localization_source_combo.currentData() or 'ground_truth'
        )
        if self.sim_localization_enabled.isChecked() and localization_source == 'fastlio2':
            if not (
                self.sim_sensor_configuration_controls['lidar']['enabled'].isChecked()
                and self.sim_sensor_configuration_controls['imu']['enabled'].isChecked()
            ):
                raise ValueError('FAST-LIO2 定位必须同时启用 MID360 雷达和 IMU')
            sensors['fastlio2'] = float(
                self.sim_control_spin.value()
            )
        for sensor_id in required_sensors:
            if sensor_id in camera_ids.values():
                # Keep a required camera absent when the operator explicitly disabled it;
                # worker preflight will report the exact missing sensor instead of masking it.
                continue
            if sensor_id not in sensors:
                sensors[sensor_id] = float(self.sim_control_spin.value())
        dataset_profile_id = str(
            self.single_entry_output_fps_combo.currentData()
            if hasattr(self, 'single_entry_output_fps_combo')
            else self.combo_data_profile.currentData() or 'rate_30hz'
        )
        output_fps = next(
            (
                float(profile['fps'])
                for profile in DATA_COLLECTION_PROFILES
                if profile['id'] == dataset_profile_id
            ),
            30.0,
        )

        mode = str(self.single_entry_teleop_combo.currentData() or 'vr')
        teleop_mode = 'vr' if mode == 'simulated_vr' else mode
        config = UnifiedSessionConfig.from_machine_profile(
            profile,
            embodiment_id=embodiment_id,
            scene_id=scene_id,
            task_id=task_id,
            sensors=sensors,
            dataset_id=(
                self.single_entry_dataset_id_edit.text().strip()
                if hasattr(self, 'single_entry_dataset_id_edit')
                else ''
            ),
            dataset_root=str(getattr(self, 'sim_dataset_root_value', '') or '').strip(),
            gpu_id=int(self.sim_gpu_combo.currentData() or 0),
            physics_hz=float(self.sim_physics_spin.value()),
            control_hz=float(self.sim_control_spin.value()),
            render_hz=float(self.sim_render_spin.value()),
            output_fps=output_fps,
            headless=self.sim_headless_check.isChecked(),
            teleop_mode=teleop_mode,
            ros_domain_id=int(self.ros_domain_id),
            enable_rviz=bool(
                hasattr(self, 'simulation_rviz_optional_check')
                and self.simulation_rviz_optional_check.isChecked()
            ),
            enable_rerun=bool(
                hasattr(self, 'collection_rerun_check')
                and self.collection_rerun_check.isChecked()
            ),
        )
        return replace(
            config,
            random_seed=0,
        )

    def _on_single_entry_session_stop(self):
        # NOTE(refactor 2026-10-R4): 关闭仿真 = 停 Isaac Lab Worker（旧流程）+
        # 关 Arena Kit/ROS（当前正式流程）；采集中先提示保存。
        if self._arena_capture_status.get('recording'):
            QMessageBox.warning(
                self, 'Episode 正在采集',
                '请先保存或丢弃当前 Episode，再关闭仿真。',
            )
            return
        stopped_any = False
        if self.isaaclab_worker_runner.is_running:
            self.single_entry_session_status.setText('正在停止 Isaac Lab Worker…')
            self.isaaclab_worker_runner.stop()
            stopped_any = True
        arena_controller = getattr(self, 'arena_runtime_controller', None)
        if (
            arena_controller is not None
            and (self.arena_kit_runner.is_running or self.arena_ros_runner.is_running)
        ):
            self.single_entry_session_status.setText('正在关闭仿真…')
            arena_controller.stop_all()
            stopped_any = True
        if not stopped_any:
            self.single_entry_session_status.setText('仿真未在运行。')
        self._refresh_simulation_task_buttons()

    def eventFilter(self, watched, event):
        if (
            event.type() != QEvent.KeyPress
            or event.key() not in (Qt.Key_Right, Qt.Key_Left)
            or self.runtime_mode != SIM_MODE
            or not self._arena_capture_status.get('recording')
        ):
            return super().eventFilter(watched, event)

        focus_widget = (
            watched if isinstance(watched, QWidget) else QApplication.focusWidget()
        )
        while isinstance(focus_widget, QWidget):
            if isinstance(
                focus_widget,
                (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox),
            ):
                return super().eventFilter(watched, event)
            if isinstance(focus_widget, QComboBox) and focus_widget.isEditable():
                return super().eventFilter(watched, event)
            focus_widget = focus_widget.parentWidget()

        if event.isAutoRepeat():
            return True
        now = time.monotonic()
        if now - self._last_episode_switch_key_at < 0.3:
            return True
        self._last_episode_switch_key_at = now

        if event.key() == Qt.Key_Right:
            switch_path = '/api/v1/episode/save'
            status = '→ 已提交保存并开始下一集'
        else:
            switch_path = '/api/v1/episode/discard'
            status = '← 已提交丢弃并开始重录'

        if self.simulation_backend == ARENA_BACKEND:
            if event.key() == Qt.Key_Right:
                self._on_arena_capture_save()
            else:
                self._on_arena_capture_discard()
            return True

        if not self._post_isaaclab_worker_command(switch_path):
            return True
        if not self._on_single_entry_episode_start():
            return True
        self.single_entry_episode_status.setText(status)
        return True

    def _on_single_entry_episode_start(self):
        if self.single_entry_teleop_combo.currentData() == 'simulated_vr':
            input_source = 'simulated_vr'
        else:
            input_source = str(self.single_entry_teleop_combo.currentData() or 'keyboard')
        return self._post_isaaclab_worker_command(
            '/api/v1/episode/start',
            {'metadata': {'input_source': input_source}},
        )

    def _post_isaaclab_worker_command(self, path: str, payload: dict | None = None):
        body = json.dumps(payload or {}).encode('utf-8')
        request = urllib.request.Request(
            f'http://127.0.0.1:24105{path}',
            data=body,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=1.0) as response:
                result = json.loads(response.read().decode('utf-8'))
            self.single_entry_episode_status.setText(
                f"已提交 {result.get('command', path)}；等待 Worker 执行。"
            )
            return True
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            self.single_entry_episode_status.setText(f'控制请求失败：{exc}')
            return False

    def _poll_isaaclab_worker_status(self):
        if not self.isaaclab_worker_runner.is_running:
            self.isaaclab_status_timer.stop()
            return
        try:
            with urllib.request.urlopen(
                'http://127.0.0.1:24105/api/v1/session/status', timeout=0.8
            ) as response:
                status = json.loads(response.read().decode('utf-8'))
            if not isinstance(status, dict):
                return
        except (OSError, urllib.error.URLError, json.JSONDecodeError):
            return
        self._isaaclab_worker_status = status
        state = str(status.get('state', 'unknown'))
        labels = {
            'idle': 'Worker 空闲',
            'preflight': '配置已冻结，准备启动 Kit',
            'launching_kit': '正在启动 Isaac Sim / Kit…',
            'building_env': '正在构建机器人、场景与任务…',
            'resetting': '正在复位环境…',
            'warming_up': '正在预热仿真…',
            'starting_sidecars': '正在启动遥操作与传感器…',
            'health_check': '正在检查采集链路…',
            'env_ready': '采集环境就绪',
            'recording': 'Episode 录制中',
            'saving': '正在保存 Episode…',
            'qc': '正在执行质量检查…',
            'stopping': '正在停止 Worker…',
            'failed': f"启动失败：{status.get('failure_reason') or status.get('message', '')}",
        }
        label = labels.get(state, str(status.get('message') or state))
        if str(status.get('teleop_mode', '')) == 'vr':
            if bool(status.get('teleop_ready', False)):
                label += ' · VR / ROS 2 节点就绪（Pico UDP 输入仍需确认）'
            else:
                detail = str(status.get('teleop_message') or '等待 Pico/VR 控制节点')
                label += f' · VR 未就绪：{detail}'
        self.single_entry_session_status.setText(label)
        self.simulation_status_label.setText(label)
        saved_path = str(status.get('last_saved_path', '')).strip()
        quarantined_path = str(status.get('last_quarantined_path', '')).strip()
        if quarantined_path:
            qc_reasons = status.get('last_qc_failure_reasons', [])
            if not isinstance(qc_reasons, list):
                qc_reasons = []
            reason_text = '、'.join(
                str(reason).strip() for reason in qc_reasons[:3] if str(reason).strip()
            )
            suffix = f'（{reason_text}）' if reason_text else ''
            self.single_entry_episode_status.setText(
                f'质检未通过，已隔离：{quarantined_path}{suffix}'
            )
        elif saved_path:
            self.single_entry_episode_status.setText(f'最近保存：{saved_path}')
        else:
            self.single_entry_episode_status.setText(
                f"Episode 步数：{int(status.get('steps', 0))} · "
                f"配置哈希：{str(status.get('config_hash', ''))[:12]}"
            )
        self._isaaclab_session_ready = bool(status.get('ready', False))
        recording = bool(status.get('recording', False))
        self.btn_single_entry_episode_start.setEnabled(
            self._isaaclab_session_ready and not recording
        )
        self.btn_single_entry_episode_save.setEnabled(recording)
        self.btn_single_entry_episode_discard.setEnabled(recording)
        self.btn_single_entry_environment_reset.setEnabled(
            self._isaaclab_session_ready and not recording
        )
        self.btn_single_entry_session_stop.setEnabled(True)
        self._refresh_simulation_task_buttons()

    def _on_isaaclab_preflight_output(self, text: str):
        self._isaaclab_preflight_output += str(text)
        for line in self._isaaclab_preflight_output.splitlines():
            if line.startswith('ISAACLAB_PREFLIGHT_RESULT '):
                try:
                    self._isaaclab_preflight_result = json.loads(
                        line.removeprefix('ISAACLAB_PREFLIGHT_RESULT ')
                    )
                except json.JSONDecodeError:
                    self._isaaclab_preflight_result = None
        self._append_simulation_log(text.rstrip())

    def _on_isaaclab_preflight_state_changed(self, state: str):
        labels = {
            'starting': 'Isaac Lab Session 预检启动中…',
            'running': '正在检查共享配置与运行依赖…',
            'stopping': 'Session 预检正在停止…',
            'error': 'Session 预检进程异常',
        }
        self.single_entry_session_status.setText(labels.get(state, state))
        self._refresh_simulation_task_buttons()

    def _on_isaaclab_preflight_finished(self, code: int):
        pending = self._single_entry_launch_pending
        result = self._isaaclab_preflight_result or {}
        self._single_entry_launch_pending = False
        if code != 0 or not result.get('passed', code == 0):
            message = str(result.get('message') or f'退出码 {code}')
            self.single_entry_session_status.setText(f'预检未通过：{message}')
            self.simulation_status_label.setText('Isaac Lab 预检阻断 · 查看日志')
            self._append_simulation_log(f'[Isaac Lab 预检未通过] {message}')
            self._pending_isaaclab_worker_config = None
            self._refresh_simulation_task_buttons()
            return
        if not pending or self._pending_isaaclab_worker_config is None:
            self.single_entry_session_status.setText('静态预检通过；未启动仿真。')
            self._refresh_simulation_task_buttons()
            return
        pending_config = self._pending_isaaclab_worker_config
        try:
            command = IsaacLabWorkerCommandBuilder.build(
                pending_config['profile'], pending_config['worker_config']
            )
            if pending_config['profile'].get('local', True):
                self.isaaclab_worker_runner.start_local(
                    command, str(pending_config['profile']['repo_root'])
                )
            else:
                self.isaaclab_worker_runner.start_remote(command)
            self._active_isaaclab_worker_config = pending_config['worker_config']
            self._pending_isaaclab_worker_config = None
            self.isaaclab_status_timer.start()
            self.single_entry_session_status.setText('预检通过；正在启动 Isaac Sim / Kit…')
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._pending_isaaclab_worker_config = None
            self.single_entry_session_status.setText(f'Worker 未启动：{exc}')
            self._append_simulation_log(f'[Isaac Lab Worker] 启动失败：{exc}')
        self._refresh_simulation_task_buttons()

    def _on_isaaclab_worker_output(self, text: str):
        self._append_simulation_log(str(text).rstrip())

    def _on_isaaclab_worker_state_changed(self, state: str):
        labels = {
            'starting': 'Isaac Lab Worker 启动中…',
            'running': 'Worker 进程已运行，等待环境状态…',
            'stopping': '正在请求 Isaac Lab Worker 优雅停止…',
            'error': 'Isaac Lab Worker 进程错误',
        }
        self.single_entry_session_status.setText(labels.get(state, state))
        if state == 'running':
            QTimer.singleShot(0, self._poll_isaaclab_worker_status)
            self.isaaclab_status_timer.start()
        self._refresh_simulation_task_buttons()

    def _on_isaaclab_worker_finished(self, code: int):
        self.isaaclab_status_timer.stop()
        self._isaaclab_session_ready = False
        for button in (
            self.btn_single_entry_episode_start,
            self.btn_single_entry_episode_save,
            self.btn_single_entry_episode_discard,
            self.btn_single_entry_environment_reset,
            self.btn_single_entry_session_stop,
        ):
            button.setEnabled(False)
        self.single_entry_session_status.setText(
            'Isaac Lab Worker 已停止。' if code == 0 else f'Worker 异常退出（退出码 {code}），查看日志。'
        )
        self._append_simulation_log(
            'Isaac Lab Worker 已停止。' if code == 0 else f'Isaac Lab Worker 异常退出（退出码 {code}）。'
        )
        self._active_isaaclab_worker_config = None
        self._refresh_simulation_task_buttons()

    def _on_isaacsim_output(self, text: str):
        for line in text.splitlines():
            self._append_simulation_log(line)

    def _on_isaacsim_state_changed(self, state: str):
        status = {
            'checking': '检查中',
            'ready': '环境就绪',
            'starting': '启动中',
            'running': '仿真运行中',
            'stopping': '停止中',
            'idle': '已停止',
            'error': '异常 · 查看日志',
        }
        if hasattr(self, 'simulation_status_label'):
            self.simulation_status_label.setText(status.get(state, state))
        if hasattr(self, 'single_entry_session_status'):
            session_status = {
                'checking': '统一环境检查中',
                'ready': '静态检查通过 · 等待启动',
                'starting': 'Isaac Sim/Kit 启动中',
                'running': '环境运行中 · 可开始 Episode',
                'stopping': '环境停止中',
                'idle': '环境未启动',
                'error': '环境异常 · 请查看仿真日志',
            }
            self.single_entry_session_status.setText(session_status.get(state, state))
        if hasattr(self, 'btn_simulation_preflight'):
            running = self.isaacsim_runner.is_running
            self.btn_simulation_preflight.setEnabled(not running)
            if state == 'checking':
                self.simulation_connection_status.setText('检查中')
            self.btn_simulation_start.setEnabled(
                self._isaacsim_preflight_passed and not self._isaacsim_launch_is_active()
            )
            self.btn_simulation_stop.setEnabled(
                running and getattr(self.isaacsim_runner, 'operation', 'launch') != 'preflight'
            )
            if hasattr(self, 'simulation_vr_ros2_optional_check'):
                self.simulation_vr_ros2_optional_check.setEnabled(not running)
                self.simulation_rviz_optional_check.setEnabled(not running)
        if self.runtime_mode == 'sim' and hasattr(self, 'runtime_mode_status'):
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
                state == 'running' and self.runtime_mode == 'sim'
                and self.page_stack.currentIndex() == PAGE_SENSORS
            ):
                self._refresh_simulation_sensor_status()
        self._refresh_simulation_task_buttons()
        if state in {'idle', 'error'}:
            self._isaacsim_optional_services_started = False
        # Arena 运行时启动可选服务（删除了 IsaacSim 后端判断）
        elif state == 'running':
            QTimer.singleShot(0, self._start_selected_isaacsim_optional_services)

    def _start_selected_isaacsim_optional_services(self):
        if (
            self.runtime_mode != SIM_MODE
            or not self.isaacsim_runner.is_running
            or self._isaacsim_optional_services_started
        ):
            return
        self._isaacsim_optional_services_started = True
        if self.simulation_vr_ros2_optional_check.isChecked():
            self._on_simulation_vr_start()
        if self.simulation_rviz_optional_check.isChecked():
            self._on_simulation_rviz_start()

    def _on_isaacsim_preflight_finished(self, passed: bool, code: int):
        self._isaacsim_preflight_passed = passed
        self.btn_simulation_preflight.setEnabled(True)
        self.btn_simulation_start.setEnabled(passed and not self._isaacsim_launch_is_active())
        if passed:
            self.simulation_connection_status.setText('已连接 · 检查通过')
            self._append_simulation_log('环境检查通过。')
            if self._single_entry_launch_pending:
                QTimer.singleShot(0, self._on_simulation_start)
        else:
            self.simulation_connection_status.setText('检查失败 · 查看日志')
            self._append_simulation_log(f'环境检查失败（退出码 {code}），请按日志修正配置。')
        self._refresh_simulation_task_buttons()

    def _on_isaacsim_launch_finished(self, code: int):
        self.btn_simulation_stop.setEnabled(False)
        self.btn_simulation_preflight.setEnabled(True)
        self.btn_simulation_start.setEnabled(
            self._isaacsim_preflight_passed and not self._isaacsim_launch_is_active()
        )
        self._simulation_record_preflight_passed = False
        self._simulation_inference_preflight_passed = False
        self._simulation_sensor_refresh_timer.stop()
        self._simulation_sensor_ready = False
        self._simulation_sensor_states.clear()
        self._simulation_sensor_cleanup_required.clear()
        self._active_scene_task = None
        self._pending_scene_task = None
        self._update_active_scene_task_label()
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

    def _on_simulated_vr_start(self):
        if self.runtime_mode != 'sim' or not self._isaacsim_launch_is_active():
            self._simulation_record_start_pending = False
            self.data_collection_status.setText('请先在仿真控制页启动经典 Isaac Sim。')
            return
        if self.simulation_vr_runner.is_running:
            self.data_collection_status.setText(
                '已有 VR 输入链路在运行；请停止后再切换到模拟 VR。'
            )
            self._simulation_record_start_pending = False
            return
        if any((
            self.simulation_record_preflight_runner.is_running,
            self.simulation_record_runner.is_running,
            self.simulation_inference_preflight_runner.is_running,
            self.simulation_inference_runner.is_running,
        )):
            self.data_collection_status.setText('采集或推理运行期间不能启动模拟 VR。')
            self._simulation_record_start_pending = False
            return
        try:
            config = self._simulation_task_config()
            command = SimulationTaskCommandBuilder.build_simulated_vr(config)
            self._simulation_vr_input_mode = 'simulated'
            self._simulation_vr_input_ready = False
            # NOTE(refactor 2026-10): 旧 VR 输入下拉已并入统一遥操作选择器。
            if hasattr(self, 'single_entry_teleop_combo'):
                blocker = QSignalBlocker(self.single_entry_teleop_combo)
                index = self.single_entry_teleop_combo.findData('simulated_vr')
                if index >= 0:
                    self.single_entry_teleop_combo.setCurrentIndex(index)
                del blocker
            self._simulation_vr_output_buffer = ''
            self._simulation_vr_lan_addresses = []
            self.simulation_vr_runner.start(config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._simulation_vr_input_mode = None
            self._simulation_vr_input_ready = False
            self._simulation_record_start_pending = False
            self.data_collection_status.setText(f'模拟 VR 未启动：{exc}')
            self._append_data_collection_log(f'[模拟 VR] 启动失败：{exc}')
            return
        self.data_collection_status.setText(
            '正在启动仿真 VR 输入；Isaac 遥操作链路就绪后将自动检查并开始采集。'
        )
        self._append_data_collection_log(
            '[模拟 VR] 正在启动 Pico 标准输入流与 Isaac Sim 原有 VR 控制节点；无需连接头显。'
        )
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

    def _on_choose_manage_root(self):
        path = QFileDialog.getExistingDirectory(self, '选择数据集根目录', self.edit_manage_root.text() or _WORKSPACE_DIR)
        if path:
            self.edit_manage_root.setText(path)

    def _data_profile_by_id(self, profile_id: str):
        return next(
            profile for profile in DATA_COLLECTION_PROFILES
            if profile['id'] == profile_id
        )

    _sensor_camera_profile_by_id = staticmethod(sensor_camera_profile_by_id)
    _scroll_page = staticmethod(scroll_page)
    _placeholder_page = staticmethod(placeholder_page)
    _bounded_int = staticmethod(bounded_int)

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
        if self.runtime_mode == 'sim':
            self._simulation_record_preflight_passed = False
        self._clear_data_runtime_configs()
        self._reset_data_condition_status()
        self.data_collection_status.setText('设置已更改，等待自动检查')
        self.btn_data_collection_start.setEnabled(False)

    def _clear_data_runtime_configs(self):
        for attribute in (
            '_data_runtime_schema',
            '_tactile_dataset_runtime_config',
        ):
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

    _process_running = staticmethod(process_running)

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
        runtime_dir = os.path.join(
            _WORKSPACE_DIR, 'src', 'openflex_vla', '.cache', 'openflex_gui'
        )
        os.makedirs(runtime_dir, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode='w', suffix='.yaml', prefix='openflex_collection_schema_',
            delete=False, encoding='utf-8', dir=runtime_dir,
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

    def _on_choose_data_schema(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            '选择 Schema 配置',
            self.edit_data_schema.text() or _WORKSPACE_DIR,
            'YAML 文件 (*.yaml *.yml);;所有文件 (*)',
        )
        if path:
            self.edit_data_schema.setText(path)

    def _current_collection_mode(self) -> str | None:
        combo = getattr(self, 'combo_data_mode', None)
        if combo is None:
            combo = getattr(self, 'collection_mode_combo', None)
        return combo.currentData() if combo is not None else None

    def _on_data_collection_mode_changed(self, mode: str) -> None:
        """采集模式为准：写 schema 路径，并同步两个模式下拉与 FAST-LIO 勾选。"""
        schema_path = _COLLECTION_MODE_SCHEMAS.get(mode, '')
        if schema_path:
            self.edit_data_schema.setText(schema_path)
        for attribute in ('combo_data_mode', 'collection_mode_combo'):
            combo = getattr(self, attribute, None)
            if combo is None:
                continue
            index = combo.findData(mode)
            if index >= 0 and combo.currentIndex() != index:
                blocker = QSignalBlocker(combo)
                combo.setCurrentIndex(index)
                del blocker
        control = getattr(self, 'data_source_controls', {}).get('fast_lio')
        if control is not None:
            checkbox = control['checkbox']
            want_lio = mode == 'chassis_lio'
            if checkbox.isChecked() != want_lio:
                blocker = QSignalBlocker(checkbox)
                checkbox.setChecked(want_lio)
                del blocker
        self._invalidate_data_preflight()

    def _on_fast_lio_toggled(self, checked: bool) -> None:
        target = 'chassis_lio' if checked else 'no_chassis_lio'
        if self._current_collection_mode() == target:
            return
        self._on_data_collection_mode_changed(target)

    def _on_choose_data_output_dir(self):
        path = QFileDialog.getExistingDirectory(
            self,
            '选择数据保存目录',
            self.edit_data_output_dir.text() or _WORKSPACE_DIR,
        )
        if path:
            self.edit_data_output_dir.setText(path)

    _dataset_directory_name = staticmethod(dataset_directory_name)

    def _isaacsim_launch_is_active(self) -> bool:
        managed_launch_active = (
            self.isaacsim_runner.is_running
            and getattr(self.isaacsim_runner, 'operation', 'launch') == 'launch'
        )
        if managed_launch_active:
            return True
        if (
            self.runtime_mode != SIM_MODE
            or not hasattr(self, 'simulation_target_combo')
            or self.simulation_target_combo.currentData() != 'local'
        ):
            return False

        now = time.monotonic()
        if now < self._local_isaacsim_probe_checked_at:
            return self._local_isaacsim_probe_ready
        self._local_isaacsim_probe_checked_at = now + 0.35
        self._local_isaacsim_probe_ready = False
        try:
            with urllib.request.urlopen(
                'http://127.0.0.1:8086/v1/sensors', timeout=0.2
            ) as response:
                status = getattr(response, 'status', None)
                if status is None and hasattr(response, 'getcode'):
                    status = response.getcode()
                if status != 200:
                    return False
                payload = json.loads(response.read().decode('utf-8'))
            self._local_isaacsim_probe_ready = (
                isinstance(payload, dict)
                and payload.get('ready') is True
                and isinstance(payload.get('sensors'), dict)
                and 'camera_head' in payload['sensors']
            )
        except (OSError, ValueError, TypeError, UnicodeDecodeError):
            self._local_isaacsim_probe_ready = False
        return self._local_isaacsim_probe_ready

    def _on_data_preflight(self, prepare_runtime: bool = True, topics: set[str] | None = None):
        if self.runtime_mode == 'sim':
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
                failed_sources.append(key)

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
            errors.append('无实时数据：' + '、'.join(
                self.data_source_controls[key]['label'] for key in failed_sources
            ))

        if errors:
            self.data_collection_status.setText(
                '检查未通过 · ' + '；'.join(dict.fromkeys(errors))
            )
            self.btn_data_collection_start.setToolTip(self.data_collection_status.text())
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
        running = self._process_running(self._proc_data_collection)
        if self._shutdown_all_pending:
            message = '正在关闭数采，等待录制进程清理结束…'
        elif running:
            message = '采集中 · 可使用停止采集结束当前任务'
        elif self._data_collection_closed:
            message = '数采已关闭 · 检查通过，可再次采集'
        else:
            message = '检查通过，可以开始采集'
        self.data_collection_status.setText(message)
        self.btn_data_collection_start.setToolTip(message)
        self.btn_data_collection_start.setEnabled(not running and not self._shutdown_all_pending)
        return True

    _camera_topics_ready = staticmethod(camera_topics_ready)

    def _on_shutdown_all(self):
        """Stop collection tasks while preserving the shared hardware runtime."""
        if self._shutdown_all_pending:
            return
        self._shutdown_all_pending = True
        self._update_data_collection_close_button()
        message = '正在关闭数据采集任务...'
        self._log(message)
        self._append_data_collection_log(message)

        # Wait for the recorder to clean up its unsaved episode and workers.
        # Sensors, whole-body control, VR and video are independently managed.
        if self._process_running(self._proc_data_collection):
            self._on_stop_data_collection()
            return
        self._continue_shutdown_all()

    def _continue_shutdown_all(self):
        if self._shutdown_all_pending:
            self._poll_shutdown_all_finished()

    def _poll_shutdown_all_finished(self):
        if not self._shutdown_all_pending:
            return
        if self._process_running(self._proc_data_collection):
            QTimer.singleShot(250, self._poll_shutdown_all_finished)
            return

        self._shutdown_all_pending = False
        self._data_collection_closed = True
        self._update_data_collection_close_button()
        self._set_data_collection_progress(phase='已关闭')
        self._on_data_preflight(prepare_runtime=False)
        message = '数据采集任务已全部关闭；传感器、整机控制和 VR 状态保持不变。'
        self._log_ok(message)
        self._append_data_collection_log(message)

    def _build_task_center_page(self) -> QWidget:
        from .pages.task_center_page import build
        return build(self)

    def _refresh_task_center_status(self):
        if not hasattr(self, 'task_center_status_labels'):
            return
        training_running = (
            self._training_process is not None
            and self._training_process.state() != QProcess.NotRunning
        )
        statuses = {
            'isaacsim': self.isaacsim_runner.is_running,
            'rviz': self.simulation_rviz_runner.is_running,
            'arena_kit': self.arena_kit_runner.is_running,
            'arena_ros': self.arena_ros_runner.is_running,
            'collection': (
                self._process_running(self._proc_data_collection)
                or self.simulation_record_runner.is_running
            ),
            'data_management': self._process_running(self._proc_data_management),
            'training': training_running,
            'evaluation': self.simulation_inference_runner.is_running,
        }
        for key, running in statuses.items():
            label = self.task_center_status_labels[key]
            label.setText('运行中' if running else '空闲')
            label.setProperty('state', 'running' if running else 'idle')
            label.style().unpolish(label)
            label.style().polish(label)

    def _build_deploy_page(self) -> QWidget:
        from .pages.deployment_page import build
        return build(self)

    def _on_deployment_card_run(self, task_id: str):
        self._select_deployment_task(task_id)
        self._on_deployment_run()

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

    _process_is_running = staticmethod(process_is_running)

    def _deployment_conflict_reason(self) -> str | None:
        if self._motor_maintenance_active():
            return '电机管理仍占用直接硬件连接，请先退出电机管理'
        process_labels = (
            (self._proc_bringup, '整机控制仍在运行'),
            (self._proc_vr, 'VR 遥操作仍在运行'),
            (self._proc_higvr, 'HIGVR 手套仍在运行'),
            (self._proc_hand_bridge, 'HIGVR→O6 桥接仍在运行'),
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
            self.btn_higvr_start,
            self.btn_higvr_stop,
            self.btn_hand_bridge_start,
            self.btn_hand_bridge_stop,
            self.btn_vr_reference_capture,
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

    def _button(self, text: str, variant: str) -> QPushButton:
        """Delegate to ui_kit.button for consistency."""
        return ui_button(text, variant)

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
        """Delegate to ui_kit.build_log_panel for consistency."""
        return ui_build_log_panel(
            title, panel_name, log_name, placeholder,
            title_name=title_name, extra_header_widget=extra_header_widget
        )

    _build_control_step = staticmethod(ui_build_control_step)

    # ── 日志 ─────────────────────────────────────────────────────
    def _append_log(self, text: str):
        # 普通日志统一用绿色（错误仍走 _log_err 的红色）
        import html as _html
        if not text:
            return
        safe = _html.escape(str(text)).replace('\n', '<br>')
        self._append_general_diagnostic(f'<span style="color:#2ecc71">{safe}</span>')

    def _append_log_html(self, html: str):
        self._append_general_diagnostic(html)

    def _append_general_diagnostic(self, text: str):
        """Keep the main runtime log and the active page's diagnostic log in sync."""
        targets = []
        main_log = getattr(self, 'log_view', None)
        if main_log is not None:
            targets.append(main_log)

        page_stack = getattr(self, 'page_stack', None)
        if page_stack is not None and page_stack.currentIndex() not in {
            PAGE_DATA_COLLECTION, PAGE_DATA_MANAGEMENT,
        }:
            page = page_stack.currentWidget()
            if page is not None:
                page_log = next(
                    (
                        candidate
                        for candidate in page.findChildren(QTextEdit)
                        if candidate.property('standardLogView')
                    ),
                    None,
                )
                if page_log is not None and page_log not in targets:
                    targets.append(page_log)

        for view in targets:
            view.append(text)
            view.moveCursor(QTextCursor.End)

    def _log(self, msg: str):
        """线程安全日志（普通信息用绿色；错误用 _log_err 显示红色）"""
        import html as _html
        self._signals.log_html.emit(
            f'<span style="color:#2ecc71">{_html.escape(str(msg))}</span>')

    def _log_ok(self, msg: str):
        import html as _html
        self._signals.log_html.emit(
            f'<span style="color:#2ecc71">{_html.escape(str(msg))}</span>')

    def _log_err(self, msg: str):
        import html as _html
        self._signals.log_html.emit(
            f'<span style="color:#e74c3c">{_html.escape(str(msg))}</span>')

    def _call_ui(self, callback):
        self._signals.ui.emit(callback)

    _run_ui_callback = staticmethod(run_ui_callback)

    # ── 1. CAN 总线 ─────────────────────────────────────────────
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
        if getattr(self, '_combined_preflight_waiting_status', False):
            self._call_ui(lambda: self._on_combined_status_finished(all_ok))

    def _start_combined_status_check(self):
        if not self._combined_preflight_active:
            return
        if self._combined_preflight_waiting_status:
            return
        self._combined_preflight_waiting_status = True
        self._log('CAN 已就绪，开始自动检查全部电机状态...')
        self._on_check_status()

    def _on_combined_can_ready(self):
        if not self._combined_preflight_active or not self._start_sequence_after_can:
            return
        self._start_sequence_after_can = False
        QTimer.singleShot(200, self._start_combined_status_check)

    def _on_combined_status_finished(self, all_ok: bool):
        self._combined_preflight_waiting_status = False
        if not self._combined_preflight_active:
            return
        if not all_ok:
            self._abort_combined_start('电机状态检查未通过，已取消自动启动')
            return
        bringup_owned = self._combined_bringup_owned
        self._combined_preflight_active = False
        self._log_ok('网页服务、CAN和电机状态检查完成，准备启动整机+VR控制')
        self._begin_combined_ready_poll(bringup_owned)

    def _begin_combined_preflight(self, bringup_owned: bool):
        self._combined_preflight_active = True
        self._combined_preflight_waiting_status = False
        self._combined_bringup_owned = bringup_owned
        self._combined_vr_web_owned = False
        self._combined_stop_pending = False
        self._set_combined_buttons(False, True)

        if not self._vr_web_port_open():
            previous_web_process = self._proc_vr_web
            self._on_start_vr_web()
            self._combined_vr_web_owned = (
                previous_web_process is None
                and self._proc_vr_web is not None
            )

        if all(self._iface_exists(iface) and self._iface_up(iface)
               for iface in ROBOT_CAN_CONFIG):
            self._start_combined_status_check()
            return

        if not os.path.isfile(CAN_HELPER):
            self._abort_combined_start(f'CAN helper 不存在: {CAN_HELPER}')
            return
        self._start_sequence_after_can = True
        self._log('CAN 尚未全部启用，开始自动启用全部 CAN 通道...')
        self._run_can_helper(CAN_HELPER, '启用')

    def _stop_combined_vr_web(self):
        if not self._combined_vr_web_owned:
            return
        self._combined_vr_web_owned = False
        self._on_stop_vr_web()

    def _abort_combined_start(self, message: str):
        bringup_owned = self._combined_bringup_owned
        self._log_err(message)
        self._start_sequence_after_can = False
        self._combined_preflight_active = False
        self._combined_preflight_waiting_status = False
        self._stop_combined_vr_web()
        if bringup_owned:
            self._on_stop_bringup()
        self._finish_combined_workflow()

    _iface_exists = staticmethod(iface_exists)

    _iface_up = staticmethod(iface_up)

    def _set_combined_buttons(self, start_enabled: bool, stop_enabled: bool):
        self.btn_bringup_vr_start.setEnabled(start_enabled)
        self.btn_bringup_vr_stop.setEnabled(stop_enabled)

    def _finish_combined_workflow(self):
        self._auto_start_vr_pending = False
        self._combined_start_active = False
        self._combined_preflight_active = False
        self._combined_preflight_waiting_status = False
        self._start_sequence_after_can = False
        self._combined_bringup_owned = False
        self._combined_vr_owned = False
        self._combined_vr_web_owned = False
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
            if not self._external_bringup_alive():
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
        if self._combined_start_active or self._combined_preflight_active:
            self._log('整机控制+VR 已在启动或运行中')
            return
        if self._proc_vr and self._proc_vr.state() != QProcess.NotRunning:
            self._log('VR 遥操作已在运行中，请使用独立按钮管理')
            return

        if self._proc_bringup and self._proc_bringup.state() != QProcess.NotRunning:
            self._log('整机控制已在运行中，开始等待控制器就绪...')
            self._begin_combined_preflight(bringup_owned=False)
            return
        if self._external_bringup_alive():
            self._log('整机控制已在运行中（已接管外部进程），开始等待控制器就绪...')
            self._begin_combined_preflight(bringup_owned=False)
            return

        self._start_bringup_process('vr')
        if self._external_bringup_alive():
            self._begin_combined_preflight(bringup_owned=False)
            return
        if self._proc_bringup is None or self._proc_bringup.state() == QProcess.NotRunning:
            self._finish_combined_workflow()
            return
        self._begin_combined_preflight(bringup_owned=True)

    def _start_bringup_then_wait_for_vr(self):
        """Compatibility entry point for a combined start without CAN orchestration."""
        self._on_start_bringup_vr()

    def _on_hand_mode_toggled(self, enabled: bool):
        if bool(enabled) != self._o6_mode and any(
            (
                self._process_is_running(self._proc_bringup),
                self._external_bringup_alive(),
                self._process_is_running(self._proc_vr),
                self._process_is_running(self._proc_higvr),
                self._process_is_running(self._proc_hand_bridge),
            )
        ):
            blocker = QSignalBlocker(self.btn_hand_mode)
            self.btn_hand_mode.setChecked(self._o6_mode)
            del blocker
            self._log_err('请先停止整机、VR和灵巧手链路，再切换夹爪/灵巧手模式')
            return
        self._o6_mode = bool(enabled)
        if hasattr(self, 'o6_hand_panel'):
            self.o6_hand_panel.setVisible(self._o6_mode)
        if self._o6_mode:
            self.btn_hand_mode.setText('灵巧手')
            self.btn_hand_mode.setToolTip('切换为夹爪模式')
            self.control_page_subtitle.setText(
                '灵巧手模式：先启动整机控制，再启动 VR；手套链路控制 O6 手指。'
            )
        else:
            self.btn_hand_mode.setText('夹爪')
            self.btn_hand_mode.setToolTip('切换为灵巧手模式')
            self.control_page_subtitle.setText(
                '按启动顺序完成 CAN、执行器检查，再启动整机控制。'
            )

    def _start_o6_hand_pipeline(self):
        if not self._o6_mode:
            return
        self._on_start_higvr()
        QTimer.singleShot(700, self._start_o6_hand_bridge_if_needed)

    def _start_o6_hand_bridge_if_needed(self):
        if (
            self._o6_mode
            and self._proc_higvr is not None
            and self._proc_higvr.state() != QProcess.NotRunning
        ):
            self._on_start_hand_bridge()

    def _on_start_higvr(self):
        if not self._o6_mode:
            self._log_err('请先切换到灵巧手模式')
            return
        if self._proc_higvr and self._proc_higvr.state() != QProcess.NotRunning:
            self._log('HIGVR 手套已在运行中')
            return
        cmd = (
            f'{self._local_ros_environment_source()} && '
            'ros2 launch openarmx_hands_hig higvr_both.launch.py'
        )
        self._higvr_stop_requested = False
        self._proc_higvr = self._launch_process(
            cmd, self.dot_higvr, self.btn_higvr_start,
            self.btn_higvr_stop, 'HIGVR 手套'
        )

    def _on_stop_higvr(self):
        self._higvr_stop_requested = True
        self._stop_process(
            self._proc_higvr, self.dot_higvr,
            self.btn_higvr_start, self.btn_higvr_stop, 'HIGVR 手套'
        )

    def _on_start_hand_bridge(self):
        if not self._o6_mode:
            self._log_err('请先切换到灵巧手模式')
            return
        if self._proc_hand_bridge and self._proc_hand_bridge.state() != QProcess.NotRunning:
            self._log('HIGVR→O6 桥接已在运行中')
            return
        cmd = (
            f'{self._local_ros_environment_source()} && '
            'ros2 launch openarmx_hands_bridge higvr_to_o6.launch.py hand:=both'
        )
        self._hand_bridge_stop_requested = False
        self._proc_hand_bridge = self._launch_process(
            cmd, self.dot_hand_bridge, self.btn_hand_bridge_start,
            self.btn_hand_bridge_stop, 'HIGVR→O6 桥接'
        )

    def _on_stop_hand_bridge(self):
        self._hand_bridge_stop_requested = True
        self._stop_process(
            self._proc_hand_bridge, self.dot_hand_bridge,
            self.btn_hand_bridge_start, self.btn_hand_bridge_stop,
            'HIGVR→O6 桥接'
        )

    def _stop_o6_hand_pipeline(self):
        if self._proc_hand_bridge and self._proc_hand_bridge.state() != QProcess.NotRunning:
            self._on_stop_hand_bridge()
        if self._proc_higvr and self._proc_higvr.state() != QProcess.NotRunning:
            self._on_stop_higvr()

    def _on_capture_vr_reference(self):
        if not self._o6_mode:
            self._log_err('请先切换到灵巧手模式')
            return
        if self._proc_vr is None or self._proc_vr.state() == QProcess.NotRunning:
            self._log_err('请先启动 VR 遥操作，再进行 VR参考标定')
            return
        self._log('正在读取左右手柄当前位姿，请保持双手柄自然中位...')
        self._vr_reference_bridge.request_capture(self.ros_domain_id)

    def _on_vr_reference_result(self, success: bool, message: str):
        if success:
            self._log_ok(f'VR参考标定完成：{message}')
        else:
            self._log_err(f'VR参考标定失败：{message}')

    # ── 3. 整机控制 ──────────────────────────────────────────────
    def _on_start_bringup(self):
        # 单独点击“启动整机控制”只启动整机，不自动启动导航。
        self._start_bringup_process('navigation')

    def _bringup_is_running(self) -> bool:
        owned = (
            self._proc_bringup is not None
            and self._proc_bringup.state() != QProcess.NotRunning
        )
        return owned or self._external_bringup_alive()

    def ensure_bringup_for_navigation(self) -> bool:
        """Ensure integrated bringup exists in navigation-compatible mode.

        Clicking “启动导航” starts bringup too when nothing is running.  If
        bringup was already started from this GUI it uses the navigation
        contract (``/rtabmap/cmd_vel_final`` + EKF odom TF).
        """
        if self._bringup_is_running():
            if self._bringup_mode is None:
                info = self._find_external_bringup()
                if info:
                    self._adopt_external_bringup(info)
            if self._bringup_mode == 'navigation':
                self._log('检测到整机控制已启动（导航兼容模式），开始启动导航')
                return True
            self._log_err(
                '检测到整机控制已启动，但不是导航兼容模式；'
                '请先点击“停止整机”，再点击“启动导航”自动启动整机与导航')
            return False
        self._log('检测到整机控制未启动，将先启动整机控制（导航兼容模式）')
        started = self._start_bringup_process('navigation')
        owned = (
            started and self._proc_bringup is not None
            and self._proc_bringup.state() != QProcess.NotRunning
        )
        if owned:
            self._bringup_auto_for_navigation = True
        return started

    def _start_bringup_process(self, mode: str = 'navigation') -> bool:
        if self._deployment_blocks_action('启动整机控制'):
            return False
        if self._proc_bringup and self._proc_bringup.state() != QProcess.NotRunning:
            self._log('整机控制已在运行中')
            return True
        if self._external_bringup_alive():
            self._log('整机控制已在运行中（已接管外部进程）')
            self.dot_bringup.set_state('running')
            self.btn_bringup_start.setEnabled(False)
            self.btn_bringup_stop.setEnabled(True)
            return True
        if self._external_bringup_pgid:
            self._external_bringup_closed()
        control_issue = self._real_control_process_issue(starting=True)
        if control_issue:
            info = None
            if '发现多套整机控制' not in control_issue:
                info = self._find_external_bringup()
            if info:
                self._adopt_external_bringup(info)
                if mode == 'navigation' and self._bringup_mode != 'navigation':
                    self._log_err(
                        '检测到已运行的整机控制不是导航兼容模式；'
                        '请先停止整机控制后再启动导航')
                    return False
                return True
            self._log_err(control_issue)
            self.dot_bringup.set_state('error')
            return False

        if self._motor_maintenance_active():
            self._log_err('整机控制启动已取消：电机管理仍有直接硬件连接，请先断开')
            self.dot_bringup.set_state('error')
            return False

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
            return False

        mode = 'navigation' if mode == 'navigation' else 'vr'
        self._log('=' * 50)
        self._log('启动整机控制...' if mode == 'vr' else
                  '启动整机控制（导航兼容模式）...')

        bringup_launch = (
            'integrated_robot_o6_bringup.launch.py'
            if self._o6_mode else 'integrated_robot_bringup.launch.py'
        )
        nav_args = (
            ' cmd_vel_topic:=/rtabmap/cmd_vel_final enable_odom_tf:=false'
            if mode == 'navigation' else ''
        )
        cmd = (
            f'{self._local_ros_environment_source()} && '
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
            + nav_args
        )

        self._bringup_mode = mode
        self._proc_bringup = self._launch_process(
            cmd, self.dot_bringup, self.btn_bringup_start, self.btn_bringup_stop, '整机控制'
        )
        if self._proc_bringup.state() != QProcess.NotRunning:
            self._update_motor_page_lock()
            self._start_battery_monitor()
            return True
        self._bringup_mode = None
        return False

    def _on_stop_bringup(self):
        self._auto_start_vr_pending = False
        self._bringup_auto_for_navigation = False
        self._stop_o6_hand_pipeline()
        # 先失能底盘（controller_manager 还在），再杀 bringup 进程
        self._log('正在失能底盘...')
        self._deactivate_chassis(then_stop_bringup=True)

    def _deactivate_chassis(self, then_stop_bringup=False):
        """通过 ros2 control 将底盘控制器切为 inactive，停止电机并关闭 CAN"""
        cmd = (
            f'{self._local_ros_environment_source()} && '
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
        if self._external_bringup_pgid:
            self._stop_external_bringup()
            return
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
            if self._external_bringup_alive():
                self._log('正在停止已接管的整机控制...')
                self._deactivate_chassis(then_stop_bringup=True)
                return
            self._finish_combined_workflow()
            return
        proc = self._proc_bringup
        if proc is None or proc.state() == QProcess.NotRunning:
            if self._external_bringup_alive():
                self._log('正在停止已接管的整机控制...')
                self._deactivate_chassis(then_stop_bringup=True)
                return
            self._finish_combined_workflow()
            return
        self._log('正在失能组合启动的底盘...')
        self._deactivate_chassis(then_stop_bringup=True)

    def _on_stop_bringup_vr(self):
        if not self._combined_start_active and not self._combined_preflight_active:
            self._log('整机控制+VR 未在运行')
            return
        self._auto_start_vr_pending = False
        self._combined_stop_pending = True
        self._set_combined_buttons(False, False)
        if self._combined_preflight_active:
            bringup_owned = self._combined_bringup_owned
            self._combined_preflight_active = False
            self._combined_preflight_waiting_status = False
            self._start_sequence_after_can = False
            self._stop_combined_vr_web()
            if bringup_owned:
                self._on_stop_bringup()
            self._finish_combined_workflow()
            return
        if self._combined_vr_owned:
            proc = self._proc_vr
            if proc and proc.state() != QProcess.NotRunning:
                self._stop_process(
                    proc, self.dot_vr, self.btn_vr_start, self.btn_vr_stop,
                    '组合启动的 VR 遥操作'
                )
                return
            self._combined_vr_owned = False
        self._stop_combined_vr_web()
        self._stop_o6_hand_pipeline()
        self._stop_owned_combined_bringup()

    # ── 4. VR 遥操作 ─────────────────────────────────────────────
    def _on_start_vr(self):
        if self._deployment_blocks_action('启动 VR 遥操作'):
            return
        self._auto_start_vr_pending = False
        if self._proc_vr and self._proc_vr.state() != QProcess.NotRunning:
            self._log('VR 遥操作已在运行中')
            return
        control_issue = self._real_control_process_issue()
        action_issue = self._real_action_source_issue() if not control_issue else None
        if control_issue or action_issue:
            self._log_err(control_issue or action_issue)
            return


        if self._motor_maintenance_active():
            self._log_err('VR 遥操作启动已取消：电机管理仍有直接硬件连接，请先断开')
            self.dot_vr.set_state('error')
            return

        self._log('=' * 50)
        self._log('启动 VR 遥操作...')

        vr_chassis = 'true' if self.chk_vr_chassis.isChecked() else 'false'
        robot_type = 'o6' if self._o6_mode else 'gripper'
        vr_cmd_vel_arg = (
            ' cmd_vel_topic:=/rtabmap/cmd_vel_final'
            if self._bringup_mode == 'navigation' else ''
        )
        cmd = (
            f'{self._local_ros_environment_source()} && '
            'export PYTHONPATH="/usr/lib/python3/dist-packages:$PYTHONPATH" && '
            'ros2 launch openarmx_integrated_bringup integrated_vr_teleop.launch.py '
            f'vr_chassis:={vr_chassis} robot_type:={robot_type}'
            + vr_cmd_vel_arg
        )

        self._proc_vr = self._launch_process(
            cmd, self.dot_vr, self.btn_vr_start, self.btn_vr_stop, 'VR 遥操作'
        )
        if self._proc_vr.state() != QProcess.NotRunning and self._o6_mode:
            self._start_o6_hand_pipeline()
        if self._proc_vr.state() != QProcess.NotRunning:
            self._update_motor_page_lock()

    def _on_stop_vr(self):
        self._auto_start_vr_pending = False
        if self._o6_mode:
            self._stop_o6_hand_pipeline()
        self._stop_process(self._proc_vr, self.dot_vr,
                           self.btn_vr_start, self.btn_vr_stop, 'VR 遥操作')


    # ── 4.2 VR 网页服务 ──────────────────────────────────────────
    VR_WEB_PORT = 4443

    def _vr_web_url(self) -> str:
        addresses = []
        try:
            result = subprocess.run(
                ['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'],
                capture_output=True, text=True, timeout=3, check=False,
            )
            for line in result.stdout.splitlines():
                addresses.extend(_simulation_lan_ipv4_addresses(line))
        except (OSError, subprocess.SubprocessError):
            addresses = []
        if not addresses:
            import socket
            try:
                probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                probe.connect(('8.8.8.8', 80))
                addresses = [probe.getsockname()[0]]
                probe.close()
            except OSError:
                addresses = ['127.0.0.1']
        preferred = next(
            (address for address in addresses if address.startswith('192.168.2.')),
            addresses[0],
        )
        return f'https://{preferred}:{self.VR_WEB_PORT}/'

    @staticmethod
    def _vr_web_port_open() -> bool:
        import socket
        try:
            with socket.create_connection(('127.0.0.1', 4443), timeout=0.6):
                return True
        except OSError:
            return False

    def _on_start_vr_web(self):
        if self._proc_vr_web is not None and self._proc_vr_web.state() != QProcess.NotRunning:
            return
        if self._vr_web_port_open():
            # 服务已在运行（本程序或外部启动）：按钮保持灰色，只重新打开网页
            self._vr_web_ready = True
            self._refresh_vr_web_buttons()
            self._log(f'网页服务已在运行：{self._vr_web_url()}')
            self._open_vr_web_page()
            return
        root = Path(_WORKSPACE_DIR).parent / 'MRS_VR'
        script = root / '.runtime' / 'start-webxr.sh'
        if not script.is_file():
            self._log_err(f'网页服务启动脚本不存在：{script}')
            return
        proc = QProcess(self)
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda: self._append_log(bytes(proc.readAllStandardOutput()).decode(errors='replace'))
        )
        proc.finished.connect(self._on_vr_web_finished)
        proc.start('setsid', ['--wait', 'bash', str(script)])
        if not proc.waitForStarted(5000):
            self._log_err('网页服务启动失败')
            proc.deleteLater()
            return
        self._proc_vr_web = proc
        self._vr_web_wait_attempts = 0
        self._vr_web_ready = False
        self._refresh_vr_web_buttons()
        self.btn_vr_web.setText('网页服务启动中…')
        self._log(f'启动网页服务：{self._vr_web_url()}')
        QTimer.singleShot(700, self._wait_vr_web_ready)

    def _wait_vr_web_ready(self):
        if self._vr_web_port_open():
            self._vr_web_ready = True
            self._refresh_vr_web_buttons()
            self._log_ok(f'网页服务已就绪：{self._vr_web_url()}')
            self._open_vr_web_page()
            return
        self._vr_web_wait_attempts += 1
        if self._vr_web_wait_attempts < 20:
            QTimer.singleShot(700, self._wait_vr_web_ready)
            return
        self._log_err('网页服务启动超时，请查看运行诊断日志')
        self._reset_vr_web_state()

    def _on_vr_web_finished(self, code: int, _status):
        proc = self._proc_vr_web
        self._proc_vr_web = None
        self._reset_vr_web_state()
        if proc is not None and code not in (0, 130, -2):
            self._log_err(f'网页服务已退出（退出码 {code}）')

    def _refresh_vr_web_buttons(self):
        """启动/停止按钮外观与“启动 VR / 停止”保持一致。"""
        if not hasattr(self, 'btn_vr_web'):
            return
        proc = self._proc_vr_web
        proc_running = proc is not None and proc.state() != QProcess.NotRunning
        active = self._vr_web_ready or proc_running
        start_btn = self.btn_vr_web
        if active:
            start_btn.setEnabled(False)
            if self._vr_web_ready:
                start_btn.setText('网页服务运行中')
            start_btn.setToolTip('网页服务正在运行；点击“停止网页服务”可关闭')
        else:
            start_btn.setEnabled(True)
            start_btn.setText('启动网页服务')
            start_btn.setToolTip(
                '启动 WebXR 网页服务，并在 VR 头显中打开当前局域网地址'
            )
        stop_btn = getattr(self, 'btn_vr_web_stop', None)
        if stop_btn is not None:
            stop_btn.setEnabled(active)

    def _reset_vr_web_state(self):
        self._vr_web_ready = False
        self._vr_web_wait_attempts = 0
        self._refresh_vr_web_buttons()

    def _on_stop_vr_web(self):
        if not self._vr_web_ready and self._proc_vr_web is None:
            self._log('网页服务未在运行')
            self._reset_vr_web_state()
            return
        self._log('停止网页服务...')
        self._stop_vr_web_service()
        if self._vr_web_port_open():
            self._kill_vr_web_by_port()
        self._reset_vr_web_state()

    def _kill_vr_web_by_port(self):
        """结束占用 VR 网页端口的残留进程（服务不是本程序启动时使用）。"""
        killed = []
        try:
            result = subprocess.run(
                ['fuser', '-n', 'tcp', str(self.VR_WEB_PORT)],
                capture_output=True, text=True, timeout=3, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return killed
        for token in result.stdout.split():
            try:
                pid = int(token)
            except ValueError:
                continue
            if pid <= 0:
                continue
            try:
                os.kill(pid, signal.SIGINT)
                killed.append(pid)
            except (OSError, ProcessLookupError, PermissionError):
                pass
        if killed:
            self._log(f'已结束占用端口 {self.VR_WEB_PORT} 的网页服务进程：{killed}')
        return killed

    def _stop_vr_web_service(self):
        proc = self._proc_vr_web
        self._vr_web_ready = False
        if proc is None or proc.state() == QProcess.NotRunning:
            self._proc_vr_web = None
            self._reset_vr_web_state()
            return
        try:
            pid = proc.processId()
            os.killpg(os.getpgid(pid), signal.SIGINT)
        except (OSError, ProcessLookupError, PermissionError):
            proc.terminate()
        self._proc_vr_web = None
        self._reset_vr_web_state()

    @staticmethod
    def _adb_device_serials() -> list[str]:
        try:
            result = subprocess.run(
                ['adb', 'devices'], capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        serials = []
        for line in result.stdout.splitlines()[1:]:
            if '\tdevice' in line:
                serial = line.split('\t', 1)[0].strip()
                if serial:
                    serials.append(serial)
        return serials

    @staticmethod
    def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
        import socket
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def _headset_adb_candidates(self) -> list[str]:
        """Find likely headset ADB endpoints on the robot Wi-Fi."""
        import concurrent.futures
        candidates = []

        def add(value):
            value = str(value or '').strip()
            if value and value not in candidates:
                candidates.append(value)

        stored = str(self.settings.value('vr/adb_address', '') or '').strip()
        if stored:
            add(stored if ':' in stored else f'{stored}:5555')

        # adb wireless debugging (Android 11+) and Pico services advertise via mDNS.
        for service, default_port in (
            ('_adb-tls-connect._tcp', None),
        ):
            try:
                result = subprocess.run(
                    ['avahi-browse', '-p', '-r', '-t', service],
                    capture_output=True, text=True, timeout=2, check=False,
                )
                output = result.stdout
            except (OSError, subprocess.SubprocessError):
                continue
            for line in output.splitlines():
                fields = line.split(';')
                if len(fields) >= 10 and fields[0] == '=':
                    address = fields[7].strip()
                    port = fields[8].strip() or str(default_port or '')
                    if address and port:
                        add(f'{address}:{port}')

        try:
            result = subprocess.run(
                ['ip', 'neigh'], capture_output=True, text=True, timeout=3, check=False,
            )
            neighbours = [
                line.split()[0] for line in result.stdout.splitlines()
                if line.split() and line.split()[0].startswith('192.168.2.')
            ]
        except (OSError, subprocess.SubprocessError):
            neighbours = []
        if neighbours:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(32, len(neighbours))
            ) as pool:
                flags = pool.map(
                    lambda host: self._port_open(host, 5555, 0.25), neighbours,
                )
                for host, is_open in zip(neighbours, flags):
                    if is_open:
                        add(f'{host}:5555')

        # Last resort: scan the robot Wi-Fi /24 for wireless debugging.
        if not candidates:
            subnet = [f'192.168.2.{index}' for index in range(2, 255)]
            with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
                flags = pool.map(
                    lambda host: self._port_open(host, 5555, 0.2), subnet,
                )
                for host, is_open in zip(subnet, flags):
                    if is_open:
                        add(f'{host}:5555')
        return candidates

    def _open_vr_web_page(self):
        url = self._vr_web_url()
        serials = self._adb_device_serials()
        if not serials:
            candidates = self._headset_adb_candidates()
            for address in candidates:
                self._log(f'尝试连接 VR 头显 ADB：{address}')
                try:
                    subprocess.run(
                        ['adb', 'connect', address],
                        capture_output=True, text=True, timeout=4, check=False,
                    )
                except (OSError, subprocess.SubprocessError):
                    continue
                serials = self._adb_device_serials()
                if serials:
                    break
        if serials:
            serial = next(
                (item for item in serials if item.startswith('192.168.2.')),
                serials[0],
            )
            # 先明确指定 PICO 浏览器；不带包名的 VIEW 可能只被系统接收但不切到浏览器。
            commands = (
                ['adb', '-s', serial, 'shell', 'am', 'start', '-W',
                 '-a', 'android.intent.action.VIEW', '-d', url,
                 '-p', 'com.pico.browser'],
                ['adb', '-s', serial, 'shell', 'am', 'start', '-W',
                 '-a', 'android.intent.action.VIEW', '-d', url],
            )
            last_output = ''
            for command in commands:
                try:
                    result = subprocess.run(
                        command, capture_output=True, text=True, timeout=10, check=False,
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    self._log_err(f'通过 ADB 打开网页失败：{exc}')
                    continue
                output = (result.stdout + result.stderr).strip()
                last_output = output
                lowered = output.lower()
                if result.returncode == 0 and 'status: ok' in lowered and 'error' not in lowered:
                    self._log_ok(f'已在 VR 头显中打开：{url}')
                    return
            detail = f'（{last_output.splitlines()[-1]}）' if last_output else ''
            self._log_err(f'头显 ADB 已连接，但浏览器未能打开网页{detail}；请在头显中手动打开。')
            return
        self._log(
            '未发现 VR 头显 ADB 连接，无法远程打开网页。请先在头显中开启'
            '“设置 → 开发者 → 无线调试/USB 调试”（或用 USB 连接头显），'
            '开启后再次点击此按钮会自动连接并打开页面。'
            f'（网页地址：{url}）'
        )

    # ── 4.1 VR 图传 ──────────────────────────────────────────────
    def _set_video_source_buttons_enabled(self, enabled: bool):
        for button in (
            self.btn_video_head, self.btn_video_left, self.btn_video_right,
            self.btn_video_base,
        ):
            button.setEnabled(enabled)

    def _on_start_video(self):
        if self.runtime_mode == SIM_MODE:
            self._on_start_simulation_video()
            return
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
            'enable_head_video': self._sensor_camera_topic('head'),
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
            simulation = self.runtime_mode == SIM_MODE
            page_name = '传感启动'
            action = '启用' if simulation else '启动'
            message = (
                f'图传启动已取消：请先在“{page_name}”{action}相机，缺少 '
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
        head_config_command = ''
        for name, node_name, topic, port in (
            ('enable_head_video', 'vr_video_head', '/cam_head/color/image', 5600),
            ('enable_left_hand_video', 'vr_video_left', '/cam_left/color/image', 5601),
            ('enable_right_hand_video', 'vr_video_right', '/cam_right/color/image', 5602),
            ('enable_base_video', 'vr_video_base', '/cam_base/color/image', 5603),
        ):
            if selected[name]:
                stereo = name == 'enable_head_video' and self._head_camera_is_stereo()
                if stereo:
                    config_script = Path(_WORKSPACE_DIR).parent / 'MRS_VR' / 'server' / 'head_display.py'
                    head_config_command = (
                        f'MRS_HEAD_LENS_TEXT=$(python3 {shlex.quote(str(config_script))} --ros-args) && '
                        'mapfile -t MRS_HEAD_LENS_ARGS <<< "$MRS_HEAD_LENS_TEXT" && '
                    )
                stereo_args = (
                    '-p compressed_image_topic:=/cam_head/color/image/compressed '
                    '-p prefer_compressed_image:=true '
                    '-p target_fps:=30 -p video_bitrate_kbps:=24000 '
                    '-p output_width:=0 -p output_height:=0 '
                    '-p video_pixel_format:=yuv420p -p keyframe_interval:=15 '
                    '-p encoder_threads:=4 -p packet_pacing_us:=25 '
                    '-p prefer_hardware_encoder:=true '
                    '-p align_output_to_macroblocks:=false '
                    '"${MRS_HEAD_LENS_ARGS[@]}" '
                ) if stereo else ''
                forwarders.append(
                    'ros2 run openarmx_head_vision_h264 vr_video_forwarder '
                    f'--ros-args -r __node:={node_name} '
                    f'-p image_topic:={shlex.quote(topic)} '
                    f'-p udp_port:={port} -p flip_vertical:=false {stereo_args}'
                )
        process_group = '\n'.join(f'  {command} &' for command in forwarders)
        cmd = (
            f'{self._local_ros_environment_source()} && '
            f'{head_config_command}'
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
        if self.runtime_mode == SIM_MODE:
            if self.simulation_video_runner.is_running:
                self._simulation_video_stop_requested = True
                self._append_simulation_sensor_log('正在停止仿真 VR 图传…')
                self.simulation_video_runner.stop()
            else:
                self._append_simulation_sensor_log('仿真 VR 图传未在运行。')
            self._refresh_simulation_video_controls()
            return
        if self._process_running(self._proc_video):
            self._video_stop_requested = True
            self._sensor_log('正在停止 VR 图传...')
        self._stop_process(self._proc_video, self.dot_video,
                           self.btn_video_start, self.btn_video_stop, '图传')

    def _on_start_fast_lio(self):
        if self.runtime_mode == SIM_MODE:
            self._on_start_simulation_localization()
            return
        if self._deployment_blocks_action('启动 FAST-LIO2'):
            return
        if self._process_running(self._proc_fast_lio):
            self._log('FAST-LIO2 已在运行中')
            return
        sensor_issue = self._external_real_sensor_issue('fast_lio')
        if sensor_issue:
            self._sensor_log_err(sensor_issue)
            return
        topics = set(self._topic_snapshot)
        required_topics = {'/livox/lidar', '/livox/imu'}
        missing_topics = sorted(required_topics - topics)
        if missing_topics:
            if self._process_running(self._proc_lidar):
                missing = '、'.join(missing_topics)
                message = (
                    f'FAST-LIO2 未启动：Livox 驱动进程在运行，但未发布 {missing}；'
                    '请查看传感日志中的 Livox 初始化信息，并检查雷达网线、设备 IP 与主机网卡配置。'
                )
            else:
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
        if self.runtime_mode == SIM_MODE:
            self._on_stop_simulation_localization()
            return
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

    def _on_proc_finished(self, code, status, dot, btn_start, btn_stop, label):
        stopped_by_user = (
            (label == '图传' and self._video_stop_requested)
            or (label == '柔电触觉' and self._tactile_stop_requested)
            or (label == '语音控制' and getattr(self, '_voice_stop_requested', False))
            or (label == 'HIGVR 手套' and getattr(self, '_higvr_stop_requested', False))
            or (label == 'HIGVR→O6 桥接' and getattr(self, '_hand_bridge_stop_requested', False))
        )
        if label == '语音控制':
            self._voice_stop_requested = False
            self._proc_voice = None
        if label == '整机控制':
            self._auto_start_vr_pending = False
            self._bringup_mode = None
            self._bringup_auto_for_navigation = False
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
                self._stop_combined_vr_web()
                self._stop_o6_hand_pipeline()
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
            self._reset_tactile_orientation_controls()
            self._tactile_stop_requested = False
            self._camera_preview_bridge.stop()
            self._clear_tactile_previews()
            for control in self.tactile_controls.values():
                control['enabled'].setEnabled(True)
                control['flip_ud'].setEnabled(False)
                control['flip_lr'].setEnabled(False)
                control['display'].setEnabled(control['enabled'].isChecked())
            self._sync_preview_bridge()
            QTimer.singleShot(0, self._refresh_sensor_runtime_statuses)
        elif label == 'HIGVR 手套':
            self._proc_higvr = None
            self._higvr_stop_requested = False
        elif label == 'HIGVR→O6 桥接':
            self._proc_hand_bridge = None
            self._hand_bridge_stop_requested = False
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
        navigation_card = getattr(self, 'navigation_card', None)
        if navigation_card is not None:
            try:
                navigation_card.shutdown()
            except Exception:
                pass
        bridge_proc = getattr(self, '_motion_bridge_proc', None)
        if bridge_proc is not None and bridge_proc.state() != QProcess.NotRunning:
            pid = bridge_proc.processId()
            if pid:
                try:
                    from .pages.navigation_card import _signal_process_tree
                    _signal_process_tree(int(pid), signal.SIGINT)
                except Exception:
                    try:
                        os.killpg(os.getpgid(int(pid)), signal.SIGINT)
                    except Exception:
                        pass
            else:
                bridge_proc.terminate()
            if not bridge_proc.waitForFinished(2000):
                if pid:
                    try:
                        from .pages.navigation_card import _signal_process_tree
                        _signal_process_tree(int(pid), signal.SIGKILL)
                    except Exception:
                        pass
                else:
                    bridge_proc.kill()
        self._tactile_orientation_bridge.stop()
        self._vr_reference_bridge.stop()
        if hasattr(self, 'task_center_refresh_timer'):
            self.task_center_refresh_timer.stop()
        self._preview_display_timer.stop()
        self._sensor_log_flush_timer.stop()
        self._flush_sensor_log()
        self._battery_status_bridge.stop()
        self._battery_timeout_timer.stop()
        self._stop_hil_vr_source()
        self._stop_vr_web_service()
        self._battery_mode_switch_pending = False
        self._stop_battery_status_monitor()
        self._invalidate_inference_publisher_probe()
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
        if self._external_bringup_pgid and self._external_bringup_alive():
            cmd = (
                f'{self._local_ros_environment_source()} && '
                'ros2 control set_controller_state swerve_drive_controller inactive && '
                'ros2 control set_hardware_component_state swerve_drive_system inactive'
            )
            try:
                subprocess.run(['bash', '-c', cmd], timeout=8,
                               env=self._ros_subprocess_environment(),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
            try:
                os.killpg(self._external_bringup_pgid, signal.SIGINT)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if self._proc_bringup and self._proc_bringup.state() != QProcess.NotRunning:
            cmd = (
                f'{self._local_ros_environment_source()} && '
                'ros2 control set_controller_state swerve_drive_controller inactive && '
                'ros2 control set_hardware_component_state swerve_drive_system inactive'
            )
            try:
                subprocess.run(['bash', '-c', cmd], timeout=8,
                               env=self._ros_subprocess_environment(),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        processes = [
            getattr(self, '_proc_voice', None),
            self._training_process,
            self._training_connection_process,
            self._proc_data_management,
            self._proc_data_collection,
            self._proc_battery,
            self._proc_bringup,
            self._proc_vr,
            self._proc_hand_bridge,
            self._proc_higvr,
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


    def showEvent(self, event):
        super().showEvent(event)
        self._sync_battery_subscription()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 1100
        if getattr(self, '_battery_state_compact', None) != compact:
            self._battery_state_compact = compact
            if hasattr(self, 'battery_state_text') and hasattr(self, 'theme_manager'):
                self._update_battery_display()

    def _sync_battery_subscription(self, *, restart: bool = False):
        if restart or self.runtime_mode != 'real' or not self.isVisible():
            if self._battery_subscription_running:
                self._battery_status_bridge.stop()
                self._battery_subscription_running = False
            self._battery_timeout_timer.stop()
            self._battery_level = None
            self._battery_power_status = None
            self._battery_last_reading_at = None
            self._update_battery_display()
        if self.runtime_mode != 'real':
            self._battery_mode_switch_pending = False
            self._refresh_battery_mode_button()
            self._stop_battery_status_monitor()
        if self.runtime_mode == 'real' and self.isVisible() and not self._battery_subscription_running:
            self._battery_status_bridge.start()
            self._battery_subscription_running = True
            self._battery_timeout_timer.start()
            QTimer.singleShot(0, self._start_battery_status_monitor)


    def _refresh_battery_mode_button(self):
        if not hasattr(self, 'btn_battery_mode'):
            return
        self.btn_battery_mode.setEnabled(not self._battery_mode_switch_pending)
        if self._battery_mode_switch_pending:
            self.btn_battery_mode.setText('切换中')
            self.btn_battery_mode.setToolTip('正在停止旧电池节点并启动新模式')
        elif self._battery_bus_mode == 'active':
            self.btn_battery_mode.setText('active')
            self.btn_battery_mode.setToolTip('主动读取（仅独立电池总线使用）；点击切换到 controller')
        elif self._battery_bus_mode == 'passive':
            self.btn_battery_mode.setText('passive')
            self.btn_battery_mode.setToolTip('只读监听（不主动读取，空闲时可能没有电量）；点击切换到 active')
        else:
            self.btn_battery_mode.setText('controller')
            self.btn_battery_mode.setToolTip('正常模式：主动读取电量，并与中控/充电器共享总线；点击切换到 passive')

    def _set_battery_bus_mode(self, mode: str, reason: str = ''):
        if mode == self._battery_bus_mode or self._battery_mode_switch_pending:
            return
        if self.runtime_mode != 'real':
            return
        self._battery_bus_mode = mode
        self._battery_last_mode_switch_at = time.monotonic()
        self._battery_level = None
        self._battery_power_status = None
        self._battery_last_reading_at = None
        self._update_battery_display()
        self._log(f'电池通信切换为 {mode} 模式' + (f'（{reason}）' if reason else ''))
        self._restart_battery_monitor()

    def _restart_battery_monitor(self):
        """Stop any battery reader (owned or orphaned) and relaunch in the current mode."""
        self._battery_mode_switch_pending = True
        self._refresh_battery_mode_button()
        if self._battery_monitor_owned and self._process_running(self._proc_battery):
            self._stop_battery_status_monitor()
        try:
            subprocess.run(
                ['pkill', '-f', 'openarmx_battery_monitor/auto_pack_overlay.launch.py'],
                capture_output=True, timeout=3, check=False,
            )
            subprocess.run(
                ['pkill', '-f', 'jd_battery_master_dual_node'],
                capture_output=True, timeout=3, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        self._battery_monitor_owned = False
        self._proc_battery = None
        QTimer.singleShot(1500, self._finish_battery_mode_switch)

    def _finish_battery_mode_switch(self):
        self._battery_mode_switch_pending = False
        self._refresh_battery_mode_button()
        self._start_battery_status_monitor(switching=True)

    def _auto_manage_battery_mode(self):
        """Passive first; fall back to active only when idle and no frames."""
        if self.runtime_mode != 'real' or not self._battery_monitor_owned:
            return
        if self._battery_mode_switch_pending:
            return
        now = time.monotonic()
        if now < self._battery_manual_mode_until:
            return
        if now - self._battery_last_mode_switch_at < 20.0:
            return
        controller_running = self._process_running(getattr(self, '_proc_bringup', None))
        status = self._battery_power_status
        level = self._battery_level
        if controller_running and self._battery_bus_mode != 'passive':
            self._set_battery_bus_mode('passive', '整机控制已启动')
            return
        # 只在充电或整机控制时强制 passive；是否主动读取由用户按钮决定
        if self._battery_bus_mode == 'active' and status in (1, 4):
            self._set_battery_bus_mode('passive', '检测到充电，改为被动监听')

    def _switch_battery_bus_mode(self):
        if self._battery_mode_switch_pending or self.runtime_mode != 'real':
            return
        if self._process_running(self._proc_battery) and not self._battery_monitor_owned:
            self._log_err('电池节点由其他流程启动，无法从标题栏切换模式')
            return
        if not self._battery_monitor_owned and self._real_topic_has_publisher('/battery_state'):
            self._log_err('检测到外部电池节点，请先停止该节点再切换模式')
            return
        order = ('controller', 'passive', 'active')
        try:
            index = order.index(self._battery_bus_mode)
        except ValueError:
            index = 0
        next_mode = order[(index + 1) % len(order)]
        self._battery_manual_mode_until = time.monotonic() + 600.0
        self._set_battery_bus_mode(next_mode, '手动切换')

    def _on_battery_monitor_process_finished(self, proc):
        if proc is not self._proc_battery:
            return
        self._battery_monitor_owned = False
        if self._battery_mode_switch_pending:
            self._battery_mode_switch_pending = False
            self._refresh_battery_mode_button()
            QTimer.singleShot(300, lambda: self._start_battery_status_monitor(switching=True))

    def _battery_node_running_externally(self) -> bool:
        """检测其他流程启动的电池节点，避免两个进程抢同一个串口。"""
        if self._process_running(self._proc_battery):
            return False
        try:
            result = subprocess.run(
                ['pgrep', '-f', '[j]d_battery_master_dual_node'],
                capture_output=True, text=True, timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return bool(result.stdout.strip())

    def _append_battery_log(self, text: str):
        """电池串口冲突时节点每 3 秒刷一行，做限流避免淹没运行诊断。"""
        if not text:
            return
        if 'already owned by another battery process' in text:
            now = time.monotonic()
            if now - getattr(self, '_battery_busy_log_at', 0.0) < 30.0:
                return
            self._battery_busy_log_at = now
        self._append_log(text)

    def _start_battery_status_monitor(self, *, switching: bool = False):
        """Launch the real robot's battery reader when none is publishing."""
        if os.environ.get('MRS_ROBOT_LOCAL_DEV') == '1':
            return
        if self.runtime_mode != 'real' or not self.isVisible():
            return
        if self._process_running(self._proc_battery):
            return
        if not (Path(_WORKSPACE_DIR) / 'install' / 'setup.bash').is_file():
            return
        if not switching and self._real_topic_has_publisher('/battery_state'):
            return
        if not switching and self._battery_node_running_externally():
            now = time.monotonic()
            if now - getattr(self, '_battery_external_notice_at', 0.0) > 60.0:
                self._battery_external_notice_at = now
                self._log(
                    '检测到已有电池读取节点，复用其 /battery_state；'
                    '若电量无数据，请重启整机控制或点击标题栏电池模式')
            return
        serial_port = self.settings.value(
            BATTERY_SERIAL_PORT_SETTING_KEY, '/dev/ttyACM0', type=str,
        ).strip() or '/dev/ttyACM0'
        command = (
            f'{self._local_ros_environment_source()} && '
            'ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py '
            f'start_rviz:=false bus_mode:={self._battery_bus_mode} poll_hz:=2.0 '
            f'serial_port:={shlex.quote(serial_port)} '
            'fix_serial_permission:=false'
        )
        proc = QProcess(self)
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.readyReadStandardOutput.connect(
            lambda: self._append_battery_log(
                bytes(proc.readAllStandardOutput()).decode(errors='replace'))
        )
        proc.readyReadStandardError.connect(
            lambda: self._append_battery_log(
                bytes(proc.readAllStandardError()).decode(errors='replace'))
        )
        proc.finished.connect(self._on_battery_finished)
        proc.finished.connect(lambda *_: self._on_battery_monitor_process_finished(proc))
        proc.start('setsid', ['--wait', 'bash', '-c', command])
        if not proc.waitForStarted(5000):
            self._log_err('电池监控启动失败，电量暂不可用')
            proc.deleteLater()
            return
        self._proc_battery = proc
        self._battery_monitor_owned = True


    def _stop_battery_status_monitor(self):
        if not self._battery_monitor_owned:
            return
        if not self._process_running(self._proc_battery):
            self._battery_monitor_owned = False
            return
        proc = self._proc_battery
        self._battery_monitor_owned = False
        pid = proc.processId()
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (OSError, ProcessLookupError, PermissionError):
            proc.terminate()


    def _on_battery_reading(self, generation: int, reading):
        if generation != self._battery_status_bridge.generation or self.runtime_mode != 'real':
            return
        level, status = reading if isinstance(reading, tuple) else (reading, None)
        self._battery_level = level
        self._battery_power_status = status if level is not None else None
        self._battery_last_reading_at = time.monotonic() if level is not None else None
        if status in (1, 4):
            self._battery_last_charging_at = time.monotonic()
        self._update_battery_display()
        self._maybe_warn_low_battery(level)

    def _maybe_warn_low_battery(self, level):
        """Pop a non-blocking reminder when the robot battery is at or below 10%."""
        if level is None:
            return
        if level <= 10 and not self._low_battery_warned:
            self._low_battery_warned = True
            try:
                self._log_err(f'[电量] 机器人电量仅剩 {level}%，请立即充电。')
            except Exception:
                pass
            dialog = QDialog(self)
            dialog.setWindowTitle('电量不足')
            dialog.setWindowModality(Qt.NonModal)
            dialog.setAttribute(Qt.WA_DeleteOnClose, True)
            dialog.setAutoFillBackground(True)
            palette = dialog.palette()
            palette.setColor(QPalette.Window, QColor('#ffffff'))
            palette.setColor(QPalette.WindowText, QColor('#1f2937'))
            dialog.setPalette(palette)
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(24, 20, 24, 16)
            layout.setSpacing(12)
            title = QLabel(f'机器人电量仅剩 {level}%！')
            title.setStyleSheet('color: #c0392b; font-size: 18px; font-weight: 700;')
            title.setWordWrap(True)
            body = QLabel(
                '请立即连接充电器，避免突然断电导致机器人关机、任务中断或数据丢失。'
            )
            body.setStyleSheet('color: #1f2937; font-size: 13px;')
            body.setWordWrap(True)
            ok_button = QPushButton('知道了')
            ok_button.setMinimumWidth(96)
            ok_button.clicked.connect(dialog.accept)
            button_row = QHBoxLayout()
            button_row.addStretch(1)
            button_row.addWidget(ok_button)
            layout.addWidget(title)
            layout.addWidget(body)
            layout.addLayout(button_row)
            dialog.resize(560, 200)
            dialog.finished.connect(lambda _=0: setattr(self, '_low_battery_popup', None))
            self._low_battery_popup = dialog
            dialog.show()
            screen = self.screen()
            if screen is not None:
                dialog.move(screen.availableGeometry().center() - dialog.rect().center())
            dialog.raise_()
            dialog.activateWindow()
        elif level > 15:
            self._low_battery_warned = False

    def _check_battery_timeout(self):
        try:
            self._auto_manage_battery_mode()
        except Exception:
            pass
        try:
            now = time.monotonic()
            if (
                self.runtime_mode == 'real'
                and self.isVisible()
                and not self._battery_monitor_owned
                and not self._process_running(self._proc_battery)
                and now - self._battery_last_start_attempt > 5.0
                and not self._real_topic_has_publisher('/battery_state')
            ):
                self._battery_last_start_attempt = now
                self._start_battery_status_monitor()
        except Exception:
            pass
        if (self._battery_last_reading_at is not None
                and time.monotonic() - self._battery_last_reading_at > 5.0):
            self._battery_level = None
            self._battery_power_status = None
            self._battery_last_reading_at = None
            self._update_battery_display()

    def _update_battery_display(self):
        if not hasattr(self, 'battery_text'):
            return
        level = self._battery_level
        if level is None:
            text_color = '#8b9aab' if self.theme_manager.current_theme == 'day' else '#9eacc0'
            icon_color = text_color
            self.battery_text.setText('--%')
            self.battery_state_text.setText('无数据')
            self.battery_status.setToolTip('等待 /battery_state 电量数据')
        else:
            is_day = self.theme_manager.current_theme == 'day'
            text_color = '#16836e' if is_day else '#70dca5'
            icon_color = (
                ('#c53c3c' if is_day else '#ff7777') if level <= 10 else
                ('#bd6f00' if is_day else '#ffbb55') if level <= 20 else
                text_color
            )
            self.battery_text.setText(f'{level}%')
            power_label = _battery_power_label(self._battery_power_status)
            self.battery_state_text.setText(power_label)
            self.battery_status.setToolTip(f'机器人电量：{level}%；{power_label}（/battery_state）')
        self.battery_text.setStyleSheet(f'color: {text_color}; font-size: 14px; font-weight: 700;')
        self.battery_state_text.setStyleSheet(
            f'color: {text_color if level is not None else icon_color}; font-size: 10px;'
        )
        pixmap = QPixmap(28, 18)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(28 / 23, 18 / 15)
        pen = QPen(QColor(icon_color))
        pen.setWidthF(1.3)
        painter.setPen(pen)
        painter.drawRoundedRect(QRectF(1, 2, 18, 11), 2, 2)
        painter.fillRect(20, 5, 2, 5, QColor(icon_color))
        if level is not None:
            painter.fillRect(3, 4, round(14 * level / 100), 7, QColor(icon_color))
        painter.end()
        self.battery_icon.setPixmap(pixmap)

    # ── 接管外部整机控制 ────────────────────────────────────────
    def _external_bringup_alive(self) -> bool:
        pgid = self._external_bringup_pgid
        if not pgid:
            return False
        try:
            os.killpg(pgid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def _find_external_bringup(self):
        """Return the single running bringup process, if the GUI lost it."""
        try:
            processes = subprocess.run(
                ['ps', '-ewwo', 'pid=,args='], capture_output=True,
                text=True, timeout=3, check=True,
            ).stdout.splitlines()
        except (OSError, subprocess.SubprocessError) as exc:
            self._log_err(f'检查已有整机控制失败：{exc}')
            return None
        launches = []
        for line in processes:
            line = line.strip()
            if 'ros2 launch' in line and (
                'integrated_robot_bringup.launch.py' in line
                or 'integrated_robot_o6_bringup.launch.py' in line
            ):
                launches.append(line)
        if len(launches) != 1:
            if len(launches) > 1:
                self._log_err(f'发现 {len(launches)} 套整机控制，未自动接管')
            return None
        match = re.match(r'^(\d+)\s+(.*)$', launches[0])
        if not match:
            return None
        pid = int(match.group(1))
        try:
            pgid = os.getpgid(pid)
        except OSError:
            return None
        return {'pid': pid, 'pgid': pgid, 'line': match.group(2)}

    def _adopt_external_bringup_on_start(self):
        proc = self._proc_bringup
        if proc is not None and proc.state() != QProcess.NotRunning:
            return
        if self._external_bringup_alive():
            return
        threading.Thread(target=self._adopt_external_bringup_worker, daemon=True).start()

    def _adopt_external_bringup_worker(self):
        info = self._find_external_bringup()
        if info:
            self._call_ui(lambda: self._adopt_external_bringup(info))

    def _adopt_external_bringup(self, info: dict):
        self._external_bringup_pid = info['pid']
        self._external_bringup_pgid = info['pgid']
        line = str(info.get('line') or '')
        nav_compatible = (
            'cmd_vel_topic:=/rtabmap/cmd_vel_final' in line
            and 'enable_odom_tf:=false' in line
        )
        self._bringup_mode = 'navigation' if nav_compatible else 'vr'
        self._log_ok(
            f'已接管已在运行的整机控制（PID {info["pid"]}，'
            f'{"导航兼容模式" if nav_compatible else "常规/VR 模式"}）；'
            '点击“停止整机”会结束该进程'
        )
        self.dot_bringup.set_state('running')
        self.btn_bringup_start.setEnabled(False)
        self.btn_bringup_stop.setEnabled(True)
        self._external_bringup_watch.start()
        self._update_motor_page_lock()

    def _check_external_bringup(self):
        if not self._external_bringup_pgid:
            self._external_bringup_watch.stop()
            return
        if self._external_bringup_alive():
            return
        self._external_bringup_closed()

    def _external_bringup_closed(self):
        pid = self._external_bringup_pid
        self._external_bringup_pid = None
        self._external_bringup_pgid = None
        self._bringup_mode = None
        self._bringup_auto_for_navigation = False
        self._external_bringup_watch.stop()
        if pid is not None:
            self._log(f'整机控制进程已退出（PID {pid}）')
        proc = self._proc_bringup
        if proc is None or proc.state() == QProcess.NotRunning:
            self.dot_bringup.set_state('idle')
            self.btn_bringup_start.setEnabled(True)
            self.btn_bringup_stop.setEnabled(False)
            self._update_motor_page_lock()
        if self._combined_stop_pending:
            self._finish_combined_workflow()

    def _stop_external_bringup(self):
        pgid = self._external_bringup_pgid
        if not pgid or not self._external_bringup_alive():
            self._external_bringup_closed()
            return
        self._log('正在停止已接管的整机控制...')
        try:
            os.killpg(pgid, signal.SIGINT)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        QTimer.singleShot(
            FORCE_STOP_TIMEOUT_MS,
            lambda: self._force_kill_external_bringup(pgid),
        )

    def _force_kill_external_bringup(self, pgid: int):
        if self._external_bringup_pgid != pgid:
            return
        if not self._external_bringup_alive():
            return
        self._log('整机控制未响应 SIGINT，强制终止进程组')
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _real_runtime_snapshot(self):
        """Inspect OS processes and the live ROS graph, including external launches."""
        try:
            processes = subprocess.run(
                ['ps', '-ewwo', 'pid=,args='], capture_output=True,
                text=True, timeout=3, check=True,
            ).stdout.splitlines()
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f'无法检查系统进程：{exc}') from exc
        command = (
            f'{self._local_ros_environment_source()} && ros2 node list'
        )
        try:
            result = subprocess.run(
                ['bash', '-lc', command], env=self._ros_subprocess_environment(),
                capture_output=True, text=True, timeout=4,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'无法检查 ROS 节点：{exc}') from exc
        if result.returncode != 0:
            raise RuntimeError(f'无法检查 ROS 节点：{result.stderr.strip()}')
        return processes, result.stdout.splitlines(), self._ros_topics()

    def _real_topic_has_publisher(self, topic: str) -> bool:
        command = (
            f'{self._local_ros_environment_source()} && '
            f'ros2 topic info -v {shlex.quote(topic)}'
        )
        try:
            result = subprocess.run(
                ['bash', '-lc', command], env=self._ros_subprocess_environment(),
                capture_output=True, text=True, timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        match = re.search(r'Publisher count:\s*(\d+)', result.stdout)
        return result.returncode == 0 and bool(match) and int(match.group(1)) > 0

    def _real_control_process_issue(self, *, starting=False, require_existing=False):
        try:
            processes, nodes, topics = self._real_runtime_snapshot()
        except RuntimeError as exc:
            return str(exc)
        controllers = [line.strip() for line in processes if 'ros2_control_node' in line]
        launches = [
            line.strip() for line in processes
            if 'ros2 launch' in line and (
                'integrated_robot_bringup.launch.py' in line
                or 'integrated_robot_o6_bringup.launch.py' in line
                or 'wholebody_vla_record.launch.py' in line
            )
        ]
        managers = [node.strip() for node in nodes if 'controller_manager' in node]
        joint_publisher = '/joint_states' in topics and self._real_topic_has_publisher('/joint_states')
        details = '\n'.join(controllers + launches + [f'ROS 节点 {node}' for node in managers])
        if len(controllers) > 1 or len(managers) > 1:
            return f'发现多套整机控制，已阻止启动：\n{details}'
        if starting and (controllers or launches or managers or joint_publisher):
            return f'系统中已有整机控制，已阻止重复启动：\n{details or "/joint_states 有发布者"}'
        if require_existing and not (controllers or launches or managers):
            return '未发现整机控制进程或 controller_manager 节点。'
        return None

    def _real_action_source_issue(self):
        try:
            processes, nodes, _topics = self._real_runtime_snapshot()
        except RuntimeError as exc:
            return str(exc)
        patterns = (
            'lerobot_record_openflex.py',
            'integrated_vr_teleop.launch.py',
            'wholebody_vr_teleop.launch.py',
        )
        matches = [
            line.strip() for line in processes
            if any(pattern in line for pattern in patterns)
            and 'teleop_params_intervention.yaml' not in line
        ]
        vr_nodes = [
            node.strip() for node in nodes
            if 'vr_teleop' in node.lower()
            and 'openarmx_teleop_vr' not in node.lower()
        ]
        if matches or vr_nodes:
            return '已有真机动作来源，已阻止同时控制机器人：\n' + '\n'.join(
                matches + [f'ROS 节点 {node}' for node in vr_nodes]
            )
        return None

    def _external_real_sensor_issue(self, kind: str):
        patterns = {
            'camera': ('realsense2_camera', 'rs_camera.launch', 'rs_launch.py'),
            'lidar': ('livox_ros_driver2', 'msg_MID360_launch.py'),
            'fast_lio': ('fastlio2', 'fast_livo', 'swerve_lio.launch.py'),
            'tactile': ('openflex_tactile_driver', 'tactile_4pad'),
        }
        sensor_topics = {
            'camera': tuple(control['topic'] for control in self.camera_controls.values()),
            'lidar': ('/livox/lidar', '/livox/imu'),
            'fast_lio': ('/fastlio2/lio_odom',),
            'tactile': tuple(control['topic'] for control in self.tactile_controls.values()),
        }
        try:
            processes, nodes, topics = self._real_runtime_snapshot()
        except RuntimeError as exc:
            return str(exc)
        process_patterns = (
            ('/lib/openflex_tactile_driver/tactile_node',
             'ros2 launch openflex_tactile_driver tactile.launch.py')
            if kind == 'tactile' else patterns[kind]
        )
        matches = [line.strip() for line in processes if any(pattern in line for pattern in process_patterns)]
        node_matches = [node.strip() for node in nodes if any(pattern in node for pattern in patterns[kind])]
        published = [topic for topic in sensor_topics[kind] if topic in topics and self._real_topic_has_publisher(topic)]
        if matches or node_matches or published:
            details = '\n'.join(matches + [f'ROS 节点 {node}' for node in node_matches] +
                                [f'已发布 {topic}' for topic in published])
            return f'系统中已有 {kind} 传感器任务，已阻止重复启动：\n{details}'
        return None

    def _real_inference_publishers_issue(self, requirements):
        needed = {'/joint_states'}
        needed.update(self.camera_controls[key]['topic'] for key in requirements['cameras'])
        needed.update(self.tactile_controls[key]['topic'] for key in requirements['tactile'])
        if requirements['lidar']:
            needed.update({'/livox/lidar', '/livox/imu', '/fastlio2/lio_odom'})
        topics = self._ros_topics()
        missing = sorted(
            topic for topic in needed
            if topic not in topics or not self._real_topic_has_publisher(topic)
        )
        if missing:
            return '所需 ROS 话题没有实际发布者：' + '、'.join(missing)
        return None

    def _invalidate_inference_publisher_probe(self):
        """Discard callbacks from an earlier checkpoint or sensor preparation."""
        self._inference_publisher_generation += 1
        self._inference_publisher_probe_active = False
        self._inference_publisher_ready = False
        self._inference_publisher_issue = None

    def _queue_inference_publisher_probe(self):
        """Retry publisher discovery off the GUI thread on each ROS snapshot."""
        if (
            self.runtime_mode != 'real'
            or not self._inference_publisher_probe_active
            or self._inference_sensor_prepare_active
            or not self._inference_sensor_requirements
            or self._inference_publisher_probe_busy
        ):
            return
        generation = self._inference_publisher_generation
        requirements = self._inference_sensor_requirements
        self._inference_publisher_probe_busy = True

        def probe():
            try:
                issue = self._real_inference_publishers_issue(requirements)
            except Exception as exc:
                issue = f'ROS 发布者检查失败：{exc}'
            try:
                self._call_ui(
                    lambda: self._finish_inference_publisher_probe(generation, issue)
                )
            except RuntimeError:
                pass  # The window was closed while the probe was running.

        threading.Thread(target=probe, name='openflex-inference-publisher-probe',
                         daemon=True).start()

    def _finish_inference_publisher_probe(self, generation: int, issue: str | None):
        self._inference_publisher_probe_busy = False
        if (
            generation != self._inference_publisher_generation
            or not self._inference_publisher_probe_active
            or self.runtime_mode != 'real'
        ):
            return
        self._inference_publisher_issue = issue
        self._inference_publisher_ready = issue is None
        self._refresh_simulation_task_buttons()
        if issue:
            self.inference_sensor_status.setText(issue)

    def _on_inference_fps_changed(self, _value: int):
        if self.runtime_mode != 'real' or not self._inference_sensor_requirements:
            return
        self._inference_sensor_requirements = None
        self._inference_sensor_ready = False
        self._invalidate_inference_publisher_probe()
        self._inference_sensor_prepare_active = False
        self.inference_sensor_prepare_button.setEnabled(True)
        self.inference_sensor_status.setText('帧率已改变，请重新点击“启动所需传感器”以核对配置。')
        self._refresh_simulation_task_buttons()

    def _flush_preview_frames(self):
        if self.page_stack.currentIndex() != PAGE_SENSORS:
            return
        for (kind, key), image in self._camera_preview_bridge.take_frames().items():
            if kind == 'camera':
                self._on_camera_preview_frame(key, image)
            else:
                self._on_tactile_preview_frame(key, image)

    def _queue_sensor_log(self, text: str):
        self._sensor_log_pending.extend(text.splitlines())
        if not self._sensor_log_flush_timer.isActive():
            self._sensor_log_flush_timer.start()

    def _flush_sensor_log(self):
        if not self._sensor_log_pending:
            self._sensor_log_flush_timer.stop()
            return
        lines = list(self._sensor_log_pending)
        self._sensor_log_pending.clear()
        self._append_sensor_log('<p>' + '</p><p>'.join(html.escape(line) for line in lines) + '</p>')



def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
