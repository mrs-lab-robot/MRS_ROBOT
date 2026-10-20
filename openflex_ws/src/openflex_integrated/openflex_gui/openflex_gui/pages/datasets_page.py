"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

from ..main_window import (
    QComboBox,
    QFont,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    Qt,
    QVBoxLayout,
    QWidget,
    COLLECTION_MODES,
    _WORKSPACE_DIR,
    os
)
from ..machine_selector import populate_machine_combo, selected_machine_profile


def build(self) -> QWidget:
    """Offline LeRobot dataset operations, kept separate from live recording."""
    page = QWidget()
    page.setObjectName('dataManagementPage')
    root_layout = QVBoxLayout(page)
    root_layout.setContentsMargins(28, 24, 28, 28)
    root_layout.setSpacing(14)

    title = QLabel('数据管理')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    root_layout.addWidget(title)
    subtitle = QLabel('管理已录制的 LeRobot 数据集；本页不启动机器人、不发送控制指令。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    root_layout.addWidget(subtitle)

    self.arena_data_backend_notice = QLabel(
        'IsaacLab-Arena 当前仅用于场景/任务运行验证，不写入本页数据集；Arena 数据导出与增广尚未接入。'
    )
    self.arena_data_backend_notice.setObjectName('arenaDataBackendNotice')
    self.arena_data_backend_notice.setWordWrap(True)
    self.arena_data_backend_notice.setVisible(False)
    root_layout.addWidget(self.arena_data_backend_notice)

    path_card = QFrame()
    path_card.setObjectName('sensorCard')
    path_layout = QGridLayout(path_card)
    path_layout.setContentsMargins(20, 18, 20, 18)
    path_layout.setHorizontalSpacing(10)
    path_layout.setVerticalSpacing(10)
    path_layout.addWidget(QLabel('执行机器'), 0, 0)
    self.dataset_machine_combo = QComboBox()
    self.dataset_machine_combo.setObjectName('datasetExecutionMachineCombo')
    populate_machine_combo(
        self.dataset_machine_combo,
        self.simulation_profile_store,
        roles=('simulation',),
        default_id='workstation-6000ada',
    )
    initial_machine = selected_machine_profile(
        self.dataset_machine_combo, self.simulation_profile_store
    )
    path_layout.addWidget(self.dataset_machine_combo, 0, 1, 1, 3)
    path_layout.addWidget(QLabel('数据集根目录'), 1, 0)
    self.edit_manage_root = QLineEdit(
        initial_machine.get('dataset_root') or os.path.join(_WORKSPACE_DIR, 'datasets')
    )
    self.edit_manage_root.setObjectName('datasetManagementRoot')
    path_layout.addWidget(self.edit_manage_root, 1, 1, 1, 2)
    browse_root = self._button('浏览', 'secondary')
    browse_root.clicked.connect(self._on_choose_manage_root_for_machine)
    path_layout.addWidget(browse_root, 1, 3)
    path_layout.addWidget(QLabel('数据集名称'), 2, 0)
    self.edit_manage_repo = QLineEdit('')
    self.edit_manage_repo.setPlaceholderText('例如 pick_cube，或填写绝对路径')
    self.edit_manage_repo.setObjectName('datasetManagementRepo')
    path_layout.addWidget(self.edit_manage_repo, 2, 1, 1, 2)
    browse_dataset = self._button('选择数据集', 'secondary')
    browse_dataset.clicked.connect(self._on_choose_manage_dataset_for_machine)
    path_layout.addWidget(browse_dataset, 2, 3)
    use_current = self._button('使用当前采集数据集', 'secondary')
    use_current.clicked.connect(self._use_current_collection_dataset)
    path_layout.addWidget(use_current, 3, 1, 1, 2)
    self.dataset_machine_combo.currentIndexChanged.connect(
        self._on_dataset_machine_changed
    )
    root_layout.addWidget(path_card)

    conversion_row = QHBoxLayout()
    convert_card = QGroupBox('HDF5 → LeRobot 转换')
    convert_layout = QGridLayout(convert_card)
    convert_layout.addWidget(QLabel('HDF5 数据集目录'), 0, 0)
    self.hdf5_source_directory_edit = QLineEdit(
        initial_machine.get('arena_hdf5_root', '')
    )
    self.hdf5_source_directory_edit.setObjectName('hdf5SourceDirectory')
    convert_layout.addWidget(self.hdf5_source_directory_edit, 0, 1, 1, 2)
    source_browse = self._button('浏览', 'secondary')
    source_browse.clicked.connect(self._on_hdf5_source_directory_browse)
    convert_layout.addWidget(source_browse, 0, 3)
    source_scan = self._button('扫描 *.h5', 'secondary')
    source_scan.clicked.connect(self._scan_hdf5_source_episodes)
    convert_layout.addWidget(source_scan, 0, 4)

    convert_layout.addWidget(QLabel('目标 repo_id'), 1, 0)
    self.hdf5_lerobot_repo_edit = QLineEdit()
    self.hdf5_lerobot_repo_edit.setPlaceholderText('默认使用 HDF5 源目录名')
    self.hdf5_lerobot_repo_edit.setObjectName('hdf5LeRobotRepoId')
    convert_layout.addWidget(self.hdf5_lerobot_repo_edit, 1, 1)
    convert_layout.addWidget(QLabel('FPS'), 1, 2)
    self.hdf5_lerobot_fps_combo = QComboBox()
    for rate in (15, 30, 60):
        self.hdf5_lerobot_fps_combo.addItem(str(rate), rate)
    self.hdf5_lerobot_fps_combo.setCurrentIndex(1)
    convert_layout.addWidget(self.hdf5_lerobot_fps_combo, 1, 3)

    convert_layout.addWidget(QLabel('Schema'), 2, 0)
    self.hdf5_lerobot_schema_combo = QComboBox()
    for mode_id, mode_text in COLLECTION_MODES:
        self.hdf5_lerobot_schema_combo.addItem(mode_text, mode_id)
    convert_layout.addWidget(self.hdf5_lerobot_schema_combo, 2, 1, 1, 3)
    convert_layout.addWidget(QLabel('任务描述'), 3, 0)
    self.hdf5_lerobot_task_edit = QLineEdit('OpenFlex Arena teleoperation')
    convert_layout.addWidget(self.hdf5_lerobot_task_edit, 3, 1, 1, 3)

    self.hdf5_episode_list = QListWidget()
    self.hdf5_episode_list.setObjectName('hdf5EpisodeSelection')
    self.hdf5_episode_list.setMinimumHeight(150)
    convert_layout.addWidget(self.hdf5_episode_list, 4, 0, 1, 5)
    self.hdf5_conversion_status = QLabel('扫描 HDF5 目录后选择要转换的 Episodes。')
    convert_layout.addWidget(self.hdf5_conversion_status, 5, 0, 1, 4)
    self.hdf5_conversion_progress = QProgressBar()
    self.hdf5_conversion_progress.setTextVisible(False)
    convert_layout.addWidget(self.hdf5_conversion_progress, 6, 0, 1, 5)
    self.hdf5_to_lerobot_button = self._button('转换为 LeRobot', 'primary')
    self.hdf5_to_lerobot_button.clicked.connect(
        self._start_hdf5_to_lerobot_conversion
    )
    convert_layout.addWidget(self.hdf5_to_lerobot_button, 7, 0, 1, 5)
    conversion_row.addWidget(convert_card, 3)

    redirect_card = QGroupBox('数据扩增（重定向）')
    redirect_layout = QVBoxLayout(redirect_card)
    redirect_layout.addWidget(QLabel(
        '基于 HDF5 中的物体与末端位姿生成重定向变体 HDF5，再转换并追加为 LeRobot。'
        '该功能开发中。'
    ))
    redirect_button = self._button('数据扩增（开发中）', 'secondary')
    redirect_button.setObjectName('datasetRedirectButton')
    redirect_button.setEnabled(False)
    redirect_button.setToolTip(
        '只有带 mimic_annotation/ 标注的集可扩增；扫描后这里会显示标注情况。'
    )
    self.dataset_redirect_button = redirect_button
    redirect_layout.addWidget(redirect_button)
    redirect_layout.addStretch(1)
    conversion_row.addWidget(redirect_card, 1)
    root_layout.addLayout(conversion_row)

    view_card = QGroupBox('查看')
    view_layout = QHBoxLayout(view_card)
    for text, command in (('查看信息', 'info'), ('查看任务', 'show-tasks'), ('列出 Episodes', 'list-episodes')):
        button = self._button(text, 'secondary')
        button.clicked.connect(lambda _checked=False, cmd=command: self._run_dataset_management(cmd))
        view_layout.addWidget(button)
    root_layout.addWidget(view_card)

    edit_card = QGroupBox('编辑与整理（均输出到新数据集）')
    edit_layout = QGridLayout(edit_card)
    edit_layout.setHorizontalSpacing(10)
    edit_layout.setVerticalSpacing(8)
    edit_layout.addWidget(QLabel('新数据集名称'), 0, 0)
    self.edit_manage_new_repo = QLineEdit()
    self.edit_manage_new_repo.setPlaceholderText('modify/delete 使用')
    edit_layout.addWidget(self.edit_manage_new_repo, 0, 1, 1, 3)
    edit_layout.addWidget(QLabel('新任务描述'), 1, 0)
    self.edit_manage_task = QLineEdit()
    self.edit_manage_task.setPlaceholderText('修改任务时填写')
    edit_layout.addWidget(self.edit_manage_task, 1, 1, 1, 3)
    edit_layout.addWidget(QLabel('删除 Episodes'), 2, 0)
    self.edit_manage_episodes = QLineEdit()
    self.edit_manage_episodes.setPlaceholderText('例如 0,5,10 或 0-9')
    edit_layout.addWidget(self.edit_manage_episodes, 2, 1, 1, 3)
    edit_layout.addWidget(QLabel('分割配置 JSON'), 3, 0)
    self.edit_manage_splits = QLineEdit('{"train": 0.8, "val": 0.2}')
    self.edit_manage_splits.setToolTip('也支持按 episode：{"train": [0,1], "val": [2]}')
    edit_layout.addWidget(self.edit_manage_splits, 3, 1, 1, 3)
    edit_layout.addWidget(QLabel('合并输出名称'), 4, 0)
    self.edit_manage_merge_repo = QLineEdit()
    edit_layout.addWidget(self.edit_manage_merge_repo, 4, 1)
    edit_layout.addWidget(QLabel('输入数据集'), 4, 2)
    self.edit_manage_merge_inputs = QLineEdit()
    self.edit_manage_merge_inputs.setPlaceholderText('dataset_a,dataset_b')
    edit_layout.addWidget(self.edit_manage_merge_inputs, 4, 3)

    buttons = QHBoxLayout()
    for text, command in (
        ('修改任务', 'modify-task'), ('删除 Episodes', 'delete-episodes'),
        ('分割数据集', 'split'), ('合并数据集', 'merge'),
    ):
        button = self._button(text, 'primary' if command == 'modify-task' else 'secondary')
        button.clicked.connect(lambda _checked=False, cmd=command: self._run_dataset_management(cmd))
        buttons.addWidget(button)
    edit_layout.addLayout(buttons, 5, 0, 1, 4)
    root_layout.addWidget(edit_card)

    log_card, self.data_management_log, _ = self._build_log_panel(
        '管理日志', 'dataManagementLogCard', 'dataManagementLog',
        '数据集检查与整理操作的输出将在这里显示。',
    )
    root_layout.addWidget(log_card, 1)
    self._update_data_management_defaults()
    return page
