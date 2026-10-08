"""YAML-driven scene/task selection and Isaac Sim environment loading page."""
from __future__ import annotations

import json

from ..main_window import (
    PAGE_DATA_COLLECTION,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFont,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
    Qt,
)
from ..session_catalog import SessionCatalog


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName("sceneTaskPage")
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(14)

    title = QLabel("环境任务")
    title.setObjectName("pageTitle")
    title.setFont(QFont("Sans", 22, QFont.Bold))
    subtitle = QLabel(
        "这里选择共享 sim_runtime/config 中的 Embodiment、Scene 和 Task。"
        "正式采集统一由 Isaac Lab Worker 创建环境；配置变化会在下一次完整启动时应用，不会向当前 Stage 叠加物体。"
    )
    subtitle.setObjectName("pageSubtitle")
    subtitle.setWordWrap(True)
    root.addWidget(title)
    root.addWidget(subtitle)

    classic_card = QGroupBox("统一 Embodiment / Scene / Task")
    classic_card.setObjectName("sceneTaskClassicCard")
    self.scene_task_classic_card = classic_card
    classic_layout = QVBoxLayout(classic_card)

    self.session_catalog = SessionCatalog()
    self.scene_task_store = self.session_catalog
    config_root = self.scene_task_store.root
    self.scene_task_config_path = QLabel(str(config_root))
    self.scene_task_config_path.setObjectName("sceneTaskConfigPath")
    self.scene_task_config_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    self.scene_task_config_path.setWordWrap(True)

    selection_card = QGroupBox("配置选择")
    selection_grid = QGridLayout(selection_card)
    selection_grid.setHorizontalSpacing(12)
    selection_grid.setVerticalSpacing(9)
    self.scene_environment_combo = QComboBox()
    self.scene_environment_combo.setObjectName("sceneEnvironmentCombo")
    for scene_id, scene in self.session_catalog.scenes.items():
        scene_label = str(scene.get("display_name") or scene.get("description") or scene_id)
        self.scene_environment_combo.addItem(scene_label, scene_id)
    default_environment_index = self.scene_environment_combo.findData("flat_navigation")
    if default_environment_index >= 0:
        self.scene_environment_combo.setCurrentIndex(default_environment_index)
    self.scene_embodiment_combo = QComboBox()
    self.scene_embodiment_combo.setObjectName("sceneEmbodimentCombo")
    self.scene_embodiment_combo.addItem("OpenFleX", "openflex")
    selection_grid.addWidget(QLabel("机器人 Embodiment"), 0, 0)
    selection_grid.addWidget(self.scene_embodiment_combo, 0, 1)
    self.scene_task_combo = QComboBox()
    self.scene_task_combo.setObjectName("sceneTaskCombo")
    selection_grid.addWidget(QLabel("环境 Scene"), 1, 0)
    selection_grid.addWidget(self.scene_environment_combo, 1, 1)
    selection_grid.addWidget(QLabel("任务 Task"), 2, 0)
    selection_grid.addWidget(self.scene_task_combo, 2, 1)
    self.scene_registry_status = QLabel()
    self.scene_registry_status.setObjectName("sceneRegistryStatus")
    self.task_registry_status = QLabel()
    self.task_registry_status.setObjectName("taskRegistryStatus")
    self.scene_registry_path = self.scene_task_config_path
    self.task_registry_path = self.scene_task_config_path
    selection_grid.addWidget(self.scene_registry_status, 1, 2)
    selection_grid.addWidget(self.task_registry_status, 2, 2)
    selection_grid.addWidget(self.scene_task_config_path, 3, 0, 1, 3)
    classic_layout.addWidget(selection_card)

    detail_card = QGroupBox("任务说明")
    detail_layout = QVBoxLayout(detail_card)
    self.scene_task_description = QLabel()
    self.scene_task_description.setObjectName("sceneTaskDescription")
    self.scene_task_description.setWordWrap(True)
    self.scene_task_goal = QLabel()
    self.scene_task_goal.setObjectName("sceneTaskGoal")
    self.scene_task_goal.setWordWrap(True)
    detail_layout.addWidget(self.scene_task_description)
    detail_layout.addWidget(self.scene_task_goal)
    classic_layout.addWidget(detail_card)

    random_card = QGroupBox("配置声明的复位随机化范围")
    self.scene_randomization_card = random_card
    random_layout = QVBoxLayout(random_card)
    self.scene_randomize_per_reset = QCheckBox("按任务/场景 YAML 中声明的范围进行复位随机化")
    self.scene_randomize_per_reset.setObjectName("sceneRandomizePerReset")
    random_layout.addWidget(self.scene_randomize_per_reset)
    range_container = QWidget()
    self.scene_randomization_range_container = range_container
    range_grid = QGridLayout(range_container)
    range_grid.addWidget(QLabel("变量"), 0, 0)
    range_grid.addWidget(QLabel("最小值"), 0, 1)
    range_grid.addWidget(QLabel("最大值"), 0, 2)
    self.scene_randomization_controls = {}
    for row, (key, label, minimum, maximum, step, decimals) in enumerate((
        ("x_m", "X (m)", -5.0, 5.0, 0.05, 3),
        ("y_m", "Y (m)", -5.0, 5.0, 0.05, 3),
        ("z_m", "Z (m)", -2.0, 5.0, 0.02, 3),
        ("yaw_deg", "偏航角 (°)", -180.0, 180.0, 5.0, 1),
    ), start=1):
        low = QDoubleSpinBox()
        high = QDoubleSpinBox()
        for spin in (low, high):
            spin.setRange(minimum, maximum)
            spin.setDecimals(decimals)
            spin.setSingleStep(step)
            spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.PlusMinus)
            spin.setMinimumWidth(110)
        low.setObjectName(f"sceneRandom{key}Min")
        high.setObjectName(f"sceneRandom{key}Max")
        range_grid.addWidget(QLabel(label), row, 0)
        range_grid.addWidget(low, row, 1)
        range_grid.addWidget(high, row, 2)
        self.scene_randomization_controls[key] = (low, high)
    random_layout.addWidget(range_container)
    range_container.setVisible(False)
    random_note = QLabel("随机化范围只读展示；要改变范围，请编辑共享任务或场景 YAML 并重新启动环境。")
    random_note.setWordWrap(True)
    random_layout.addWidget(random_note)
    classic_layout.addWidget(random_card)

    self.scene_task_runtime_status = QLabel("场景与任务将在启动采集环境时一起创建。")
    self.scene_task_runtime_status.setObjectName("sceneTaskRuntimeStatus")
    self.scene_task_runtime_status.setWordWrap(True)
    classic_layout.addWidget(self.scene_task_runtime_status)

    actions = QHBoxLayout()
    self.scene_task_apply_button = self._button("加载配置到当前 Isaac Sim", "primary")
    self.scene_task_apply_button.setObjectName("sceneTaskApplyButton")
    self.scene_task_apply_button.setEnabled(False)
    self.scene_task_apply_button.clicked.connect(self._on_apply_scene_task)
    self.scene_task_reload_button = self._button("重新应用 / 重新抽样", "secondary")
    self.scene_task_reload_button.setObjectName("sceneTaskReloadButton")
    self.scene_task_reload_button.setEnabled(False)
    self.scene_task_reload_button.clicked.connect(self._on_apply_scene_task)
    self.scene_task_collection_button = self._button("前往数据采集", "secondary")
    self.scene_task_collection_button.setObjectName("sceneTaskCollectionButton")
    self.scene_task_collection_button.clicked.connect(
        lambda: self._set_page(PAGE_DATA_COLLECTION)
    )
    self.scene_task_refresh_button = self._button("刷新 YAML 配置", "secondary")
    self.scene_task_apply_button.setVisible(False)
    self.scene_task_reload_button.setVisible(False)
    self.scene_task_refresh_button.setObjectName("sceneTaskRefreshButton")
    actions.addWidget(self.scene_task_apply_button)
    actions.addWidget(self.scene_task_reload_button)
    actions.addWidget(self.scene_task_collection_button)
    actions.addStretch(1)
    actions.addWidget(self.scene_task_refresh_button)
    classic_layout.addLayout(actions)
    root.addWidget(classic_card)

    arena_selection_panel = self.arena_control_panel.selection_panel
    arena_parent = arena_selection_panel.parentWidget()
    if arena_parent is not None and arena_parent.layout() is not None:
        arena_parent.layout().removeWidget(arena_selection_panel)
    arena_selection_panel.setParent(page)
    # Arena's catalog is retained for diagnostics/benchmark development but
    # is not a second formal task selector in the capture workflow.
    arena_selection_panel.setVisible(False)
    root.addWidget(arena_selection_panel)

    self.arena_control_panel.scene_combo.currentIndexChanged.connect(
        lambda _index: self._on_arena_scene_task_changed()
    )
    self.arena_control_panel.task_combo.currentIndexChanged.connect(
        lambda _index: self._on_arena_scene_task_changed()
    )
    self.arena_control_panel.reset_randomization_changed.connect(
        self._on_arena_scene_task_changed
    )

    def populate_task_combo():
        scene_id = self.scene_environment_combo.currentData()
        tasks = self.session_catalog.tasks_for_scene(
            scene_id,
            str(self.scene_embodiment_combo.currentData() or "openflex"),
        )
        self.scene_task_combo.blockSignals(True)
        self.scene_task_combo.clear()
        for task_id, task in tasks.items():
            label = str(task.get("display_name") or task.get("description") or task_id)
            self.scene_task_combo.addItem(label, task_id)
        self.scene_task_combo.blockSignals(False)
        update_task_details()

    def update_task_details(*_args):
        scene_id = self.scene_environment_combo.currentData()
        task_id = self.scene_task_combo.currentData()
        scene = self.session_catalog.scenes.get(scene_id, {})
        task = self.session_catalog.tasks.get(task_id, {})
        self.scene_task_description.setText(
            f"场景：{scene.get('description', '未选择')}\n任务：{task.get('description', '未选择')}"
        )
        criteria = task.get("success_criteria", [])
        criterion_text = "；".join(
            str(item.get("criterion_type", "条件")) + " " + json.dumps(
                item.get("params", {}), ensure_ascii=False, sort_keys=True
            )
            for item in criteria
        ) or "未声明成功条件"
        required_sensor_text = "、".join(task.get("required_sensors", [])) or "无"
        teleop_text = "、".join(task.get("allowed_teleop_modes", [])) or "未声明"
        maturity = str(task.get("maturity", "draft"))
        self.scene_task_goal.setText(
            f"成功条件：{criterion_text}\n必需传感器：{required_sensor_text}\n"
            f"允许遥操作：{teleop_text}\n成熟度：{maturity}"
        )
        randomization = {
            **(scene.get("randomization_config") or {}),
            **(task.get("randomization_config") or {}),
        }
        self.scene_randomize_per_reset.blockSignals(True)
        self.scene_randomize_per_reset.setChecked(bool(randomization))
        self.scene_randomize_per_reset.setEnabled(False)
        self.scene_randomize_per_reset.blockSignals(False)
        for key, controls in self.scene_randomization_controls.items():
            for control in controls:
                control.setEnabled(False)
                control.setValue(0.0)
        random_note.setText(
            "YAML 声明范围：" +
            (json.dumps(randomization, ensure_ascii=False, sort_keys=True) if randomization else "未声明复位随机化")
        )
        self.scene_task_runtime_status.setText(
            "配置已选择；启动时将冻结配置哈希并完整创建环境。"
        )
        self._refresh_single_entry_output_summary()

    self.scene_environment_combo.currentIndexChanged.connect(populate_task_combo)
    self.scene_task_combo.currentIndexChanged.connect(update_task_details)

    def refresh_registry():
        self.scene_registry_status.setText(
            f"{len(self.session_catalog.scenes)} 个场景 YAML"
        )
        self.task_registry_status.setText(
            f"{len(self.session_catalog.tasks)} 个采集任务 YAML"
        )
        self.scene_task_log.append(
            "场景与任务注册表检查完成："
            f"{len(self.session_catalog.scenes)} 个共享场景配置，"
            f"{len(self.session_catalog.tasks)} 个可采集任务配置。"
        )

    def reload_registry():
        try:
            selected_scene = self.scene_environment_combo.currentData()
            self.session_catalog = SessionCatalog(config_root)
            self.scene_task_store = self.session_catalog
            blocker = self.scene_environment_combo.blockSignals(True)
            self.scene_environment_combo.clear()
            for scene_id, scene in self.session_catalog.scenes.items():
                label = str(scene.get("display_name") or scene.get("description") or scene_id)
                self.scene_environment_combo.addItem(label, scene_id)
            target_index = self.scene_environment_combo.findData(selected_scene)
            if target_index < 0:
                target_index = self.scene_environment_combo.findData("flat_navigation")
            self.scene_environment_combo.setCurrentIndex(max(0, target_index))
            self.scene_environment_combo.blockSignals(blocker)
            populate_task_combo()
            refresh_registry()
            self.scene_task_log.append("已从 YAML 重新加载环境和任务配置。")
        except (OSError, ValueError) as exc:
            self.scene_task_log.append(f"[配置错误] {exc}")

    self.scene_task_refresh_button.clicked.connect(reload_registry)
    populate_task_combo()

    diagnostic_card, self.scene_task_log, _ = self._build_log_panel(
        "运行日志", "sceneTaskLogCard", "sceneTaskLog",
        "配置校验、USD 动态加载与回合复位状态会显示在这里。",
    )
    root.addWidget(diagnostic_card, 1)
    refresh_registry()
    return page
