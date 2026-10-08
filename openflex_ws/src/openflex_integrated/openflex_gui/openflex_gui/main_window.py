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
    QDialog, QDialogButtonBox, QFormLayout, QListWidget, QListWidgetItem,
    QProgressBar, QAbstractSpinBox, QDoubleSpinBox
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
SIMULATION_BACKEND_SETTING_KEY = 'simulation/backend'
ISAACSIM_BACKEND = 'isaacsim'
ARENA_BACKEND = 'arena'
SIMULATION_BACKENDS = frozenset({ISAACSIM_BACKEND, ARENA_BACKEND})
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


class SimulationMachineConfigDialog(QDialog):
    """Edit the stable software/connection environment for one YAML machine profile."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('simulationMachineConfigDialog')
        self.setWindowTitle('机器配置')
        self.setMinimumWidth(620)
        root = QVBoxLayout(self)
        self.profile_title = QLabel()
        self.profile_title.setObjectName('simulationMachineConfigTitle')
        self.profile_title.setStyleSheet('font-weight: 700; font-size: 15px;')
        root.addWidget(self.profile_title)

        connection_group = QGroupBox('连接信息')
        connection_form = QFormLayout(connection_group)
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName('simulationMachineName')
        self.host_edit = QLineEdit()
        self.host_edit.setObjectName('simulationHost')
        self.user_edit = QLineEdit()
        self.user_edit.setObjectName('simulationUser')
        self.port_spin = QSpinBox()
        self.port_spin.setObjectName('simulationPort')
        self.port_spin.setRange(1, 65535)
        self.key_edit = QLineEdit()
        self.key_edit.setObjectName('simulationKeyPath')
        self.key_edit.setPlaceholderText('可留空，使用启动端 ssh-agent')
        connection_form.addRow('显示名称', self.name_edit)
        connection_form.addRow('主机地址', self.host_edit)
        connection_form.addRow('SSH 用户', self.user_edit)
        connection_form.addRow('SSH 端口', self.port_spin)
        connection_form.addRow('启动端私钥路径（可选）', self.key_edit)
        root.addWidget(connection_group)

        environment_group = QGroupBox('软件与运行环境')
        environment_form = QFormLayout(environment_group)
        self.ros_setup_edit = QLineEdit()
        self.ros_setup_edit.setObjectName('simulationRosSetup')
        self.isaac_ros2_utils_setup_edit = QLineEdit()
        self.isaac_ros2_utils_setup_edit.setObjectName('simulationIsaacRos2UtilsSetup')
        self.isaac_ros2_utils_setup_edit.setPlaceholderText('可留空；需要 isaac_ros2_scripts 时填写其工作区 setup.bash')
        self.underlay_edit = QLineEdit()
        self.underlay_edit.setObjectName('simulationUnderlaySetup')
        self.repo_edit = QLineEdit()
        self.repo_edit.setObjectName('simulationRepoRoot')
        self.isaac_edit = QLineEdit()
        self.isaac_edit.setObjectName('simulationIsaacPath')
        self.vla_workspace_edit = QLineEdit()
        self.vla_workspace_edit.setObjectName('simulationVlaWorkspace')
        self.lerobot_python_edit = QLineEdit()
        self.lerobot_python_edit.setObjectName('simulationLeRobotPython')
        self.lerobot_pythonpath_edit = QLineEdit()
        self.lerobot_pythonpath_edit.setObjectName('simulationLeRobotPythonpath')
        self.display_edit = QLineEdit()
        self.display_edit.setObjectName('simulationDisplay')
        for label, widget in (
            ('ROS 2 setup.bash', self.ros_setup_edit),
            ('Isaac ROS 工具 underlay（可选）', self.isaac_ros2_utils_setup_edit),
            ('OpenFleX underlay', self.underlay_edit),
            ('Isaac 仿真仓库', self.repo_edit),
            ('Isaac Sim 安装目录', self.isaac_edit),
            ('VLA / LeRobot 工作区', self.vla_workspace_edit),
            ('LeRobot Python', self.lerobot_python_edit),
            ('LeRobot Python 扩展路径', self.lerobot_pythonpath_edit),
            ('DISPLAY', self.display_edit),
        ):
            environment_form.addRow(label, widget)
        root.addWidget(environment_group)
        self.arena_environment_group = QGroupBox('统一仿真运行与数据路径')
        self.arena_environment_group.setObjectName('arenaMachineEnvironment')
        arena_form = QFormLayout(self.arena_environment_group)
        self.arena_repo_edit = QLineEdit()
        self.arena_repo_edit.setObjectName('arenaRepoRoot')
        self.arena_python_edit = QLineEdit()
        self.arena_python_edit.setObjectName('arenaPythonPath')
        self.arena_client_address_edit = QLineEdit()
        self.arena_client_address_edit.setObjectName('arenaClientAddress')
        self.arena_client_address_edit.setPlaceholderText('本机可被仿真机访问的私网地址，例如 100.100.2.81')
        self.arena_hdf5_root_edit = QLineEdit()
        self.arena_hdf5_root_edit.setObjectName('arenaHdf5Root')
        self.arena_hdf5_root_edit.setPlaceholderText('仿真机上的 HDF5 保存目录，例如 /data/arena/hdf5')
        arena_form.addRow('仿真仓库目录', self.arena_repo_edit)
        arena_form.addRow('Isaac Lab Python', self.arena_python_edit)
        arena_form.addRow('仿真客户端回连地址', self.arena_client_address_edit)
        arena_form.addRow('原始 Episode 根目录', self.arena_hdf5_root_edit)
        # New names point to the same widgets. Legacy attributes stay alive for
        # migration and diagnostic commands that still reference Arena names.
        self.isaac_lab_python_edit = self.arena_python_edit
        self.episode_root_edit = self.arena_hdf5_root_edit
        self.sim_client_address_edit = self.arena_client_address_edit
        root.addWidget(self.arena_environment_group)

        hint = QLabel(
            '这些稳定环境值保存在当前机器 YAML 中；远程路径填写目标机器上的绝对路径。'
            'Arena 旧字段仅作为兼容别名，正式采集由 Isaac Lab 单入口管理。'
        )
        hint.setWordWrap(True)
        hint.setStyleSheet('color: #708096;')
        root.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._profile_id = 'local'
        self._local = True

    def set_profile(self, profile: dict):
        self._profile_id = str(profile['id'])
        self._local = bool(profile['local'])
        self.setWindowTitle(f"机器配置 · {profile['name']}")
        self.profile_title.setText(f"{profile['name']}  ·  {self._profile_id}")
        self.name_edit.setText(str(profile['name']))
        self.host_edit.setText(str(profile.get('host', '')))
        self.user_edit.setText(str(profile.get('user', '')))
        self.port_spin.setValue(MainWindow._bounded_int(profile.get('port', 22), 22, 1, 65535))
        self.key_edit.setText(str(profile.get('key_path', '')))
        self.ros_setup_edit.setText(str(profile.get('ros_setup', '')))
        self.isaac_ros2_utils_setup_edit.setText(
            str(profile.get('isaac_ros2_utils_setup', ''))
        )
        self.underlay_edit.setText(str(profile.get('underlay_setup', '')))
        self.repo_edit.setText(str(profile.get('repo_root', '')))
        self.isaac_edit.setText(str(profile.get('isaac_path', '')))
        self.vla_workspace_edit.setText(str(profile.get('vla_workspace', '')))
        self.lerobot_python_edit.setText(str(profile.get('lerobot_python', '')))
        self.lerobot_pythonpath_edit.setText(str(profile.get('lerobot_pythonpath', '')))
        self.display_edit.setText(str(profile.get('display', ':0')))
        self.arena_repo_edit.setText(
            str(profile.get('repo_root', '') or profile.get('arena_repo_root', ''))
        )
        self.arena_python_edit.setText(
            str(profile.get('isaac_lab_python', '') or profile.get('arena_python_path', ''))
        )
        self.arena_client_address_edit.setText(
            str(profile.get('sim_client_address', '') or profile.get('arena_client_address', ''))
        )
        self.arena_hdf5_root_edit.setText(
            str(profile.get('episode_root', '') or profile.get('arena_hdf5_root', ''))
        )
        for widget in (self.host_edit, self.user_edit, self.port_spin, self.key_edit):
            widget.setEnabled(not self._local)
        self.arena_environment_group.setVisible(True)

    def profile(self, base: dict) -> dict:
        updated = dict(base)
        updated.update({
            'id': self._profile_id,
            'name': self.name_edit.text().strip(),
            'local': self._local,
            'host': self.host_edit.text().strip(),
            'user': self.user_edit.text().strip(),
            'port': self.port_spin.value(),
            'key_path': os.path.expanduser(self.key_edit.text().strip()),
            'ros_setup': self.ros_setup_edit.text().strip(),
            'isaac_ros2_utils_setup': self.isaac_ros2_utils_setup_edit.text().strip(),
            'underlay_setup': self.underlay_edit.text().strip(),
            'repo_root': self.repo_edit.text().strip(),
            'isaac_path': self.isaac_edit.text().strip(),
            'vla_workspace': self.vla_workspace_edit.text().strip(),
            'lerobot_python': self.lerobot_python_edit.text().strip(),
            'lerobot_pythonpath': self.lerobot_pythonpath_edit.text().strip(),
            'display': self.display_edit.text().strip(),
        })
        updated['isaac_lab_python'] = self.arena_python_edit.text().strip()
        updated['episode_root'] = self.arena_hdf5_root_edit.text().strip()
        updated['sim_client_address'] = self.arena_client_address_edit.text().strip()
        # Keep the old keys synchronized for the diagnostic rollback path.
        updated['arena_repo_root'] = self.arena_repo_edit.text().strip()
        updated['arena_python_path'] = updated['isaac_lab_python']
        updated['arena_client_address'] = updated['sim_client_address']
        updated['arena_hdf5_root'] = updated['episode_root']
        return updated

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
PAGE_SIMULATION_CONFIG = 8
PAGE_SCENE_TASK = 9
PAGE_TASK_CENTER = 10
SIMULATION_NAV_ITEMS = (
    ('仿真启动', PAGE_SIMULATION_CONFIG),
    ('传感启动', PAGE_SENSORS),
    ('环境任务', PAGE_SCENE_TASK),
    ('数据采集', PAGE_DATA_COLLECTION),
    ('数据管理', PAGE_DATA_MANAGEMENT),
    ('模型训练', PAGE_TRAINING),
    ('模型评测', PAGE_INFERENCE),
    ('任务中心', PAGE_TASK_CENTER),
)
SIMULATION_WORKFLOW_PAGES = frozenset(page for _label, page in SIMULATION_NAV_ITEMS)
SIMULATION_ONLY_PAGES = frozenset({
    PAGE_SIMULATION_CONFIG,
    PAGE_SCENE_TASK,
    PAGE_TASK_CENTER,
})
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


_RCLPY_CONTEXT_INIT_LOCK = threading.RLock()


def _initialize_rclpy_context(rclpy, context, domain_id, *, localhost_only=None):
    """Initialize an isolated ROS context with an optional DDS interface policy.

    ROS_LOCALHOST_ONLY is read while the RMW context is initialized. Keep the
    override scoped to that synchronous call so existing GUI/hardware ROS
    contexts retain their process-wide network policy.
    """
    env_key = 'ROS_LOCALHOST_ONLY'
    with _RCLPY_CONTEXT_INIT_LOCK:
        had_previous = env_key in os.environ
        previous = os.environ.get(env_key)
        if localhost_only is not None:
            os.environ[env_key] = '1' if localhost_only else '0'
        try:
            rclpy.init(args=[], context=context, domain_id=domain_id)
        finally:
            if localhost_only is not None:
                if had_previous:
                    os.environ[env_key] = previous
                else:
                    os.environ.pop(env_key, None)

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


# ─── 主窗口 ──────────────────────────────────────────────────────
class MainWindow(QMainWindow):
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
        saved_simulation_backend = self.settings.value(
            SIMULATION_BACKEND_SETTING_KEY, ISAACSIM_BACKEND, type=str
        )
        self.simulation_backend = (
            saved_simulation_backend
            if saved_simulation_backend in SIMULATION_BACKENDS
            else ISAACSIM_BACKEND
        )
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
        self.arena_export_runner = SimulationTaskRunner()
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
        self._arena_export_destination = None
        self._arena_export_repo_id = ''
        self._arena_export_is_remote = False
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
        self.arena_export_runner.output.connect(
            lambda text: self._on_arena_task_output('Arena LeRobot 导出', text)
        )
        self.arena_export_runner.state_changed.connect(
            lambda state: self._on_arena_export_state_changed(state)
        )
        self.arena_export_runner.finished.connect(self._on_arena_export_finished)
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
        self._camera_preview_bridge.error.connect(self._on_camera_preview_error)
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
        self.arena_capture_api_timer = QTimer(self)
        self.arena_capture_api_timer.setInterval(500)
        self.arena_capture_api_timer.timeout.connect(self._refresh_arena_capture_status)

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
            if (
                index in {PAGE_SENSORS, PAGE_INFERENCE}
                and self.simulation_backend == ISAACSIM_BACKEND
            ):
                self._simulation_sensor_refresh_timer.start()
                self._refresh_simulation_sensor_status()
                if index == PAGE_INFERENCE:
                    self._refresh_inference_sensor_readiness()
            else:
                self._simulation_sensor_refresh_timer.stop()
            self._sync_preview_bridge()
            if (
                index == PAGE_DATA_COLLECTION
                and self.simulation_backend == ISAACSIM_BACKEND
                and self._isaacsim_launch_is_active()
                and not self._simulation_record_preflight_passed
                and not self.simulation_record_preflight_runner.is_running
                and (
                    self.simulation_vr_input_source_combo.currentData() != 'simulated'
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

    def _on_simulation_backend_selected(self, backend: str) -> bool:
        """Change the selected simulation backend only after the active one is stopped."""
        if backend not in SIMULATION_BACKENDS:
            raise ValueError(f'unsupported simulation backend: {backend}')
        previous = self.simulation_backend
        if backend == previous:
            self._apply_simulation_backend_state()
            return True

        active_runtime = (
            self.isaacsim_runner.is_running
            or self.arena_kit_runner.is_running
            or self.arena_ros_runner.is_running
            or self.arena_export_runner.is_running
            or self._simulation_tasks_busy()
        )
        if self.runtime_mode == SIM_MODE and active_runtime:
            previous_button = getattr(self, 'simulation_backend_buttons', {}).get(previous)
            if previous_button is not None:
                previous_button.setChecked(True)
            QMessageBox.warning(
                self,
                '仿真后端仍在运行',
                '请先停止当前仿真、VR 控制、传感器和采集任务，再切换后端。',
            )
            return False

        self.simulation_backend = backend
        self.settings.setValue(SIMULATION_BACKEND_SETTING_KEY, backend)
        self.settings.sync()
        self._apply_simulation_backend_state()
        self._append_simulation_log(
            '仿真后端已选择：' + ('Isaac Sim（ROS 2）' if backend == ISAACSIM_BACKEND else 'IsaacLab-Arena')
        )
        return True

    def _apply_simulation_backend_state(self) -> None:
        """Keep legacy dual-backend controls out of the Isaac Lab capture workflow."""
        buttons = getattr(self, 'simulation_backend_buttons', {})
        for backend, button in buttons.items():
            blocker = QSignalBlocker(button)
            button.setChecked(backend == self.simulation_backend)
            button.setProperty('selected', backend == self.simulation_backend)
            del blocker
            button.style().unpolish(button)
            button.style().polish(button)
        if not hasattr(self, 'simulation_control_panel'):
            return

        is_simulation = self.runtime_mode == SIM_MODE
        self.simulation_control_panel.setVisible(is_simulation)
        if hasattr(self, 'simulation_connection_card'):
            self.simulation_connection_card.setVisible(is_simulation)
        if hasattr(self, 'simulation_options_card'):
            self.simulation_options_card.setVisible(is_simulation)
        for name in (
            'simulation_launch_card',
            'simulation_rviz_launch_card',
            'simulation_robot_control_card',
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setVisible(False)
        arena_panel = getattr(self, 'arena_control_panel', None)
        if arena_panel is not None:
            arena_panel.configuration_panel.setVisible(False)
            arena_panel.launch_panel.setVisible(False)
            arena_panel.selection_panel.setVisible(False)
            arena_panel.sensor_panel.setVisible(False)
        if hasattr(self, 'arena_capture_card'):
            self.arena_capture_card.setVisible(False)
        if hasattr(self, 'data_config_card'):
            self.data_config_card.setVisible(not is_simulation)
        if hasattr(self, 'data_collection_controls_card'):
            self.data_collection_controls_card.setVisible(not is_simulation)
        if hasattr(self, 'sensor_content_container'):
            self.sensor_content_container.setVisible(True)
        if hasattr(self, 'arena_sensor_panel'):
            self.arena_sensor_panel.setVisible(False)
        if hasattr(self, 'scene_task_classic_card'):
            self.scene_task_classic_card.setVisible(not is_simulation)
        for widget in (
            getattr(self, 'single_entry_session_card', None),
            getattr(self, 'single_entry_session_controls', None),
        ):
            if widget is not None:
                widget.setVisible(is_simulation)
        if hasattr(self, 'data_collection_subtitle'):
            self.data_collection_subtitle.setText(
                '仿真示教由 Isaac Lab Worker 在唯一 Isaac Sim/Kit 进程中运行；Episode 先保存为 HDF5，'
                '质检通过后导出 LeRobot。Arena 仅用于策略评测。'
                if is_simulation else
                '配置要保存的数据，系统自动检查状态后开始录制。'
            )
        if hasattr(self, 'arena_data_backend_notice'):
            self.arena_data_backend_notice.setText(
                'Arena 原始 Episode 保留为 HDF5；导出并验证 LeRobot 数据集后即可在本 GUI 训练页使用。'
            )
            self.arena_data_backend_notice.setVisible(False)
        if hasattr(self, 'arena_capture_api_timer'):
            self.arena_capture_api_timer.stop()
        self._refresh_simulation_task_buttons()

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
        is_simulated = is_simulated_mode(self.runtime_mode)
        self.runtime_mode_selector.set_mode(self.runtime_mode)
        if hasattr(self, 'sensors_page_title'):
            self.sensors_page_title.setText('传感启动')
        if hasattr(self, 'inference_page_title'):
            self.inference_page_title.setText(
                '模型评测' if is_simulation else '模型推理'
            )
        if hasattr(self, 'control_page_title'):
            self.control_page_title.setText(
                '仿真启动' if is_simulation
                else '整机控制'
            )
            self.control_page_subtitle.setText(
                '正式采集由 Isaac Lab 单入口管理；真机控制在仿真模式下锁定。'
                if is_simulation else
                '按启动顺序完成 CAN、执行器检查，再启动整机控制。'
            )
        self.simulation_control_panel.setVisible(is_simulation)
        self.arena_control_panel.setVisible(False)
        self.arena_control_panel.configuration_panel.setVisible(False)
        self.arena_control_panel.runtime_panel.setVisible(False)
        self.simulation_launch_card.setVisible(False)
        self.simulation_rviz_launch_card.setVisible(False)
        self.simulation_robot_control_card.setVisible(False)
        self.simulation_log_panel.setVisible(is_simulated)
        self.control_splitter.setVisible(not is_simulated)
        if hasattr(self, 'sensor_content_container'):
            self.sensor_content_container.setVisible(
                not is_simulated or is_simulation
            )
            self.sensors_subtitle.setText(
                'Arena 相机由所选 YAML 场景提供；在此启用图像观测后可写入 HDF5 并导出训练数据。'
                if is_simulation and self.simulation_backend == ARENA_BACKEND else
                'Isaac Sim 启动后可在此创建相机、雷达和 IMU；仿真模式不会启动真机驱动。'
                if is_simulation else
                '启动真机相机、雷达、触觉，并查看实时状态。'
            )
            self._apply_sensor_runtime_mode(is_simulation, not is_simulated)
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
        if hasattr(self, 'data_collection_controls_card'):
            for widget in (self.data_config_card, self.data_collection_controls_card):
                widget.setVisible(
                    not (is_simulation and self.simulation_backend == ARENA_BACKEND)
                )
            self.data_collection_log_card.setVisible(
                not (is_simulation and self.simulation_backend == ARENA_BACKEND)
            )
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
                'Arena 仅用于策略评测。'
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

    def _apply_sensor_runtime_mode(self, is_simulation: bool, hardware_visible: bool):
        self.btn_simulation_sensor_refresh.setVisible(is_simulation)
        self.sim_sensor_core_status.setVisible(is_simulation)
        self.sensor_camera_profile.setVisible(hardware_visible)
        self.sensor_camera_frequency_header.setVisible(is_simulation)
        self.sensor_camera_copy.setText(
            '选择帧率后启动；图传和预览按每路设置。'
            if hardware_visible else
            '选择每路相机是否采集及独立频率；“接收画面”用于预览，“图传”作为运行时显示选项。'
        )
        self.sensor_camera_copy.setVisible(True)
        self.sensor_camera_header_labels[1].setText(
            '启用' if hardware_visible or is_simulation else '传感器'
        )
        self.sensor_camera_header_labels[2].setVisible(hardware_visible or is_simulation)
        self.sensor_camera_header_labels[3].setText(
            '显示' if hardware_visible else '接收画面'
        )
        for key, controls in self.camera_controls.items():
            controls['enabled'].setVisible(hardware_visible or is_simulation)
            controls['enabled'].setToolTip(
                '选择本次统一启动或停止的仿真相机。'
                if is_simulation else ''
            )
            controls['video'].setVisible(hardware_visible or is_simulation)
            controls['frequency'].setVisible(is_simulation)
            controls['preview'].setText('显示' if hardware_visible else '接收')
            if hardware_visible:
                controls['preview'].setEnabled(controls['enabled'].isChecked())
            self.sim_sensor_controls[f'camera_{key}'].setVisible(False)
        self.btn_camera_ros.setVisible(hardware_visible)
        self.btn_camera.setVisible(hardware_visible)
        self.btn_camera_stop.setVisible(hardware_visible)
        if is_simulation:
            self.btn_camera_ros.setToolTip('按每路“启用”复选框，一次启动所选仿真相机')
            self.btn_camera_stop.setToolTip('一次停止已勾选且正在运行的仿真相机')
        else:
            self.btn_camera_ros.setToolTip('按所选帧率启动四路 ROS2 相机数据')
            self.btn_camera_stop.setToolTip('停止相机及其关联进程')
        for button in (self.btn_video_start, self.btn_video_stop):
            button.setVisible(hardware_visible or is_simulation)
        self.lidar_copy.setText(
            '点云和 IMU 输入。'
            if hardware_visible else
            '勾选需要的仿真雷达/IMU，并分别设置采集频率；传感器随采集环境一起创建。'
        )
        self.sensor_lidar_title.setVisible(hardware_visible or is_simulation)
        self.sensor_radar_copy.setText(
            '雷达启动后，可启动 FAST-LIO 定位或建图。'
            if hardware_visible else
            '仿真雷达桥接为真机消息类型：/livox/lidar（Livox CustomMsg）、'
            '/livox/imu（sensor_msgs/Imu）；估计里程计单独发布到 '
            '/fastlio2/lio_odom_estimated，避免与仿真兼容里程计冲突。'
        )
        self.btn_lidar.setVisible(hardware_visible)
        self.btn_lidar_stop.setVisible(hardware_visible)
        for sensor_config in self.sim_sensor_configuration_controls.values():
            sensor_config['enabled'].setVisible(is_simulation)
            sensor_config['frequency'].setVisible(is_simulation)
        self.sensor_localization_card.setVisible(hardware_visible or is_simulation)
        self.sim_localization_source_combo.setVisible(is_simulation)
        self.sim_localization_frequency_combo.setVisible(is_simulation)
        self.sensor_localization_mode.setVisible(hardware_visible)
        self.btn_fast_lio_start.setVisible(hardware_visible)
        self.btn_fast_lio_stop.setVisible(hardware_visible)
        self.sim_sensor_controls['lidar'].setVisible(False)
        self.sim_sensor_controls['imu'].setVisible(False)
        self.sensor_localization_copy.setText(
            '仿真 FAST-LIO 在仿真机器的 ROS 2 环境运行。定位与建图模式沿用真机配置，'
            '估计结果使用独立话题 /fastlio2/lio_odom_estimated；轨迹精度仍需单独验收。'
            if is_simulation else '依赖雷达；选择导航定位或建图模式。'
        )
        self.sensor_tactile_copy.setVisible(hardware_visible)
        self.sensor_tactile_hardware_panel.setVisible(hardware_visible)
        self.sim_sensor_tactile_notice.setVisible(is_simulation)
        for controls in self.sim_tactile_controls.values():
            controls['enabled'].setVisible(is_simulation)
            controls['frequency'].setVisible(is_simulation)
        self._refresh_simulation_video_controls()
        self.sensor_tactile_copy.setText(
            '柔电触觉采集与热力图预览。'
        )
        self._refresh_simulation_sensor_controls()

    @staticmethod
    def _bounded_int(value, default: int, minimum: int, maximum: int) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return default
        return parsed if minimum <= parsed <= maximum else default

    @staticmethod
    def _available_cuda_devices() -> list[tuple[int, str]]:
        """Enumerate local CUDA devices without making GPU detection a GUI dependency."""
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=index,name", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            result = None
        devices = []
        if result is not None and result.returncode == 0:
            for line in result.stdout.splitlines():
                index, separator, name = line.partition(",")
                if not separator:
                    continue
                try:
                    devices.append((int(index.strip()), name.strip()))
                except ValueError:
                    continue
        return devices or [(0, "默认设备（启动前检查可用性）")]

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
        from .pages.motors_page import build
        page = build(self)
        existing_log = page.findChild(QTextEdit, 'motorManagerLog')
        if existing_log is not None:
            self.motor_diagnostic_log = existing_log
            return page

        layout = page.layout()
        if layout is None:
            layout = QVBoxLayout(page)
            layout.setContentsMargins(14, 14, 14, 14)
            layout.setSpacing(12)
        diagnostic_card, self.motor_diagnostic_log, _ = self._build_log_panel(
            '诊断日志', 'motorDiagnosticLogCard', 'motorManagerLog',
            '电机维护页面的诊断信息会显示在这里。',
        )
        layout.addWidget(diagnostic_card, 1)
        return page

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
            QLabel#runtimeModeStatus[mode="sim"] {
                color: #a15c00;
            }
            QPushButton#runtimeModeRealButton,
            QPushButton#runtimeModeSimButton {
                background: #f2f5fa;
                color: #53647a;
                border-color: #d4deea;
                padding: 0 8px;
                min-height: 28px;
            }
            QPushButton#runtimeModeRealButton:checked,
            QPushButton#runtimeModeSimButton:checked {
                background: #1e5bd3;
                color: #ffffff;
                border-color: #1e5bd3;
            }
            QPushButton#simulationBackendIsaacSim[selected="true"],
            QPushButton#simulationBackendArena[selected="true"] {
                background: #1e5bd3;
                color: #ffffff;
                border-color: #1e5bd3;
                font-weight: 700;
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
            QPushButton#navButton, QPushButton#simulationNavButton {
                background: transparent;
                color: #607087;
                border: none;
                border-radius: 5px;
                text-align: left;
                padding-left: 14px;
                font-weight: 500;
            }
            QPushButton#navButton:hover, QPushButton#simulationNavButton:hover {
                background: #f2f5fa;
            }
            QPushButton#navButton:checked, QPushButton#simulationNavButton:checked {
                background: #e8efff;
                color: #1751c6;
                font-weight: 700;
            }
            QPushButton#navButton[sidebarCollapsed="true"],
            QPushButton#simulationNavButton[sidebarCollapsed="true"] {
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
                QLabel#runtimeModeStatus[mode="sim"] {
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
                QPushButton#navButton, QPushButton#simulationNavButton {
                    color: #aab7c9;
                }
                QPushButton#navButton:hover, QPushButton#simulationNavButton:hover {
                    background: #202c40;
                }
                QPushButton#navButton:checked, QPushButton#simulationNavButton:checked {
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
                QPushButton#runtimeModeSimButton {
                    background: #202c40;
                    color: #d9e3ef;
                    border-color: #3a4a61;
                }
                QPushButton#runtimeModeRealButton:checked,
                QPushButton#runtimeModeSimButton:checked {
                    background: #3574e8;
                    color: #ffffff;
                    border-color: #3574e8;
                }
                QPushButton#simulationBackendIsaacSim[selected="true"],
                QPushButton#simulationBackendArena[selected="true"] {
                    background: #3574e8;
                    color: #ffffff;
                    border-color: #3574e8;
                    font-weight: 700;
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
                palette.setColor(QPalette.ColorRole.Base, QColor('#172235'))
                palette.setColor(QPalette.ColorRole.Text, QColor('#e4edf8'))
                palette.setColor(placeholder_palette_role, QColor('#a9b8cc'))
                log_view.setPalette(palette)
        for log_title in self.findChildren(QLabel):
            if log_title.property('standardLogTitle'):
                palette = log_title.palette()
                palette.setColor(QPalette.ColorRole.WindowText, QColor('#f2f6fb'))
                log_title.setPalette(palette)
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
        domain_label = getattr(self, 'sim_domain_value_label', None)
        if domain_label is not None:
            domain_label.setText(f'统一使用顶部设置：ROS_DOMAIN_ID={self.ros_domain_id}')

    def _set_ros_domain_id(self, value) -> int:
        parsed = _parse_ros_domain_id(value)
        previous = self.ros_domain_id
        self.ros_domain_id = parsed
        self._camera_preview_bridge.set_domain_id(parsed)
        self._sensor_rate_bridge.set_domain_id(parsed)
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

    def _local_ros_environment_source(self):
        return ros_environment_source_command(self.simulation_targets.get('local', {}))

    def _ros_process_environment(self):
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('ROS_DOMAIN_ID', str(self.ros_domain_id))
        display = os.environ.get('DISPLAY', '').strip() or str(
            self.simulation_targets.get('local', {}).get('display', '')
        ).strip()
        if display:
            environment.insert('DISPLAY', display)
        return environment

    def _ros_subprocess_environment(self):
        environment = os.environ.copy()
        environment['ROS_DOMAIN_ID'] = str(self.ros_domain_id)
        display = os.environ.get('DISPLAY', '').strip() or str(
            self.simulation_targets.get('local', {}).get('display', '')
        ).strip()
        if display:
            environment['DISPLAY'] = display
        return environment

    def _build_control_page(self) -> QWidget:
        from .pages.control_page import build
        return build(self)

    def _build_simulation_control_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName('simulationControlPanel')
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        connection = QGroupBox('1 · 机器')
        connection.setObjectName('simulationConnectionCard')
        self.simulation_connection_card = connection
        connection_form = QFormLayout(connection)
        self.simulation_target_combo = QComboBox()
        self.simulation_target_combo.setObjectName('simulationTarget')
        for target_id, target in self.simulation_targets.items():
            self.simulation_target_combo.addItem(target['name'], target_id)
        saved_target = self.settings.value('simulation/target', 'local', type=str)
        target_index = self.simulation_target_combo.findData(saved_target)
        self.simulation_target_combo.setCurrentIndex(max(0, target_index))
        self._active_simulation_target_id = self.simulation_target_combo.currentData()
        self.simulation_machine_config_dialog = SimulationMachineConfigDialog(self)
        self.simulation_host_edit = self.simulation_machine_config_dialog.host_edit
        self.simulation_user_edit = self.simulation_machine_config_dialog.user_edit
        self.simulation_port_spin = self.simulation_machine_config_dialog.port_spin
        self.simulation_key_edit = self.simulation_machine_config_dialog.key_edit
        self.sim_ros_setup_edit = self.simulation_machine_config_dialog.ros_setup_edit
        self.sim_underlay_edit = self.simulation_machine_config_dialog.underlay_edit
        self.sim_repo_edit = self.simulation_machine_config_dialog.repo_edit
        self.sim_isaac_edit = self.simulation_machine_config_dialog.isaac_edit
        self.sim_vla_workspace_edit = self.simulation_machine_config_dialog.vla_workspace_edit
        self.sim_lerobot_python_edit = self.simulation_machine_config_dialog.lerobot_python_edit
        self.sim_display_edit = self.simulation_machine_config_dialog.display_edit
        self.btn_simulation_machine_config = self._button('机器配置', 'secondary')
        self.btn_simulation_machine_config.setObjectName('simulationMachineConfigButton')
        self.btn_simulation_machine_config.clicked.connect(
            self._open_simulation_machine_config
        )
        self.btn_simulation_preflight = self._button('连接并检查环境', 'primary')
        self.btn_simulation_preflight.setObjectName('simulationPreflightButton')
        self.btn_simulation_preflight.clicked.connect(self._on_simulation_preflight)
        connection_actions = QHBoxLayout()
        connection_actions.addWidget(self.btn_simulation_machine_config)
        connection_actions.addWidget(self.btn_simulation_preflight)
        self.simulation_connection_status = QLabel(
            '未连接'
        )
        self.simulation_connection_status.setObjectName('simulationConnectionStatus')
        self.simulation_connection_status.setWordWrap(True)
        connection_form.addRow('运行机器', self.simulation_target_combo)
        connection_form.addRow(connection_actions)
        connection_form.addRow('连接状态', self.simulation_connection_status)
        root.addWidget(connection)

        options = QGroupBox('参数')
        options.setObjectName('simulationOptionsCard')
        self.simulation_options_card = options
        options_form = QFormLayout(options)
        self.sim_domain_value_label = QLabel(
            f'统一使用顶部设置：ROS_DOMAIN_ID={self.ros_domain_id}'
        )
        self.sim_domain_value_label.setObjectName('simulationDomainIdValue')
        self.sim_gpu_combo = QComboBox()
        self.sim_gpu_combo.setObjectName('simulationGpu')
        for gpu_id, gpu_name in self._available_cuda_devices():
            self.sim_gpu_combo.addItem(f'cuda:{gpu_id} · {gpu_name}', gpu_id)
        self.sim_control_spin = QSpinBox()
        self.sim_control_spin.setObjectName('simulationControlHz')
        self.sim_control_spin.setRange(1, 500)
        self.sim_control_spin.setValue(30)
        self.sim_render_spin = QSpinBox()
        self.sim_render_spin.setObjectName('simulationRenderHz')
        self.sim_render_spin.setRange(1, 120)
        self.sim_render_spin.setValue(30)
        self.sim_physics_spin = QSpinBox()
        self.sim_physics_spin.setObjectName('simulationPhysicsHz')
        self.sim_physics_spin.setRange(1, 500)
        self.sim_physics_spin.setValue(120)
        self.sim_headless_check = QCheckBox('无界面运行')
        self.sim_headless_check.setObjectName('simulationHeadless')
        self.sim_headless_check.setChecked(True)
        self.simulation_rviz_optional_check = QCheckBox('启动采集环境后启动 RViz')
        self.simulation_rviz_optional_check.setObjectName('simulationOptionalRviz')
        self.simulation_rviz_optional_check.setToolTip(
            '可选 ROS 2 可视化 sidecar；由统一 Isaac Lab Session 一并检查和启动。'
        )
        options_form.addRow('ROS Domain ID', self.sim_domain_value_label)
        options_form.addRow('GPU', self.sim_gpu_combo)
        options_form.addRow('渲染频率（Hz）', self.sim_render_spin)
        options_form.addRow('物理频率（Hz）', self.sim_physics_spin)
        options_form.addRow('环境控制频率（Hz）', self.sim_control_spin)
        options_form.addRow('显示模式', self.sim_headless_check)
        options_form.addRow('运行时辅助服务', self.simulation_rviz_optional_check)
        root.addWidget(options)

        launch_card = QGroupBox('3 · Isaac Sim')
        launch_card.setObjectName('simulationLaunchCard')
        self.simulation_launch_card = launch_card
        launch_layout = QVBoxLayout(launch_card)
        optional_services = QHBoxLayout()
        self.simulation_vr_ros2_optional_check = QCheckBox('启动后启动 VR-ROS2')
        self.simulation_vr_ros2_optional_check.setObjectName('simulationOptionalVrRos2')
        self.simulation_vr_ros2_optional_check.setToolTip(
            'Isaac Sim 核心启动后，自动启动 ROS 2 VR 遥操作节点。'
        )
        optional_services.addWidget(self.simulation_vr_ros2_optional_check)
        optional_services.addStretch(1)
        launch_layout.addLayout(optional_services)
        action_row = QHBoxLayout()
        self.simulation_status_label = QLabel('未启动')
        self.simulation_status_label.setObjectName('simulationStatus')
        self.simulation_status_label.setWordWrap(True)
        self.btn_simulation_start = self._button('启动 Isaac Sim', 'primary')
        self.btn_simulation_start.setObjectName('simulationStartButton')
        self.btn_simulation_start.setEnabled(False)
        self.btn_simulation_start.clicked.connect(self._on_simulation_start)
        self.btn_simulation_stop = self._button('停止仿真', 'danger')
        self.btn_simulation_stop.setObjectName('simulationStopButton')
        self.btn_simulation_stop.setEnabled(False)
        self.btn_simulation_stop.clicked.connect(self._on_simulation_stop)
        action_row.addWidget(self.simulation_status_label, 1)
        action_row.addWidget(self.btn_simulation_start)
        action_row.addWidget(self.btn_simulation_stop)
        launch_layout.addLayout(action_row)
        root.addWidget(launch_card)

        rviz_card = QGroupBox('4 · RViz')
        rviz_card.setObjectName('simulationRvizLaunchCard')
        self.simulation_rviz_launch_card = rviz_card
        rviz_layout = QVBoxLayout(rviz_card)
        rviz_row = QHBoxLayout()
        self.simulation_rviz_status = QLabel(
            '未启动'
        )
        self.simulation_rviz_status.setObjectName('simulationRvizStatus')
        self.simulation_rviz_status.setWordWrap(True)
        self.simulation_rviz_show_cameras = QCheckBox('相机图像')
        self.simulation_rviz_show_cameras.setObjectName('simulationRvizShowCameras')
        self.simulation_rviz_show_cameras.setChecked(False)
        self.simulation_rviz_show_cameras.setToolTip(
            '只显示“传感启动”页已启动并实际发布图像的相机；不会启动相机。'
        )
        self.simulation_rviz_show_lidar = QCheckBox('雷达数据')
        self.simulation_rviz_show_lidar.setObjectName('simulationRvizShowLidar')
        self.simulation_rviz_show_lidar.setChecked(False)
        self.simulation_rviz_show_lidar.setToolTip(
            '在 RViz 的传感器页显示已启动的 Livox 点云和 /scan；不会启动雷达。'
        )
        self.btn_simulation_rviz_start = self._button('启动 RViz', 'primary')
        self.btn_simulation_rviz_start.setObjectName('simulationRvizStartButton')
        self.btn_simulation_rviz_start.setEnabled(False)
        self.btn_simulation_rviz_start.clicked.connect(self._on_simulation_rviz_start)
        self.btn_simulation_rviz_stop = self._button('停止 RViz', 'danger')
        self.btn_simulation_rviz_stop.setObjectName('simulationRvizStopButton')
        self.btn_simulation_rviz_stop.setEnabled(False)
        self.btn_simulation_rviz_stop.clicked.connect(self._on_simulation_rviz_stop)
        rviz_row.addWidget(self.simulation_rviz_status, 1)
        rviz_row.addWidget(self.simulation_rviz_show_cameras)
        rviz_row.addWidget(self.simulation_rviz_show_lidar)
        rviz_row.addWidget(self.btn_simulation_rviz_start)
        rviz_row.addWidget(self.btn_simulation_rviz_stop)
        rviz_layout.addLayout(rviz_row)
        root.addWidget(rviz_card)

        control_card = QGroupBox('VR 遥操作')
        control_card.setObjectName('simulationRobotControlCard')
        self.simulation_robot_control_card = control_card
        control_layout = QVBoxLayout(control_card)
        control_layout.setSpacing(8)
        control_actions = QHBoxLayout()
        self.simulation_vr_status = QLabel('未启动')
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
        self.simulation_vr_setup_hint = QLabel('')
        self.simulation_vr_setup_hint.setObjectName('simulationVrSetupHint')
        self.simulation_vr_setup_hint.setVisible(False)
        control_layout.addWidget(self.simulation_vr_setup_hint)
        launch_layout.addWidget(control_card)

        self._load_simulation_profile(self.simulation_target_combo.currentData())
        self.simulation_target_combo.currentIndexChanged.connect(
            self._on_simulation_target_changed
        )
        self._simulation_services_started_for_launch = False
        for spin in (self.sim_control_spin, self.sim_render_spin, self.sim_physics_spin):
            spin.valueChanged.connect(self._on_simulation_config_changed)
        self.sim_gpu_combo.currentIndexChanged.connect(self._on_simulation_config_changed)
        self.sim_headless_check.toggled.connect(self._on_simulation_config_changed)
        self.simulation_rviz_optional_check.toggled.connect(
            self._on_simulation_config_changed
        )
        return panel

    def _migrate_legacy_simulation_profiles(self):
        """Move old QSettings environment paths into the machine YAML files once."""
        if self.settings.value(SIMULATION_PROFILE_MIGRATION_KEY, False, type=bool):
            return
        changed = False
        try:
            for target_id, profile in tuple(self.simulation_targets.items()):
                profile_changed = False
                profile_setting = f'simulation/profiles/{target_id}'
                saved = self.settings.value(profile_setting, '', type=str)
                stored = {}
                if saved:
                    try:
                        stored = json.loads(saved)
                    except (TypeError, json.JSONDecodeError):
                        stored = {}
                    if isinstance(stored, dict):
                        for field in SIMULATION_MACHINE_ENV_FIELDS:
                            if field in stored:
                                profile[field] = stored[field]
                                profile_changed = True
                if target_id == 'local':
                    for profile_field, setting_key in (
                        ('arena_repo_root', 'arena/repo_root'),
                        ('arena_python_path', 'arena/python_path'),
                    ):
                        legacy_value = self.settings.value(setting_key, '', type=str)
                        if legacy_value:
                            if 'MRS_ROBOT_arena' not in legacy_value:
                                profile[profile_field] = legacy_value
                            profile_changed = True
                if profile_changed:
                    self.simulation_profile_store.save(profile)
                    runtime_values = {
                        field: stored[field]
                        for field in SIMULATION_RUNTIME_SETTING_FIELDS
                        if isinstance(stored, dict) and field in stored
                    }
                    if saved:
                        self.settings.setValue(profile_setting, json.dumps(runtime_values))
                    if target_id == 'local':
                        self.settings.remove('arena/repo_root')
                        self.settings.remove('arena/python_path')
                    changed = True
            if changed:
                self.simulation_targets = self.simulation_profile_store.load()
            self.settings.setValue(SIMULATION_PROFILE_MIGRATION_KEY, True)
            self.settings.sync()
        except (OSError, ValueError) as exc:
            self._simulation_profile_migration_warning = str(exc)

    def _simulation_profile_key(self, target_id: str) -> str:
        return f'simulation/profiles/{target_id}'

    def _load_simulation_profile(self, target_id: str):
        target = self.simulation_targets.get(target_id, self.simulation_targets['local'])
        values = dict(target)
        saved = self.settings.value(self._simulation_profile_key(target_id), '', type=str)
        if saved:
            try:
                stored = json.loads(saved)
                if isinstance(stored, dict):
                    for field in SIMULATION_RUNTIME_SETTING_FIELDS:
                        if field in stored:
                            values[field] = stored[field]
            except (TypeError, json.JSONDecodeError):
                pass

        self.simulation_machine_config_dialog.set_profile(target)
        if hasattr(self, 'arena_repo_edit'):
            self.arena_repo_edit.setText(str(target.get('arena_repo_root', '')))
            self.arena_python_edit.setText(str(target.get('arena_python_path', '')))
        self.sim_dataset_root_value = str(values.get('dataset_root', ''))
        if hasattr(self, 'sim_dataset_root_edit'):
            blocker = QSignalBlocker(self.sim_dataset_root_edit)
            self.sim_dataset_root_edit.setText(self.sim_dataset_root_value)
            del blocker
        if hasattr(self, 'single_entry_dataset_root_edit'):
            blocker = QSignalBlocker(self.single_entry_dataset_root_edit)
            self.single_entry_dataset_root_edit.setText(self.sim_dataset_root_value)
            del blocker
        if hasattr(self, 'single_entry_dataset_id_edit'):
            dataset_id_was_saved = 'dataset_id' in values
            if dataset_id_was_saved:
                dataset_id = str(values.get('dataset_id') or '')
            else:
                task_id = str(
                    self.scene_task_combo.currentData()
                    if hasattr(self, 'scene_task_combo')
                    else 'navigation_to_goal'
                )
                dataset_id = f'openflex_sim/{task_id or "navigation_to_goal"}'
            blocker = QSignalBlocker(self.single_entry_dataset_id_edit)
            self.single_entry_dataset_id_edit.setText(dataset_id)
            del blocker
            self.single_entry_dataset_id_edit.setProperty(
                'autoDatasetId', not dataset_id_was_saved
            )
        if hasattr(self, 'single_entry_output_fps_combo'):
            output_fps = self._bounded_int(values.get('output_fps', 30), 30, 1, 120)
            profile_id = next(
                (
                    profile['id']
                    for profile in DATA_COLLECTION_PROFILES
                    if int(profile['fps']) == output_fps
                ),
                'rate_30hz',
            )
            fps_index = self.single_entry_output_fps_combo.findData(profile_id)
            blocker = QSignalBlocker(self.single_entry_output_fps_combo)
            if fps_index >= 0:
                self.single_entry_output_fps_combo.setCurrentIndex(fps_index)
            del blocker
        for spin, key, default, minimum, maximum in (
            (self.sim_control_spin, 'control_hz', 30, 1, 500),
            (self.sim_render_spin, 'render_hz', 30, 1, 120),
            (self.sim_physics_spin, 'physics_hz', 120, 1, 500),
        ):
            blocker = QSignalBlocker(spin)
            spin.setValue(self._bounded_int(values.get(key, default), default, minimum, maximum))
            del blocker
        gpu_id = self._bounded_int(values.get('gpu_id', 0), 0, 0, 255)
        gpu_index = self.sim_gpu_combo.findData(gpu_id)
        if gpu_index < 0:
            self.sim_gpu_combo.addItem(f'cuda:{gpu_id} · 配置设备', gpu_id)
            gpu_index = self.sim_gpu_combo.findData(gpu_id)
        blocker = QSignalBlocker(self.sim_gpu_combo)
        self.sim_gpu_combo.setCurrentIndex(gpu_index)
        del blocker
        blocker = QSignalBlocker(self.sim_headless_check)
        self.sim_headless_check.setChecked(bool(values.get('headless', target['headless'])))
        del blocker
        self._active_simulation_target_id = target_id
        self._refresh_single_entry_output_summary()
        self._isaacsim_preflight_passed = False
        self.btn_simulation_start.setEnabled(False)
        if hasattr(self, 'btn_simulation_rviz_start'):
            self.btn_simulation_rviz_start.setEnabled(False)
        if hasattr(self, 'simulation_connection_status'):
            self.simulation_connection_status.setText('未连接')

    def _save_simulation_profile(self, target_id: str | None = None):
        target_id = target_id or getattr(
            self, '_active_simulation_target_id', self.simulation_target_combo.currentData()
        )
        if target_id not in self.simulation_targets:
            return
        values = {
            'dataset_root': (
                self.single_entry_dataset_root_edit.text().strip()
                if hasattr(self, 'single_entry_dataset_root_edit')
                else self.sim_dataset_root_edit.text().strip()
                if hasattr(self, 'sim_dataset_root_edit')
                else getattr(self, 'sim_dataset_root_value', '')
            ),
            'dataset_id': (
                self.single_entry_dataset_id_edit.text().strip()
                if hasattr(self, 'single_entry_dataset_id_edit')
                else ''
            ),
            'output_fps': (
                self._data_profile_by_id(
                    str(self.single_entry_output_fps_combo.currentData())
                )['fps']
                if hasattr(self, 'single_entry_output_fps_combo')
                and self.single_entry_output_fps_combo.currentData()
                else 30
            ),
            'headless': self.sim_headless_check.isChecked(),
            'render_hz': self.sim_render_spin.value(),
            'physics_hz': self.sim_physics_spin.value(),
            'control_hz': self.sim_control_spin.value(),
            'gpu_id': int(self.sim_gpu_combo.currentData() or 0),
        }
        self.settings.setValue(self._simulation_profile_key(target_id), json.dumps(values))
        self.settings.setValue('simulation/target', target_id)
        self.settings.sync()

    def _open_simulation_machine_config(self):
        if self.isaacsim_runner.is_running or self._simulation_tasks_busy():
            self._append_simulation_log('请先停止仿真、RViz 和相关任务，再编辑机器环境配置。')
            return
        target_id = self.simulation_target_combo.currentData()
        profile = self.simulation_targets.get(target_id)
        if profile is None:
            return
        self.simulation_machine_config_dialog.set_profile(profile)
        if self.simulation_machine_config_dialog.exec() != QDialog.Accepted:
            self.simulation_machine_config_dialog.set_profile(profile)
            return
        updated = self.simulation_machine_config_dialog.profile(profile)
        try:
            self.simulation_profile_store.save(updated)
            updated = self.simulation_profile_store.load()[target_id]
        except (OSError, ValueError) as exc:
            self.simulation_machine_config_dialog.set_profile(profile)
            self._append_simulation_log(f'机器配置保存失败：{exc}')
            self.simulation_connection_status.setText(f'机器配置保存失败：{exc}')
            return
        self.simulation_targets[target_id] = updated
        combo_index = self.simulation_target_combo.findData(target_id)
        self.simulation_target_combo.setItemText(combo_index, updated['name'])
        if hasattr(self, 'arena_control_panel'):
            self.arena_repo_edit.setText(updated.get('arena_repo_root', ''))
            self.arena_python_edit.setText(updated.get('arena_python_path', ''))
        self._load_simulation_profile(target_id)
        self._on_simulation_config_changed()
        self.simulation_connection_status.setText(
            f"{updated['name']} · 机器配置已保存，请重新连接并检查环境。"
        )

    def _on_simulation_dataset_root_edited(self):
        root = (
            self.single_entry_dataset_root_edit.text().strip()
            if hasattr(self, 'single_entry_dataset_root_edit')
            else self.sim_dataset_root_edit.text().strip()
        )
        self.sim_dataset_root_value = root
        for name in ('single_entry_dataset_root_edit', 'sim_dataset_root_edit'):
            widget = getattr(self, name, None)
            if widget is not None and widget.text() != root:
                blocker = QSignalBlocker(widget)
                widget.setText(root)
                del blocker
        self._save_simulation_profile()
        self._refresh_single_entry_output_summary()
        self._update_data_output_preview()

    def _on_single_entry_dataset_root_changed(self, value: str):
        self.sim_dataset_root_value = value.strip()
        legacy_edit = getattr(self, 'sim_dataset_root_edit', None)
        if legacy_edit is not None and legacy_edit.text() != value:
            blocker = QSignalBlocker(legacy_edit)
            legacy_edit.setText(value)
            del blocker
        self._refresh_single_entry_output_summary()
        self._update_data_output_preview()

    def _on_legacy_simulation_dataset_root_changed(self, value: str):
        session_edit = getattr(self, 'single_entry_dataset_root_edit', None)
        if session_edit is not None and session_edit.text() != value:
            blocker = QSignalBlocker(session_edit)
            session_edit.setText(value)
            del blocker
        self.sim_dataset_root_value = value.strip()
        self._refresh_single_entry_output_summary()

    def _on_single_entry_dataset_id_edited(self):
        self._save_simulation_profile()
        self._refresh_single_entry_output_summary()

    def _on_single_entry_dataset_id_changed(self, _value: str):
        self.single_entry_dataset_id_edit.setProperty('autoDatasetId', False)
        self._refresh_single_entry_output_summary()

    def _refresh_single_entry_output_summary(self):
        dataset_id_edit = getattr(self, 'single_entry_dataset_id_edit', None)
        if dataset_id_edit is None:
            return
        if dataset_id_edit.property('autoDatasetId'):
            task_id = str(
                self.scene_task_combo.currentData()
                if hasattr(self, 'scene_task_combo')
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

        dataset_root_edit = getattr(self, 'single_entry_dataset_root_edit', None)
        dataset_root = dataset_root_edit.text().strip() if dataset_root_edit else ''
        dataset_id = dataset_id_edit.text().strip()
        preview = getattr(self, 'single_entry_output_preview', None)
        if preview is not None:
            if dataset_root and dataset_id:
                preview.setText(f'LeRobot 导出目录：{os.path.join(dataset_root, dataset_id)}')
            else:
                preview.setText('请填写 LeRobot 根目录和数据集 ID。')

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
            isaac_ros2_utils_setup=self.simulation_machine_config_dialog.isaac_ros2_utils_setup_edit.text().strip(),
            underlay_setup=underlay_setup,
            repo_root=repo_root,
            isaac_path=isaac_path,
            ros_domain_id=self.ros_domain_id,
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
        simulation = self._simulation_config()
        return SimulationTaskConfig(
            simulation=simulation,
            vla_workspace=self.sim_vla_workspace_edit.text().strip(),
            lerobot_python=self.sim_lerobot_python_edit.text().strip(),
            dataset_root=self.sim_dataset_root_edit.text().strip(),
            lerobot_pythonpath=self.simulation_machine_config_dialog.lerobot_pythonpath_edit.text().strip(),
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
        if self.isaacsim_runner.is_running or self._simulation_tasks_busy():
            previous_index = self.simulation_target_combo.findData(
                self._active_simulation_target_id
            )
            blocker = QSignalBlocker(self.simulation_target_combo)
            self.simulation_target_combo.setCurrentIndex(previous_index)
            del blocker
            self._append_simulation_log('仿真或相关任务运行期间不能切换机器。')
            return
        self._save_simulation_profile(self._active_simulation_target_id)
        self._local_isaacsim_probe_checked_at = 0.0
        self._local_isaacsim_probe_ready = False
        self._active_simulation_target_id = next_target_id
        self._arena_preflight_passed = False
        self.settings.setValue('simulation/target', next_target_id)
        self._load_simulation_profile(next_target_id)
        self._refresh_training_server_combo()
        self._update_data_output_preview()
        self.simulation_status_label.setText('未启动')
        self._refresh_simulation_sensor_controls()
        self._sync_preview_bridge()
        self._refresh_simulation_task_buttons()

    def _on_simulation_config_changed(self, *_args):
        self._isaacsim_preflight_passed = False
        self._arena_preflight_passed = False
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
            self.simulation_status_label.setText('参数已更改')
        if hasattr(self, 'simulation_connection_status'):
            self.simulation_connection_status.setText('配置已更改')
        if hasattr(self, 'btn_simulation_rviz_start'):
            self.btn_simulation_rviz_start.setEnabled(False)

    def _on_simulation_preflight(self):
        self._save_simulation_profile()
        if self.simulation_backend == ARENA_BACKEND:
            self._on_arena_preflight()
            return
        self._isaacsim_preflight_passed = False
        self.btn_simulation_start.setEnabled(False)
        self.btn_simulation_rviz_start.setEnabled(False)
        self.simulation_connection_status.setText('检查中')
        try:
            self.isaacsim_runner.check(self._simulation_config())
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'环境检查未启动：{exc}')
            self.simulation_status_label.setText('配置错误 · 查看日志')
            self.simulation_connection_status.setText('检查失败 · 查看日志')

    def _on_single_entry_session_start(self):
        """Start the one formal Isaac Lab-managed capture environment."""
        if self.runtime_mode != SIM_MODE:
            self.single_entry_session_status.setText('请先切换到仿真模式。')
            return
        if self.isaaclab_worker_runner.is_running:
            self.single_entry_session_status.setText('Isaac Lab Worker 正在运行；请使用“停止环境”。')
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
                '检测到仿真 sidecar 或评测任务仍在运行；请先停止后再启动采集环境。'
            )
            return
        self._save_simulation_profile()
        try:
            session = self._build_unified_session_config()
            session.validate()
            worker_config = session.to_worker_config()
            if session.teleop_mode == 'vr' and self.single_entry_teleop_combo.currentData() == 'simulated_vr':
                worker_config['metadata']['simulated_vr'] = True
            localization_source = str(
                self.sim_localization_source_combo.currentData() or 'ground_truth'
            )
            worker_config['metadata']['localization_source'] = localization_source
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
        target_id = self.simulation_target_combo.currentData()
        profile = self.simulation_targets.get(target_id)
        if profile is None:
            raise ValueError('请选择有效的运行机器')
        embodiment_id = str(self.scene_embodiment_combo.currentData() or '')
        scene_id = str(self.scene_environment_combo.currentData() or '')
        task_id = str(self.scene_task_combo.currentData() or '')
        if not self.session_catalog.compatible(scene_id, task_id, embodiment_id):
            raise ValueError('当前机器人、场景和任务组合不兼容')

        task_detail = self.session_catalog.detail(scene_id, task_id)
        required_sensors = set(task_detail['required_sensors'])
        camera_ids = {
            'base': 'base_camera',
            'head': 'head_camera',
            'left': 'left_wrist_camera',
            'right': 'right_wrist_camera',
        }
        sensors = {}
        for camera_key, sensor_id in camera_ids.items():
            if self.camera_controls[camera_key]['enabled'].isChecked():
                sensors[sensor_id] = float(
                    self.camera_controls[camera_key]['frequency'].currentData() or 30
                )
        for sensor_id, controls in self.sim_sensor_configuration_controls.items():
            if (
                sensor_id.startswith('camera_')
                or not controls['enabled'].isChecked()
            ):
                continue
            sensors[sensor_id] = float(controls['frequency'].currentData() or 30)
        for sensor_id, controls in self.sim_tactile_controls.items():
            if controls['enabled'].isChecked():
                sensors[sensor_id] = float(controls['frequency'].currentData() or 30)
        localization_source = str(
            self.sim_localization_source_combo.currentData() or 'ground_truth'
        )
        if localization_source == 'fastlio2':
            if not (
                self.sim_sensor_configuration_controls['lidar']['enabled'].isChecked()
                and self.sim_sensor_configuration_controls['imu']['enabled'].isChecked()
            ):
                raise ValueError('FAST-LIO2 定位必须同时启用 MID360 雷达和 IMU')
            sensors['fastlio2'] = float(
                self.sim_localization_frequency_combo.currentData() or 30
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
            dataset_root=(
                self.single_entry_dataset_root_edit.text().strip()
                if hasattr(self, 'single_entry_dataset_root_edit')
                else self.sim_dataset_root_edit.text().strip()
            ),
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
        )
        return replace(
            config,
            random_seed=0,
        )

    def _on_single_entry_session_stop(self):
        if self.isaaclab_worker_runner.is_running:
            self.single_entry_session_status.setText('正在停止 Isaac Lab Worker…')
            self.isaaclab_worker_runner.stop()
        else:
            self.single_entry_session_status.setText('Isaac Lab Worker 未运行。')
        self._refresh_simulation_task_buttons()

    def _on_single_entry_episode_start(self):
        if self.single_entry_teleop_combo.currentData() == 'simulated_vr':
            input_source = 'simulated_vr'
        else:
            input_source = str(self.single_entry_teleop_combo.currentData() or 'keyboard')
        self._post_isaaclab_worker_command(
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
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            self.single_entry_episode_status.setText(f'控制请求失败：{exc}')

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
            'exporting': '正在导出 LeRobot…',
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
        export_error = str(status.get('last_export_error', '')).strip()
        if export_error and saved_path:
            self.single_entry_episode_status.setText(
                f'HDF5 已保存；LeRobot 导出失败，可重试：{saved_path}（{export_error}）'
            )
        elif quarantined_path:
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
        self.btn_single_entry_episode_export_retry.setEnabled(
            self._isaaclab_session_ready and not recording and bool(export_error) and bool(saved_path)
        )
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
            self.single_entry_session_status.setText('静态预检通过；未启动采集环境。')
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
            self.btn_single_entry_episode_export_retry,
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

    def _on_arena_preflight(self):
        if self.arena_preflight_runner.is_running:
            return
        self._arena_preflight_passed = False
        self.btn_simulation_preflight.setEnabled(False)
        self.btn_simulation_start.setEnabled(False)
        self.simulation_status_label.setText('Arena 环境检查中')
        self.simulation_connection_status.setText('检查 Arena 目标…')
        target = self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        )
        remote = not bool(target.get('local', True))
        try:
            command = ArenaTeleopCommandBuilder.build_preflight(
                arena_root=self.simulation_machine_config_dialog.arena_repo_edit.text().strip(),
                python_path=self.simulation_machine_config_dialog.arena_python_edit.text().strip(),
                remote_profile=target if remote else None,
            )
            if remote:
                self.arena_preflight_runner.start_remote(command)
            else:
                self.arena_preflight_runner.start_local(
                    command, self.simulation_machine_config_dialog.arena_repo_edit.text().strip()
                )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self.btn_simulation_preflight.setEnabled(True)
            self.simulation_status_label.setText('Arena 配置错误 · 查看日志')
            self.simulation_connection_status.setText(f'检查未启动：{exc}')
            self._append_simulation_log(f'[Arena 环境检查] 未启动：{exc}')

    def _on_arena_preflight_state_changed(self, state: str) -> None:
        labels = {
            'running': 'Arena 环境检查中',
            'stopping': 'Arena 环境检查停止中',
            'error': 'Arena 环境检查异常',
            'idle': 'Arena 环境检查已停止',
        }
        self.simulation_status_label.setText(labels.get(state, state))
        self._refresh_simulation_task_buttons()

    def _on_arena_preflight_finished(self, code: int) -> None:
        self._arena_preflight_passed = code == 0
        self.btn_simulation_preflight.setEnabled(True)
        self.simulation_status_label.setText(
            'Arena 环境就绪' if code == 0 else 'Arena 检查失败 · 查看日志'
        )
        self.simulation_connection_status.setText(
            '已连接 · Arena 环境检查通过'
            if code == 0 else f'Arena 检查失败（退出码 {code}）· 查看日志'
        )
        self._append_simulation_log(
            'Arena 远端运行环境检查通过。'
            if code == 0 else f'Arena 运行环境检查失败（退出码 {code}）。'
        )
        self._refresh_simulation_task_buttons()

    def _on_simulation_start(self):
        if self.runtime_mode != SIM_MODE:
            self._append_simulation_log('请先切换到 sim 模式，再启动经典 Isaac Sim。')
            return
        if self.simulation_backend != ISAACSIM_BACKEND:
            self._append_simulation_log('当前选择的是 IsaacLab-Arena；请使用 Arena 启动卡片。')
            return
        if self._isaacsim_launch_is_active() and not self.isaacsim_runner.is_running:
            self._append_simulation_log('本机已有 Isaac Sim 在运行；为避免重复启动，请直接使用当前仿真。')
            return
        if self.arena_kit_runner.is_running or self.arena_ros_runner.is_running:
            self._append_simulation_log('Arena VR 任务运行期间不能再启动经典 Isaac Sim。')
            return
        if not self._isaacsim_preflight_passed:
            self._append_simulation_log('请先通过运行前环境检查。')
            return
        self._save_simulation_profile()
        self._single_entry_launch_pending = False
        self._isaacsim_optional_services_started = False
        try:
            self.isaacsim_runner.start(self._simulation_config())
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'仿真未启动：{exc}')
            self.simulation_status_label.setText('启动失败 · 查看日志')

    def _append_simulation_log(self, text: str):
        self.simulation_log_view.append(text)
        self.simulation_log_view.moveCursor(QTextCursor.End)
        diagnostic_view = getattr(self, 'simulation_configuration_log', None)
        if diagnostic_view is not None and diagnostic_view is not self.simulation_log_view:
            diagnostic_view.append(text)
            diagnostic_view.moveCursor(QTextCursor.End)

    def _append_simulation_sensor_log(self, text: str):
        view = getattr(self, 'sensor_log_view', None)
        if view is None:
            return
        view.append(text)
        view.moveCursor(QTextCursor.End)

    def _on_camera_preview_error(self, message: str):
        if self.runtime_mode == SIM_MODE:
            self._append_simulation_sensor_log(f'[ERR] {message}')
            return
        self._sensor_log_err(message)

    def _on_camera_preview_error(self, message: str):
        if self.runtime_mode == SIM_MODE:
            self._append_simulation_sensor_log(f'[ERR] {message}')
            return
        self._sensor_log_err(message)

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
        elif state == 'running' and self.simulation_backend == ISAACSIM_BACKEND:
            QTimer.singleShot(0, self._start_selected_isaacsim_optional_services)

    def _start_selected_isaacsim_optional_services(self):
        if (
            self.runtime_mode != SIM_MODE
            or self.simulation_backend != ISAACSIM_BACKEND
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

    def _simulation_task_runners(self):
        return (
            self.simulation_vr_runner,
            self.simulation_record_preflight_runner,
            self.simulation_record_runner,
            self.simulation_inference_preflight_runner,
            self.simulation_inference_runner,
            self.simulation_rviz_runner,
            self.simulation_video_runner,
            self.simulation_localization_runner,
            self.simulation_sensor_runner,
            self.scene_task_runner,
            self.arena_kit_runner,
            self.arena_ros_runner,
            self.arena_preflight_runner,
            self.arena_export_runner,
            self.isaaclab_preflight_runner,
            self.isaaclab_worker_runner,
        )

    def _refresh_simulation_sensor_controls(self):
        if not hasattr(self, 'sim_sensor_controls'):
            return
        active = self.runtime_mode == 'sim' and self._isaacsim_launch_is_active()
        task_busy = any(runner.is_running for runner in (
            self.simulation_record_preflight_runner,
            self.simulation_record_runner,
            self.simulation_inference_preflight_runner,
            self.simulation_inference_runner,
        ))
        available = active and self._simulation_sensor_ready and not task_busy
        request_busy = self.simulation_sensor_runner.is_running
        batch_busy = self._simulation_sensor_batch_action is not None
        local_preview = self.simulation_target_combo.currentData() == 'local'
        for sensor_id, control in self.sim_sensor_controls.items():
            state = self._simulation_sensor_states.get(sensor_id, 'inactive')
            cleanup_required = sensor_id in self._simulation_sensor_cleanup_required
            control.setEnabled(
                available and not request_busy and not batch_busy
                and state != 'unavailable'
            )
            control.setText(
                '销毁传感器' if state == 'active' else
                '重试清理' if cleanup_required else '创建传感器'
            )
            preview = self.sim_sensor_preview_checks.get(sensor_id)
            if preview is not None and self.runtime_mode == 'sim':
                if not local_preview and preview.isChecked():
                    blocker = QSignalBlocker(preview)
                    preview.setChecked(False)
                    del blocker
                preview.setEnabled(
                    available and not request_busy and not batch_busy
                    and state == 'active' and local_preview
                )
                preview.setToolTip(
                    '' if local_preview else
                    '远程仿真使用 ROS_LOCALHOST_ONLY 隔离；暂不支持跨主机实时预览。'
                )
        if self.runtime_mode == SIM_MODE:
            for controls in self.camera_controls.values():
                controls['enabled'].setEnabled(not batch_busy)
            selected = tuple(
                f'camera_{key}' for key, controls in self.camera_controls.items()
                if controls['enabled'].isChecked()
            )
            startable = any(
                self._simulation_sensor_states.get(sensor_id, 'inactive') in {'inactive', 'error'}
                and sensor_id not in self._simulation_sensor_cleanup_required
                for sensor_id in selected
            )
            stoppable = any(
                self._simulation_sensor_states.get(sensor_id) == 'active'
                or sensor_id in self._simulation_sensor_cleanup_required
                for sensor_id in selected
            )
            can_control_cameras = available and not request_busy and not batch_busy
            self.btn_camera_ros.setEnabled(can_control_cameras and startable)
            self.btn_camera_stop.setEnabled(can_control_cameras and stoppable)
            radar_sensors = ('lidar', 'imu')
            radar_startable = any(
                self._simulation_sensor_states.get(sensor_id, 'inactive') in {'inactive', 'error'}
                and sensor_id not in self._simulation_sensor_cleanup_required
                for sensor_id in radar_sensors
            )
            radar_stoppable = any(
                self._simulation_sensor_states.get(sensor_id) == 'active'
                or sensor_id in self._simulation_sensor_cleanup_required
                for sensor_id in radar_sensors
            )
            can_control_radar = can_control_cameras and not self.simulation_localization_runner.is_running
            self.btn_lidar.setEnabled(can_control_radar and radar_startable)
            self.btn_lidar_stop.setEnabled(can_control_radar and radar_stoppable)
            localization_running = self.simulation_localization_runner.is_running
            localization_ready = all(
                self._simulation_sensor_states.get(sensor_id) == 'active'
                for sensor_id in radar_sensors
            )
            self.btn_fast_lio_start.setEnabled(
                available and not request_busy and not localization_running
                and not batch_busy and localization_ready
            )
            self.btn_fast_lio_stop.setEnabled(localization_running)
            self.sensor_localization_mode.setEnabled(not localization_running)
        self.btn_simulation_sensor_refresh.setEnabled(active and not request_busy)
        if self.runtime_mode == 'sim':
            self._refresh_sensor_runtime_statuses(write_log=False)
        self._refresh_simulation_video_controls()

    def _refresh_simulation_sensor_status(self):
        if (
            self.runtime_mode != 'sim'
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
            action == 'destroy'
            and self.simulation_video_runner.is_running
            and sensor_id.startswith('camera_')
            and self.camera_controls[sensor_id.removeprefix('camera_')]['video'].isChecked()
        ):
            self._append_simulation_sensor_log(
                '该相机正在向 VR 图传；请先停止图传，再销毁相机。'
            )
            return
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
            self._append_simulation_sensor_log(
                f'请求{("创建" if action == "create" else "销毁")}传感器：{sensor_id}'
            )
            self._start_simulation_sensor_request(
                {'kind': 'lifecycle', 'sensor_id': sensor_id, 'action': action}, command
            )
        except (ValueError, RuntimeError, OSError) as exc:
            message = f'传感器 {sensor_id} {action} 失败：{exc}'
            self._append_simulation_log(message)
            self._append_simulation_sensor_log(f'[ERR] {message}')
        self._refresh_simulation_sensor_controls()

    def _on_simulation_camera_batch(self, action: str):
        selected = tuple(
            f'camera_{key}' for key, controls in self.camera_controls.items()
            if controls['enabled'].isChecked()
        )
        self._on_simulation_sensor_batch(selected, action, '所选仿真相机')

    def _on_simulation_radar_batch(self, action: str):
        self._on_simulation_sensor_batch(
            ('lidar', 'imu'), action, '仿真雷达/IMU'
        )

    def _on_simulation_sensor_batch(
        self, sensor_ids: tuple[str, ...], action: str, label: str
    ):
        if action not in {'create', 'destroy'}:
            return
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
        if self.simulation_sensor_runner.is_running or self._simulation_sensor_batch_action:
            return

        selected = list(sensor_ids)
        if not selected:
            self._append_simulation_sensor_log('请先选择至少一路传感器。')
            return
        if (
            self.simulation_localization_runner.is_running
            and any(sensor_id in {'lidar', 'imu'} for sensor_id in selected)
        ):
            self._append_simulation_sensor_log(
                'FAST-LIO 正在运行；请先停止定位/建图，再更改雷达或 IMU。'
            )
            return
        if action == 'create':
            cleanup = [
                sensor_id for sensor_id in selected
                if sensor_id in self._simulation_sensor_cleanup_required
            ]
            targets = [
                sensor_id for sensor_id in selected
                if self._simulation_sensor_states.get(sensor_id, 'inactive') in {'inactive', 'error'}
                and sensor_id not in self._simulation_sensor_cleanup_required
            ]
            if not targets:
                message = (
                    f'{label}存在未清理资源；请先停止并重试清理。'
                    if cleanup else f'{label}均已启动，无需重复创建。'
                )
                self._append_simulation_sensor_log(message)
                return
        else:
            targets = [
                sensor_id for sensor_id in selected
                if self._simulation_sensor_states.get(sensor_id) == 'active'
                or sensor_id in self._simulation_sensor_cleanup_required
            ]
            if not targets:
                self._append_simulation_sensor_log(f'{label}当前没有运行中的传感器。')
                return

        # Sensor topology is part of the recording/inference preflight.
        self._simulation_record_preflight_passed = False
        self._simulation_inference_preflight_passed = False
        self._invalidate_data_preflight()
        self._simulation_sensor_batch_action = action
        self._simulation_sensor_batch_queue = list(targets)
        self._simulation_sensor_batch_failures = []
        self._simulation_sensor_batch_label = label
        sensor_names = {
            'camera_head': '头部相机', 'camera_left': '左手相机',
            'camera_right': '右手相机', 'camera_base': '底盘相机',
            'lidar': '雷达', 'imu': 'IMU',
        }
        names = '、'.join(sensor_names.get(sensor_id, sensor_id) for sensor_id in targets)
        action_label = '启动' if action == 'create' else '停止'
        self._append_simulation_sensor_log(f'批量{action_label}{label}：{names}。')
        self._continue_simulation_sensor_batch()

    def _continue_simulation_sensor_batch(self):
        action = self._simulation_sensor_batch_action
        if action is None or self.simulation_sensor_runner.is_running:
            return
        if (
            self._simulation_stop_pending
            or not self._isaacsim_launch_is_active()
            or not self._simulation_sensor_ready
        ):
            self._simulation_sensor_batch_failures.append('Isaac Sim 或传感器接口已不可用')
            self._simulation_sensor_batch_queue.clear()

        if action == 'destroy' and self.simulation_video_runner.is_running:
            video_cameras = {
                f'camera_{key}' for key, controls in self.camera_controls.items()
                if controls['video'].isChecked()
            }
            if any(sensor_id in video_cameras for sensor_id in self._simulation_sensor_batch_queue):
                self._append_simulation_sensor_log('正在停止所选相机使用的 VR 图传，然后继续批量停止相机…')
                self._simulation_video_stop_requested = True
                self.simulation_video_runner.stop()
                return

        if self._simulation_sensor_batch_queue:
            sensor_id = self._simulation_sensor_batch_queue.pop(0)
            try:
                command = IsaacSimCommandBuilder.build_sensor_lifecycle(
                    self._simulation_config(), sensor_id, action
                )
            except (ValueError, RuntimeError, OSError) as exc:
                message = f'传感器 {sensor_id} {action} 失败：{exc}'
                self._simulation_sensor_batch_failures.append(message)
                self._append_simulation_sensor_log(f'[ERR] {message}')
                self._continue_simulation_sensor_batch()
                return
            self._append_simulation_sensor_log(
                f"请求{('创建' if action == 'create' else '销毁')}传感器：{sensor_id}"
            )
            self._start_simulation_sensor_request(
                {
                    'kind': 'lifecycle', 'sensor_id': sensor_id,
                    'action': action, 'sensor_batch': True,
                },
                command,
            )
            return

        self._simulation_sensor_batch_action = None
        self._simulation_sensor_batch_queue = []
        label = self._simulation_sensor_batch_label
        if self._simulation_sensor_batch_failures:
            details = '；'.join(self._simulation_sensor_batch_failures)
            self._append_simulation_sensor_log(f'[ERR] {label}批量操作部分失败：{details}')
        else:
            result = f'{label}已全部创建。' if action == 'create' else f'{label}已全部停止。'
            self._append_simulation_sensor_log(result)
        had_failures = bool(self._simulation_sensor_batch_failures)
        self._simulation_sensor_batch_failures = []
        self._simulation_sensor_batch_label = ''
        self._refresh_simulation_sensor_controls()
        self._refresh_simulation_task_buttons()
        if had_failures:
            self._refresh_simulation_sensor_status()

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
                message = (
                    f"传感器 {operation['sensor_id']} {operation['action']} 失败（退出码 {code}）："
                    f"{output or '控制接口暂不可用'}"
                )
                self._append_simulation_log(message)
                self._append_simulation_sensor_log(f'[ERR] {message}')
                if operation.get('sensor_batch'):
                    self._simulation_sensor_batch_failures.append(message)
            elif not self._simulation_sensor_ready:
                self.sim_sensor_core_status.setText(
                    '等待机器人与传感器控制接口就绪…'
                )
            self._refresh_simulation_sensor_controls()
            if isinstance(operation, dict) and operation.get('sensor_batch'):
                self._continue_simulation_sensor_batch()
            return
        try:
            response = json.loads(output)
            if not isinstance(response, dict):
                raise ValueError('控制接口返回格式无效')
        except (json.JSONDecodeError, ValueError) as exc:
            message = f'传感器控制接口返回无效数据：{exc}'
            self._append_simulation_log(message)
            self._append_simulation_sensor_log(f'[ERR] {message}')
            self._refresh_simulation_sensor_controls()
            if isinstance(operation, dict) and operation.get('sensor_batch'):
                self._simulation_sensor_batch_failures.append(message)
                self._continue_simulation_sensor_batch()
            return

        if isinstance(operation, dict) and operation.get('kind') == 'lifecycle':
            action_label = '已创建' if operation.get('action') == 'create' else '已销毁'
            self._append_simulation_sensor_log(
                f"{operation['sensor_id']} {action_label}。"
            )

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
                    control.setToolTip('当前仿真机器配置未注册此传感器')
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
        self._refresh_simulation_video_controls()
        if isinstance(operation, dict) and operation.get('sensor_batch'):
            self._continue_simulation_sensor_batch()

    def _refresh_simulation_video_controls(self):
        if not hasattr(self, 'btn_video_start') or not hasattr(self, 'simulation_video_runner'):
            return
        if self.runtime_mode != SIM_MODE:
            return
        running = self.simulation_video_runner.is_running
        for button in (
            self.btn_video_head, self.btn_video_left,
            self.btn_video_right, self.btn_video_base,
        ):
            button.setEnabled(not running)
        selected = {
            key for key, button in (
                ('head', self.btn_video_head), ('left', self.btn_video_left),
                ('right', self.btn_video_right), ('base', self.btn_video_base),
            ) if button.isChecked()
        }
        cameras_active = bool(selected) and all(
            self._simulation_sensor_states.get(f'camera_{key}') == 'active'
            for key in selected
        )
        can_start = (
            self._isaacsim_launch_is_active()
            and self._simulation_sensor_ready
            and cameras_active
            and not running
            and not self.simulation_sensor_runner.is_running
        )
        self.btn_video_start.setEnabled(can_start)
        self.btn_video_stop.setEnabled(running)

    def _simulation_tasks_busy(self) -> bool:
        return any(runner.is_running for runner in self._simulation_task_runners())

    def _on_arena_debug_tools_toggled(self, expanded: bool) -> None:
        toggle = getattr(self, 'arena_debug_tools_toggle', None)
        capture_card = getattr(self, 'arena_capture_card', None)
        if toggle is not None:
            toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        if capture_card is not None:
            capture_card.setVisible(False)

    def _refresh_simulation_task_buttons(self):
        if not hasattr(self, 'btn_simulation_vr_start'):
            return
        simulation_mode = self.runtime_mode == 'sim'
        arena_mode = simulation_mode and self.simulation_backend == ARENA_BACKEND
        simulation_active = simulation_mode and self._isaacsim_launch_is_active()
        isaaclab_worker_running = self.isaaclab_worker_runner.is_running
        isaaclab_preflight_running = self.isaaclab_preflight_runner.is_running
        session_configuration_frozen = (
            isaaclab_worker_running
            or isaaclab_preflight_running
            or self._single_entry_launch_pending
        )
        frozen_configuration_widgets = [
            getattr(self, name, None)
            for name in (
                'simulation_target_combo',
                'btn_simulation_machine_config',
                'sim_control_spin',
                'sim_render_spin',
                'sim_physics_spin',
                'sim_gpu_combo',
                'sim_headless_check',
                'simulation_rviz_optional_check',
                'sim_dataset_root_edit',
                'single_entry_dataset_id_edit',
                'single_entry_dataset_root_edit',
                'single_entry_output_fps_combo',
                'scene_embodiment_combo',
                'scene_environment_combo',
                'scene_task_combo',
                'sim_localization_source_combo',
                'sim_localization_frequency_combo',
            )
        ]
        for widget in frozen_configuration_widgets:
            if widget is not None:
                widget.setEnabled(not session_configuration_frozen)
        for controls in self.camera_controls.values():
            controls['enabled'].setEnabled(not session_configuration_frozen)
            controls['frequency'].setEnabled(not session_configuration_frozen)
        for controls in self.sim_sensor_configuration_controls.values():
            controls['enabled'].setEnabled(not session_configuration_frozen)
            controls['frequency'].setEnabled(not session_configuration_frozen)
        for controls in self.sim_tactile_controls.values():
            controls['enabled'].setEnabled(not session_configuration_frozen)
            controls['frequency'].setEnabled(not session_configuration_frozen)
        # The unified Isaac Lab worker is the only formal simulation entry.
        # Keep the legacy ROS/IsaacSim launch controls out of the user flow.
        self.simulation_robot_control_card.setVisible(False)
        if hasattr(self, 'simulation_vr_input_card'):
            self.simulation_vr_input_card.setVisible(False)
        for widget in (
            getattr(self, 'data_config_card', None),
            getattr(self, 'data_collection_controls_card', None),
        ):
            if widget is not None:
                widget.setVisible(not simulation_mode)
        data_collection_log = getattr(self, 'data_collection_log_card', None)
        if data_collection_log is not None:
            data_collection_log.setVisible(True)
        for widget in (
            getattr(self, 'single_entry_session_card', None),
            getattr(self, 'single_entry_session_controls', None),
        ):
            if widget is not None:
                widget.setVisible(simulation_mode)
        arena_debug_toggle = getattr(self, 'arena_debug_tools_toggle', None)
        if arena_debug_toggle is not None:
            arena_debug_toggle.setVisible(False)
            if arena_debug_toggle.isChecked():
                previous_block_state = arena_debug_toggle.blockSignals(True)
                arena_debug_toggle.setChecked(False)
                arena_debug_toggle.blockSignals(previous_block_state)
        arena_debug_warning = getattr(self, 'arena_debug_tools_warning', None)
        if arena_debug_warning is not None:
            arena_debug_warning.setVisible(False)
        arena_capture_card = getattr(self, 'arena_capture_card', None)
        if arena_capture_card is not None:
            arena_capture_card.setVisible(False)
        inference_runtime_active = simulation_active if simulation_mode else True
        vr_running = self.simulation_vr_runner.is_running
        record_running = self.simulation_record_runner.is_running
        record_checking = self.simulation_record_preflight_runner.is_running
        inference_running = self.simulation_inference_runner.is_running
        inference_checking = self.simulation_inference_preflight_runner.is_running
        sensor_control_busy = self.simulation_sensor_runner.is_running
        scene_loading = self.scene_task_runner.is_running
        arena_kit_running = self.arena_kit_runner.is_running
        arena_ros_running = self.arena_ros_runner.is_running
        arena_running = arena_kit_running or arena_ros_running
        data_runtime_active = simulation_active if simulation_mode else True
        task_busy = (
            record_running or record_checking or inference_running
            or inference_checking or sensor_control_busy or scene_loading or arena_running
        )
        if hasattr(self, 'btn_single_entry_session_start'):
            formal_capture_available = simulation_mode
            self.btn_single_entry_session_start.setEnabled(
                formal_capture_available
                and not isaaclab_worker_running
                and not isaaclab_preflight_running
                and not self._single_entry_launch_pending
                and not task_busy
            )
            self.btn_single_entry_session_start.setText('启动采集环境')
            self.btn_single_entry_session_stop.setEnabled(
                simulation_mode and isaaclab_worker_running
            )
            self.single_entry_teleop_combo.setEnabled(
                simulation_mode and not isaaclab_worker_running
                and not isaaclab_preflight_running
            )
        for button in (
            getattr(self, 'btn_single_entry_episode_start', None),
            getattr(self, 'btn_single_entry_episode_save', None),
            getattr(self, 'btn_single_entry_episode_export_retry', None),
            getattr(self, 'btn_single_entry_episode_discard', None),
            getattr(self, 'btn_single_entry_environment_reset', None),
        ):
            if button is not None and not simulation_mode:
                button.setEnabled(False)
        if hasattr(self, 'unified_session_state'):
            self.unified_session_state.setText(
                self.simulation_status_label.text() if hasattr(self, 'simulation_status_label')
                else '尚未完成环境检查'
            )
        if hasattr(self, 'unified_session_selection'):
            scene_id = (
                self.scene_environment_combo.currentData()
                if hasattr(self, 'scene_environment_combo') else '未选择'
            )
            task_id = (
                self.scene_task_combo.currentData()
                if hasattr(self, 'scene_task_combo') else '未选择'
            )
            self.unified_session_selection.setText(
                f'OpenFleX · Scene={scene_id or "未选择"} · Task={task_id or "未选择"} · '
                '传感器由传感配置页统一冻结'
            )
        real_record_running = self._process_running(self._proc_data_collection)
        if hasattr(self, 'inference_sensor_condition_labels'):
            self._refresh_inference_sensor_readiness()

        self.btn_simulation_vr_start.setEnabled(
            simulation_active and not vr_running and not task_busy
        )
        self.btn_simulation_vr_stop.setEnabled(vr_running and not record_running)
        # Legacy Isaac Sim/ROS launch entry points remain available to CLI
        # diagnostics only; the GUI must not start a second Kit or sidecar stack.
        self.btn_simulation_vr_start.setEnabled(False)
        self.btn_simulation_vr_stop.setEnabled(False)
        if hasattr(self, 'btn_simulation_rviz_start'):
            rviz_running = self.simulation_rviz_runner.is_running
            self.btn_simulation_rviz_start.setEnabled(False)
            self.btn_simulation_rviz_stop.setEnabled(False)
            sensor_options_enabled = False
            self.simulation_rviz_show_cameras.setEnabled(sensor_options_enabled)
            self.simulation_rviz_show_lidar.setEnabled(sensor_options_enabled)
            if rviz_running:
                self.simulation_rviz_status.setText('RViz 运行中')
            elif simulation_mode:
                self.simulation_rviz_status.setText('未启动')
            else:
                self.simulation_rviz_status.setText('仿真模式可用')
        if hasattr(self, 'btn_simulation_start'):
            self.btn_simulation_start.setEnabled(False)
        if hasattr(self, 'btn_simulation_preflight'):
            self.btn_simulation_preflight.setEnabled(False)
        if hasattr(self, 'btn_arena_start_all'):
            classic_tasks_busy = any(runner.is_running for runner in (
                self.simulation_vr_runner,
                self.simulation_record_preflight_runner,
                self.simulation_record_runner,
                self.simulation_inference_preflight_runner,
                self.simulation_inference_runner,
                self.simulation_rviz_runner,
                self.simulation_video_runner,
                self.simulation_localization_runner,
                self.simulation_sensor_runner,
                self.scene_task_runner,
                self.arena_preflight_runner,
                self.arena_export_runner,
            ))
            arena_allowed = False
            self.arena_control_panel.set_start_availability(
                arena_allowed, arena_kit_running, arena_ros_running
            )
            self.arena_control_panel.set_task_state(
                arena_kit_running,
                arena_ros_running,
                kit_state=self._arena_component_states.get("kit", "idle"),
                ros_state=self._arena_component_states.get("ros", "idle"),
            )
            if self._arena_restart_pending:
                self.arena_control_panel.scene_combo.setEnabled(False)
                self.arena_control_panel.task_combo.setEnabled(False)
                self.arena_control_panel.camera_stream_check.setEnabled(False)
            self.arena_control_panel.set_classic_import_availability(
                simulation_active
                and not task_busy
                and not real_record_running
                and not arena_running
            )
        if hasattr(self, 'btn_data_collection_start'):
            self.btn_data_collection_start.setEnabled(
                not simulation_mode and data_runtime_active
                and not record_running and not record_checking
                and not inference_running and not inference_checking and not scene_loading
                and not (vr_running and self._simulation_record_start_pending)
            )
        if hasattr(self, 'simulation_vr_input_source_combo'):
            self.simulation_vr_input_source_combo.setEnabled(
                simulation_mode and not vr_running and not record_running
                and not record_checking
            )
            self.btn_data_simulation_vr_stop.setEnabled(
                simulation_mode and vr_running and not record_running
            )
            self._refresh_simulation_vr_input_status()
        if hasattr(self, 'scene_task_apply_button'):
            can_load_scene = (
                simulation_active and not task_busy and not arena_running
                and not real_record_running
            )
            self.scene_task_apply_button.setEnabled(can_load_scene)
            self.scene_task_reload_button.setEnabled(
                can_load_scene and self._active_scene_task is not None
            )
            self._update_active_scene_task_label()
            self.active_scene_task_label.setVisible(simulation_mode)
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
                    status = '请在“传感启动”页面开启所需传感器，并等待输入消息就绪。'
                elif vr_running or record_running or real_record_running:
                    status = '请先停止遥操作或数据采集。'
                else:
                    status = '推理条件已满足，可以开始。'
                self.inference_runtime_status.setText(
                    f"{'仿真模式：' if simulation_mode else ''}{status}"
                )
        if hasattr(self, 'simulation_vr_status'):
            if not simulation_mode:
                status = '仿真模式可用'
            elif not simulation_active:
                status = 'Isaac Sim 未运行'
            elif vr_running:
                status = (
                    '模拟 VR 运行中 · 自动输入'
                    if self._simulation_vr_input_mode == 'simulated'
                    else 'VR 运行中 · 等待头显'
                )
            else:
                status = 'Isaac Sim 运行中'
            self.simulation_vr_status.setText(status)
        if hasattr(self, 'arena_kit_status'):
            self.arena_control_panel.set_task_state(
                arena_kit_running,
                arena_ros_running,
                kit_state=self._arena_component_states.get('kit', 'idle'),
                ros_state=self._arena_component_states.get('ros', 'idle'),
            )
        backend_status = getattr(self, 'simulation_backend_status', None)
        if backend_status is not None:
            if self.simulation_backend == ARENA_BACKEND:
                state_labels = {
                    'idle': '未启动', 'starting': '启动中', 'running': '运行中',
                    'stopping': '停止中', 'error': '失败 · 查看日志',
                }
                kit_state = self._arena_component_states.get('kit', 'idle')
                ros_state = self._arena_component_states.get('ros', 'idle')
                component_states = {kit_state, ros_state}
                if 'stopping' in component_states:
                    activity = '停止中'
                elif 'starting' in component_states:
                    activity = '启动中'
                elif arena_kit_running or arena_ros_running or 'running' in component_states:
                    activity = '运行中'
                elif 'error' in component_states:
                    activity = '失败 · 查看日志'
                else:
                    activity = '未启动'
                backend_status.setText(
                    f'已选择 IsaacLab-Arena · {activity}；'
                    f'Kit：{state_labels.get(kit_state, kit_state)}，'
                    f'本机 VR-UDP 控制：{state_labels.get(ros_state, ros_state)}。'
                )
            else:
                backend_status.setText(
                    f'已选择 Isaac Sim · ROS 2 · '
                    f'{"运行中" if simulation_active else "未启动"}；'
                    f'Isaac Sim：{self.simulation_status_label.text()}，'
                    f'VR-ROS2：{"运行中" if self.simulation_vr_runner.is_running else "未启动"}，'
                    f'RViz：{"运行中" if self.simulation_rviz_runner.is_running else "未启动"}。'
                )
        backend_locked = (
            self.isaacsim_runner.is_running
            or arena_kit_running
            or arena_ros_running
            or self.arena_preflight_runner.is_running
            or self.arena_export_runner.is_running
            or self._simulation_tasks_busy()
        )
        for button in getattr(self, 'simulation_backend_buttons', {}).values():
            button.setEnabled(not backend_locked)
        if simulation_mode and hasattr(self, 'runtime_mode_status'):
            if simulation_active:
                runtime_status = '仿真运行中 · 真机已锁定'
            elif arena_kit_running:
                runtime_status = 'Arena 仿真运行中 · 真机已锁定'
            elif arena_ros_running:
                runtime_status = 'Arena VR 桥运行中 · 真机已锁定'
            else:
                runtime_status = '仿真未启动 · 真机已锁定'
            self.runtime_mode_status.setText(runtime_status)
        self._refresh_simulation_sensor_controls()

    def _arena_start_block_reason(self) -> str | None:
        if self.runtime_mode != SIM_MODE:
            return '请先切换到仿真模式；Arena 后端不会在真机模式下启动。'
        if self.simulation_backend != ARENA_BACKEND:
            return '当前选择的是 Isaac Sim · ROS 2；请先选择 IsaacLab-Arena 后端。'
        if self._isaacsim_launch_is_active():
            return '请先停止上方经典 Isaac Sim，再启动 Arena，避免同时占用 GPU/Kit。'
        if any(runner.is_running for runner in (
            self.simulation_vr_runner,
            self.simulation_record_preflight_runner,
            self.simulation_record_runner,
            self.simulation_inference_preflight_runner,
            self.simulation_inference_runner,
            self.simulation_rviz_runner,
            self.simulation_video_runner,
            self.simulation_sensor_runner,
            self.scene_task_runner,
            self.arena_export_runner,
        )):
            return '请先停止上方仿真遥操作、采集、推理、传感器或数据导出任务。'
        return None

    def _on_arena_start_all(self):
        external_input = self.arena_capture_vr_input_combo.currentData() == 'external'
        if external_input:
            blocker = QSignalBlocker(self.arena_control_panel.arena_vr_udp_optional_check)
            self.arena_control_panel.arena_vr_udp_optional_check.setChecked(True)
            del blocker
        self.arena_runtime_controller.start_all(
            self._arena_start_block_reason(),
            enable_vr_udp=(
                self.arena_control_panel.arena_vr_udp_optional_check.isChecked()
                or external_input
            ),
            synthetic_vr=not external_input,
        )
        if self.arena_kit_runner.is_running:
            self._arena_running_selection = self._arena_capture_current_selection()

    def _arena_capture_current_selection(self) -> dict:
        panel = self.arena_control_panel
        return {
            'scene': panel.scene_combo.currentData(),
            'task': panel.task_combo.currentData(),
            'cameras': panel.camera_stream_check.isChecked(),
            'camera_hz': panel.camera_stream_hz,
            'randomization': panel.reset_randomization,
            'input': self.arena_capture_vr_input_combo.currentData(),
            'vr_udp': panel.arena_vr_udp_optional_check.isChecked(),
        }

    def _restore_arena_capture_selection(self, selection: dict | None) -> None:
        if not selection:
            return
        panel = self.arena_control_panel
        blocker = QSignalBlocker(panel.scene_combo)
        scene_index = panel.scene_combo.findData(selection.get('scene'))
        if scene_index >= 0:
            panel.scene_combo.setCurrentIndex(scene_index)
        del blocker
        panel._populate_tasks(preferred_task=selection.get('task'))
        task_index = panel.task_combo.findData(selection.get('task'))
        if task_index >= 0:
            blocker = QSignalBlocker(panel.task_combo)
            panel.task_combo.setCurrentIndex(task_index)
            del blocker
        blocker = QSignalBlocker(panel.camera_stream_check)
        panel.camera_stream_check.setChecked(bool(selection.get('cameras')))
        del blocker
        blocker = QSignalBlocker(panel.camera_stream_hz_spin)
        panel.camera_stream_hz_spin.setValue(
            self._bounded_int(selection.get('camera_hz', 15), 15, 1, 60)
        )
        del blocker
        panel.set_reset_randomization(selection.get('randomization', {}))
        blocker = QSignalBlocker(self.arena_capture_vr_input_combo)
        source_index = self.arena_capture_vr_input_combo.findData(selection.get('input'))
        if source_index >= 0:
            self.arena_capture_vr_input_combo.setCurrentIndex(source_index)
        del blocker
        blocker = QSignalBlocker(panel.arena_vr_udp_optional_check)
        panel.arena_vr_udp_optional_check.setChecked(bool(selection.get('vr_udp')))
        del blocker

    def _request_arena_capture_restart(
        self, reason: str, *, require_vr_udp: bool = False
    ) -> bool:
        if not self.arena_kit_runner.is_running:
            if require_vr_udp:
                blocker = QSignalBlocker(self.arena_control_panel.arena_vr_udp_optional_check)
                self.arena_control_panel.arena_vr_udp_optional_check.setChecked(True)
                del blocker
            return True
        if self._arena_restart_pending:
            return False
        if self._arena_capture_status.get('recording'):
            QMessageBox.warning(
                self,
                'Episode 正在采集',
                '请先保存或丢弃当前 Episode，再更改 Arena 场景、任务、相机或 VR 输入。',
            )
            self._restore_arena_capture_selection(self._arena_running_selection)
            return False

        proposed_selection = self._arena_capture_current_selection()
        enable_vr_udp = bool(
            require_vr_udp
            or self.arena_control_panel.arena_vr_udp_optional_check.isChecked()
        )
        answer = QMessageBox.question(
            self,
            '重新启动 Arena',
            f'{reason}\n当前 Kit 将安全停止后按新配置重新启动。继续吗？',
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self._restore_arena_capture_selection(self._arena_running_selection)
            return False
        if require_vr_udp:
            blocker = QSignalBlocker(self.arena_control_panel.arena_vr_udp_optional_check)
            self.arena_control_panel.arena_vr_udp_optional_check.setChecked(True)
            del blocker
            proposed_selection['vr_udp'] = True
        self._arena_restart_pending = True
        self._arena_restart_enable_vr_udp = enable_vr_udp
        self._arena_restart_selection = proposed_selection
        self._append_simulation_log(f'[Arena] {reason}；正在停止当前场景以安全重载。')
        self.arena_runtime_controller.stop_all()
        return True

    def _on_arena_scene_task_changed(self):
        if not self.arena_kit_runner.is_running or self._arena_restart_pending:
            return
        current = self._arena_capture_current_selection()
        previous = self._arena_running_selection or {}
        if current.get('scene') != previous.get('scene') or current.get('task') != previous.get('task'):
            self._request_arena_capture_restart('所选 Arena 场景/任务已更改')
        elif current.get('randomization') != previous.get('randomization'):
            self._request_arena_capture_restart('Arena 每次复位的随机化选项已更改')

    def _on_arena_sensor_configuration_changed(self):
        if not self.arena_kit_runner.is_running or self._arena_restart_pending:
            return
        current = self._arena_capture_current_selection()
        previous = self._arena_running_selection or {}
        if (
            current.get('cameras') != previous.get('cameras')
            or current.get('camera_hz') != previous.get('camera_hz')
        ):
            self._request_arena_capture_restart('Arena 相机配置/采集频率已更改')

    def _on_arena_vr_input_source_changed(self, _index: int):
        if not hasattr(self, 'arena_control_panel'):
            return
        external = self.arena_capture_vr_input_combo.currentData() == 'external'
        bridge_check = self.arena_control_panel.arena_vr_udp_optional_check
        blocker = QSignalBlocker(bridge_check)
        bridge_check.setChecked(external)
        del blocker
        if not self.arena_kit_runner.is_running:
            bridge_check.setEnabled(external)
            return
        self._request_arena_capture_restart(
            'VR 输入来源已更改（模拟 VR / 外部 Pico）',
            require_vr_udp=external,
        )

    def _refresh_arena_capture_status(self) -> None:
        if not hasattr(self, 'arena_capture_status'):
            return
        if (
            self.runtime_mode != SIM_MODE
            or self.simulation_backend != ARENA_BACKEND
            or not self.arena_kit_runner.is_running
        ):
            self.arena_capture_status.setText('等待 Arena Kit 启动并连接本机控制接口。')
            self.arena_capture_start_button.setEnabled(False)
            self.arena_capture_save_button.setEnabled(False)
            self.arena_capture_discard_button.setEnabled(False)
            return
        request = urllib.request.Request(
            f'http://{ARENA_CAPTURE_API_HOST}:{ARENA_CAPTURE_API_PORT}/api/v1/status',
            headers={'Accept': 'application/json'},
        )
        try:
            with urllib.request.urlopen(request, timeout=0.25) as response:
                payload = json.loads(response.read().decode('utf-8'))
            if not isinstance(payload, dict) or payload.get('api_version') != 1:
                raise ValueError('采集控制 API 返回了不支持的版本。')
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            self.arena_capture_status.setText(
                f'Arena Kit 正在启动，等待本机采集接口：{exc}'
            )
            self.arena_capture_start_button.setEnabled(False)
            self.arena_capture_save_button.setEnabled(False)
            self.arena_capture_discard_button.setEnabled(False)
            return

        self._arena_capture_status = payload
        ready = bool(payload.get('ready'))
        recording = bool(payload.get('recording'))
        steps = int(payload.get('steps', 0) or 0)
        message = str(payload.get('message', '')).strip() or 'Arena 已就绪。'
        self.arena_capture_status.setText(
            f'{"就绪" if ready else "初始化中"} · {message}'
            + (f' · 已采集 {steps} 步' if recording else '')
        )
        self.arena_capture_start_button.setEnabled(ready and not recording)
        self.arena_capture_save_button.setEnabled(ready and recording and steps > 0)
        self.arena_capture_discard_button.setEnabled(ready and recording)
        saved_path = str(payload.get('last_saved_path', '')).strip()
        if saved_path:
            self.arena_last_episode_path.setText(saved_path)
            self.arena_export_button.setEnabled(
                self._arena_hdf5_path_is_valid(saved_path)
                and not self.arena_export_runner.is_running
            )

    def _send_arena_capture_command(self, action: str) -> None:
        if action not in {'start', 'save', 'discard'}:
            raise ValueError(f'unsupported Arena capture action: {action}')
        request = urllib.request.Request(
            f'http://{ARENA_CAPTURE_API_HOST}:{ARENA_CAPTURE_API_PORT}/api/v1/recording/{action}',
            data=b'{}',
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=0.5) as response:
                payload = json.loads(response.read().decode('utf-8'))
            if response.status != 202 or not payload.get('accepted'):
                raise RuntimeError(f'Arena 未接受采集命令：{payload}')
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as exc:
            self.arena_capture_status.setText(f'采集命令失败：{exc}')

    def _on_arena_capture_start(self):
        self._send_arena_capture_command('start')

    def _on_arena_capture_save(self):
        self._send_arena_capture_command('save')

    def _on_arena_capture_discard(self):
        self._send_arena_capture_command('discard')

    def _arena_export_task_description(self) -> str:
        task = self.arena_control_panel.selected_task_profile
        if task is not None:
            return task.description or task.name
        scene = self.arena_control_panel.selected_scene_profile
        return f'{scene.name} · NoTask' if scene is not None else 'OpenFlex Arena teleoperation'

    def _arena_machine_profile(self) -> dict:
        target_id = self.simulation_target_combo.currentData()
        return dict(self.simulation_targets.get(target_id, {}))

    def _arena_hdf5_path_is_valid(self, source: str) -> bool:
        value = str(source).strip()
        if not value or PurePosixPath(value).suffix.lower() not in {'.h5', '.hdf5'}:
            return False
        profile = self._arena_machine_profile()
        if not bool(profile.get('local', True)):
            root = PurePosixPath(str(profile.get('arena_hdf5_root', '')).strip())
            candidate = PurePosixPath(value)
            return root.is_absolute() and candidate.is_absolute() and candidate.is_relative_to(root)
        return Path(value).expanduser().is_file()

    def _arena_dataset_settings(self) -> tuple[str, str, str, str, dict, bool]:
        profile = self._arena_machine_profile()
        remote = not bool(profile.get('local', True))
        target_id = self.simulation_target_combo.currentData()
        saved = self.settings.value(self._simulation_profile_key(target_id), '', type=str)
        runtime_values = {}
        if saved:
            try:
                persisted = json.loads(saved)
                if isinstance(persisted, dict):
                    runtime_values.update(persisted)
            except (TypeError, json.JSONDecodeError):
                pass
        output_root = str(
            getattr(self, 'sim_dataset_root_edit', None).text().strip()
            if hasattr(self, 'sim_dataset_root_edit')
            else runtime_values.get('dataset_root', profile.get('dataset_root', ''))
        )
        if not output_root:
            if remote:
                raise ValueError('远端 LeRobot 数据集根目录未配置，请在机器配置中填写 dataset_root。')
            output_root = str(Path(_WORKSPACE_DIR) / 'datasets' / 'lerobot')
        arena_root = str(profile.get('arena_repo_root', '')).strip()
        arena_python = str(profile.get('arena_python_path', '')).strip()
        lerobot_python = str(profile.get('lerobot_python', '')).strip()
        return arena_root, arena_python, lerobot_python, output_root, profile, remote

    def _on_arena_export_lerobot(self):
        source = str(self._arena_capture_status.get('last_saved_path', '')).strip()
        repo_id = self.arena_export_repo_id_edit.text().strip()
        if not repo_id and source:
            repo_id = f'openflex/{Path(source).stem}'
            self.arena_export_repo_id_edit.setText(repo_id)
        try:
            if self.arena_export_runner.is_running:
                raise RuntimeError('已有 LeRobot 导出任务正在运行。')
            if not self._arena_hdf5_path_is_valid(source):
                raise ValueError('HDF5 文件不存在或不在当前机器配置的 Arena HDF5 目录下。')
            arena_root, arena_python, lerobot_python, output_root, profile, remote = (
                self._arena_dataset_settings()
            )
            common = dict(
                arena_root=arena_root,
                python_path=lerobot_python,
                hdf5_python_path=arena_python,
                source_hdf5=source,
                output_root=output_root,
                repo_id=repo_id,
                fps=int(self.arena_export_fps_combo.currentData()),
                task=self._arena_export_task_description(),
            )
            if remote:
                command = ArenaDatasetExportCommandBuilder.build_remote(
                    remote_profile=profile, **common
                )
                self._arena_export_destination = str(
                    PurePosixPath(output_root).joinpath(*repo_id.split('/'))
                )
            else:
                command = ArenaDatasetExportCommandBuilder.build(**common)
                self._arena_export_destination = (
                    Path(output_root).expanduser() / Path(*repo_id.split('/'))
                )
            self._arena_export_is_remote = remote
            self._arena_export_repo_id = repo_id
            self.arena_export_button.setEnabled(False)
            self.arena_export_status.setText(f'正在导出：{self._arena_export_destination}')
            if remote:
                self.arena_export_runner.start_remote(command)
            else:
                self.arena_export_runner.start_local(command, arena_root)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self.arena_export_status.setText(f'未启动导出：{exc}')

    def _on_arena_export_state_changed(self, state: str) -> None:
        if hasattr(self, 'arena_export_status') and state in {'running', 'stopping'}:
            self.arena_export_status.setText('LeRobot 导出运行中…')

    def _on_arena_export_finished(self, code: int) -> None:
        destination = self._arena_export_destination
        local_dataset_valid = (
            not self._arena_export_is_remote
            and isinstance(destination, Path)
            and (destination / 'meta' / 'info.json').is_file()
        )
        remote_dataset_valid = self._arena_export_is_remote and isinstance(destination, str)
        if code == 0 and (local_dataset_valid or remote_dataset_valid):
            destination_path = (
                str(destination.resolve()) if isinstance(destination, Path) else destination
            )
            self.training_dataset_edit.setText(destination_path)
            self.training_repo_id_edit.setText(self._arena_export_repo_id)
            training_server = self._simulation_training_server()
            server_index = self.training_server_combo.findData(training_server)
            if server_index < 0:
                self.training_server_combo.addItem(training_server['name'], training_server)
                server_index = self.training_server_combo.count() - 1
            self.training_server_combo.setCurrentIndex(server_index)
            self.training_dataset_remote_check.setChecked(not bool(training_server.get('local')))
            self.arena_export_status.setText(
                f'导出并验证成功：{destination_path}；已填入“模型训练”页。'
            )
        else:
            details = f'（退出码 {code}）' if code else '（LeRobot info.json 未生成）'
            self.arena_export_status.setText(f'LeRobot 导出失败 {details}，请查看仿真运行日志。')
        self.arena_export_button.setEnabled(
            self._arena_hdf5_path_is_valid(
                str(self._arena_capture_status.get('last_saved_path', ''))
            )
        )

    def _on_arena_import_to_classic_sim(self):
        if self.runtime_mode != SIM_MODE or not self._isaacsim_launch_is_active():
            message = '请先启动经典 Isaac Sim，再把 Arena 场景导入当前仿真。'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append(message)
            return
        if self.scene_task_runner.is_running or self._simulation_tasks_busy():
            message = '当前仿真任务仍在运行；请等采集、遥操作、传感器操作结束后再导入场景。'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append(message)
            return

        try:
            from .scene_task_runtime import ArenaSceneManifestCommandBuilder

            panel = self.arena_control_panel
            scene_profile = panel.selected_scene_profile
            task_profile = panel.selected_task_profile
            if scene_profile is None:
                raise ValueError('请选择一个 Arena 场景。')
            arena_root = Path(panel.repo_root).expanduser().resolve(strict=True)
            environments_root = (
                arena_root.parent / 'third_party' / 'IsaacLab-Arena'
                / 'isaaclab_arena_environments'
            ).resolve(strict=True)
            scene_path = scene_profile.source_path.resolve(strict=True)
            if not scene_path.is_relative_to(environments_root):
                raise ValueError('所选 Arena 场景不在只读上游配置目录内。')
            scene_relative = scene_path.relative_to(environments_root).as_posix()

            if task_profile is not None:
                task_path = task_profile.source_path.resolve(strict=True)
                if not task_path.is_relative_to(environments_root):
                    raise ValueError('所选 Arena 任务不在只读上游配置目录内。')
                task_relative = task_path.relative_to(environments_root).as_posix()
                task_profile_id = task_profile.task_id
            else:
                task_path = None
                task_relative = ''
                task_profile_id = f'{scene_profile.scene_id}_no_task'

            to_config_id = lambda value: 'arena_' + re.sub(
                r'[^a-z0-9_-]+', '_', value.lower()
            ).strip('_')
            scene_id = to_config_id(scene_profile.scene_id)
            task_id = to_config_id(task_profile_id)
            manifest_path = str(
                Path(tempfile.gettempdir())
                / f'mrs-openflex-arena-{uuid.uuid4().hex}.json'
            )
            simulation_task_config = self._simulation_task_config()
            command = ArenaSceneManifestCommandBuilder.build_export(
                python_path=panel.python_path,
                simulation_repo_root=str(arena_root.parent),
                scene_yaml=str(scene_path),
                task_yaml=str(task_path) if task_path is not None else '',
                scene_id=scene_id,
                task_id=task_id,
                source_scene_yaml=scene_relative,
                source_task_yaml=task_relative,
                output_path=manifest_path,
            )
            self._pending_arena_scene_export = {
                'manifest_path': manifest_path,
                'simulation_task_config': simulation_task_config,
                'scene_id': scene_id,
                'task_id': task_id,
            }
            message = (
                f'正在用 Arena 关系求解器解析 {scene_profile.name}'
                + (f' / {task_profile.name}' if task_profile is not None else '（NoTask）')
                + '，随后导入当前经典 Isaac Sim…'
            )
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append('[Arena → 经典 Isaac Sim] ' + message)
            self.scene_task_runner.start_local(command, str(arena_root))
            self._refresh_simulation_task_buttons()
        except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            pending = self._pending_arena_scene_export
            self._pending_arena_scene_export = None
            if pending is not None:
                Path(pending['manifest_path']).unlink(missing_ok=True)
            message = f'Arena 场景转换未启动：{exc}'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append('[配置/启动错误] ' + message)
            self._refresh_simulation_task_buttons()

    def _on_arena_start_kit(self):
        reason = self._arena_start_block_reason()
        if reason:
            self._append_simulation_log(f'[Arena] {reason}')
            return
        external_input = self.arena_capture_vr_input_combo.currentData() == 'external'
        if external_input:
            blocker = QSignalBlocker(self.arena_control_panel.arena_vr_udp_optional_check)
            self.arena_control_panel.arena_vr_udp_optional_check.setChecked(True)
            del blocker
        self.arena_runtime_controller.start_kit(synthetic_vr=not external_input)
        if self.arena_kit_runner.is_running:
            self._arena_running_selection = self._arena_capture_current_selection()

    def _on_arena_stop_kit(self):
        if self._arena_capture_status.get('recording'):
            QMessageBox.warning(
                self, 'Episode 正在采集',
                '请先保存或丢弃当前 Episode，再停止 Arena 仿真。',
            )
            return
        self.arena_runtime_controller.stop_kit()

    def _on_arena_stop_ros(self):
        self.arena_runtime_controller.stop_ros()

    def _on_arena_start_ros(self):
        reason = self._arena_start_block_reason()
        if reason:
            self._append_simulation_log(f'[Arena] {reason}')
            return
        self._start_arena_ros()

    def _start_arena_kit(self):
        self.arena_runtime_controller.start_kit()

    def _start_arena_ros(self):
        self.arena_runtime_controller.start_ros()

    def _on_arena_stop_all(self):
        self.arena_runtime_controller.stop_all()

    def _on_arena_task_output(self, label: str, text: str):
        for line in text.splitlines():
            self._append_simulation_log(f'[{label}] {line}')

    def _on_arena_task_state_changed(self, label: str, state: str):
        component = "kit" if label == "Arena Kit" else "ros"
        self._arena_component_states[component] = state
        self._append_simulation_log(f'[{label}] 状态：{state}')
        if label == 'Arena Kit' and state == 'running':
            if self._arena_running_selection is None:
                self._arena_running_selection = self._arena_capture_current_selection()
            if self.runtime_mode == SIM_MODE and self.simulation_backend == ARENA_BACKEND:
                self.arena_capture_api_timer.start()
                self._refresh_arena_capture_status()
        self._refresh_simulation_task_buttons()

    def _on_arena_task_finished(self, label: str, code: int):
        self._append_simulation_log(f'[{label}] 已退出（退出码 {code}）。')
        if (
            label == 'Arena Kit'
            and not self.arena_kit_runner.is_running
            and not self._arena_restart_pending
        ):
            self.arena_capture_api_timer.stop()
            self._arena_running_selection = None
        self._refresh_simulation_task_buttons()
        if (
            self._arena_restart_pending
            and not self.arena_kit_runner.is_running
            and not self.arena_ros_runner.is_running
        ):
            QTimer.singleShot(0, self._restart_arena_after_configuration_change)

    def _restart_arena_after_configuration_change(self):
        if (
            not self._arena_restart_pending
            or self.arena_kit_runner.is_running
            or self.arena_ros_runner.is_running
        ):
            return
        self._arena_restart_pending = False
        self._append_simulation_log('[Arena] 旧实例已停止，正在按新配置启动。')
        self.arena_runtime_controller.start_all(
            self._arena_start_block_reason(),
            enable_vr_udp=self._arena_restart_enable_vr_udp,
            synthetic_vr=(self.arena_capture_vr_input_combo.currentData() == 'simulated'),
        )
        if self.arena_kit_runner.is_running:
            self._arena_running_selection = self._arena_capture_current_selection()
        self._arena_restart_enable_vr_udp = False

    def _on_simulation_rviz_start(self):
        if self.runtime_mode != SIM_MODE:
            self._append_simulation_log('请先切换到仿真模式，再启动 RViz。')
            return
        if not self._isaacsim_preflight_passed:
            self._append_simulation_log('请先连接仿真机器并通过环境检查，再启动 RViz。')
            self.simulation_rviz_status.setText('请先连接并检查机器环境。')
            return
        if self.arena_kit_runner.is_running or self.arena_ros_runner.is_running:
            self._append_simulation_log('Arena 任务运行期间不能再启动经典仿真 RViz。')
            return
        if self.simulation_rviz_runner.is_running:
            self._append_simulation_log('RViz 已经在运行。')
            return
        self._save_simulation_profile()
        try:
            task_config = self._simulation_task_config()
            command = IsaacSimCommandBuilder.build_rviz(
                task_config.simulation,
                show_cameras=self.simulation_rviz_show_cameras.isChecked(),
                show_lidar=self.simulation_rviz_show_lidar.isChecked(),
            )
            self.simulation_rviz_runner.start(task_config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'RViz 未启动：{exc}')
            self.simulation_rviz_status.setText('启动失败 · 查看日志')
            self._refresh_simulation_task_buttons()
            return
        self._append_simulation_log(
            f'已启动独立 RViz 进程，ROS Domain ID {task_config.simulation.ros_domain_id}。'
        )
        self._refresh_simulation_task_buttons()

    def _on_simulation_rviz_stop(self):
        if not self.simulation_rviz_runner.is_running:
            self._append_simulation_log('RViz 当前没有运行。')
            return
        self.simulation_rviz_runner.stop()
        self._append_simulation_log('正在停止 RViz…')
        self._refresh_simulation_task_buttons()

    def _on_simulation_rviz_output(self, text: str):
        for line in text.splitlines():
            self._append_simulation_log(f'[RViz] {line}')

    def _on_simulation_rviz_state_changed(self, state: str):
        labels = {
            'running': 'RViz 运行中',
            'stopping': 'RViz 停止中',
            'idle': '未启动',
            'error': '异常 · 查看日志',
        }
        if hasattr(self, 'simulation_rviz_status'):
            self.simulation_rviz_status.setText(labels.get(state, state))
        self._refresh_simulation_task_buttons()

    def _on_simulation_rviz_finished(self, code: int):
        self._append_simulation_log(
            'RViz 已退出。' if code in (0, 130, -2)
            else f'RViz 异常退出（退出码 {code}）。'
        )
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()

    def _refresh_simulation_vr_input_status(self):
        if not hasattr(self, 'simulation_vr_input_status'):
            return
        source = self.simulation_vr_input_source_combo.currentData()
        if self.simulation_vr_runner.is_running:
            if self._simulation_vr_input_mode == 'simulated':
                status = '模拟 VR 控制链路运行中；双臂/头部/底盘/升降输入由程序自动生成。'
            else:
                status = '真实 VR 控制链路运行中；等待 Pico 头显通过 UDP 5100 发送数据。'
        elif source == 'simulated':
            status = '点击“开始采集”后自动启动模拟 VR，并通过 Isaac Sim 原有遥操作节点生成动作；无需连接头显。'
        else:
            status = '先在仿真控制页启动 VR 遥操作，并连接 Pico（UDP 5100），再开始采集。'
        self.simulation_vr_input_status.setText(status)

    def _on_simulation_vr_input_source_changed(self, _index: int):
        if self.simulation_vr_runner.is_running:
            current_source = self.simulation_vr_input_source_combo.currentData()
            if current_source != self._simulation_vr_input_mode:
                self.simulation_vr_input_source_combo.blockSignals(True)
                active_index = self.simulation_vr_input_source_combo.findData(
                    self._simulation_vr_input_mode
                )
                if active_index >= 0:
                    self.simulation_vr_input_source_combo.setCurrentIndex(active_index)
                self.simulation_vr_input_source_combo.blockSignals(False)
                self._append_data_collection_log(
                    'VR 输入运行期间不能切换来源；请先停止当前 VR 输入。'
                )
                return
        self._invalidate_data_preflight()
        self._refresh_simulation_vr_input_status()

    def _on_simulation_stop(self):
        if self.runtime_mode != 'sim':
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
        if self.runtime_mode != 'sim' or not self._isaacsim_launch_is_active():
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
            self._simulation_vr_input_mode = 'external'
            self._simulation_vr_input_ready = False
            if hasattr(self, 'simulation_vr_input_source_combo'):
                self.simulation_vr_input_source_combo.blockSignals(True)
                self.simulation_vr_input_source_combo.setCurrentIndex(
                    self.simulation_vr_input_source_combo.findData('external')
                )
                self.simulation_vr_input_source_combo.blockSignals(False)
            self.simulation_vr_setup_hint.clear()
            self.simulation_vr_setup_hint.setVisible(False)
            self.simulation_vr_runner.start(config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_log(f'仿真 VR 遥操作启动失败：{exc}')
            return
        self._append_simulation_log(
            'VR 接收端已启动：请在 Pico 控制应用的“ROS PC IP Address”填写日志列出的同一局域网 IPv4；'
            'UDP 端口 5100。随后确认左右控制器位姿实时发布，再执行采集检查。'
        )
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
            self.simulation_vr_input_source_combo.blockSignals(True)
            self.simulation_vr_input_source_combo.setCurrentIndex(
                self.simulation_vr_input_source_combo.findData('simulated')
            )
            self.simulation_vr_input_source_combo.blockSignals(False)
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

    def _on_simulation_vr_stop(self):
        if self.simulation_record_runner.is_running:
            self._append_simulation_log('数据采集中不能停止 VR 控制；请先停止数据采集。')
            return
        if self.simulation_vr_runner.is_running:
            self._simulation_record_start_pending = False
            self._simulation_record_preflight_passed = False
            self._simulation_vr_input_ready = False
            self.simulation_vr_runner.stop()
            self._append_simulation_log('正在停止仿真 VR 遥操作/模拟输入…')
        self._refresh_simulation_task_buttons()

    def _on_simulation_control_output(self, text: str):
        self._simulation_vr_output_buffer += text
        output_lines = self._simulation_vr_output_buffer.splitlines(keepends=True)
        self._simulation_vr_output_buffer = ''
        for output_line in output_lines:
            if output_line.endswith(('\n', '\r')):
                if 'SIMULATED_VR_INPUT_READY' in output_line:
                    self._simulation_vr_input_mode = 'simulated'
                    self._simulation_vr_input_ready = True
                    self._refresh_simulation_vr_input_status()
                    self._append_data_collection_log(
                        '[模拟 VR] 输入与 Isaac 遥操作节点已就绪，开始仿真采集预检。'
                    )
                    if self._simulation_record_start_pending:
                        self._on_simulation_data_preflight()
                for address in _simulation_lan_ipv4_addresses(output_line):
                    if address not in self._simulation_vr_lan_addresses:
                        self._simulation_vr_lan_addresses.append(address)
            else:
                self._simulation_vr_output_buffer = output_line[-512:]
        if self._simulation_vr_lan_addresses:
            candidates = ', '.join(self._simulation_vr_lan_addresses)
            self.simulation_vr_setup_hint.setText(f'VR 地址：{candidates} · UDP 5100')
            self.simulation_vr_setup_hint.setVisible(True)
        for line in text.splitlines():
            self._append_simulation_log(line)

    def _on_simulation_vr_finished(self, code: int):
        was_simulated = self._simulation_vr_input_mode == 'simulated'
        self._simulation_vr_input_mode = None
        self._simulation_vr_input_ready = False
        if was_simulated and self._simulation_record_start_pending:
            self._simulation_record_start_pending = False
            self.data_collection_status.setText(
                '模拟 VR 输入在预检开始前退出；请查看仿真日志。'
            )
        self._append_simulation_log(
            '仿真 VR 遥操作/模拟输入已停止。' if code in (0, 130, -2)
            else f'仿真 VR 遥操作退出（退出码 {code}）。'
        )
        self._refresh_simulation_vr_input_status()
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
        from .pages.collection_page import build
        return build(self)

    def _set_data_collection_running_ui(self, running: bool, *, start_enabled: bool = False):
        """Lock task parameters while the recorder owns the active session."""
        self.data_config_card.setEnabled(not running)
        self.btn_data_collection_start.setEnabled(not running and start_enabled)
        self.btn_data_collection_stop.setEnabled(running)

    def _build_data_management_page(self) -> QWidget:
        from .pages.datasets_page import build
        return build(self)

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

    @staticmethod
    def _process_running(process) -> bool:
        state = getattr(process, 'state', None)
        return callable(state) and state() != QProcess.NotRunning

    def _topic_snapshot_command(self) -> list[str]:
        command = (
            f'{self._local_ros_environment_source()} && '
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
            f'{self._local_ros_environment_source()} && '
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
        local_simulation = (
            self.runtime_mode == SIM_MODE
            and self.simulation_target_combo.currentData() == 'local'
        )
        self._sensor_rate_bridge.set_localhost_only(
            True if local_simulation else None
        )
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
        local_simulation = (
            self.runtime_mode == SIM_MODE
            and self.simulation_target_combo.currentData() == 'local'
        )
        self._sensor_rate_bridge.set_localhost_only(
            True if local_simulation else None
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
        runtime_dir = os.path.join(
            _WORKSPACE_DIR, 'src', 'openflex_vla', '.cache', 'openflex_gui'
        )
        os.makedirs(runtime_dir, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode='w', suffix='.yaml', prefix='openflex_collection_tactile_',
            delete=False, encoding='utf-8', dir=runtime_dir,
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
            if self.runtime_mode == 'sim'
            else os.path.expanduser(self.edit_data_output_dir.text().strip())
        )
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        return os.path.join(parent_dir, dataset_name) if dataset_name else parent_dir

    def _update_data_output_preview(self, *_args):
        if not hasattr(self, 'data_output_preview'):
            return
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        if dataset_name:
            prefix = '仿真主机保存目录：' if self.runtime_mode == 'sim' else '最终保存目录：'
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

    def _simulation_vla_path(self, path: str) -> str:
        return SimulationTaskCommandBuilder.map_vla_workspace_path(
            path,
            self.sim_vla_workspace_edit.text().strip(),
        )

    def _simulation_runtime_files(self, *paths: str | None) -> tuple[tuple[str, str], ...]:
        import base64

        files = []
        for path in paths:
            if not path:
                continue
            with open(path, 'rb') as stream:
                payload = base64.b64encode(stream.read()).decode('ascii')
            files.append((self._simulation_vla_path(path), payload))
        return tuple(files)

    def _on_simulation_data_preflight(self) -> bool:
        self._simulation_record_preflight_passed = False
        if not self._isaacsim_launch_is_active():
            self._simulation_record_start_pending = False
            self.data_collection_status.setText('请先在仿真控制页启动经典 Isaac Sim。')
            self.btn_data_collection_start.setEnabled(False)
            return False
        if self.simulation_record_preflight_runner.is_running:
            return False
        try:
            config = self._simulation_task_config()
            selected = self._selected_data_source_keys()
            camera_names = {
                'camera_base': 'base',
                'camera_head': 'head',
                'camera_left': 'left',
                'camera_right': 'right',
            }
            selected_cameras = tuple(
                (key, camera_names[key])
                for key in ('camera_base', 'camera_head', 'camera_left', 'camera_right')
                if key in selected
            )
            if not selected_cameras:
                raise ValueError('至少选择一路相机作为采集观测。')
            compressed_suffix = (
                '/compressed' if self._camera_config_uses_compressed() else ''
            )
            camera_topics = tuple(
                f'/cam_{name}/color/image{compressed_suffix}'
                for _key, name in selected_cameras
            )
            sensor_ids = tuple(
                f'camera_{name}' for _key, name in selected_cameras
            )
            additional_topics = tuple(
                control['topic']
                for key, control in self.data_source_controls.items()
                if key in selected and key.startswith('tactile_')
            )
            schema_path = self._prepare_data_runtime_schema()
            tactile_path = self._prepare_data_tactile_config()
            runtime_files = self._simulation_runtime_files(schema_path, tactile_path)
            command = SimulationTaskCommandBuilder.build_record_preflight(
                config,
                schema_path=self._simulation_vla_path(schema_path),
                camera_path=self._simulation_vla_path(self.edit_data_camera.text().strip()),
                dataset_path=self._data_collection_dataset_root(),
                camera_topics=camera_topics,
                sensor_ids=sensor_ids,
                additional_topics=additional_topics,
                runtime_files=runtime_files,
                require_lio='fast_lio' in selected,
            )
        except (ValueError, OSError) as exc:
            self._simulation_record_start_pending = False
            self.data_collection_status.setText(f'仿真采集配置无效：{exc}')
            self._append_data_collection_log(f'[仿真检查] {exc}')
            self.btn_data_collection_start.setEnabled(False)
            return False
        self.data_config_card.setEnabled(False)
        source_label = (
            '模拟 VR 输入' if self.simulation_vr_input_source_combo.currentData() == 'simulated'
            else 'Pico VR 位姿/动作流'
        )
        self.data_collection_status.setText(
            f'正在检查 Isaac Sim 传感器、所选数据源、{source_label}与 LeRobot 配置…'
        )
        self.btn_data_collection_start.setEnabled(False)
        self._append_data_collection_log(
            '[Isaac Sim LeRobot 检查] 正在检查 LeRobot、所选传感器及 VR/机器人 ROS 话题…'
        )
        try:
            self.simulation_record_preflight_runner.start(config, command)
        except (RuntimeError, OSError) as exc:
            self._simulation_record_start_pending = False
            self.data_config_card.setEnabled(True)
            self.data_collection_status.setText(f'仿真采集检查未启动：{exc}')
            self._append_data_collection_log(f'[仿真检查] 未启动：{exc}')
        return False

    def _on_simulation_record_preflight_output(self, text: str):
        self._append_data_collection_log(text.rstrip())

    def _on_simulation_record_preflight_finished(self, code: int):
        self.data_config_card.setEnabled(True)
        passed = code == 0
        self._simulation_record_preflight_passed = passed
        self._set_data_condition_state('schema', passed)
        self._set_data_condition_state('wholebody', passed)
        self._set_data_condition_state('camera', passed)
        tactile_selected = any(
            key.startswith('tactile_')
            for key in self._selected_data_source_keys()
        )
        self._set_data_condition_state(
            'tactile', passed if tactile_selected else None
        )
        simulated_input = (
            self.simulation_vr_input_source_combo.currentData() == 'simulated'
        )
        if passed and simulated_input:
            status = '仿真采集检查通过。模拟 VR 已就绪；开始后会通过 Isaac 遥操作链路持续生成动作，无需连接头显。'
        elif passed:
            status = '仿真采集检查通过。开始后 60 秒连接窗口内请抓握左右手柄，并确认头部、升降和底盘控制流已启动。'
        elif simulated_input:
            status = f'仿真采集检查失败（退出码 {code}）；请查看下方日志，确认模拟 Pico 位姿/按键输入、Isaac VR 控制节点、双臂/头部/升降/底盘动作话题及传感器均已就绪。'
        else:
            status = f'仿真采集检查失败（退出码 {code}）；请查看下方日志，确认左右 Pico 位姿以及双臂、头部、升降、底盘动作话题均有实时数据。若缺 Pico 位姿，请在 Pico 控制应用的“ROS PC IP Address”填入仿真日志显示的同一局域网 IPv4（UDP 5100）。'
        self.data_collection_status.setText(status)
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
        if self.runtime_mode == 'sim':
            if self.simulation_inference_runner.is_running:
                self.data_collection_status.setText('请先停止当前仿真推理任务。')
                return
            source = self.simulation_vr_input_source_combo.currentData()
            if source == 'simulated':
                if self.simulation_vr_runner.is_running:
                    if self._simulation_vr_input_mode != 'simulated':
                        self.data_collection_status.setText(
                            '当前运行的是外部 VR；请先停止它，再选择模拟 VR 采集。'
                        )
                        return
                    if self._simulation_record_preflight_passed:
                        self._begin_simulation_data_collection()
                    elif self._simulation_vr_input_ready:
                        self._simulation_record_start_pending = True
                        self._on_simulation_data_preflight()
                    else:
                        self._simulation_record_start_pending = True
                        self.data_collection_status.setText(
                            '模拟 VR 输入正在就绪；就绪后会自动检查并开始采集。'
                        )
                    return
                self._simulation_record_start_pending = True
                self._on_simulated_vr_start()
                return
            if (
                self.simulation_vr_runner.is_running
                and self._simulation_vr_input_mode == 'simulated'
            ):
                self.data_collection_status.setText(
                    '当前运行的是模拟 VR；请先停止它，再切换到真实 Pico VR。'
                )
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
            schema_path = self._prepare_data_runtime_schema()
            tactile_path = self._prepare_data_tactile_config()
            runtime_files = self._simulation_runtime_files(schema_path, tactile_path)
            command = SimulationTaskCommandBuilder.build_record(
                config,
                schema_path=self._simulation_vla_path(schema_path),
                camera_path=self._simulation_vla_path(self.edit_data_camera.text().strip()),
                dataset_repo_id=self.edit_data_repo.text().strip(),
                dataset_path=self._data_collection_dataset_root(),
                task=self.edit_data_task.text(),
                episodes=self.spin_data_episodes.value(),
                fps=self.spin_data_fps.value(),
                episode_time_s=self.spin_data_episode_time.value(),
                reset_time_s=self.spin_data_reset_time.value(),
                tactile_config_path=(
                    self._simulation_vla_path(tactile_path) if tactile_path else ''
                ),
                runtime_files=runtime_files,
                environment_reset_assets=(
                    self._active_scene_task['environment_reset_assets']
                    if self._active_scene_task else None
                ),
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
            '[Isaac Sim LeRobot 采集] '
            f'目标：{self.simulation_target_combo.currentText()}；'
            f'数据目录：{self._data_collection_dataset_root()}'
        )
        if self._active_scene_task:
            self._append_data_collection_log(
                '[仿真采集] 已加载任务：'
                f"{self._active_scene_task['scene']['name']} / "
                f"{self._active_scene_task['task']['name']}；"
                f"回合复位随机化资产："
                f"{len(self._active_scene_task['environment_reset_assets'])} 项。"
            )
        simulated_input = self._simulation_vr_input_mode == 'simulated'
        self._append_data_collection_log(
            '使用自动模拟 VR 输入，经 Isaac Sim 原有控制节点生成动作；采集进程仅记录动作，不向真机发送指令。'
            if simulated_input
            else '确认使用仿真 VR 控制；采集进程只记录动作，不向真机发送指令。'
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
            '正在使用模拟 VR 动作流采集；无需连接头显。'
            if simulated_input
            else '正在等待 Isaac Sim VR 遥操作动作流（最长 60 秒）· 抓握左右手柄，并确认头部、升降和底盘控制已启动。'
        )
        self._append_data_collection_log(
            '[Isaac Sim 采集] LeRobot 录制进程已启动。'
        )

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
        if self.runtime_mode == 'sim' and self.simulation_record_runner.is_running:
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
        if self.runtime_mode == 'sim' and self.simulation_record_runner.is_running:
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
        from .pages.training_page import build
        return build(self)

    def _build_inference_page(self) -> QWidget:
        from .pages.inference_page import build
        return build(self)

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
            self.inference_input_summary.setText('配置无效，无法检查传感器需求')
            self.inference_sensor_detail.setText('配置无效')
            self._refresh_inference_sensor_readiness()
            self._refresh_simulation_task_buttons()
            return
        self._inference_sensor_requirements = requirements
        self._update_inference_model_summary(requirements)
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

    def _set_inference_sensor_condition(self, key: str, ready: bool | None, detail: str = ''):
        label = self.inference_sensor_condition_labels[key]
        if ready is None:
            text, state = '未启用', 'unused'
        elif ready:
            text, state = '已就绪', 'ready'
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
        if self.runtime_mode == 'sim':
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
            )
            self._set_inference_sensor_condition(
                'tactile', tactile_ready if requirements['tactile'] else None,
                '（Isaac Sim 未提供）' if requirements['tactile'] else '',
            )
            self._set_inference_sensor_condition(
                'radar', radar_ready if requirements['lidar'] else None,
            )
            self._set_inference_sensor_condition(
                'localization', localization_ready if requirements['lidar'] else None,
                '（已创建，待消息检查）' if localization_ready and requirements['lidar'] else '',
            )
            self._inference_sensor_ready = (
                model_ready and wholebody_ready and camera_ready
                and tactile_ready and radar_ready and localization_ready
            )
            if self._inference_sensor_ready:
                self.inference_sensor_status.setText('所需仿真传感器已就绪，可开始推理。')
            else:
                self.inference_sensor_status.setText(
                    '请在“传感启动”页面开启 checkpoint 所需的仿真传感器。'
                )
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
        )
        self._set_inference_sensor_condition(
            'tactile', tactile_ready if requirements['tactile'] else None,
        )
        self._set_inference_sensor_condition(
            'radar', radar_ready if requirements['lidar'] else None,
        )
        self._set_inference_sensor_condition(
            'localization', localization_ready if requirements['lidar'] else None,
        )
        self._inference_sensor_ready = (
            model_ready and wholebody_ready and camera_ready
            and tactile_ready and radar_ready and localization_ready
        )
        if self._inference_sensor_ready:
            self.inference_sensor_status.setText('所需 ROS 话题已发现，可开始推理。')
        else:
            self.inference_sensor_status.setText(
                '请在“传感启动”页面开启 checkpoint 所需传感器，并等待 ROS 输入消息。'
            )
        return self._inference_sensor_ready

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

    def _update_inference_model_summary(self, requirements):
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
            f'按 checkpoint 检查：相机 {selected_text}；触觉 {tactile_text}；{lio_text}。'
            '传感器请在“传感启动”页面开启。'
        )
        self._refresh_inference_sensor_readiness()

    def _on_start_simulation_inference(self):
        simulation_mode = self.runtime_mode == 'sim'
        if simulation_mode and not self._isaacsim_launch_is_active():
            self.inference_runtime_status.setText('请先在仿真控制页启动 Isaac Sim。')
            return
        if self._inference_sensor_requirements and not self._inference_sensor_ready:
            self.inference_runtime_status.setText(
                '请在“传感启动”页面开启 checkpoint 所需传感器，并确认消息稳定。'
            )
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
            ('仿真' if self.runtime_mode == 'sim' else '真机') + '推理已停止。'
            if code in (0, 130, -2)
            else f"{'仿真' if self.runtime_mode == 'sim' else '真机'}推理失败或退出（退出码 {code}）；请检查日志。"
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
                f"[{'仿真' if self.runtime_mode == 'sim' else '真机'}推理] 暂停失败：{exc}"
            )
            return
        self._inference_paused = True
        label = '仿真' if self.runtime_mode == 'sim' else '真机'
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
                f"[{'仿真' if self.runtime_mode == 'sim' else '真机'}推理] 继续失败：{exc}"
            )
            return
        self._inference_paused = False
        label = '仿真' if self.runtime_mode == 'sim' else '真机'
        self.inference_runtime_status.setText(f'{label}同步推理运行中。')
        self.inference_log.append(f'[{label}推理] 已继续。')
        self._refresh_simulation_task_buttons()

    def _on_stop_simulation_inference(self):
        if not self.simulation_inference_runner.is_running:
            return
        self.inference_runtime_status.setText(
            f"正在停止{'仿真' if self.runtime_mode == 'sim' else '真机'}推理…"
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
        if self.runtime_mode == 'sim':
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
        if self.runtime_mode != 'sim':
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
        if self.runtime_mode != 'sim':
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
                not busy and self.runtime_mode == 'sim'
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
                and self.runtime_mode == 'sim'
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
        from .pages.sensors_page import build
        return build(self)

    def _build_simulation_configuration_page(self) -> QWidget:
        from .pages.simulation_config_page import build
        return build(self)

    def _build_scene_task_page(self) -> QWidget:
        from .pages.scene_tasks_page import build
        return build(self)

    def _on_apply_scene_task(self):
        if hasattr(self, 'session_catalog'):
            message = '场景与任务不再热叠加到已有 Stage；正式采集启动时由 Isaac Lab Worker 完整创建。'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append(message)
            return
        if self.runtime_mode != SIM_MODE or not self._isaacsim_launch_is_active():
            message = '请先在仿真控制页启动经典 Isaac Sim，再加载环境与任务。'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append(message)
            return
        if self.scene_task_runner.is_running:
            self.scene_task_log.append('场景加载操作仍在运行，请等待完成。')
            return

        scene_id = self.scene_environment_combo.currentData()
        task_id = self.scene_task_combo.currentData()
        scene = deepcopy(self.scene_task_store.scenes.get(scene_id))
        task = deepcopy(self.scene_task_store.tasks.get(task_id))
        if not scene or not task:
            self.scene_task_runtime_status.setText('请选择有效的环境和任务配置。')
            return

        try:
            target_name = task['target_component']
            target = next(
                asset for asset in scene['assets']
                if asset['prim_name'] == target_name
            )
            randomize = self.scene_randomize_per_reset.isChecked()
            randomization = target.setdefault('randomization', {})
            randomization['enabled'] = randomize
            for key, controls in self.scene_randomization_controls.items():
                minimum, maximum = controls[0].value(), controls[1].value()
                if minimum > maximum:
                    raise ValueError(f'{key} 随机范围的最小值不能大于最大值')
                randomization[key] = [minimum, maximum]

            simulation = self._simulation_config()
            initial_assets = sample_scene_assets(scene, randomize=randomize)
            reset_assets = scene_reset_assets(
                scene, simulation.repo_root, randomize=randomize
            )
            command = SceneTaskCommandBuilder.build_import(simulation, initial_assets)
            self._pending_scene_task = {
                'scene': scene,
                'task': task,
                'environment_reset_assets': reset_assets,
            }
            self.scene_task_apply_button.setEnabled(False)
            self.scene_task_reload_button.setEnabled(False)
            self.scene_task_runtime_status.setText('正在把 USD 环境组件加载到当前 Isaac Sim…')
            self.scene_task_log.append(
                f"[加载] 环境：{scene['name']}；任务：{task['name']}；"
                f"回合级随机化：{'开启' if randomize else '关闭'}。"
            )
            self.scene_task_runner.start(self._simulation_task_config(), command)
        except (KeyError, StopIteration, TypeError, ValueError, RuntimeError, OSError) as exc:
            self._pending_scene_task = None
            self.scene_task_runtime_status.setText(f'环境加载未启动：{exc}')
            self.scene_task_log.append(f'[配置/启动错误] {exc}')
            self._refresh_simulation_task_buttons()

    def _on_scene_task_output(self, text: str):
        output = text.rstrip()
        if output:
            self.scene_task_log.append(output)

    def _finish_arena_scene_export(self, code: int):
        pending_export = self._pending_arena_scene_export
        self._pending_arena_scene_export = None
        if pending_export is None:
            return
        manifest_path = Path(pending_export['manifest_path'])
        try:
            if code != 0:
                raise RuntimeError(
                    f'Arena 关系求解器退出码为 {code}；请查看上方 Kit/资产错误。'
                )
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            scene = manifest.get('scene')
            task = manifest.get('task')
            if not isinstance(scene, dict) or not isinstance(task, dict):
                raise ValueError('Arena 导出结果缺少 scene/task 配置。')
            if not isinstance(scene.get('assets'), list) or not scene['assets']:
                raise ValueError('Arena 导出场景没有可加载的 USD 资产。')
            simulation_task_config = pending_export['simulation_task_config']
            from .scene_task_configs import sample_scene_assets, scene_reset_assets
            from .scene_task_runtime import SceneTaskCommandBuilder

            initial_assets = sample_scene_assets(scene, randomize=False)
            reset_assets = scene_reset_assets(
                scene,
                simulation_task_config.simulation.repo_root,
                randomize=False,
            )
            command = SceneTaskCommandBuilder.build_import(
                simulation_task_config.simulation,
                initial_assets,
            )
            self._pending_scene_task = {
                'scene': scene,
                'task': task,
                'environment_reset_assets': reset_assets,
            }
            self.scene_task_runtime_status.setText(
                f'Arena 位姿已解算（{len(initial_assets)} 个 USD）；正在替换当前 Isaac Sim 环境…'
            )
            self.scene_task_log.append(
                f"[Arena 转换完成] {scene['name']} / {task['name']}；"
                f"已解算 {len(initial_assets)} 个 USD prim，场景整体向 +X 平移以避开机器人。"
            )
            self.scene_task_runner.start(simulation_task_config, command)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError, json.JSONDecodeError) as exc:
            self._pending_scene_task = None
            message = f'Arena 场景转换/加载失败：{exc}'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append('[失败] ' + message)
        finally:
            manifest_path.unlink(missing_ok=True)
            self._refresh_simulation_task_buttons()

    def _on_scene_task_import_finished(self, code: int):
        if self._pending_arena_scene_export is not None:
            self._finish_arena_scene_export(code)
            return
        pending = self._pending_scene_task
        self._pending_scene_task = None
        if code == 0 and pending is not None:
            self._active_scene_task = pending
            task = pending['task']
            message = f"已加载：{pending['scene']['name']} / {task['name']}。"
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append('[完成] ' + message)
            self.edit_data_task.setText(task['collection_label'])
            if hasattr(self, 'active_scene_task_label'):
                self.active_scene_task_label.setText(
                    f"当前环境/任务：{pending['scene']['name']} / {task['name']}"
                )
            self._invalidate_data_preflight()
        else:
            message = f'Isaac Sim 场景动态加载失败（退出码 {code}）；请查看日志。'
            self.scene_task_runtime_status.setText(message)
            self.scene_task_log.append('[失败] ' + message)
        self._refresh_simulation_task_buttons()

    def _update_active_scene_task_label(self):
        if not hasattr(self, 'active_scene_task_label'):
            return
        active = self._active_scene_task
        if active is None:
            self.active_scene_task_label.setText('当前环境/任务：未加载')
            return
        self.active_scene_task_label.setText(
            f"当前环境/任务：{active['scene']['name']} / {active['task']['name']}"
        )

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
        enabled = QCheckBox('启用')
        enabled.setObjectName(f'simSensor{sensor_id.title()}Enabled')
        enabled.setChecked(False)
        frequency = QComboBox()
        frequency.setObjectName(f'simSensor{sensor_id.title()}Frequency')
        for rate in (30, 15, 10, 5):
            frequency.addItem(f'{rate} Hz', float(rate))
        enabled.setVisible(False)
        frequency.setVisible(False)
        button = self._button('创建传感器', 'secondary')
        button.setObjectName(
            'simSensor' + ''.join(part.title() for part in sensor_id.split('_')) + 'Lifecycle'
        )
        button.setEnabled(False)
        button.clicked.connect(
            lambda _checked=False, key=sensor_id: self._on_simulation_sensor_action(key)
        )
        row_layout.addLayout(text_layout, 1)
        row_layout.addWidget(enabled)
        row_layout.addWidget(frequency)
        row_layout.addWidget(button)
        self.sim_sensor_configuration_controls[sensor_id] = {
            'enabled': enabled,
            'frequency': frequency,
        }
        self.sim_sensor_frequency_controls[sensor_id] = frequency
        self.sim_sensor_controls[sensor_id] = button
        self.sim_sensor_status_labels[sensor_id] = status_label
        return row

    def _build_deploy_page(self) -> QWidget:
        from .pages.deployment_page import build
        return build(self)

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
        self._append_general_diagnostic(text)

    def _append_log_html(self, html: str):
        self._append_general_diagnostic(html)

    def _append_general_diagnostic(self, text: str):
        """Keep the main runtime log and the active page's diagnostic log in sync."""
        targets = []
        main_log = getattr(self, 'log_view', None)
        if main_log is not None:
            targets.append(main_log)

        page_stack = getattr(self, 'page_stack', None)
        if page_stack is not None:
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
                capture_output=True, text=True, timeout=60,
                env=self._ros_subprocess_environment(),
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
                capture_output=True, text=True, timeout=60,
                env=self._ros_subprocess_environment(),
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
        )

        self._proc_bringup = self._launch_process(
            cmd, self.dot_bringup, self.btn_bringup_start, self.btn_bringup_stop, '整机控制'
        )
        if self._proc_bringup.state() != QProcess.NotRunning:
            self._update_motor_page_lock()
            self._start_battery_monitor()

    def _battery_node_is_running(self) -> bool:
        cmd = f'{self._local_ros_environment_source()} && ros2 node list'
        try:
            ret = subprocess.run(
                ['bash', '-c', cmd],
                capture_output=True,
                text=True,
                timeout=2.0,
                env=self._ros_subprocess_environment(),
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
            f'{self._local_ros_environment_source()} && '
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
            f'{self._local_ros_environment_source()} && '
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
            f'{self._local_ros_environment_source()} && '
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

    def _on_start_simulation_video(self):
        if not self._isaacsim_launch_is_active():
            message = '仿真图传启动已取消：请先启动经典 Isaac Sim。'
            self._append_simulation_sensor_log(message)
            self.dot_video.set_state('error')
            return
        selected = tuple(
            key for key, button in (
                ('head', self.btn_video_head), ('left', self.btn_video_left),
                ('right', self.btn_video_right), ('base', self.btn_video_base),
            ) if button.isChecked()
        )
        if not selected:
            message = '仿真图传启动已取消：请至少选择一路相机图传。'
            self._append_simulation_sensor_log(message)
            self.dot_video.set_state('error')
            return
        inactive = [
            key for key in selected
            if self._simulation_sensor_states.get(f'camera_{key}') != 'active'
        ]
        if not self._simulation_sensor_ready or inactive:
            names = '、'.join(inactive) if inactive else '传感器接口'
            message = f'仿真图传启动已取消：所选相机尚未创建或未就绪（{names}）。'
            self._append_simulation_sensor_log(message)
            self.dot_video.set_state('error')
            self._refresh_simulation_video_controls()
            return
        if self.simulation_video_runner.is_running:
            self._append_simulation_sensor_log('仿真 VR 图传已在运行中。')
            return
        if self.simulation_sensor_runner.is_running:
            self._append_simulation_sensor_log('传感器生命周期操作进行中，请稍后再启动图传。')
            return
        try:
            config = self._simulation_task_config()
            command = SimulationTaskCommandBuilder.build_video_forwarders(config, selected)
            self._simulation_video_stop_requested = False
            self.simulation_video_runner.start(config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._append_simulation_sensor_log(f'[ERR] 仿真 VR 图传启动失败：{exc}')
            self.dot_video.set_state('error')
            return
        ports = {'head': 5600, 'left': 5601, 'right': 5602, 'base': 5603}
        sources = '、'.join(f'{key}（UDP {ports[key]}）' for key in selected)
        self._append_simulation_sensor_log(
            f'仿真 VR 图传已在 Isaac Sim 主机启动：{sources}。'
        )
        self.dot_video.set_state('running')
        self._refresh_simulation_video_controls()

    def _on_simulation_video_output(self, text: str):
        if text:
            self._append_simulation_sensor_log(text.rstrip())

    def _on_simulation_video_finished(self, code: int):
        stopped_by_user = (
            self._simulation_video_stop_requested or self._simulation_stop_pending
        )
        self._simulation_video_stop_requested = False
        if code == 0 or stopped_by_user:
            self._append_simulation_sensor_log('仿真 VR 图传已停止。')
            self.dot_video.set_state('idle')
        else:
            self._append_simulation_sensor_log(
                f'[ERR] 仿真 VR 图传异常退出（退出码 {code}）。'
            )
            self.dot_video.set_state('error')
        self._refresh_simulation_video_controls()
        QTimer.singleShot(0, self._refresh_sensor_runtime_statuses)
        if self._simulation_sensor_batch_action == 'destroy':
            self._continue_simulation_sensor_batch()
        self._continue_simulation_shutdown()

    # ── 5. 传感器检测 (Ultra版) ────────────────────────────────────
    def _set_sensor_runtime_state(self, key: str, ready: bool):
        label = self.sensor_runtime_labels[key]
        label.setText(f"● {'已就绪' if ready else '未检测'}")
        label.setProperty('state', 'ready' if ready else 'missing')
        label.setStyleSheet('color: #2f80ed;' if ready else 'color: #9aa4b2;')

    def _refresh_sensor_runtime_statuses(self, write_log: bool = True, topics: set[str] | None = None):
        if self.runtime_mode == 'sim':
            camera_ids = ('camera_head', 'camera_left', 'camera_right', 'camera_base')
            active_cameras = sum(
                self._simulation_sensor_states.get(sensor_id) == 'active'
                for sensor_id in camera_ids
            )
            ready = self._simulation_sensor_ready
            summary = {
                'camera': (
                    f'● {active_cameras}/4 已创建' if ready else '● 等待仿真接口'
                ),
                'video': (
                    '● 图传运行中' if self.simulation_video_runner.is_running else
                    '● 可选图传' if active_cameras else '● 未启动'
                ),
                'lidar': (
                    '● 雷达 + IMU 已就绪' if ready
                    and self._simulation_sensor_states.get('lidar') == 'active'
                    and self._simulation_sensor_states.get('imu') == 'active'
                    else '● 等待仿真接口' if not ready else '● 雷达/IMU 未就绪'
                ),
                'fast_lio': (
                    '● FAST-LIO 运行中'
                    if self.simulation_localization_runner.is_running else
                    '● FAST-LIO 异常' if self._simulation_localization_error else
                    '● 等待仿真接口' if not ready else
                    '● 等待雷达与 IMU' if not all(
                        self._simulation_sensor_states.get(sensor_id) == 'active'
                        for sensor_id in ('lidar', 'imu')
                    ) else '● 未启动'
                ),
                'tactile': '● 仿真未配置',
            }
            for key, text in summary.items():
                label = self.sensor_runtime_labels[key]
                label.setText(text)
                label.setProperty('state', 'ready' if text not in {
                    '● 未启动', '● 未创建', '● 仿真未配置', '● 等待仿真接口',
                    '● 雷达/IMU 未就绪', '● 等待雷达与 IMU', '● FAST-LIO 异常',
                } else 'missing')
                label.setStyleSheet(
                    'color: #2f80ed;' if label.property('state') == 'ready'
                    else 'color: #9aa4b2;'
                )
            if write_log:
                self._append_simulation_sensor_log(
                    f'仿真传感状态：相机 {active_cameras}/4，'
                    f'{summary["lidar"][2:]}，定位 {summary["fast_lio"][2:]}'
                )
            return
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
            f'{self._local_ros_environment_source()} && '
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
            f'{self._local_ros_environment_source()} && '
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
            f'{self._local_ros_environment_source()} && '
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
        if self.runtime_mode == SIM_MODE:
            self._refresh_simulation_sensor_controls()
            self._refresh_simulation_video_controls()
            return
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

    def _on_sensor_camera_preview_toggled(self, key: str, enabled: bool):
        if self.runtime_mode == 'sim':
            self._on_simulation_camera_preview_toggled(f'camera_{key}', enabled)
            return
        self._sync_camera_preview()

    def _sync_tactile_preview(self):
        self._sync_preview_bridge()

    def _set_simulation_camera_preview_placeholder(
        self, sensor_id: str, message: str
    ):
        label = self.sim_sensor_preview_labels.get(sensor_id)
        if label is not None:
            label.setPixmap(QPixmap())
            label.setText(message)
        timer = self.sim_sensor_preview_timers.get(sensor_id)
        if timer is not None:
            timer.stop()
        self._simulation_camera_frames_received.discard(sensor_id)
        self._simulation_camera_preview_timeouts.discard(sensor_id)

    def _on_simulation_camera_preview_toggled(self, sensor_id: str, enabled: bool):
        state = self._simulation_sensor_states.get(sensor_id, 'inactive')
        topic = self.sim_sensor_topics.get(sensor_id, '')
        if enabled:
            self._set_simulation_camera_preview_placeholder(
                sensor_id, '等待 ROS 2 图像…'
            )
            timer = self.sim_sensor_preview_timers.get(sensor_id)
            if (
                timer is not None
                and state == 'active'
                and self.page_stack.currentIndex() == PAGE_SENSORS
                and self.simulation_target_combo.currentData() == 'local'
            ):
                timer.start()
            self._append_simulation_sensor_log(
                f'开始接收图像：{topic} · ROS_DOMAIN_ID={self.ros_domain_id}'
            )
        else:
            self._set_simulation_camera_preview_placeholder(
                sensor_id,
                '未选择接收' if state == 'active' else '传感器未创建',
            )
            self._append_simulation_sensor_log(f'停止接收图像：{topic}')
        self._sync_preview_bridge()

    def _on_simulation_camera_preview_timeout(self, sensor_id: str):
        preview = self.sim_sensor_preview_checks.get(sensor_id)
        if (
            preview is None
            or not preview.isChecked()
            or self._simulation_sensor_states.get(sensor_id) != 'active'
            or self.page_stack.currentIndex() != PAGE_SENSORS
            or sensor_id in self._simulation_camera_frames_received
        ):
            return
        self._simulation_camera_preview_timeouts.add(sensor_id)
        topic = self.sim_sensor_topics.get(sensor_id, '')
        label = self.sim_sensor_preview_labels.get(sensor_id)
        if label is not None:
            label.setPixmap(QPixmap())
            label.setText(f'5 秒内未收到图像\n{topic}')
        self._append_simulation_sensor_log(
            f'[ERR] 5 秒内未收到 {topic} 图像。请确认 Isaac Sim 正在播放，'
            f'并核对 ROS_DOMAIN_ID={self.ros_domain_id} 与图像发布状态。'
        )

    def _sync_preview_bridge(self, camera_topics: dict[str, str] | None = None):
        if self.runtime_mode == 'sim':
            sim_preview_checks = getattr(self, 'sim_sensor_preview_checks', {})
            sim_preview_labels = getattr(self, 'sim_sensor_preview_labels', {})
            sim_topics = getattr(self, 'sim_sensor_topics', {})
            remote_preview_unavailable = (
                self.simulation_target_combo.currentData() != 'local'
            )
            self._camera_preview_bridge.set_localhost_only(
                None if remote_preview_unavailable else True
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
                if remote_preview_unavailable and state == 'active':
                    self._set_simulation_camera_preview_placeholder(
                        sensor_id, '远程 DDS 已隔离\n本机暂不可预览'
                    )
                elif state != 'active':
                    self._set_simulation_camera_preview_placeholder(
                        sensor_id, '传感器未创建'
                    )
                elif not preview.isChecked():
                    self._set_simulation_camera_preview_placeholder(
                        sensor_id, '未选择接收'
                    )
                elif self.page_stack.currentIndex() != PAGE_SENSORS:
                    self._set_simulation_camera_preview_placeholder(
                        sensor_id, '进入传感启动页后接收画面'
                    )
                elif sensor_id not in self._simulation_camera_frames_received:
                    if sensor_id not in self._simulation_camera_preview_timeouts:
                        timer = self.sim_sensor_preview_timers.get(sensor_id)
                        if timer is not None and not timer.isActive():
                            timer.start()
                        label.setText('等待 ROS 2 图像…')
        else:
            self._camera_preview_bridge.set_localhost_only(None)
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
        if self.runtime_mode != 'sim':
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
        if self.runtime_mode == 'sim':
            label = self.sim_sensor_preview_labels.get(key)
            preview = self.sim_sensor_preview_checks.get(key)
            if label is None or preview is None or not preview.isChecked():
                return
            timer = self.sim_sensor_preview_timers.get(key)
            if timer is not None:
                timer.stop()
            first_frame = key not in self._simulation_camera_frames_received
            self._simulation_camera_frames_received.add(key)
            self._simulation_camera_preview_timeouts.discard(key)
            label.setText('')
            label.setPixmap(QPixmap.fromImage(image).scaled(
                label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
            ))
            if first_frame:
                self._append_simulation_sensor_log(
                    f'已收到图像：{self.sim_sensor_topics.get(key, key)} '
                    f'({image.width()}×{image.height()})'
                )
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
        if self.runtime_mode == SIM_MODE:
            self._on_simulation_camera_batch('destroy')
            return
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
        if self.runtime_mode == SIM_MODE:
            self._on_simulation_camera_batch('create')
            return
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
        if self.runtime_mode == SIM_MODE:
            self._on_simulation_radar_batch('create')
            return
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
            f'{self._local_ros_environment_source()} && '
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
        if self.runtime_mode == SIM_MODE:
            self._on_simulation_radar_batch('destroy')
            return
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

    def _on_start_simulation_localization(self):
        if not self._isaacsim_launch_is_active() or not self._simulation_sensor_ready:
            message = 'FAST-LIO 未启动：请先连接并启动仿真，等待传感器接口就绪。'
            self._append_simulation_sensor_log(message)
            self._refresh_simulation_sensor_controls()
            return
        if self.simulation_sensor_runner.is_running or self._simulation_sensor_batch_action:
            self._append_simulation_sensor_log(
                'FAST-LIO 未启动：请等待当前传感器启动/停止操作完成。'
            )
            return
        if self.simulation_localization_runner.is_running:
            self._append_simulation_sensor_log('仿真 FAST-LIO 已在运行。')
            return

        missing = [
            sensor_id for sensor_id in ('lidar', 'imu')
            if self._simulation_sensor_states.get(sensor_id) != 'active'
        ]
        if missing:
            self._append_simulation_sensor_log(
                'FAST-LIO 未启动：请先启动仿真雷达与 IMU，再确认两路 ROS 2 输入就绪。'
            )
            self._refresh_simulation_sensor_controls()
            return

        mode = self.sensor_localization_mode.currentData()
        mode_label = self.sensor_localization_mode.currentText()
        try:
            command = IsaacSimCommandBuilder.build_localization(
                self._simulation_config(), mode
            )
            self._simulation_localization_error = ''
            self._simulation_localization_stop_requested = False
            self.simulation_localization_runner.start(
                self._simulation_task_config(), command
            )
        except (ValueError, RuntimeError, OSError) as exc:
            self._simulation_localization_error = str(exc)
            message = f'仿真 FAST-LIO 启动失败：{exc}'
            self._append_simulation_log(message)
            self._append_simulation_sensor_log(f'[ERR] {message}')
            self._refresh_simulation_sensor_controls()
            return

        self._append_simulation_log(
            f'已在仿真机器启动 {mode_label}；输出话题 /fastlio2/lio_odom_estimated。'
        )
        self._append_simulation_sensor_log(
            f'正在仿真机器启动 {mode_label}（输入：/livox/lidar、/livox/imu；'
            '估计里程计：/fastlio2/lio_odom_estimated）。'
        )
        self._refresh_simulation_sensor_controls()
        self._refresh_simulation_task_buttons()

    def _on_stop_simulation_localization(self):
        if not self.simulation_localization_runner.is_running:
            self._append_simulation_sensor_log('仿真 FAST-LIO 当前未运行。')
            self._refresh_simulation_sensor_controls()
            return
        self._simulation_localization_stop_requested = True
        self._append_simulation_sensor_log('正在停止仿真 FAST-LIO…')
        self.simulation_localization_runner.stop()
        self._refresh_simulation_sensor_controls()

    def _on_simulation_localization_output(self, text: str):
        output = text.rstrip()
        if output:
            self._append_simulation_sensor_log(output)

    def _on_simulation_localization_finished(self, code: int):
        stopped_by_user = self._simulation_localization_stop_requested
        self._simulation_localization_stop_requested = False
        if code == 0 or stopped_by_user or code in {130, -2}:
            self._simulation_localization_error = ''
            message = '仿真 FAST-LIO 已停止。' if stopped_by_user or code in {130, -2} else '仿真 FAST-LIO 已退出。'
            self._append_simulation_sensor_log(message)
        else:
            self._simulation_localization_error = f'退出码 {code}'
            message = f'仿真 FAST-LIO 异常退出（退出码 {code}）。'
            self._append_simulation_log(message)
            self._append_simulation_sensor_log(f'[ERR] {message}')
        self._refresh_simulation_sensor_controls()
        self._refresh_simulation_task_buttons()
        self._refresh_sensor_runtime_statuses(write_log=False)
        self._continue_simulation_shutdown()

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
        if self.runtime_mode == SIM_MODE:
            self._on_start_simulation_localization()
            return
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
        if hasattr(self, 'task_center_refresh_timer'):
            self.task_center_refresh_timer.stop()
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
