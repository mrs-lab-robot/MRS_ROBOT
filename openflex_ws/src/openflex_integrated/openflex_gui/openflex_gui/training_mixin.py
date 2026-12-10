#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Training and inference-related methods extracted from MainWindow.
This mixin contains all training/inference workflow logic.
"""

import json
import os
import re
import signal
import shlex
import sys
import time
import subprocess
import time
from dataclasses import asdict, replace
from pathlib import Path

import yaml

from PySide6.QtWidgets import (
    QMessageBox, QWidget, QFileDialog, QLineEdit, QDialog
)
from PySide6.QtCore import QProcess, QTimer, QProcessEnvironment, QSignalBlocker
from PySide6.QtGui import QTextCursor

from .helpers import bounded_int
from .simulation_tasks import SimulationTaskConfig
from .training_workflow import CommandSpec, TrainingConfig, TrainingCommandBuilder
from .config_dialogs import TrainingServerDialog
from .machine_selector import (
    machine_profiles,
    populate_machine_combo,
    selected_machine_profile,
    training_server_from_profile,
)
from .runtime_modes import SIM_MODE
from .constants import (
    TRAINING_SERVERS_SETTING_KEY, TRAINING_LOCAL_ENV_SETTING_KEY,
    WORKSPACE_DIR, SRC_DIR, ARENA_BACKEND,
)

# Backward compatibility alias
_WORKSPACE_DIR = WORKSPACE_DIR
_SRC_DIR = SRC_DIR
FORCE_STOP_TIMEOUT_MS = 8000
TRAINING_CONFIG_PATH = Path(__file__).parent / 'runtime' / 'training.yaml'
TRAINING_START_SCRIPT = Path(__file__).resolve().parents[5] / 'scripts' / 'start_training.sh'


class TrainingMixin:
    """Mixin providing training and inference functionality for MainWindow."""

# Method: _inference_task_config (lines 1190-1197)
    def _inference_backend(self) -> str:
        combo = getattr(self, 'inference_backend_combo', None)
        return str(combo.currentData() or 'lerobot') if combo is not None else 'lerobot'

    def _on_inference_backend_changed(self, _index: int = 0):
        groot = self._inference_backend() == 'groot16'
        for widget_name in ('inference_experiment_combo', 'inference_checkpoint_combo',
                            'inference_model_refresh_button'):
            widget = getattr(self, widget_name, None)
            if widget is not None:
                widget.setEnabled(not groot)
        if groot:
            path_edit = getattr(self, 'inference_model_path_edit', None)
            current = path_edit.text().strip() if path_edit is not None else ''
            if not current or current.rstrip('/').endswith('/outputs'):
                if path_edit is not None:
                    path_edit.setText(str(
                        Path(_WORKSPACE_DIR).parent / 'openflex_models' / 'GR00T-N1.6-3B_pick_10000'
                    ))
            for combo_name, placeholder in (
                ('inference_experiment_combo', 'GR00T N1.6（按模型目录）'),
                ('inference_checkpoint_combo', 'GR00T N1.6'),
            ):
                combo = getattr(self, combo_name, None)
                if combo is not None:
                    blocker = QSignalBlocker(combo)
                    combo.clear()
                    combo.addItem(placeholder, None)
                    del blocker
            self._refresh_groot_model_selection()
        else:
            self._refresh_inference_model_catalog()

    def _load_groot_inference_requirements(self) -> dict:
        path_text = self.inference_model_path_edit.text().strip()
        if not path_text:
            raise ValueError('请先填写 GR00T 模型目录')
        model_path = Path(os.path.expanduser(path_text))
        if not model_path.is_dir():
            raise ValueError(f'GR00T 模型目录不存在：{model_path}')
        if not (model_path / 'config.json').is_file():
            raise ValueError(f'GR00T 模型目录缺少 config.json：{model_path}')
        weights = list(model_path.glob('model*.safetensors'))
        if not weights and not (model_path / 'model.safetensors.index.json').is_file():
            raise ValueError(f'GR00T 模型目录缺少权重文件：{model_path}')
        meta = Path(_WORKSPACE_DIR) / 'datasets' / 'pick' / 'meta'
        schema = meta / 'openflex_effective_schema.yaml'
        camera = meta / 'openflex_camera_config.yaml'
        if not schema.is_file() or not camera.is_file():
            raise ValueError(f'缺少 OpenFlex schema/相机配置：{meta}')
        steps = '未知'
        match = re.search(r'(\d+)$', model_path.name)
        if match:
            steps = int(match.group(1))
        return {
            'model_path': str(model_path),
            'experiment_name': 'GR00T N1.6',
            'checkpoint_name': model_path.name,
            'model_type': 'GR00T N1.6',
            'training_steps': steps,
            'config': {},
            'dataset_path': str(meta.parent),
            'dataset_repo_id': 'local/eval_openflex_policy',
            'schema_path': str(schema),
            'schema_source': str(schema),
            'camera_path': str(camera),
            'plan_path': '',
            'fps': self.inference_fps_spin.value(),
            'state_names': [],
            'action_names': [],
            'cameras': {'head', 'left', 'right'},
            'tactile': set(),
            'lidar': True,
            'fast_lio': True,
            'groot': True,
        }

    def _refresh_groot_model_selection(self):
        try:
            requirements = self._load_groot_inference_requirements()
        except (OSError, ValueError) as exc:
            self._inference_selected_experiment = None
            self._inference_selected_model_path = None
            self._inference_sensor_requirements = None
            self._inference_sensor_ready = False
            self.inference_detected_model.setText(f'GR00T 模型无效：{exc}')
            self.inference_input_summary.setText('等待有效的 GR00T 模型目录')
            self.inference_sensor_detail.setText('等待有效的 GR00T 模型目录')
            self._refresh_inference_sensor_readiness()
            self._refresh_simulation_task_buttons()
            return
        self._inference_selected_experiment = {'name': 'GR00T N1.6'}
        self._inference_selected_model_path = requirements['model_path']
        self._inference_sensor_requirements = requirements
        self._inference_sensor_ready = False
        self.inference_detected_model.setText(
            f"GR00T N1.6 · {Path(requirements['model_path']).name}"
        )
        self._apply_inference_sensor_requirements(requirements)
        self._refresh_inference_sensor_readiness()
        self._refresh_simulation_task_buttons()

    def _inference_task_config(self) -> SimulationTaskConfig:
        """Use the inference page's output directory for the active task."""
        config = self._simulation_task_config()
        output_root = os.path.expanduser(self.inference_output_edit.text().strip())
        if not output_root:
            raise ValueError('评估数据保存目录不能为空')
        profile = self._selected_inference_machine_profile()
        simulation = replace(
            config.simulation,
            target_id=profile['id'],
            host=profile.get('host', ''),
            user=profile.get('user', ''),
            port=int(profile.get('port', 22)),
            key_path=profile.get('key_path', ''),
            ros_setup=profile.get('ros_setup', ''),
            underlay_setup=profile.get('underlay_setup', ''),
            repo_root=profile.get('repo_root', ''),
            isaac_path=profile.get('isaac_path', ''),
        )
        return replace(
            config,
            simulation=simulation,
            vla_workspace=profile.get('vla_workspace', ''),
            lerobot_python=profile.get('lerobot_python', ''),
            lerobot_pythonpath=profile.get('lerobot_pythonpath', ''),
            dataset_root=output_root,
        )

    def _selected_inference_machine_profile(self) -> dict:
        return selected_machine_profile(
            self.inference_machine_combo, self.simulation_profile_store
        )



# Method: _build_training_page (lines 3524-3527)
    def _build_training_page(self) -> QWidget:
        from .pages.training_page import build
        return build(self)



# Method: _build_inference_page (lines 3528-3531)
    def _build_inference_page(self) -> QWidget:
        from .pages.inference_page import build
        return build(self)



    def _hil_vr_source_config_path(self) -> Path:
        return (
            Path(_SRC_DIR)
            / 'openflex_armx/openarmx_teleop_vr/config'
            / 'teleop_params_intervention.yaml'
        )

    def _hil_vr_source_running(self) -> bool:
        process = getattr(self, '_proc_hil_vr', None)
        return process is not None and process.state() != QProcess.NotRunning

    def _start_hil_vr_source(self) -> bool:
        """Start VR arm commands on /intervention/* without touching the robot controllers."""
        if self._hil_vr_source_running():
            return True
        # A previous GUI instance may have left the intervention launch running.
        # Only match the HIL-specific YAML marker; do not touch the normal VR teleop.
        try:
            subprocess.run(
                ['pkill', '-f', 'teleop_params_intervention.yaml'],
                capture_output=True, timeout=3, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        config = self._hil_vr_source_config_path()
        if not config.is_file():
            self.inference_log.append(f'[遥操作接管] 配置文件不存在：{config}')
            return False
        cmd = (
            f'{self._local_ros_environment_source()} && '
            'ros2 launch openarmx_lerobot wholebody_vr_teleop.launch.py '
            'enable_joystick_control:=false enable_button_lift:=false '
            'enable_head_teleop:=false enable_waist_control:=false '
            f'arm_teleop_config_file:={shlex.quote(str(config))}'
        )
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(
            lambda: self._append_log(
                bytes(process.readAllStandardOutput()).decode(errors='replace')
            )
        )
        process.finished.connect(self._on_hil_vr_source_finished)
        env = self._ros_process_environment()
        existing = env.value('PYTHONPATH', '')
        env.insert(
            'PYTHONPATH',
            '/usr/lib/python3/dist-packages' + (f':{existing}' if existing else ''),
        )
        process.setProcessEnvironment(env)
        process.start('setsid', ['--wait', 'bash', '-c', cmd])
        if not process.waitForStarted(5000):
            self.inference_log.append('[遥操作接管] 通道启动失败')
            process.deleteLater()
            return False
        self._proc_hil_vr = process
        self.inference_log.append(
            '[遥操作接管] 通道已启动（/intervention/*，仅手臂/夹爪；不直连机器人）'
        )
        return True

    def _on_hil_vr_source_finished(self, code: int, _status):
        process = getattr(self, '_proc_hil_vr', None)
        self._proc_hil_vr = None
        if process is not None and code not in (0, 130, -2):
            self.inference_log.append(f'[遥操作接管] 通道已退出（退出码 {code}）')

    def _stop_hil_vr_source(self):
        process = getattr(self, '_proc_hil_vr', None)
        if process is None or process.state() == QProcess.NotRunning:
            self._proc_hil_vr = None
            return
        try:
            pid = process.processId()
            os.killpg(os.getpgid(pid), signal.SIGINT)
        except (OSError, ProcessLookupError, PermissionError):
            process.terminate()
        self._proc_hil_vr = None
        self.inference_log.append('[遥操作接管] 通道已停止')

    def _on_inference_human_takeover(self):
        """Phase-1 HIL: keep inference running and arm VR in-episode intervention."""
        if self.runtime_mode != 'real':
            self.inference_log.append('[遥操作接管] 仅真机模式可用。')
            return
        if not self.simulation_inference_runner.is_running:
            self.inference_log.append(
                '[遥操作接管] 请先开始推理；接管会在同一回合内生效。'
            )
            return
        if not self._start_hil_vr_source():
            return
        self.inference_log.append(
            '[遥操作接管] 通道已就绪：按住 Pico 左手或右手 Grip 即可接管手臂/夹爪；'
            '松开恢复策略，整个回合会带 intervention 标记保存。'
        )


# Method: _inference_checkpoint_sort_key (lines 3532-3538)
    def _inference_checkpoint_sort_key(self, model_path: Path):
        name = model_path.parent.name
        try:
            return (1, int(name), model_path.stat().st_mtime_ns)
        except ValueError:
            return (0, -1, model_path.stat().st_mtime_ns)



# Method: _refresh_inference_model_catalog (lines 3539-3595)
    def _refresh_inference_model_catalog(self):
        if not hasattr(self, 'inference_experiment_combo'):
            return
        if self._inference_backend() == 'groot16':
            self._refresh_groot_model_selection()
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



# Method: _on_inference_model_path_changed (lines 3596-3608)
    def _on_inference_model_path_changed(self, _text: str):
        """Invalidate a previously selected checkpoint when the root changes."""
        if self._inference_backend() == 'groot16':
            self._inference_selected_model_path = None
            self._inference_sensor_requirements = None
            self._inference_sensor_ready = False
            self._invalidate_simulation_inference_preflight()
            return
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



# Method: _on_inference_experiment_changed (lines 3609-3636)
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



# Method: _on_inference_checkpoint_changed (lines 3637-3669)
    def _on_inference_checkpoint_changed(self, index: int):
        model_path = self.inference_checkpoint_combo.itemData(index)
        self._inference_selected_model_path = model_path or None
        self._invalidate_inference_publisher_probe()
        self._inference_sensor_prepare_active = False
        self.inference_sensor_prepare_button.setEnabled(True)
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
        except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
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



# Method: _choose_inference_output_dir (lines 3670-3676)
    def _choose_inference_output_dir(self):
        path = QFileDialog.getExistingDirectory(
            self, '选择评估数据保存目录', self.inference_output_edit.text() or _WORKSPACE_DIR
        )
        if path:
            self.inference_output_edit.setText(path)



# Method: _on_inference_save_toggled (lines 3677-3681)
    def _on_inference_save_toggled(self, enabled: bool):
        for widget in (self.inference_output_edit, self.inference_dataset_edit):
            widget.setEnabled(enabled)
        self.inference_push_checkbox.setEnabled(enabled)



# Method: _reset_inference_progress (lines 3682-3687)
    def _reset_inference_progress(self):
        self._inference_saved_episodes = 0
        self._inference_current_episode = 0
        self._inference_total_episodes = self.inference_episodes_spin.value() if hasattr(self, 'inference_episodes_spin') else 0
        self._set_inference_progress()



# Method: _set_inference_progress (lines 3688-3698)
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



# Method: _update_inference_progress_from_output (lines 3699-3714)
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



# Method: _configure_inference_runtime_mode (lines 3715-3762)
    def _configure_inference_runtime_mode(self, simulation: bool):
        arena_mode = simulation and self.simulation_backend == ARENA_BACKEND
        roles = ('simulation',) if simulation else ('local',)
        profiles = machine_profiles(self.simulation_profile_store, roles=roles)
        default_id = self.inference_machine_combo.currentData()
        if default_id not in profiles:
            default_id = self.simulation_target_combo.currentData() if simulation else 'local'
        if default_id not in profiles:
            default_id = 'workstation-6000ada' if simulation else 'local'
        populate_machine_combo(
            self.inference_machine_combo,
            self.simulation_profile_store,
            roles=roles,
            default_id=default_id,
        )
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
        if hasattr(self, 'arena_inference_card'):
            self.arena_inference_card.setVisible(arena_mode)
            self.arena_inference_status.setText(
                'Arena 评测会使用所选 OpenFlex task、seed range 和 checkpoint，结果写入 JSON。'
                if arena_mode else 'Arena 后端未选择'
            )
        if hasattr(self, 'arena_batch_evaluation_card'):
            self.arena_batch_evaluation_card.setVisible(arena_mode)
            self._on_arena_batch_machine_changed()
        topology.setEnabled(simulation)
        self.inference_server_host_edit.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_server_host_label.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_server_port_spin.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_server_port_label.setVisible(simulation and topology.currentData() != 'sync_local')
        self.inference_runtime_status.setText(
            'Arena 模式：选择任务并运行独立 Kit 评测。'
            if arena_mode else
            '仿真模式：启动 Isaac Sim 和所需传感器后运行同步推理。'
            if simulation else
            '真机模式：启动 checkpoint 所需传感器后运行同步推理。'
        )
        self._simulation_inference_preflight_passed = False
        self._refresh_simulation_task_buttons()



# Method: _on_inference_confirmation_changed (lines 3763-3765)
    def _on_inference_confirmation_changed(self, _checked: bool):
        self._refresh_simulation_task_buttons()



# Method: _set_inference_sensor_condition (lines 3766-3779)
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



# Method: _refresh_inference_sensor_readiness (lines 3780-3883)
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
                    '请在“传感启动”页面启用 checkpoint 所需的仿真传感器。'
                )
            return self._inference_sensor_ready

        def stream_ready(topic: str) -> bool:
            return topic in topics

        requested_cameras = requirements['cameras']
        camera_keys = [key for key in requested_cameras if key in self.camera_controls]
        camera_ready = (
            all(stream_ready(self.camera_controls[key]['topic']) for key in camera_keys)
            if camera_keys else (None if not requested_cameras else False)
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
            and self._inference_publisher_ready
        )
        if self._inference_sensor_ready:
            self.inference_sensor_status.setText('所需 ROS 话题已发现，可开始推理。')
        elif self._inference_sensor_prepare_active:
            self.inference_sensor_status.setText('正在启动所需传感器，并等待 ROS 输入消息…')
        elif self._inference_publisher_issue:
            self.inference_sensor_status.setText(self._inference_publisher_issue)
        else:
            self.inference_sensor_status.setText('等待所需 ROS 话题出现在当前 Domain。')
        return self._inference_sensor_ready



# Method: _load_inference_sensor_requirements (lines 3884-3943)
    def _load_inference_sensor_requirements(self):
        if self._inference_backend() == 'groot16':
            return self._load_groot_inference_requirements()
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
        if self.runtime_mode == 'real':
            model_type = str(config.get('type', '')).lower()
            if model_type not in {'act', 'pi05'}:
                raise ValueError(
                    f"当前 GUI 真机一键推理支持 ACT / pi0.5；"
                    f"{config.get('type', '未知')} 需要对应模型脚本的传感器与触觉适配。"
                )
            resolver = os.path.join(
                _SRC_DIR, 'openflex_vla', 'lerobot_scripts',
                'openflex_inference_contract.py',
            )
            result = subprocess.run(
                [sys.executable, resolver, '--model-path', str(model_path),
                 '--workspace-root', _WORKSPACE_DIR,
                 '--fps', str(self.inference_fps_spin.value())],
                capture_output=True, text=True, timeout=15,
                env=self._ros_subprocess_environment(),
            )
            if result.returncode != 0:
                raise ValueError(result.stderr.strip() or '无法解析真机推理 schema')
            plan = json.loads(result.stdout)
            return {
                'model_path': str(model_path),
                'experiment_name': self._inference_selected_experiment['name'],
                'checkpoint_name': model_path.parent.name,
                'model_type': str(config.get('type', 'unknown')).upper(),
                'training_steps': self._inference_training_steps(model_path),
                'config': config,
                'dataset_path': plan['dataset_path'],
                'dataset_repo_id': plan['dataset_repo_id'],
                'schema_path': plan['schema_path'],
                'schema_source': plan['schema_source'],
                'camera_path': plan['camera_path'],
                'plan_path': plan['plan_path'],
                'fps': plan['fps'],
                'state_names': plan['state_names'],
                'action_names': plan['action_names'],
                'cameras': {
                    {'left_wrist': 'left', 'right_wrist': 'right'}.get(name, name)
                    for name in plan['cameras']
                },
                'tactile': set(plan['tactile']),
                'lidar': plan['needs_lio'],
                'fast_lio': plan['needs_lio'],
            }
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



# Method: _inference_training_steps (lines 3944-3952)
    def _inference_training_steps(self, model_path: Path):
        train_config = model_path / 'train_config.json'
        try:
            with train_config.open(encoding='utf-8') as stream:
                value = json.load(stream).get('steps')
            return int(value) if value is not None else '未知'
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return '未知'



# Method: _update_inference_model_summary (lines 3953-3983)
    def _update_inference_model_summary(self, requirements):
        selected = sorted(requirements['cameras'])
        selected_text = '、'.join(selected) if selected else '无相机'
        tactile_text = '、'.join(sorted(requirements['tactile'])) or '无触觉'
        lio_text = 'Livox + FAST-LIO' if requirements['lidar'] else '无底盘定位'
        config = requirements.get('config', {})
        if requirements.get('groot'):
            self.inference_input_summary.setText(
                f"{requirements['model_type']} · 训练步数 {requirements['training_steps']}\n"
                f"输入：3 路相机 + 25 维状态\n输出：22 维动作"
            )
        else:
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
        simulation = self.runtime_mode == SIM_MODE
        self.inference_sensor_status.setText(
            f'按 checkpoint 检查：相机 {selected_text}；触觉 {tactile_text}；{lio_text}。'
            '传感器请在“传感启动”页面'
            f'{"启用" if simulation else "开启"}。'
        )
        self._refresh_inference_sensor_readiness()



# Method: _on_inference_topology_changed (lines 3984-3998)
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



# Method: _choose_inference_model (lines 3999-4006)
    def _choose_inference_model(self):
        path = QFileDialog.getExistingDirectory(
            self, '选择模型 outputs 目录', self.inference_model_path_edit.text() or _WORKSPACE_DIR
        )
        if path:
            self.inference_model_path_edit.setText(path)
            self._refresh_inference_model_catalog()



# Method: _choose_inference_file (lines 4007-4013)
    def _choose_inference_file(self, edit: QLineEdit, title: str):
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, title, edit.text() or _WORKSPACE_DIR, 'YAML 配置 (*.yaml *.yml);;所有文件 (*)'
        )
        if path:
            edit.setText(path)



# Method: _load_training_servers (lines 4014-4021)
    def _load_training_servers(self) -> list[dict]:
        raw = self.settings.value(TRAINING_SERVERS_SETTING_KEY, '[]')
        try:
            servers = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            servers = []
        return [server for server in servers if isinstance(server, dict) and server.get('name')]



# Method: _save_training_servers (lines 4022-4025)
    def _save_training_servers(self):
        self.settings.setValue(TRAINING_SERVERS_SETTING_KEY, json.dumps(self._training_servers, ensure_ascii=False))
        self.settings.sync()



# Method: _refresh_training_server_combo (lines 4026-4045)
    def _refresh_training_server_combo(self):
        if not hasattr(self, 'training_server_combo'):
            return
        self.training_server_combo.blockSignals(True)
        populate_machine_combo(
            self.training_server_combo,
            self.simulation_profile_store,
            roles=('training',),
            include_ids=('workstation-4090',),
            default_id='server-a100',
        )
        for server in self._training_servers:
            self.training_server_combo.addItem(server['name'], server)
        # 优先选中用户保存的真实训练服务器，而不是随仓库附带的示例配置。
        for index in range(self.training_server_combo.count()):
            if isinstance(self.training_server_combo.itemData(index), dict):
                self.training_server_combo.setCurrentIndex(index)
                break
        self.training_server_combo.blockSignals(False)
        self._on_training_server_changed(self.training_server_combo.currentIndex())



# Method: _on_training_dataset_location_changed (lines 4046-4061)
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



# Method: _selected_training_server (lines 4062-4065)
    def _selected_training_server(self) -> dict:
        data = self.training_server_combo.currentData()
        if isinstance(data, dict):
            return dict(data)
        return training_server_from_profile(
            selected_machine_profile(self.training_server_combo, self.simulation_profile_store)
        )



# Method: _on_training_server_changed (lines 4066-4085)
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



# Method: _configure_training_servers (lines 4086-4130)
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



# Method: _set_training_controls_enabled (lines 4131-4193)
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



# Method: _on_training_model_changed (lines 4194-4202)
    def _on_training_model_changed(self, model: str):
        if hasattr(self, 'training_pretrained_path_edit'):
            needs_pretrained = model in {'Pi0', 'Pi0.5', 'XVLA'}
            needs_tokenizer = model == 'XVLA'
            self.training_pretrained_label.setVisible(needs_pretrained)
            self.training_pretrained_path_edit.setVisible(needs_pretrained)
            self.training_tokenizer_label.setVisible(needs_tokenizer)
            self.training_tokenizer_path_edit.setVisible(needs_tokenizer)
            if model == 'Pi0.5' and needs_pretrained:
                self._prefill_pi05_pretrained_path()
            hint = {
                'Diffusion': 'Diffusion 需要所有相机图像分辨率一致的数据集（例如 pick_uniform）；建议 50000 步、batch 8。',
                'Pi0.5': 'Pi0.5 将使用独立的 pi05 环境，默认从 pi05_base 预训练权重继续训练；建议 15000 步、batch 4。',
                'GR00T N1.6': 'GR00T N1.6 使用独立的 gr00t16 环境和 v2 数据集（含 meta/modality.json，例如 pick_uniform_gr00t）；建议 10000 步、batch 8。',
            }.get(model)
            if hint and hasattr(self, 'training_log'):
                self.training_log.append(f'[模型类型] {hint}')

    def _prefill_pi05_pretrained_path(self):
        edit = getattr(self, 'training_pretrained_path_edit', None)
        if edit is None or edit.text().strip():
            return
        try:
            server = self._selected_training_server()
        except Exception:
            return
        python_path = str(server.get('python', '') or '')
        home_dir = ''
        for marker in ('/miniforge3/', '/miniconda3/', '/anaconda3/'):
            if marker in python_path:
                home_dir = python_path.split(marker, 1)[0]
                break
        if home_dir:
            edit.setText(f'{home_dir}/models/pi05_base')



# Method: _save_training_local_environment (lines 4203-4214)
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



# Method: _connect_training_server (lines 4215-4220)
    def _connect_training_server(self):
        if self._training_connection_process is not None or self._training_process is not None:
            return
        server = self._selected_training_server()
        self._start_training_environment_check(server, action='连接')



# Method: _check_training_environment (lines 4221-4226)
    def _check_training_environment(self):
        if not self._training_connected:
            self.training_log.append('请先连接训练环境。')
            return
        self._start_training_environment_check(self._selected_training_server(), action='环境检查')



# Method: _start_training_environment_check (lines 4227-4263)
    def _start_training_environment_check(self, server: dict, *, action: str):
        try:
            local_environment = self.training_local_environment_edit.text().strip()
            spec = self._training_script_spec(
                {
                    'action': 'environment_check',
                    'server': server,
                    'local_environment': local_environment,
                },
                lambda: TrainingCommandBuilder.build_environment_check(
                    server, local_environment
                ),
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



# Method: _on_training_connection_output (lines 4264-4269)
    def _on_training_connection_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        text = data.decode('utf-8', errors='replace').strip()
        if text:
            self.training_log.append(text)



# Method: _on_training_connection_error (lines 4270-4276)
    def _on_training_connection_error(self, error, proc, server, token, action):
        if error == QProcess.FailedToStart:
            self._on_training_connection_finished(
                -1, QProcess.CrashExit, proc, server, token, action,
                error_message=proc.errorString(),
            )



# Method: _on_training_connection_finished (lines 4277-4303)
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



# Method: _training_config (lines 4304-4316)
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


    def _training_script_spec(self, config: dict, legacy_command_factory) -> CommandSpec:
        if os.environ.get('MRS_TRAINING_LEGACY_COMMANDS') == '1':
            return legacy_command_factory()
        server = config.get('server', {})
        profile = server.get('machine_profile', server)
        config = {
            **config,
            'machine_profile': profile,
        }
        if config.get('action') == 'train':
            training = config['training']
            config.setdefault(
                'runmon_task_name',
                Path(training.get('output_dir') or training['dataset_repo_id']).name,
            )
            config.setdefault('gpu_id', profile.get('gpu_id', ''))
        TRAINING_CONFIG_PATH.parent.mkdir(exist_ok=True)
        with TRAINING_CONFIG_PATH.open('w', encoding='utf-8') as stream:
            yaml.safe_dump(config, stream, allow_unicode=True, sort_keys=False)
        return CommandSpec(
            '/usr/bin/setsid',
            ('/bin/bash', str(TRAINING_START_SCRIPT), '--config', str(TRAINING_CONFIG_PATH)),
            working_directory=_WORKSPACE_DIR,
        )



# Method: _choose_training_dataset (lines 4317-4325)
    def _choose_training_dataset(self):
        path = QFileDialog.getExistingDirectory(self, '选择训练数据集', self.training_dataset_edit.text() or _WORKSPACE_DIR)
        if path:
            self.training_dataset_edit.setText(path)
            if not self.training_repo_id_edit.text().strip():
                dataset_name = re.sub(r'[^A-Za-z0-9._-]+', '_', Path(path).name).strip('._-') or 'dataset'
                namespace = re.sub(r'[^A-Za-z0-9._-]+', '_', os.getenv('USER', 'user')).strip('._-') or 'user'
                self.training_repo_id_edit.setText(f'{namespace}/{dataset_name}')



# Method: _start_training_command (lines 4326-4351)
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



# Method: _on_training_process_output (lines 4352-4359)
    def _on_training_process_output(self, proc):
        data = proc.readAllStandardOutput().data()
        text = data.decode('utf-8', errors='replace')
        if text:
            self.training_log.moveCursor(QTextCursor.End)
            self.training_log.insertPlainText(text)
            self.training_log.ensureCursorVisible()



# Method: _on_training_process_error (lines 4360-4370)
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



# Method: _on_training_process_finished (lines 4371-4375)
    def _on_training_process_finished(self, proc, code, _status):
        if proc is self._training_process:
            self._on_training_process_output(proc)
            self._finish_training_process(proc, code)



# Method: _finish_training_process (lines 4376-4404)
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



# Method: _upload_training_dataset (lines 4405-4429)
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
            spec = self._training_script_spec(
                {
                    'action': 'upload',
                    'server': server,
                    'dataset_path': config.dataset_path,
                    'dataset_repo_id': config.dataset_repo_id,
                    'dataset_is_remote': config.dataset_is_remote,
                },
                lambda: TrainingCommandBuilder.build_upload(
                    server, config.dataset_path, config.dataset_repo_id,
                    dataset_is_remote=config.dataset_is_remote,
                ),
            )
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[上传数据] {exc}')
            return
        self._start_training_command(spec, '上传数据')



# Method: _start_training (lines 4430-4452)
    def _start_training(self):
        if not self._training_connected:
            self.training_log.append('请先连接训练环境。')
            return
        server = self._selected_training_server()
        if self.runtime_mode == 'real' and not self.training_output_edit.text().strip():
            dataset_name = self.training_repo_id_edit.text().strip().rsplit('/', 1)[-1]
            model_name = {'ACT': 'act', 'Pi0': 'pi0', 'Pi0.5': 'pi05', 'XVLA': 'xvla'}.get(
                self.training_model_combo.currentText(), 'model'
            )
            run_id = time.strftime('%Y%m%d_%H%M%S') + f'_{time.time_ns() % 1000000:06d}'
            output_parent = (
                Path.home() / 'outputs' if server.get('local')
                else TrainingCommandBuilder._remote_root(server) / 'outputs'
            )
            self.training_output_edit.setText(
                str(output_parent / f'{dataset_name}__{model_name}__{run_id}')
            )
        config = self._training_config()
        try:
            local_environment = self.training_local_environment_edit.text().strip()
            spec = self._training_script_spec(
                {
                    'action': 'train',
                    'server': server,
                    'local_environment': local_environment,
                    'training': asdict(config),
                },
                lambda: TrainingCommandBuilder.build_training(
                    server, local_environment, config
                ),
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



# Method: _stop_training (lines 4453-4474)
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



# Method: _force_stop_training (lines 4475-4493)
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



# Method: _training_output_directory (lines 4494-4503)
    def _training_output_directory(self, server, config):
        if config.output_dir:
            return config.output_dir
        dataset_name = config.dataset_repo_id.rsplit('/', 1)[-1]
        model_suffix = {'ACT': 'act', 'Pi0': 'pi0', 'Pi0.5': 'pi05', 'XVLA': 'xvla'}.get(config.model, 'model')
        if server.get('local'):
            return str(Path.home() / 'outputs' / f'{dataset_name}_{model_suffix}')
        remote_root = TrainingCommandBuilder._remote_root(server)
        return str(remote_root / 'outputs' / f'{dataset_name}_{model_suffix}')



# Method: _download_training_model (lines 4504-4529)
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
            spec = self._training_script_spec(
                {
                    'action': 'download',
                    'server': server,
                    'remote_path': output_dir,
                    'local_destination': destination,
                },
                lambda: TrainingCommandBuilder.build_download(
                    server, output_dir, destination
                ),
            )
        except (ValueError, OSError) as exc:
            self.training_log.append(f'[下载模型] {exc}')
            return
        self._start_training_command(spec, '下载模型')


    def _apply_inference_sensor_requirements(self, requirements):
        if self.runtime_mode == 'real':
            self.inference_schema_edit.setText(requirements['schema_path'])
            self.inference_camera_edit.setText(requirements['camera_path'])
        else:
            self.inference_schema_edit.setText('auto')
            self.inference_camera_edit.setText('auto')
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
        if requirements.get('groot'):
            self.inference_input_summary.setText(
                f"{requirements['model_type']} · 训练步数 {requirements['training_steps']}\n"
                f"输入：3 路相机 + 25 维状态\n输出：22 维动作"
            )
        else:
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
        if self.runtime_mode == 'real':
            self.inference_input_summary.setToolTip(
                '状态字段（按模型输入顺序）：\n' + '\n'.join(requirements['state_names'])
                + '\n\n动作字段（按模型输出顺序）：\n'
                + '\n'.join(requirements['action_names'])
            )
        self.inference_sensor_detail.setText(
            f"数据集：{requirements.get('dataset_repo_id', '未知')}  |  "
            f"Schema：{Path(requirements.get('schema_source', 'auto')).name}\n"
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
        generation = self._inference_publisher_generation
        QTimer.singleShot(
            5000, lambda: self._finish_real_inference_sensor_prepare(generation)
        )
    def _finish_real_inference_sensor_prepare(self, generation: int):
        if generation != self._inference_publisher_generation:
            return
        requirements = self._inference_sensor_requirements or {}
        if requirements.get('fast_lio') and not self._process_running(self._proc_fast_lio):
            self._on_start_fast_lio()
            if self._process_running(self._proc_fast_lio):
                self._inference_started_real_sensors.add('fast_lio')
        self._inference_sensor_prepare_active = False
        self.inference_sensor_prepare_button.setEnabled(True)
        self._inference_publisher_probe_active = True
        self._refresh_inference_sensor_readiness()
        self.inference_sensor_status.setText('正在检查所需 ROS 话题发布者…')
        self._queue_inference_publisher_probe()
    def _on_prepare_inference_sensors(self):
        """Validate the checkpoint and start only its required real sensors."""
        if self.runtime_mode != 'real' or self._inference_sensor_prepare_active:
            return
        try:
            requirements = self._load_inference_sensor_requirements()
        except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
            self.inference_sensor_status.setText(f'无法读取 checkpoint 传感器配置：{exc}')
            return
        self._inference_sensor_requirements = requirements
        self._inference_sensor_ready = False
        self._invalidate_inference_publisher_probe()
        self._apply_inference_sensor_requirements(requirements)
        self._inference_sensor_prepare_active = True
        self.inference_sensor_prepare_button.setEnabled(False)
        self._refresh_inference_sensor_readiness()
        control_issue = self._real_control_process_issue()
        if control_issue:
            self._inference_sensor_prepare_active = False
            self.inference_sensor_prepare_button.setEnabled(True)
            self.inference_sensor_status.setText(control_issue)
            self.inference_log.append(control_issue)
            return
        self._prepare_real_inference_sensors()

    def _release_real_inference_occupancy(self):
        """Inference finished: close sensors started here and release whole-body control."""
        if self.runtime_mode != 'real':
            return
        try:
            self._on_close_inference_sensors()
        except Exception as exc:
            self.inference_log.append(f'[真机推理] 自动关闭传感器失败：{exc}')
        try:
            proc = getattr(self, '_proc_bringup', None)
            if proc is not None and self._process_running(proc):
                self.inference_log.append('[真机推理] 推理结束，自动退出整机控制占用。')
                self._on_stop_bringup()
        except Exception as exc:
            self.inference_log.append(f'[真机推理] 自动停止整机控制失败：{exc}')

    def _on_close_inference_sensors(self):
        """Stop only sensors started by this inference page."""
        if self.runtime_mode != 'real':
            return
        if self._inference_sensor_prepare_active:
            self.inference_sensor_status.setText('传感器启动流程尚未结束，请稍后再关闭。')
            return
        self._invalidate_inference_publisher_probe()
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

    def _refresh_transfer_machine_combos(self):
        """填充数据传输界面的源/目标机器下拉菜单"""
        populate_machine_combo(
            self.transfer_source_machine_combo,
            self.simulation_profile_store,
            roles=('training', 'simulation'),
        )
        populate_machine_combo(
            self.transfer_target_machine_combo,
            self.simulation_profile_store,
            roles=('training', 'simulation'),
            default_id='server-a100',
        )

    def _browse_transfer_source(self):
        """浏览源机器的目录"""
        from .remote_dir_browse import RemoteDirectoryChooserDialog
        target = selected_machine_profile(
            self.transfer_source_machine_combo, self.simulation_profile_store
        )
        current_path = self.transfer_source_path_edit.text().strip() or '~'
        dialog = RemoteDirectoryChooserDialog(self, target, current_path)
        if dialog.exec() == QDialog.Accepted:
            self.transfer_source_path_edit.setText(dialog.selected_path())

    def _browse_transfer_target(self):
        """浏览目标机器的目录"""
        from .remote_dir_browse import RemoteDirectoryChooserDialog
        target = selected_machine_profile(
            self.transfer_target_machine_combo, self.simulation_profile_store
        )
        dataset_id = self.training_repo_id_edit.text().strip()
        current_path = self.transfer_target_path_edit.text().strip()
        if not current_path and dataset_id:
            current_path = f"~/data/{dataset_id}/"
        if not current_path:
            current_path = '~'
        dialog = RemoteDirectoryChooserDialog(self, target, current_path)
        if dialog.exec() == QDialog.Accepted:
            self.transfer_target_path_edit.setText(dialog.selected_path())

    def _execute_data_transfer(self):
        """执行数据传输：生成 training.yaml 并调用 start_training.sh"""
        source_machine_id = self.transfer_source_machine_combo.currentData()
        target_machine_id = self.transfer_target_machine_combo.currentData()
        source_path = self.transfer_source_path_edit.text().strip()
        target_path = self.transfer_target_path_edit.text().strip()
        dataset_id = self.training_repo_id_edit.text().strip()
        if not source_machine_id or not target_machine_id:
            QMessageBox.warning(self, '输入不完整', '请选择源机器和目标机器')
            return
        if not source_path or not target_path:
            QMessageBox.warning(self, '输入不完整', '请填写源路径和目标路径')
            return
        if not dataset_id:
            QMessageBox.warning(self, '输入不完整', '请填写数据集 ID')
            return
        source_machine = self.simulation_profile_store.load()[source_machine_id]
        target_machine = self.simulation_profile_store.load()[target_machine_id]
        destination_server = training_server_from_profile(target_machine)
        TRAINING_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with TRAINING_CONFIG_PATH.open('w', encoding='utf-8') as f:
            training_yaml = {
                'action': 'upload',
                'dataset_is_remote': True,
                'dataset_repo_id': dataset_id,
                'source_server': source_machine,
                'source_dataset_path': source_path,
                'destination_server': destination_server,
                'destination_dataset_path': target_path,
                'server': destination_server,
                'machine_profile': target_machine,
            }
            yaml.safe_dump(training_yaml, f, allow_unicode=True, sort_keys=False)
        self.training_log.clear()
        self.training_log.append(f'[数据传输] 源: {source_machine.get("name")} → 目标: {target_machine.get("name")}')
        self.training_log.append(f'[数据传输] {source_path} → {target_path}')
        self.training_log.append(f'[数据传输] 数据集 ID: {dataset_id}')
        self.training_log.append('[数据传输] 正在生成配置...')
        self.training_progress.setVisible(True)
        self._training_process = QProcess(self)
        self._training_process.readyReadStandardOutput.connect(self._on_training_output)
        self._training_process.readyReadStandardError.connect(self._on_training_error)
        self._training_process.finished.connect(self._on_training_transfer_finished)
        env = QProcessEnvironment.systemEnvironment()
        self._training_process.setProcessEnvironment(env)
        self._training_process.setWorkingDirectory(str(TRAINING_START_SCRIPT.parent.parent))
        command = ['/bin/bash', str(TRAINING_START_SCRIPT), '--config', str(TRAINING_CONFIG_PATH)]
        self.training_log.append(f'[数据传输] 命令: {" ".join(command)}')
        self._training_process.start(command[0], command[1:])
        self.btn_execute_transfer.setEnabled(False)

    def _on_training_transfer_finished(self, exit_code: int, exit_status):
        """数据传输完成后的回调"""
        self.training_progress.setVisible(False)
        self.btn_execute_transfer.setEnabled(True)
        if exit_code == 0:
            self.training_log.append('[数据传输] 传输完成')
            QMessageBox.information(self, '传输完成', '数据传输成功完成')
        else:
            self.training_log.append(f'[数据传输] 传输失败，退出码: {exit_code}')
            QMessageBox.warning(self, '传输失败', f'数据传输失败，退出码: {exit_code}')
