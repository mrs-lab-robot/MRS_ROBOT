#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Scene task and Arena backend methods extracted from MainWindow.
This mixin contains all scene task configuration and Arena runtime management.
"""

import json
import os
import re
import tempfile
import urllib.error
import urllib.request
import uuid
from copy import deepcopy
from pathlib import Path, PurePosixPath

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGroupBox, QComboBox, QLabel, QPushButton,
    QMessageBox, QFrame
)
from PySide6.QtCore import QTimer, QSignalBlocker, Qt, QProcessEnvironment
from PySide6.QtGui import QPixmap, QImage

from .constants import (
    WORKSPACE_DIR, ARENA_CAPTURE_API_HOST, ARENA_CAPTURE_API_PORT,
    SIMULATION_BACKENDS, ARENA_BACKEND, SENSOR_CAMERA_PROFILES,
)
from .runtime_modes import SIM_MODE
from .arena_teleop import ArenaTeleopCommandBuilder
from .arena_dataset_export import ArenaDatasetExportCommandBuilder
from .simulation_machine_profiles import ros_environment_source_command
from .deployment_runner import DEPLOYMENT_TASKS


class SceneArenaMixin:
    """Mixin providing scene task and Arena backend functionality for MainWindow."""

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


    def _on_arena_debug_tools_toggled(self, expanded: bool) -> None:
        toggle = getattr(self, 'arena_debug_tools_toggle', None)
        if toggle is not None:
            toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)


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


    # The VR input selector was renamed from arena_capture_vr_input_combo
    # (values: simulated/external) to the collection page's
    # single_entry_teleop_combo (values: simulated_vr/keyboard/vr). Normalize
    # both layouts; 'vr' (formerly 'external') is a real external Pico device.
    _EXTERNAL_INPUT_VALUES = ('vr', 'external')
    _SIMULATED_INPUT_VALUES = ('simulated_vr', 'simulated')

    def _arena_input_mode(self) -> str:
        if hasattr(self, 'single_entry_teleop_combo'):
            return str(self.single_entry_teleop_combo.currentData() or '')
        if hasattr(self, 'arena_capture_vr_input_combo'):
            return str(self.arena_capture_vr_input_combo.currentData() or '')
        return ''

    def _arena_external_input(self) -> bool:
        return self._arena_input_mode() in self._EXTERNAL_INPUT_VALUES

    def _arena_synthetic_input(self) -> bool:
        return self._arena_input_mode() in self._SIMULATED_INPUT_VALUES

    def _arena_teleop_enabled(self) -> bool:
        """Return whether teleop should be enabled (checkbox state; defaults to True if not present)."""
        if hasattr(self, 'simulation_optional_teleop'):
            return self.simulation_optional_teleop.isChecked()
        return True


    def _reload_simulation_profiles_from_disk(self):
        """启动前重读机器配置文件：GUI 运行期间被外部编辑的 YAML 启动即生效。"""
        try:
            self.simulation_targets = self.simulation_profile_store.load()
        except (OSError, ValueError) as exc:
            self._append_simulation_log(f'[Arena] 机器配置重读失败，沿用当前内存配置：{exc}')


    def _on_arena_start_all(self):
        self._reload_simulation_profiles_from_disk()
        teleop_enabled = self._arena_teleop_enabled()
        external_input = self._arena_external_input() and teleop_enabled
        synthetic_vr = teleop_enabled and self._arena_synthetic_input()
        if external_input:
            blocker = QSignalBlocker(self.arena_control_panel.arena_vr_udp_optional_check)
            self.arena_control_panel.arena_vr_udp_optional_check.setChecked(True)
            del blocker
        self.arena_runtime_controller.start_all(
            self._arena_start_block_reason(),
            enable_vr_udp=external_input or synthetic_vr,
            synthetic_vr=synthetic_vr,
        )
        if self.arena_kit_runner.is_running:
            self._arena_running_selection = self._arena_capture_current_selection()


    def _arena_capture_current_selection(self) -> dict:
        panel = self.arena_control_panel
        # 从仿真传感页每路相机控件聚合：任一路启用即 True
        cameras_enabled = (
            any(self.sim_camera_controls[key]['enabled'].isChecked()
                for key in self.sim_camera_controls)
            if hasattr(self, 'sim_camera_controls') else True
        )
        # 频率取统一相机 profile（currentData 是 profile key，不是数字）
        camera_key = (
            self.sim_camera_profile.currentData()
            if hasattr(self, 'sim_camera_profile') else ''
        )
        camera_hz = float(SENSOR_CAMERA_PROFILES.get(camera_key, {}).get('fps', 15.0))
        return {
            'scene': panel.scene_combo.currentData(),
            'task': panel.task_combo.currentData(),
            'cameras': cameras_enabled,
            'camera_hz': camera_hz,
            'randomization': self._get_applied_randomization_config(),
            'seed_mode': panel.seed_mode_combo.currentData(),
            'seed': panel.random_seed,
            'episodes': panel.episode_count_spin.value(),
            'input': self._arena_input_mode(),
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
        # 已删控件字段留空恢复即可
        panel.set_reset_randomization(selection.get('randomization', {}))
        seed_mode = panel.seed_mode_combo.findData(selection.get('seed_mode', 'fixed'))
        if seed_mode >= 0:
            blocker = QSignalBlocker(panel.seed_mode_combo)
            panel.seed_mode_combo.setCurrentIndex(seed_mode)
            del blocker
        if selection.get('seed') is not None:
            blocker = QSignalBlocker(panel.seed_spin)
            panel.seed_spin.setValue(self._bounded_int(selection.get('seed'), 42, 0, 2_147_483_647))
            del blocker
        if selection.get('episodes') is not None:
            blocker = QSignalBlocker(panel.episode_count_spin)
            panel.episode_count_spin.setValue(self._bounded_int(selection.get('episodes'), 10, 1, 10000))
            del blocker
        if hasattr(self, 'single_entry_teleop_combo'):
            blocker = QSignalBlocker(self.single_entry_teleop_combo)
            source_index = self.single_entry_teleop_combo.findData(selection.get('input'))
            if source_index >= 0:
                self.single_entry_teleop_combo.setCurrentIndex(source_index)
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
            or (
                self._arena_teleop_enabled()
                and (self._arena_external_input() or self._arena_synthetic_input())
            )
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


    def _on_arena_vr_input_source_changed(self, _index: int | None = None):
        if not hasattr(self, 'arena_control_panel'):
            return
        teleop_enabled = self._arena_teleop_enabled()
        external = self._arena_external_input() and teleop_enabled
        bridge_check = self.arena_control_panel.arena_vr_udp_optional_check
        blocker = QSignalBlocker(bridge_check)
        bridge_check.setChecked(external)
        del blocker
        if not self.arena_kit_runner.is_running:
            bridge_check.setEnabled(external)
            return
        if self._arena_restart_pending:
            return
        # toggled 传 bool、combo 传 int（bool 是 int 子类，按类型区分信号源）
        is_checkbox_signal = isinstance(_index, bool)
        reason = (
            '遥操作开关已更改（启用/禁用）'
            if is_checkbox_signal
            else 'VR 输入来源已更改（模拟 VR / 外部 Pico / GUI 键盘）'
        )
        self._request_arena_capture_restart(
            reason,
            require_vr_udp=external or (
                teleop_enabled and self._arena_synthetic_input()
            ),
        )


    def _refresh_arena_capture_status(self) -> None:
        # 守卫：旧控件和新标签都不存在才 return
        has_old_status = hasattr(self, 'arena_capture_status')
        has_new_status = hasattr(self, 'collection_status_label')
        if not has_old_status and not has_new_status:
            return

        if self._simulation_page_lerobot_selected():
            recording = bool(self.simulation_record_runner.is_running)
            checking = bool(
                getattr(self, '_simulation_record_start_pending', False)
                or self.simulation_record_preflight_runner.is_running
            )
            environment_running = bool(
                self.arena_kit_runner.is_running or self.isaacsim_runner.is_running
            )
            settings_snapshot = getattr(
                self, '_simulation_record_collection_settings_snapshot', None
            )
            settings = dict(
                settings_snapshot
                if settings_snapshot is not None
                else self._simulation_record_collection_settings()
            )
            if recording:
                status = (
                    'LeRobot 录制中 · Right 保存并进入下一集，'
                    'Left 丢弃并重录，Escape 停止并丢弃当前集'
                )
            elif checking:
                status = 'LeRobot 正在检查并准备录制…'
            elif environment_running:
                status = (
                    'LeRobot 就绪 · 点击开始执行采集检查'
                    f" · 输出目录：{settings['dataset_path']}"
                )
            else:
                status = 'LeRobot · 等待仿真环境启动'
            self.collection_status_label.setText(status)
            self.btn_collection_start.setEnabled(
                environment_running and not recording and not checking
            )
            self.btn_collection_stop.setEnabled(recording)
            self._update_collection_format_destination()
            return

        # 异常情况：运行时不符合条件
        if (
            self.runtime_mode != SIM_MODE
            or self.simulation_backend != ARENA_BACKEND
            or not self.arena_kit_runner.is_running
        ):
            if has_old_status:
                self.arena_capture_status.setText('等待 Arena Kit 启动并连接本机控制接口。')
                getattr(self, 'arena_capture_start_button', None) and self.arena_capture_start_button.setEnabled(False)
                getattr(self, 'arena_capture_save_button', None) and self.arena_capture_save_button.setEnabled(False)
                getattr(self, 'arena_capture_discard_button', None) and self.arena_capture_discard_button.setEnabled(False)
            if has_new_status:
                self.collection_status_label.setText('等待 Arena Kit 启动并连接本机控制接口。')
                if hasattr(self, 'btn_collection_start'):
                    self.btn_collection_start.setEnabled(False)
                if hasattr(self, 'btn_collection_stop'):
                    self.btn_collection_stop.setEnabled(False)
            return

        # 调用 API 获取采集状态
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
            if has_old_status:
                self.arena_capture_status.setText(
                    f'Arena Kit 正在启动，等待本机采集接口：{exc}'
                )
                getattr(self, 'arena_capture_start_button', None) and self.arena_capture_start_button.setEnabled(False)
                getattr(self, 'arena_capture_save_button', None) and self.arena_capture_save_button.setEnabled(False)
                getattr(self, 'arena_capture_discard_button', None) and self.arena_capture_discard_button.setEnabled(False)
            if has_new_status:
                self.collection_status_label.setText(
                    f'Arena Kit 正在启动，等待本机采集接口：{exc}'
                )
                if hasattr(self, 'btn_collection_start'):
                    self.btn_collection_start.setEnabled(False)
                if hasattr(self, 'btn_collection_stop'):
                    self.btn_collection_stop.setEnabled(False)
            return

        # 更新状态
        self._arena_capture_status = payload
        ready = bool(payload.get('ready'))
        recording = bool(payload.get('recording'))
        steps = int(payload.get('steps', 0) or 0)
        message = str(payload.get('message', '')).strip() or 'Arena 已就绪。'
        saved_path = str(payload.get('last_saved_path', '')).strip()

        # 检测 HDF5 保存完成信号并触发 LeRobot 自动转换
        prev_recording = getattr(self, '_arena_prev_recording_state', None)
        if (
            prev_recording is True
            and recording is False
            and saved_path
            and self._simulation_page_lerobot_selected()
            and hasattr(self, '_lerobot_capture_auto_convert_params')
        ):
            self._auto_convert_hdf5_to_lerobot(saved_path)
        self._arena_prev_recording_state = recording

        # 更新旧控件（保持兼容性）
        if has_old_status:
            self.arena_capture_status.setText(
                f'{"就绪" if ready else "初始化中"} · {message}'
                + (f' · 已采集 {steps} 步' if recording else '')
            )
            if hasattr(self, 'arena_capture_start_button'):
                self.arena_capture_start_button.setEnabled(ready and not recording)
            if hasattr(self, 'arena_capture_save_button'):
                self.arena_capture_save_button.setEnabled(ready and recording and steps > 0)
            if hasattr(self, 'arena_capture_discard_button'):
                self.arena_capture_discard_button.setEnabled(ready and recording)
            if saved_path and hasattr(self, 'arena_last_episode_path'):
                self.arena_last_episode_path.setText(saved_path)
            if saved_path and hasattr(self, 'arena_export_button'):
                self.arena_export_button.setEnabled(
                    self._arena_hdf5_path_is_valid(saved_path)
                    and not self.arena_export_runner.is_running
                )

        # 更新新控件（数据采集页）
        if has_new_status:
            status_text = (
                f'{"就绪" if ready else "初始化中"} · {message}'
                + (f' · 已采集 {steps} 步' if recording else '')
            )
            self.collection_status_label.setText(status_text)
            if hasattr(self, 'btn_collection_start'):
                self.btn_collection_start.setEnabled(ready and not recording)
            if hasattr(self, 'btn_collection_stop'):
                self.btn_collection_stop.setEnabled(ready and recording and steps > 0)

            # 更新进度显示标签
            if saved_path and hasattr(self, 'collection_progress_label'):
                self.collection_progress_label.setText(f'最近保存：{os.path.basename(saved_path)}')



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
            # The capture card was removed from the current layout; keep this
            # helper callable for backend/tests by guarding the status label.
            status_label = getattr(self, 'arena_capture_status', None)
            if status_label is not None:
                status_label.setText(f'采集命令失败：{exc}')


    def _simulation_page_lerobot_selected(self) -> bool:
        return bool(
            self.runtime_mode == SIM_MODE
            and (
                getattr(self, '_simulation_record_active_format', None) == 'lerobot'
                or (
                    getattr(self, 'collection_format_combo', None) is not None
                    and self.collection_format_combo.currentData() == 'lerobot'
                )
            )
        )


    def _update_collection_format_destination(self, *_args) -> None:
        hint = getattr(self, 'collection_format_destination_hint', None)
        if hint is None:
            return
        settings_snapshot = getattr(
            self, '_simulation_record_collection_settings_snapshot', None
        )
        active_lerobot = (
            getattr(self, '_simulation_record_active_format', None) == 'lerobot'
        )
        format_id = (
            'lerobot' if active_lerobot else self.collection_format_combo.currentData()
        )
        if format_id == 'lerobot':
            if active_lerobot and settings_snapshot is not None:
                dataset_id = settings_snapshot['dataset_repo_id']
                destination = settings_snapshot['dataset_path'] or '未配置'
            else:
                dataset_root = self.sim_dataset_root_edit.text().strip()
                dataset_id = self.single_entry_dataset_id_edit.text().strip()
                dataset_name = self._dataset_directory_name(dataset_id) if dataset_id else ''
                destination = (
                    os.path.join(dataset_root, dataset_name)
                    if dataset_root and dataset_name
                    else '未配置'
                )
            hint.setText(
                f'LeRobot 输出目录：{destination} · 数据集 ID：{dataset_id or "未配置"}'
            )
        else:
            hdf5_root = self.collection_storage_path_edit.text().strip() or '未配置'
            hint.setText(f'HDF5 输出目录：{hdf5_root}')


    def _on_arena_capture_start(self):
        if self._simulation_page_lerobot_selected():
            # LeRobot 格式选中 → 使用 HDF5 采集，保存后自动转换为 LeRobot
            # 获取并存储采集参数以便后续自动转换使用
            try:
                arena_root, arena_python, lerobot_python, output_root, profile, remote = (
                    self._arena_dataset_settings()
                )
                self._lerobot_capture_auto_convert_params = {
                    'arena_root': arena_root,
                    'arena_python': arena_python,
                    'lerobot_python': lerobot_python,
                    'output_root': output_root,
                    'profile': profile,
                    'remote': remote,
                    'repo_id': self.arena_export_repo_id_edit.text().strip() or 'openflex/auto',
                    'fps': int(self.arena_export_fps_combo.currentData()),
                    'task': self._arena_export_task_description(),
                }
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                self._append_arena_simulation_log(
                    f'[LeRobot 采集] 采集参数获取失败，无法启动：{exc}'
                )
                return
            self._send_arena_capture_command('start')
            self._append_arena_simulation_log(
                '[LeRobot 采集] 启动 HDF5 采集，保存后将自动转换为 LeRobot 格式'
            )
            return
        self._send_arena_capture_command('start')


    def _on_arena_capture_save(self):
        if self._simulation_page_lerobot_selected():
            # LeRobot 格式选中 → 保存 HDF5，保存完成后自动转换为 LeRobot
            self._send_arena_capture_command('save')
            return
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


    def _auto_convert_hdf5_to_lerobot(self, saved_hdf5_path: str) -> None:
        """自动触发 HDF5 → LeRobot 转换，在保存完成后调用。"""
        if not hasattr(self, '_lerobot_capture_auto_convert_params'):
            return

        try:
            params = self._lerobot_capture_auto_convert_params
            arena_root = params.get('arena_root')
            arena_python = params.get('arena_python')
            lerobot_python = params.get('lerobot_python')
            output_root = params.get('output_root')
            profile = params.get('profile')
            remote = params.get('remote')
            repo_id = params.get('repo_id')
            fps = params.get('fps', 30)
            task = params.get('task', '')

            if not all([arena_root, output_root, repo_id]):
                return

            # 更新采集页状态显示
            if hasattr(self, 'collection_status_label'):
                self.collection_status_label.setText(
                    f'HDF5 已保存 → 正在转换为 LeRobot 中…'
                )

            # 构建转换命令
            from .arena_dataset_export_command_builder import ArenaDatasetExportCommandBuilder

            common = dict(
                source_hdf5=saved_hdf5_path,
                output_root=output_root,
                repo_id=repo_id,
                fps=int(fps),
                task=task,
            )

            if remote:
                command = ArenaDatasetExportCommandBuilder.build_remote(
                    remote_profile=profile, **common
                )
                destination = str(
                    PurePosixPath(output_root).joinpath(*repo_id.split('/'))
                )
            else:
                command = ArenaDatasetExportCommandBuilder.build(**common)
                destination = Path(output_root).expanduser() / Path(*repo_id.split('/'))

            # 记录转换状态
            self._arena_export_destination = destination
            self._arena_export_is_remote = remote
            self._arena_export_repo_id = repo_id
            self._is_auto_convert = True

            # 启动转换
            if remote:
                self.arena_export_runner.start_remote(command)
            else:
                self.arena_export_runner.start_local(command, arena_root)

        except (OSError, RuntimeError, TypeError, ValueError, AttributeError) as exc:
            if hasattr(self, 'collection_status_label'):
                self.collection_status_label.setText(f'LeRobot 转换启动失败：{exc}')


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
        is_auto_convert = getattr(self, '_is_auto_convert', False)

        if code == 0 and (local_dataset_valid or remote_dataset_valid):
            destination_path = (
                str(destination.resolve()) if isinstance(destination, Path) else destination
            )

            if is_auto_convert and hasattr(self, 'collection_status_label'):
                # 自动转换完成
                self.collection_status_label.setText(
                    f'HDF5 已保存 → 正在转换为 LeRobot → 完成，路径 {destination_path}'
                )
            else:
                # 手动转换完成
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
                    f'导出并验证成功：{destination_path}；已填入”模型训练”页。'
                )
        else:
            details = f'（退出码 {code}）' if code else '（LeRobot info.json 未生成）'
            if is_auto_convert and hasattr(self, 'collection_status_label'):
                self.collection_status_label.setText(f'LeRobot 转换失败 {details}，请查看仿真运行日志。')
            else:
                self.arena_export_status.setText(f'LeRobot 导出失败 {details}，请查看仿真运行日志。')

        if not is_auto_convert:
            self.arena_export_button.setEnabled(
                self._arena_hdf5_path_is_valid(
                    str(self._arena_capture_status.get('last_saved_path', ''))
                )
            )

        self._is_auto_convert = False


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
        self._reload_simulation_profiles_from_disk()
        reason = self._arena_start_block_reason()
        if reason:
            self._append_simulation_log(f'[Arena] {reason}')
            return
        teleop_enabled = self._arena_teleop_enabled()
        external_input = self._arena_external_input() and teleop_enabled
        if external_input:
            blocker = QSignalBlocker(self.arena_control_panel.arena_vr_udp_optional_check)
            self.arena_control_panel.arena_vr_udp_optional_check.setChecked(True)
            del blocker
        self.arena_runtime_controller.start_kit(
            synthetic_vr=teleop_enabled and self._arena_synthetic_input()
        )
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
        self._reload_simulation_profiles_from_disk()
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
            synthetic_vr=(
                self._arena_teleop_enabled() and self._arena_synthetic_input()
            ),
        )
        if self.arena_kit_runner.is_running:
            self._arena_running_selection = self._arena_capture_current_selection()
        self._arena_restart_enable_vr_udp = False


    def _build_scene_task_page(self) -> QWidget:
        from .pages.scene_tasks_page import build
        return build(self)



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


    def _selected_deployment_task_id(self) -> str:
        return self._deployment_task_id

    def _init_scene_task_page_sync(self):
        """Initialize scene/task page synchronization - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        scene_tasks_page._init_scene_task_page_sync(self)

    def _update_scene_task_summary(self):
        """Update scene/task summary - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        scene_tasks_page._update_scene_task_summary(self)

    def _update_randomization_options_page2(self):
        """Update randomization options - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        scene_tasks_page._update_randomization_options_page2(self)

    def _get_target_objects_for_task(self, task):
        """Get target objects for task - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        return scene_tasks_page._get_target_objects_for_task(self, task)

    def _shorten_randomization_label(self, label: str, range_text: str) -> str:
        """Shorten randomization label - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        return scene_tasks_page._shorten_randomization_label(self, label, range_text)

    def _add_environment_checkbox(self, layout, object_name: str, label: str, enabled: bool = False):
        """Add environment randomization checkbox - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        scene_tasks_page._add_environment_checkbox(self, layout, object_name, label, enabled)

    def _add_embodiment_checkbox(self, layout, object_name: str, label: str, enabled: bool = False):
        """Add embodiment randomization checkbox - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        scene_tasks_page._add_embodiment_checkbox(self, layout, object_name, label, enabled)

    def _get_applied_randomization_config(self) -> dict:
        """Get applied randomization config with intensity mapping - imported from pages/scene_tasks_page.py."""
        from .pages import scene_tasks_page
        return scene_tasks_page._get_applied_randomization_config(self)
