"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

import yaml

from ..constants import TACTILE_DRIVER_CONFIG
from ..tactile_widgets import TactileFlipSwitch
from openflex_tactile_driver.orientation import load_orientations
from ..main_window import (
    QCheckBox,
    QComboBox,
    QFont,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QTimer,
    QVBoxLayout,
    QWidget,
    Qt,
    StatusDot
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('sensorsPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 16, 28, 18)
    root.setSpacing(8)
    page_root = root

    heading = QHBoxLayout()
    title = QLabel('传感启动')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('配置相机、雷达、定位、触觉 · 等待 Isaac Sim 与控制核心')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    self.sensors_page_title = title
    self.sensors_subtitle = subtitle
    heading.addWidget(title)
    heading.addStretch(1)
    self.btn_simulation_sensor_refresh = self._button('刷新仿真状态', 'secondary')
    self.btn_simulation_sensor_refresh.setObjectName('simulationSensorRefreshButton')
    self.btn_simulation_sensor_refresh.clicked.connect(
        self._refresh_simulation_sensor_status
    )
    self.btn_simulation_sensor_refresh.setVisible(False)
    heading.addWidget(self.btn_simulation_sensor_refresh)
    root.addLayout(heading)
    root.addWidget(subtitle)

    # 这个状态标签只在仿真模式显示，真机模式隐藏
    self.sim_sensor_core_status = QLabel()
    self.sim_sensor_core_status.setObjectName('simulationSensorCoreStatus')
    self.sim_sensor_core_status.setWordWrap(True)
    self.sim_sensor_core_status.setStyleSheet('color: #708096;')
    self.sim_sensor_core_status.setVisible(False)
    root.addWidget(self.sim_sensor_core_status)

    self.sensor_content_container = QWidget()
    content_root = QVBoxLayout(self.sensor_content_container)
    content_root.setContentsMargins(0, 0, 0, 0)
    content_root.setSpacing(8)
    root.addWidget(self.sensor_content_container)
    root = content_root

    self.sim_sensor_controls = {}
    self.sim_sensor_rows = {}
    self.sim_sensor_configuration_controls = {}
    self.sim_sensor_frequency_controls = {}
    self.sim_sensor_status_labels = {}
    self.sim_sensor_preview_checks = {}
    self.sim_sensor_preview_labels = {}
    self.sim_sensor_topics = {}
    self.sim_sensor_preview_timers = {}
    self._simulation_camera_frames_received = set()
    self._simulation_camera_preview_timeouts = set()

    overview_card = QFrame()
    overview_card.setObjectName('sensorOverviewCard')
    self.sensor_overview_card = overview_card
    overview_layout = QHBoxLayout(overview_card)
    overview_layout.setContentsMargins(18, 8, 18, 8)
    overview_layout.setSpacing(18)
    overview_title = QLabel('运行状态')
    overview_title.setObjectName('cardTitle')
    overview_layout.addWidget(overview_title)
    self.sensor_runtime_labels = {}
    for key, label in (
        ('camera', '相机'),
        ('video', 'VR 图传'),
        ('lidar', '雷达'),
        ('fast_lio', '定位'),
        ('tactile', '柔电触觉'),
    ):
        status_group = QVBoxLayout()
        status_group.setSpacing(2)
        name_label = QLabel(label)
        name_label.setObjectName('cardCopy')
        status_label = QLabel('● 未检测')
        status_label.setObjectName(
            f"sensorRuntime{key.title().replace('_', '')}"
        )
        status_label.setStyleSheet('color: #9aa4b2;')
        self.sensor_runtime_labels[key] = status_label
        status_group.addWidget(name_label)
        status_group.addWidget(status_label)
        overview_layout.addLayout(status_group)
    overview_layout.addStretch(1)
    refresh_status = QLabel('自动检测 · 每 1 秒')
    refresh_status.setObjectName('sensorStatusAuto')
    refresh_status.setStyleSheet('color: #708096;')
    overview_layout.addWidget(refresh_status)
    # Keep the live status strip at the top of the sensor page so it is
    # visible before scrolling through the four sensor sections.
    root.addWidget(overview_card)

    device_row = QHBoxLayout()
    device_row.setSpacing(12)
    camera_card = QFrame()
    camera_card.setObjectName('sensorCameraCard')
    camera_layout = QVBoxLayout(camera_card)
    camera_layout.setContentsMargins(18, 10, 18, 10)
    camera_layout.setSpacing(5)
    camera_title = QLabel('相机传感')
    camera_title.setObjectName('cardTitle')
    camera_copy = QLabel('选择帧率与头部相机；一键应用会重启相机和图传，采集中不可切换。')
    camera_copy.setObjectName('cardCopy')
    camera_copy.setWordWrap(True)
    self.sensor_camera_copy = camera_copy
    self.sensor_camera_profile = QComboBox()
    self.sensor_camera_profile.setObjectName('sensorCameraProfile')
    self.sensor_camera_profile.addItem('相机传感 · 30 Hz', 'vla_30fps')
    self.sensor_camera_profile.addItem('相机传感 · 15 Hz', 'stable_15fps')
    self.sensor_camera_profile.addItem('相机传感 · 10 Hz', 'stable_10fps')
    self.sensor_head_camera = QComboBox()
    self.sensor_head_camera.setObjectName('sensorHeadCamera')
    self.sensor_head_camera.addItem('头部相机 · 自动识别（优先 USB 双目）', 'auto')
    self.sensor_head_camera.addItem('头部相机 · RealSense', 'realsense')
    self.sensor_head_camera.addItem('头部相机 · USB 双目', 'usb_stereo')
    self.sensor_head_camera.setToolTip('启动时识别接入设备；仅切换头部，保留双手和底盘配置。不在采集中自动热切换。')
    self.sensor_camera_frequency_header = QLabel('采集 Hz')
    self.sensor_camera_frequency_header.setObjectName('sensorCameraFrequencyHeader')
    self.sensor_camera_frequency_header.setVisible(False)
    camera_actions = QHBoxLayout()
    camera_actions.setSpacing(8)
    self.btn_camera_ros = self._button('启动相机', 'primary')
    self.btn_camera_ros.setToolTip('按所选帧率启动四路 ROS2 相机数据')
    self.btn_camera_ros.clicked.connect(self._on_start_camera_ros)
    self.btn_camera = self._button('诊断 Viewer', 'secondary')
    self.btn_camera.setVisible(False)
    self.btn_camera.clicked.connect(self._on_start_camera_viewer)
    self.btn_camera_stop = self._button('停止相机', 'danger')
    self.btn_camera_stop.setEnabled(False)
    self.btn_camera_stop.clicked.connect(self._on_stop_camera_viewer)
    self.btn_camera_apply = self._button('一键应用相机和 VR 图传', 'primary')
    self.btn_camera_apply.setObjectName('cameraApplyButton')
    self.btn_camera_apply.setToolTip('先停止旧图传和相机，再按当前选择启动；同步采集配置并确保 VR 网页服务运行。不启动本体控制。')
    self.btn_camera_apply.clicked.connect(self._on_apply_camera_and_video)
    camera_actions.addWidget(self.btn_camera_ros)
    camera_actions.addWidget(self.btn_camera)
    camera_actions.addWidget(self.btn_camera_stop)
    camera_actions.addWidget(self.btn_camera_apply)
    camera_actions.addStretch(1)
    camera_layout.addWidget(camera_title)
    camera_layout.addWidget(camera_copy)
    camera_layout.addWidget(self.sensor_camera_profile)
    camera_layout.addWidget(self.sensor_head_camera)

    camera_grid = QGridLayout()
    self.sensor_camera_grid = camera_grid
    camera_grid.setHorizontalSpacing(14)
    camera_grid.setVerticalSpacing(3)
    camera_grid.setColumnStretch(0, 1)
    self.sensor_camera_header_labels = {}
    for column, text in enumerate(('相机', '启用', '图传', '显示', '状态')):
        header = QLabel(text)
        header.setObjectName('cardCopy')
        header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter if column in (0, 4) else Qt.AlignCenter)
        camera_grid.addWidget(header, 0, column)
        self.sensor_camera_header_labels[column] = header
    camera_grid.addWidget(self.sensor_camera_frequency_header, 0, 5)
    for column, width in ((1, 48), (2, 58), (3, 58), (4, 92), (5, 72)):
        camera_grid.setColumnMinimumWidth(column, width)
    self.sensor_camera_header_labels[2].setVisible(False)
    camera_specs = (
        ('head', '头部相机', '/cam_head/color/image'),
        ('left', '左手相机', '/cam_left/color/image'),
        ('right', '右手相机', '/cam_right/color/image'),
        ('base', '底盘相机', '/cam_base/color/image'),
    )
    for row, (key, label, topic) in enumerate(camera_specs, start=1):
        name = QLabel(label)
        name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        enabled = QCheckBox()
        enabled.setObjectName(f'camera{key.title()}Enabled')
        enabled.setChecked(True)
        video = QCheckBox('图传')
        video.setObjectName(f'camera{key.title()}Video')
        # These are configuration choices, not runtime-only controls.
        # They must be selectable on the first GUI launch, before the
        # camera process is started.
        video.setEnabled(True)
        preview = QCheckBox('显示')
        preview.setObjectName(f'camera{key.title()}Preview')
        preview.setEnabled(True)
        status = QLabel('● 未检测')
        status.setObjectName(f'camera{key.title()}Status')
        status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status.setStyleSheet('color: #9aa4b2;')
        frequency = QComboBox()
        frequency.setObjectName(f'camera{key.title()}Frequency')
        for rate in (30, 15, 10, 5):
            frequency.addItem(f'{rate} Hz', float(rate))
        frequency.setVisible(False)
        self.camera_controls[key] = {
            'enabled': enabled, 'video': video, 'preview': preview,
            'status': status, 'topic': topic, 'frequency': frequency,
        }
        sensor_id = f'camera_{key}'
        self.sim_sensor_configuration_controls[sensor_id] = {
            'enabled': enabled,
            'frequency': frequency,
        }
        self.sim_sensor_frequency_controls[sensor_id] = frequency
        lifecycle = self._button('创建传感器', 'secondary')
        lifecycle.setObjectName(
            'simSensor' + ''.join(part.title() for part in sensor_id.split('_')) + 'Lifecycle'
        )
        lifecycle.setEnabled(False)
        lifecycle.setVisible(False)
        lifecycle.clicked.connect(
            lambda _checked=False, sensor=sensor_id:
            self._on_simulation_sensor_action(sensor)
        )
        camera_grid.addWidget(lifecycle, row, 1, alignment=Qt.AlignCenter)
        self.sim_sensor_controls[sensor_id] = lifecycle
        self.sim_sensor_status_labels[sensor_id] = status
        self.sim_sensor_preview_checks[sensor_id] = preview
        self.sim_sensor_topics[sensor_id] = topic
        preview_timer = QTimer(self)
        preview_timer.setSingleShot(True)
        preview_timer.setInterval(5000)
        preview_timer.timeout.connect(
            lambda sensor=sensor_id: self._on_simulation_camera_preview_timeout(sensor)
        )
        self.sim_sensor_preview_timers[sensor_id] = preview_timer
        enabled.toggled.connect(lambda checked, key=key: self._on_camera_enable_changed(key, checked))
        video.toggled.connect(lambda _checked: self._refresh_simulation_video_controls())
        preview.toggled.connect(
            lambda checked, key=key:
            self._on_sensor_camera_preview_toggled(key, checked)
        )
        camera_grid.addWidget(name, row, 0)
        camera_grid.addWidget(enabled, row, 1, alignment=Qt.AlignCenter)
        camera_grid.addWidget(video, row, 2, alignment=Qt.AlignCenter)
        camera_grid.addWidget(preview, row, 3, alignment=Qt.AlignCenter)
        camera_grid.addWidget(status, row, 4)
        camera_grid.addWidget(frequency, row, 5)
    camera_layout.addLayout(camera_grid)

    preview_row = QHBoxLayout()
    preview_row.setSpacing(6)
    for key, label, _topic in camera_specs:
        preview_label = QLabel('未选择预览')
        preview_label.setObjectName(f'camera{key.title()}PreviewImage')
        preview_label.setAlignment(Qt.AlignCenter)
        preview_label.setMinimumHeight(108)
        preview_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        preview_label.setMinimumWidth(150)
        preview_label.setStyleSheet(
            'background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;'
        )
        self.camera_preview_labels[key] = preview_label
        self.sim_sensor_preview_labels[f'camera_{key}'] = preview_label
        preview_row.addWidget(preview_label, 1)
    camera_layout.addLayout(preview_row)

    camera_layout.addLayout(camera_actions)
    device_row.addWidget(camera_card, 1)

    lidar_card = QFrame()
    lidar_card.setObjectName('sensorLidarCard')
    self.sensor_lidar_card = lidar_card
    lidar_layout = QVBoxLayout(lidar_card)
    lidar_layout.setContentsMargins(6, 4, 6, 4)
    lidar_layout.setSpacing(4)
    lidar_title = QLabel('Livox MID360S 雷达')
    lidar_title.setObjectName('cardTitle')
    self.sensor_lidar_title = lidar_title
    lidar_copy = QLabel('点云和 IMU 输入。')
    lidar_copy.setObjectName('cardCopy')
    lidar_copy.setWordWrap(True)
    self.lidar_copy = lidar_copy
    lidar_actions = QHBoxLayout()
    lidar_actions.setSpacing(8)
    self.btn_lidar = self._button('启动雷达', 'primary')
    self.btn_lidar.clicked.connect(self._on_start_lidar_viewer)
    self.btn_lidar_stop = self._button('停止', 'danger')
    self.btn_lidar_stop.setEnabled(False)
    self.btn_lidar_stop.clicked.connect(self._on_stop_lidar_viewer)
    lidar_actions.addWidget(self.btn_lidar)
    lidar_actions.addWidget(self.btn_lidar_stop)
    lidar_actions.addStretch(1)
    lidar_layout.addWidget(lidar_title)
    lidar_layout.addWidget(lidar_copy)
    lidar_sim_row = self._build_simulation_sensor_row(
        'lidar', 'Livox MID360S 雷达', '/openflex/livox_frame/lidar'
    )
    imu_sim_row = self._build_simulation_sensor_row('imu', 'IMU', '/livox/imu')
    self.sim_sensor_rows['lidar'] = lidar_sim_row
    self.sim_sensor_rows['imu'] = imu_sim_row
    self.sim_sensor_topics.update({
        'lidar': '/openflex/livox_frame/lidar',
        'imu': '/livox/imu',
    })
    lidar_layout.addWidget(lidar_sim_row)
    lidar_layout.addWidget(imu_sim_row)
    lidar_layout.addLayout(lidar_actions)
    tactile_card = QFrame()
    tactile_card.setObjectName('sensorTactileCard')
    tactile_layout = QVBoxLayout(tactile_card)
    tactile_layout.setContentsMargins(18, 10, 18, 10)
    tactile_layout.setSpacing(5)
    tactile_title = QLabel('触觉传感')
    tactile_title.setObjectName('cardTitle')
    tactile_copy = QLabel('柔电触觉采集与热力图、点阵图预览。')
    tactile_copy.setObjectName('cardCopy')
    tactile_copy.setWordWrap(True)
    self.sensor_tactile_copy = tactile_copy
    tactile_layout.addWidget(tactile_title)
    tactile_layout.addWidget(tactile_copy)
    self.sim_sensor_tactile_notice = QLabel(
        '仿真触觉代理使用 Isaac Lab ContactSensor；当前 Worker 尚未接入代理采样，'
        '启用后会在启动前明确阻断，不会伪装成真实柔电阵列。'
    )
    self.sim_sensor_tactile_notice.setObjectName('simulationSensorTactileNotice')
    self.sim_sensor_tactile_notice.setWordWrap(True)
    self.sim_sensor_tactile_notice.setStyleSheet('color: #708096;')
    self.sim_sensor_tactile_notice.setVisible(False)
    tactile_layout.addWidget(self.sim_sensor_tactile_notice)
    self.sim_tactile_controls = {}
    self.sim_sensor_tactile_panel = QWidget()
    self.sim_sensor_tactile_panel.setObjectName('simulationTactileControls')
    sim_tactile_panel_layout = QVBoxLayout(self.sim_sensor_tactile_panel)
    sim_tactile_panel_layout.setContentsMargins(0, 0, 0, 0)
    sim_tactile_grid = QGridLayout()
    for row, (sensor_id, label) in enumerate((
        ('tactile_proxy_left_inner', '左手接触代理'),
        ('tactile_proxy_left_outer', '左手外侧接触代理'),
        ('tactile_proxy_right_inner', '右手接触代理'),
        ('tactile_proxy_right_outer', '右手外侧接触代理'),
    )):
        enabled = QCheckBox(label)
        enabled.setObjectName(f'{sensor_id}Enabled')
        enabled.setChecked(False)
        enabled.setVisible(False)
        frequency = QComboBox()
        frequency.setObjectName(f'{sensor_id}Frequency')
        for rate in (30, 15, 10, 5):
            frequency.addItem(f'{rate} Hz', float(rate))
        frequency.setVisible(False)
        sim_tactile_grid.addWidget(enabled, row // 2, (row % 2) * 2)
        sim_tactile_grid.addWidget(frequency, row // 2, (row % 2) * 2 + 1)
        self.sim_tactile_controls[sensor_id] = {
            'enabled': enabled,
            'frequency': frequency,
        }
    sim_tactile_panel_layout.addLayout(sim_tactile_grid)
    tactile_layout.addWidget(self.sim_sensor_tactile_panel)

    self.sensor_tactile_hardware_panel = QWidget()
    tactile_hardware_layout = QVBoxLayout(self.sensor_tactile_hardware_panel)
    tactile_hardware_layout.setContentsMargins(0, 0, 0, 0)
    tactile_hardware_layout.setSpacing(5)
    self.sensor_tactile_profile = QComboBox()
    self.sensor_tactile_profile.setObjectName('sensorTactileProfile')
    for label, profile_id, rate in (
        ('触觉传感 · 30 Hz', 'rate_30hz', 30),
        ('触觉传感 · 15 Hz', 'rate_15hz', 15),
        ('触觉传感 · 10 Hz', 'rate_10hz', 10),
    ):
        self.sensor_tactile_profile.addItem(label, {'id': profile_id, 'rate': rate})
    self.sensor_tactile_profile.currentIndexChanged.connect(
        self._on_tactile_profile_changed
    )
    tactile_hardware_layout.addWidget(self.sensor_tactile_profile)
    tactile_grid = QGridLayout()
    tactile_grid.setHorizontalSpacing(14)
    tactile_grid.setVerticalSpacing(3)
    tactile_grid.setColumnStretch(0, 1)
    for column, text in enumerate(('传感器', '启用', '显示', '状态', '上下翻转', '左右翻转', '显示模式')):
        header = QLabel(text)
        header.setObjectName('cardCopy')
        header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter if column in (0, 3) else Qt.AlignCenter)
        tactile_grid.addWidget(header, 0, column)
    for column, width in ((1, 48), (2, 58), (3, 92)):
        tactile_grid.setColumnMinimumWidth(column, width)
    tactile_specs = (
        ('l_l_inner', '左手内侧左', '/tactile/l_l_inner/frame', True),
        ('l_r_inner', '左手内侧右', '/tactile/l_r_inner/frame', True),
        ('r_l_inner', '右手内侧左', '/tactile/r_l_inner/frame', True),
        ('r_r_inner', '右手内侧右', '/tactile/r_r_inner/frame', True),
    )
    try:
        with open(TACTILE_DRIVER_CONFIG, encoding='utf-8') as stream:
            tactile_config = (yaml.safe_load(stream) or {}).get('sensors', {})
    except (OSError, yaml.YAMLError):
        tactile_config = {}
    try:
        saved_orientations = load_orientations()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        saved_orientations = {}
        QTimer.singleShot(0, lambda message=str(exc): self._sensor_log_err(message))
    tactile_grid.setColumnMinimumWidth(4, 86)
    tactile_grid.setColumnMinimumWidth(5, 86)
    tactile_grid.setColumnMinimumWidth(6, 86)
    for row, (key, label, topic, default_enabled) in enumerate(tactile_specs, start=1):
        name = QLabel(label)
        name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        enabled = QCheckBox()
        enabled.setObjectName(f'tactile{key.title().replace("_", "")}Enabled')
        default_enabled = self.settings.value(
            f'tactile/{key}/enabled', default_enabled, type=bool,
        )
        enabled.setChecked(default_enabled)
        flips = []
        for axis, checked in zip(('ud', 'lr'), saved_orientations.get(key, (False, False))):
            switch = TactileFlipSwitch()
            switch.setObjectName(f'tactile{key.title().replace("_", "")}Flip{axis.upper()}')
            switch.setAccessibleName(f'{label} ' + ('上下翻转' if axis == 'ud' else '左右翻转'))
            switch.setChecked(checked)
            switch.setEnabled(False)
            switch.setToolTip('启动触觉后可实时调整；确认后保存方向')
            switch.toggled.connect(lambda _checked, key=key: self._on_tactile_flip_changed(key))
            flips.append(switch)
        display = QCheckBox('显示')
        display.setObjectName(f'tactile{key.title().replace("_", "")}Preview')
        display.setEnabled(default_enabled)
        display_mode = TactileFlipSwitch()
        display_mode.setObjectName(f'tactile{key.title().replace("_", "")}DisplayMode')
        display_mode.setAccessibleName(f'{label} 显示模式')
        display_mode.setToolTip('左侧：热力图；右侧：点阵图（红框标出接触区域，红箭头指向接触中心）')
        display_mode.setChecked(False)
        display_mode.toggled.connect(
            lambda checked, key=key: self._on_tactile_display_mode_changed(key, checked)
        )
        status = QLabel('● 未检测')
        status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status.setStyleSheet('color: #9aa4b2;')
        self.tactile_controls[key] = {
            'enabled': enabled, 'display': display, 'status': status,
            'topic': topic,
            'port': str(tactile_config.get(key, {}).get('port', '')),
            'flip_ud': flips[0], 'flip_lr': flips[1],
            'display_mode': display_mode,
        }
        enabled.toggled.connect(
            lambda checked, key=key: self._on_tactile_enable_changed(key, checked)
        )
        display.toggled.connect(lambda _checked: self._sync_tactile_preview())
        tactile_grid.addWidget(name, row, 0)
        tactile_grid.addWidget(enabled, row, 1, alignment=Qt.AlignCenter)
        tactile_grid.addWidget(display, row, 2, alignment=Qt.AlignCenter)
        tactile_grid.addWidget(status, row, 3)
        tactile_grid.addWidget(flips[0], row, 4, alignment=Qt.AlignCenter)
        tactile_grid.addWidget(flips[1], row, 5, alignment=Qt.AlignCenter)
        tactile_grid.addWidget(display_mode, row, 6, alignment=Qt.AlignCenter)
    tactile_hardware_layout.addLayout(tactile_grid)
    tactile_preview_grid = QGridLayout()
    tactile_preview_grid.setHorizontalSpacing(10)
    tactile_preview_grid.setVerticalSpacing(6)
    tactile_preview_grid.setColumnStretch(0, 1)
    tactile_preview_grid.setColumnStretch(1, 1)
    for index, (key, label, _topic, _default_enabled) in enumerate(tactile_specs):
        preview_panel = QWidget()
        preview_panel_layout = QVBoxLayout(preview_panel)
        preview_panel_layout.setContentsMargins(0, 0, 0, 0)
        preview_panel_layout.setSpacing(3)
        preview_panel_layout.addWidget(QLabel(label))
        preview_label = QLabel('未选择预览')
        preview_label.setObjectName(f'tactile{key.title().replace("_", "")}PreviewImage')
        preview_label.setAlignment(Qt.AlignCenter)
        preview_label.setFixedSize(384, 144)
        preview_label.setStyleSheet(
            'background: #dfe5ec; color: #63748b; border: 1px solid #c8d2df;'
        )
        self.tactile_preview_labels[key] = preview_label
        preview_panel_layout.addWidget(preview_label)
        tactile_preview_grid.addWidget(preview_panel, index // 2, index % 2)
    tactile_hardware_layout.addLayout(tactile_preview_grid)
    tactile_color_scale = QLabel()
    tactile_color_scale.setFixedHeight(10)
    tactile_color_scale.setAlignment(Qt.AlignCenter)
    tactile_color_scale.setToolTip('触觉强度颜色：由弱到强')
    tactile_color_scale.setStyleSheet(
        'border-bottom: 10px solid; border-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, '
        'stop:0 #440154, stop:0.25 #3b528b, stop:0.5 #21918c, stop:0.75 #5ec962, stop:1 #fde725);'
    )
    tactile_hardware_layout.addWidget(tactile_color_scale)
    self.dot_tactile = StatusDot()
    tactile_status = QLabel()
    tactile_status.setObjectName('sensorTactileDriverStatus')
    self.dot_tactile.bind_status_label(tactile_status, {
        'idle': '触觉待启动',
        'running': '触觉驱动运行中',
        'error': '触觉驱动异常',
    })
    tactile_actions = QHBoxLayout()
    tactile_actions.setObjectName('sensorTactileActions')
    tactile_actions.addWidget(self.dot_tactile)
    tactile_actions.addWidget(tactile_status)
    tactile_actions.addStretch(1)
    self.btn_tactile_start = self._button('启动触觉', 'primary')
    self.btn_tactile_start.setObjectName('sensorTactileStartButton')
    self.btn_tactile_start.clicked.connect(self._on_start_tactile)
    self.btn_tactile_confirm = self._button('确认', 'secondary')
    self.btn_tactile_confirm.setObjectName('sensorTactileConfirmButton')
    self.btn_tactile_confirm.setEnabled(False)
    self.btn_tactile_confirm.setToolTip('松开触觉面；确认方向并重新建立基线，成功后保存')
    self.btn_tactile_confirm.clicked.connect(self._on_confirm_tactile_orientation)
    self.btn_tactile_stop = self._button('停止', 'danger')
    self.btn_tactile_stop.setObjectName('sensorTactileStopButton')
    self.btn_tactile_stop.setEnabled(False)
    self.btn_tactile_stop.clicked.connect(self._on_stop_tactile)
    tactile_actions.addWidget(self.btn_tactile_start)
    tactile_actions.addWidget(self.btn_tactile_confirm)
    tactile_actions.addWidget(self.btn_tactile_stop)
    tactile_hardware_layout.addLayout(tactile_actions)
    tactile_layout.addWidget(self.sensor_tactile_hardware_panel)
    processing_row = QHBoxLayout()
    processing_row.setSpacing(8)
    processing_row.addWidget(lidar_card, 1)

    video_card = QFrame()
    video_card.setObjectName('videoTransferCard')
    video_layout = QVBoxLayout(video_card)
    video_layout.setContentsMargins(18, 14, 18, 16)
    video_layout.setSpacing(8)
    video_title = QLabel('VR 图传')
    video_title.setObjectName('cardTitle')
    video_copy = QLabel('复用已启动的 ROS 2 相机话题，只负责编码并发送到 VR，不会重复启动相机。')
    video_copy.setObjectName('cardCopy')
    video_copy.setWordWrap(True)
    self.dot_video = StatusDot()
    video_status_row = QHBoxLayout()
    video_status = QLabel()
    video_status.setObjectName('statusText')
    self.dot_video.bind_status_label(video_status, {
        'idle': '图传待启动',
        'running': '图传运行中',
        'error': '图传异常',
    })
    video_status_row.addWidget(self.dot_video)
    video_status_row.addWidget(video_status)
    video_status_row.addStretch(1)

    source_row = QHBoxLayout()
    source_row.setSpacing(7)
    self.btn_video_head = self._button('头部画面', 'secondary')
    self.btn_video_left = self._button('左手画面', 'secondary')
    self.btn_video_right = self._button('右手画面', 'secondary')
    for button in (self.btn_video_head, self.btn_video_left, self.btn_video_right):
        button.setObjectName('videoSourceButton')
        button.setCheckable(True)
        button.setChecked(False)
        source_row.addWidget(button)

    video_actions = QHBoxLayout()
    self.btn_video_start = self._button('启动图传', 'primary')
    self.btn_video_start.setEnabled(False)
    self.btn_video_start.clicked.connect(self._on_start_video)
    self.btn_video_stop = self._button('停止图传', 'danger')
    self.btn_video_stop.setEnabled(False)
    self.btn_video_stop.clicked.connect(self._on_stop_video)
    video_actions.addWidget(self.btn_video_start)
    video_actions.addWidget(self.btn_video_stop)
    video_actions.addStretch(1)
    video_layout.addWidget(video_title)
    video_layout.addWidget(video_copy)
    video_layout.addLayout(video_status_row)
    video_layout.addLayout(source_row)
    video_layout.addLayout(video_actions)
    video_card.setVisible(False)
    video_card.setParent(camera_card)
    camera_layout.addWidget(video_card)
    # Compatibility aliases: VR source controls now live in each camera row.
    self.btn_video_head = self.camera_controls['head']['video']
    self.btn_video_left = self.camera_controls['left']['video']
    self.btn_video_right = self.camera_controls['right']['video']
    self.btn_video_base = self.camera_controls['base']['video']
    camera_actions.addWidget(self.btn_video_start)
    camera_actions.addWidget(self.btn_video_stop)
    device_row.removeWidget(camera_card)
    root.addWidget(camera_card)

    localization_card = QFrame()
    localization_card.setObjectName('sensorLocalizationCard')
    self.sensor_localization_card = localization_card
    localization_layout = QVBoxLayout(localization_card)
    localization_layout.setContentsMargins(6, 4, 6, 4)
    localization_layout.setSpacing(4)
    localization_title = QLabel('FAST-LIO 定位 / 建图')
    localization_title.setObjectName('cardTitle')
    localization_copy = QLabel('依赖雷达；选择导航定位或建图模式。')
    localization_copy.setObjectName('cardCopy')
    localization_copy.setWordWrap(True)
    self.sensor_localization_copy = localization_copy
    self.sim_localization_source_combo = QComboBox()
    self.sim_localization_source_combo.setObjectName('simulationLocalizationSource')
    self.sim_localization_source_combo.addItem('Isaac Lab 真值里程计', 'ground_truth')
    self.sim_localization_source_combo.addItem('FAST-LIO2（需雷达 + IMU）', 'fastlio2')
    self.sim_localization_source_combo.setVisible(False)
    localization_layout.addWidget(self.sim_localization_source_combo)
    self.sim_localization_frequency_combo = QComboBox()
    self.sim_localization_frequency_combo.setObjectName('simulationLocalizationFrequency')
    for rate in (30, 15, 10, 5):
        self.sim_localization_frequency_combo.addItem(f'{rate} Hz', float(rate))
    self.sim_localization_frequency_combo.setVisible(False)
    localization_layout.addWidget(self.sim_localization_frequency_combo)
    localization_actions = QHBoxLayout()
    localization_actions.setSpacing(8)
    self.sensor_localization_mode = QComboBox()
    self.sensor_localization_mode.setObjectName('sensorLocalizationMode')
    self.sensor_localization_mode.addItem('FAST-LIO2 · 导航定位（推荐）', 'navigation')
    self.sensor_localization_mode.addItem('FAST-LIO2 · 建图', 'mapping')
    self.btn_fast_lio_start = self._button('启动定位', 'primary')
    self.btn_fast_lio_start.clicked.connect(self._on_start_fast_lio)
    self.btn_fast_lio_stop = self._button('停止', 'danger')
    self.btn_fast_lio_stop.setEnabled(False)
    self.btn_fast_lio_stop.clicked.connect(self._on_stop_fast_lio)
    localization_actions.addWidget(self.sensor_localization_mode, 1)
    localization_actions.addWidget(self.btn_fast_lio_start)
    localization_actions.addWidget(self.btn_fast_lio_stop)
    localization_layout.addWidget(localization_title)
    localization_layout.addWidget(localization_copy)
    localization_layout.addLayout(localization_actions)
    processing_row.addWidget(localization_card, 1)
    radar_card = QFrame()
    radar_card.setObjectName('sensorRadarCard')
    radar_layout = QVBoxLayout(radar_card)
    radar_layout.setContentsMargins(18, 10, 18, 10)
    radar_layout.setSpacing(5)
    radar_title = QLabel('雷达传感')
    radar_title.setObjectName('cardTitle')
    radar_copy = QLabel('雷达启动后，可启动 FAST-LIO 定位或建图。')
    radar_copy.setObjectName('cardCopy')
    radar_copy.setWordWrap(True)
    self.sensor_radar_copy = radar_copy
    radar_layout.addWidget(radar_title)
    radar_layout.addWidget(radar_copy)
    radar_layout.addLayout(processing_row)
    # The two controls share one visual panel; their object names remain
    # stable for integrations and tests.
    root.addWidget(radar_card)
    root.addWidget(tactile_card)

    sensor_log_card, self.sensor_log_view, _ = self._build_log_panel(
        '传感器日志', 'sensorLogCard', 'sensorLog',
        '真机传感器启动、仿真传感器生命周期、ROS 2 图像接收状态和错误信息将在这里显示。',
        title_name='sensorLogTitle',
    )
    self.sensor_log_view.setMinimumHeight(300)
    # Add log card at page level, not inside content container
    page_root.addWidget(sensor_log_card, 1)
    self._refresh_simulation_sensor_controls()
    return page
