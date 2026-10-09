"""Compact, hardware-independent widgets for the sensing/recording workflow."""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout,
    QToolButton, QLineEdit, QComboBox, QSpinBox, QCheckBox, QTextEdit,
    QProgressBar, QSizePolicy,
)


class Disclosure(QFrame):
    """A keyboard-accessible disclosure that retains its content when collapsed."""

    def __init__(self, title, name):
        super().__init__()
        self.setObjectName(name)
        self.setProperty('workflowCard', True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)
        self.toggle = QToolButton()
        self.toggle.setObjectName('disclosureToggle')
        self.toggle.setText(title)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.RightArrow)
        self.toggle.setMinimumHeight(30)
        self.toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 2, 0, 8)
        self.content_layout.setSpacing(10)
        layout.addWidget(self.toggle)
        layout.addWidget(self.content)
        self.content.hide()
        self.toggle.toggled.connect(self.set_expanded)

    def set_expanded(self, expanded):
        self.toggle.setChecked(expanded)
        self.toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.content.setVisible(expanded)


def label(text, name='workflowCopy'):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


def card(name):
    widget = QFrame()
    widget.setObjectName(name)
    widget.setProperty('workflowCard', True)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)
    return widget, layout


def field(text, name):
    widget = QLineEdit(text)
    widget.setObjectName(name)
    widget.setMinimumWidth(80)
    widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return widget


def build_sensors_page(w):
    page = QWidget()
    page.setObjectName('sensorsPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 22, 28, 24)
    root.setSpacing(12)
    heading = QHBoxLayout()
    heading.addWidget(label('传感启动', 'pageTitle'))
    heading.addStretch()
    refresh = w._button('刷新状态', 'secondary')
    refresh.setObjectName('sensorStatusRefresh')
    refresh.clicked.connect(w._refresh_sensor_runtime_statuses)
    heading.addWidget(refresh)
    go = w._button('前往数据采集 →', 'secondary')
    go.clicked.connect(lambda: w._set_page(2))
    heading.addWidget(go)
    root.addLayout(heading)
    root.addWidget(label('相机独立启动；定位需要雷达就绪。'))

    w.sensor_runtime_labels = {}

    def device(name, title, description, key):
        widget, layout = card(name)
        row = QHBoxLayout()
        row.addWidget(label(title, 'cardTitle'))
        row.addStretch()
        status = label('● 未检测', f"sensorRuntime{key.title().replace('_', '')}")
        status.setToolTip('检查 ROS 话题是否存在；不代表实际帧率或数据质量已通过验证。')
        w.sensor_runtime_labels[key] = status
        row.addWidget(status)
        layout.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(label(description), 1)
        layout.addLayout(row)
        root.addWidget(widget)
        return layout, row

    camera_layout, actions = device(
        'sensorCameraCard', '四路相机', 'RealSense · 头部 / 左腕 / 右腕 / 底盘', 'camera')
    w.sensor_camera_profile = QComboBox()
    w.sensor_camera_profile.setObjectName('sensorCameraProfile')
    w.sensor_camera_profile.addItem('标准 · 30 FPS', 'vla_30fps')
    w.sensor_camera_profile.addItem('稳定 · 15 FPS', 'stable_15fps')
    w.sensor_camera_profile.setToolTip('与数据采集页共享相机方案；运行期间不可切换。')
    actions.addWidget(w.sensor_camera_profile)
    w.btn_camera_ros = w._button('启动相机', 'primary')
    w.btn_camera_ros.clicked.connect(w._on_start_camera_ros)
    w.btn_camera_stop = w._button('停止', 'danger')
    w.btn_camera_stop.setEnabled(False)
    w.btn_camera_stop.clicked.connect(w._on_stop_camera_viewer)
    actions.addWidget(w.btn_camera_ros)
    actions.addWidget(w.btn_camera_stop)

    _, actions = device('sensorLidarCard', '激光雷达', 'Livox MID360S · 点云与 IMU', 'lidar')
    w.btn_lidar = w._button('启动雷达', 'primary')
    w.btn_lidar.clicked.connect(w._on_start_lidar_viewer)
    w.btn_lidar_stop = w._button('停止', 'danger')
    w.btn_lidar_stop.setEnabled(False)
    w.btn_lidar_stop.clicked.connect(w._on_stop_lidar_viewer)
    actions.addWidget(w.btn_lidar)
    actions.addWidget(w.btn_lidar_stop)

    _, actions = device('sensorLocalizationCard', '定位', 'FAST-LIO2 · 依赖雷达', 'fast_lio')
    w.sensor_localization_mode = QComboBox()
    w.sensor_localization_mode.setObjectName('sensorLocalizationMode')
    w.sensor_localization_mode.addItem('导航定位', 'navigation')
    w.sensor_localization_mode.addItem('建图模式', 'mapping')
    actions.addWidget(w.sensor_localization_mode)
    w.btn_fast_lio_start = w._button('启动定位', 'primary')
    w.btn_fast_lio_start.setToolTip('启动前检查雷达点云与 IMU。')
    w.btn_fast_lio_start.clicked.connect(w._on_start_fast_lio)
    w.btn_fast_lio_stop = w._button('停止', 'danger')
    w.btn_fast_lio_stop.setEnabled(False)
    w.btn_fast_lio_stop.clicked.connect(w._on_stop_fast_lio)
    actions.addWidget(w.btn_fast_lio_start)
    actions.addWidget(w.btn_fast_lio_stop)

    w.sensor_diagnostics = Disclosure('诊断工具', 'sensorDiagnostics')
    diagnostic_row = QHBoxLayout()
    diagnostic_row.addWidget(label('Viewer 需独占相机，请先停止相机驱动。'), 1)
    w.btn_camera = w._button('打开 RealSense Viewer', 'secondary')
    w.btn_camera.clicked.connect(w._on_start_camera_viewer)
    diagnostic_row.addWidget(w.btn_camera)
    w.sensor_diagnostics.content_layout.addLayout(diagnostic_row)
    w.sensor_diagnostics.content_layout.addWidget(label('雷达话题：/livox/lidar · /livox/imu'))
    root.addWidget(w.sensor_diagnostics)

    w.sensor_log_section = Disclosure('运行日志', 'sensorLogCard')
    w.sensor_log_view = QTextEdit()
    w.sensor_log_view.setObjectName('sensorLog')
    w.sensor_log_view.setReadOnly(True)
    w.sensor_log_view.document().setMaximumBlockCount(3000)
    w.sensor_log_view.setMinimumHeight(180)
    clear = w._button('清空日志', 'text')
    clear.clicked.connect(w.sensor_log_view.clear)
    w.sensor_log_section.content_layout.addWidget(w.sensor_log_view)
    w.sensor_log_section.content_layout.addWidget(clear, 0, Qt.AlignRight)
    root.addWidget(w.sensor_log_section)
    root.addStretch()
    return page


def build_collection_page(w, profiles, workspace, camera_config):
    import os

    page = QWidget()
    page.setObjectName('dataCollectionPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 22, 28, 20)
    root.setSpacing(14)
    root.addWidget(label('数据采集', 'pageTitle'))

    content = QWidget()
    columns = QGridLayout(content)
    columns.setContentsMargins(0, 0, 4, 0)
    columns.setHorizontalSpacing(16)
    columns.setVerticalSpacing(12)
    columns.setColumnStretch(0, 3)
    columns.setColumnStretch(1, 2)

    w.data_config_card, config = card('dataTaskCard')
    config.addWidget(label('采集配置', 'cardTitle'))
    form = QGridLayout()
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(12)
    form.setColumnStretch(1, 1)
    w.combo_data_profile = QComboBox()
    w.combo_data_profile.setObjectName('dataCollectionProfile')
    for profile in profiles:
        w.combo_data_profile.addItem(profile['label'], profile['id'])
    form.addWidget(label('采集方案'), 0, 0)
    form.addWidget(w.combo_data_profile, 0, 1)
    w.edit_data_repo = field('1024201092WYH/pick_TEST01', 'dataRepoId')
    w.edit_data_repo.setPlaceholderText('用户名 / 数据集名称')
    w.edit_data_repo.setToolTip('格式：用户名/数据集名称；本页默认仅保存到本地。')
    w.edit_data_task = field('grasp_test01', 'dataTask')
    w.edit_data_task.setPlaceholderText('例如：抓取蓝色方块')
    w.edit_data_output_dir = field(os.path.join(workspace, 'datasets'), 'dataOutputDirectory')
    for row, (title, widget) in enumerate([
        ('数据集', w.edit_data_repo), ('任务描述', w.edit_data_task),
        ('保存位置', w.edit_data_output_dir),
    ], 1):
        form.addWidget(label(title), row, 0)
        if widget is w.edit_data_output_dir:
            path_row = QHBoxLayout()
            path_row.setSpacing(6)
            path_row.addWidget(widget, 1)
            browse = w._button('浏览', 'secondary')
            browse.setObjectName('dataOutputBrowseButton')
            browse.clicked.connect(w._on_choose_data_output_dir)
            path_row.addWidget(browse)
            form.addLayout(path_row, row, 1)
        else:
            form.addWidget(widget, row, 1)
    config.addLayout(form)
    w.data_output_preview = label('', 'dataOutputPreview')
    w.data_output_preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
    config.addWidget(w.data_output_preview)
    numbers = QGridLayout()
    for col, (title, attr, name, value, low, high, suffix) in enumerate([
        ('目标回合', 'spin_data_episodes', 'dataEpisodes', 31, 1, 9999, ' 回合'),
        ('每回合', 'spin_data_episode_time', 'dataEpisodeTime', 70, 1, 3600, ' 秒'),
        ('复位间隔', 'spin_data_reset_time', 'dataResetTime', 50, 0, 3600, ' 秒'),
    ]):
        spin = QSpinBox()
        spin.setObjectName(name)
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(suffix)
        setattr(w, attr, spin)
        numbers.addWidget(label(title), 0, col)
        numbers.addWidget(spin, 1, col)
        numbers.setColumnStretch(col, 1)
    config.addLayout(numbers)
    w.data_profile_description = label('', 'dataProfileDescription')
    config.addWidget(w.data_profile_description)

    w.data_advanced_section = Disclosure('高级设置', 'dataAdvancedSettings')
    advanced = w.data_advanced_section.content_layout
    for title, attr, name, default, callback in [
        ('数据结构（Schema）', 'edit_data_schema', 'dataSchemaConfig',
         os.path.join(workspace, 'src', 'openflex_vla', 'config', 'schemas', 'chassis_lio_act_vel_base.yaml'), w._on_choose_data_schema),
        ('相机配置', 'edit_data_camera', 'dataCameraConfig', camera_config, w._on_choose_data_camera),
    ]:
        advanced.addWidget(label(title))
        row = QHBoxLayout()
        edit = field(default, name)
        edit.setToolTip(default)
        setattr(w, attr, edit)
        row.addWidget(edit, 1)
        browse = w._button('浏览', 'secondary')
        browse.setObjectName('dataSchemaBrowseButton' if attr == 'edit_data_schema' else 'dataCameraBrowseButton')
        browse.clicked.connect(callback)
        row.addWidget(browse)
        advanced.addLayout(row)
    w.data_profile_dependencies = label('', 'dataProfileDependencies')
    advanced.addWidget(w.data_profile_dependencies)
    w.spin_data_fps = QSpinBox()
    w.spin_data_fps.setObjectName('dataFps')
    w.spin_data_fps.setRange(1, 240)
    w.spin_data_fps.setValue(30)
    w.spin_data_fps.setSuffix(' FPS')
    fps_row = QHBoxLayout()
    fps_row.addWidget(label('记录帧率'), 1)
    fps_row.addWidget(w.spin_data_fps)
    advanced.addLayout(fps_row)
    w.combo_data_action = QComboBox()
    w.combo_data_action.setObjectName('dataActionMode')
    w.combo_data_action.addItem('仅记录（推荐）', 'record_only')
    w.combo_data_action.addItem('记录并发送动作', 'send_actions')
    advanced.addWidget(label('采集程序控制权限'))
    advanced.addWidget(w.combo_data_action)
    w.chk_data_display = QCheckBox('显示图像预览')
    w.chk_data_display.setObjectName('dataDisplayPreview')
    w.chk_data_display.setChecked(True)
    advanced.addWidget(w.chk_data_display)
    config.addWidget(w.data_advanced_section)
    config.addStretch()
    columns.addWidget(w.data_config_card, 0, 0, Qt.AlignTop)

    right = QWidget()
    right_layout = QVBoxLayout(right)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(12)
    controls, controls_layout = card('dataCollectionControls')
    controls_layout.addWidget(label('录制状态', 'cardTitle'))
    controls_layout.addWidget(label('已保存回合'))
    w.data_saved_count = label('0 / 31', 'dataSavedCount')
    controls_layout.addWidget(w.data_saved_count)
    w.data_progress_bar = QProgressBar()
    w.data_progress_bar.setObjectName('dataProgressBar')
    w.data_progress_bar.setTextVisible(False)
    w.data_progress_bar.setFixedHeight(6)
    controls_layout.addWidget(w.data_progress_bar)
    w.data_collection_progress = label('', 'dataCollectionProgress')
    controls_layout.addWidget(w.data_collection_progress)
    controls_layout.addWidget(label('→ 保存本回合　← 放弃重录\nEsc 停止（丢弃未保存回合）', 'dataShortcutHint'))
    right_layout.addWidget(controls)

    conditions, conditions_layout = card('dataCollectionConditions')
    header = QHBoxLayout()
    header.addWidget(label('状态检查', 'cardTitle'), 1)
    w.btn_data_collection_check = w._button('检查', 'secondary')
    w.btn_data_collection_check.setObjectName('dataCollectionCheckButton')
    w.btn_data_collection_check.clicked.connect(w._on_data_preflight)
    header.addWidget(w.btn_data_collection_check)
    conditions_layout.addLayout(header)
    w.data_condition_labels = {}
    for key, title in [('schema', '配置文件'), ('wholebody', '整机控制'),
                       ('camera', '相机'), ('lidar', '雷达'), ('fast_lio', '定位')]:
        row = QHBoxLayout()
        row.addWidget(label(title), 1)
        state = label('● 未检查', f'dataCondition{key.title().replace("_", "")}')
        state.setProperty('state', 'unknown')
        row.addWidget(state)
        conditions_layout.addLayout(row)
        w.data_condition_labels[key] = state
    w.data_collection_status = label('开始前将自动检查配置与设备。', 'dataCollectionStatus')
    conditions_layout.addWidget(w.data_collection_status)
    jump = w._button('前往传感启动 →', 'text')
    jump.clicked.connect(lambda: w._set_page(1))
    conditions_layout.addWidget(jump, 0, Qt.AlignLeft)
    right_layout.addWidget(conditions)
    right_layout.addStretch()
    columns.addWidget(right, 0, 1, Qt.AlignTop)

    w.data_log_section = Disclosure('采集日志', 'dataLogSection')
    w.data_collection_log = QTextEdit()
    w.data_collection_log.setObjectName('dataCollectionLog')
    w.data_collection_log.setReadOnly(True)
    w.data_collection_log.document().setMaximumBlockCount(2000)
    w.data_collection_log.setMinimumHeight(180)
    w.data_log_section.content_layout.addWidget(w.data_collection_log)
    columns.addWidget(w.data_log_section, 1, 0, 1, 2)
    columns.setRowStretch(2, 1)
    w.data_collection_scroll = w._scroll_page(content)
    w.data_collection_scroll.setObjectName('dataCollectionScroll')
    w.data_collection_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    root.addWidget(w.data_collection_scroll, 1)

    footer, footer_layout = card('dataCollectionActionBar')
    row = QHBoxLayout()
    row.setSpacing(12)
    w.data_action_summary = label('', 'dataActionSummary')
    row.addWidget(w.data_action_summary, 1)
    w.btn_data_collection_start = w._button('开始采集', 'primary')
    w.btn_data_collection_start.setObjectName('dataCollectionStartButton')
    w.btn_data_collection_start.setToolTip('自动检查配置和设备，通过后开始采集。')
    w.btn_data_collection_start.clicked.connect(w._on_start_data_collection)
    w.btn_data_collection_stop = w._button('停止采集', 'danger')
    w.btn_data_collection_stop.setObjectName('dataCollectionStopButton')
    w.btn_data_collection_stop.setEnabled(False)
    w.btn_data_collection_stop.setToolTip('停止录制并丢弃当前未保存回合；已保存数据保留。')
    w.btn_data_collection_stop.clicked.connect(w._on_stop_data_collection)
    w.btn_shutdown_all = w._button('全部关闭', 'danger')
    w.btn_shutdown_all.setObjectName('shutdownAllButton')
    w.btn_shutdown_all.setToolTip('停止采集和相关服务，最后安全停止整机控制。')
    w.btn_shutdown_all.clicked.connect(w._on_shutdown_all)
    row.addWidget(w.btn_data_collection_start)
    row.addWidget(w.btn_data_collection_stop)
    row.addWidget(w.btn_shutdown_all)
    footer_layout.addLayout(row)
    root.addWidget(footer)

    w.combo_data_profile.currentIndexChanged.connect(w._on_data_profile_changed)
    w.sensor_camera_profile.currentIndexChanged.connect(w._on_sensor_profile_changed)
    w.combo_data_action.currentIndexChanged.connect(w._update_data_action_summary)
    for edit in (w.edit_data_repo, w.edit_data_task, w.edit_data_output_dir,
                 w.edit_data_schema, w.edit_data_camera):
        edit.textChanged.connect(w._invalidate_data_preflight)
        edit.textChanged.connect(lambda _text, widget=edit: widget.setToolTip(widget.text()))
    w.edit_data_camera.textEdited.connect(w._on_custom_camera_edited)
    w.edit_data_repo.textChanged.connect(w._update_data_output_preview)
    w.edit_data_output_dir.textChanged.connect(w._update_data_output_preview)
    w.edit_data_schema.textChanged.connect(w._update_data_dependencies)
    for spin in (w.spin_data_fps, w.spin_data_episodes, w.spin_data_episode_time, w.spin_data_reset_time):
        spin.valueChanged.connect(w._invalidate_data_preflight)
    w.spin_data_episodes.valueChanged.connect(w._reset_data_collection_progress)
    w._on_data_profile_changed(w.combo_data_profile.currentIndex())
    w._update_data_output_preview()
    w._reset_data_collection_progress()
    w._update_data_action_summary()
    return page


def workflow_styles(night=False):
    bg, card_bg, text, muted, border, field_bg = (
        ('#111827', '#182235', '#edf3fa', '#a5b4c9', '#34435a', '#111a29')
        if night else ('#eef2f7', '#ffffff', '#203149', '#63748b', '#d6e0ed', '#ffffff')
    )
    arrow, hover_border, popup_bg, item_hover, item_selected, selected_text = (
        ('#a5b4c9', '#5a6e8c', '#182235', '#222f45', '#26406a', '#edf3fa')
        if night else ('#63748b', '#9fb6d4', '#ffffff', '#f1f6fd', '#e3eefc', '#1f4f8f')
    )
    _assets = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets')
    arrow_img = os.path.join(_assets, 'combo_arrow_night.svg' if night else 'combo_arrow_day.svg')
    arrow_disabled_img = os.path.join(_assets, 'combo_arrow_night.svg' if night else 'combo_arrow_day.svg')
    spin_up_img = os.path.join(_assets, 'spin_up_night.svg' if night else 'spin_up_day.svg')
    spin_down_img = os.path.join(_assets, 'spin_down_night.svg' if night else 'spin_down_day.svg')
    return f'''
        QWidget#dataCollectionPage, QWidget#dataManagementPage, QWidget#inferencePage,
        QScrollArea#dataCollectionScroll, QScrollArea#inferenceScroll,
        QScrollArea#dataCollectionScroll > QWidget > QWidget {{ background: {bg}; }}
        QScrollArea#inferenceScroll > QWidget > QWidget {{ background: {bg}; }}
        QFrame[workflowCard="true"], QFrame[card="true"], QGroupBox[card="true"] {{
            background: {card_bg}; border: 1px solid {border}; border-radius: 10px;
        }}
        QWidget#sensorsPage QLabel, QWidget#dataCollectionPage QLabel,
        QWidget#dataManagementPage QLabel, QWidget#dataManagementPage QGroupBox,
        QWidget#inferencePage QLabel, QWidget#simulationConfigurationPage QLabel {{ color: {text}; }}
        /* 诊断日志标题固定浅色：日志卡片两种主题下都是深底，白天通用深色字会不可读 */
        QWidget#simulationConfigurationPage QLabel[standardLogTitle="true"] {{ color: #f2f6fb; }}
        QLabel#dataSourceGroupTitle {{ color: #2f80ed; font-weight: 700; }}
        QComboBox {{
            min-height: 34px; padding: 0 28px 0 10px; font-size: 12px;
            color: {text}; background: {field_bg};
            border: 1px solid {border}; border-radius: 6px;
            combobox-popup: 0;
        }}
        QComboBox:hover {{ border-color: {hover_border}; }}
        QComboBox:focus, QComboBox:on {{ border-color: #3d7ef0; }}
        QComboBox:disabled {{ color: {muted}; background: {bg}; }}
        QComboBox::drop-down {{
            subcontrol-origin: padding; subcontrol-position: top right;
            width: 24px; border: none; background: transparent;
        }}
        QComboBox::down-arrow {{
            image: url({arrow_img}); width: 14px; height: 10px;
        }}
        QComboBox::down-arrow:disabled {{ image: url({arrow_disabled_img}); }}
        QComboBox QAbstractItemView {{
            background: {popup_bg}; color: {text}; border: 1px solid {border};
            border-radius: 6px; padding: 4px; outline: 0;
            selection-background-color: {item_selected}; selection-color: {selected_text};
        }}
        QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 4px 10px; border-radius: 4px; }}
        QComboBox QAbstractItemView::item:hover {{ background: {item_hover}; color: {text}; }}
        QComboBox QAbstractItemView::item:selected {{ background: {item_selected}; color: {selected_text}; }}
        QLabel#workflowCopy, QLabel#dataOutputPreview, QLabel#dataProfileDescription,
        QLabel#dataProfileDependencies, QLabel#dataShortcutHint,
        QLabel#dataConditionSummary, QLabel#dataCollectionStatus,
        QLabel#inferenceHint, QLabel#inferenceSensorStatus,
        QLabel#inferenceSensorDetail, QLabel#inferenceActionSummary {{
            color: {muted}; font-size: 12px;
        }}
        QLabel#cardTitle {{ color: {text}; font-size: 14px; font-weight: 700; }}
        QWidget#sensorsPage QLineEdit, QWidget#dataCollectionPage QLineEdit,
        QWidget#inferencePage QLineEdit, QWidget#simulationConfigurationPage QLineEdit,
        QWidget#sceneTaskPage QLineEdit,
        QWidget#dataCollectionPage QSpinBox, QWidget#sceneTaskPage QSpinBox,
        QWidget#inferencePage QSpinBox, QWidget#simulationConfigurationPage QSpinBox,
        QWidget#sceneTaskPage QDoubleSpinBox {{
            min-height: 34px; padding: 0 9px; color: {text}; background: {field_bg};
            border: 1px solid {border}; border-radius: 6px; font-size: 12px;
        }}
        QWidget#dataManagementPage QLineEdit {{
            min-height: 34px; padding: 0 9px; color: {text}; background: {field_bg};
            border: 1px solid {border}; border-radius: 6px; font-size: 12px;
        }}
        QWidget#dataManagementPage QGroupBox {{
            background: {card_bg}; border: 1px solid {border}; border-radius: 7px;
            margin-top: 8px; padding-top: 8px;
        }}
        QWidget#sceneTaskPage QGroupBox,
        QWidget#taskCenterPage QGroupBox,
        QWidget#trainingPage QGroupBox,
        QWidget#dataCollectionPage QGroupBox#simulationLaunchCard,
        QWidget#dataCollectionPage QGroupBox#simulationRobotControlCard,
        QWidget#dataCollectionPage QGroupBox#arenaRuntimePanel,
        QWidget#sensorsPage QFrame#simulationSensorRow {{
            background: {card_bg}; border: 1px solid {border}; border-radius: 7px;
            margin-top: 8px; padding: 8px 10px 10px 10px;
            color: {text};
        }}
        QWidget#sceneTaskPage QGroupBox::title,
        QWidget#taskCenterPage QGroupBox::title,
        QWidget#trainingPage QGroupBox::title,
        QWidget#dataCollectionPage QGroupBox#simulationLaunchCard::title,
        QWidget#dataCollectionPage QGroupBox#simulationRobotControlCard::title,
        QWidget#dataCollectionPage QGroupBox#arenaRuntimePanel::title {{
            subcontrol-origin: margin; left: 10px; padding: 0 4px;
            color: {text}; font-weight: 700;
        }}
        QWidget#dataManagementPage QGroupBox::title {{
            subcontrol-origin: margin; left: 10px; padding: 0 4px;
        }}
        QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: padding; subcontrol-position: top right;
            width: 20px; border: none; background: transparent; }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: padding; subcontrol-position: bottom right;
            width: 20px; border: none; background: transparent; }}
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({spin_up_img}); width: 9px; height: 6px; }}
        QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({spin_down_img}); width: 9px; height: 6px; }}
        QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{ image: url({spin_up_img}); }}
        QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{ image: url({spin_down_img}); }}
        QWidget#dataCollectionPage QLineEdit:focus,
        QWidget#dataCollectionPage QSpinBox:focus,
        QWidget#inferencePage QLineEdit:focus,
        QWidget#inferencePage QSpinBox:focus {{ border-color: #3d7ef0; }}
        QWidget#dataCollectionPage QSpinBox:disabled,
        QWidget#dataCollectionPage QLineEdit:disabled,
        QWidget#inferencePage QSpinBox:disabled,
        QWidget#inferencePage QLineEdit:disabled {{ color: {muted}; background: {bg}; }}
        QToolButton#disclosureToggle {{
            color: {text}; background: transparent; border: none;
            text-align: left; font-size: 12px; font-weight: 600;
        }}
        QToolButton#disclosureToggle:hover {{ color: #3d7ef0; }}
        QLabel#dataSavedCount {{ font-size: 32px; font-weight: 700; color: {text}; }}
        QLabel#inferenceSavedCount {{ font-size: 32px; font-weight: 700; color: {text}; }}
        QLabel#dataCollectionProgress {{ color: {text}; font-size: 16px; font-weight: 700; }}
        QWidget#dataCollectionPage QLabel[dataConditionLabel="true"] {{
            padding: 6px 8px; color: {muted}; background: {field_bg};
            border: 1px solid {border}; border-radius: 6px; font-size: 11px;
        }}
        QProgressBar#dataProgressBar {{ border: none; border-radius: 3px; background: {border}; }}
        QProgressBar#dataProgressBar::chunk {{ background: #3d7ef0; border-radius: 3px; }}
        QWidget#sensorsPage QLabel[state="ready"],
        QWidget#dataCollectionPage QLabel[state="ready"],
        QWidget#inferencePage QLabel[state="ready"] {{ color: #2f80ed; }}
        QWidget#sensorsPage QLabel[state="missing"],
        QWidget#dataCollectionPage QLabel[state="missing"],
        QWidget#inferencePage QLabel[state="missing"],
        QWidget#inferencePage QLabel[state="starting"] {{ color: {'#f5bc73' if night else '#a95c10'}; }}
        QWidget#dataCollectionPage QLabel[state="unknown"],
        QWidget#dataCollectionPage QLabel[state="unused"],
        QWidget#inferencePage QLabel[state="unused"] {{ color: {muted}; }}
        QProgressBar#inferenceProgressBar {{ border: none; border-radius: 3px; background: {border}; }}
        QProgressBar#inferenceProgressBar::chunk {{ background: #3d7ef0; border-radius: 3px; }}
        QLabel#dataActionSummary[warning="true"] {{ color: {'#ffc078' if night else '#a95c10'}; }}
    '''
