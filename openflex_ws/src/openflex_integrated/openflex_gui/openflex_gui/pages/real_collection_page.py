"""UI builder for the real-hardware data-collection segment."""
from __future__ import annotations

from ..main_window import (
    DATA_COLLECTION_PROFILES,
    COLLECTION_MODES,
    _COLLECTION_MODE_HINT,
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
    QToolButton,
    QVBoxLayout,
    QWidget,
    Qt,
    _CAMERA_CONFIG,
    _WORKSPACE_DIR,
    os
)


def build_real(self) -> QWidget:
    segment = QWidget()
    segment.setObjectName('realCollectionSegment')
    root = QVBoxLayout(segment)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(12)

    title = QLabel('数据采集')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('配置要保存的数据，系统自动检查状态后开始录制。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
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

    mode_row = QHBoxLayout()
    mode_label = QLabel('采集模式')
    self.combo_data_mode = QComboBox()
    self.combo_data_mode.setObjectName('dataCollectionMode')
    for mode_id, mode_text in COLLECTION_MODES:
        self.combo_data_mode.addItem(mode_text, mode_id)
    self.combo_data_mode.setCurrentIndex(
        self.combo_data_mode.findData('chassis_lio')
    )
    self.combo_data_mode.setToolTip(_COLLECTION_MODE_HINT)
    self.combo_data_mode.currentIndexChanged.connect(
        lambda _index: self._on_data_collection_mode_changed(
            self.combo_data_mode.currentData()
        )
    )
    mode_row.addWidget(mode_label)
    mode_row.addWidget(self.combo_data_mode, 1)
    frequency_layout.addLayout(mode_row)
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
    self.edit_data_repo = QLineEdit('')
    self.edit_data_repo.setObjectName('dataRepoId')
    self.edit_data_repo.setPlaceholderText('例如：组织名/数据集名称')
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

    self.sim_dataset_root_label = QLabel('仿真主机数据集根目录')
    self.sim_dataset_root_label.setObjectName('simulationDatasetRootLabel')
    self.sim_dataset_root_edit = QLineEdit(
        getattr(self, 'sim_dataset_root_value', '')
    )
    self.sim_dataset_root_edit.setObjectName('simulationDatasetRoot')
    self.sim_dataset_root_edit.setPlaceholderText(
        '目标机器上的绝对路径，例如 /data/lerobot'
    )
    self.sim_dataset_root_edit.textChanged.connect(self._update_data_output_preview)
    self.sim_dataset_root_edit.textChanged.connect(
        self._on_legacy_simulation_dataset_root_changed
    )
    self.sim_dataset_root_edit.editingFinished.connect(
        self._on_simulation_dataset_root_edited
    )
    form.addWidget(self.sim_dataset_root_label, 5, 0)
    form.addWidget(self.sim_dataset_root_edit, 5, 1, 1, 3)

    self.data_output_preview = QLabel()
    self.data_output_preview.setObjectName('dataOutputPreview')
    self.data_output_preview.setWordWrap(True)
    form.addWidget(self.data_output_preview, 6, 0, 1, 4)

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
        self.sim_dataset_root_label, self.sim_dataset_root_edit,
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
    form.addWidget(self.sim_dataset_root_label, 4, 0)
    form.addWidget(self.sim_dataset_root_edit, 4, 1, 1, 3)
    form.addWidget(self.data_output_preview, 5, 0, 1, 4)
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
    self.chk_data_display = QCheckBox('显示桌面 Rerun 预览（额外开销）')
    self.chk_data_display.setObjectName('dataDisplayPreview')
    self.chk_data_display.setChecked(False)
    self.chk_data_display.setToolTip('VR 图传不受此选项影响；高分辨率采集建议关闭，避免重复传输和渲染图像。')
    save_layout.addWidget(self.chk_data_display)
    config_layout.addWidget(save_card)
    root.addWidget(config_container)

    controls_card = QFrame()
    controls_card.setObjectName('dataCollectionControls')
    self.data_collection_controls_card = controls_card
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
    self.btn_data_collection_stop = self._button('停止采集', 'danger')
    self.btn_data_collection_stop.setObjectName('dataCollectionStopButton')
    self.btn_data_collection_stop.setEnabled(False)
    self.btn_data_collection_stop.clicked.connect(self._on_stop_data_collection)
    self.btn_shutdown_all = self._button('全部关闭', 'danger')
    self.btn_shutdown_all.setObjectName('shutdownAllButton')
    self.btn_shutdown_all.setToolTip('仅停止采集进程及其子任务；传感器、整机控制、VR 和图传保持当前状态')
    self.btn_shutdown_all.clicked.connect(self._on_shutdown_all)
    self._update_data_collection_close_button()
    actions.addWidget(self.btn_data_collection_start)
    actions.addWidget(self.btn_data_collection_stop)
    actions.addStretch(1)
    actions.addWidget(self.btn_shutdown_all)
    controls_layout.addLayout(actions)

    root.addWidget(controls_card)

    self.chk_data_camera = self.data_source_controls['camera_head']['checkbox']
    self.chk_data_lidar = self.data_source_controls['lidar']['checkbox']
    self.chk_data_fast_lio = self.data_source_controls['fast_lio']['checkbox']
    self.chk_data_tactile = self.data_source_controls['tactile_l_l_inner']['checkbox']
    self.chk_data_fast_lio.toggled.connect(self._on_fast_lio_toggled)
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

    return segment
