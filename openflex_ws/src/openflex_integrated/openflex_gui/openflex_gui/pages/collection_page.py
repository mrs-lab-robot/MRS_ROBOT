"""UI builder for one OpenFleX control-center page."""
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
    QToolButton,
    QVBoxLayout,
    QWidget,
    Qt,
    _CAMERA_CONFIG,
    _WORKSPACE_DIR,
    os
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('dataCollectionPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(12)

    title = QLabel('数据采集')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel(
        '仿真示教由 Isaac Lab Worker 在唯一的 Isaac Sim/Kit 进程中创建环境、任务与传感器；'
        'Episode 先保存为原始 HDF5，通过质量检查后再导出 LeRobot。Arena 仅用于策略评测。'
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

    session_card = QFrame()
    session_card.setObjectName('singleEntrySessionCard')
    self.single_entry_session_card = session_card
    session_layout = QHBoxLayout(session_card)
    session_layout.setContentsMargins(12, 10, 12, 10)
    session_layout.addWidget(QLabel('采集环境'))
    self.single_entry_session_status = QLabel('未启动 · 请先完成仿真配置检查')
    self.single_entry_session_status.setObjectName('singleEntrySessionStatus')
    self.single_entry_session_status.setWordWrap(True)
    session_layout.addWidget(self.single_entry_session_status, 1)
    self.btn_single_entry_session_start = self._button('启动采集环境', 'primary')
    self.btn_single_entry_session_start.setObjectName('singleEntrySessionStartButton')
    self.btn_single_entry_session_start.clicked.connect(
        self._on_single_entry_session_start
    )
    session_layout.addWidget(self.btn_single_entry_session_start)
    self.btn_single_entry_session_stop = self._button('停止环境', 'danger')
    self.btn_single_entry_session_stop.setObjectName('singleEntrySessionStopButton')
    self.btn_single_entry_session_stop.setEnabled(False)
    self.btn_single_entry_session_stop.clicked.connect(
        self._on_single_entry_session_stop
    )
    session_layout.addWidget(self.btn_single_entry_session_stop)
    root.addWidget(session_card)

    session_controls = QFrame()
    session_controls.setObjectName('singleEntrySessionControls')
    self.single_entry_session_controls = session_controls
    session_controls_layout = QVBoxLayout(session_controls)
    session_controls_layout.setContentsMargins(0, 0, 0, 0)
    session_controls_layout.setSpacing(8)
    session_input_row = QHBoxLayout()
    session_input_row.addWidget(QLabel('遥操作'))
    self.single_entry_teleop_combo = QComboBox()
    self.single_entry_teleop_combo.setObjectName('singleEntryTeleopMode')
    self.single_entry_teleop_combo.addItem('VR / Pico', 'vr')
    self.single_entry_teleop_combo.addItem('GUI 键盘', 'keyboard')
    self.single_entry_teleop_combo.addItem('模拟 VR（仅诊断）', 'simulated_vr')
    self.single_entry_teleop_combo.currentIndexChanged.connect(
        lambda _index: self._refresh_simulation_task_buttons()
    )
    session_input_row.addWidget(self.single_entry_teleop_combo)
    self.single_entry_episode_status = QLabel(
        '环境就绪后可开始 Episode；配置与输入源会随会话冻结。'
    )
    self.single_entry_episode_status.setObjectName('singleEntryEpisodeStatus')
    self.single_entry_episode_status.setWordWrap(True)
    session_input_row.addWidget(self.single_entry_episode_status, 1)
    session_controls_layout.addLayout(session_input_row)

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
    session_controls_layout.addWidget(capture_config_card)

    episode_action_row = QHBoxLayout()
    self.btn_single_entry_episode_start = self._button('开始 Episode', 'primary')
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
    session_controls_layout.addLayout(episode_action_row)
    root.addWidget(session_controls)

    self.arena_debug_tools_toggle = QToolButton()
    self.arena_debug_tools_toggle.setObjectName('arenaDebugToolsToggle')
    self.arena_debug_tools_toggle.setText('高级调试：Arena Episode 接口联调工具')
    self.arena_debug_tools_toggle.setCheckable(True)
    self.arena_debug_tools_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    self.arena_debug_tools_toggle.setArrowType(Qt.RightArrow)
    self.arena_debug_tools_toggle.setVisible(False)
    self.arena_debug_tools_toggle.toggled.connect(self._on_arena_debug_tools_toggled)
    root.addWidget(self.arena_debug_tools_toggle)
    self.arena_debug_tools_warning = QLabel(
        'Arena 的正式职责是策略评测。此处工具仅用于控制接口与遥操作联调，'
        '生成的 Episode 不作为正式训练数据来源。'
    )
    self.arena_debug_tools_warning.setObjectName('arenaDebugToolsWarning')
    self.arena_debug_tools_warning.setWordWrap(True)
    self.arena_debug_tools_warning.setVisible(False)
    root.addWidget(self.arena_debug_tools_warning)

    arena_capture_card = QGroupBox('Arena Episode 接口联调（高级调试）')
    arena_capture_card.setObjectName('arenaCaptureCard')
    self.arena_capture_card = arena_capture_card
    self.arena_capture_card.setVisible(False)
    arena_capture_layout = QVBoxLayout(arena_capture_card)
    arena_capture_hint = QLabel(
        '仅用于验证 Arena 控制 API、遥操作输入和 HDF5 写入。这里保存或导出的数据'
        '不具备本项目正式示教数据的质量保证，不要用于 Mimic 或模型训练。'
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
    self.arena_export_button = QPushButton('调试导出为 LeRobot')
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
    self.edit_data_repo = QLineEdit('1024201092WYH/pick_TEST01')
    self.edit_data_repo.setObjectName('dataRepoId')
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
    self.chk_data_display = QCheckBox('显示采集预览')
    self.chk_data_display.setObjectName('dataDisplayPreview')
    self.chk_data_display.setChecked(True)
    self.chk_data_display.setVisible(False)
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
    self.btn_shutdown_all.setToolTip('停止采集、VR、图传、定位、雷达和相机，最后安全停止整机控制')
    self.btn_shutdown_all.clicked.connect(self._on_shutdown_all)
    actions.addWidget(self.btn_data_collection_start)
    actions.addWidget(self.btn_data_collection_stop)
    actions.addStretch(1)
    actions.addWidget(self.btn_shutdown_all)
    controls_layout.addLayout(actions)

    root.addWidget(controls_card)

    data_log_card, self.data_collection_log, _ = self._build_log_panel(
        '运行日志', 'dataLogCard', 'dataCollectionLog',
        '采集进程输出将在这里显示。', title_name='dataLogTitle',
    )
    self.data_collection_log_card = data_log_card
    root.addWidget(data_log_card, 1)
    root.addStretch(1)

    self.chk_data_camera = self.data_source_controls['camera_head']['checkbox']
    self.chk_data_lidar = self.data_source_controls['lidar']['checkbox']
    self.chk_data_fast_lio = self.data_source_controls['fast_lio']['checkbox']
    self.chk_data_tactile = self.data_source_controls['tactile_l_l_inner']['checkbox']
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
    return page
