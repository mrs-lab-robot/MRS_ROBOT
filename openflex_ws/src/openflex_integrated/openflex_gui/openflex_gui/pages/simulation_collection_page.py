"""UI builder for the simulation data-collection segment."""
from __future__ import annotations

from ..main_window import (
    DATA_COLLECTION_PROFILES,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFont,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QSpinBox,
    QTimer,
    QVBoxLayout,
    QWidget,
    Qt,
)


class _AutoHideStatusLabel(QLabel):
    """状态标签：文本为空时自动隐藏，不占版面（去掉空提示行）。"""

    def setText(self, text: str) -> None:  # type: ignore[override]
        super().setText(text)
        self.setVisible(bool(str(text).strip()))


_COLLECTION_SENSORS = (
    ('camera_head', '头部相机'),
    ('camera_left', '左手相机'),
    ('camera_right', '右手相机'),
    ('camera_base', '底盘相机'),
    ('lidar', '雷达'),
    ('imu', 'IMU'),
    ('tactile_proxy_left_inner', '左手内侧触觉'),
    ('tactile_proxy_left_outer', '左手外侧触觉'),
    ('tactile_proxy_right_inner', '右手内侧触觉'),
    ('tactile_proxy_right_outer', '右手外侧触觉'),
)

_SOURCE_GROUPS = (
    ('camera', '相机传感', ('camera_head', 'camera_left', 'camera_right', 'camera_base')),
    ('lidar', '雷达与定位', ('lidar', 'imu')),
    ('tactile', '触觉传感', (
        'tactile_proxy_left_inner', 'tactile_proxy_left_outer',
        'tactile_proxy_right_inner', 'tactile_proxy_right_outer',
    )),
    ('robot', '机器人状态', ('robot_state',)),
)


def _capture_object_suffix(field: str) -> str:
    return ''.join(part.capitalize() for part in field.split('_'))


def build_simulation(self) -> QWidget:
    page = QWidget()
    page.setObjectName('simulationCollectionSegment')
    self.sim_collection_segment = page
    root = QVBoxLayout(page)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(12)

    title = QLabel('数据采集')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('启动完整的 Arena 环境后开始采集，数据保存为 HDF5 格式。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    root.addWidget(title)
    root.addWidget(subtitle)

    # ========== 卡片 1：就绪检查 ==========
    readiness_card = QFrame()
    readiness_card.setObjectName('singleEntrySessionCard')
    self.single_entry_session_card = readiness_card
    readiness_layout = QVBoxLayout(readiness_card)
    readiness_layout.setContentsMargins(12, 10, 12, 10)
    readiness_layout.setSpacing(5)
    readiness_title = QLabel('就绪检查')
    readiness_title.setObjectName('cardTitle')
    readiness_layout.addWidget(readiness_title)

    readiness_strip = QHBoxLayout()
    readiness_strip.setSpacing(8)
    self.collection_readiness_labels = {}
    for key, label_text in (
        ('robot', '机器人'),
        ('scene', '场景'),
        ('task', '任务'),
        ('sensor', '传感'),
        ('env', '环境'),
    ):
        cell = QFrame()
        cell.setObjectName(f'collectionConditionCard{key.title()}')
        cell_layout = QHBoxLayout(cell)
        cell_layout.setContentsMargins(10, 0, 10, 0)
        cell_layout.setSpacing(8)
        title_label = QLabel(label_text)
        state = QLabel('未就绪')
        state.setObjectName(f'collectionReadinessState_{key}')
        state.setProperty('state', 'unknown')
        state.setAlignment(Qt.AlignCenter)
        state.setMinimumHeight(24)
        state.setToolTip(label_text)
        cell_layout.addWidget(title_label)
        cell_layout.addStretch(1)
        cell_layout.addWidget(state)
        readiness_strip.addWidget(cell, 1)
        self.collection_readiness_labels[key] = state
    readiness_layout.addLayout(readiness_strip)

    self.collection_ready_summary = QLabel('待完成配置')
    self.collection_ready_summary.setObjectName('collectionReadySummary')
    readiness_layout.addWidget(self.collection_ready_summary)
    root.addWidget(readiness_card)

    # ========== 卡片 2：环境启动 ==========
    start_card = QFrame()
    start_card.setObjectName('singleEntrySessionControls')
    self.single_entry_session_controls = start_card
    start_layout = QVBoxLayout(start_card)
    start_layout.setContentsMargins(12, 10, 12, 10)
    start_layout.setSpacing(5)
    start_title = QLabel('环境启动')
    start_title.setObjectName('cardTitle')
    start_layout.addWidget(start_title)

    start_row = QHBoxLayout()
    start_row.setSpacing(10)
    start_row.addWidget(QLabel('遥操作方式'))
    self.single_entry_teleop_combo = QComboBox()
    self.single_entry_teleop_combo.setObjectName('singleEntryTeleopMode')
    self.single_entry_teleop_combo.addItem('VR / Pico', 'vr')
    self.single_entry_teleop_combo.addItem('GUI 键盘', 'keyboard')
    self.single_entry_teleop_combo.addItem('模拟 VR', 'simulated_vr')
    self.single_entry_teleop_combo.currentIndexChanged.connect(
        self._on_arena_vr_input_source_changed
    )
    self.single_entry_teleop_combo.currentIndexChanged.connect(
        lambda _index: self._refresh_simulation_task_buttons()
    )
    start_row.addWidget(self.single_entry_teleop_combo)

    # 遥操作开关复选框（从 simulation_mixin 创建，仿照 RViz 复选框）
    if hasattr(self, 'simulation_optional_teleop'):
        start_row.addWidget(self.simulation_optional_teleop)
        self.simulation_optional_teleop.toggled.connect(
            self._on_arena_vr_input_source_changed
        )

    # RViz 启动勾选（从 simulation_options_card 移过来）
    if hasattr(self, 'simulation_rviz_optional_check'):
        self.simulation_options_card.layout().removeWidget(self.simulation_rviz_optional_check)
        start_row.addWidget(self.simulation_rviz_optional_check)

    start_row.addStretch(1)

    self.btn_single_entry_session_start = self._button('启动仿真', 'primary')
    self.btn_single_entry_session_start.setObjectName('singleEntrySessionStartButton')
    self.btn_single_entry_session_start.clicked.connect(self._on_arena_start_all)
    start_row.addWidget(self.btn_single_entry_session_start)

    self.btn_single_entry_session_stop = self._button('关闭仿真', 'danger')
    self.btn_single_entry_session_stop.setObjectName('singleEntrySessionStopButton')
    self.btn_single_entry_session_stop.setEnabled(False)
    self.btn_single_entry_session_stop.clicked.connect(self._on_single_entry_session_stop)
    start_row.addWidget(self.btn_single_entry_session_stop)
    start_layout.addLayout(start_row)

    self.single_entry_session_status = _AutoHideStatusLabel()
    self.single_entry_session_status.setObjectName('singleEntrySessionStatus')
    self.single_entry_session_status.setWordWrap(True)
    self.single_entry_session_status.setVisible(False)
    start_layout.addWidget(self.single_entry_session_status)
    root.addWidget(start_card)

    # ========== 卡片 3：采集参数 ==========
    config_card = QFrame()
    config_card.setObjectName('collectionFrequencyCard')
    config_layout = QVBoxLayout(config_card)
    config_layout.setContentsMargins(12, 10, 12, 10)
    config_layout.setSpacing(5)
    config_title = QLabel('采集参数')
    config_title.setObjectName('cardTitle')
    config_layout.addWidget(config_title)

    form = QGridLayout()
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(4)

    # 第一行：数据集帧率 + 时钟同步
    form.addWidget(QLabel('数据集帧率'), 0, 0)
    self.collection_output_fps_combo = QComboBox()
    self.collection_output_fps_combo.setObjectName('collectionOutputFps')
    for profile in DATA_COLLECTION_PROFILES:
        self.collection_output_fps_combo.addItem(profile['label'], profile['id'])
    default_index = self.collection_output_fps_combo.findData('rate_30hz')
    if default_index >= 0:
        self.collection_output_fps_combo.setCurrentIndex(default_index)
    form.addWidget(self.collection_output_fps_combo, 0, 1)

    form.addWidget(QLabel('时钟同步'), 0, 2)
    self.collection_clock_sync_combo = QComboBox()
    self.collection_clock_sync_combo.setObjectName('collectionClockSync')
    self.collection_clock_sync_combo.addItem('自动同步', 'auto')
    self.collection_clock_sync_combo.addItem('系统时钟', 'system')
    self.collection_clock_sync_combo.addItem('ROS 2 时钟', 'ros2')
    self.collection_clock_sync_combo.addItem('仿真时钟', 'simulation')
    form.addWidget(self.collection_clock_sync_combo, 0, 3)

    # 第二行：采集格式 + 存放路径
    form.addWidget(QLabel('采集格式'), 1, 0)
    self.collection_format_combo = QComboBox()
    self.collection_format_combo.setObjectName('collectionFormat')
    self.collection_format_combo.addItem('LeRobot', 'lerobot')
    self.collection_format_combo.addItem('HDF5', 'hdf5')
    hdf5_index = self.collection_format_combo.findData('hdf5')
    if hdf5_index >= 0:
        self.collection_format_combo.setCurrentIndex(hdf5_index)
    form.addWidget(self.collection_format_combo, 1, 1)

    form.addWidget(QLabel('存放路径'), 1, 2)
    storage_row = QHBoxLayout()
    initial_storage_path = ''
    storage_targets = getattr(self, 'simulation_targets', None)
    storage_combo = getattr(self, 'simulation_target_combo', None)
    if storage_targets and storage_combo is not None:
        initial_storage_path = str(
            storage_targets.get(storage_combo.currentData(), {}).get(
                'arena_hdf5_root', ''
            )
            or ''
        )
    self.collection_storage_path_edit = QLineEdit(initial_storage_path)
    self.collection_storage_path_edit.setObjectName('collectionStoragePath')
    self.collection_storage_path_edit.setPlaceholderText('例如 /data/openflex/episodes')
    storage_row.addWidget(self.collection_storage_path_edit, 1)
    self.collection_storage_browse_button = self._button('浏览', 'secondary')
    self.collection_storage_browse_button.setObjectName('collectionStorageBrowseButton')
    storage_row.addWidget(self.collection_storage_browse_button)
    self.collection_storage_path_edit.setToolTip(
        '采集的原始 Episode 在仿真机器上的保存目录（本机 / 远程均可）'
    )
    self.collection_storage_path_edit.textChanged.connect(
        self._on_collection_storage_path_changed
    )
    self.collection_storage_path_edit.editingFinished.connect(
        self._on_collection_storage_path_edited
    )
    self.collection_storage_browse_button.clicked.connect(
        self._on_collection_storage_browse
    )
    form.addLayout(storage_row, 1, 3)

    # 第三行：采集集数 + 单集最大时长 + 休息最大时长
    form.addWidget(QLabel('采集集数'), 2, 0)
    self.collection_episodes_spin = QSpinBox()
    self.collection_episodes_spin.setObjectName('collectionEpisodes')
    self.collection_episodes_spin.setRange(1, 9999)
    self.collection_episodes_spin.setValue(1)
    self.collection_episodes_spin.setButtonSymbols(QAbstractSpinBox.PlusMinus)
    form.addWidget(self.collection_episodes_spin, 2, 1)

    form.addWidget(QLabel('单集最大时长 (s)'), 2, 2)
    self.collection_episode_duration_spin = QSpinBox()
    self.collection_episode_duration_spin.setObjectName('collectionEpisodeDuration')
    self.collection_episode_duration_spin.setRange(1, 3600)
    self.collection_episode_duration_spin.setValue(60)
    self.collection_episode_duration_spin.setButtonSymbols(QAbstractSpinBox.PlusMinus)
    form.addWidget(self.collection_episode_duration_spin, 2, 3)

    form.addWidget(QLabel('休息最大时长 (s)'), 3, 0)
    self.collection_rest_duration_spin = QSpinBox()
    self.collection_rest_duration_spin.setObjectName('collectionRestDuration')
    self.collection_rest_duration_spin.setRange(0, 3600)
    self.collection_rest_duration_spin.setValue(30)
    self.collection_rest_duration_spin.setButtonSymbols(QAbstractSpinBox.PlusMinus)
    form.addWidget(self.collection_rest_duration_spin, 3, 1)

    # 采集集数总回合
    form.addWidget(QLabel('采集集数总回合'), 4, 0)
    self.collection_total_rounds_spin = QSpinBox()
    self.collection_total_rounds_spin.setObjectName('collectionTotalRounds')
    self.collection_total_rounds_spin.setRange(1, 999999)
    self.collection_total_rounds_spin.setValue(1)
    self.collection_total_rounds_spin.setButtonSymbols(QAbstractSpinBox.PlusMinus)
    form.addWidget(self.collection_total_rounds_spin, 4, 1)

    # Rerun 开关
    self.collection_rerun_check = QCheckBox('启用 Rerun 诊断')
    self.collection_rerun_check.setObjectName('collectionRerun')
    self.collection_rerun_check.setChecked(False)
    form.addWidget(self.collection_rerun_check, 3, 2, 1, 2)

    config_layout.addLayout(form)
    self.collection_format_destination_hint = QLabel()
    self.collection_format_destination_hint.setObjectName('collectionFormatDestinationHint')
    self.collection_format_destination_hint.setWordWrap(True)
    self.collection_format_destination_hint.setStyleSheet('color: #6b7280;')
    config_layout.addWidget(self.collection_format_destination_hint)
    self.collection_format_combo.currentIndexChanged.connect(
        self._update_collection_format_destination
    )
    self.collection_storage_path_edit.textChanged.connect(
        self._update_collection_format_destination
    )
    if hasattr(self, 'sim_dataset_root_edit'):
        self.sim_dataset_root_edit.textChanged.connect(
            self._update_collection_format_destination
        )

    # 采集内容开关（从真机页搬过来的 source_specs）
    source_label = QLabel('采集内容')
    source_label.setObjectName('cardTitle')
    source_label.setStyleSheet('font-weight: 700; margin-top: 8px;')
    config_layout.addWidget(source_label)

    source_specs_dict = {
        **{key: label for key, label in _COLLECTION_SENSORS},
        'robot_state': '机器人状态',
    }
    source_grid = QGridLayout()
    source_grid.setHorizontalSpacing(10)
    source_grid.setVerticalSpacing(6)
    self.collection_sensor_checks = {}
    self.collection_sensor_status = {}

    for index, (group_key, group_title, keys) in enumerate(_SOURCE_GROUPS):
        group_row, group_column = divmod(index, 2)
        group = QFrame()
        group.setObjectName(f'collectionSourceGroup{group_key.title()}')
        group_layout = QVBoxLayout(group)
        group_layout.setContentsMargins(12, 10, 12, 8)
        group_layout.setSpacing(3)
        group_title_label = QLabel(group_title)
        group_title_label.setObjectName('collectionSourceGroupTitle')
        group_title_label.setStyleSheet('color: #2f80ed; font-weight: 700;')
        group_layout.addWidget(group_title_label)

        for key in keys:
            suffix = _capture_object_suffix(key)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            name = QLabel(source_specs_dict.get(key, key))
            name.setObjectName(f'collectionSourceLabel{suffix}')
            checkbox = QCheckBox()
            checkbox.setObjectName(f'collectionSource{suffix}')
            checkbox.setEnabled(False)
            status = QLabel('●')
            status.setObjectName(f'collectionSourceStatus{suffix}')
            status.setAlignment(Qt.AlignCenter)
            status.setStyleSheet('color: #9aa4b2;')
            status.setToolTip('未开启')

            if key == 'robot_state':
                checkbox.setChecked(True)
                checkbox.setToolTip('该输入由采集器固定写入')
                status.setStyleSheet('color: #2f80ed;')
                status.setToolTip('固定写入')
            else:
                self.collection_sensor_checks[key] = checkbox
                self.collection_sensor_status[key] = status

            row.addWidget(name, 1)
            row.addWidget(checkbox)
            row.addWidget(status)
            group_layout.addLayout(row)
        source_grid.addWidget(group, group_row, group_column)

    config_layout.addLayout(source_grid)
    root.addWidget(config_card)

    # ========== 卡片 4：采集状态与控制（抄真机页 controls_card）==========
    controls_card = QFrame()
    controls_card.setObjectName('collectionStatusCard')
    controls_layout = QVBoxLayout(controls_card)
    controls_layout.setContentsMargins(12, 10, 12, 10)
    controls_layout.setSpacing(5)
    controls_title = QLabel('采集状态')
    controls_title.setObjectName('cardTitle')
    controls_layout.addWidget(controls_title)

    # 条件状态条（复用真机页的结构）
    condition_strip = QHBoxLayout()
    condition_strip.setSpacing(8)
    self.collection_condition_labels = {}
    for key, label in (
        ('wholebody', '整机控制'),
        ('camera', '相机传感'),
        ('tactile', '触觉传感'),
        ('schema', '数据格式'),
    ):
        cell = QFrame()
        cell.setObjectName(f'collectionConditionCard{key.title()}')
        cell_layout = QHBoxLayout(cell)
        cell_layout.setContentsMargins(10, 0, 10, 0)
        cell_layout.setSpacing(8)
        title_label = QLabel(label)
        state = QLabel('●')
        state.setObjectName(f'collectionCondition{key.title()}')
        state.setProperty('state', 'unknown')
        state.setAlignment(Qt.AlignCenter)
        state.setMinimumHeight(24)
        state.setToolTip(label)
        cell_layout.addWidget(title_label)
        cell_layout.addStretch(1)
        cell_layout.addWidget(state)
        condition_strip.addWidget(cell, 1)
        self.collection_condition_labels[key] = state
    controls_layout.addLayout(condition_strip)

    self.collection_status_label = QLabel('尚未开始')
    self.collection_status_label.setObjectName('collectionStatus')
    controls_layout.addWidget(self.collection_status_label)

    self.collection_progress_label = QLabel()
    self.collection_progress_label.setObjectName('collectionProgress')
    controls_layout.addWidget(self.collection_progress_label)

    self.collection_progress_bar = QProgressBar()
    self.collection_progress_bar.setObjectName('collectionProgressBar')
    self.collection_progress_bar.setTextVisible(False)
    self.collection_progress_bar.setFixedHeight(7)
    controls_layout.addWidget(self.collection_progress_bar)

    # 开始/停止采集 + 全部关闭按钮
    actions = QHBoxLayout()
    self.btn_collection_start = self._button('开始采集', 'primary')
    self.btn_collection_start.setObjectName('collectionStartButton')
    self.btn_collection_start.setEnabled(False)
    self.btn_collection_start.setToolTip('环境启动后可开始采集')
    self.btn_collection_start.clicked.connect(self._on_arena_capture_start)

    self.btn_collection_stop = self._button('停止采集', 'danger')
    self.btn_collection_stop.setObjectName('collectionStopButton')
    self.btn_collection_stop.setEnabled(False)
    self.btn_collection_stop.clicked.connect(self._on_arena_capture_save)
    # NOTE: 停止采集 = 结束并保存当前 Episode（如需改为丢弃只换 handler 为 _on_arena_capture_discard）

    self.btn_shutdown_all = self._button('全部关闭', 'danger')
    self.btn_shutdown_all.setObjectName('shutdownAllButton')
    self.btn_shutdown_all.setToolTip('停止采集和 Arena 环境')
    self.btn_shutdown_all.clicked.connect(self._on_shutdown_all)

    actions.addWidget(self.btn_collection_start)
    actions.addWidget(self.btn_collection_stop)
    actions.addStretch(1)
    actions.addWidget(self.btn_shutdown_all)
    controls_layout.addLayout(actions)
    root.addWidget(controls_card)

    # 保留后端需要的控件别名（兼容性）
    self.single_entry_dataset_root_edit = self.collection_storage_path_edit
    self.single_entry_output_fps_combo = self.collection_output_fps_combo
    self.data_collection_subtitle = subtitle
    # 隐藏兼容载体：后端（Worker 轮询 / 配置持久化 / LeRobot 导出）仍读写这些
    # 字段与状态文本，但当前布局未提供对应控件；用不可见控件承载，界面无变化。
    self.single_entry_episode_status = QLabel('', page)
    self.single_entry_episode_status.setObjectName('singleEntryEpisodeStatus')
    self.single_entry_episode_status.setVisible(False)
    self.single_entry_dataset_id_edit = QLineEdit('', page)
    self.single_entry_dataset_id_edit.setObjectName('singleEntryDatasetId')
    self.single_entry_dataset_id_edit.setVisible(False)
    self.single_entry_dataset_id_edit.textChanged.connect(
        self._update_collection_format_destination
    )
    self.arena_export_repo_id_edit = QLineEdit('', page)
    self.arena_export_repo_id_edit.setObjectName('arenaExportRepoId')
    self.arena_export_repo_id_edit.setVisible(False)
    self.arena_export_status = QLabel('', page)
    self.arena_export_status.setObjectName('arenaExportStatus')
    self.arena_export_status.setVisible(False)
    self.arena_export_button = self._button('导出 LeRobot', 'secondary')
    self.arena_export_button.setObjectName('arenaExportLeRobotButton')
    self.arena_export_button.setVisible(False)
    self.arena_export_button.clicked.connect(
        lambda: self._on_arena_export_lerobot()
    )
    self.btn_single_entry_episode_export_retry = self._button('重试 LeRobot 导出', 'secondary')
    self.btn_single_entry_episode_export_retry.setObjectName('singleEntryEpisodeExportRetryButton')
    self.btn_single_entry_episode_export_retry.setVisible(False)
    self.btn_single_entry_episode_export_retry.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/episode/export')
    )
    self.btn_single_entry_episode_start = self._button('开始采集', 'primary')
    self.btn_single_entry_episode_start.setObjectName('singleEntryEpisodeStartButton')
    self.btn_single_entry_episode_start.setVisible(False)
    self.btn_single_entry_episode_start.clicked.connect(
        self._on_single_entry_episode_start
    )
    self.btn_single_entry_episode_save = self._button('保存并质检', 'secondary')
    self.btn_single_entry_episode_save.setObjectName('singleEntryEpisodeSaveButton')
    self.btn_single_entry_episode_save.setVisible(False)
    self.btn_single_entry_episode_save.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/episode/save')
    )
    self.btn_single_entry_episode_discard = self._button('丢弃 Episode', 'secondary')
    self.btn_single_entry_episode_discard.setObjectName('singleEntryEpisodeDiscardButton')
    self.btn_single_entry_episode_discard.setVisible(False)
    self.btn_single_entry_episode_discard.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/episode/discard')
    )
    self.btn_single_entry_environment_reset = self._button('环境复位', 'secondary')
    self.btn_single_entry_environment_reset.setObjectName('singleEntryEnvironmentResetButton')
    self.btn_single_entry_environment_reset.setVisible(False)
    self.btn_single_entry_environment_reset.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/environment/reset')
    )
    self._update_collection_format_destination()

    # 就绪检查定时器（从旧代码移过来）
    def _sync_collection_readiness():
        if self.runtime_mode != 'sim':
            return
        sensor_controls = {
            **self.sim_sensor_configuration_controls,
            **self.sim_tactile_controls,
        }
        for sensor_id, check in self.collection_sensor_checks.items():
            control = sensor_controls.get(sensor_id)
            enabled = bool(control and control['enabled'].isChecked())
            check.setChecked(enabled)
            self.collection_sensor_status[sensor_id].setStyleSheet(
                'color: #2f80ed;' if enabled else 'color: #9aa4b2;'
            )

        def _set_readiness(key, text, state):
            label = self.collection_readiness_labels[key]
            label.setText(text)
            label.setProperty('state', state)
            label.style().unpolish(label)
            label.style().polish(label)

        config_ready = True
        arena_panel = self.arena_control_panel
        for key, combo, label_text in (
            ('robot', None, '机器人'),
            ('scene', arena_panel.scene_combo, '场景'),
            ('task', arena_panel.task_combo, '任务'),
        ):
            if combo is None:
                _set_readiness(key, '由场景决定', 'ready')
            else:
                selected = bool(combo.currentData())
                config_ready = config_ready and selected
                _set_readiness(
                    key,
                    '已选择' if selected else '未选择',
                    'ready' if selected else 'missing',
                )

        enabled_count = sum(check.isChecked() for check in self.collection_sensor_checks.values())
        sensors_enabled = enabled_count > 0
        _set_readiness(
            'sensor',
            f'{enabled_count} 项开启' if sensors_enabled else '未开启',
            'ready' if sensors_enabled else 'missing',
        )

        env_ready = bool(self._isaaclab_session_ready)
        env_running = bool(getattr(self.isaaclab_worker_runner, 'is_running', False))
        if env_ready:
            _set_readiness('env', '已就绪', 'ready')
        elif env_running:
            _set_readiness('env', '启动中', 'unknown')
        else:
            _set_readiness('env', '未启动', 'missing')

        start_enabled = self.btn_single_entry_session_start.isEnabled()
        if env_ready:
            summary = '环境已就绪'
        elif env_running:
            summary = '启动中'
        elif config_ready and sensors_enabled and start_enabled:
            summary = '可以启动'
        else:
            summary = '待完成配置'
        self.collection_ready_summary.setText(summary)

    readiness_timer = QTimer(page)
    readiness_timer.setInterval(500)
    readiness_timer.timeout.connect(_sync_collection_readiness)
    readiness_timer.start()

    return page
