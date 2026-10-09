"""Simulation sensor configuration page.

The simulation page is a separate widget tree built from the real-machine
sensor page.  Keeping the same builder as the real page makes the two UIs
visually consistent while allowing simulation-only enable controls and
different lifecycle ownership.
"""
from __future__ import annotations

from ..main_window import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFrame,
    QVBoxLayout,
    QWidget,
    Qt,
)
from .sensors_page import build as build_real_sensor_page


def _enable_row(
    parent: QWidget,
    object_name: str,
    label_text: str,
    status_name: str,
    status_text: str = '● 未配置',
    checked: bool = False,
):
    """Add one compact simulation-only enable row to a copied real card."""
    row = QWidget(parent)
    row.setObjectName(object_name + 'Row')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    label = QLabel(label_text)
    label.setObjectName(object_name + 'Label')
    enabled = QCheckBox('启用')
    enabled.setObjectName(object_name)
    enabled.setChecked(checked)
    status = QLabel(status_text)
    status.setObjectName(status_name)
    status.setStyleSheet('color: #9aa4b2;')
    layout.addWidget(label)
    layout.addWidget(enabled)
    layout.addWidget(status, 1)
    return row, enabled, status


def _hidden_frequency(parent: QWidget, name: str) -> QComboBox:
    combo = QComboBox(parent)
    combo.setObjectName(name)
    for rate in (30, 15, 10, 5):
        combo.addItem(f'{rate} Hz', float(rate))
    combo.setVisible(False)
    return combo


def build(self) -> QWidget:
    """Build an isolated copy of the real sensor page for simulation mode."""
    # ``sensors_page.build`` is intentionally the source of truth for the
    # visual structure.  It writes widget references onto MainWindow while it
    # builds, so snapshot and restore those references after creating the
    # second tree.  This leaves the real page's aliases untouched.
    real_snapshot = dict(self.__dict__)
    mutable_mapping_names = (
        'camera_controls', 'camera_preview_labels',
        'tactile_controls', 'tactile_preview_labels',
    )
    real_mapping_contents = {
        name: dict(getattr(self, name))
        for name in mutable_mapping_names
        if hasattr(self, name)
    }
    original_refresh = getattr(self, '_refresh_simulation_sensor_controls', None)
    simulation_snapshot = None
    simulation_maps = None
    try:
        # The real builder refreshes controls at the end.  During construction
        # the simulation aliases do not exist yet, so defer that refresh until
        # MainWindow has captured the simulation references.
        self._refresh_simulation_sensor_controls = lambda: None
        simulation_page = build_real_sensor_page(self)
        simulation_snapshot = dict(self.__dict__)
        simulation_maps = {
            name: dict(getattr(self, name))
            for name in mutable_mapping_names
            if hasattr(self, name)
        }
    finally:
        self.__dict__.clear()
        self.__dict__.update(real_snapshot)
        for name, contents in real_mapping_contents.items():
            mapping = getattr(self, name)
            mapping.clear()
            mapping.update(contents)
        if original_refresh is not None:
            self._refresh_simulation_sensor_controls = original_refresh

    if simulation_snapshot is None:
        raise RuntimeError('无法创建仿真传感配置页')
    if simulation_maps is None:
        raise RuntimeError('仿真传感配置页控件映射为空')

    # 修复arena_sensor_panel的parent：snapshot恢复后parent可能为None，导致成为独立窗口
    page = simulation_page
    arena_sensor_panel = self.arena_control_panel.sensor_panel
    if arena_sensor_panel.parentWidget() != page:
        old_parent = arena_sensor_panel.parentWidget()
        if old_parent is not None and old_parent.layout() is not None:
            old_parent.layout().removeWidget(arena_sensor_panel)
        arena_sensor_panel.setParent(page)
        page_layout = page.layout()
        if page_layout is not None:
            # 插入到页面布局开头
            page_layout.insertWidget(0, arena_sensor_panel)
        arena_sensor_panel.setVisible(True)  # 仿真页面需要显示arena_sensor_panel

    real_page = real_snapshot['real_sensor_page'] if 'real_sensor_page' in real_snapshot else None
    real_arena_sensor_panel = real_snapshot.get('arena_sensor_panel')
    simulation_arena_sensor_panel = simulation_snapshot.get('arena_sensor_panel')

    # arena_sensor_panel 在 sensors_page.build 中被移动到仿真页面并设置为不可见
    # 仿真模式需要显示它，所以设置为可见，并确保它有正确的parent
    if simulation_arena_sensor_panel is not None:
        # 确保它属于仿真页面而不是独立窗口
        if simulation_arena_sensor_panel.parentWidget() is None:
            simulation_arena_sensor_panel.setParent(simulation_page)
            page_layout = simulation_page.layout()
            if page_layout is not None:
                # 添加到页面布局的开头
                page_layout.insertWidget(0, simulation_arena_sensor_panel)
        simulation_arena_sensor_panel.setVisible(True)
    page = simulation_page
    page.setObjectName('simulationSensorConfigurationPage')

    # Page heading/status strip: same layout and widgets as the real page,
    # with simulation wording only.
    title = simulation_snapshot['sensors_page_title']
    subtitle = simulation_snapshot['sensors_subtitle']
    title.setText('传感配置')
    subtitle.setText(
        '配置仿真相机、雷达、定位和柔电触觉；启动统一由数据采集页面完成。'
    )
    self.simulation_sensors_page_title = title
    self.simulation_sensors_subtitle = subtitle
    self.simulation_sensor_page = page

    content = simulation_snapshot['sensor_content_container']
    content.setObjectName('simulationSensorContent')
    self.simulation_sensor_content_container = content

    self.simulation_sensor_runtime_labels = simulation_snapshot['sensor_runtime_labels']
    self.simulation_sensor_camera_copy = simulation_snapshot['sensor_camera_copy']
    self.simulation_sensor_camera_copy.setText(
        '选择统一相机传感频率；图传和显示按每路相机设置。'
    )
    self.simulation_sensor_camera_grid = simulation_snapshot['sensor_camera_grid']
    self.simulation_sensor_camera_header_labels = simulation_snapshot[
        'sensor_camera_header_labels'
    ]
    self.simulation_sensor_camera_frequency_header = simulation_snapshot[
        'sensor_camera_frequency_header'
    ]
    self.simulation_sensor_camera_frequency_header.setVisible(False)
    self.sim_camera_profile = simulation_snapshot['sensor_camera_profile']

    # Camera rows, preview labels, topics and timers are the same real-page
    # widgets.  Remove only the hidden per-row frequency field from the
    # simulation control maps; one shared profile controls every camera.
    real_camera_controls = simulation_maps['camera_controls']
    self.sim_camera_controls = {
        key: {name: value for name, value in controls.items() if name != 'frequency'}
        for key, controls in real_camera_controls.items()
    }
    self.sim_camera_preview_labels = simulation_maps['camera_preview_labels']
    self.sim_sensor_preview_checks = simulation_snapshot['sim_sensor_preview_checks']
    self.sim_sensor_preview_labels = simulation_snapshot['sim_sensor_preview_labels']
    self.sim_sensor_preview_timers = simulation_snapshot['sim_sensor_preview_timers']
    self.sim_sensor_topics = simulation_snapshot['sim_sensor_topics']
    self.sim_sensor_status_labels = simulation_snapshot['sim_sensor_status_labels']
    self.sim_sensor_rows = simulation_snapshot['sim_sensor_rows']
    self.sim_sensor_frequency_controls = {
        f'camera_{key}': self.sim_camera_profile
        for key in self.sim_camera_controls
    }
    self.sim_sensor_configuration_controls = {
        f'camera_{key}': {'enabled': controls['enabled']}
        for key, controls in self.sim_camera_controls.items()
    }
    self._simulation_camera_frames_received = set()
    self._simulation_camera_preview_timeouts = set()

    # Copy the real radar card and add one visible simulation enable checkbox.
    radar_card = simulation_snapshot['sensor_lidar_card'].parentWidget()
    if radar_card is None:
        raise RuntimeError('真机传感页缺少雷达卡片')
    radar_card.setObjectName('sensorRadarCard')
    self.simulation_sensor_radar_card = radar_card
    radar_layout = radar_card.layout()
    self.simulation_sensor_radar_title = (
        radar_layout.itemAt(0).widget() if radar_layout is not None else None
    )
    self.simulation_sensor_lidar_title = simulation_snapshot['sensor_lidar_title']
    self.simulation_sensor_radar_copy = (
        radar_layout.itemAt(1).widget()
        if radar_layout is not None else simulation_snapshot['sensor_radar_copy']
    )
    self.simulation_sensor_radar_copy.setText(
        '配置雷达与定位来源；启用项由数据采集页面统一启动。'
    )
    simulation_lidar_card = simulation_snapshot['sensor_lidar_card']
    lidar_layout = simulation_lidar_card.layout()
    self.simulation_sensor_lidar_copy = simulation_snapshot['lidar_copy']
    self.simulation_sensor_lidar_copy.setText(
        'MID360S 点云与 IMU 输入。'
    )
    radar_row, self.sim_radar_enabled, self.sim_radar_status = _enable_row(
        simulation_lidar_card,
        'simulationRadarEnabled',
        'MID360S 点云 + IMU',
        'simulationRadarStatus',
        checked=False,
    )
    if lidar_layout is not None:
        lidar_layout.insertWidget(2, radar_row)
    self.sim_sensor_rows['lidar'].setVisible(False)
    self.sim_sensor_rows['imu'].setVisible(False)
    self.sim_lidar_frequency = simulation_snapshot['sim_sensor_frequency_controls']['lidar']
    self.sim_imu_frequency = simulation_snapshot['sim_sensor_frequency_controls']['imu']
    self.sim_lidar_frequency.setVisible(False)
    self.sim_imu_frequency.setVisible(False)
    self.sim_sensor_configuration_controls['lidar'] = {
        'enabled': self.sim_radar_enabled,
        'frequency': self.sim_lidar_frequency,
    }
    self.sim_sensor_configuration_controls['imu'] = {
        'enabled': self.sim_radar_enabled,
        'frequency': self.sim_imu_frequency,
    }
    self.sim_sensor_frequency_controls.update({
        'lidar': self.sim_lidar_frequency,
        'imu': self.sim_imu_frequency,
    })
    self.sim_sensor_status_labels['lidar'] = self.sim_radar_status
    self.sim_sensor_status_labels['imu'] = self.sim_radar_status
    self.sim_radar_enabled.toggled.connect(
        lambda _checked: self._refresh_simulation_sensor_controls()
    )

    # Localization is nested in the real radar card.  Reuse its source and
    # mode controls, expose the source selector, and add the simulation-only
    # enable checkbox.  Lifecycle buttons stay hidden below.
    localization_card = simulation_snapshot['sensor_localization_card']
    localization_card.setObjectName('sensorLocalizationCard')
    self.sim_sensor_localization_card = localization_card
    self.simulation_sensor_localization_copy = simulation_snapshot[
        'sensor_localization_copy'
    ]
    self.simulation_sensor_localization_copy.setText(
        '选择 Isaac Lab 真值里程计或 FAST-LIO2；定位随数据采集统一启动。'
    )
    self.sim_localization_source_combo = simulation_snapshot['sim_localization_source_combo']
    self.sim_localization_frequency_combo = simulation_snapshot[
        'sim_localization_frequency_combo'
    ]
    self.sim_localization_frequency_combo.setVisible(False)
    self.sim_localization_enabled = QCheckBox('启用', localization_card)
    self.sim_localization_enabled.setObjectName('simulationLocalizationEnabled')
    self.sim_localization_enabled.setChecked(True)
    self.sim_localization_mode_label = QLabel('FAST-LIO2 模式', localization_card)
    self.sim_localization_mode_label.setObjectName('simulationLocalizationModeLabel')
    self.sim_localization_mode_label.setVisible(False)
    self.sim_sensor_localization_mode = simulation_snapshot['sensor_localization_mode']
    self.sim_sensor_localization_mode.setObjectName('simulationLocalizationMode')
    localization_layout = localization_card.layout()
    source_row = QWidget(localization_card)
    source_row.setObjectName('simulationLocalizationSourceRow')
    source_layout = QHBoxLayout(source_row)
    source_layout.setContentsMargins(0, 0, 0, 0)
    source_layout.setSpacing(8)
    source_label = QLabel('定位来源', source_row)
    source_layout.addWidget(self.sim_localization_enabled)
    source_layout.addWidget(source_label)
    source_layout.addWidget(self.sim_localization_source_combo, 1)
    self.sim_localization_source_combo.setVisible(True)
    if localization_layout is not None:
        localization_layout.removeWidget(self.sim_localization_source_combo)
        localization_layout.removeWidget(self.sim_localization_frequency_combo)
        localization_layout.insertWidget(2, source_row)
        localization_actions = localization_layout.itemAt(localization_layout.count() - 1)
        if localization_actions is not None and localization_actions.layout() is not None:
            actions_layout = localization_actions.layout()
            actions_layout.removeWidget(self.sim_sensor_localization_mode)
            actions_layout.insertWidget(0, self.sim_localization_mode_label)
            actions_layout.insertWidget(1, self.sim_sensor_localization_mode)
    self.sim_localization_source_combo.currentIndexChanged.connect(
        lambda _index: self._on_simulation_localization_source_changed()
    )
    self.sim_localization_enabled.toggled.connect(
        lambda _checked: self._refresh_simulation_sensor_controls()
    )

    # The tactile table and shared profile are copied directly from the real
    # page.  A simulation-level enable checkbox is added above that table;
    # all simulation proxy IDs point to this one checkbox and one profile.
    tactile_card = page.findChild(QFrame, 'sensorTactileCard')
    if tactile_card is None:
        raise RuntimeError('真机传感页缺少柔电触觉卡片')
    self.simulation_sensor_tactile_card = tactile_card
    self.simulation_sensor_tactile_copy = simulation_snapshot['sensor_tactile_copy']
    self.simulation_sensor_tactile_copy.setText(
        '柔电触觉采集与热力图预览；启用后随数据采集统一启动。'
    )
    self.sensor_tactile_hardware_panel = simulation_snapshot[
        'sensor_tactile_hardware_panel'
    ]
    self.simulation_sensor_tactile_hardware_panel = self.sensor_tactile_hardware_panel
    self.sim_tactile_profile = simulation_snapshot['sensor_tactile_profile']
    self.sim_tactile_profile.setObjectName('sensorTactileProfile')
    tactile_row, self.sim_tactile_enabled, self.sim_tactile_status = _enable_row(
        tactile_card,
        'simulationTactileEnabled',
        '柔电触觉',
        'simulationTactileStatus',
        status_text='● 未配置',
        checked=True,
    )
    tactile_row_layout = tactile_row.layout()
    if tactile_row_layout is not None:
        tactile_row_layout.addWidget(self.sim_tactile_profile, 1)
    tactile_layout = tactile_card.layout()
    if tactile_layout is not None:
        tactile_layout.insertWidget(2, tactile_row)
    self.sim_tactile_controls = {
        sensor_id: {
            'enabled': self.sim_tactile_enabled,
            'frequency': self.sim_tactile_profile,
        }
        for sensor_id in (
            'tactile_proxy_left_inner',
            'tactile_proxy_left_outer',
            'tactile_proxy_right_inner',
            'tactile_proxy_right_outer',
        )
    }
    self.sim_tactile_frequency = _hidden_frequency(page, 'simulationTactileFrequency')
    self.sim_sensor_tactile_panel = simulation_snapshot['sim_sensor_tactile_panel']
    self.sim_sensor_tactile_panel.setVisible(False)
    self.sim_sensor_tactile_notice = simulation_snapshot['sim_sensor_tactile_notice']
    self.sim_sensor_tactile_notice.setVisible(False)
    self.tactile_controls = simulation_maps['tactile_controls']
    self.tactile_preview_labels = simulation_maps['tactile_preview_labels']

    # Preserve the controller's existing lifecycle aliases, but make every
    # lifecycle button invisible on simulation's configuration page.  Actual
    # launch/stop ownership is the data-collection page.
    button_names = (
        'btn_camera_ros', 'btn_camera', 'btn_camera_stop',
        'btn_lidar', 'btn_lidar_stop',
        'btn_fast_lio_start', 'btn_fast_lio_stop',
        'btn_tactile_start', 'btn_tactile_stop',
        'btn_video_start', 'btn_video_stop',
    )
    for name in button_names:
        button = simulation_snapshot.get(name)
        if button is not None:
            button.setVisible(False)
    for button in page.findChildren(QPushButton):
        if button.text().startswith(('启动', '停止', '创建', '销毁', '诊断')):
            button.setVisible(False)
    video_card = page.findChild(QFrame, 'videoTransferCard')
    if video_card is not None:
        video_card.setVisible(False)

    self.sim_camera_start_button = simulation_snapshot['btn_camera_ros']
    self.sim_camera_stop_button = simulation_snapshot['btn_camera_stop']
    self.sim_radar_start_button = simulation_snapshot['btn_lidar']
    self.sim_radar_stop_button = simulation_snapshot['btn_lidar_stop']
    self.sim_localization_start_button = simulation_snapshot['btn_fast_lio_start']
    self.sim_localization_stop_button = simulation_snapshot['btn_fast_lio_stop']
    self.sim_video_start_button = simulation_snapshot['btn_video_start']
    self.sim_video_stop_button = simulation_snapshot['btn_video_stop']
    self.sim_video_status_dot = simulation_snapshot['dot_video']
    self.sim_video_card = video_card

    # The simulation log is the real standard log panel with simulation-only
    # wording and object names; its size, clear action and styling stay the
    # same as the real page.
    log_card = page.findChild(QFrame, 'sensorLogCard')
    log_view = simulation_snapshot['sensor_log_view']
    if log_card is not None:
        log_card.setObjectName('simulationSensorLogCard')
        log_title = log_card.findChild(QLabel, 'sensorLogTitle')
        if log_title is not None:
            log_title.setObjectName('simulationSensorLogTitle')
            log_title.setText('运行日志')
        # Remove the log card from the sensor content container to prevent it
        # from appearing in the ordered card list for test_simulation_sensor_page_orders_camera_lidar_and_tactile_sections
        parent = log_card.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().removeWidget(log_card)
        # Re-add it at the page level, not inside content container
        page_layout = page.layout()
        if page_layout is not None:
            page_layout.addWidget(log_card, 1)
    log_view.setObjectName('simulationSensorLog')
    self.simulation_sensor_log_card = log_card
    self.simulation_sensor_log_view = log_view

    # Keep the old controller lookups available, but all of these buttons are
    # hidden and no longer part of the visible interaction.
    self.sim_sensor_controls = simulation_snapshot['sim_sensor_controls']
    for button in self.sim_sensor_controls.values():
        button.setVisible(False)
    self.simulation_sensor_compatibility_widget = simulation_snapshot.get(
        'sim_sensor_compatibility_widget'
    )

    # Active aliases used by the existing simulation controller.  MainWindow
    # saves these maps before switching aliases back to the real page.
    self.sim_sensor_core_status = simulation_snapshot['sim_sensor_core_status']
    self.sensor_runtime_labels = self.simulation_sensor_runtime_labels
    self.sensor_camera_copy = self.simulation_sensor_camera_copy
    self.sensor_camera_grid = self.simulation_sensor_camera_grid
    self.sensor_camera_header_labels = self.simulation_sensor_camera_header_labels
    self.sensor_camera_frequency_header = self.simulation_sensor_camera_frequency_header
    self.sensor_lidar_title = self.simulation_sensor_lidar_title
    self.sensor_radar_copy = self.simulation_sensor_radar_copy
    self.sensor_localization_card = localization_card
    self.sensor_localization_copy = self.simulation_sensor_localization_copy
    self.sensor_localization_mode = self.sim_sensor_localization_mode
    self.simulation_sensor_camera_profile = self.sim_camera_profile
    self.simulation_sensor_tactile_profile = self.sim_tactile_profile

    # arena_sensor_panel 已经由上面的 line 108-118 处理过了，
    # 无需再次移动。simulation_snapshot 中的 arena_sensor_panel
    # 就是仿真页面应该使用的实例。
    self.arena_sensor_panel = simulation_snapshot.get('arena_sensor_panel')

    return page
