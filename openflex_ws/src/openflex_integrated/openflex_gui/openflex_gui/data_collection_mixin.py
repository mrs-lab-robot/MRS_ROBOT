#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Data collection and management methods extracted from MainWindow.
This mixin contains all data collection workflow logic.
"""

import json
import os
import re
import signal
import shlex
import shutil
from pathlib import Path, PurePosixPath

import yaml

from PySide6.QtWidgets import QWidget, QMessageBox, QFileDialog, QDialog, QVBoxLayout, QListWidgetItem
from PySide6.QtCore import QProcess, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QTextCursor

from .constants import WORKSPACE_DIR, SRC_DIR, CAMERA_CONFIG, TACTILE_CONFIG
from .helpers import dataset_directory_name, management_episode_json
from .machine_selector import selected_machine_profile

# Backward compatibility aliases
_WORKSPACE_DIR = WORKSPACE_DIR
_DATA_COLLECTION_SCRIPT = os.path.join(
    SRC_DIR, 'openflex_vla', 'lerobot_scripts', 'lerobot-record-openflex.sh'
)
_DATASET_MANAGER_SCRIPT = os.path.join(
    SRC_DIR, 'openflex_vla', 'lerobot_scripts', 'lerobot-edit-dataset.sh'
)
_TACTILE_CONFIG = TACTILE_CONFIG
FORCE_STOP_TIMEOUT_MS = 8000
DATASET_MANAGEMENT_CONFIG_PATH = Path(__file__).parent / 'runtime' / 'dataset_management.yaml'


class DataCollectionMixin:
    """Mixin providing data collection and management functionality for MainWindow."""

# Method: _on_single_entry_dataset_root_changed (lines 1134-1143)
    def _on_single_entry_dataset_root_changed(self, value: str):
        self.sim_dataset_root_value = value.strip()
        legacy_edit = getattr(self, 'sim_dataset_root_edit', None)
        if legacy_edit is not None and legacy_edit.text() != value:
            blocker = QSignalBlocker(legacy_edit)
            legacy_edit.setText(value)
            del blocker
        self._refresh_single_entry_output_summary()
        self._update_data_output_preview()



# Method: _on_single_entry_dataset_id_edited (lines 1144-1147)
    def _on_single_entry_dataset_id_edited(self):
        self._save_simulation_profile()
        self._refresh_single_entry_output_summary()



# Method: collection storage path handlers (2026-10, 存放路径 ↔ arena_hdf5_root)
    def _on_collection_storage_path_changed(self, value: str):
        """「存放路径」实时写入当前机器的 arena_hdf5_root（内存即时生效，启动仿真即用）。"""
        target_id = self.simulation_target_combo.currentData()
        targets = getattr(self, 'simulation_targets', None)
        target = targets.get(target_id) if targets else None
        if isinstance(target, dict):
            target['arena_hdf5_root'] = value.strip()
        self._refresh_single_entry_output_summary()


    def _on_collection_storage_path_edited(self):
        """「存放路径」编辑完成 → 持久化到机器配置文件。"""
        target_id = self.simulation_target_combo.currentData()
        targets = getattr(self, 'simulation_targets', None)
        target = targets.get(target_id) if targets else None
        if not isinstance(target, dict):
            return
        value = self.collection_storage_path_edit.text().strip()
        target['arena_hdf5_root'] = value
        if value and not target.get('local', True) and not value.startswith('/'):
            self._append_simulation_log(f'[Arena] 远端保存目录建议使用绝对路径：{value}')
        try:
            self.simulation_profile_store.save(target)
        except (OSError, ValueError) as exc:
            self._append_simulation_log(f'保存数据集存放路径失败：{exc}')
            return
        self._refresh_single_entry_output_summary()


    def _on_collection_storage_browse(self):
        """浏览：本机弹系统目录框；远程经 ssh 浏览目标机器目录。"""
        target_id = self.simulation_target_combo.currentData()
        targets = getattr(self, 'simulation_targets', None)
        target = targets.get(target_id) if targets else None
        if not isinstance(target, dict):
            return
        current = self.collection_storage_path_edit.text().strip()
        if target.get('local', True):
            start_dir = current or str(WORKSPACE_DIR)
            path = QFileDialog.getExistingDirectory(self, '选择数据集存放目录', start_dir)
            if path:
                self.collection_storage_path_edit.setText(path)
                self._on_collection_storage_path_edited()
            return
        from .remote_dir_browse import RemoteDirectoryChooserDialog
        dialog = RemoteDirectoryChooserDialog(self, target, current)
        if dialog.exec() == QDialog.Accepted:
            selected = dialog.selected_path()
            if selected:
                self.collection_storage_path_edit.setText(selected)
                self._on_collection_storage_path_edited()


# Method: _on_single_entry_dataset_id_changed (lines 1148-1151)
    def _on_single_entry_dataset_id_changed(self, _value: str):
        self.single_entry_dataset_id_edit.setProperty('autoDatasetId', False)
        self._refresh_single_entry_output_summary()



# Method: _arena_dataset_settings (lines 2087-2113)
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



# Method: _build_data_collection_page (lines 2468-2491)
    def _build_data_collection_page(self) -> QWidget:
        from .pages.real_collection_page import build_real
        from .pages.simulation_collection_page import build_simulation
        data_log_card, self.data_collection_log, _ = self._build_log_panel(
            '运行日志',
            'dataLogCard',
            'dataCollectionLog',
            '采集进程输出将在这里显示。',
            title_name='dataLogTitle',
        )
        self.data_collection_log_card = data_log_card
        self.sim_collection_segment = build_simulation(self)
        self.real_collection_segment = build_real(self)
        page = QWidget()
        page.setObjectName('dataCollectionPage')
        root = QVBoxLayout(page)
        root.setContentsMargins(28, 24, 28, 28)
        root.setSpacing(12)
        root.addWidget(self.sim_collection_segment)
        root.addWidget(self.real_collection_segment)
        root.addWidget(data_log_card, 1)
        root.addStretch(1)
        self._refresh_collection_data_mode_view()
        return page



# Method: _set_data_collection_running_ui (lines 2492-2497)
    def _set_data_collection_running_ui(self, running: bool, *, start_enabled: bool = False):
        """Lock task parameters while the recorder owns the active session."""
        self.data_config_card.setEnabled(not running)
        self.btn_data_collection_start.setEnabled(not running and start_enabled)
        self.btn_data_collection_stop.setEnabled(running)



# Method: _build_data_management_page (lines 2498-2501)
    def _build_data_management_page(self) -> QWidget:
        from .pages.datasets_page import build
        return build(self)



# Method: _update_data_management_defaults (lines 2502-2505)
    def _update_data_management_defaults(self):
        if hasattr(self, 'edit_manage_repo') and hasattr(self, 'edit_data_repo'):
            self.edit_manage_repo.setText(self._dataset_directory_name(self.edit_data_repo.text()))


    def _on_dataset_machine_changed(self, _index: int):
        profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        self.edit_manage_root.setText(profile.get('dataset_root', ''))
        self.hdf5_source_directory_edit.setText(profile.get('arena_hdf5_root', ''))


    def _on_hdf5_source_directory_browse(self):
        profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        current = self.hdf5_source_directory_edit.text().strip()
        if profile.get('local'):
            path = QFileDialog.getExistingDirectory(
                self, '选择 HDF5 数据集目录', current or _WORKSPACE_DIR
            )
            if path:
                self.hdf5_source_directory_edit.setText(path)
                self._scan_hdf5_source_episodes()
            return
        from .remote_dir_browse import RemoteDirectoryChooserDialog
        dialog = RemoteDirectoryChooserDialog(self, profile, current or '~')
        if dialog.exec() == QDialog.Accepted:
            path = dialog.selected_path()
            if path:
                self.hdf5_source_directory_edit.setText(path)
                self._scan_hdf5_source_episodes()


    def _scan_hdf5_source_episodes(self):
        from .arena_dataset_export import ArenaDatasetExportCommandBuilder

        profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        source_directory = self.hdf5_source_directory_edit.text().strip()
        try:
            episodes = ArenaDatasetExportCommandBuilder.list_hdf5_episodes(
                profile, source_directory
            )
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            self.hdf5_conversion_status.setText(f'HDF5 扫描失败：{error}')
            self._append_data_management_log(f'[HDF5 扫描] 失败：{error}')
            return

        self.hdf5_episode_list.clear()
        self.hdf5_episode_mimic_flags = {}
        for episode in episodes:
            size_mib = int(episode['size']) / (1024 * 1024)
            supports_expansion = bool(episode.get('mimic_annotation', False))
            expansion_hint = '可扩增' if supports_expansion else '不支持扩增'
            item = QListWidgetItem(
                f"{episode['name']} · {episode['steps']} 步 · "
                f"{episode['duration']:.2f} 秒 · {size_mib:.2f} MiB · {expansion_hint}"
            )
            item.setData(Qt.UserRole, episode['name'])
            item.setCheckState(Qt.Checked)
            if not supports_expansion:
                item.setForeground(Qt.gray)
                item.setToolTip('该集没有 mimic_annotation/ 标注组；Mimic 扩增需要重采带标注的数据。')
            self.hdf5_episode_mimic_flags[episode['name']] = supports_expansion
            self.hdf5_episode_list.addItem(item)
        if not self.hdf5_lerobot_repo_edit.text().strip() and source_directory:
            directory_name = (
                PurePosixPath(source_directory).name
                if not profile.get('local')
                else Path(source_directory).name
            )
            self.hdf5_lerobot_repo_edit.setText(directory_name)
        supported_count = sum(1 for flag in self.hdf5_episode_mimic_flags.values() if flag)
        self.hdf5_conversion_status.setText(
            f'找到 {len(episodes)} 个 HDF5 Episode（{supported_count} 个可扩增）；勾选要转换的集。'
        )
        self._update_redirect_button_state()
        self._append_data_management_log(
            f'[HDF5 扫描] {source_directory}：找到 {len(episodes)} 集，'
            f'{supported_count} 集带 Mimic 标注。'
        )

    def episode_supports_mimic_expansion(self, episode_name: str) -> bool:
        """3.2 扩增按钮置灰逻辑接口：单集是否带 mimic_annotation/ 标注组。"""

        flags = getattr(self, 'hdf5_episode_mimic_flags', {})
        if not flags:
            return False
        return bool(flags.get(str(episode_name), False))

    def _update_redirect_button_state(self):
        """扩增入口置灰接口：扫描后按标注存在性更新提示（按钮本体 3.2 接入）。"""

        button = getattr(self, 'dataset_redirect_button', None)
        if button is None:
            return
        flags = getattr(self, 'hdf5_episode_mimic_flags', {})
        if not flags:
            button.setToolTip('先扫描 HDF5 目录，确认哪些集带 Mimic 标注。')
            return
        supported_count = sum(1 for flag in flags.values() if flag)
        if supported_count == 0:
            button.setToolTip('所选目录没有带 mimic_annotation/ 标注的集，请先在采集页勾选「记录 Mimic 标注」重采。')
        else:
            button.setToolTip(f'{supported_count} 个集带 Mimic 标注，可用于扩增（功能 3.2 接入）。')


    def _start_hdf5_to_lerobot_conversion(self):
        from .arena_dataset_export import ArenaDatasetExportCommandBuilder

        if self.hdf5_to_lerobot_runner.is_running:
            self.hdf5_conversion_status.setText('已有 HDF5 → LeRobot 转换任务运行中。')
            return
        profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        source_directory = self.hdf5_source_directory_edit.text().strip()
        selected_names = tuple(
            str(self.hdf5_episode_list.item(index).data(Qt.UserRole))
            for index in range(self.hdf5_episode_list.count())
            if self.hdf5_episode_list.item(index).checkState() == Qt.Checked
        )
        repo_id = self.hdf5_lerobot_repo_edit.text().strip()
        if not repo_id and source_directory:
            repo_id = (
                PurePosixPath(source_directory).name
                if not profile.get('local')
                else Path(source_directory).name
            )
            self.hdf5_lerobot_repo_edit.setText(repo_id)
        schema_id = self.hdf5_lerobot_schema_combo.currentData()
        state_dim = 25 if schema_id == 'chassis_lio' else 19
        output_root = self.edit_manage_root.text().strip() or str(
            profile.get('dataset_root', '')
        )
        try:
            command = ArenaDatasetExportCommandBuilder.build_append_batch(
                machine_profile=profile,
                source_directory=source_directory,
                source_names=selected_names,
                output_root=output_root,
                repo_id=repo_id,
                fps=int(self.hdf5_lerobot_fps_combo.currentData()),
                task=self.hdf5_lerobot_task_edit.text().strip(),
                state_dim=state_dim,
            )
            if profile.get('local'):
                self.hdf5_to_lerobot_runner.start_local(
                    command, str(profile['arena_repo_root'])
                )
            else:
                self.hdf5_to_lerobot_runner.start_remote(command)
        except (OSError, RuntimeError, TypeError, ValueError, KeyError) as error:
            self.hdf5_conversion_status.setText(f'转换未启动：{error}')
            self._append_data_management_log(f'[HDF5 → LeRobot] 未启动：{error}')
            return

        self._hdf5_conversion_episode_count = len(selected_names)
        self._hdf5_conversion_output_buffer = ''
        self._hdf5_conversion_destination = str(
            (PurePosixPath(output_root) if not profile.get('local') else Path(output_root))
            .joinpath(*repo_id.split('/'))
        )
        self.hdf5_conversion_progress.setRange(0, len(selected_names))
        self.hdf5_conversion_progress.setValue(0)
        self.hdf5_conversion_status.setText(
            f'正在逐集追加 {len(selected_names)} 集 · observation.state {state_dim} 维'
        )
        self._append_data_management_log(
            f'[HDF5 → LeRobot] 执行机器：{profile.get("name", "未知")}；'
            f'{len(selected_names)} 集；schema={state_dim}D；FPS='
            f'{self.hdf5_lerobot_fps_combo.currentData()}；repo_id={repo_id}'
        )


    def _on_hdf5_to_lerobot_output(self, text: str):
        value = str(text)
        self._append_data_management_log(value.rstrip())
        buffered = getattr(self, '_hdf5_conversion_output_buffer', '') + value
        lines = buffered.split('\n')
        self._hdf5_conversion_output_buffer = lines.pop()
        for line in lines:
            line = line.rstrip('\r')
            if line.startswith('HDF5_TO_LEROBOT_PROGRESS '):
                fields = line.split(maxsplit=2)
                current, total = (int(part) for part in fields[1].split('/'))
                self.hdf5_conversion_progress.setRange(0, total)
                self.hdf5_conversion_progress.setValue(current - 1)
                self.hdf5_conversion_status.setText(
                    f'正在转换第 {current}/{total} 集：{fields[2]}'
                )
            elif line.startswith('HDF5_TO_LEROBOT_DONE '):
                fields = line.split(maxsplit=2)
                current, total = (int(part) for part in fields[1].split('/'))
                self.hdf5_conversion_progress.setValue(current)
                self.hdf5_conversion_status.setText(
                    f'已完成 {current}/{total} 集：{fields[2]}'
                )


    def _on_hdf5_to_lerobot_state_changed(self, state: str):
        if state in {'starting', 'running'}:
            self.hdf5_conversion_status.setText('HDF5 → LeRobot 转换运行中…')


    def _on_hdf5_to_lerobot_finished(self, code: int):
        remainder = getattr(self, '_hdf5_conversion_output_buffer', '').strip()
        if remainder:
            self._append_data_management_log(remainder)
            self._hdf5_conversion_output_buffer = ''
        if code == 0:
            self.hdf5_conversion_progress.setValue(
                self._hdf5_conversion_episode_count
            )
            self.hdf5_conversion_status.setText(
                f'转换完成：{self._hdf5_conversion_episode_count} 集（重复集幂等跳过）→ '
                f'{self._hdf5_conversion_destination}'
            )
            self._append_data_management_log(
                f'[HDF5 → LeRobot] 完成：{self._hdf5_conversion_destination}'
            )
        else:
            self.hdf5_conversion_status.setText(
                f'转换失败（退出码 {code}）；请查看管理日志。'
            )
            self._append_data_management_log(
                f'[HDF5 → LeRobot] 失败，退出码 {code}。'
            )


    def _on_choose_manage_root_for_machine(self):
        profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        if profile.get('local'):
            path = QFileDialog.getExistingDirectory(
                self, '选择数据集根目录', self.edit_manage_root.text() or _WORKSPACE_DIR
            )
            if path:
                self.edit_manage_root.setText(path)
            return
        from .remote_dir_browse import RemoteDirectoryChooserDialog
        dialog = RemoteDirectoryChooserDialog(
            self, profile, self.edit_manage_root.text() or '~'
        )
        if dialog.exec() == QDialog.Accepted:
            self.edit_manage_root.setText(dialog.selected_path())


    def _on_choose_manage_dataset_for_machine(self):
        profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        if profile.get('local'):
            path = QFileDialog.getExistingDirectory(
                self, '选择数据集目录', self.edit_manage_root.text() or _WORKSPACE_DIR
            )
            if not path:
                return
            selected_path = Path(path)
        else:
            from .remote_dir_browse import RemoteDirectoryChooserDialog
            dialog = RemoteDirectoryChooserDialog(
                self, profile, self.edit_manage_root.text() or '~'
            )
            if dialog.exec() != QDialog.Accepted:
                return
            selected_path = PurePosixPath(dialog.selected_path())
        self.edit_manage_root.setText(str(selected_path.parent))
        self.edit_manage_repo.setText(selected_path.name)



# Method: _on_choose_manage_dataset (lines 2511-2517)
    def _on_choose_manage_dataset(self):
        path = QFileDialog.getExistingDirectory(self, '选择数据集目录', self.edit_manage_root.text() or _WORKSPACE_DIR)
        if path:
            dataset_path = os.path.abspath(path)
            self.edit_manage_root.setText(os.path.dirname(dataset_path))
            self.edit_manage_repo.setText(os.path.basename(dataset_path))



# Method: _use_current_collection_dataset (lines 2518-2523)
    def _use_current_collection_dataset(self):
        dataset_path = self._data_collection_dataset_root()
        self.edit_manage_root.setText(os.path.dirname(dataset_path))
        self.edit_manage_repo.setText(os.path.basename(dataset_path))
        self._append_data_management_log(f'已选择当前采集数据集：{dataset_path}')



# Method: _append_data_management_log (lines 2524-2529)
    def _append_data_management_log(self, text: str):
        self.data_management_log.append(text)
        self.data_management_log.moveCursor(QTextCursor.End)

    _management_episode_json = staticmethod(management_episode_json)



# Method: _run_dataset_management (lines 2530-2604)
    def _run_dataset_management(self, command: str):
        if self._process_running(self._proc_data_collection):
            self._append_data_management_log('错误：请先结束数据采集。')
            return
        if self._process_running(self._proc_data_management):
            self._append_data_management_log('已有数据管理操作正在运行。')
            return
        machine_profile = selected_machine_profile(
            self.dataset_machine_combo, self.simulation_profile_store
        )
        if machine_profile.get('local') and not os.path.isfile(_DATASET_MANAGER_SCRIPT):
            self._append_data_management_log(f'错误：数据集管理脚本不存在：{_DATASET_MANAGER_SCRIPT}')
            return
        root = self.edit_manage_root.text().strip()
        if machine_profile.get('local'):
            root = os.path.expanduser(root)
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
        script = (
            _DATASET_MANAGER_SCRIPT
            if machine_profile.get('local')
            else str(
                PurePosixPath(machine_profile.get('vla_workspace', ''))
                / 'src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh'
            )
        )
        args = [script, command, '--root', root]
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
            args = [script, 'merge', '--root', root,
                    '--new_repo_id', output_repo, '--repo_ids', json.dumps(repo_ids)]
        DATASET_MANAGEMENT_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with DATASET_MANAGEMENT_CONFIG_PATH.open('w', encoding='utf-8') as stream:
            yaml.safe_dump(
                {
                    'action': command,
                    'arguments': args[1:],
                    'machine_profile': machine_profile,
                },
                stream,
                allow_unicode=True,
                sort_keys=False,
            )
        self._append_data_management_log('')
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_data_management_output(proc))
        proc.finished.connect(lambda code, status: self._on_data_management_finished(code, status, proc))
        proc.setProcessEnvironment(self._ros_process_environment())
        if machine_profile.get('local'):
            program = 'bash'
            process_args = args
        else:
            ssh_args = [
                '-p', str(machine_profile.get('port', 22)),
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
            ]
            key_path = str(machine_profile.get('key_path', '')).strip()
            if key_path:
                ssh_args.extend(('-i', os.path.expanduser(key_path)))
            workspace = str(machine_profile.get('vla_workspace', '')).strip()
            remote_command = shlex.join(['bash', *args])
            if workspace:
                remote_command = f'cd {shlex.quote(workspace)} && {remote_command}'
            lerobot_python = str(machine_profile.get('lerobot_python', '')).strip()
            if lerobot_python:
                remote_command = f'LEROBOT_PYTHON={shlex.quote(lerobot_python)} {remote_command}'
            ssh_args.extend((
                f"{machine_profile.get('user', '')}@{machine_profile.get('host', '')}",
                f'bash -lc {shlex.quote(remote_command)}',
            ))
            program = 'ssh'
            process_args = ssh_args
        self._append_data_management_log(
            '$ ' + shlex.join([program, *process_args])
        )
        proc.start(program, process_args)
        if not proc.waitForStarted(5000):
            self._append_data_management_log('错误：无法启动数据管理进程。')
            return
        self._proc_data_management = proc



# Method: _on_data_management_output (lines 2605-2610)
    def _on_data_management_output(self, proc: QProcess):
        data = proc.readAllStandardOutput().data()
        text = data.decode('utf-8', errors='replace').rstrip()
        if text:
            self._append_data_management_log(text)



# Method: _on_data_management_finished (lines 2611-2616)
    def _on_data_management_finished(self, code, _status, proc):
        self._on_data_management_output(proc)
        self._append_data_management_log(f'操作结束：退出码 {code}')
        if self._proc_data_management is proc:
            self._proc_data_management = None



# Method: _data_collection_dataset_root (lines 3002-3011)
    def _data_collection_dataset_root(self) -> str:
        """Return the final dataset directory selected by the GUI."""
        parent_dir = (
            self.sim_dataset_root_edit.text().strip()
            if self.runtime_mode == 'sim'
            else os.path.expanduser(self.edit_data_output_dir.text().strip())
        )
        dataset_name = self._dataset_directory_name(self.edit_data_repo.text())
        return os.path.join(parent_dir, dataset_name) if dataset_name else parent_dir



# Method: _set_data_collection_progress (lines 3022-3049)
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



# Method: _reset_data_collection_progress (lines 3050-3053)
    def _reset_data_collection_progress(self):
        total = self.spin_data_episodes.value() if hasattr(self, 'spin_data_episodes') else 0
        self._set_data_collection_progress(saved=0, current=0, total=total)



# Method: _data_collection_command (lines 3188-3228)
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



# Method: _append_data_collection_log (lines 3229-3232)
    def _append_data_collection_log(self, text: str):
        self.data_collection_log.append(text)
        self.data_collection_log.moveCursor(QTextCursor.End)



# Method: _on_data_collection_output (lines 3233-3243)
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



# Method: _update_data_collection_progress_from_output (lines 3244-3270)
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



# Method: _confirm_and_prepare_data_collection_target (lines 3271-3307)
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


# Method: _on_start_data_collection (lines 3308-3391)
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
            if self.data_mode_combo.currentData() != 'ros2_direct':
                message = (
                    '仿真采集请在本页按集保存 HDF5。'
                    'ROS 2 直采仅用于仿真-真机一致性评估。'
                )
                self.data_collection_status.setText(message)
                self._append_data_collection_log(message)
                return
            self._simulation_record_start_pending = True
            self._on_simulation_data_preflight()
            return
        control_issue = self._real_control_process_issue()
        if control_issue:
            self.data_collection_status.setText(control_issue)
            self._append_data_collection_log(control_issue)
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



# Method: _on_stop_data_collection (lines 3392-3414)
    def _on_stop_data_collection(self):
        if self.runtime_mode == 'sim' and self.simulation_record_runner.is_running:
            self._simulation_record_stop_requested = True
            self.data_collection_status.setText('正在停止仿真数据采集…')
            self.btn_data_collection_stop.setEnabled(False)
            self.simulation_record_runner.stop()
            return
        proc = self._proc_data_collection
        if not self._process_running(proc):
            self.data_collection_status.setText('数据采集未在运行。')
            self.btn_data_collection_stop.setEnabled(False)
            return
        self.data_collection_status.setText('正在停止数据采集...')
        self.btn_data_collection_stop.setEnabled(False)
        pid = proc.processId()
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
        else:
            proc.terminate()
        QTimer.singleShot(
            FORCE_STOP_TIMEOUT_MS,
            lambda proc=proc: self._force_kill_data_collection(proc),
        )


    def _force_kill_data_collection(self, proc=None):
        if proc is None:
            if self.runtime_mode == 'sim' and self.simulation_record_runner.is_running:
                self._append_data_collection_log('仿真采集进程未响应中断，正在请求强制停止。')
                self.simulation_record_runner.force_stop()
                return
            proc = self._proc_data_collection
        if proc is not self._proc_data_collection:
            return
        if self._process_running(proc):
            self._append_data_collection_log('采集进程未响应 SIGINT，正在强制终止。')
            pid = proc.processId()
            if pid:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            proc.kill()



# Method: _on_data_collection_finished (lines 3431-3447)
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



