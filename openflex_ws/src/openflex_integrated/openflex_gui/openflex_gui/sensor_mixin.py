#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Sensor management methods extracted from MainWindow.
This mixin contains all sensor, camera, lidar, and tactile related functionality.
"""

import os
import shlex
import signal
import subprocess
import tempfile
import yaml
import time
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QCheckBox, QComboBox, QPushButton, QFrame, QScrollArea, QStackedWidget,
    QMessageBox, QFileDialog,
)
from PySide6.QtCore import QProcess, QTimer, Signal, Qt, QSignalBlocker
from PySide6.QtGui import QPixmap, QImage, QFont, QTextCursor, QPainter

from .helpers import (
    process_running, camera_topics_ready, tactile_serial_blocker,
    bounded_int, terminate_camera_process, force_stop_camera_process,
    available_cuda_devices, sensor_camera_profile_by_id, gpu_query_command
)
from .constants import (
    WORKSPACE_DIR, CAMERA_CONFIG, TACTILE_CONFIG, TACTILE_DRIVER_CONFIG,
    PAGE_DATA_COLLECTION, PAGE_SENSORS, PAGE_INFERENCE, SRC_DIR,
    ARENA_BACKEND,
)
from .runtime_modes import SIM_MODE
from .camera_selection import select_head_camera

# Module-level constants for backward compatibility
_TACTILE_CONFIG = TACTILE_CONFIG
_TACTILE_DRIVER_CONFIG = TACTILE_DRIVER_CONFIG
_WORKSPACE_DIR = WORKSPACE_DIR
_SRC_DIR = SRC_DIR
_REALSENSE_VIEWER = '/usr/bin/realsense-viewer'
FORCE_STOP_TIMEOUT_MS = 8000


class SensorMixin:
    """Mixin providing sensor management functionality for MainWindow."""

    def _apply_sensor_runtime_mode(self, is_simulation: bool, hardware_visible: bool):
        self._set_sensor_page_aliases(is_simulation)
        if is_simulation:
            self.btn_simulation_sensor_refresh.setVisible(True)
            self.sim_sensor_core_status.setVisible(False)
            self._refresh_simulation_sensor_controls()
            return

        # The real page is restored as a complete widget tree.  No simulation
        # rows are hidden or inserted into it when the user switches modes.
        camera_running = self._camera_process_running()
        self.btn_camera_ros.setEnabled(not camera_running)
        self.btn_camera_stop.setEnabled(camera_running)
        lidar_running = self._process_running(self._proc_lidar)
        self.btn_lidar.setEnabled(not lidar_running)
        self.btn_lidar_stop.setEnabled(lidar_running)
        localization_running = self._process_running(self._proc_fast_lio)
        self.btn_fast_lio_start.setEnabled(not localization_running)
        self.btn_fast_lio_stop.setEnabled(localization_running)
        self._refresh_sensor_runtime_statuses(write_log=False)

    # Backward compatibility: delegate to helpers module
    _bounded_int = staticmethod(bounded_int)

    _available_cuda_devices = staticmethod(available_cuda_devices)

    _gpu_query_command = staticmethod(gpu_query_command)


    def _on_camera_preview_error(self, message: str):
        if self.runtime_mode == SIM_MODE:
            self._append_simulation_sensor_log(f'[ERR] {message}')
            return
        self._sensor_log_err(message)

    def _topic_snapshot_command(self) -> list[str]:
        command = (
            f'{self._local_ros_environment_source()} && '
            'ros2 topic list'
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
        # The 1 Hz page timers consume this cache; avoid duplicate checks.
        if current_page == PAGE_INFERENCE:
            if self.runtime_mode == 'real':
                self._queue_inference_publisher_probe()
            self._refresh_simulation_task_buttons()


    def _ros_topics(self):
        command = (
            f'{self._local_ros_environment_source()} && '
            'ros2 topic list'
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
        self._data_source_rates = {}
        sources = {}
        for key, control in self.camera_controls.items():
            topic = self._sensor_camera_topic(key)
            sources[f'camera_{key}'] = (topic, 'compressed_image' if topic.endswith('/compressed') else 'image')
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
        self._data_source_rates = {}
        self._data_rate_monitor_started_at = time.monotonic()
        sources = {}
        for key, control in self.data_source_controls.items():
            if key == 'vr':
                continue
            topic = control['topic']
            compressed = key.startswith('camera_') and self._camera_config_uses_compressed(
                key.removeprefix('camera_')
            )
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
        if key.startswith('camera_') and self._camera_config_uses_compressed(key.removeprefix('camera_')):
            topic = f'{topic}/compressed'
        return topic in topics


    def _camera_config_uses_compressed(self, camera_key: str | None = None) -> bool:
        if self.runtime_mode == SIM_MODE and self.simulation_backend == ARENA_BACKEND:
            return True
        try:
            with open(self.edit_data_camera.text().strip(), encoding='utf-8') as stream:
                config = yaml.safe_load(stream) or {}
            default = bool((config.get('defaults') or {}).get('use_compressed', False))
            key = {'left': 'left_wrist', 'right': 'right_wrist'}.get(camera_key, camera_key)
            return bool((config.get('cameras', {}).get(key) or {}).get('use_compressed', default))
        except (OSError, yaml.YAMLError, AttributeError):
            return False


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


    def _on_choose_data_camera(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            '选择相机配置',
            self.edit_data_camera.text() or _WORKSPACE_DIR,
            'YAML 文件 (*.yaml *.yml);;所有文件 (*)',
        )
        if path:
            self.edit_data_camera.setText(path)


    def _update_data_output_preview(self, *_args):
        if not hasattr(self, 'data_output_preview'):
            return
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        if dataset_name:
            prefix = '仿真主机保存目录：' if self.runtime_mode == 'sim' else '最终保存目录：'
            self.data_output_preview.setText(f'{prefix}{self._data_collection_dataset_root()}')
        else:
            self.data_output_preview.setText('请输入数据集名称以确定最终保存目录。')


    def _build_sensors_page(self) -> QWidget:
        from .pages.sensors_page import build as build_real
        from .pages.simulation_sensors_page import build as build_simulation

        # Keep both pages alive, but never mix their widget trees.  The
        # runtime-mode switch only changes this stack's current widget.
        real_page = build_real(self)
        self.real_sensor_page = real_page
        self.real_sensor_content_container = self.sensor_content_container
        self.real_sensor_log_view = self.sensor_log_view
        self.real_sensor_runtime_labels = self.sensor_runtime_labels
        self.real_camera_controls = self.camera_controls
        self.real_camera_preview_labels = self.camera_preview_labels
        self.real_tactile_controls = self.tactile_controls
        self.real_tactile_preview_labels = self.tactile_preview_labels
        self.real_sensor_tactile_profile = self.sensor_tactile_profile
        self.real_dot_tactile = self.dot_tactile
        self.real_btn_tactile_start = self.btn_tactile_start
        self.real_btn_tactile_stop = self.btn_tactile_stop
        self.real_btn_tactile_confirm = self.btn_tactile_confirm
        self.real_sim_sensor_controls = self.sim_sensor_controls
        self.real_sim_sensor_rows = self.sim_sensor_rows
        self.real_sim_sensor_configuration_controls = self.sim_sensor_configuration_controls
        self.real_sim_sensor_frequency_controls = self.sim_sensor_frequency_controls
        self.real_sim_sensor_preview_checks = self.sim_sensor_preview_checks
        self.real_sim_sensor_preview_labels = self.sim_sensor_preview_labels
        self.real_sim_sensor_topics = self.sim_sensor_topics
        self.real_sim_sensor_status_labels = self.sim_sensor_status_labels
        self.real_sim_sensor_tactile_panel = self.sim_sensor_tactile_panel
        self.real_sensor_tactile_hardware_panel = self.sensor_tactile_hardware_panel
        for row in self.real_sim_sensor_rows.values():
            row.setVisible(False)
        self.real_sim_sensor_tactile_panel.setVisible(False)
        for sensor_id, controls in self.real_sim_sensor_configuration_controls.items():
            # The legacy real-page camera enable checkbox is also the real
            # camera's visible control.  Keep that control intact; only hide
            # the simulation-only frequency column.  Radar/IMU rows are fully
            # simulation-only and can be hidden from the real page.
            if not sensor_id.startswith('camera_'):
                controls['enabled'].setVisible(False)
            controls['frequency'].setVisible(False)
        self.real_sensor_camera_header_labels = self.sensor_camera_header_labels
        self.real_sensor_camera_grid = self.sensor_camera_grid
        self.real_sensor_camera_frequency_header = self.sensor_camera_frequency_header
        self.real_sensor_camera_copy = self.sensor_camera_copy
        self.real_sensor_lidar_title = self.sensor_lidar_title
        self.real_sensor_radar_copy = self.sensor_radar_copy
        self.real_sensor_localization_card = self.sensor_localization_card
        self.real_sensor_localization_copy = self.sensor_localization_copy
        self.real_sensor_localization_mode = self.sensor_localization_mode
        self.real_btn_camera_ros = self.btn_camera_ros
        self.real_btn_camera_stop = self.btn_camera_stop
        self.real_btn_lidar = self.btn_lidar
        self.real_btn_lidar_stop = self.btn_lidar_stop
        self.real_btn_fast_lio_start = self.btn_fast_lio_start
        self.real_btn_fast_lio_stop = self.btn_fast_lio_stop
        self.real_btn_video_head = self.btn_video_head
        self.real_btn_video_left = self.btn_video_left
        self.real_btn_video_right = self.btn_video_right
        self.real_btn_video_base = self.btn_video_base
        self.real_btn_video_start = self.btn_video_start
        self.real_btn_video_stop = self.btn_video_stop
        self.real_dot_video = self.dot_video

        simulation_page = build_simulation(self)
        self.simulation_sensor_page = simulation_page
        self.simulation_tactile_controls = self.tactile_controls
        self.simulation_tactile_preview_labels = self.tactile_preview_labels
        self.simulation_sensor_tactile_profile = self.sensor_tactile_profile
        self.simulation_dot_tactile = self.dot_tactile
        self.simulation_btn_tactile_start = self.btn_tactile_start
        self.simulation_btn_tactile_stop = self.btn_tactile_stop
        self.simulation_btn_tactile_confirm = self.btn_tactile_confirm
        # Preserve the simulation-only maps before the compatibility aliases
        # are restored to the real-machine page below.
        self.simulation_sim_sensor_controls = self.sim_sensor_controls
        self.simulation_sim_sensor_rows = self.sim_sensor_rows
        self.simulation_sim_sensor_configuration_controls = self.sim_sensor_configuration_controls
        self.simulation_sim_sensor_frequency_controls = self.sim_sensor_frequency_controls
        self.simulation_sim_sensor_preview_checks = self.sim_sensor_preview_checks
        self.simulation_sim_sensor_preview_labels = self.sim_sensor_preview_labels
        self.simulation_sim_sensor_topics = self.sim_sensor_topics
        self.simulation_sim_sensor_status_labels = self.sim_sensor_status_labels
        self.simulation_sim_sensor_tactile_panel = self.sim_sensor_tactile_panel
        self.simulation_sensor_tactile_hardware_panel = self.sensor_tactile_hardware_panel
        self.sensor_runtime_pages = QStackedWidget()
        self.sensor_runtime_pages.setObjectName('sensorRuntimePages')
        self.sensor_runtime_pages.addWidget(real_page)
        self.sensor_runtime_pages.addWidget(simulation_page)
        self._set_sensor_page_aliases(False)
        return self.sensor_runtime_pages


    def _set_sensor_page_aliases(self, simulation: bool):
        """Expose the active sensor page through legacy controller fields.

        The aliases keep the existing process/lifecycle code stable while the
        visible real and simulation pages remain separate widget trees.
        """
        if simulation:
            self.sensor_runtime_pages.setCurrentWidget(self.simulation_sensor_page)
            self.sensor_content_container = self.simulation_sensor_content_container
            self.sensor_log_view = self.simulation_sensor_log_view
            self.sensor_runtime_labels = self.simulation_sensor_runtime_labels
            self.camera_controls = self.sim_camera_controls
            self.camera_preview_labels = self.sim_camera_preview_labels
            self.tactile_controls = self.simulation_tactile_controls
            self.tactile_preview_labels = self.simulation_tactile_preview_labels
            self.sensor_tactile_profile = self.simulation_sensor_tactile_profile
            self.dot_tactile = self.simulation_dot_tactile
            self.btn_tactile_start = self.simulation_btn_tactile_start
            self.btn_tactile_stop = self.simulation_btn_tactile_stop
            self.btn_tactile_confirm = self.simulation_btn_tactile_confirm
            self.sim_sensor_controls = self.simulation_sim_sensor_controls
            self.sim_sensor_rows = self.simulation_sim_sensor_rows
            self.sim_sensor_configuration_controls = self.simulation_sim_sensor_configuration_controls
            self.sim_sensor_frequency_controls = self.simulation_sim_sensor_frequency_controls
            self.sim_sensor_preview_checks = self.simulation_sim_sensor_preview_checks
            self.sim_sensor_preview_labels = self.simulation_sim_sensor_preview_labels
            self.sim_sensor_topics = self.simulation_sim_sensor_topics
            self.sim_sensor_status_labels = self.simulation_sim_sensor_status_labels
            self.sim_sensor_tactile_panel = self.simulation_sim_sensor_tactile_panel
            self.sensor_tactile_hardware_panel = self.simulation_sensor_tactile_hardware_panel
            self.sensor_camera_header_labels = self.simulation_sensor_camera_header_labels
            self.sensor_camera_grid = self.simulation_sensor_camera_grid
            self.sensor_camera_frequency_header = self.simulation_sensor_camera_frequency_header
            self.sensor_camera_copy = self.simulation_sensor_camera_copy
            self.sensor_lidar_title = self.simulation_sensor_lidar_title
            self.sensor_radar_copy = self.simulation_sensor_radar_copy
            self.sensor_localization_card = self.sim_sensor_localization_card
            self.sensor_localization_copy = self.simulation_sensor_localization_copy
            self.sensor_localization_mode = self.sim_sensor_localization_mode
            self.btn_camera_ros = self.sim_camera_start_button
            self.btn_camera_stop = self.sim_camera_stop_button
            self.btn_lidar = self.sim_radar_start_button
            self.btn_lidar_stop = self.sim_radar_stop_button
            self.btn_fast_lio_start = self.sim_localization_start_button
            self.btn_fast_lio_stop = self.sim_localization_stop_button
            self.btn_video_head = self.sim_camera_controls['head']['video']
            self.btn_video_left = self.sim_camera_controls['left']['video']
            self.btn_video_right = self.sim_camera_controls['right']['video']
            self.btn_video_base = self.sim_camera_controls['base']['video']
            self.btn_video_start = self.sim_video_start_button
            self.btn_video_stop = self.sim_video_stop_button
            self.dot_video = self.sim_video_status_dot
            return

        self.sensor_runtime_pages.setCurrentWidget(self.real_sensor_page)
        self.sensor_content_container = self.real_sensor_content_container
        self.sensor_log_view = self.real_sensor_log_view
        self.sensor_runtime_labels = self.real_sensor_runtime_labels
        self.camera_controls = self.real_camera_controls
        self.camera_preview_labels = self.real_camera_preview_labels
        self.tactile_controls = self.real_tactile_controls
        self.tactile_preview_labels = self.real_tactile_preview_labels
        self.sensor_tactile_profile = self.real_sensor_tactile_profile
        self.dot_tactile = self.real_dot_tactile
        self.btn_tactile_start = self.real_btn_tactile_start
        self.btn_tactile_stop = self.real_btn_tactile_stop
        self.btn_tactile_confirm = self.real_btn_tactile_confirm
        self.sim_sensor_controls = self.real_sim_sensor_controls
        self.sim_sensor_rows = self.real_sim_sensor_rows
        self.sim_sensor_configuration_controls = self.real_sim_sensor_configuration_controls
        self.sim_sensor_frequency_controls = self.real_sim_sensor_frequency_controls
        self.sim_sensor_preview_checks = self.real_sim_sensor_preview_checks
        self.sim_sensor_preview_labels = self.real_sim_sensor_preview_labels
        self.sim_sensor_topics = self.real_sim_sensor_topics
        self.sim_sensor_status_labels = self.real_sim_sensor_status_labels
        self.sim_sensor_tactile_panel = self.real_sim_sensor_tactile_panel
        self.sensor_tactile_hardware_panel = self.real_sensor_tactile_hardware_panel
        self.sensor_camera_header_labels = self.real_sensor_camera_header_labels
        self.sensor_camera_grid = self.real_sensor_camera_grid
        self.sensor_camera_frequency_header = self.real_sensor_camera_frequency_header
        self.sensor_camera_copy = self.real_sensor_camera_copy
        self.sensor_lidar_title = self.real_sensor_lidar_title
        self.sensor_radar_copy = self.real_sensor_radar_copy
        self.sensor_localization_card = self.real_sensor_localization_card
        self.sensor_localization_copy = self.real_sensor_localization_copy
        self.sensor_localization_mode = self.real_sensor_localization_mode
        self.btn_camera_ros = self.real_btn_camera_ros
        self.btn_camera_stop = self.real_btn_camera_stop
        self.btn_lidar = self.real_btn_lidar
        self.btn_lidar_stop = self.real_btn_lidar_stop
        self.btn_fast_lio_start = self.real_btn_fast_lio_start
        self.btn_fast_lio_stop = self.real_btn_fast_lio_stop
        self.btn_video_head = self.real_btn_video_head
        self.btn_video_left = self.real_btn_video_left
        self.btn_video_right = self.real_btn_video_right
        self.btn_video_base = self.real_btn_video_base
        self.btn_video_start = self.real_btn_video_start
        self.btn_video_stop = self.real_btn_video_stop
        self.dot_video = self.real_dot_video


    def _set_sensor_runtime_state(self, key: str, ready: bool):
        label = self.sensor_runtime_labels[key]
        label.setText(f"● {'已就绪' if ready else '未检测'}")
        label.setProperty('state', 'ready' if ready else 'missing')
        label.setStyleSheet('color: #2f80ed;' if ready else 'color: #9aa4b2;')


    def _refresh_sensor_runtime_statuses(self, write_log: bool = True, topics: set[str] | None = None):
        if self.runtime_mode == 'sim':
            if self.simulation_backend == ARENA_BACKEND:
                # NOTE(2026-10 收尾): 真机页先于仿真页构建，构建期的刷新调用
                # 不能触碰尚未创建的仿真控件（否则构造 AttributeError）。
                if not (
                    hasattr(self, 'sim_camera_controls')
                    and hasattr(self, 'sim_radar_status')
                    and hasattr(self, 'sim_tactile_enabled')
                ):
                    return
                active = self._arena_runtime_visible()
                enabled_cameras = sum(
                    controls['enabled'].isChecked()
                    for controls in self.sim_camera_controls.values()
                )
                camera_status = (
                    f'● {enabled_cameras}/4 已启动' if active else '● 环境未启动'
                )
                summary = {
                    'camera': camera_status,
                    'video': (
                        '● 图传运行中' if self.simulation_video_runner.is_running else
                        '● 可选图传' if active and enabled_cameras else '● 未启动'
                    ),
                    'lidar': '● 本次仿真未提供',
                    'fast_lio': (
                        '● FAST-LIO 运行中'
                        if self.simulation_localization_runner.is_running else
                        '● 未启动' if active else '● 环境未启动'
                    ),
                    'tactile': (
                        '● 未启用' if not self.sim_tactile_enabled.isChecked()
                        else '● 本次仿真未提供'
                    ),
                }
                for key, text in summary.items():
                    label = self.sensor_runtime_labels[key]
                    label.setText(text)
                    ready = text in {'● 图传运行中', '● 可选图传', '● FAST-LIO 运行中'}
                    label.setProperty('state', 'ready' if ready else 'missing')
                    label.setStyleSheet(
                        'color: #2f80ed;' if ready else 'color: #9aa4b2;'
                    )

                for key, controls in self.sim_camera_controls.items():
                    enabled = controls['enabled'].isChecked()
                    text = (
                        '● 已启动' if active and enabled else
                        '● 未启用' if not enabled else '● 未启动'
                    )
                    status = controls['status']
                    status.setText(text)
                    ready = text == '● 已启动'
                    status.setProperty('state', 'ready' if ready else 'missing')
                    status.setStyleSheet(
                        'color: #2f80ed;' if ready else 'color: #9aa4b2;'
                    )
                self.sim_radar_status.setText('● 本次仿真未提供')
                self.sim_radar_status.setProperty('state', 'missing')
                self.sim_radar_status.setStyleSheet('color: #9aa4b2;')
                self.sim_tactile_status.setText(summary['tactile'])
                self.sim_tactile_status.setProperty(
                    'state', 'missing'
                )
                self.sim_tactile_status.setStyleSheet('color: #9aa4b2;')
                if write_log:
                    self._append_simulation_sensor_log(
                        f'仿真传感状态：相机 {summary["camera"][2:]}，'
                        f'{summary["lidar"][2:]}，定位 {summary["fast_lio"][2:]}'
                    )
                return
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
                'tactile': (
                    '● 等待仿真接口' if not self._simulation_sensor_ready
                    else '● 未启用'
                ),
            }
            for key, text in summary.items():
                label = self.sensor_runtime_labels[key]
                label.setText(text)
                label.setProperty('state', 'ready' if text not in {
                    '● 未启动', '● 未创建', '● 仿真未配置', '● 等待仿真接口',
                    '● 雷达/IMU 未就绪', '● 等待雷达与 IMU', '● FAST-LIO 异常',
                    '● 未启用',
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
            live_topic = self._sensor_camera_topic(key)
            ready = (raw_topic + '/compressed' in topics) if compressed else (live_topic in topics)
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
        tactile_ready = bool(enabled_tactile_topics) and enabled_tactile_topics.issubset(topics) and all(
            value.get('valid') and value.get('confirmed') and not value.get('confirming')
            and time.monotonic() - value.get('received', 0.0) < 1.0
            for key, control in self.tactile_controls.items() if control['enabled'].isChecked()
            for value in [self._tactile_orientation_states.get(key, {})]
        )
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
        self._update_tactile_orientation_controls()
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


    def _on_tactile_orientation_states(self, states):
        if self.runtime_mode == SIM_MODE or not self._process_running(self._proc_tactile):
            return
        for key, value in states.items():
            if value['received'] >= self._tactile_orientation_ack_at.get(key, 0.0):
                self._tactile_orientation_states[key] = value
        pending = self._pending_tactile_control
        if pending and pending.get('accepted'):
            if pending['operation'] == 'set':
                state = self._tactile_orientation_states.get(pending['key'], {})
                done = (state.get('received', 0) >= pending['ack_at']
                        and (state.get('flip_ud'), state.get('flip_lr')) == pending['flags'])
            else:
                values = list(self._tactile_orientation_states.values())
                done = bool(values) and any(
                    value.get('confirming') or value.get('message', '').startswith('方向确认失败')
                    for value in values
                )
                done = done or bool(values) and all(value.get('confirmed') and value.get('valid') for value in values)
            if done:
                self._pending_tactile_control = None
                self._tactile_orientation_busy = False
        if not self._tactile_orientation_busy:
            for key, value in self._tactile_orientation_states.items():
                if key not in self.tactile_controls:
                    continue
                for field in ('flip_ud', 'flip_lr'):
                    switch = self.tactile_controls[key][field]
                    with QSignalBlocker(switch):
                        switch.setChecked(value[field])
        self._update_tactile_orientation_controls()

    def _update_tactile_orientation_controls(self):
        states = self._tactile_orientation_states
        running = self._process_running(self._proc_tactile) and self.runtime_mode != SIM_MODE
        locked = self._process_running(self._proc_data_collection) or any(v.get('locked') for v in states.values())
        calibrating = any(v.get('confirming') or v.get('status') == 2 for v in states.values())
        for key, control in self.tactile_controls.items():
            value = states.get(key, {})
            fresh = time.monotonic() - value.get('received', 0.0) < 1.0
            enabled = (running and control['enabled'].isChecked() and fresh and value.get('valid')
                       and not locked and not calibrating and not self._tactile_orientation_busy)
            for field in ('flip_ud', 'flip_lr'):
                control[field].setEnabled(bool(enabled))
                control[field].setToolTip('录制期间方向锁定' if locked else '实时预览；改变方向后请点击确认保存')
            if running and control['enabled'].isChecked():
                text = ('未检测' if not fresh else '标定中' if value.get('confirming') or value.get('status') == 2
                        else '数据无效' if not value.get('valid') else '录制锁定' if locked
                        else '待确认' if not value.get('confirmed') else '标定警告' if value.get('message') != 'ok' else '已就绪')
                control['status'].setText('● ' + text)
        enabled_states = [states.get(key, {}) for key, control in self.tactile_controls.items() if control['enabled'].isChecked()]
        needs_confirm = any(not v.get('confirmed') or not v.get('valid') or v.get('message') != 'ok' for v in enabled_states)
        all_fresh = bool(enabled_states) and all(time.monotonic()-v.get('received', 0.0)<1.0 for v in enabled_states)
        self.btn_tactile_confirm.setEnabled(bool(running and all_fresh and needs_confirm and not locked and not calibrating and not self._tactile_orientation_busy))
        if running:
            self.btn_tactile_stop.setEnabled(not locked)

    def _on_tactile_flip_changed(self, key):
        if self._tactile_orientation_busy:
            return
        control = self.tactile_controls[key]
        flags = (control['flip_ud'].isChecked(), control['flip_lr'].isChecked())
        self._tactile_orientation_busy = True
        self._pending_tactile_control = {'operation': 'set', 'key': key, 'flags': flags}
        self._update_tactile_orientation_controls()
        self._tactile_orientation_bridge.request('set', key, *flags)

    def _on_confirm_tactile_orientation(self):
        self._tactile_orientation_busy = True
        self._pending_tactile_control = {'operation': 'confirm', 'key': ''}
        self._sensor_log('方向确认：请保持所有已启用触觉面无接触，正在重新建立基线')
        self._update_tactile_orientation_controls()
        self._tactile_orientation_bridge.request('confirm')

    def _on_tactile_orientation_result(self, operation, key, accepted, message):
        if accepted:
            self._sensor_log(message)
            pending = self._pending_tactile_control
            if pending:
                pending['accepted'] = True
                pending['ack_at'] = time.monotonic()
                if operation == 'set':
                    self._tactile_orientation_ack_at[key] = pending['ack_at']
                    self._camera_preview_bridge.discard_tactile_frames(key)
                    self._tactile_display_logged.discard(key)
                    label = self.tactile_preview_labels.get(key)
                    if label is not None:
                        label.setPixmap(QPixmap())
                        if self.tactile_controls[key]['display'].isChecked():
                            label.setText('等待触觉画面')
                            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
                        else:
                            label.setText('未选择预览')
                            label.setStyleSheet('background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;')
        else:
            self._sensor_log_err(message)
            self._pending_tactile_control = None
            self._tactile_orientation_busy = False
            self._on_tactile_orientation_states(self._tactile_orientation_states)
        self._update_tactile_orientation_controls()

    def _reset_tactile_orientation_controls(self):
        from openflex_tactile_driver.orientation import load_orientations
        self._tactile_orientation_bridge.stop()
        self._tactile_orientation_states = {}
        self._pending_tactile_control = None
        self._tactile_orientation_busy = False
        self._tactile_orientation_ack_at = {}
        try:
            saved = load_orientations()
        except (OSError, ValueError, yaml.YAMLError) as exc:
            self._sensor_log_err(str(exc))
            saved = {}
        for key, control in self.tactile_controls.items():
            for field, checked in zip(('flip_ud', 'flip_lr'), saved.get(key, (False, False))):
                with QSignalBlocker(control[field]):
                    control[field].setChecked(checked)
                control[field].setEnabled(False)
        self.btn_tactile_confirm.setEnabled(False)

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
                port = control['port'].strip()
                if sensors[key].get('port', '') != port:
                    sensors[key]['port'] = port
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
            return True
        except (OSError, yaml.YAMLError) as exc:
            self._tactile_runtime_config = None
            self._tactile_dataset_runtime_config = None
            self._sensor_log_err(f'无法生成柔电触觉运行配置：{exc}')
            return False

    _tactile_serial_blocker = staticmethod(tactile_serial_blocker)


    def _on_start_tactile(self):
        self._tactile_stop_requested = False
        if self._deployment_blocks_action('启动柔电触觉'):
            return
        if self._process_running(self._proc_tactile):
            self._sensor_log('柔电触觉驱动已在运行中')
            return
        sensor_issue = self._external_real_sensor_issue('tactile')
        if sensor_issue:
            self._sensor_log_err(sensor_issue)
            return
        if not os.path.isfile(_TACTILE_DRIVER_CONFIG):
            message = f'柔电触觉驱动配置不存在：{_TACTILE_DRIVER_CONFIG}'
            self._log_err(message)
            self._sensor_log_err(message)
            self.dot_tactile.set_state('error')
            return
        required_tactile = {
            key: control['port'].strip()
            for key, control in self.tactile_controls.items()
            if control['enabled'].isChecked()
        }
        blocker = self._tactile_serial_blocker(required_tactile)
        if blocker:
            message = f'柔电触觉未启动：{blocker}'
            self._log_err(message)
            self._sensor_log_err(message)
            self.dot_tactile.set_state('error')
            return

        if not self._prepare_tactile_runtime_config():
            self.dot_tactile.set_state('error')
            return
        for key, control in self.tactile_controls.items():
            self.settings.setValue(f'tactile/{key}/enabled', control['enabled'].isChecked())
        for key, port in required_tactile.items():
            self._sensor_log(f'柔电触觉 {key} 串口：{port}')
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
            self._clear_tactile_previews(waiting=True)
            self._tactile_orientation_bridge.start(
                {key: control['topic'] for key, control in self.tactile_controls.items() if control['enabled'].isChecked()},
                self.ros_domain_id,
            )
            self._sync_tactile_preview()
            QTimer.singleShot(2000, self._refresh_sensor_runtime_statuses)
            for control in self.tactile_controls.values():
                control['enabled'].setEnabled(False)
                control['flip_ud'].setEnabled(False)
                control['flip_lr'].setEnabled(False)
                control['display'].setEnabled(control['enabled'].isChecked())


    def _on_stop_tactile(self):
        if self._process_running(self._proc_data_collection) or any(s.get('locked') for s in self._tactile_orientation_states.values()):
            self._sensor_log_err('录制期间不能停止触觉，请先停止录制')
            return
        self._reset_tactile_orientation_controls()
        self._clear_tactile_previews()
        self._camera_preview_bridge.stop()
        self._tactile_stop_requested = self._process_running(self._proc_tactile)
        self._stop_process(
            self._proc_tactile,
            self.dot_tactile,
            self.btn_tactile_start,
            self.btn_tactile_stop,
            '柔电触觉',
        )
        for control in self.tactile_controls.values():
            control['enabled'].setEnabled(True)
            control['flip_ud'].setEnabled(False)
            control['flip_lr'].setEnabled(False)
            control['display'].setEnabled(control['enabled'].isChecked())
        self._sync_preview_bridge()


    def _head_camera_is_stereo(self) -> bool:
        with open(self._sensor_camera_config_path(), encoding='utf-8') as stream:
            config = yaml.safe_load(stream)
        return config['cameras']['head'].get('camera_model') == 'USB_STEREO'

    def _sensor_camera_config_path(self) -> str:
        return getattr(self, '_sensor_runtime_camera_config', '') or self._sensor_camera_profile_by_id(
            self.sensor_camera_profile.currentData()
        )['camera_config']

    def _prepare_sensor_camera_config(self):
        profile = self._sensor_camera_profile_by_id(self.sensor_camera_profile.currentData())
        with open(profile['camera_config'], encoding='utf-8') as stream:
            config = yaml.safe_load(stream)
        if self.camera_controls['head']['enabled'].isChecked():
            if config['cameras']['head'].get('camera_model') == 'USB_STEREO':
                stereo = config['cameras']['head']
            else:
                template = Path(SRC_DIR) / 'openflex_vla/config/cameras/head_usb_stereo.example.yaml'
                with template.open(encoding='utf-8') as stream:
                    stereo = yaml.safe_load(stream)['cameras']['head']
            head, label = select_head_camera(
                config['cameras']['head'], stereo, self.sensor_head_camera.currentData()
            )
            config['cameras']['head'] = head
            self._sensor_log(f'头部相机选择：{label}')
        runtime_dir = Path(SRC_DIR) / 'openflex_vla/.cache/openflex_gui'
        runtime_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.yaml', prefix='camera_selection_',
            dir=runtime_dir, delete=False, encoding='utf-8',
        ) as stream:
            yaml.safe_dump(config, stream, allow_unicode=True, sort_keys=False)
        previous = getattr(self, '_sensor_runtime_camera_config', '')
        self._sensor_runtime_camera_config = stream.name
        if previous:
            Path(previous).unlink(missing_ok=True)

    def _on_apply_camera_and_video(self):
        if self.runtime_mode == SIM_MODE or getattr(self, '_camera_apply_stage', ''):
            return
        if self._shutdown_all_pending or self._deployment_blocks_action('切换相机和 VR 图传'):
            return
        if self._process_running(self._proc_data_collection):
            self._sensor_log_err('数据采集仍在运行，请先停止采集再切换相机。')
            return
        if not any(control['enabled'].isChecked() for control in self.camera_controls.values()):
            self._sensor_log_err('请至少启用一路相机。')
            return
        self._camera_apply_stage = 'stopping'
        self._camera_apply_deadline = time.monotonic() + 25.0
        self._camera_apply_controls = (
            self.btn_camera_apply, self.sensor_head_camera, self.sensor_camera_profile,
        )
        for control in self._camera_apply_controls:
            control.setEnabled(False)
        self._sensor_log('一键应用：停止旧相机与图传，随后识别并启动当前配置。')
        self._on_stop_camera_viewer()
        self._continue_camera_apply()

    def _finish_camera_apply(self, message: str):
        self._camera_apply_stage = ''
        for control in self._camera_apply_controls:
            control.setEnabled(True)
        self._sensor_log(message)

    def _continue_camera_apply(self):
        stage = getattr(self, '_camera_apply_stage', '')
        if not stage:
            return
        if self.runtime_mode == SIM_MODE or self._shutdown_all_pending:
            self._finish_camera_apply('相机切换已取消。')
            return
        if time.monotonic() >= self._camera_apply_deadline:
            self._finish_camera_apply('相机切换超时，请查看相机与图传日志；不会自动重复启动。')
            return
        if stage == 'stopping':
            if not self._camera_process_running() and not self._process_running(self._proc_video):
                self._on_start_camera_ros()
                if not self._camera_process_running():
                    self._finish_camera_apply('相机启动失败，一键应用已停止。')
                    return
                self._camera_apply_stage = 'waiting'
                self._camera_apply_deadline = time.monotonic() + 30.0
        else:
            if not self._camera_process_running():
                self._finish_camera_apply('相机进程已退出，一键应用已停止。')
                return
            required = {
                self._sensor_camera_topic(key) for key, control in self.camera_controls.items()
                if control['enabled'].isChecked()
            }
            if required.issubset(self._topic_snapshot):
                for control in self.camera_controls.values():
                    control['video'].setChecked(control['enabled'].isChecked())
                self._on_start_video()
                if not self._process_running(self._proc_video):
                    self._finish_camera_apply('图传启动失败，请查看图传日志。')
                    return
                if not self._vr_web_port_open():
                    self._on_start_vr_web()
                self._finish_camera_apply('相机与 VR 图传已启动，采集配置已同步；请在头显中确认画面。')
                return
        QTimer.singleShot(300, self._continue_camera_apply)

    def _sensor_camera_topic(self, key: str) -> str:
        topic = self.camera_controls[key]['topic']
        if self.runtime_mode != SIM_MODE and key == 'head' and self._head_camera_is_stereo():
            return topic + '/compressed'
        return topic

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
            f"camera_config:={shlex.quote(self._sensor_camera_config_path())} "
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
            self._sync_preview_bridge()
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
        if not controls['preview'].isChecked():
            label.clear()
            label.setText('未选择预览')
            label.setStyleSheet('background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;')
        elif not controls['enabled'].isChecked():
            label.clear()
            label.setText('相机未启用')
            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
        elif not self._camera_process_running():
            label.clear()
            label.setText('相机未启动')
            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
        elif label.pixmap().isNull():
            label.setText('等待相机画面')
            label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
        else:
            label.setStyleSheet('background: transparent; border: none;')


    def _clear_camera_previews(self, message: str = '相机未启动'):
        for key, label in self.camera_preview_labels.items():
            label.setPixmap(QPixmap())
            controls = self.camera_controls[key]
            if not controls['preview'].isChecked():
                label.setText('未选择预览')
                label.setStyleSheet('background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;')
            else:
                label.setText(message if controls['enabled'].isChecked() else '相机未启用')
                label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')


    def _clear_tactile_previews(self, waiting: bool = False):
        self._tactile_display_logged.clear()
        for key, label in self.tactile_preview_labels.items():
            label.setPixmap(QPixmap())
            control = self.tactile_controls[key]
            if not control['display'].isChecked():
                label.setText('未选择预览')
                label.setStyleSheet('background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;')
            else:
                if waiting:
                    label.setText('等待触觉画面' if control['enabled'].isChecked() else '触觉未启用')
                else:
                    label.setText('触觉未启动')
                label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')


    def _sync_camera_preview(self):
        topics = {
            key: self._sensor_camera_topic(key)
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


    def _on_tactile_display_mode_changed(self, key: str, dot_array: bool):
        self._camera_preview_bridge.set_tactile_display_mode(key, dot_array)
        self._tactile_display_logged.discard(key)
        label = self.real_tactile_preview_labels.get(key)
        if label is not None and self.real_tactile_controls[key]['display'].isChecked():
            label.setPixmap(QPixmap())
            label.setText('等待点阵图' if dot_array else '等待热力图')


    def _sync_preview_bridge(self, camera_topics: dict[str, str] | None = None):
        if self.page_stack.currentIndex() != PAGE_SENSORS:
            self._preview_display_timer.stop()
            self._camera_preview_bridge.stop()
            self._stop_arena_camera_preview()
            return
        if self.runtime_mode == 'sim':
            if self.simulation_backend == ARENA_BACKEND:
                self._preview_display_timer.stop()
                self._camera_preview_bridge.stop()
                self._sync_arena_camera_preview()
                return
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
            self._stop_arena_camera_preview()
            self._camera_preview_bridge.set_localhost_only(None)
            if camera_topics is None:
                camera_topics = {
                    key: self._sensor_camera_topic(key)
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
            if not control['display'].isChecked():
                label.setPixmap(QPixmap())
                label.setText('未选择预览')
                label.setStyleSheet('background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;')
            elif not self._process_running(self._proc_tactile):
                label.setPixmap(QPixmap())
                label.setText('触觉未启动')
                label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
            elif not control['enabled'].isChecked():
                label.setPixmap(QPixmap())
                label.setText('触觉未启用')
                label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
            elif label.pixmap().isNull():
                label.setText('等待触觉画面')
                label.setStyleSheet('background: #eef1f5; color: #9aa4b2; border: 1px solid #d7dee8;')
            else:
                label.setStyleSheet('background: transparent; border: none;')
        if camera_topics or tactile_topics:
            self._camera_preview_bridge.start(camera_topics, tactile_topics)
            self._preview_display_timer.start()
        else:
            self._preview_display_timer.stop()
            self._camera_preview_bridge.stop()


    def _on_camera_preview_frame(self, key: str, image: QImage):
        if self.page_stack.currentIndex() != PAGE_SENSORS:
            return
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
                if self.simulation_backend == ARENA_BACKEND:
                    camera_names = {
                        'camera_head': '头部相机', 'camera_left': '左手相机',
                        'camera_right': '右手相机', 'camera_base': '底盘相机',
                    }
                    self._append_simulation_sensor_log(
                        f'已收到画面：{camera_names.get(key, key)} '
                        f'({image.width()}x{image.height()})'
                    )
                else:
                    self._append_simulation_sensor_log(
                        f'已收到图像：{self.sim_sensor_topics.get(key, key)} '
                        f'({image.width()}×{image.height()})'
                    )
            return
        label = self.camera_preview_labels.get(key)
        if label is None or not self.camera_controls[key]['preview'].isChecked() or image.isNull():
            return
        if key == 'head' and self._head_camera_is_stereo():
            # The source is right-eye first; present left eye then right eye in the GUI.
            half_width = image.width() // 2
            ordered = QImage(image.size(), image.format())
            painter = QPainter(ordered)
            painter.drawImage(0, 0, image, half_width, 0, half_width, image.height())
            painter.drawImage(half_width, 0, image, 0, 0, half_width, image.height())
            painter.end()
            image = ordered
        pixmap = QPixmap.fromImage(image).scaled(
            label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        if pixmap.isNull():
            return
        label.setText('')
        label.setPixmap(pixmap)
        label.setStyleSheet('background: transparent; border: none;')


    def _on_tactile_preview_frame(self, key: str, image: QImage):
        state = self._tactile_orientation_states.get(key)
        if (state is None or not state.get('valid')
                or image.text('tactile.flip_ud') != str(int(state['flip_ud']))
                or image.text('tactile.flip_lr') != str(int(state['flip_lr']))
                or image.text('tactile.stream_id') != state['stream_id']):
            return
        if self.page_stack.currentIndex() != PAGE_SENSORS or self.runtime_mode == 'sim':
            return
        label = self.tactile_preview_labels.get(key)
        if label is None or not self.tactile_controls[key]['display'].isChecked() or image.isNull():
            return
        dot_array = self.tactile_controls[key]['display_mode'].isChecked()
        if image.text('tactile.display_mode') != ('dot' if dot_array else 'heatmap'):
            return
        pixmap = QPixmap.fromImage(image).scaled(
            label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        if pixmap.isNull():
            return
        label.setText('')
        label.setPixmap(pixmap)
        label.setStyleSheet('background: transparent; border: none;')
        if key not in self._tactile_display_logged:
            self._tactile_display_logged.add(key)
            self._sensor_log(
                f'柔电触觉 {key}：已收到有效 normalized 矩阵，'
                f'{"点阵图" if dot_array else "热力图"}首次显示成功'
                f'（{image.height()}×{image.width()}，viridis，固定色阶 [0,1]）'
            )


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

    _terminate_camera_process = staticmethod(terminate_camera_process)
    _force_stop_camera_process = staticmethod(force_stop_camera_process)


    def _on_stop_camera_viewer(self):
        if self.runtime_mode == SIM_MODE:
            self._on_simulation_camera_batch('destroy')
            return
        if getattr(self, '_camera_apply_stage', '') == 'waiting':
            self._finish_camera_apply('相机切换已取消。')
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

        self._log('正在停止 相机任务...')
        self._sensor_log('正在停止 相机任务...')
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
        if self._deployment_blocks_action('启动 相机驱动'):
            return
        if self._camera_process_running():
            self._log('已有 相机任务在运行；请先停止')
            return
        sensor_issue = self._external_real_sensor_issue('camera')
        if sensor_issue:
            self._sensor_log_err(sensor_issue)
            return
        profile = self._sensor_camera_profile_by_id(
            self.sensor_camera_profile.currentData()
        )
        if not os.path.exists(profile['camera_config']):
            self._log_err(f"相机配置不存在: {profile['camera_config']}")
            return

        try:
            self._prepare_sensor_camera_config()
        except (OSError, ValueError, yaml.YAMLError) as exc:
            self._sensor_log_err(f'相机选择失败：{exc}')
            return

        self._log('=' * 50)
        hardware_fps = profile.get('hardware_fps', profile['fps'])
        rate_text = (
            f"采集目标 {profile['fps']} Hz（相机输出 {hardware_fps} FPS）"
            if hardware_fps != profile['fps'] else f"{profile['fps']} Hz"
        )
        if self.camera_controls['head']['enabled'].isChecked() and self._head_camera_is_stereo():
            self._sensor_log('头部双目：3840×1080，60 Hz，MJPEG 压缩图像')
            rate_text = ('头部双目 60 Hz；其他相机 ' + rate_text) if any(
                c['enabled'].isChecked() for k, c in self.camera_controls.items() if k != 'head'
            ) else '头部双目 60 Hz'
        self._log(f'启动相机驱动（{rate_text}）...')
        self._sensor_log(f'启动相机驱动（{rate_text}）...')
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
            self._log_err('相机驱动启动失败')
            self._sensor_log_err('相机驱动启动失败')
            self._set_camera_buttons_enabled(True)
        else:
            self._proc_camera_ros = proc
            self.edit_data_camera.setText(self._sensor_camera_config_path())
            self._set_camera_options_running(True)
            self._clear_camera_previews('等待相机画面')
            self._sync_camera_preview()
            if self.page_stack.currentIndex() == PAGE_SENSORS:
                self._start_sensor_rate_monitor()
            self._log_ok(f'相机驱动已启动 (PID: {proc.processId()})')
            self._sensor_log(f'相机驱动已启动 (PID: {proc.processId()})')
            QTimer.singleShot(3000, self._refresh_sensor_runtime_statuses)


    def _on_camera_ros_finished(self, proc: QProcess, code, status):
        if self._proc_camera_ros is proc:
            self._proc_camera_ros = None
        if code == 0:
            self._log('相机驱动已退出')
            self._sensor_log('相机驱动已退出')
        else:
            self._log_err(f'相机驱动退出 (code={code})')
            self._sensor_log_err(f'相机驱动退出 (code={code})')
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
        sensor_issue = self._external_real_sensor_issue('lidar')
        if sensor_issue:
            self._sensor_log_err(sensor_issue)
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
        proc = self._proc_lidar
        if proc is None or proc.state() == QProcess.NotRunning:
            self._log('Livox 雷达驱动未在运行')
            return

        self._log('正在停止 Livox 雷达驱动...')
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
        QTimer.singleShot(
            FORCE_STOP_TIMEOUT_MS,
            lambda proc=proc: self._force_kill_lidar(proc),
        )


    def _force_kill_lidar(self, proc=None):
        if proc is None:
            proc = self._proc_lidar
        if proc is not self._proc_lidar:
            return
        if proc and proc.state() != QProcess.NotRunning:
            self._log('Livox 雷达驱动未响应 SIGINT，强制终止')
            pid = proc.processId()
            if pid:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            proc.kill()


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


    def _on_sensor_proc_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        try:
            text = data.decode('utf-8', errors='replace').rstrip()
        except Exception:
            text = str(data)
        if text:
            self._queue_sensor_log(text)


    def _append_sensor_log(self, text: str):
        if self._sensor_log_pending:
            self._flush_sensor_log()
        scrollbar = self.sensor_log_view.verticalScrollBar()
        follow_tail = scrollbar.value() >= scrollbar.maximum() - 2
        self.sensor_log_view.append(text)
        if follow_tail:
            self.sensor_log_view.moveCursor(QTextCursor.End)


    def _sensor_log(self, msg: str):
        self._append_sensor_log(msg)


    def _sensor_log_err(self, msg: str):
        self._append_sensor_log(f'<span style="color:#e74c3c">{msg}</span>')
