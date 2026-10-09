"""Arena-specific control surface, separate from the classic Isaac Sim panel."""

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QGroupBox,
)

from .arena_yaml_catalog import ArenaYamlCatalog
from .arena_reset_randomization import ArenaResetRandomizationCatalog


class ArenaControlPanel(QGroupBox):
    reset_randomization_changed = Signal()

    def __init__(
        self, repo_root: str, python_path: str = "", *,
        catalog_repo_root: str | None = None,
        catalog_additional_roots=(),
        parent=None,
    ):
        super().__init__("Arena 场景/任务验证", parent)
        self.setObjectName("arenaControlPanel")
        layout = QVBoxLayout(self)

        self.configuration_panel = QGroupBox("Arena 环境配置")
        self.configuration_panel.setObjectName("arenaConfigurationPanel")
        configuration_layout = QVBoxLayout(self.configuration_panel)
        path_row = QHBoxLayout()
        self.repo_path_edit = QLineEdit(repo_root)
        self.repo_path_edit.setObjectName("arenaRepoRoot")
        self.repo_path_edit.setPlaceholderText("/绝对路径/MRS_ROBOT_sim/arena")
        self.browse_button = QPushButton("浏览…")
        self.browse_button.setObjectName("arenaBrowseButton")
        self.browse_button.clicked.connect(self._browse_repo)
        path_row.addWidget(QLabel("Arena 项目目录"))
        path_row.addWidget(self.repo_path_edit, 1)
        path_row.addWidget(self.browse_button)
        configuration_layout.addLayout(path_row)

        python_row = QHBoxLayout()
        self.python_path_edit = QLineEdit(python_path)
        self.python_path_edit.setObjectName("arenaPythonPath")
        self.python_path_edit.setPlaceholderText("Arena Python 3.12 环境的 bin/python")
        self.python_browse_button = QPushButton("选择 Python…")
        self.python_browse_button.setObjectName("arenaPythonBrowseButton")
        self.python_browse_button.clicked.connect(self._browse_python)
        python_row.addWidget(QLabel("Arena Python 环境"))
        python_row.addWidget(self.python_path_edit, 1)
        python_row.addWidget(self.python_browse_button)
        configuration_layout.addLayout(python_row)
        layout.addWidget(self.configuration_panel)

        self.runtime_panel = QGroupBox("Arena 工作流")
        self.runtime_panel.setObjectName("arenaRuntimePanel")
        runtime_layout = QVBoxLayout(self.runtime_panel)

        self.selection_panel = QGroupBox("Arena 环境/任务 YAML")
        self.selection_panel.setObjectName("arenaSceneTaskSelector")
        selection_layout = QVBoxLayout(self.selection_panel)
        selection_grid = QGridLayout()
        self.scene_combo = QComboBox()
        self.scene_combo.setObjectName("arenaSceneCombo")
        self.task_combo = QComboBox()
        self.task_combo.setObjectName("arenaTaskCombo")
        self.catalog_status = QLabel("正在扫描 IsaacLab-Arena YAML…")
        self.catalog_status.setObjectName("arenaCatalogStatus")
        self.task_compatibility = QLabel()
        self.task_compatibility.setObjectName("arenaTaskCompatibility")
        self.task_compatibility.setWordWrap(True)
        self.camera_stream_check = QCheckBox("启用相机采集")
        self.camera_stream_check.setObjectName("arenaCameraStreamEnabled")
        self.camera_stream_check.setChecked(True)
        self.camera_stream_hz_spin = QSpinBox()
        self.camera_stream_hz_spin.setObjectName("arenaCameraStreamHz")
        self.camera_stream_hz_spin.setRange(1, 60)
        self.camera_stream_hz_spin.setValue(15)
        self.seed_mode_combo = QComboBox()
        self.seed_mode_combo.setObjectName("arenaSeedMode")
        self.seed_mode_combo.addItem("固定种子", "fixed")
        self.seed_mode_combo.addItem("每次随机", "random")
        self.seed_spin = QSpinBox()
        self.seed_spin.setObjectName("arenaSeed")
        self.seed_spin.setRange(0, 2**31 - 1)
        self.seed_spin.setValue(42)
        self.seed_mode_combo.currentIndexChanged.connect(self._update_seed_state)
        self.episode_count_spin = QSpinBox()
        self.episode_count_spin.setObjectName("arenaEpisodeCount")
        self.episode_count_spin.setRange(1, 10000)
        self.episode_count_spin.setValue(10)
        self.catalog_refresh_button = QPushButton("刷新")
        self.catalog_refresh_button.setObjectName("arenaCatalogRefreshButton")
        selection_grid.addWidget(QLabel("场景"), 0, 0)
        selection_grid.addWidget(self.scene_combo, 0, 1)
        selection_grid.addWidget(QLabel("任务"), 1, 0)
        selection_grid.addWidget(self.task_combo, 1, 1)
        selection_grid.addWidget(self.catalog_refresh_button, 0, 2, 2, 1)
        selection_grid.addWidget(self.catalog_status, 2, 0, 1, 3)
        selection_grid.addWidget(self.task_compatibility, 3, 0, 1, 3)
        selection_grid.addWidget(QLabel("种子"), 4, 0)
        seed_row = QHBoxLayout()
        seed_row.addWidget(self.seed_mode_combo)
        seed_row.addWidget(self.seed_spin)
        seed_row.addStretch(1)
        selection_grid.addLayout(seed_row, 4, 1, 1, 2)
        selection_grid.addWidget(QLabel("回合数"), 5, 0)
        selection_grid.addWidget(self.episode_count_spin, 5, 1)
        selection_layout.addLayout(selection_grid)
        self.reset_randomization_panel = QGroupBox("复位随机化")
        self.reset_randomization_panel.setObjectName("arenaResetRandomization")
        self.reset_randomization_layout = QVBoxLayout(self.reset_randomization_panel)
        self.reset_randomization_status = QLabel()
        self.reset_randomization_status.setObjectName("arenaResetRandomizationStatus")
        self.reset_randomization_status.setWordWrap(True)
        selection_layout.addWidget(self.reset_randomization_panel)
        runtime_layout.addWidget(self.selection_panel)

        self.sensor_panel = QGroupBox("Arena 传感器")
        self.sensor_panel.setObjectName("arenaSensorsPanel")
        sensor_layout = QVBoxLayout(self.sensor_panel)
        sensor_note = QLabel(
            "相机由 Arena 场景/任务 YAML 创建。启用后，图像会随状态与动作一起保存在 HDF5 Episode 中。"
        )
        sensor_note.setWordWrap(True)
        sensor_layout.addWidget(self.camera_stream_check)
        camera_rate_row = QHBoxLayout()
        camera_rate_row.addWidget(QLabel("相机采集频率（Hz）"))
        camera_rate_row.addWidget(self.camera_stream_hz_spin)
        camera_rate_row.addStretch(1)
        sensor_layout.addLayout(camera_rate_row)
        sensor_layout.addWidget(sensor_note)
        layout.addWidget(self.sensor_panel)

        self.launch_panel = QGroupBox("Arena 启动")
        self.launch_panel.setObjectName("arenaLaunchPanel")
        launch_layout = QVBoxLayout(self.launch_panel)
        status_row = QHBoxLayout()
        self.kit_status = QLabel("Kit：未启动")
        self.kit_status.setObjectName("arenaKitStatus")
        self.ros_status = QLabel("VR-UDP：未启动")
        self.ros_status.setObjectName("arenaRosStatus")
        status_row.addWidget(self.kit_status, 1)
        status_row.addWidget(self.ros_status, 1)
        runtime_layout.addLayout(status_row)

        actions = QHBoxLayout()
        self.classic_sim_import_button = QPushButton("转换并加载到经典 Isaac Sim")
        self.classic_sim_import_button.setObjectName("arenaClassicSimImportButton")
        self.classic_sim_import_button.setProperty("variant", "primary")
        self.arena_vr_udp_optional_check = QCheckBox("可选：启动 VR-UDP / ROS 控制桥（真实 Pico 输入）")
        self.arena_vr_udp_optional_check.setObjectName("arenaOptionalVrUdp")
        self.arena_vr_udp_optional_check.setChecked(False)
        self.start_all_button = QPushButton("一键启动 Arena + VR 控制")
        self.start_all_button.setObjectName("arenaStartAllButton")
        self.start_all_button.setProperty("variant", "primary")
        self.start_kit_button = QPushButton("启动 Arena 仿真")
        self.start_kit_button.setObjectName("arenaStartKitButton")
        self.start_kit_button.setProperty("variant", "secondary")
        self.start_ros_button = QPushButton("启动本机 VR 控制")
        self.start_ros_button.setObjectName("arenaStartRosButton")
        self.start_ros_button.setProperty("variant", "secondary")
        self.stop_all_button = QPushButton("全部停止")
        self.stop_all_button.setObjectName("arenaStopAllButton")
        self.stop_all_button.setProperty("variant", "danger")
        self.stop_kit_button = QPushButton("停止 Arena")
        self.stop_kit_button.setObjectName("arenaStopKitButton")
        self.stop_kit_button.setProperty("variant", "danger")
        self.stop_ros_button = QPushButton("停止 VR 控制")
        self.stop_ros_button.setObjectName("arenaStopRosButton")
        self.stop_ros_button.setProperty("variant", "danger")
        actions.addWidget(self.start_kit_button)
        actions.addWidget(self.stop_kit_button)
        actions.addWidget(self.start_ros_button)
        actions.addWidget(self.stop_ros_button)
        launch_layout.addWidget(self.arena_vr_udp_optional_check)
        launch_layout.addLayout(actions)
        convenience_actions = QHBoxLayout()
        convenience_actions.addWidget(self.start_all_button)
        convenience_actions.addWidget(self.stop_all_button)
        launch_layout.addLayout(convenience_actions)

        self.hint = QLabel(
            "选择场景并按需指定任务；任务留空时仅加载场景。上游 YAML 由 Arena Kit 动态加载。"
            "采集由“数据采集”页控制，支持模拟 VR 或可选 VR-UDP 控制桥。"
        )
        self.hint.setObjectName("arenaTeleopHint")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #708096;")
        launch_layout.addWidget(self.hint)
        runtime_layout.addWidget(self.launch_panel)
        layout.addWidget(self.runtime_panel)

        self._arena_catalog = None
        self._local_repo_root = Path(catalog_repo_root or repo_root).expanduser().resolve()
        self._catalog_additional_roots = tuple(
            Path(root).expanduser().resolve() for root in catalog_additional_roots
        )
        local_repo = self._local_repo_root
        self._catalog_environments_root = (
            local_repo.parent
            / "third_party"
            / "IsaacLab-Arena"
            / "isaaclab_arena_environments"
        )
        self._randomization_catalog = ArenaResetRandomizationCatalog(
            self._local_repo_root / "configs" / "environments" / "reset_randomization.yaml"
        )
        self.reset_randomization_checkboxes: dict[str, QCheckBox] = {}
        self._reset_randomization_options: dict[str, tuple[str, str, dict]] = {}
        self._task_compatible = True
        self._scene_compatible = True
        self._can_start = False
        self._kit_running = False
        self._ros_running = False
        self._classic_import_can = False
        self.scene_combo.currentIndexChanged.connect(self._populate_tasks)
        self.task_combo.currentIndexChanged.connect(self._update_task_compatibility)
        self.catalog_refresh_button.clicked.connect(self.refresh_arena_catalog)
        self.repo_path_edit.editingFinished.connect(self.refresh_arena_catalog)
        self.refresh_arena_catalog()

    @property
    def repo_root(self) -> str:
        return self.repo_path_edit.text().strip()

    @property
    def python_path(self) -> str:
        return self.python_path_edit.text().strip()

    @property
    def camera_stream_enabled(self) -> bool:
        return self.camera_stream_check.isChecked()

    @property
    def camera_stream_hz(self) -> int:
        return self.camera_stream_hz_spin.value()

    @property
    def reset_randomization(self) -> dict:
        selected = {key for key, checkbox in self.reset_randomization_checkboxes.items() if checkbox.isChecked()}
        result: dict = {}
        for key, (kind, name, options) in self._reset_randomization_options.items():
            if key not in selected:
                continue
            if kind == "object":
                result.setdefault("objects", {})[name] = {
                    option: list(bounds) for option, bounds in options.items()
                }
            else:
                result["light"] = {
                    "prim_path": options["prim_path"],
                    "intensity": list(options["intensity"]),
                }
        return result

    @property
    def random_seed(self) -> int | None:
        return self.seed_spin.value() if self.seed_mode_combo.currentData() == "fixed" else None

    def set_reset_randomization(self, selection: dict | None) -> None:
        selected = set()
        if isinstance(selection, dict):
            selected.update(f"object:{name}" for name in selection.get("objects", {}))
            if selection.get("light"):
                selected.add("light")
        for key, checkbox in self.reset_randomization_checkboxes.items():
            checkbox.blockSignals(True)
            checkbox.setChecked(key in selected)
            checkbox.blockSignals(False)

    @property
    def catalog_environments_root(self) -> Path:
        return self._catalog_environments_root

    @property
    def selected_task_yaml_path(self) -> str | None:
        if self._arena_catalog is None:
            return None
        task_id = self.task_combo.currentData()
        if not task_id:
            return None
        profile = self._arena_catalog.tasks[task_id]
        if not profile.openflex_compatible:
            raise ValueError(
                f"所选任务暂不能替换为 OpenFlex：{profile.compatibility_note}"
            )
        return None if profile.first_party else str(profile.source_path)

    @property
    def selected_scene_yaml_path(self) -> str | None:
        if self._arena_catalog is None or self.task_combo.currentData():
            return None
        scene_id = self.scene_combo.currentData()
        if not scene_id:
            return None
        profile = self._arena_catalog.scenes[scene_id]
        if not profile.openflex_compatible:
            raise ValueError(
                f"所选 Arena 场景暂不能替换为 OpenFlex：{profile.compatibility_note}"
            )
        return None if profile.first_party else str(profile.source_path)

    @property
    def selected_task_id(self) -> str | None:
        task_id = self.task_combo.currentData()
        return str(task_id) if task_id else None

    @property
    def selected_native_task_id(self) -> str | None:
        task_id = self.selected_task_id
        if not task_id or self._arena_catalog is None:
            return None
        profile = self._arena_catalog.tasks.get(task_id)
        return task_id if profile is not None and profile.first_party else None

    @property
    def selected_scene_id(self) -> str | None:
        scene_id = self.scene_combo.currentData()
        return str(scene_id) if scene_id else None

    @property
    def selected_scene_profile(self):
        if self._arena_catalog is None:
            return None
        scene_id = self.scene_combo.currentData()
        if not scene_id:
            return None
        profile = self._arena_catalog.scenes[scene_id]
        if not profile.openflex_compatible:
            raise ValueError(
                f"所选 Arena 场景暂不能替换为 OpenFlex：{profile.compatibility_note}"
            )
        return profile

    @property
    def selected_task_profile(self):
        if self._arena_catalog is None:
            return None
        task_id = self.task_combo.currentData()
        if not task_id:
            return None
        profile = self._arena_catalog.tasks[task_id]
        if not profile.openflex_compatible:
            raise ValueError(
                f"所选任务暂不能替换为 OpenFlex：{profile.compatibility_note}"
            )
        return profile

    def refresh_arena_catalog(self) -> None:
        previous_scene = self.scene_combo.currentData()
        previous_task = self.task_combo.currentData()
        try:
            catalog = ArenaYamlCatalog(
                self._catalog_environments_root,
                additional_roots=self._catalog_additional_roots,
            )
        except (OSError, ValueError) as error:
            self._arena_catalog = None
            self.scene_combo.clear()
            self.task_combo.clear()
            self.scene_combo.setEnabled(False)
            self.task_combo.setEnabled(False)
            self.catalog_status.setText(f"Arena YAML 目录不可用：{error}")
            self.task_compatibility.setText("")
            self._task_compatible = False
            self.set_start_availability(False, False, False)
            return

        self._arena_catalog = catalog
        self.scene_combo.blockSignals(True)
        self.scene_combo.clear()
        for scene_id, profile in catalog.scenes.items():
            status = "OpenFlex 可用" if profile.openflex_compatible else "不兼容"
            self.scene_combo.addItem(
                f"[{status}] {profile.name} · {scene_id}", scene_id
            )
        selected_scene = self.scene_combo.findData(previous_scene)
        if selected_scene < 0:
            default_scene = next(
                (
                    scene_id
                    for scene_id, profile in catalog.scenes.items()
                    if scene_id == "openflex_box_transport"
                ),
                None,
            )
            if default_scene is None:
                default_scene = next(
                    (
                        scene_id
                        for scene_id, profile in catalog.scenes.items()
                        if profile.openflex_compatible
                    ),
                    None,
                )
            if default_scene is not None:
                selected_scene = self.scene_combo.findData(default_scene)
        self.scene_combo.setCurrentIndex(max(0, selected_scene))
        self.scene_combo.blockSignals(False)
        self._populate_tasks(preferred_task=previous_task)
        compatible_count = sum(task.openflex_compatible for task in catalog.tasks.values())
        self.catalog_status.setText(
            f"Arena 目录：{len(catalog.scenes)} 个场景 / {len(catalog.tasks)} 个任务；"
            f"当前可映射到 OpenFlex：{compatible_count} 个。"
        )
        self.scene_combo.setEnabled(True)
        self.task_combo.setEnabled(True)
        self.catalog_refresh_button.setEnabled(True)

    def _populate_tasks(self, *_args, preferred_task=None) -> None:
        self.task_combo.blockSignals(True)
        self.task_combo.clear()
        self.task_combo.addItem("仅加载所选场景（NoTask，不带操作任务）", "")
        if self._arena_catalog is not None:
            scene_id = self.scene_combo.currentData()
            scene_tasks = self._arena_catalog.tasks_for_scene(scene_id)
            for task_id, profile in scene_tasks.items():
                status = "OpenFlex 可用" if profile.openflex_compatible else "不兼容"
                self.task_combo.addItem(f"[{status}] {profile.name}", task_id)
            if not preferred_task and scene_id == "openflex_box_transport":
                preferred_task = "openflex_dual_arm_box_transport"
        if preferred_task:
            task_index = self.task_combo.findData(preferred_task)
            if task_index >= 0:
                self.task_combo.setCurrentIndex(task_index)
        self.task_combo.blockSignals(False)
        self._update_task_compatibility()

    def _update_task_compatibility(self, *_args) -> None:
        task_id = self.task_combo.currentData()
        scene_id = self.scene_combo.currentData()
        scene = (
            self._arena_catalog.scenes.get(scene_id)
            if self._arena_catalog is not None and scene_id else None
        )
        self._scene_compatible = scene is None or scene.openflex_compatible
        if not task_id or self._arena_catalog is None:
            self._task_compatible = True
            if scene is None:
                self.task_compatibility.setText("未选择 Arena 场景。")
            else:
                state = "可运行" if scene.openflex_compatible else "暂不可运行"
                self.task_compatibility.setText(
                    f"{state} · 仅加载所选场景，不绑定操作任务。\n"
                    f"来源：{scene.source_embodiment}；{scene.compatibility_note}"
                )
        else:
            profile = self._arena_catalog.tasks[task_id]
            self._task_compatible = profile.openflex_compatible
            state = "可运行" if profile.openflex_compatible else "暂不可运行"
            self.task_compatibility.setText(
                f"{state} · {profile.description}\n"
                f"来源：{profile.source_embodiment}；{profile.compatibility_note}"
            )
        self.set_start_availability(
            self._can_start, self._kit_running, self._ros_running
        )
        self.set_classic_import_availability(self._classic_import_can)
        self._update_reset_randomization_options()

    def _update_reset_randomization_options(self) -> None:
        while self.reset_randomization_layout.count():
            item = self.reset_randomization_layout.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self.reset_randomization_status:
                widget.deleteLater()
        self.reset_randomization_checkboxes = {}
        self._reset_randomization_options = {}
        declaration = self._randomization_catalog.for_selection(
            scene_id=str(self.scene_combo.currentData() or "") or None,
            task_id=str(self.task_combo.currentData() or "") or None,
        )
        for object_id, options in declaration.get("objects", {}).items():
            details = []
            if "position_xy_m" in options:
                low, high = options["position_xy_m"]
                details.append(
                    f"XY 偏移 ±{abs(high):g} m"
                    if low == -high
                    else f"XY 偏移 [{low:+g}, {high:+g}] m"
                )
            if "yaw_deg" in options:
                low, high = options["yaw_deg"]
                details.append(f"偏航 [{low:+g}, {high:+g}]°")
            key = f"object:{object_id}"
            checkbox = QCheckBox(f"{object_id}：{'；'.join(details)}")
            checkbox.setObjectName(f"arenaResetRandomizationObject_{object_id}")
            checkbox.toggled.connect(
                lambda _checked: self.reset_randomization_changed.emit()
            )
            self.reset_randomization_layout.addWidget(checkbox)
            self.reset_randomization_checkboxes[key] = checkbox
            self._reset_randomization_options[key] = ("object", object_id, options)
        light = declaration.get("light")
        if light:
            low, high = light["intensity"]
            checkbox = QCheckBox(f"灯光强度 {low:g}–{high:g}（每次复位重新采样）")
            checkbox.setObjectName("arenaResetRandomizationLight")
            checkbox.toggled.connect(
                lambda _checked: self.reset_randomization_changed.emit()
            )
            self.reset_randomization_layout.addWidget(checkbox)
            self.reset_randomization_checkboxes["light"] = checkbox
            self._reset_randomization_options["light"] = ("light", "", light)
        if self.reset_randomization_checkboxes:
            self.reset_randomization_status.setText(
                "只显示该场景/任务 YAML 配置声明的随机化范围；勾选后在每次环境复位时重新采样。"
            )
        else:
            self.reset_randomization_status.setText("此场景/任务未声明复位随机化范围。")
        self.reset_randomization_layout.addWidget(self.reset_randomization_status)

    def set_task_state(
        self,
        kit_running: bool,
        ros_running: bool,
        *,
        kit_state: str = "idle",
        ros_state: str = "idle",
    ) -> None:
        self._kit_running = kit_running
        self._ros_running = ros_running
        state_labels = {
            "idle": "未启动",
            "starting": "启动中",
            "running": "运行中",
            "stopping": "停止中",
            "error": "失败 · 查看日志",
        }
        if kit_running and kit_state == "idle":
            kit_state = "running"
        if ros_running and ros_state == "idle":
            ros_state = "running"
        self.kit_status.setText(f"Kit：{state_labels.get(kit_state, kit_state)}")
        self.ros_status.setText(
            f"VR-UDP 控制桥：{state_labels.get(ros_state, ros_state)}"
        )
        running = kit_running or ros_running
        self.stop_all_button.setEnabled(running)
        self.stop_kit_button.setEnabled(kit_running)
        self.stop_ros_button.setEnabled(ros_running)
        self.repo_path_edit.setEnabled(not running)
        self.browse_button.setEnabled(not running)
        self.python_path_edit.setEnabled(not running)
        self.python_browse_button.setEnabled(not running)
        # Scene, task and sensor changes are allowed while Kit is running; the
        # window asks for confirmation and performs a clean restart.
        self.scene_combo.setEnabled(self._arena_catalog is not None)
        self.task_combo.setEnabled(self._arena_catalog is not None)
        self.catalog_refresh_button.setEnabled(not running)
        self.camera_stream_check.setEnabled(True)
        self._update_seed_state()
        self.arena_vr_udp_optional_check.setEnabled(not running)
        self.set_classic_import_availability(self._classic_import_can)

    def set_start_availability(self, can_start: bool, kit_running: bool, ros_running: bool) -> None:
        self._can_start = can_start
        self._kit_running = kit_running
        self._ros_running = ros_running
        self.start_all_button.setEnabled(
            can_start and self._task_compatible and self._scene_compatible
            and not kit_running and not ros_running
        )
        self.start_kit_button.setEnabled(
            can_start and self._task_compatible and self._scene_compatible
            and not kit_running
        )
        self.start_ros_button.setEnabled(can_start and not ros_running)

    def set_classic_import_availability(self, can_import: bool) -> None:
        self._classic_import_can = can_import
        self.classic_sim_import_button.setEnabled(
            can_import
            and self._scene_compatible
            and self._task_compatible
            and not self._kit_running
            and not self._ros_running
            and bool(self.python_path)
        )

    def _browse_repo(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "选择 Arena 项目目录", self.repo_root)
        if selected:
            self.repo_path_edit.setText(str(Path(selected)))
            self.refresh_arena_catalog()

    def _update_seed_state(self, *_args) -> None:
        self.seed_spin.setEnabled(self.seed_mode_combo.currentData() == "fixed")

    def _browse_python(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Arena Python 3.12 环境",
            self.python_path,
            "Python executable (*)",
        )
        if selected:
            self.python_path_edit.setText(str(Path(selected)))
