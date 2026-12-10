#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Simulation-related methods extracted from MainWindow.
This mixin contains all simulation workflow logic.
"""

import json
import os
import re
import signal
import subprocess
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath

import yaml

from PySide6.QtWidgets import (
    QApplication, QMessageBox, QWidget, QCheckBox, QComboBox, QDialog, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout
)
from PySide6.QtCore import QEvent, QProcess, QTimer, QSignalBlocker, Qt
from PySide6.QtGui import QPixmap, QImage, QTextCursor

from .helpers import parse_cuda_devices, parse_proc_cuda_devices
from .isaacsim_workflow import IsaacSimCommand, IsaacSimConfig, IsaacSimCommandBuilder
from .arena_teleop import ENV_DOCTOR_LINE_PREFIX
from .simulation_tasks import SimulationTaskConfig, SimulationTaskCommandBuilder
from .arena_evaluation import ArenaEvaluationCommandBuilder, BatchEvaluationCommandBuilder
from .simulation_sensor_runtime import ArenaCameraStreamReceiver, ArenaRuntimeProbe
from .training_workflow import TrainingCommandBuilder
from .config_dialogs import SimulationMachineConfigDialog
from .constants import (
    SIMULATION_BACKENDS, ARENA_BACKEND,
    ARENA_CAPTURE_API_HOST, ARENA_CAPTURE_API_PORT,
    DATA_COLLECTION_PROFILES, SENSOR_CAMERA_PROFILES,
    SIMULATION_RUNTIME_SETTING_FIELDS, SIMULATION_MACHINE_ENV_FIELDS,
    SIMULATION_PROFILE_MIGRATION_KEY, PAGE_SENSORS, PAGE_DATA_COLLECTION,
    TRAINING_LOCAL_ENV_SETTING_KEY,
    WORKSPACE_DIR,
)
from .runtime_modes import SIM_MODE
from .simulation_machine_profiles import ros_environment_source_command
from .utils import simulation_lan_ipv4_addresses as _simulation_lan_ipv4_addresses

# Backward compatibility alias
_WORKSPACE_DIR = WORKSPACE_DIR

# Constants from main_window
SIMULATION_BACKEND_SETTING_KEY = 'simulation/backend'
GPU_QUERY_TIMEOUT_MS = 5000
COMBINED_VR_START_DELAY_MS = 4000
INFERENCE_CONFIG_PATH = Path(__file__).parent / 'runtime' / 'inference.yaml'
INFERENCE_START_SCRIPT = Path(__file__).resolve().parents[5] / 'scripts' / 'start_inference.sh'
_SIMULATION_RECORDER_PID_RE = re.compile(
    r"\bkill\s+-SIGUSR1\s+([1-9][0-9]{0,6})(?=\D|$)"
)


def _build_capture_config(
    config,
    collection_settings: dict,
    *,
    target_name: str,
    schema_path: str,
    camera_path: str,
    tactile_config_path: str,
    environment_reset_assets,
    runtime_files,
    sensor_keys,
    input_source: str,
    arena_rounds: int,
) -> dict:
    simulation = config.simulation
    machine_profile = {
        'target_id': simulation.target_id,
        'name': target_name,
        'host': simulation.host,
        'user': simulation.user,
        'port': simulation.port,
        'key_path': simulation.key_path,
    }
    robot = {
        'type': 'openarmx_follower_ros2',
        'skip_send_action': True,
    }
    if tactile_config_path:
        robot['tactile_config'] = tactile_config_path
    if environment_reset_assets:
        robot['environment_reset_assets'] = environment_reset_assets
        robot['environment_reset_api_url'] = 'http://127.0.0.1:8085'
    return {
        'arena_root': config.vla_workspace,
        'python_path': config.lerobot_python,
        'lerobot_pythonpath': config.lerobot_pythonpath,
        'lerobot_home': config.dataset_root,
        'schema_path': schema_path,
        'camera_path': camera_path,
        'sensors': list(sensor_keys),
        'arena': {'rounds': arena_rounds},
        'robot': robot,
        'teleop': {
            'type': 'openarmx_leader_ros2',
            'input_source': input_source,
            'schema_config': schema_path,
            'ros2': {
                'command_timeout_s': 1.0,
                'connect_timeout_s': 60.0,
                'require_live_commands': True,
                'require_non_arm_commands': True,
                'require_both_arm_commands': True,
            },
        },
        'dataset': {
            'repo_id': collection_settings['dataset_repo_id'],
            'root': collection_settings['dataset_path'],
            'push_to_hub': False,
            'num_episodes': collection_settings['episodes'],
            'fps': collection_settings['fps'],
            'episode_time_s': collection_settings['episode_time_s'],
            'reset_time_s': collection_settings['reset_time_s'],
            'single_task': collection_settings['task'],
        },
        'display_data': False,
        'resume': False,
        'runtime': {
            'ros_setup': simulation.ros_setup,
            'underlay_setup': simulation.underlay_setup,
            'isaac_ros2_utils_setup': simulation.isaac_ros2_utils_setup,
            'repo_root': simulation.repo_root,
            'isaac_path': simulation.isaac_path,
            'ros_domain_id': simulation.ros_domain_id,
            'ros_localhost_only': simulation.ros_localhost_only,
            'headless': simulation.headless,
            'display': simulation.display,
        },
        'machine_profile': machine_profile,
        'remote_profile': machine_profile if not simulation.local else None,
        'runtime_files': [
            {'path': path, 'content_base64': payload}
            for path, payload in runtime_files
        ],
    }


def process_failure_reason(process: QProcess, exit_code: int) -> str:
    """Extract failure reason from QProcess."""
    if process.error() != QProcess.UnknownError:
        return process.errorString()
    return f'exit code {exit_code}'


class SimulationMixin:
    """Mixin providing simulation-related functionality for MainWindow."""

    def _on_simulation_backend_selected(self, backend: str) -> bool:
        """保留向后兼容，但现在只有 Arena 一个后端。"""
        if backend != ARENA_BACKEND:
            self._append_simulation_log(f'[警告] 仿真后端 {backend} 不再支持，已统一为 Arena')
            backend = ARENA_BACKEND

        self.simulation_backend = ARENA_BACKEND
        self.settings.setValue(SIMULATION_BACKEND_SETTING_KEY, ARENA_BACKEND)
        self.settings.sync()
        return True

    def _apply_simulation_backend_state(self) -> None:
        """应用 Arena 后端状态（现在是唯一后端）。"""
        if not hasattr(self, 'simulation_control_panel'):
            return

        is_simulation = self.runtime_mode == SIM_MODE
        self.simulation_control_panel.setVisible(False)
        if hasattr(self, 'simulation_connection_card'):
            self.simulation_connection_card.setVisible(False)
        if hasattr(self, 'simulation_options_card'):
            self.simulation_options_card.setVisible(False)
        for name in (
            'simulation_launch_card',
            'simulation_rviz_launch_card',
            'simulation_robot_control_card',
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setVisible(False)

        # Arena 面板始终在仿真模式下可见
        is_arena = is_simulation
        arena_panel = getattr(self, 'arena_control_panel', None)
        if arena_panel is not None:
            arena_panel.configuration_panel.setVisible(is_arena)
            arena_panel.launch_panel.setVisible(is_arena)
            arena_panel.selection_panel.setVisible(is_arena)
        if hasattr(self, 'arena_capture_card'):
            self.arena_capture_card.setVisible(is_arena)
        if hasattr(self, 'scene_task_classic_card'):
            self.scene_task_classic_card.setVisible(not (is_simulation and self.simulation_backend == ARENA_BACKEND))
        for widget in (
            getattr(self, 'single_entry_session_card', None),
            getattr(self, 'single_entry_session_controls', None),
        ):
            if widget is not None:
                widget.setVisible(is_simulation)
        if hasattr(self, 'data_collection_subtitle'):
            self.data_collection_subtitle.setText(
                'Arena 采集：Episode 存为 HDF5，质检通过后可导出 LeRobot。'
                if is_arena else
                '仿真采集：Episode 存为 HDF5，质检通过后可导出 LeRobot。'
                if is_simulation else
                '配置要保存的数据，系统自动检查状态后开始录制。'
            )
        if hasattr(self, 'arena_data_backend_notice'):
            self.arena_data_backend_notice.setText(
                'Arena 原始 Episode 保留为 HDF5；导出并验证 LeRobot 数据集后即可在本 GUI 训练页使用。'
            )
            self.arena_data_backend_notice.setVisible(is_arena)
        if hasattr(self, 'arena_capture_api_timer'):
            self.arena_capture_api_timer.stop()
        if hasattr(self, 'inference_page_title'):
            self._configure_inference_runtime_mode(is_simulation)
        self._refresh_simulation_task_buttons()



    def _refresh_simulation_gpu_choices(self, target: dict) -> None:
        machine_name = str(target.get('name', ''))
        command = self._gpu_query_command(target)
        if command is None:
            self._append_simulation_log(f'[GPU] {machine_name} 配置无效，保留当前 GPU 列表')
            return
        program, arguments = command
        gpu_id = int(self.sim_gpu_combo.currentData() or 0)
        previous = getattr(self, '_gpu_query_process', None)
        if previous is not None:
            previous.kill()
        process = QProcess(self)
        self._gpu_query_process = process
        timed_out = False

        timeout = QTimer(process)
        timeout.setSingleShot(True)

        def _on_timeout():
            nonlocal timed_out
            timed_out = True
            process.kill()

        timeout.timeout.connect(_on_timeout)

        def _settle(devices, reason=''):
            if getattr(self, '_gpu_query_process', None) is not process:
                return
            self._gpu_query_process = None
            timeout.stop()
            if devices:
                self._set_simulation_gpu_choices(devices, gpu_id)
            else:
                self._append_simulation_log(
                    f'[GPU] {machine_name} GPU 查询失败：{reason or "未检测到 GPU"}，保留当前列表'
                )

        def _on_finished(exit_code, exit_status):
            if exit_status == QProcess.NormalExit and exit_code == 0:
                output = bytes(process.readAllStandardOutput()).decode(errors='replace')
                _settle(parse_cuda_devices(output))
            else:
                fallback = parse_proc_cuda_devices() if target.get('local', False) else None
                _settle(fallback, '查询超时' if timed_out else process_failure_reason(process, exit_code))
            process.deleteLater()

        def _on_error(_error):
            fallback = parse_proc_cuda_devices() if target.get('local', False) else None
            _settle(fallback, '查询超时' if timed_out else process.errorString())

        process.finished.connect(_on_finished)
        process.errorOccurred.connect(_on_error)
        process.start(program, arguments)
        timeout.start(GPU_QUERY_TIMEOUT_MS)



    def _set_simulation_gpu_choices(self, devices: list[tuple[int, str]], gpu_id: int) -> None:
        blocker = QSignalBlocker(self.sim_gpu_combo)
        self.sim_gpu_combo.clear()
        for device_id, name in devices:
            self.sim_gpu_combo.addItem(f'cuda:{device_id} · {name}', device_id)
        index = self.sim_gpu_combo.findData(gpu_id)
        if index < 0:
            self.sim_gpu_combo.addItem(f'cuda:{gpu_id} · 配置设备', gpu_id)
            index = self.sim_gpu_combo.count() - 1
        self.sim_gpu_combo.setCurrentIndex(index)
        del blocker



    def _reset_simulation_gpu_choices(self) -> None:
        """Reset the GPU list to its placeholder until a machine is connected."""
        blocker = QSignalBlocker(self.sim_gpu_combo)
        self.sim_gpu_combo.clear()
        self.sim_gpu_combo.addItem('（未连接 — 连接机器后自动扫描）', None)
        del blocker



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
            if target.get('role') == 'training':
                continue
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
        self.sim_gpu_combo.addItem('（未连接 — 连接机器后自动扫描）', None)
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
        self.sim_headless_check = QCheckBox('Headless')
        self.sim_headless_check.setObjectName('simulationHeadless')
        self.sim_headless_check.setChecked(True)
        self.sim_webrtc_check = QCheckBox('启动 WebRTC')
        self.sim_webrtc_check.setObjectName('simulationWebrtc')
        # WebRTC livestream only exists in the headless launch path.
        self.sim_webrtc_check.toggled.connect(
            lambda checked: self.sim_headless_check.setChecked(True) if checked else None
        )
        self.simulation_rviz_optional_check = QCheckBox('启动 RViz')
        self.simulation_rviz_optional_check.setObjectName('simulationOptionalRviz')
        self.simulation_rviz_optional_check.setToolTip(
            '可选 ROS 2 可视化 sidecar；由统一 Isaac Lab Session 一并检查和启动。'
        )
        self.simulation_optional_teleop = QCheckBox('启动遥操作')
        self.simulation_optional_teleop.setObjectName('simulationOptionalTeleop')
        self.simulation_optional_teleop.setChecked(True)
        self.simulation_optional_teleop.setToolTip(
            '勾选后启动仿真时连接遥操作；不勾选则场景静置，不生成或接收控制指令。'
        )
        options_form.addRow('ROS Domain ID', self.sim_domain_value_label)
        options_form.addRow('GPU', self.sim_gpu_combo)
        options_form.addRow('渲染频率（Hz）', self.sim_render_spin)
        options_form.addRow('物理频率（Hz）', self.sim_physics_spin)
        options_form.addRow('环境控制频率（Hz）', self.sim_control_spin)
        display_mode_row = QHBoxLayout()
        display_mode_row.setContentsMargins(0, 0, 0, 0)
        display_mode_row.addWidget(self.sim_headless_check)
        display_mode_row.addWidget(self.sim_webrtc_check)
        display_mode_row.addStretch()
        options_form.addRow('显示模式', display_mode_row)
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
            '只显示“传感启动”页已启用并实际发布图像的相机；不会启动相机。'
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
        self.sim_dataset_root_value = str(
            values.get('dataset_root') or target.get('dataset_root', '')
        )
        if hasattr(self, 'sim_dataset_root_edit'):
            blocker = QSignalBlocker(self.sim_dataset_root_edit)
            self.sim_dataset_root_edit.setText(self.sim_dataset_root_value)
            del blocker
        if hasattr(self, 'single_entry_dataset_root_edit'):
            # 数据采集页「存放路径」= 该机器的原始 Episode 保存目录（arena_hdf5_root），
            # 与 LeRobot 导出根目录（dataset_root）解耦。
            blocker = QSignalBlocker(self.single_entry_dataset_root_edit)
            self.single_entry_dataset_root_edit.setText(
                str(target.get('arena_hdf5_root', '') or '')
            )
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
        self._reset_simulation_gpu_choices()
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
                self.sim_dataset_root_edit.text().strip()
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
            self.sim_dataset_root_edit.text().strip()
            if hasattr(self, 'sim_dataset_root_edit')
            else getattr(self, 'sim_dataset_root_value', '')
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



    def _on_legacy_simulation_dataset_root_changed(self, value: str):
        self.sim_dataset_root_value = value.strip()
        self._refresh_single_entry_output_summary()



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


    # ─── 环境医生（preflight 附带检查：只报告，不阻塞启动）──────────

    def _arena_env_doctor_spec(self, target: dict) -> dict:
        """把当前目标机器的环境医生检查项装配成 preflight 脚本参数。

        转换 env 用机器配置的 lerobot_python；训练 env：本机用训练页配置的
        conda 环境名（未配置则探 PATH），远端仿真机用它自己的 lerobot_python。
        """
        profile_python = str(target.get('lerobot_python', '')).strip()
        if target.get('local', True):
            env_name = str(
                self.settings.value(TRAINING_LOCAL_ENV_SETTING_KEY, '') or ''
            ).strip()
            training_python = f'conda:{env_name}' if env_name else 'PATH'
        else:
            training_python = profile_python or 'PATH'
        dataset_paths = ['~/data', '~/datasets']
        for field in ('dataset_root', 'episode_root'):
            value = str(target.get(field, '')).strip()
            if value:
                dataset_paths.append(value)
        dialog = getattr(self, 'simulation_machine_config_dialog', None)
        if dialog is not None:
            vla_workspace = dialog.vla_workspace_edit.text().strip()
            if vla_workspace:
                dataset_paths.append(f'{vla_workspace}/datasets')
        ordered = []
        for path in dataset_paths:
            if path and path not in ordered:
                ordered.append(path)
        return {
            'conversion_python': profile_python,
            'training_python': training_python,
            'dataset_paths': ordered,
        }

    def _arena_env_doctor_handle_line(self, line: str) -> None:
        """解析一行 ENVDOCTOR 协议行：存结果并输出一条明细日志。"""
        payload = line.strip()[len(ENV_DOCTOR_LINE_PREFIX):]
        key, _, value = payload.partition('=')
        key = key.strip()
        value = value.strip()
        if not key:
            return
        results = getattr(self, '_arena_env_doctor_results', None)
        if results is None:
            results = self._arena_env_doctor_results = {}
        results[key] = value
        self._append_simulation_log(
            f'[环境医生] {self._arena_env_doctor_detail(key, value)}'
        )

    def _arena_env_doctor_detail(self, key: str, value: str) -> str:
        if key == 'lerobot_convert':
            return f'转换 env lerobot：{value}'
        if key == 'lerobot_train':
            return f'训练 env lerobot：{value}'
        if key == 'which_python':
            return f'which python：{value}'
        if key == 'conda_prefix':
            return f'CONDA_PREFIX：{value}'
        if key == 'gpu':
            name, used, total = self._arena_env_doctor_parse_gpu(value)
            if name is None:
                return 'GPU：未检测到（nvidia-smi 不可用或无 GPU）'
            return f'GPU：{name} · 已用 {used} MiB / 共 {total} MiB'
        if key == 'ffmpeg':
            return f'ffmpeg：{value}'
        if key == 'data_dirs':
            if value == '（无惯常数据集目录）':
                return '数据集目录：未发现惯常数据集目录（~/data、~/datasets、dataset_root 等）'
            return f'数据集目录：{value}'
        return f'{key}：{value}'

    @staticmethod
    def _arena_env_doctor_parse_gpu(value: str):
        """'名称, 已用, 总量' → (名称, 已用, 总量)；解析失败 → (None, 0, 0)。"""
        parts = [part.strip() for part in value.split(',')]
        if len(parts) < 3:
            return None, 0, 0
        try:
            used = int(parts[-2])
            total = int(parts[-1])
        except ValueError:
            return None, 0, 0
        return ', '.join(parts[:-2]), used, total

    @staticmethod
    def _arena_env_doctor_gpu_short_name(name: str) -> str:
        short = name
        for token in ('NVIDIA', 'GeForce', 'Quadro', 'Tesla', 'RTX', 'GTX', 'Generation'):
            short = re.sub(rf'\b{re.escape(token)}\b', ' ', short)
        short = re.sub(r'[^A-Za-z0-9._-]+', '', short)
        return short or name.strip()

    def _arena_env_doctor_summary(self, results: dict) -> tuple[bool, str, list[str]]:
        """环境医生结果 → (全部健康, ✅ 摘要段, 缺项列表)。

        results 为空（医生未运行）→ (True, '', [])，状态行维持旧文案。
        """
        if not results:
            return True, '', []
        convert = str(results.get('lerobot_convert', '')).strip()
        train = str(results.get('lerobot_train', '')).strip()
        gpu_value = str(results.get('gpu', '')).strip()
        ffmpeg = str(results.get('ffmpeg', '')).strip()

        def installed(version: str) -> bool:
            return bool(version) and version != '未装'

        convert_missing = not installed(convert)
        train_missing = not installed(train)
        missing: list[str] = []
        if convert_missing and train_missing:
            missing.append('lerobot未装')
        else:
            if convert_missing:
                missing.append(f'lerobot {train}未装(转换env)')
            if train_missing:
                missing.append(f'lerobot {convert}未装(训练env)')

        gpu_summary = ''
        name, used, total = self._arena_env_doctor_parse_gpu(gpu_value)
        if name is None:
            missing.append('GPU未检测到')
        else:
            free_gib = max(0, round((total - used) / 1024))
            gpu_summary = f'GPU[{self._arena_env_doctor_gpu_short_name(name)}] 空闲{free_gib}G'

        if ffmpeg in ('', '未装'):
            missing.append('ffmpeg未装')

        if missing:
            return False, '', missing

        if convert == train:
            lerobot_summary = f'lerobot {convert}'
        else:
            lerobot_summary = f'lerobot 转换{convert}/训练{train}'
        return True, f'{lerobot_summary} · {gpu_summary} · ffmpeg✓', []



    def _on_simulation_start(self):
        if self.runtime_mode != SIM_MODE:
            self._append_simulation_log('请先切换到 sim 模式，再启动 Arena。')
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
        # 「启动仿真/遥操作」按钮已迁入「传感启动」页：启动日志同步到该页运行日志区
        sensor_view = getattr(self, 'simulation_sensor_log_view', None)
        if sensor_view is not None and sensor_view not in (
            self.simulation_log_view,
            diagnostic_view,
        ):
            sensor_view.append(text)
            sensor_view.moveCursor(QTextCursor.End)



    def _append_simulation_sensor_log(self, text: str):
        view = getattr(self, 'simulation_sensor_log_view', None)
        if view is None:
            view = getattr(self, 'sensor_log_view', None)
        if view is None:
            return
        view.append(text)
        view.moveCursor(QTextCursor.End)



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
            self.hdf5_to_lerobot_runner,
            self.isaaclab_preflight_runner,
            self.isaaclab_worker_runner,
        )


    def _simulation_runtime_active(self) -> bool:
        """Return whether the configured local simulation runtime is reachable."""
        if self.runtime_mode != SIM_MODE:
            return False
        if self.simulation_backend == ARENA_BACKEND:
            if self.simulation_target_combo.currentData() != 'local':
                return False
            probe = getattr(self, '_arena_runtime_probe', None)
            if probe is None:
                probe = self._arena_runtime_probe = ArenaRuntimeProbe()
            return probe.is_active()
        return self._isaacsim_launch_is_active()


    def _arena_runtime_visible(self) -> bool:
        """Arena 运行时是否对本机界面可见：本机探 24105；远程看 GUI 启动的仿真进程。

        远程仿真机上的 24105 只监听其本机回环，本机探不到；GUI 启动的 ssh 会话
        （runner.is_running）存活即视为仿真运行中，传感页据此开放相机预览。
        """
        if self.runtime_mode != SIM_MODE or self.simulation_backend != ARENA_BACKEND:
            return False
        if self.simulation_target_combo.currentData() == 'local':
            return self._simulation_runtime_active()
        runner = getattr(self, 'arena_kit_runner', None)
        return bool(runner is not None and runner.is_running)


    def _sync_arena_camera_preview(self):
        target_id = self.simulation_target_combo.currentData()
        if target_id == 'local':
            register_target = ('127.0.0.1', 24106)
        else:
            profile = self.simulation_targets.get(target_id, {})
            register_host = str(profile.get('host', '')).strip()
            register_target = (register_host, 24106) if register_host else None
        should_receive = (
            self.runtime_mode == SIM_MODE
            and self.simulation_backend == ARENA_BACKEND
            and self.page_stack.currentIndex() == PAGE_SENSORS
            and self._arena_runtime_visible()
            and any(
                controls['enabled'].isChecked() and controls['preview'].isChecked()
                for controls in self.sim_camera_controls.values()
            )
        )
        receiver = getattr(self, '_arena_camera_receiver', None)
        if not should_receive:
            if receiver is not None:
                receiver.stop()
            self._arena_camera_preview_failed = False
            return
        if getattr(self, '_arena_camera_preview_failed', False):
            return
        if receiver is None:
            receiver = ArenaCameraStreamReceiver(
                self._on_camera_preview_frame,
                self._on_arena_camera_stream_error,
                register_target=register_target,
                parent=self,
            )
            self._arena_camera_receiver = receiver
        elif receiver.register_target != register_target:
            receiver.stop()
            receiver.register_target = register_target
        if not receiver.is_running and receiver.start():
            self._append_simulation_sensor_log(
                f'正在接收 Arena 相机画面（UDP {receiver.port}）。'
            )
        elif not receiver.is_running:
            self._arena_camera_preview_failed = True


    def _on_arena_camera_stream_error(self, message: str):
        self._append_simulation_sensor_log(f'[ERR] Arena 相机预览接收失败：{message}')
        for sensor_id, preview in self.sim_sensor_preview_checks.items():
            if preview.isChecked():
                self._set_simulation_camera_preview_placeholder(
                    sensor_id, 'Arena 相机流不可用'
                )


    def _stop_arena_camera_preview(self):
        receiver = getattr(self, '_arena_camera_receiver', None)
        if receiver is not None:
            receiver.stop()
        self._arena_camera_preview_failed = False



    def _refresh_simulation_sensor_controls(self):
        if not hasattr(self, 'sim_sensor_controls'):
            return
        arena_mode = (
            self.runtime_mode == SIM_MODE
            and self.simulation_backend == ARENA_BACKEND
        )
        active = self.runtime_mode == SIM_MODE and self._simulation_runtime_active()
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
        sim_camera_controls = getattr(self, 'sim_camera_controls', self.camera_controls)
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
                if arena_mode and sensor_id.startswith('camera_'):
                    camera_key = sensor_id.removeprefix('camera_')
                    camera_enabled = sim_camera_controls[camera_key]['enabled'].isChecked()
                    if not camera_enabled and preview.isChecked():
                        blocker = QSignalBlocker(preview)
                        preview.setChecked(False)
                        del blocker
                    remote_runner = getattr(self, 'arena_kit_runner', None)
                    remote_running = bool(
                        remote_runner is not None and remote_runner.is_running
                    )
                    preview_ok = active if local_preview else remote_running
                    preview.setEnabled(camera_enabled and preview_ok)
                    preview.setToolTip(
                        '' if preview_ok or local_preview else
                        '远程仿真相机预览：启动仿真后可用。'
                    )
                else:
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
            for controls in sim_camera_controls.values():
                controls['enabled'].setEnabled(not batch_busy)
            selected = tuple(
                f'camera_{key}' for key, controls in sim_camera_controls.items()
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
            radar_enabled = bool(
                getattr(getattr(self, 'sim_radar_enabled', None), 'isChecked', lambda: False)()
            )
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
            self.btn_lidar.setEnabled(can_control_radar and radar_enabled and radar_startable)
            self.btn_lidar_stop.setEnabled(can_control_radar and radar_stoppable)
            localization_running = self.simulation_localization_runner.is_running
            localization_ready = all(
                self._simulation_sensor_states.get(sensor_id) == 'active'
                for sensor_id in radar_sensors
            )
            localization_enabled = bool(
                getattr(getattr(self, 'sim_localization_enabled', None), 'isChecked', lambda: True)()
            )
            self.btn_fast_lio_start.setEnabled(
                available and not request_busy and not localization_running
                and not batch_busy and localization_ready and localization_enabled
            )
            self.btn_fast_lio_stop.setEnabled(localization_running)
            self.sensor_localization_mode.setEnabled(not localization_running)
            if hasattr(self, 'sim_localization_enabled'):
                self.sim_localization_enabled.setEnabled(not localization_running)
            self.sim_localization_source_combo.setEnabled(not localization_running)
            fastlio_selected = (
                self.sim_localization_source_combo.currentData() == 'fastlio2'
            )
            if hasattr(self, 'sim_localization_mode_label'):
                self.sim_localization_mode_label.setVisible(fastlio_selected)
            self.sensor_localization_mode.setVisible(fastlio_selected)
            self.btn_fast_lio_start.setVisible(fastlio_selected)
            self.btn_fast_lio_stop.setVisible(fastlio_selected)
            self.sim_localization_frequency_combo.setEnabled(
                not task_busy and not localization_running
            )
            if hasattr(self, 'sim_lidar_frequency'):
                self.sim_lidar_frequency.setEnabled(
                    radar_enabled and not task_busy and not batch_busy
                )
            if hasattr(self, 'sim_imu_frequency'):
                self.sim_imu_frequency.setEnabled(
                    radar_enabled and not task_busy and not batch_busy
                )
            if hasattr(self, 'sim_tactile_enabled'):
                tactile_enabled = self.sim_tactile_enabled.isChecked()
                self.sim_tactile_enabled.setEnabled(not task_busy and not batch_busy)
                self.sim_tactile_profile.setEnabled(not task_busy and not batch_busy)
                self.sim_tactile_status.setText(
                    '● 等待仿真接口' if not self._simulation_sensor_ready
                    else '● 未启用'
                )
        self.btn_simulation_sensor_refresh.setEnabled(active and not request_busy)
        if self.runtime_mode == 'sim':
            self._refresh_sensor_runtime_statuses(write_log=False)
        if arena_mode:
            self._sync_arena_camera_preview()
        self._refresh_simulation_video_controls()



    def _on_simulation_localization_source_changed(self):
        fastlio_selected = (
            self.sim_localization_source_combo.currentData() == 'fastlio2'
        )
        self.sim_localization_mode_label.setVisible(fastlio_selected)
        self.sim_sensor_localization_mode.setVisible(fastlio_selected)
        self._refresh_simulation_sensor_controls()



    def _camera_render_profile(self) -> str:
        """当前渲染画质档位；控件缺失时回落到 QSettings，再回落到 low。"""
        widget = getattr(self, 'sim_camera_render_profile', None)
        if widget is not None:
            profile = str(widget.currentData() or '').strip().lower()
            if profile:
                return profile
        settings = getattr(self, 'settings', None)
        if settings is not None:
            profile = str(
                settings.value('simulation/camera_render_profile', 'low', type=str)
                or 'low'
            ).strip().lower()
            if profile:
                return profile
        return 'low'



    def _on_camera_render_profile_changed(self, _index=None):
        """渲染画质是仿真启动参数，切换即持久化，运行期间由冻结逻辑禁用。"""
        widget = getattr(self, 'sim_camera_render_profile', None)
        settings = getattr(self, 'settings', None)
        if widget is None or settings is None:
            return
        settings.setValue(
            'simulation/camera_render_profile',
            str(widget.currentData() or 'low').strip().lower(),
        )
        settings.sync()



    def _refresh_simulation_sensor_status(self):
        if (
            self.runtime_mode == SIM_MODE
            and self.simulation_backend == ARENA_BACKEND
        ):
            self._refresh_simulation_sensor_controls()
            return
        if (
            self.runtime_mode != 'sim'
            or not self._simulation_runtime_active()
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
            and self.sim_camera_controls[
                sensor_id.removeprefix('camera_')
            ]['video'].isChecked()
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
            f'camera_{key}' for key, controls in self.sim_camera_controls.items()
            if controls['enabled'].isChecked()
        )
        self._on_simulation_sensor_batch(selected, action, '所选仿真相机')



    def _on_simulation_radar_batch(self, action: str):
        if action == 'create' and hasattr(self, 'sim_radar_enabled'):
            if not self.sim_radar_enabled.isChecked():
                self._append_simulation_sensor_log('请先启用雷达，再启动雷达传感器。')
                return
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
                f'camera_{key}' for key, controls in self.sim_camera_controls.items()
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



    def _refresh_simulation_task_buttons(self):
        if not hasattr(self, 'btn_simulation_vr_start'):
            return
        simulation_mode = self.runtime_mode == 'sim'
        arena_mode = simulation_mode and self.simulation_backend == ARENA_BACKEND
        simulation_active = simulation_mode and self._isaacsim_launch_is_active()
        isaaclab_worker_running = self.isaaclab_worker_runner.is_running
        isaaclab_preflight_running = self.isaaclab_preflight_runner.is_running
        record_configuration_frozen = bool(
            getattr(self, '_simulation_record_start_pending', False)
            or self.simulation_record_preflight_runner.is_running
            or self.simulation_record_runner.is_running
        )
        session_configuration_frozen = (
            isaaclab_worker_running
            or isaaclab_preflight_running
            or self._single_entry_launch_pending
            or record_configuration_frozen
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
                'sim_localization_enabled',
                'sim_localization_source_combo',
                'sim_localization_frequency_combo',
            )
        ]
        for widget in frozen_configuration_widgets:
            if widget is not None:
                widget.setEnabled(not session_configuration_frozen)
        sim_camera_controls = getattr(self, 'sim_camera_controls', self.camera_controls)
        if hasattr(self, 'sim_camera_profile'):
            self.sim_camera_profile.setEnabled(not session_configuration_frozen)
        if hasattr(self, 'sim_camera_render_profile'):
            self.sim_camera_render_profile.setEnabled(not session_configuration_frozen)
        for controls in sim_camera_controls.values():
            controls['enabled'].setEnabled(not session_configuration_frozen)
            if controls.get('frequency') is not None:
                controls['frequency'].setEnabled(not session_configuration_frozen)
        for controls in self.sim_sensor_configuration_controls.values():
            controls['enabled'].setEnabled(not session_configuration_frozen)
            if controls.get('frequency') is not None:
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
                widget.setVisible(
                    not simulation_mode
                    or (
                        getattr(self, 'data_mode_combo', None) is not None
                        and self.data_mode_combo.currentData() == 'ros2_direct'
                    )
                )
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
            arena_capture_card.setVisible(arena_mode)
        inference_runtime_active = (arena_mode or simulation_active) if simulation_mode else True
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
        data_mode = (
            self.data_mode_combo.currentData()
            if hasattr(self, 'data_mode_combo') else 'ground_truth'
        )
        if hasattr(self, 'data_mode_combo'):
            self.data_mode_combo.setEnabled(not arena_running)
            self._refresh_collection_data_mode_view()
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
            self.btn_single_entry_session_start.setText('启动仿真')
            self.btn_single_entry_session_stop.setEnabled(
                simulation_mode and (isaaclab_worker_running or arena_running)
            )
            self.single_entry_teleop_combo.setEnabled(
                simulation_mode and not isaaclab_worker_running
                and not isaaclab_preflight_running
            )
        for button in (
            getattr(self, 'btn_single_entry_episode_start', None),
            getattr(self, 'btn_single_entry_episode_save', None),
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
                '传感器由传感启动页统一冻结'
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
            self.hdf5_to_lerobot_runner,
            ))
            arena_allowed = (
                arena_mode
                and bool(self.arena_control_panel.repo_root)
                and bool(self.arena_control_panel.python_path)
                and not classic_tasks_busy
            )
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
            self.arena_control_panel.set_classic_import_availability(
                simulation_active
                and not task_busy
                and not real_record_running
                and not arena_running
            )
        if hasattr(self, 'btn_data_collection_start'):
            self.btn_data_collection_start.setEnabled(
                (
                    not simulation_mode and data_runtime_active
                    or simulation_mode and arena_mode
                    and data_mode == 'ros2_direct'
                    and arena_kit_running and arena_ros_running
                    and not self._simulation_record_start_pending
                )
                and not record_running and not record_checking
                and not inference_running and not inference_checking and not scene_loading
                and not (vr_running and self._simulation_record_start_pending)
            )
        if False:  # VR input source combo removed for simulation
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
                    arena_mode
                    or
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
            self.inference_human_takeover_button.setEnabled(
                self.runtime_mode == 'real' and inference_running
            )
            if not inference_running and not inference_checking:
                if arena_mode and self._arena_evaluation_conflicts_with_collection(
                    self._selected_inference_machine_profile()
                ):
                    status = '同机正在采集，不能启动评测。'
                elif not checkpoint_selected:
                    status = '请选择模型和 checkpoint。'
                elif arena_mode:
                    status = 'Arena 评测条件已满足，可以开始。'
                elif simulation_mode and not simulation_active:
                    status = '请先在仿真控制页启动 Isaac Sim。'
                elif self._inference_sensor_requirements and not self._inference_sensor_ready:
                    status = '请在“传感启动”页面启用所需传感器，并等待输入消息就绪。'
                elif vr_running or record_running or real_record_running:
                    status = '请先停止遥操作或数据采集。'
                else:
                    status = '推理条件已满足，可以开始。'
                self.inference_runtime_status.setText(
                    f"{'仿真模式：' if simulation_mode else ''}{status}"
                )
        if hasattr(self, 'arena_batch_start_button'):
            target = self._selected_inference_machine_profile()
            batch_conflict = self._arena_evaluation_conflicts_with_collection(target)
            batch_has_tasks = any(
                checkbox.isChecked()
                for checkbox in self.arena_batch_task_checks.values()
            )
            batch_ready = (
                self.arena_batch_checkpoint_list.count() > 0
                and batch_has_tasks
                and not batch_conflict
            )
            self.arena_batch_start_button.setEnabled(
                arena_mode and batch_ready and not inference_running
                and not inference_checking and not record_checking
            )
            self.arena_batch_status.setText(
                '同机正在采集，不能启动评测。'
                if batch_conflict else '批量评测运行中。'
                if getattr(self, '_arena_batch_eval_active', False) else '批量评测就绪。'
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
            or self.hdf5_to_lerobot_runner.is_running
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
            if False:  # VR input source combo removed for simulation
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



    def _simulation_vla_path(self, path: str, *, config=None) -> str:
        return SimulationTaskCommandBuilder.map_vla_workspace_path(
            path,
            config.vla_workspace
            if config is not None
            else self.sim_vla_workspace_edit.text().strip(),
        )



    def _simulation_capture_camera_config(self) -> str:
        if self.simulation_backend == ARENA_BACKEND:
            return os.path.join(
                WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'cameras',
                'cameras_config_arena_30fps.yaml',
            )
        return self.edit_data_camera.text().strip()


    def _simulation_runtime_files(
        self, *paths: str | None, config=None
    ) -> tuple[tuple[str, str], ...]:
        import base64

        files = []
        for path in paths:
            if not path:
                continue
            with open(path, 'rb') as stream:
                payload = base64.b64encode(stream.read()).decode('ascii')
            files.append((self._simulation_vla_path(path, config=config), payload))
        return tuple(files)



    def _simulation_record_collection_settings(self) -> dict:
        """Return the active simulation recorder settings without altering real-page fields."""
        return {
            'dataset_repo_id': self.edit_data_repo.text().strip(),
            'dataset_path': self._data_collection_dataset_root(),
            'task': self.edit_data_task.text(),
            'episodes': self.spin_data_episodes.value(),
            'fps': self.spin_data_fps.value(),
            'episode_time_s': self.spin_data_episode_time.value(),
            'reset_time_s': self.spin_data_reset_time.value(),
        }


    def _set_simulation_record_settings_enabled(self, enabled: bool) -> None:
        controls = (
            'collection_mode_combo',
            'simulation_target_combo',
            'collection_storage_path_edit',
            'collection_storage_browse_button',
            'collection_output_fps_combo',
            'collection_clock_sync_combo',
            'collection_episodes_spin',
            'collection_episode_duration_spin',
            'collection_rest_duration_spin',
            'single_entry_dataset_id_edit',
            'sim_dataset_root_edit',
        )
        widgets = [getattr(self, name, None) for name in controls]
        arena_panel = getattr(self, 'arena_control_panel', None)
        if arena_panel is not None:
            widgets.extend((
                getattr(arena_panel, 'scene_combo', None),
                getattr(arena_panel, 'task_combo', None),
            ))
        widgets.extend((
            getattr(self, 'scene_combo_page2', None),
            getattr(self, 'task_combo_page2', None),
        ))
        unique_widgets = []
        seen = set()
        for widget in widgets:
            if widget is None or id(widget) in seen:
                continue
            seen.add(id(widget))
            unique_widgets.append(widget)

        if not enabled:
            if not hasattr(self, '_simulation_record_controls_enabled_before_lock'):
                self._simulation_record_controls_enabled_before_lock = [
                    (widget, widget.isEnabled()) for widget in unique_widgets
                ]
            for widget in unique_widgets:
                widget.setEnabled(False)
            return

        previous_states = getattr(
            self, '_simulation_record_controls_enabled_before_lock', None
        )
        if previous_states is not None:
            for widget, was_enabled in previous_states:
                widget.setEnabled(was_enabled)
            del self._simulation_record_controls_enabled_before_lock


    def _clear_simulation_record_collection_route(self) -> None:
        self._simulation_record_collection_settings_snapshot = None
        self._simulation_record_task_config_snapshot = None
        self._simulation_record_start_pending = False
        self._set_simulation_record_settings_enabled(True)
        if self.runtime_mode == SIM_MODE and hasattr(self, '_refresh_arena_capture_status'):
            self._refresh_arena_capture_status()


    def _on_simulation_data_preflight(self) -> bool:
        self._simulation_record_preflight_passed = False
        if self.simulation_record_preflight_runner.is_running:
            return False

        if getattr(self, '_simulation_record_collection_settings_snapshot', None) is None:
            self._simulation_record_collection_settings_snapshot = dict(
                self._simulation_record_collection_settings()
            )
        collection_settings = dict(
            self._simulation_record_collection_settings_snapshot
        )
        arena_runner = getattr(self, 'arena_kit_runner', None)
        arena_runtime_active = bool(
            self.runtime_mode == SIM_MODE
            and self.simulation_backend == ARENA_BACKEND
            and arena_runner is not None
            and arena_runner.is_running
        )
        if not self._isaacsim_launch_is_active() and not arena_runtime_active:
            self.data_collection_status.setText(
                '请先在仿真控制页启动 Arena Kit 或经典 Isaac Sim。'
            )
            self.btn_data_collection_start.setEnabled(False)
            self._clear_simulation_record_collection_route()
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
                '/compressed'
                if self.simulation_backend == ARENA_BACKEND
                or self._camera_config_uses_compressed()
                else ''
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
            runtime_files = self._simulation_runtime_files(
                schema_path, tactile_path, config=config
            )
            command = SimulationTaskCommandBuilder.build_record_preflight(
                config,
                schema_path=self._simulation_vla_path(schema_path, config=config),
                camera_path=self._simulation_vla_path(
                    self._simulation_capture_camera_config(), config=config
                ),
                dataset_path=collection_settings['dataset_path'],
                camera_topics=camera_topics,
                sensor_ids=sensor_ids,
                additional_topics=additional_topics,
                runtime_files=runtime_files,
                require_lio='fast_lio' in selected,
            )
        except (ValueError, OSError) as exc:
            self.data_collection_status.setText(f'仿真采集配置无效：{exc}')
            self._append_data_collection_log(f'[仿真检查] {exc}')
            self.btn_data_collection_start.setEnabled(False)
            self._clear_simulation_record_collection_route()
            return False
        self.data_config_card.setEnabled(False)
        # NOTE(refactor 2026-10): 旧 VR 输入下拉已并入统一遥操作选择器。
        source_label = (
            '模拟 VR 输入' if self._arena_synthetic_input()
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
            self._simulation_record_task_config_snapshot = config
            self.simulation_record_preflight_runner.start(config, command)
        except (RuntimeError, OSError) as exc:
            self.data_config_card.setEnabled(True)
            self.data_collection_status.setText(f'仿真采集检查未启动：{exc}')
            self._append_data_collection_log(f'[仿真检查] 未启动：{exc}')
            self._clear_simulation_record_collection_route()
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
        simulated_input = self._arena_synthetic_input()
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
            else:
                self._clear_simulation_record_collection_route()
        else:
            self._clear_simulation_record_collection_route()
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()



    def _begin_simulation_data_collection(self):
        if self._process_running(self._proc_data_collection):
            return
        try:
            config = getattr(
                self, '_simulation_record_task_config_snapshot', None
            )
            if config is None:
                config = self._simulation_task_config()
            if str(self.simulation_target_combo.currentData()) != config.simulation.target_id:
                raise ValueError(
                    '仿真目标在采集检查后已更改，请重新执行采集检查。'
                )
            settings_snapshot = getattr(
                self, '_simulation_record_collection_settings_snapshot', None
            )
            collection_settings = dict(
                settings_snapshot
                if settings_snapshot is not None
                else self._simulation_record_collection_settings()
            )
            self._simulation_record_collection_settings_snapshot = dict(
                collection_settings
            )
            schema_path = self._prepare_data_runtime_schema()
            tactile_path = self._prepare_data_tactile_config()
            runtime_files = self._simulation_runtime_files(
                schema_path, tactile_path, config=config
            )
            schema_config_path = self._simulation_vla_path(schema_path, config=config)
            camera_config_path = self._simulation_vla_path(
                self._simulation_capture_camera_config(), config=config
            )
            tactile_config_path = (
                self._simulation_vla_path(tactile_path, config=config)
                if tactile_path else ''
            )
            environment_reset_assets = (
                self._active_scene_task['environment_reset_assets']
                if self._active_scene_task else None
            )
            command = SimulationTaskCommandBuilder.build_record(
                config,
                schema_path=schema_config_path,
                camera_path=camera_config_path,
                dataset_repo_id=collection_settings['dataset_repo_id'],
                dataset_path=collection_settings['dataset_path'],
                task=collection_settings['task'],
                episodes=collection_settings['episodes'],
                fps=collection_settings['fps'],
                episode_time_s=collection_settings['episode_time_s'],
                reset_time_s=collection_settings['reset_time_s'],
                tactile_config_path=tactile_config_path,
                runtime_files=runtime_files,
                environment_reset_assets=environment_reset_assets,
            )
        except (ValueError, OSError) as exc:
            self.data_collection_status.setText(f'仿真采集配置无效：{exc}')
            self._append_data_collection_log(f'[仿真采集] {exc}')
            self._clear_simulation_record_collection_route()
            return
        self.data_collection_log.clear()
        self._set_data_collection_progress(
            saved=0, current=1, total=collection_settings['episodes'], phase='正在启动'
        )
        self._simulation_record_stop_requested = False
        self._append_data_collection_log(
            '[Isaac Sim LeRobot 采集] '
            f'目标：{self.simulation_target_combo.currentText()}；'
            f"数据集 ID：{collection_settings['dataset_repo_id']}；"
            f"数据目录：{collection_settings['dataset_path']}"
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
        capture_config = _build_capture_config(
            config,
            collection_settings,
            target_name=self.simulation_target_combo.currentText(),
            schema_path=schema_config_path,
            camera_path=camera_config_path,
            tactile_config_path=tactile_config_path,
            environment_reset_assets=environment_reset_assets,
            runtime_files=runtime_files,
            sensor_keys=self._selected_data_source_keys(),
            input_source=(
                'simulated_vr'
                if self._simulation_vr_input_mode == 'simulated'
                else 'external_vr'
            ),
            arena_rounds=self.collection_total_rounds_spin.value(),
        )
        runtime_dir = Path(__file__).parent / 'runtime'
        runtime_dir.mkdir(exist_ok=True)
        capture_config_path = runtime_dir / 'capture.yaml'
        with capture_config_path.open('w', encoding='utf-8') as stream:
            yaml.safe_dump(capture_config, stream, allow_unicode=True, sort_keys=False)
        repo_root = Path(__file__).parents[5]
        capture_script = repo_root / 'scripts' / 'start_capture.sh'
        capture_command = IsaacSimCommand(
            'bash',
            [str(capture_script), '--config', str(capture_config_path)],
        )
        try:
            self.simulation_record_runner.start(config, capture_command)
        except (RuntimeError, OSError) as exc:
            self._remove_simulation_episode_key_filter()
            self.data_collection_status.setText(f'仿真采集未启动：{exc}')
            self._append_data_collection_log(f'[仿真采集] 启动失败：{exc}')
            self._clear_simulation_record_collection_route()
            return
        self._install_simulation_episode_key_filter(config.simulation.target_id)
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
        output_buffer = getattr(self, '_simulation_record_pid_output_buffer', '') + text
        match = _SIMULATION_RECORDER_PID_RE.search(output_buffer)
        if match and self.simulation_record_runner.is_running:
            self._simulation_episode_recorder_pid = match.group(1)
        if (
            self.runtime_mode == SIM_MODE
            and self.simulation_record_runner.is_running
            and '[SIGNAL] SIGINT received' in output_buffer
        ):
            self._simulation_record_stop_requested = True
        self._simulation_record_pid_output_buffer = output_buffer[-128:]
        for line in text.splitlines():
            self._append_data_collection_log(line)
            self._append_log(line)
            self._update_data_collection_progress_from_output(line)


    def _install_simulation_episode_key_filter(self, target_id: str):
        if str(self.simulation_target_combo.currentData()) != target_id:
            raise ValueError('LeRobot 快捷键目标与当前仿真目标不匹配')
        self._simulation_episode_target_id = target_id
        self._simulation_episode_recorder_pid = None
        self._simulation_record_pid_output_buffer = ''
        self._simulation_episode_key_last_sent_at = {}
        app = QApplication.instance()
        if app is not None and not getattr(
            self, '_simulation_episode_key_filter_installed', False
        ):
            app.installEventFilter(self)
            self._simulation_episode_key_filter_installed = True


    def _remove_simulation_episode_key_filter(self):
        app = QApplication.instance()
        if app is not None and getattr(
            self, '_simulation_episode_key_filter_installed', False
        ):
            app.removeEventFilter(self)
        self._simulation_episode_key_filter_installed = False
        self._simulation_episode_target_id = None
        self._simulation_episode_recorder_pid = None
        self._simulation_record_pid_output_buffer = ''
        self._simulation_episode_key_last_sent_at = {}


    def _simulation_episode_keys_active(self) -> bool:
        target_id = getattr(self, '_simulation_episode_target_id', None)
        return bool(
            self.runtime_mode == SIM_MODE
            and self.page_stack.currentIndex() == PAGE_DATA_COLLECTION
            and self._simulation_record_preflight_passed
            and self.simulation_record_runner.is_running
            and getattr(self, '_simulation_episode_recorder_pid', None)
            and target_id == str(self.simulation_target_combo.currentData())
        )


    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.KeyPress or not isinstance(watched, QWidget):
            return False
        if watched.window() is not self:
            return False
        episode_signals = {
            Qt.Key.Key_Right: signal.SIGUSR1,
            Qt.Key.Key_Left: signal.SIGUSR2,
            Qt.Key.Key_Escape: signal.SIGINT,
        }
        episode_signal = episode_signals.get(event.key())
        if episode_signal is None or not self._simulation_episode_keys_active():
            return False
        if event.isAutoRepeat():
            return True
        now = time.monotonic()
        last_sent_at = self._simulation_episode_key_last_sent_at.get(event.key())
        if last_sent_at is not None and now - last_sent_at < 2.0:
            return True
        try:
            sent = self.simulation_record_runner.send_episode_signal(
                target_id=self._simulation_episode_target_id,
                recorder_pid=self._simulation_episode_recorder_pid,
                episode_signal=episode_signal,
            )
        except (OSError, ValueError) as exc:
            self._append_data_collection_log(f'[仿真 Episode 快捷键] 信号未发送：{exc}')
            return True
        if not sent:
            self._append_data_collection_log(
                '[仿真 Episode 快捷键] 录制任务已退出，忽略按键。'
            )
        else:
            self._simulation_episode_key_last_sent_at[event.key()] = now
        return True



    def _on_simulation_record_finished(self, code: int):
        self._remove_simulation_episode_key_filter()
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
        self._clear_simulation_record_collection_route()
        self._continue_simulation_shutdown()
        self._refresh_simulation_task_buttons()
        if self._shutdown_all_pending:
            QTimer.singleShot(0, self._continue_shutdown_all)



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
            except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired):
                self._inference_sensor_requirements = None
                if hasattr(self, 'inference_detected_model'):
                    self.inference_detected_model.setText(
                        '请选择有效的模型和 checkpoint。'
                    )
        self._inference_sensor_ready = False
        self._simulation_inference_preflight_passed = False
        self._refresh_simulation_task_buttons()



    def _set_simulation_inference_config_enabled(self, enabled: bool):
        for card_name in (
            'inference_model_card', 'inference_inputs_card', 'inference_task_card',
            'inference_sensors_card', 'arena_inference_card',
            'arena_batch_evaluation_card',
        ):
            card = getattr(self, card_name, None)
            if card is not None:
                card.setEnabled(enabled)


    def _inference_script_command(self, config: dict, legacy_command_factory):
        if os.environ.get('MRS_INFERENCE_LEGACY_COMMANDS') == '1':
            return legacy_command_factory()
        INFERENCE_CONFIG_PATH.parent.mkdir(exist_ok=True)
        with INFERENCE_CONFIG_PATH.open('w', encoding='utf-8') as stream:
            yaml.safe_dump(config, stream, allow_unicode=True, sort_keys=False)
        return IsaacSimCommand(
            '/usr/bin/setsid',
            ['--wait', '/bin/bash', str(INFERENCE_START_SCRIPT), '--config', str(INFERENCE_CONFIG_PATH)],
        )



    def _on_arena_batch_add_selected_checkpoint(self):
        checkpoint = self.inference_checkpoint_combo.currentData()
        if not checkpoint:
            return
        existing = {
            self.arena_batch_checkpoint_list.item(index).text()
            for index in range(self.arena_batch_checkpoint_list.count())
        }
        if checkpoint not in existing:
            self.arena_batch_checkpoint_list.addItem(str(checkpoint))
            self._refresh_simulation_task_buttons()


    def _on_arena_batch_add_checkpoint_path(self):
        checkpoint = self.arena_batch_checkpoint_path_edit.text().strip()
        if not checkpoint:
            return
        existing = {
            self.arena_batch_checkpoint_list.item(index).text()
            for index in range(self.arena_batch_checkpoint_list.count())
        }
        if checkpoint not in existing:
            self.arena_batch_checkpoint_list.addItem(checkpoint)
        self.arena_batch_checkpoint_path_edit.clear()
        self._refresh_simulation_task_buttons()


    def _on_arena_batch_add_experiment_checkpoints(self):
        experiment = getattr(self, '_inference_selected_experiment', None)
        if experiment is None:
            return
        existing = {
            self.arena_batch_checkpoint_list.item(index).text()
            for index in range(self.arena_batch_checkpoint_list.count())
        }
        for checkpoint in experiment['checkpoints']:
            checkpoint_path = str(checkpoint)
            if checkpoint_path not in existing:
                self.arena_batch_checkpoint_list.addItem(checkpoint_path)
                existing.add(checkpoint_path)
        self._refresh_simulation_task_buttons()


    def _on_arena_batch_remove_checkpoints(self):
        for item in self.arena_batch_checkpoint_list.selectedItems():
            self.arena_batch_checkpoint_list.takeItem(
                self.arena_batch_checkpoint_list.row(item)
            )
        self._refresh_simulation_task_buttons()


    def _on_arena_batch_machine_changed(self, *_args):
        if not hasattr(self, 'arena_batch_result_dir_edit'):
            return
        target = self._selected_inference_machine_profile()
        self.arena_batch_gpu_spin.setValue(int(target.get('gpu_id', 0)))
        arena_root = str(
            target.get('arena_repo_root')
            or getattr(getattr(self, 'arena_control_panel', None), 'repo_root', '')
        ).strip()
        default_result_dir = str(
            PurePosixPath(arena_root) / 'outputs' / 'evaluations' / 'batches'
        ) if arena_root else ''
        current = self.arena_batch_result_dir_edit.text().strip()
        previous_default = getattr(self, '_arena_batch_default_result_dir', '')
        if not current or current == previous_default:
            self.arena_batch_result_dir_edit.setText(default_result_dir)
        self._arena_batch_default_result_dir = default_result_dir


    def _arena_evaluation_conflicts_with_collection(self, profile: dict) -> bool:
        collecting = (
            self.simulation_record_runner.is_running
            or self._process_running(self._proc_data_collection)
        )
        if not collecting:
            return False
        config = getattr(self, '_simulation_record_task_config_snapshot', None)
        capture_id = (
            config.simulation.target_id if config is not None
            else getattr(self, '_active_simulation_target_id', None)
        )
        capture_id = capture_id or self.simulation_target_combo.currentData()
        evaluation_id = self.inference_machine_combo.currentData()
        capture_profile = self.simulation_targets.get(capture_id, {})
        return (
            capture_id == evaluation_id
            or (
                bool(capture_profile.get('host'))
                and capture_profile.get('host') == profile.get('host')
            )
        )


    def _load_arena_batch_evaluation_summary(self):
        result_path = Path(self._arena_batch_result_path).expanduser()
        result = json.loads(result_path.read_text(encoding='utf-8'))
        rows = ['task_id | checkpoint | success_count / episodes | success_rate']
        for job in result['jobs']:
            checkpoint_path = Path(job['checkpoint'])
            checkpoint = checkpoint_path.parent.parent.name
            rows.append(
                f"{job['task_id']} | {checkpoint} | "
                f"{job['success_count']} / {job['num_episodes']} | "
                f"{job['success_rate']:.1%}"
            )
        self.arena_batch_result_summary.setText('\n'.join(rows))
        self.arena_batch_open_result_button.setEnabled(result_path.is_file())


    def _on_start_arena_batch_evaluation(self):
        if self.simulation_inference_runner.is_running:
            return
        profile = self._selected_inference_machine_profile()
        if self._arena_evaluation_conflicts_with_collection(profile):
            message = '同机正在采集，不能启动评测。'
            self.inference_runtime_status.setText(message)
            self.inference_log.append(f'[Arena 批量评测] {message}')
            return
        checkpoints = [
            self.arena_batch_checkpoint_list.item(index).text()
            for index in range(self.arena_batch_checkpoint_list.count())
        ]
        tasks = [
            task_id for task_id, checkbox in self.arena_batch_task_checks.items()
            if checkbox.isChecked()
        ]
        if not checkpoints or not tasks:
            self.inference_runtime_status.setText('请至少选择一个 checkpoint 和一个 task。')
            return
        try:
            machine_id = self.inference_machine_combo.currentData()
            remote = not bool(profile.get('local', True))
            arena_root = str(
                profile.get('arena_repo_root') or self.arena_control_panel.repo_root
            ).strip()
            python_path = str(
                profile.get('arena_python_path') or self.arena_control_panel.python_path
            ).strip()
            result_dir = self.arena_batch_result_dir_edit.text().strip()
            if not arena_root or not python_path or not result_dir:
                raise ValueError('请配置 Arena 项目目录、Python 环境和结果目录。')
            if remote and not PurePosixPath(arena_root).is_absolute():
                raise ValueError('远端 Arena 项目目录必须是绝对路径。')
            if remote and not PurePosixPath(result_dir).is_absolute():
                raise ValueError('远端结果目录必须是绝对路径。')
            if not remote:
                result_dir = str(Path(result_dir).expanduser().resolve())
                self.arena_batch_result_dir_edit.setText(result_dir)
            result_path_text = self.arena_batch_result_path_edit.text().strip()
            if not result_path_text:
                raise ValueError('请配置本机汇总 JSON 路径。')
            result_path = str(
                Path(result_path_text).expanduser().resolve()
            )
            self.arena_batch_result_path_edit.setText(result_path)
            gpu_id = self.arena_batch_gpu_spin.value()
            run_id = time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
            profile_for_config = {'id': machine_id, **profile}
            batch_config = {
                'tasks': tasks,
                'checkpoints': checkpoints,
                'episodes_per_job': self.arena_batch_episodes_spin.value(),
                'seed_start': self.arena_batch_seed_start_spin.value(),
                'device': 'cuda:0',
                'workers': [{
                    'machine_profile': profile_for_config,
                    'gpu_id': gpu_id,
                }],
                'result_dir': result_dir,
                'gpu_id': gpu_id,
                'arena_root': arena_root,
                'python_path': python_path,
                'run_id': run_id,
            }
            eval_config_path = INFERENCE_CONFIG_PATH.parent / 'eval.yaml'
            eval_config_path.parent.mkdir(exist_ok=True)
            with eval_config_path.open('w', encoding='utf-8') as stream:
                yaml.safe_dump(batch_config, stream, allow_unicode=True, sort_keys=False)
            batch_script_path = Path(__file__).resolve().parents[5] / 'scripts' / 'batch_eval.sh'
            launcher_config = {
                'action': 'arena_batch_evaluation',
                'batch_script_path': str(batch_script_path),
                'eval_config_path': str(eval_config_path),
                'result_dir': result_dir,
                'run_id': run_id,
                'result_path': result_path,
                'python_path': python_path,
                'remote_profile': profile if remote else None,
            }
            command = self._inference_script_command(
                launcher_config,
                lambda: BatchEvaluationCommandBuilder.build(
                    script_path=str(batch_script_path),
                    config_path=str(eval_config_path),
                    result_dir=result_dir,
                    run_id=run_id,
                    result_path=result_path,
                    python_path=python_path,
                    remote_profile=profile if remote else None,
                ),
            )
            config = self._simulation_task_config()
            self._arena_batch_result_path = result_path
            self._arena_batch_eval_active = True
            self.arena_batch_open_result_button.setEnabled(False)
            self.arena_batch_result_summary.setText(f'批次 {run_id} 运行中…')
            self.arena_batch_status.setText('批量评测运行中。')
            self._set_simulation_inference_config_enabled(False)
            self.simulation_inference_runner.start(config, command)
        except (ValueError, RuntimeError, OSError) as exc:
            self._arena_batch_eval_active = False
            self._set_simulation_inference_config_enabled(True)
            message = f'Arena 批量评测未启动：{exc}'
            self.inference_runtime_status.setText(message)
            self.inference_log.append(message)
            return
        self.inference_runtime_status.setText('Arena 批量评测运行中；所有 job 将串行执行。')
        self.inference_log.append(
            f'[Arena 批量评测] machine={machine_id} gpu={gpu_id} '
            f'jobs={len(checkpoints) * len(tasks)} episodes_per_job='
            f'{self.arena_batch_episodes_spin.value()} seed_start='
            f'{self.arena_batch_seed_start_spin.value()}'
        )


    def _on_start_simulation_inference(self):
        simulation_mode = self.runtime_mode == 'sim'
        arena_mode = simulation_mode and self.simulation_backend == ARENA_BACKEND
        if arena_mode:
            if not self._inference_selected_model_path:
                self.inference_runtime_status.setText('请先选择模型和 checkpoint。')
                return
            if self.simulation_inference_runner.is_running:
                return
            try:
                target = self._selected_inference_machine_profile()
                if self._arena_evaluation_conflicts_with_collection(target):
                    message = '同机正在采集，不能启动评测。'
                    self.inference_runtime_status.setText(message)
                    self.inference_log.append(f'[Arena 评测] {message}')
                    return
                config = self._inference_task_config()
                task_id = self.arena_inference_task_id_edit.text().strip()
                remote = not bool(target.get('local', True))
                checkpoint = self._inference_selected_model_path
                result_path = self.arena_inference_result_edit.text().strip()
                arena_root = target.get('arena_repo_root') or self.arena_control_panel.repo_root
                arena_python = target.get('arena_python_path') or self.arena_control_panel.python_path
                arena_config = {
                    'action': 'arena_evaluation',
                    'arena_root': arena_root,
                    'python_path': arena_python,
                    'task_id': task_id,
                    'checkpoint': checkpoint,
                    'episodes': self.inference_episodes_spin.value(),
                    'seed_start': self.arena_inference_seed_start_spin.value(),
                    'result_path': result_path,
                    'device': self.sim_gpu_combo.currentText().split('·', 1)[0].strip()
                    if self.sim_gpu_combo.currentData() is not None else 'cuda:0',
                    'machine_profile': target,
                    'remote_profile': target if remote else None,
                }
                command = self._inference_script_command(
                    arena_config,
                    lambda: ArenaEvaluationCommandBuilder.build(
                        arena_root=arena_config['arena_root'],
                        python_path=arena_config['python_path'],
                        task_id=task_id,
                        checkpoint=checkpoint,
                        episodes=arena_config['episodes'],
                        seed_start=arena_config['seed_start'],
                        result_path=result_path,
                        device=arena_config['device'],
                        remote_profile=arena_config['remote_profile'],
                    ),
                )
                self._reset_inference_progress()
                self._inference_paused = False
                self._set_simulation_inference_config_enabled(False)
                self.simulation_inference_runner.start(config, command)
            except (ValueError, RuntimeError, OSError) as exc:
                self._set_simulation_inference_config_enabled(True)
                self.inference_runtime_status.setText(f'Arena 评测未启动：{exc}')
                self.inference_log.append(f'[Arena 评测] 启动失败：{exc}')
                return
            self.inference_runtime_status.setText('Arena 评测运行中；结果将写入 JSON。')
            self.inference_log.append(
                f'[Arena 评测] task={task_id} episodes={self.inference_episodes_spin.value()} '
                f'seed_start={self.arena_inference_seed_start_spin.value()}'
            )
            self._refresh_simulation_task_buttons()
            return
        if simulation_mode and not self._isaacsim_launch_is_active():
            self.inference_runtime_status.setText('请先在仿真控制页启动 Isaac Sim。')
            return
        if self._inference_sensor_requirements and not self._inference_sensor_ready:
            page_name = '传感启动'
            action = '启用' if simulation_mode else '开启'
            self.inference_runtime_status.setText(
                f'请在“{page_name}”页面{action} checkpoint 所需传感器，并确认消息稳定。'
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
        if not simulation_mode:
            if not requirements.get('plan_path'):
                self.inference_runtime_status.setText('请先选择并核对真机 checkpoint 与 schema。')
                return
            if requirements.get('fps') != self.inference_fps_spin.value():
                self.inference_runtime_status.setText('推理帧率已改变，请重新准备传感器。')
                return
            control_issue = self._real_control_process_issue(require_existing=True)
            if control_issue:
                self.inference_runtime_status.setText(control_issue)
                self.inference_log.append(control_issue)
                return
            action_issue = self._real_action_source_issue()
            if action_issue:
                self.inference_runtime_status.setText(action_issue)
                self.inference_log.append(action_issue)
                return
            publisher_issue = self._real_inference_publishers_issue(requirements)
            if publisher_issue:
                self.inference_runtime_status.setText(publisher_issue)
                self.inference_log.append(publisher_issue)
                return
        model_path = requirements.get('model_path', self.inference_model_path_edit.text())
        try:
            device = {0: 'auto', 1: 'cpu', 2: 'cuda'}.get(
                self.inference_device_combo.currentIndex(), 'auto'
            )
            config = self._inference_task_config()
            inference_args = {
                'model_path': model_path,
                'schema_path': (
                    self._simulation_vla_path(self.inference_schema_edit.text())
                    if simulation_mode else requirements['schema_path']
                ),
                'camera_path': (
                    self._simulation_vla_path(self.inference_camera_edit.text())
                    if simulation_mode else requirements['camera_path']
                ),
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
            builder_config = (
                config if simulation_mode else replace(
                    config,
                    simulation=replace(config.simulation, repo_root=_WORKSPACE_DIR),
                )
            )
            inference_config = {
                'action': 'simulation_inference' if simulation_mode else 'real_inference',
                'machine_profile': self._selected_inference_machine_profile(),
                'task_config': asdict(builder_config),
                'inference': {
                    **inference_args,
                    **({} if simulation_mode else {
                        'prepared_config_path': requirements['plan_path'],
                    }),
                },
            }
            command = self._inference_script_command(
                inference_config,
                lambda: SimulationTaskCommandBuilder.build_inference(
                    builder_config, **inference_args
                ) if simulation_mode else SimulationTaskCommandBuilder.build_real_inference(
                    builder_config,
                    **inference_args,
                    prepared_config_path=requirements['plan_path'],
                ),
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
        self._stop_hil_vr_source()
        batch_eval_active = getattr(self, '_arena_batch_eval_active', False)
        self._inference_paused = False
        if code == 0:
            self._set_inference_progress('已完成')
        elif code in (130, -2):
            self._set_inference_progress('已停止')
        self._set_simulation_inference_config_enabled(True)
        if batch_eval_active:
            self._arena_batch_eval_active = False
            if code == 0:
                try:
                    self._load_arena_batch_evaluation_summary()
                    status = 'Arena 批量评测完成。'
                except (OSError, ValueError, KeyError) as exc:
                    status = f'Arena 批量评测结束，但汇总 JSON 读取失败：{exc}'
            elif code in (130, -2):
                status = 'Arena 批量评测已停止。'
            else:
                status = f'Arena 批量评测失败或退出（退出码 {code}）；请检查日志。'
            self.arena_batch_status.setText(status)
        else:
            status = (
                ('仿真' if self.runtime_mode == 'sim' else '真机') + '推理已停止。'
                if code in (0, 130, -2)
                else f"{'仿真' if self.runtime_mode == 'sim' else '真机'}推理失败或退出（退出码 {code}）；请检查日志。"
            )
        self.inference_runtime_status.setText(status)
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
        self._stop_hil_vr_source()
        self._refresh_simulation_task_buttons()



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



    def _build_simulation_configuration_page(self) -> QWidget:
        from .pages.simulation_config_page import build
        return build(self)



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
        if (
            self.runtime_mode == SIM_MODE
            and self.simulation_backend == ARENA_BACKEND
        ):
            names = {
                'camera_head': '头部相机', 'camera_left': '左手相机',
                'camera_right': '右手相机', 'camera_base': '底盘相机',
            }
            self._set_simulation_camera_preview_placeholder(
                sensor_id, '等待 Arena 画面…' if enabled else '未选择预览'
            )
            self._append_simulation_sensor_log(
                f"{'开始' if enabled else '停止'}接收 Arena 画面：{names.get(sensor_id, sensor_id)}。"
            )
            self._sync_preview_bridge()
            return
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



    def _on_start_simulation_localization(self):
        if hasattr(self, 'sim_localization_enabled') and not self.sim_localization_enabled.isChecked():
            self._append_simulation_sensor_log('定位未启用；请先勾选“启用”。')
            self._refresh_simulation_sensor_controls()
            return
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
