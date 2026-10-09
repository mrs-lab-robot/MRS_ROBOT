"""UI builder for the simulation capture segment (Isaac Lab worker entry)."""
from __future__ import annotations

from ..main_window import (
    DATA_COLLECTION_PROFILES,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFont,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTimer,
    QToolButton,
    QVBoxLayout,
    QWidget,
    Qt,
)



_CARD_TITLE_QSS = (
    'QGroupBox { font-size: 15px; font-weight: 700; margin-top: 8px; padding-top: 8px; }'
    ' QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; font-weight: 700; }'
)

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

_COLLECTION_CAPTURE_CONTENTS = (
    ('robot_state', '机器人状态'),
    *_COLLECTION_SENSORS,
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
    root = QVBoxLayout(page)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(12)

    title = QLabel('启动与采集')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel(
        '在此页面启动完整的 Arena 采集环境（包括场景、任务、传感器、VR 遥操作）。'
        '环境启动后开始数据采集，Episode 先保存为原始 HDF5，通过质量检查后再导出 LeRobot。'
    )
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    self.data_collection_subtitle = subtitle
    root.addWidget(title)
    root.addWidget(subtitle)
    self.active_scene_task_label = QLabel('当前环境/任务：未加载')
    self.active_scene_task_label.setObjectName('activeSceneTaskLabel')
    self.active_scene_task_label.setWordWrap(True)
    root.addWidget(self.active_scene_task_label)

    readiness_card = QGroupBox('就绪检查')
    readiness_card.setObjectName('singleEntrySessionCard')
    readiness_card.setProperty('card', True)
    readiness_card.setStyleSheet(_CARD_TITLE_QSS)
    self.single_entry_session_card = readiness_card
    readiness_layout = QHBoxLayout(readiness_card)
    readiness_layout.setSpacing(18)
    self.collection_readiness_labels = {}
    for key, label_text in (
        ('robot', '机器人'),
        ('scene', '场景'),
        ('task', '任务'),
        ('sensor', '传感'),
        ('env', '环境'),
    ):
        cell = QVBoxLayout()
        cell.setSpacing(2)
        name_label = QLabel(label_text)
        name_label.setObjectName(f'collectionReadinessName_{key}')
        state_label = QLabel('未就绪')
        state_label.setObjectName(f'collectionReadinessState_{key}')
        state_label.setProperty('state', 'unknown')
        cell.addWidget(name_label)
        cell.addWidget(state_label)
        readiness_layout.addLayout(cell, 1)
        self.collection_readiness_labels[key] = state_label
    self.collection_ready_summary = QLabel('待完成配置')
    self.collection_ready_summary.setObjectName('collectionReadySummary')
    readiness_layout.addWidget(self.collection_ready_summary, 0, Qt.AlignVCenter)
    root.addWidget(readiness_card)
    session_controls = QFrame()
    session_controls.setObjectName('singleEntrySessionControls')
    self.single_entry_session_controls = session_controls
    session_controls_layout = QVBoxLayout(session_controls)
    session_controls_layout.setContentsMargins(0, 0, 0, 0)
    session_controls_layout.setSpacing(14)

    start_card = QGroupBox('启动')
    start_card.setObjectName('collectionStartCard')
    start_card.setProperty('card', True)
    start_card.setStyleSheet(_CARD_TITLE_QSS)
    start_layout = QVBoxLayout(start_card)
    start_layout.setSpacing(10)
    start_row = QHBoxLayout()
    start_row.setSpacing(10)
    start_row.addWidget(QLabel('遥操作'))
    self.single_entry_teleop_combo = QComboBox()
    self.single_entry_teleop_combo.setObjectName('singleEntryTeleopMode')
    self.single_entry_teleop_combo.addItem('VR / Pico', 'vr')
    self.single_entry_teleop_combo.addItem('GUI 键盘', 'keyboard')
    self.single_entry_teleop_combo.addItem('模拟 VR（仅诊断）', 'simulated_vr')
    self.single_entry_teleop_combo.view().setRowHidden(
        self.single_entry_teleop_combo.findData('simulated_vr'), True
    )
    self.single_entry_teleop_combo.currentIndexChanged.connect(
        lambda _index: self._refresh_simulation_task_buttons()
    )
    start_row.addWidget(self.single_entry_teleop_combo)
    self.simulation_options_card.layout().removeWidget(self.simulation_rviz_optional_check)
    start_row.addWidget(self.simulation_rviz_optional_check)
    start_row.addStretch(1)
    self.btn_single_entry_session_start = self._button('启动采集环境', 'primary')
    self.btn_single_entry_session_start.setObjectName('singleEntrySessionStartButton')
    self.btn_single_entry_session_start.clicked.connect(
        self._on_arena_start_all
    )
    start_row.addWidget(self.btn_single_entry_session_start)
    self.btn_single_entry_session_stop = self._button('停止环境', 'danger')
    self.btn_single_entry_session_stop.setObjectName('singleEntrySessionStopButton')
    self.btn_single_entry_session_stop.setEnabled(False)
    self.btn_single_entry_session_stop.clicked.connect(
        self._on_single_entry_session_stop
    )
    start_row.addWidget(self.btn_single_entry_session_stop)
    start_layout.addLayout(start_row)
    self.single_entry_session_status = QLabel('未启动 · 请先完成仿真配置检查')
    self.single_entry_session_status.setObjectName('singleEntrySessionStatus')
    self.single_entry_session_status.setWordWrap(True)
    start_layout.addWidget(self.single_entry_session_status)
    session_controls_layout.addWidget(start_card)

    config_container = QFrame()
    config_container.setObjectName('collectionConfig')
    config_container.setProperty('card', True)
    config_layout = QVBoxLayout(config_container)
    config_layout.setContentsMargins(0, 0, 0, 0)
    config_layout.setSpacing(12)

    frequency_card = QFrame()
    frequency_card.setObjectName('collectionFrequencyCard')
    frequency_layout = QVBoxLayout(frequency_card)
    frequency_layout.setContentsMargins(12, 10, 12, 10)
    frequency_layout.setSpacing(5)
    frequency_title = QLabel('采集频率')
    frequency_title.setObjectName('cardTitle')
    frequency_layout.addWidget(frequency_title)
    profile_row = QHBoxLayout()
    profile_row.addWidget(QLabel('数据集帧率'))
    self.collection_output_fps_combo = QComboBox()
    self.collection_output_fps_combo.setObjectName('collectionOutputFps')
    for profile in DATA_COLLECTION_PROFILES:
        self.collection_output_fps_combo.addItem(profile['label'], profile['id'])
    default_index = self.collection_output_fps_combo.findData('rate_30hz')
    if default_index >= 0:
        self.collection_output_fps_combo.setCurrentIndex(default_index)
    profile_row.addWidget(self.collection_output_fps_combo, 1)
    frequency_layout.addLayout(profile_row)

    # 添加采集回合数配置（从任务配置页面移过来）
    episodes_row = QHBoxLayout()
    episodes_row.addWidget(QLabel('采集回合数'))
    self.collection_episodes_count_spin = self.arena_control_panel.episode_count_spin
    episodes_row.addWidget(self.collection_episodes_count_spin)
    episodes_row.addStretch(1)
    frequency_layout.addLayout(episodes_row)

    # 添加相机采集配置
    camera_enable_row = QHBoxLayout()
    self.collection_camera_enable_check = self.arena_control_panel.camera_stream_check
    camera_enable_row.addWidget(self.collection_camera_enable_check)
    camera_enable_row.addStretch(1)
    frequency_layout.addLayout(camera_enable_row)

    camera_hz_row = QHBoxLayout()
    camera_hz_row.addWidget(QLabel('相机采集频率（Hz）'))
    self.collection_camera_hz_spin = self.arena_control_panel.camera_stream_hz_spin
    camera_hz_row.addWidget(self.collection_camera_hz_spin)
    camera_hz_row.addStretch(1)
    frequency_layout.addLayout(camera_hz_row)

    config_layout.addWidget(frequency_card)

    sources_card = QFrame()
    sources_card.setObjectName('collectionSourcesCard')
    sources_layout = QVBoxLayout(sources_card)
    sources_layout.setContentsMargins(12, 10, 12, 10)
    sources_layout.setSpacing(5)
    sources_title = QLabel('采集配置')
    sources_title.setObjectName('cardTitle')
    sources_layout.addWidget(sources_title)
    sources_copy = QLabel('来源开关在「传感配置」页设置，此处只读显示；机器人状态固定写入。')
    sources_copy.setObjectName('cardCopy')
    sources_copy.setWordWrap(True)
    sources_layout.addWidget(sources_copy)
    source_labels = dict(_COLLECTION_CAPTURE_CONTENTS)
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
            name = QLabel(source_labels[key])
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
    sources_layout.addLayout(source_grid)
    config_layout.addWidget(sources_card)

    save_card = QFrame()
    save_card.setObjectName('collectionSaveCard')
    save_layout = QVBoxLayout(save_card)
    save_layout.setContentsMargins(12, 10, 12, 10)
    save_layout.setSpacing(5)
    save_title = QLabel('保存参数')
    save_title.setObjectName('cardTitle')
    save_layout.addWidget(save_title)
    form = QGridLayout()
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(4)
    form.addWidget(QLabel('时钟同步'), 0, 0)
    self.collection_clock_sync_combo = QComboBox()
    self.collection_clock_sync_combo.setObjectName('collectionClockSync')
    self.collection_clock_sync_combo.addItem('自动同步', 'auto')
    self.collection_clock_sync_combo.addItem('系统时钟', 'system')
    self.collection_clock_sync_combo.addItem('ROS 2 时钟', 'ros2')
    self.collection_clock_sync_combo.addItem('仿真时钟', 'simulation')
    form.addWidget(self.collection_clock_sync_combo, 0, 1)

    form.addWidget(QLabel('采集格式'), 0, 2)
    self.collection_format_combo = QComboBox()
    self.collection_format_combo.setObjectName('collectionFormat')
    self.collection_format_combo.addItem('LeRobot', 'lerobot')
    self.collection_format_combo.addItem('HDF5', 'hdf5')
    hdf5_index = self.collection_format_combo.findData('hdf5')
    if hdf5_index >= 0:
        self.collection_format_combo.setCurrentIndex(hdf5_index)
    form.addWidget(self.collection_format_combo, 0, 3)

    def _capture_spinbox(object_name, minimum, maximum, value):
        spin = QSpinBox()
        spin.setObjectName(object_name)
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        spin.setButtonSymbols(QAbstractSpinBox.PlusMinus)
        return spin

    form.addWidget(QLabel('采集集数'), 1, 0)
    self.collection_episodes_spin = _capture_spinbox(
        'collectionEpisodes', 1, 9999, 1
    )
    form.addWidget(self.collection_episodes_spin, 1, 1)

    form.addWidget(QLabel('单集最大时长 (s)'), 1, 2)
    self.collection_episode_duration_spin = _capture_spinbox(
        'collectionEpisodeDuration', 1, 3600, 60
    )
    form.addWidget(self.collection_episode_duration_spin, 1, 3)

    form.addWidget(QLabel('休息最大时长 (s)'), 2, 0)
    self.collection_rest_duration_spin = _capture_spinbox(
        'collectionRestDuration', 0, 3600, 30
    )
    form.addWidget(self.collection_rest_duration_spin, 2, 1)

    form.addWidget(QLabel('采集集数总回合'), 2, 2)
    self.collection_total_rounds_spin = _capture_spinbox(
        'collectionTotalRounds', 1, 999999, 1
    )
    form.addWidget(self.collection_total_rounds_spin, 2, 3)

    form.addWidget(QLabel('存放路径'), 3, 0)
    storage_path_row = QHBoxLayout()
    self.collection_storage_path_edit = QLineEdit(
        getattr(self, 'sim_dataset_root_value', '')
    )
    self.collection_storage_path_edit.setObjectName('collectionStoragePath')
    self.collection_storage_path_edit.setPlaceholderText(
        '例如 /data/openflex/episodes'
    )
    storage_path_row.addWidget(self.collection_storage_path_edit, 1)
    self.collection_storage_browse_button = self._button('浏览', 'secondary')
    self.collection_storage_browse_button.setObjectName(
        'collectionStorageBrowseButton'
    )
    storage_path_row.addWidget(self.collection_storage_browse_button)
    form.addLayout(storage_path_row, 3, 1, 1, 3)

    self.collection_rerun_check = QCheckBox('启用 Rerun 诊断')
    self.collection_rerun_check.setObjectName('collectionRerun')
    self.collection_rerun_check.setChecked(False)
    form.addWidget(self.collection_rerun_check, 4, 0, 1, 2)
    save_layout.addLayout(form)
    config_layout.addWidget(save_card)

    status_card = QFrame()
    status_card.setObjectName('collectionStatusCard')
    status_layout = QVBoxLayout(status_card)
    status_layout.setContentsMargins(12, 10, 12, 10)
    status_layout.setSpacing(5)
    status_title = QLabel('采集状态')
    status_title.setObjectName('cardTitle')
    status_layout.addWidget(status_title)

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
    status_layout.addLayout(condition_strip)

    self.collection_status_label = QLabel('尚未开始')
    self.collection_status_label.setObjectName('collectionStatus')
    status_layout.addWidget(self.collection_status_label)
    self.collection_progress_label = QLabel()
    self.collection_progress_label.setObjectName('collectionProgress')
    status_layout.addWidget(self.collection_progress_label)
    self.collection_progress_bar = QProgressBar()
    self.collection_progress_bar.setObjectName('collectionProgressBar')
    self.collection_progress_bar.setTextVisible(False)
    self.collection_progress_bar.setFixedHeight(7)
    status_layout.addWidget(self.collection_progress_bar)

    status_actions = QHBoxLayout()
    self.btn_collection_start = self._button('开始采集', 'primary')
    self.btn_collection_start.setObjectName('collectionStartButton')
    self.btn_collection_start.setEnabled(False)
    self.btn_collection_start.setToolTip('仿真采集后端尚未接入，当前仅为界面预览')
    self.btn_collection_stop = self._button('停止采集', 'danger')
    self.btn_collection_stop.setObjectName('collectionStopButton')
    self.btn_collection_stop.setEnabled(False)
    status_actions.addWidget(self.btn_collection_start)
    status_actions.addWidget(self.btn_collection_stop)
    status_actions.addStretch(1)
    status_layout.addLayout(status_actions)
    config_layout.addWidget(status_card)

    session_controls_layout.addWidget(config_container)

    legacy_card = QFrame()
    legacy_card.setObjectName('singleEntryLegacyCard')
    capture_layout = QVBoxLayout(legacy_card)
    capture_layout.setContentsMargins(0, 0, 0, 0)
    capture_layout.setSpacing(10)

    capture_config_card = QFrame()
    capture_config_card.setObjectName('singleEntryCaptureConfigCard')
    self.single_entry_capture_config_card = capture_config_card
    capture_config_layout = QGridLayout(capture_config_card)
    capture_config_layout.setContentsMargins(12, 8, 12, 8)
    capture_config_layout.setHorizontalSpacing(10)
    capture_config_layout.setVerticalSpacing(6)
    capture_config_layout.addWidget(QLabel('原始 HDF5 根目录'), 0, 0)
    self.single_entry_episode_root_path = QLabel('未配置')
    self.single_entry_episode_root_path.setObjectName('singleEntryEpisodeRootPath')
    self.single_entry_episode_root_path.setWordWrap(True)
    self.single_entry_episode_root_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    capture_config_layout.addWidget(self.single_entry_episode_root_path, 0, 1, 1, 3)

    capture_config_layout.addWidget(QLabel('LeRobot 数据集 ID'), 1, 0)
    self.single_entry_dataset_id_edit = QLineEdit('openflex_sim/navigation_v1')
    self.single_entry_dataset_id_edit.setObjectName('singleEntryDatasetId')
    self.single_entry_dataset_id_edit.setPlaceholderText('例如 openflex_sim/navigation_to_goal')
    self.single_entry_dataset_id_edit.setProperty('autoDatasetId', True)
    self.single_entry_dataset_id_edit.textChanged.connect(
        self._on_single_entry_dataset_id_changed
    )
    self.single_entry_dataset_id_edit.editingFinished.connect(
        self._on_single_entry_dataset_id_edited
    )
    capture_config_layout.addWidget(self.single_entry_dataset_id_edit, 1, 1)

    capture_config_layout.addWidget(QLabel('导出 FPS'), 1, 2)
    self.single_entry_output_fps_combo = QComboBox()
    self.single_entry_output_fps_combo.setObjectName('singleEntryOutputFps')
    for profile in DATA_COLLECTION_PROFILES:
        self.single_entry_output_fps_combo.addItem(profile['label'], profile['id'])
    default_fps_index = self.single_entry_output_fps_combo.findData('rate_30hz')
    if default_fps_index >= 0:
        self.single_entry_output_fps_combo.setCurrentIndex(default_fps_index)
    self.single_entry_output_fps_combo.currentIndexChanged.connect(
        lambda _index: self._on_simulation_config_changed()
    )
    capture_config_layout.addWidget(self.single_entry_output_fps_combo, 1, 3)

    capture_config_layout.addWidget(QLabel('LeRobot 根目录'), 2, 0)
    self.single_entry_dataset_root_edit = QLineEdit(
        getattr(self, 'sim_dataset_root_value', '')
    )
    self.single_entry_dataset_root_edit.setObjectName('singleEntryDatasetRoot')
    self.single_entry_dataset_root_edit.setPlaceholderText(
        '目标机器上的绝对路径，例如 /data/lerobot'
    )
    self.single_entry_dataset_root_edit.textChanged.connect(
        self._on_single_entry_dataset_root_changed
    )
    self.single_entry_dataset_root_edit.editingFinished.connect(
        self._on_simulation_dataset_root_edited
    )
    capture_config_layout.addWidget(self.single_entry_dataset_root_edit, 2, 1, 1, 3)

    self.single_entry_output_preview = QLabel('LeRobot 输出目录待配置')
    self.single_entry_output_preview.setObjectName('singleEntryOutputPreview')
    self.single_entry_output_preview.setWordWrap(True)
    capture_config_layout.addWidget(self.single_entry_output_preview, 3, 0, 1, 4)
    capture_layout.addWidget(capture_config_card)
    episode_action_row = QHBoxLayout()
    self.btn_single_entry_episode_start = self._button('开始采集', 'primary')
    self.btn_single_entry_episode_start.setObjectName('singleEntryEpisodeStartButton')
    self.btn_single_entry_episode_save = self._button('保存并质检', 'secondary')
    self.btn_single_entry_episode_save.setObjectName('singleEntryEpisodeSaveButton')
    self.btn_single_entry_episode_export_retry = self._button('重试 LeRobot 导出', 'secondary')
    self.btn_single_entry_episode_export_retry.setObjectName('singleEntryEpisodeExportRetryButton')
    self.btn_single_entry_episode_discard = self._button('丢弃 Episode', 'secondary')
    self.btn_single_entry_episode_discard.setObjectName('singleEntryEpisodeDiscardButton')
    self.btn_single_entry_environment_reset = self._button('环境复位', 'secondary')
    self.btn_single_entry_environment_reset.setObjectName('singleEntryEnvironmentResetButton')
    for button in (
        self.btn_single_entry_episode_start,
        self.btn_single_entry_episode_save,
        self.btn_single_entry_episode_export_retry,
        self.btn_single_entry_episode_discard,
        self.btn_single_entry_environment_reset,
    ):
        button.setEnabled(False)
        episode_action_row.addWidget(button)
    self.btn_single_entry_episode_start.clicked.connect(
        self._on_single_entry_episode_start
    )
    self.btn_single_entry_episode_save.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/episode/save')
    )
    self.btn_single_entry_episode_export_retry.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/episode/export')
    )
    self.btn_single_entry_episode_discard.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/episode/discard')
    )
    self.btn_single_entry_environment_reset.clicked.connect(
        lambda: self._post_isaaclab_worker_command('/api/v1/environment/reset')
    )
    capture_layout.addLayout(episode_action_row)
    self.single_entry_episode_status = QLabel(
        '环境就绪后可开始采集；配置与输入源会随会话冻结。'
    )
    self.single_entry_episode_status.setObjectName('singleEntryEpisodeStatus')
    self.single_entry_episode_status.setWordWrap(True)
    capture_layout.addWidget(self.single_entry_episode_status)
    session_controls_layout.addWidget(legacy_card)
    legacy_card.setVisible(False)
    root.addWidget(session_controls)

    self.arena_debug_tools_toggle = QToolButton()
    self.arena_debug_tools_toggle.setObjectName('arenaDebugToolsToggle')
    self.arena_debug_tools_toggle.setText('Arena 采集工具')
    self.arena_debug_tools_toggle.setCheckable(True)
    self.arena_debug_tools_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    self.arena_debug_tools_toggle.setArrowType(Qt.RightArrow)
    self.arena_debug_tools_toggle.setVisible(False)
    self.arena_debug_tools_toggle.toggled.connect(self._on_arena_debug_tools_toggled)
    root.addWidget(self.arena_debug_tools_toggle)
    self.arena_debug_tools_warning = QLabel(
        'Arena Episode 保存为原始 HDF5，可在完成质量检查后导出为 LeRobot 数据集。'
    )
    self.arena_debug_tools_warning.setObjectName('arenaDebugToolsWarning')
    self.arena_debug_tools_warning.setWordWrap(True)
    self.arena_debug_tools_warning.setVisible(False)
    root.addWidget(self.arena_debug_tools_warning)

    arena_capture_card = QGroupBox('Arena Episode 数据采集')
    arena_capture_card.setObjectName('arenaCaptureCard')
    self.arena_capture_card = arena_capture_card
    self.arena_capture_card.setVisible(False)
    arena_capture_layout = QVBoxLayout(arena_capture_card)
    arena_capture_hint = QLabel(
        '使用当前选择的 OpenFlex/Arena 任务、随机种子、相机和输入源采集正式原始 Episode。'
    )
    arena_capture_hint.setWordWrap(True)
    arena_capture_layout.addWidget(arena_capture_hint)
    arena_input_row = QHBoxLayout()
    arena_input_row.addWidget(QLabel('VR 输入'))
    self.arena_capture_vr_input_combo = QComboBox()
    self.arena_capture_vr_input_combo.setObjectName('arenaCaptureVrInputSource')
    self.arena_capture_vr_input_combo.addItem('模拟 VR（无需头显）', 'simulated')
    self.arena_capture_vr_input_combo.addItem('真实 Pico（需启动 VR-UDP 控制桥）', 'external')
    self.arena_capture_vr_input_combo.currentIndexChanged.connect(
        self._on_arena_vr_input_source_changed
    )
    self._on_arena_vr_input_source_changed(self.arena_capture_vr_input_combo.currentIndex())
    arena_input_row.addWidget(self.arena_capture_vr_input_combo, 1)
    self.arena_capture_status = QLabel('等待 Arena Kit 启动并连接本机控制接口。')
    self.arena_capture_status.setObjectName('arenaCaptureStatus')
    self.arena_capture_status.setWordWrap(True)
    arena_capture_layout.addLayout(arena_input_row)
    arena_capture_layout.addWidget(self.arena_capture_status)

    arena_capture_actions = QHBoxLayout()
    self.arena_capture_start_button = QPushButton('开始采集')
    self.arena_capture_start_button.setObjectName('arenaCaptureStartButton')
    self.arena_capture_start_button.setEnabled(False)
    self.arena_capture_start_button.clicked.connect(self._on_arena_capture_start)
    self.arena_capture_save_button = QPushButton('保存 Episode')
    self.arena_capture_save_button.setObjectName('arenaCaptureSaveButton')
    self.arena_capture_save_button.setEnabled(False)
    self.arena_capture_save_button.clicked.connect(self._on_arena_capture_save)
    self.arena_capture_discard_button = QPushButton('丢弃 Episode')
    self.arena_capture_discard_button.setObjectName('arenaCaptureDiscardButton')
    self.arena_capture_discard_button.setEnabled(False)
    self.arena_capture_discard_button.clicked.connect(self._on_arena_capture_discard)
    for button in (
        self.arena_capture_start_button,
        self.arena_capture_save_button,
        self.arena_capture_discard_button,
    ):
        arena_capture_actions.addWidget(button)
    arena_capture_layout.addLayout(arena_capture_actions)

    self.arena_last_episode_path = QLabel('尚无已保存的 HDF5 Episode')
    self.arena_last_episode_path.setObjectName('arenaLastEpisodePath')
    self.arena_last_episode_path.setWordWrap(True)
    self.arena_last_episode_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    arena_capture_layout.addWidget(self.arena_last_episode_path)

    export_row = QGridLayout()
    export_row.addWidget(QLabel('LeRobot 数据集 ID'), 0, 0)
    self.arena_export_repo_id_edit = QLineEdit()
    self.arena_export_repo_id_edit.setObjectName('arenaExportRepoId')
    self.arena_export_repo_id_edit.setPlaceholderText('例如 openflex/arena_pick_cube_001')
    export_row.addWidget(self.arena_export_repo_id_edit, 0, 1, 1, 2)
    export_row.addWidget(QLabel('导出频率'), 1, 0)
    self.arena_export_fps_combo = QComboBox()
    self.arena_export_fps_combo.setObjectName('arenaExportFps')
    for label, fps in (('10 Hz', 10), ('15 Hz', 15), ('30 Hz', 30)):
        self.arena_export_fps_combo.addItem(label, fps)
    export_row.addWidget(self.arena_export_fps_combo, 1, 1)
    self.arena_export_button = QPushButton('导出为 LeRobot')
    self.arena_export_button.setObjectName('arenaExportLeRobotButton')
    self.arena_export_button.setEnabled(False)
    self.arena_export_button.clicked.connect(self._on_arena_export_lerobot)
    export_row.addWidget(self.arena_export_button, 1, 2)
    arena_capture_layout.addLayout(export_row)
    self.arena_export_status = QLabel('保存 HDF5 Episode 后可在此导出。')
    self.arena_export_status.setObjectName('arenaExportStatus')
    self.arena_export_status.setWordWrap(True)
    arena_capture_layout.addWidget(self.arena_export_status)
    root.addWidget(arena_capture_card)

    self.simulation_vr_input_card = QFrame()
    self.simulation_vr_input_card.setObjectName('simulationVrInputCard')
    simulated_vr_layout = QVBoxLayout(self.simulation_vr_input_card)
    simulated_vr_layout.setContentsMargins(12, 10, 12, 10)
    simulated_vr_layout.setSpacing(6)
    simulated_vr_title = QLabel('仿真 VR 输入')
    simulated_vr_title.setObjectName('simulationVrInputTitle')
    simulated_vr_layout.addWidget(simulated_vr_title)
    simulated_vr_row = QHBoxLayout()
    simulated_vr_row.addWidget(QLabel('输入来源'))
    self.simulation_vr_input_source_combo = QComboBox()
    self.simulation_vr_input_source_combo.setObjectName('simulationVrInputSource')
    self.simulation_vr_input_source_combo.addItem('模拟 VR（自动生成控制动作，无需头显）', 'simulated')
    self.simulation_vr_input_source_combo.addItem('真实 Pico VR（UDP 5100）', 'external')
    self.simulation_vr_input_source_combo.currentIndexChanged.connect(
        self._on_simulation_vr_input_source_changed
    )
    simulated_vr_row.addWidget(self.simulation_vr_input_source_combo, 1)
    self.btn_data_simulation_vr_stop = self._button('停止 VR 输入', 'secondary')
    self.btn_data_simulation_vr_stop.setObjectName('dataSimulationVrStopButton')
    self.btn_data_simulation_vr_stop.setEnabled(False)
    self.btn_data_simulation_vr_stop.clicked.connect(self._on_simulation_vr_stop)
    simulated_vr_row.addWidget(self.btn_data_simulation_vr_stop)
    simulated_vr_layout.addLayout(simulated_vr_row)
    self.simulation_vr_input_status = QLabel(
        '模拟 VR 会在点击“开始采集”时自动启动，并使用 Isaac Sim 的原有 VR 控制节点。'
    )
    self.simulation_vr_input_status.setObjectName('simulationVrInputStatus')
    self.simulation_vr_input_status.setWordWrap(True)
    simulated_vr_layout.addWidget(self.simulation_vr_input_status)
    root.addWidget(self.simulation_vr_input_card)

    def _set_readiness(key, text, state):
        label = self.collection_readiness_labels[key]
        label.setText(text)
        label.setProperty('state', state)
        label.style().unpolish(label)
        label.style().polish(label)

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
        config_ready = True
        # 从 Arena 控件读取场景/任务选择状态
        arena_panel = self.arena_control_panel
        for key, combo, label_text in (
            ('robot', None, '机器人'),  # Arena 没有独立机器人选择，机器人由场景决定
            ('scene', arena_panel.scene_combo, '场景'),
            ('task', arena_panel.task_combo, '任务'),
        ):
            if combo is None:
                # 机器人项：Arena 模式下场景选择隐含机器人，始终标记为已就绪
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
