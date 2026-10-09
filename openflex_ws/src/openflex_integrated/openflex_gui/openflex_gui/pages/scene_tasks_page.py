"""Arena scene/task selection page."""
from __future__ import annotations

from ..main_window import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    Qt,
    ARENA_BACKEND,
)
from ..ui_kit import card, card_title, page_subtitle, page_title
from ..arena_randomization_discovery import (
    ArenaRandomizationDiscovery,
    generate_scene_summary,
    generate_task_summary,
)
from ..arena_yaml_catalog import ArenaTaskProfile


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName("sceneTaskPage")
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(14)

    # ── 标题 ──────────────────────────────────────────────────
    root.addWidget(page_title('任务配置'))

    # ── 1. 场景与任务 ─────────────────────────────────────────
    selection_card, selection_layout = card('sceneTaskSelectionCard')
    selection_layout.addWidget(card_title('场景与任务'))

    # Arena 目录统计（动态从 catalog 获取）
    self.arena_catalog_stats_label = QLabel()
    self.arena_catalog_stats_label.setObjectName('arenaCatalogStats')
    self.arena_catalog_stats_label.setWordWrap(False)
    selection_layout.addWidget(self.arena_catalog_stats_label)

    # 场景行：标签 + 下拉 + 刷新按钮
    scene_row = QHBoxLayout()
    scene_row.setSpacing(12)
    scene_row.addWidget(QLabel('场景'))
    self.scene_combo_page2 = QComboBox()
    self.scene_combo_page2.setObjectName('sceneTaskPageSceneCombo')
    self.scene_combo_page2.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    self.scene_combo_page2.setMinimumContentsLength(12)
    scene_row.addWidget(self.scene_combo_page2, 1)
    self.btn_scene_refresh = self._button('刷新', 'secondary')
    self.btn_scene_refresh.setObjectName('sceneTaskPageRefreshButton')
    scene_row.addWidget(self.btn_scene_refresh)
    selection_layout.addLayout(scene_row)

    # 任务行
    task_row = QHBoxLayout()
    task_row.setSpacing(12)
    task_row.addWidget(QLabel('任务'))
    self.task_combo_page2 = QComboBox()
    self.task_combo_page2.setObjectName('sceneTaskPageTaskCombo')
    self.task_combo_page2.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    self.task_combo_page2.setMinimumContentsLength(12)
    task_row.addWidget(self.task_combo_page2, 1)
    selection_layout.addLayout(task_row)

    # 当前选择摘要（一行）
    self.scene_task_summary_label = QLabel()
    self.scene_task_summary_label.setObjectName('sceneTaskSummary')
    self.scene_task_summary_label.setWordWrap(True)
    selection_layout.addWidget(self.scene_task_summary_label)

    # 详情折叠按钮 + 详情区域
    self.btn_scene_task_details = self._button('显示详情', 'text')
    self.btn_scene_task_details.setObjectName('sceneTaskDetailsToggle')
    self.btn_scene_task_details.setCheckable(True)
    self.btn_scene_task_details.setChecked(False)
    selection_layout.addWidget(self.btn_scene_task_details, 0, Qt.AlignLeft)

    self.scene_task_details_widget = QWidget()
    self.scene_task_details_widget.setObjectName('sceneTaskDetails')
    details_layout = QVBoxLayout(self.scene_task_details_widget)
    details_layout.setContentsMargins(0, 0, 0, 0)
    details_layout.setSpacing(6)
    self.scene_task_objects_label = QLabel()
    self.scene_task_objects_label.setWordWrap(True)
    self.scene_task_subtasks_label = QLabel()
    self.scene_task_subtasks_label.setWordWrap(True)
    self.scene_task_sensors_label = QLabel()
    self.scene_task_sensors_label.setWordWrap(True)
    details_layout.addWidget(self.scene_task_objects_label)
    details_layout.addWidget(self.scene_task_subtasks_label)
    details_layout.addWidget(self.scene_task_sensors_label)
    self.scene_task_details_widget.setVisible(False)
    selection_layout.addWidget(self.scene_task_details_widget)

    root.addWidget(selection_card)

    # ── 2. 初始化随机 ─────────────────────────────────────────
    randomization_card, randomization_layout = card('sceneTaskRandomizationCard')
    randomization_layout.addWidget(card_title('初始化随机'))

    # 种子行
    seed_form = QGridLayout()
    seed_form.setHorizontalSpacing(12)
    seed_form.setVerticalSpacing(10)
    seed_form.addWidget(QLabel('随机种子'), 0, 0)
    seed_mode_row = QHBoxLayout()
    seed_mode_row.setSpacing(8)
    self.seed_mode_combo_page2 = QComboBox()
    self.seed_mode_combo_page2.setObjectName('sceneTaskSeedModeCombo')
    self.seed_mode_combo_page2.addItem('固定种子', 'fixed')
    self.seed_mode_combo_page2.addItem('每次随机', 'random')
    seed_mode_row.addWidget(self.seed_mode_combo_page2)
    self.seed_spin_page2 = QSpinBox()
    self.seed_spin_page2.setObjectName('sceneTaskSeedSpin')
    self.seed_spin_page2.setRange(0, 2**31 - 1)
    self.seed_spin_page2.setValue(42)
    seed_mode_row.addWidget(self.seed_spin_page2)
    seed_mode_row.addStretch(1)
    seed_form.addLayout(seed_mode_row, 0, 1)
    randomization_layout.addLayout(seed_form)

    # 随机选项分组容器
    self.randomization_groups_widget = QWidget()
    self.randomization_groups_widget.setObjectName('randomizationGroupsWidget')
    self.randomization_groups_layout = QVBoxLayout(self.randomization_groups_widget)
    self.randomization_groups_layout.setContentsMargins(0, 8, 0, 0)
    self.randomization_groups_layout.setSpacing(12)
    randomization_layout.addWidget(self.randomization_groups_widget)

    root.addWidget(randomization_card)

    # ── 运行日志 ──────────────────────────────────────────────
    log_card, self.scene_task_log, _ = self._build_log_panel(
        '运行日志', 'sceneTaskLogCard', 'sceneTaskLog',
        '场景、任务变更记录',
    )
    root.addWidget(log_card, 1)

    # ── 连接信号与初始化 ─────────────────────────────────────
    self._init_scene_task_page_sync()

    return page


def _init_scene_task_page_sync(self):
    """Initialize scene/task page synchronization with arena_control_panel."""
    # 同步下拉框
    def sync_scene_combo():
        self.scene_combo_page2.blockSignals(True)
        self.scene_combo_page2.clear()
        for i in range(self.arena_control_panel.scene_combo.count()):
            text = self.arena_control_panel.scene_combo.itemText(i)
            data = self.arena_control_panel.scene_combo.itemData(i)
            self.scene_combo_page2.addItem(text, data)
        current_idx = self.arena_control_panel.scene_combo.currentIndex()
        self.scene_combo_page2.setCurrentIndex(current_idx)
        self.scene_combo_page2.blockSignals(False)
        # 更新统计
        self._update_arena_catalog_stats()

    def sync_task_combo():
        self.task_combo_page2.blockSignals(True)
        self.task_combo_page2.clear()
        for i in range(self.arena_control_panel.task_combo.count()):
            text = self.arena_control_panel.task_combo.itemText(i)
            data = self.arena_control_panel.task_combo.itemData(i)
            self.task_combo_page2.addItem(text, data)
        current_idx = self.arena_control_panel.task_combo.currentIndex()
        self.task_combo_page2.setCurrentIndex(current_idx)
        self.task_combo_page2.blockSignals(False)

    # 双向绑定
    self.arena_control_panel.scene_combo.currentIndexChanged.connect(sync_scene_combo)
    self.arena_control_panel.task_combo.currentIndexChanged.connect(sync_task_combo)
    self.scene_combo_page2.currentIndexChanged.connect(
        lambda idx: self.arena_control_panel.scene_combo.setCurrentIndex(idx)
    )
    self.task_combo_page2.currentIndexChanged.connect(
        lambda idx: self.arena_control_panel.task_combo.setCurrentIndex(idx)
    )
    self.btn_scene_refresh.clicked.connect(
        self.arena_control_panel.refresh_arena_catalog
    )

    # 同步种子
    def sync_seed_mode():
        mode_idx = self.arena_control_panel.seed_mode_combo.currentIndex()
        self.seed_mode_combo_page2.blockSignals(True)
        self.seed_mode_combo_page2.setCurrentIndex(mode_idx)
        self.seed_mode_combo_page2.blockSignals(False)
        self.seed_spin_page2.setEnabled(
            self.seed_mode_combo_page2.currentData() == 'fixed'
        )

    def sync_seed_value():
        value = self.arena_control_panel.seed_spin.value()
        self.seed_spin_page2.blockSignals(True)
        self.seed_spin_page2.setValue(value)
        self.seed_spin_page2.blockSignals(False)

    self.arena_control_panel.seed_mode_combo.currentIndexChanged.connect(sync_seed_mode)
    self.arena_control_panel.seed_spin.valueChanged.connect(sync_seed_value)
    self.seed_mode_combo_page2.currentIndexChanged.connect(
        lambda idx: self.arena_control_panel.seed_mode_combo.setCurrentIndex(idx)
    )
    self.seed_spin_page2.valueChanged.connect(
        lambda val: self.arena_control_panel.seed_spin.setValue(val)
    )

    # 详情折叠
    def toggle_details(checked):
        self.scene_task_details_widget.setVisible(checked)
        self.btn_scene_task_details.setText('收起详情' if checked else '显示详情')

    self.btn_scene_task_details.toggled.connect(toggle_details)

    # 场景/任务变更时更新UI
    def update_scene_task_ui():
        self._update_scene_task_summary()
        self._update_randomization_options_page2()
        self._on_arena_scene_task_changed()

    self.arena_control_panel.scene_combo.currentIndexChanged.connect(update_scene_task_ui)
    self.arena_control_panel.task_combo.currentIndexChanged.connect(update_scene_task_ui)
    self.arena_control_panel.catalog_refresh_button.clicked.connect(update_scene_task_ui)

    # 初始同步
    sync_scene_combo()
    sync_task_combo()
    sync_seed_mode()
    sync_seed_value()
    update_scene_task_ui()

    # 隐藏不属于此页的控件
    self.arena_control_panel.camera_stream_check.setVisible(False)
    self.arena_control_panel.camera_stream_hz_spin.setVisible(False)
    self.arena_control_panel.episode_count_spin.setVisible(False)


def _update_arena_catalog_stats(self):
    """更新 Arena 目录统计信息。"""
    catalog = self.arena_control_panel._arena_catalog
    if catalog is None:
        self.arena_catalog_stats_label.setText('未加载目录')
        return

    total_scenes = len(catalog.scenes)
    total_tasks = len(catalog.tasks)
    compatible_scenes = sum(1 for s in catalog.scenes.values() if s.openflex_compatible)
    compatible_tasks = sum(1 for t in catalog.tasks.values() if t.openflex_compatible)

    stats_text = f'{total_scenes} 场景 / {total_tasks} 任务 · OpenFlex {compatible_scenes} / {compatible_tasks}'
    self.arena_catalog_stats_label.setText(stats_text)


def _update_scene_task_summary(self):
    """Update scene/task summary and details."""
    catalog = self.arena_control_panel._arena_catalog
    if catalog is None:
        self.scene_task_summary_label.setText('未加载目录')
        self.scene_task_objects_label.setText('')
        self.scene_task_subtasks_label.setText('')
        self.scene_task_sensors_label.setText('')
        return

    scene_id = self.scene_combo_page2.currentData()
    task_id = self.task_combo_page2.currentData()

    scene = catalog.scenes.get(scene_id) if scene_id else None
    task = catalog.tasks.get(task_id) if task_id else None

    # 一行摘要
    if not scene:
        summary = '未选择场景'
    elif not task:
        scene_desc = generate_scene_summary(scene)
        scene_state = "可运行" if scene.openflex_compatible else "暂不可运行"
        summary = f'{scene.name} · {scene_desc} · {scene_state}'
    else:
        task_desc = generate_task_summary(task)
        task_state = "可运行" if task.openflex_compatible else "暂不可运行"
        summary = f'{scene.name} · {task.name} · {task_desc} · {task_state}'

    self.scene_task_summary_label.setText(f'当前：{summary}')

    # 详情
    details = []

    if scene:
        if scene.object_ids:
            obj_display = "、".join(scene.object_ids)
            details.append(f"场景物体：{obj_display}")
        else:
            details.append("场景物体：未声明")

    if task:
        if task.task_kinds:
            kinds_text = "、".join(task.task_kinds)
            details.append(f"子任务类型：{kinds_text}")
        else:
            details.append("子任务类型：未定义")

        details.append("所需传感器：相机在数据采集页配置")

    if scene:
        scene_state = "可运行" if scene.openflex_compatible else "暂不可运行"
        scene_note = scene.compatibility_note
        details.append(
            f"场景兼容性：{scene_state}"
            + (f" · {scene_note}" if scene_note else "")
        )

    if task:
        task_state = "可运行" if task.openflex_compatible else "暂不可运行"
        task_note = task.compatibility_note
        details.append(
            f"任务兼容性：{task_state}"
            + (f" · {task_note}" if task_note else "")
        )

    if details:
        self.scene_task_objects_label.setText(details[0] if len(details) > 0 else "")
        self.scene_task_subtasks_label.setText(details[1] if len(details) > 1 else "")
        self.scene_task_sensors_label.setText("\n".join(details[2:]) if len(details) > 2 else "")
    else:
        self.scene_task_objects_label.setText('')
        self.scene_task_subtasks_label.setText('')
        self.scene_task_sensors_label.setText('')


def _update_randomization_options_page2(self):
    """Update randomization options using discovery module with 3-column layout."""
    # 清空现有选项（强制立即删除）
    while self.randomization_groups_layout.count():
        item = self.randomization_groups_layout.takeAt(0)
        widget = item.widget()
        if widget:
            widget.setParent(None)  # 立即断开父子关系
            widget.deleteLater()

    # 清空checkbox引用
    if hasattr(self, '_randomization_checkboxes_page2'):
        self._randomization_checkboxes_page2.clear()

    catalog = self.arena_control_panel._arena_catalog
    if not catalog:
        hint = QLabel('未加载目录')
        hint.setWordWrap(True)
        self.randomization_groups_layout.addWidget(hint)
        return

    scene_id = self.scene_combo_page2.currentData()
    task_id = self.task_combo_page2.currentData()
    declared = self.arena_control_panel._randomization_catalog.for_selection(
        scene_id=scene_id, task_id=task_id
    )

    # 使用发现模块
    discovery = ArenaRandomizationDiscovery(catalog)
    groups = discovery.discover(scene_id, task_id, declared)

    # 获取任务信息用于判断置灰规则
    task = catalog.tasks.get(task_id) if task_id else None
    task_keys = set(task.randomization_keys) if task else set()
    target_objects = self._get_target_objects_for_task(task) if task else set()
    has_task = bool(task_id and task)

    # 创建横向三栏布局
    columns_container = QWidget()
    columns_container.setObjectName('randomizationColumns')
    columns_row = QHBoxLayout(columns_container)
    columns_row.setContentsMargins(0, 0, 0, 0)
    columns_row.setSpacing(12)

    # 物体栏
    object_card, object_layout = card('randomizationObjectColumn')
    object_layout.addWidget(QLabel('<b>物体</b>'))
    object_has_content = False

    # 光照栏
    light_card, light_layout = card('randomizationLightColumn')
    light_layout.addWidget(QLabel('<b>光照</b>'))
    light_has_content = False

    # 机器人栏
    robot_card, robot_layout = card('randomizationRobotColumn')
    robot_layout.addWidget(QLabel('<b>机器人</b>'))

    # 处理物体和光照组
    for group in groups:
        # 判断整组是否可用
        group_enabled = has_task
        if group_enabled:
            if group.category == "object" and "objects" not in task_keys:
                group_enabled = False
            elif group.category == "light" and "light" not in task_keys:
                group_enabled = False

        target_layout = None
        if group.category == "object":
            target_layout = object_layout
            object_has_content = True
        elif group.category == "light":
            target_layout = light_layout
            light_has_content = True

        if target_layout:
            # 对物体栏按物体分小组
            if group.category == "object":
                # 按物体ID分组
                obj_groups = {}
                for option in group.options:
                    obj_id = None
                    if option.key.startswith("object:"):
                        parts = option.key.split(":")
                        if len(parts) >= 3:
                            obj_id = parts[1]
                    if obj_id:
                        if obj_id not in obj_groups:
                            obj_groups[obj_id] = []
                        obj_groups[obj_id].append(option)

                for obj_id in sorted(obj_groups.keys()):
                    obj_label = QLabel(f'<small>{obj_id}</small>')
                    obj_label.setEnabled(group_enabled)
                    target_layout.addWidget(obj_label)

                    for option in obj_groups[obj_id]:
                        option_enabled = group_enabled
                        if option_enabled and obj_id not in target_objects:
                            option_enabled = False

                        short_label = self._shorten_randomization_label(option.label, option.range_text)
                        checkbox = QCheckBox(short_label)
                        checkbox.setObjectName(f'randomizationOption_{option.key}')
                        checkbox.setChecked(option.default_enabled and option_enabled)
                        checkbox.setEnabled(option_enabled)
                        checkbox.setProperty('randomization_key', option.key)
                        checkbox.setProperty('randomization_data', option.range_data)
                        if not hasattr(self, '_randomization_checkboxes_page2'):
                            self._randomization_checkboxes_page2 = {}
                        self._randomization_checkboxes_page2[option.key] = checkbox
                        target_layout.addWidget(checkbox)
            else:
                # 光照组：直接列出选项
                for option in group.options:
                    short_label = self._shorten_randomization_label(option.label, option.range_text)
                    checkbox = QCheckBox(short_label)
                    checkbox.setObjectName(f'randomizationOption_{option.key}')
                    checkbox.setChecked(option.default_enabled and group_enabled)
                    checkbox.setEnabled(group_enabled)
                    checkbox.setProperty('randomization_key', option.key)
                    checkbox.setProperty('randomization_data', option.range_data)
                    if not hasattr(self, '_randomization_checkboxes_page2'):
                        self._randomization_checkboxes_page2 = {}
                    self._randomization_checkboxes_page2[option.key] = checkbox
                    target_layout.addWidget(checkbox)

    # 机器人栏：添加完整子分组（全部置灰）
    # 底盘位姿
    robot_layout.addWidget(QLabel('<small>底盘位姿</small>'))
    self._add_robot_checkbox(robot_layout, 'robot_random_base_xy', 'base XY ±0.05m', enabled=False)
    self._add_robot_checkbox(robot_layout, 'robot_random_base_yaw', 'base 偏航 [-10°,+10°]', enabled=False)

    # 关节参数
    robot_layout.addWidget(QLabel('<small>关节参数</small>'))
    self._add_robot_checkbox(robot_layout, 'robot_random_joint_init', '初始关节角', enabled=False)
    self._add_robot_checkbox(robot_layout, 'robot_random_joint_damping', '关节阻尼', enabled=False)
    self._add_robot_checkbox(robot_layout, 'robot_random_control_gain', '控制增益', enabled=False)

    # 传感器安装
    robot_layout.addWidget(QLabel('<small>传感器安装</small>'))
    self._add_robot_checkbox(robot_layout, 'robot_random_head_cam_pose', '头部相机位姿', enabled=False)
    self._add_robot_checkbox(robot_layout, 'robot_random_wrist_cam_pose', '腕部相机位姿', enabled=False)

    # 添加弹性间距
    object_layout.addStretch(1)
    light_layout.addStretch(1)
    robot_layout.addStretch(1)

    # 添加三栏到行
    columns_row.addWidget(object_card, 1)
    columns_row.addWidget(light_card, 1)
    columns_row.addWidget(robot_card, 1)

    self.randomization_groups_layout.addWidget(columns_container)

    # 无任务时的提示
    if not has_task:
        hint = QLabel('请先选择任务')
        hint.setWordWrap(True)
        hint.setStyleSheet('color: #666; font-size: 12px;')
        self.randomization_groups_layout.addWidget(hint)


def _get_target_objects_for_task(self, task: 'ArenaTaskProfile') -> set[str]:
    """根据任务类型推断目标物体。"""
    target_objects = set()

    # 根据 task_kinds 推断
    kind_to_objects = {
        "pick_cube": ["cube"],
        "pick": ["target_object"],
        "dual_arm_box_transport": ["transport_box"],
        "box_transport": ["transport_box"],
        "transport": ["transport_object"],
        "push": ["push_object"],
    }

    for kind in task.task_kinds:
        if kind in kind_to_objects:
            target_objects.update(kind_to_objects[kind])
        else:
            # 尝试从 kind 字符串推断物体名
            # 如 "pick_cube" → "cube", "transport_box" → "box"
            if "cube" in kind:
                target_objects.add("cube")
            elif "box" in kind or "transport" in kind:
                target_objects.add("transport_box")

    return target_objects


def _add_robot_checkbox(self, layout, object_name: str, label: str, enabled: bool = False):
    """添加机器人随机checkbox（占位用）。"""
    checkbox = QCheckBox(label)
    checkbox.setObjectName(object_name)
    checkbox.setChecked(False)
    checkbox.setEnabled(enabled)
    # 不加入 _randomization_checkboxes_page2，因为这些是占位项，不参与数据收集
    layout.addWidget(checkbox)


def _shorten_randomization_label(self, label: str, range_text: str) -> str:
    """缩短随机选项的显示文字。"""
    # "方块：XY 位置" + "±0.03 m" → "cube XY ±0.03 m"
    # "方块：偏航角" + "[-15°, +15°]" → "cube 偏航 [-15°, +15°]"

    # 物体名映射（中文→英文简写）
    obj_map = {
        "方块": "cube",
        "芥末瓶": "mustard",
        "葡萄干盒": "raisin_box",
        "搬运箱": "transport_box",
        "苹果": "apple",
        "香蕉": "banana",
        "百吉饼": "bagel",
        "马克杯": "mug",
        "碗": "bowl",
        "盘子": "plate",
    }

    # 参数类型简化
    param_map = {
        "XY 位置": "XY",
        "偏航角": "偏航",
        "Z 位置": "Z",
        "灯光强度": "灯光",
        "灯光颜色": "色温",
        "机器人：基座 XY": "机器人 XY",
        "机器人：基座偏航": "机器人偏航",
    }

    # 简化标签
    for cn, en in obj_map.items():
        label = label.replace(f"{cn}：", f"{en} ")

    for full, short in param_map.items():
        label = label.replace(full, short)

    # 简化范围文字
    range_text = range_text.replace(" m", "m").replace("°", "°")

    return f"{label} {range_text}"
