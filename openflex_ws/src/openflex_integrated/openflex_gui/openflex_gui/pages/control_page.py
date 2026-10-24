"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

from pathlib import Path

from ..constants import SENSOR_CAMERA_PROFILES, ARENA_CAPTURE_API_PORT
from ..main_window import (
    ArenaControlPanel,
    ArenaRuntimeController,
    PAGE_SENSORS,
    QCheckBox,
    QFont,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
    Qt,
    StatusDot,
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('controlPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(18)

    title = QLabel('整机控制')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('按启动顺序完成 CAN、执行器检查，再启动整机控制。')
    subtitle.setObjectName('pageSubtitle')
    self.control_page_title = title
    self.control_page_subtitle = subtitle
    root.addWidget(title)
    root.addWidget(subtitle)

    self.simulation_control_panel = self._build_simulation_control_panel()
    root.addWidget(self.simulation_control_panel, 1)

    local_machine_profile = self.simulation_targets['local']
    active_machine_profile = self.simulation_targets.get(
        self.simulation_target_combo.currentData(), local_machine_profile
    )
    configured_arena_root = str(active_machine_profile.get('arena_repo_root', '')).strip()
    configured_path = Path(configured_arena_root).expanduser()
    arena_repo_root = configured_arena_root
    if (
        configured_path.is_dir()
        and not (configured_path / 'scripts' / 'teleop_vr_openflex.py').is_file()
        and (configured_path / 'arena_benchmark' / 'scripts' / 'teleop_vr_openflex.py').is_file()
    ):
        arena_repo_root = str(configured_path / 'arena_benchmark')
    arena_python_path = active_machine_profile.get('arena_python_path', '')
    if not str(arena_python_path).strip() and arena_repo_root:
        candidate_python = Path(arena_repo_root).expanduser() / '.venv' / 'bin' / 'python'
        if candidate_python.is_file():
            arena_python_path = str(candidate_python)
    local_configured_root = str(local_machine_profile.get('arena_repo_root', '')).strip()
    local_path = Path(local_configured_root).expanduser()
    local_catalog_root = local_path / 'arena_benchmark' if (
        local_path.is_dir()
        and (local_path / 'arena_benchmark' / 'configs').is_dir()
    ) else local_path
    self.arena_control_panel = ArenaControlPanel(
        arena_repo_root,
        arena_python_path,
        catalog_repo_root=str(local_catalog_root),
        catalog_additional_roots=(
            str(local_catalog_root / 'configs'),
        ),
        parent=self,
    )
    # Graceful shutdown endpoint; for remote targets the SSH -L tunnel makes the
    # remote loopback port reachable at this same local address.
    self.arena_kit_runner.set_app_stop_url(
        f"http://127.0.0.1:{ARENA_CAPTURE_API_PORT}/api/v1/session/stop"
    )
    self.arena_runtime_controller = ArenaRuntimeController(
        repo_path_getter=lambda: self.arena_control_panel.repo_root,
        python_path_getter=lambda: self.arena_control_panel.python_path,
        settings=self.settings,
        kit_runner=self.arena_kit_runner,
        ros_runner=self.arena_ros_runner,
        openflex_setup_path=lambda: self.simulation_targets['local']['underlay_setup'],
        ros_setup_getter=lambda: self.simulation_targets['local']['ros_setup'],
        ros_domain_id_getter=lambda: self.ros_domain_id,
        log=self._append_simulation_log,
        refresh_buttons=self._refresh_simulation_task_buttons,
        task_yaml_path_getter=lambda: self.arena_control_panel.selected_task_yaml_path,
        scene_yaml_path_getter=lambda: self.arena_control_panel.selected_scene_yaml_path,
        task_id_getter=lambda: self.arena_control_panel.selected_native_task_id,
        scene_id_getter=lambda: self.arena_control_panel.selected_scene_id,
        random_seed_getter=lambda: self.arena_control_panel.random_seed,
        episodes_getter=lambda: self.arena_control_panel.episode_count_spin.value(),
        session_metadata_path_getter=lambda: (
            str(Path(self.simulation_targets.get(
                self.simulation_target_combo.currentData(), {}
            ).get('arena_hdf5_root', '') or 'outputs/datasets') / 'session.json')
        ),
        enable_cameras_getter=lambda: (
            any(self.sim_camera_controls[key]['enabled'].isChecked()
                for key in self.sim_camera_controls)
            if hasattr(self, 'sim_camera_controls') else True
        ),
        record_image_hz_getter=lambda: (
            float(SENSOR_CAMERA_PROFILES.get(
                self.sim_camera_profile.currentData(), {}
            ).get('fps', 15.0))
            if hasattr(self, 'sim_camera_profile') and self.sim_camera_profile.currentData()
            else 15.0
        ),
        synthetic_vr_getter=lambda: self._arena_synthetic_input(),
        camera_render_profile_getter=lambda: self._camera_render_profile(),
        machine_profile_getter=lambda: self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ),
        local_repo_path_getter=lambda: self.arena_control_panel.repo_root,
        yaml_catalog_root_getter=lambda: self.arena_control_panel.catalog_environments_root,
        headless_getter=lambda: self.sim_headless_check.isChecked(),
        webrtc_getter=lambda: self.sim_webrtc_check.isChecked(),
        render_hz_getter=lambda: self.sim_render_spin.value(),
        physics_hz_getter=lambda: self.sim_physics_spin.value(),
        record_dir_getter=lambda: self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ).get('arena_hdf5_root', '') or None,
        data_mode_getter=lambda: self.data_mode_combo.currentData(),
        lidar_enabled_getter=lambda: self.sim_sensor_configuration_controls[
            'lidar'
        ]['enabled'].isChecked(),
        mimic_annotation_getter=lambda: (
            self.mimic_annotation_checkbox.isChecked()
            if hasattr(self, 'mimic_annotation_checkbox')
            else True
        ),
        client_address_getter=lambda: self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ).get('arena_client_address') or self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ).get('sim_client_address', ''),
        reset_randomization_getter=lambda: self.arena_control_panel.reset_randomization,
        runtime_state_changed=lambda component, state: self._on_arena_task_state_changed(
            'Arena Kit' if component == 'kit' else 'Arena ROS 桥', state
        ),
    )
    self.arena_control_panel.start_all_button.clicked.connect(self._on_arena_start_all)
    self.arena_control_panel.classic_sim_import_button.clicked.connect(
        self._on_arena_import_to_classic_sim
    )
    self.arena_control_panel.start_kit_button.clicked.connect(self._on_arena_start_kit)
    self.arena_control_panel.start_ros_button.clicked.connect(self._on_arena_start_ros)
    self.arena_control_panel.stop_kit_button.clicked.connect(self._on_arena_stop_kit)
    self.arena_control_panel.stop_ros_button.clicked.connect(self._on_arena_stop_ros)
    self.arena_control_panel.stop_all_button.clicked.connect(self._on_arena_stop_all)
    self.arena_control_panel.seed_mode_combo.currentIndexChanged.connect(
        lambda _index: self._on_arena_scene_task_changed()
    )
    self.arena_control_panel.seed_spin.valueChanged.connect(
        lambda _value: self._on_arena_scene_task_changed()
    )
    self.arena_control_panel.episode_count_spin.valueChanged.connect(
        lambda _value: self._on_arena_scene_task_changed()
    )
    # Compatibility aliases keep the existing runner and UI tests stable.
    self.arena_repo_edit = self.arena_control_panel.repo_path_edit
    self.arena_python_edit = self.arena_control_panel.python_path_edit
    self.btn_arena_browse = self.arena_control_panel.browse_button
    self.arena_kit_status = self.arena_control_panel.kit_status
    self.arena_ros_status = self.arena_control_panel.ros_status
    self.btn_arena_start_all = self.arena_control_panel.start_all_button
    self.btn_arena_start_kit = self.arena_control_panel.start_kit_button
    self.btn_arena_start_ros = self.arena_control_panel.start_ros_button
    self.btn_arena_stop_all = self.arena_control_panel.stop_all_button
    # ArenaControlPanel 的子面板已经分散到各个页面：
    # - configuration_panel: 在仿真配置页面（或机器配置对话框，待确认）
    # - selection_panel: 在任务配置页面
    # - launch_panel: 未使用，其功能已被数据采集页面的自定义启动控件替代
    # - episode_count_spin: 从selection_panel移到数据采集页面
    # sensor_panel 已彻底删除，相机状态改走每路相机控件聚合
    # 所以不需要在整机控制页面显示整个 arena_control_panel
    # 但保留对象引用，因为其他地方需要访问其属性和控件
    #
    # 关键：必须先隐藏再处理子面板，避免在子面板reparent过程中短暂显示
    self.arena_control_panel.setVisible(False)
    self.arena_control_panel.hide()

    self.simulation_log_panel, self.simulation_log_view, _ = self._build_log_panel(
        '仿真运行日志', 'simulationLogCard', 'simulationLog',
        '当前运行模式的启动输出、错误和进程状态会显示在这里。',
    )
    root.addWidget(self.simulation_log_panel, 1)

    splitter = QSplitter(Qt.Horizontal)
    splitter.setChildrenCollapsible(False)
    self.control_splitter = splitter
    self._control_layout_vertical = False
    root.addWidget(splitter, 1)

    workflow = QFrame()
    workflow.setObjectName('controlWorkflow')
    workflow.setMinimumWidth(430)
    workflow_layout = QVBoxLayout(workflow)
    workflow_layout.setContentsMargins(0, 0, 0, 0)
    workflow_layout.setSpacing(0)

    workflow_header = QFrame()
    workflow_header.setObjectName('panelHeader')
    workflow_header_layout = QHBoxLayout(workflow_header)
    workflow_header_layout.setContentsMargins(20, 17, 20, 16)
    workflow_header_layout.setSpacing(12)
    workflow_title_layout = QVBoxLayout()
    workflow_title_layout.setContentsMargins(0, 0, 0, 0)
    workflow_title_layout.setSpacing(5)
    workflow_title = QLabel('整机控制')
    workflow_title.setObjectName('panelTitle')
    workflow_title.setFont(QFont('Sans', 15, QFont.Bold))
    workflow_copy = QLabel('按顺序准备底层接口、执行器和控制器')
    workflow_copy.setObjectName('panelCopy')
    workflow_title_layout.addWidget(workflow_title)
    workflow_title_layout.addWidget(workflow_copy)
    workflow_header_layout.addLayout(workflow_title_layout)
    workflow_header_layout.addStretch(1)
    workflow_layout.addWidget(workflow_header)

    self.dot_can = StatusDot()
    self.btn_enable_can = self._button('启用全部 CAN', 'primary')
    self.btn_enable_can.clicked.connect(self._on_enable_can)
    self.btn_disable_can = self._button('禁用全部', 'danger')
    self.btn_disable_can.clicked.connect(self._on_disable_can)
    workflow_layout.addWidget(self._build_control_step(
        '1', 'CAN 总线', '先启用并确认 can0–can5 接口', self.dot_can,
        (self.btn_enable_can, self.btn_disable_can),
        {'idle': '待启动', 'running': '通道在线', 'error': '接口异常'},
    ))

    self.dot_status = StatusDot()
    self.btn_status = self._button('检查全部状态', 'secondary')
    self.btn_status.clicked.connect(self._on_check_status)
    workflow_layout.addWidget(self._build_control_step(
        '2', '电机状态', '检查全部控制器、节点和电机反馈', self.dot_status,
        (self.btn_status,),
        {'idle': '待检查', 'running': '检查中', 'error': '状态异常'},
    ))

    self.dot_bringup = StatusDot()
    self.btn_bringup_start = self._button('启动整机控制', 'primary')
    self.btn_bringup_start.clicked.connect(self._on_start_bringup)
    self.btn_hand_mode = self._button('夹爪', 'secondary')
    self.btn_hand_mode.setObjectName('handModeButton')
    self.btn_hand_mode.setCheckable(True)
    self.btn_hand_mode.setToolTip('切换为灵巧手模式')
    self.btn_hand_mode.toggled.connect(self._on_hand_mode_toggled)
    workflow_header_layout.addWidget(self.btn_hand_mode, 0, Qt.AlignTop)
    self.btn_bringup_stop = self._button('停止整机', 'danger')
    self.btn_bringup_stop.setEnabled(False)
    self.btn_bringup_stop.clicked.connect(self._on_stop_bringup)
    self.btn_bringup_vr_start = self._button('启动整机+VR控制', 'primary')
    self.btn_bringup_vr_start.setToolTip('启动整机控制和 VR 操作；不包含相机图传')
    self.btn_bringup_vr_start.clicked.connect(self._on_start_bringup_vr)
    self.btn_bringup_vr_stop = self._button('停止整机+VR控制', 'danger')
    self.btn_bringup_vr_stop.setEnabled(False)
    self.btn_bringup_vr_stop.clicked.connect(self._on_stop_bringup_vr)
    workflow_layout.addWidget(self._build_control_step(
        '3', '启动整机控制', '加载全部控制器并进入可操作状态', self.dot_bringup,
        (
            self.btn_bringup_start,
            self.btn_bringup_stop,
            self.btn_bringup_vr_start,
            self.btn_bringup_vr_stop,
        ),
        {'idle': '待启动', 'running': '运行中', 'error': '启动异常'},
        primary=True,
    ))
    # Keep the workflow card at its content height; spare column space
    # belongs below the cards so the VR panel stays directly underneath.

    left_column = QFrame()
    left_column.setObjectName('controlLeftColumn')
    left_column.setMinimumWidth(430)
    left_column_layout = QVBoxLayout(left_column)
    left_column_layout.setContentsMargins(0, 0, 0, 0)
    left_column_layout.setSpacing(12)
    left_column_layout.addWidget(workflow)

    right_column = QFrame()
    right_column.setObjectName('controlRightColumn')
    right_column.setMinimumWidth(280)
    right_column_layout = QVBoxLayout(right_column)
    right_column_layout.setContentsMargins(0, 0, 0, 0)
    right_column_layout.setSpacing(0)

    vr_card = QFrame()
    vr_card.setObjectName('vrCard')
    vr_layout = QVBoxLayout(vr_card)
    vr_layout.setContentsMargins(18, 17, 18, 18)
    vr_layout.setSpacing(9)
    vr_kicker = QLabel('OPENXR')
    vr_kicker.setObjectName('kicker')
    vr_title = QLabel('VR 遥操作')
    vr_title.setObjectName('cardTitle')
    vr_copy = QLabel('控制双臂、头部、升降台与可选底盘。')
    vr_copy.setObjectName('cardCopy')
    vr_copy.setWordWrap(True)
    self.dot_vr = StatusDot()
    vr_status_row = QHBoxLayout()
    vr_status = QLabel()
    vr_status.setObjectName('statusText')
    self.dot_vr.bind_status_label(vr_status, {
        'idle': '设备待启动',
        'running': '运行中',
        'error': '连接异常',
    })
    vr_status_row.addWidget(self.dot_vr)
    vr_status_row.addWidget(vr_status)
    vr_status_row.addStretch(1)
    self.chk_vr_chassis = QCheckBox('VR 控制底盘速度')
    self.chk_vr_chassis.setChecked(True)
    self.chk_vr_chassis.setToolTip('勾选后使用 VR 发来的底盘线速度/角速度上限')
    self.btn_vr_start = self._button('启动 VR', 'primary')
    self.btn_vr_start.clicked.connect(self._on_start_vr)
    self.btn_vr_stop = self._button('停止', 'secondary')
    self.btn_vr_stop.setEnabled(False)
    self.btn_vr_stop.clicked.connect(self._on_stop_vr)
    btn_video_settings = self._button('图传设置', 'secondary')
    btn_video_settings.setObjectName('videoSettingsButton')
    btn_video_settings.clicked.connect(lambda: self._set_page(PAGE_SENSORS))
    vr_actions = QHBoxLayout()
    vr_actions.addWidget(self.btn_vr_start)
    vr_actions.addWidget(self.btn_vr_stop)
    vr_actions.addWidget(btn_video_settings)
    vr_actions.addStretch(1)
    vr_layout.addWidget(vr_kicker)
    vr_layout.addWidget(vr_title)
    vr_layout.addWidget(vr_copy)
    vr_layout.addLayout(vr_status_row)
    vr_layout.addWidget(self.chk_vr_chassis)
    vr_layout.addLayout(vr_actions)
    left_column_layout.addWidget(vr_card)

    left_column_layout.addStretch(1)
    self._control_left_layout = left_column_layout
    self._control_left_stretch_item = left_column_layout.takeAt(
        left_column_layout.count() - 1
    )
    left_column_layout.addItem(self._control_left_stretch_item)
    self._control_left_stretch_added = True

    self.btn_control_layout = QToolButton()
    self.btn_control_layout.setObjectName('controlLayoutToggle')
    self.btn_control_layout.setFixedSize(34, 30)
    self.btn_control_layout.setToolButtonStyle(Qt.ToolButtonIconOnly)
    self.btn_control_layout.clicked.connect(self._toggle_control_layout)
    log_card, self.log_view, _ = self._build_log_panel(
        '运行诊断', 'runtimeLogCard', 'runtimeLog',
        '整机控制与运行诊断输出将在这里显示。',
        title_name='logTitle', extra_header_widget=self.btn_control_layout,
    )
    right_column_layout.addWidget(log_card, 1)
    splitter.addWidget(left_column)
    splitter.addWidget(right_column)
    splitter.setStretchFactor(0, 2)
    splitter.setStretchFactor(1, 3)
    self._apply_control_layout(False)
    return page
