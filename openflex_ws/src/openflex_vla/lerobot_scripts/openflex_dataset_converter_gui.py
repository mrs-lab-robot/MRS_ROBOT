#!/usr/bin/env python3
"""PyQt5 front-end for OpenFlex LeRobot dataset schema conversion."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import yaml
from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt
from PyQt5.QtGui import QFont, QTextCursor
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


OPENFLEX_VLA_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = OPENFLEX_VLA_DIR.parents[1]
CONVERTER = OPENFLEX_VLA_DIR / "lerobot_scripts" / "convert_dataset_action_to_future_odom.py"
DATASET_MANAGER = OPENFLEX_VLA_DIR / "lerobot_scripts" / "lerobot-edit-dataset.sh"
DEFAULT_SCHEMA = OPENFLEX_VLA_DIR / "config" / "schemas" / "chassis_lio_act_vel.yaml"
GENERATED_SCHEMA = OPENFLEX_VLA_DIR / "config" / "schemas" / "gui_dataset_convert.yaml"
DEFAULT_DATASET_ROOT = Path.home() / ".cache" / "huggingface" / "lerobot" / "local"


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data if isinstance(data, dict) else {}


def _get(data: dict[str, Any], path: tuple[str, ...], default: Any = None) -> Any:
    value: Any = data
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return default
        value = value[key]
    return value


def _checked(fields: dict[str, QCheckBox], name: str) -> bool:
    return bool(fields[name].isChecked())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OpenFlex 数据集转换上位机")
        self.setMinimumSize(980, 760)
        self._proc: QProcess | None = None
        self._default_schema = _load_yaml(DEFAULT_SCHEMA)

        self.obs_chassis_enable: dict[str, QCheckBox] = {}
        self.obs_chassis_fields: dict[tuple[str, str], QCheckBox] = {}
        self.action_chassis_enable: dict[str, QCheckBox] = {}
        self.action_chassis_fields: dict[tuple[str, str], QCheckBox] = {}
        self.camera_enable: dict[str, QCheckBox] = {}
        self.camera_rgb: dict[str, QCheckBox] = {}
        self.camera_depth: dict[str, QCheckBox] = {}
        self.manage_buttons: list[QPushButton] = []
        self.manage_root_edits: list[QLineEdit] = []
        self.manage_repo_edits: list[QLineEdit] = []
        self._syncing_manage_paths = False
        self._last_management_command = ""

        self._build_ui()
        self._load_schema_to_controls(self._default_schema)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        title = QLabel("OpenFlex LeRobot 数据集转换")
        title.setFont(QFont("Sans", 18, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        root.addWidget(title)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_conversion_page(), "数据集转换")
        self.tabs.addTab(self._build_manage_view_page(), "数据集信息")
        self.tabs.addTab(self._build_manage_edit_page(), "数据集编辑")
        self._current_log_context = "conversion"

    def _build_conversion_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        self.convert_tabs = QTabWidget()
        self.convert_tabs.addTab(self._build_dataset_tab(), "数据集")
        self.convert_tabs.addTab(self._build_observation_tab(), "Observation")
        self.convert_tabs.addTab(self._build_action_tab(), "Action")
        self.convert_tabs.addTab(self._build_log_tab(), "日志")
        layout.addWidget(self.convert_tabs, 1)

        controls = QHBoxLayout()
        self.btn_check = QPushButton("检查配置")
        self.btn_check.setMinimumHeight(42)
        self.btn_check.clicked.connect(lambda: self._start_conversion(dry_run=True))
        self.btn_convert = QPushButton("开始转换")
        self.btn_convert.setMinimumHeight(42)
        self.btn_convert.clicked.connect(lambda: self._start_conversion(dry_run=False))
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setMinimumHeight(42)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_process)
        controls.addWidget(self.btn_check)
        controls.addWidget(self.btn_convert)
        controls.addWidget(self.btn_stop)
        controls.addStretch(1)
        layout.addLayout(controls)
        return page

    def _build_dataset_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        paths = QGroupBox("路径")
        form = QFormLayout(paths)
        self.dataset_edit = QLineEdit(str(DEFAULT_DATASET_ROOT))
        self.output_edit = QLineEdit("")
        self.existing_schema_edit = QLineEdit(str(DEFAULT_SCHEMA))
        self.generated_schema_edit = QLineEdit(str(GENERATED_SCHEMA))

        form.addRow("输入数据集", self._path_row(self.dataset_edit, self._browse_dataset))
        form.addRow("输出数据集", self._path_row(self.output_edit, self._browse_output))
        form.addRow("已有 schema", self._path_row(self.existing_schema_edit, self._browse_schema_file))
        form.addRow("生成 schema 保存到", self._path_row(self.generated_schema_edit, self._browse_generated_schema))
        layout.addWidget(paths)

        schema_mode = QGroupBox("Schema 来源")
        mode_layout = QVBoxLayout(schema_mode)
        self.radio_generated = QRadioButton("使用界面勾选生成 schema")
        self.radio_existing = QRadioButton("使用已有 schema YAML")
        self.radio_generated.setChecked(True)
        self.radio_existing.toggled.connect(self._on_schema_mode_changed)
        mode_layout.addWidget(self.radio_generated)
        mode_layout.addWidget(self.radio_existing)
        layout.addWidget(schema_mode)

        options = QGroupBox("转换选项")
        opt_layout = QFormLayout(options)
        self.allow_missing_check = QCheckBox("缺失字段用 0.0 补齐")
        self.overwrite_check = QCheckBox("覆盖已存在输出目录")
        self.no_backup_check = QCheckBox("原地转换时不备份")
        self.base_dt_edit = QLineEdit("")
        self.base_dt_edit.setPlaceholderText("留空自动推断；旧 pose/path 常用 0.2")
        opt_layout.addRow("", self.allow_missing_check)
        opt_layout.addRow("", self.overwrite_check)
        opt_layout.addRow("", self.no_backup_check)
        opt_layout.addRow("底盘速度反推 dt", self.base_dt_edit)
        layout.addWidget(options)

        topics = QGroupBox("ROS 话题")
        topic_form = QFormLayout(topics)
        self.lio_topic_edit = QLineEdit("/fastlio2/lio_odom")
        self.fk_topic_edit = QLineEdit("/odom")
        self.imu_topic_edit = QLineEdit("/livox/imu")
        self.cmd_vel_source_edit = QLineEdit("/cmd_vel")
        self.cmd_vel_command_edit = QLineEdit("/cmd_vel")
        topic_form.addRow("LIO odom", self.lio_topic_edit)
        topic_form.addRow("FK odom", self.fk_topic_edit)
        topic_form.addRow("IMU", self.imu_topic_edit)
        topic_form.addRow("Action source", self.cmd_vel_source_edit)
        topic_form.addRow("Action command", self.cmd_vel_command_edit)
        layout.addWidget(topics)

        layout.addStretch(1)
        return tab

    def _path_row(self, edit: QLineEdit, callback, *, button_text: str = "选择") -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        button = QPushButton(button_text)
        button.clicked.connect(callback)
        layout.addWidget(edit, 1)
        layout.addWidget(button)
        return row

    def _build_observation_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        scalar = QHBoxLayout()
        scalar.addWidget(self._build_body_obs_group())
        scalar.addWidget(self._build_robot_obs_group())
        layout.addLayout(scalar)
        layout.addWidget(self._build_camera_group())
        layout.addStretch(1)
        return tab

    def _build_body_obs_group(self) -> QWidget:
        group = QGroupBox("底盘 Observation")
        layout = QVBoxLayout(group)
        self._add_chassis_obs_block(layout, "lio_pose", "LIO 位姿", ("x", "y", "theta"))
        self._add_chassis_obs_block(layout, "lio_velocity", "LIO 速度", ("vx", "vy", "wz"))
        self._add_chassis_obs_block(layout, "map_pose", "Map 位姿", ("x", "y", "theta"))
        self._add_chassis_obs_block(layout, "fk_velocity", "FK 速度", ("vx", "vy", "wz"))
        self._add_chassis_obs_block(
            layout,
            "imu",
            "IMU",
            (
                "angular_vel_x",
                "angular_vel_y",
                "angular_vel_z",
                "linear_acc_x",
                "linear_acc_y",
                "linear_acc_z",
            ),
        )
        return group

    def _add_chassis_obs_block(self, layout: QVBoxLayout, key: str, title: str, fields: tuple[str, ...]) -> None:
        enabled = QCheckBox(title)
        self.obs_chassis_enable[key] = enabled
        layout.addWidget(enabled)
        grid = QGridLayout()
        for idx, field in enumerate(fields):
            cb = QCheckBox(field)
            self.obs_chassis_fields[(key, field)] = cb
            grid.addWidget(cb, idx // 3, idx % 3)
        layout.addLayout(grid)

    def _build_robot_obs_group(self) -> QWidget:
        group = QGroupBox("本体 Observation")
        layout = QVBoxLayout(group)
        self.obs_left_arm_check = QCheckBox("左臂关节位置")
        self.obs_right_arm_check = QCheckBox("右臂关节位置")
        self.obs_head_check = QCheckBox("头部关节位置")
        self.obs_lift_pos_check = QCheckBox("升降台位置")
        self.obs_lift_vel_check = QCheckBox("升降台速度")
        layout.addWidget(self.obs_left_arm_check)
        layout.addWidget(self.obs_right_arm_check)
        layout.addWidget(self.obs_head_check)
        layout.addWidget(self.obs_lift_pos_check)
        layout.addWidget(self.obs_lift_vel_check)
        return group

    def _build_camera_group(self) -> QWidget:
        group = QGroupBox("相机 Observation")
        grid = QGridLayout(group)
        grid.addWidget(QLabel("相机"), 0, 0)
        grid.addWidget(QLabel("启用"), 0, 1)
        grid.addWidget(QLabel("RGB"), 0, 2)
        grid.addWidget(QLabel("Depth"), 0, 3)
        for row, key in enumerate(("right_wrist", "left_wrist", "head", "base"), start=1):
            self.camera_enable[key] = QCheckBox()
            self.camera_rgb[key] = QCheckBox()
            self.camera_depth[key] = QCheckBox()
            grid.addWidget(QLabel(key), row, 0)
            grid.addWidget(self.camera_enable[key], row, 1)
            grid.addWidget(self.camera_rgb[key], row, 2)
            grid.addWidget(self.camera_depth[key], row, 3)
        return group

    def _build_action_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.addWidget(self._build_robot_action_group())
        layout.addWidget(self._build_chassis_action_group())
        return tab

    def _build_robot_action_group(self) -> QWidget:
        group = QGroupBox("本体 Action")
        layout = QVBoxLayout(group)
        self.action_left_arm_check = QCheckBox("左臂关节位置")
        self.action_right_arm_check = QCheckBox("右臂关节位置")
        self.action_head_check = QCheckBox("头部关节位置")
        self.action_lift_pos_check = QCheckBox("升降台位置")
        self.action_lift_vel_check = QCheckBox("升降台速度")
        layout.addWidget(self.action_left_arm_check)
        layout.addWidget(self.action_right_arm_check)
        layout.addWidget(self.action_head_check)
        layout.addWidget(self.action_lift_pos_check)
        layout.addWidget(self.action_lift_vel_check)
        layout.addStretch(1)
        return group

    def _build_chassis_action_group(self) -> QWidget:
        group = QGroupBox("底盘 Action")
        layout = QVBoxLayout(group)
        enabled = QCheckBox("速度动作 /cmd_vel")
        self.action_chassis_enable["velocity"] = enabled
        layout.addWidget(enabled)
        grid = QGridLayout()
        for idx, field in enumerate(("vx", "vy", "wz")):
            cb = QCheckBox(field)
            self.action_chassis_fields[("velocity", field)] = cb
            grid.addWidget(cb, 0, idx)
        layout.addLayout(grid)
        layout.addStretch(1)
        return group

    def _build_log_tab(self) -> QWidget:
        tab = QWidget()
        self.log_tab = tab
        layout = QVBoxLayout(tab)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Monospace", 9))
        layout.addWidget(self.log_view, 1)
        clear = QPushButton("清空日志")
        clear.clicked.connect(self.log_view.clear)
        layout.addWidget(clear)
        return tab

    def _build_manage_path_group(self, root_callback, dataset_callback) -> QGroupBox:
        group = QGroupBox("数据集路径")
        form = QFormLayout(group)
        root_edit = QLineEdit(str(DEFAULT_DATASET_ROOT))
        repo_edit = QLineEdit("")
        repo_edit.setPlaceholderText("例如 pick_yellow_cuboid_to_blue_30fps2")
        root_edit.textChanged.connect(lambda text, src=root_edit: self._sync_manage_root(text, src))
        repo_edit.textChanged.connect(lambda text, src=repo_edit: self._sync_manage_repo(text, src))
        self.manage_root_edits.append(root_edit)
        self.manage_repo_edits.append(repo_edit)
        form.addRow("根目录", self._path_row(root_edit, root_callback))
        form.addRow("数据集名称", self._path_row(repo_edit, dataset_callback, button_text="选择"))
        return group

    def _build_manage_view_page(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(self._build_manage_path_group(self._browse_manage_root, self._browse_manage_dataset))

        actions_group = QGroupBox("查看类操作")
        actions_layout = QGridLayout(actions_group)
        for col, (label, command) in enumerate(
            (("查看信息", "info"), ("查看任务", "show-tasks"), ("列出 Episodes", "list-episodes"))
        ):
            button = QPushButton(label)
            button.setMinimumHeight(40)
            button.clicked.connect(lambda _checked=False, cmd=command: self._start_dataset_management(cmd))
            self.manage_buttons.append(button)
            actions_layout.addWidget(button, 0, col)
        layout.addWidget(actions_group)

        manage_log_group = QGroupBox("日志")
        manage_log_layout = QVBoxLayout(manage_log_group)
        self.manage_log_view = QTextEdit()
        self.manage_log_view.setReadOnly(True)
        self.manage_log_view.setFont(QFont("Monospace", 9))
        manage_log_layout.addWidget(self.manage_log_view, 1)
        clear = QPushButton("清空管理日志")
        clear.clicked.connect(self.manage_log_view.clear)
        manage_log_layout.addWidget(clear)
        layout.addWidget(manage_log_group, 1)
        return tab

    def _build_manage_edit_page(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.modify_group = QGroupBox("修改任务参数")
        modify_form = QFormLayout(self.modify_group)
        self.manage_new_repo_edit = QLineEdit("")
        self.manage_new_repo_edit.setPlaceholderText("modify 后生成的新数据集名称")
        self.manage_new_task_edit = QLineEdit("")
        self.manage_new_task_edit.setPlaceholderText("modify-task 使用的新任务描述")
        modify_form.addRow("新数据集名称", self.manage_new_repo_edit)
        modify_form.addRow("新任务描述", self.manage_new_task_edit)
        modify_page = QWidget()
        modify_layout = QVBoxLayout(modify_page)
        modify_layout.addWidget(self._build_manage_path_group(self._browse_manage_root, self._browse_manage_dataset))
        modify_layout.addWidget(self.modify_group)
        modify_layout.addLayout(self._build_manage_action_buttons())

        self.delete_group = QGroupBox("删除 Episodes 参数")
        delete_form = QFormLayout(self.delete_group)
        self.manage_delete_repo_edit = QLineEdit("")
        self.manage_delete_repo_edit.setPlaceholderText("delete 后生成的新数据集名称")
        self.manage_episode_indices_edit = QLineEdit("")
        self.manage_episode_indices_edit.setPlaceholderText("例如 0,5,10 或 0-9")
        delete_form.addRow("新数据集名称", self.manage_delete_repo_edit)
        delete_form.addRow("删除的 Episodes", self.manage_episode_indices_edit)
        delete_page = QWidget()
        delete_layout = QVBoxLayout(delete_page)
        delete_layout.addWidget(self._build_manage_path_group(self._browse_manage_root, self._browse_manage_dataset))
        delete_layout.addWidget(self.delete_group)
        delete_layout.addLayout(self._build_manage_action_buttons())

        self.split_group = QGroupBox("分割数据集参数")
        split_layout = QVBoxLayout(self.split_group)

        split_mode_row = QHBoxLayout()
        self.split_ratio_radio = QRadioButton("按比例分割")
        self.split_episode_radio = QRadioButton("按 Episode 列表分割")
        self.split_ratio_radio.setChecked(True)
        self.split_ratio_radio.toggled.connect(self._on_split_mode_changed)
        split_mode_row.addWidget(self.split_ratio_radio, 2)
        split_mode_row.addWidget(self.split_episode_radio, 3)
        split_layout.addLayout(split_mode_row)

        split_fields_row = QHBoxLayout()

        self.split_ratio_widget = QWidget()
        split_ratio_form = QFormLayout(self.split_ratio_widget)
        self.split_train_ratio_edit = QLineEdit("0.8")
        self.split_val_ratio_edit = QLineEdit("0.2")
        split_ratio_form.addRow("Train 比例", self.split_train_ratio_edit)
        split_ratio_form.addRow("Val 比例", self.split_val_ratio_edit)

        self.split_episode_widget = QWidget()
        split_episode_form = QFormLayout(self.split_episode_widget)
        self.split_train_episodes_edit = QLineEdit("")
        self.split_train_episodes_edit.setPlaceholderText("例如 0,1,2 或 0-9")
        self.split_val_episodes_edit = QLineEdit("")
        self.split_val_episodes_edit.setPlaceholderText("例如 10,11 或 12-15")
        split_episode_form.addRow("Train Episodes", self.split_train_episodes_edit)
        split_episode_form.addRow("Val Episodes", self.split_val_episodes_edit)

        split_fields_row.addWidget(self.split_ratio_widget, 2)
        split_fields_row.addWidget(self.split_episode_widget, 3)
        split_layout.addLayout(split_fields_row)
        split_page = QWidget()
        split_page_layout = QVBoxLayout(split_page)
        split_page_layout.addWidget(self._build_manage_path_group(self._browse_manage_root, self._browse_manage_dataset))
        split_page_layout.addWidget(self.split_group)
        split_page_layout.addLayout(self._build_manage_action_buttons())

        self.merge_group = QGroupBox("合并数据集参数")
        merge_form = QFormLayout(self.merge_group)
        self.merge_output_repo_edit = QLineEdit("")
        self.merge_output_repo_edit.setPlaceholderText("合并后的新数据集名称")
        self.merge_pick_edit = QLineEdit("")
        self.merge_pick_edit.setPlaceholderText("选择一个要加入合并的数据集")
        self.merge_repo_ids_edit = QLineEdit("")
        self.merge_repo_ids_edit.setPlaceholderText("例如 repo_a, repo_b, repo_c")
        merge_form.addRow("合并输出名称", self.merge_output_repo_edit)
        merge_form.addRow("选择输入数据集", self._path_row(self.merge_pick_edit, self._browse_merge_dataset, button_text="添加"))
        merge_form.addRow("输入数据集列表", self.merge_repo_ids_edit)
        merge_page = QWidget()
        merge_layout = QVBoxLayout(merge_page)
        merge_layout.addWidget(self._build_manage_path_group(self._browse_manage_root, self._browse_manage_dataset))
        merge_layout.addWidget(self.merge_group)
        merge_layout.addLayout(self._build_manage_action_buttons())

        self.manage_edit_tabs = QTabWidget()
        self.manage_edit_tabs.addTab(modify_page, "修改任务")
        self.manage_edit_tabs.addTab(delete_page, "删除 Episodes")
        self.manage_edit_tabs.addTab(split_page, "分割数据集")
        self.manage_edit_tabs.addTab(merge_page, "合并数据集")
        self.manage_edit_tabs.currentChanged.connect(self._on_edit_operation_changed)
        layout.addWidget(self.manage_edit_tabs)

        manage_edit_log_group = QGroupBox("日志")
        manage_edit_log_layout = QVBoxLayout(manage_edit_log_group)
        self.manage_edit_log_view = QTextEdit()
        self.manage_edit_log_view.setReadOnly(True)
        self.manage_edit_log_view.setFont(QFont("Monospace", 9))
        manage_edit_log_layout.addWidget(self.manage_edit_log_view, 1)
        clear = QPushButton("清空编辑日志")
        clear.clicked.connect(self.manage_edit_log_view.clear)
        manage_edit_log_layout.addWidget(clear)
        layout.addWidget(manage_edit_log_group, 1)

        self._on_edit_operation_changed()
        self._on_split_mode_changed()
        self._set_manage_edit_tabs_fixed_height(split_page)
        return tab

    def _set_manage_edit_tabs_fixed_height(self, reference_page: QWidget) -> None:
        frame_extra = self.manage_edit_tabs.sizeHint().height() - self.manage_edit_tabs.currentWidget().sizeHint().height()
        fixed_height = max(
            self.manage_edit_tabs.minimumSizeHint().height(),
            reference_page.sizeHint().height() + max(frame_extra, 0),
        )
        self.manage_edit_tabs.setFixedHeight(fixed_height)

    def _build_manage_action_buttons(self) -> QHBoxLayout:
        controls = QHBoxLayout()
        execute = QPushButton("执行当前编辑操作")
        execute.setMinimumHeight(42)
        execute.clicked.connect(self._start_selected_edit_operation)
        self.manage_buttons.append(execute)
        controls.addWidget(execute)
        clear = QPushButton("清空管理输入")
        clear.setMinimumHeight(40)
        clear.clicked.connect(self._reset_management_form)
        self.manage_buttons.append(clear)
        controls.addWidget(clear)
        controls.addStretch(1)
        return controls

    def _load_schema_to_controls(self, schema: dict[str, Any]) -> None:
        self._set_schema_checkbox(
            self.obs_chassis_enable,
            self.obs_chassis_fields,
            schema,
            ("observations", "chassis"),
        )
        self._set_schema_checkbox(
            self.action_chassis_enable,
            self.action_chassis_fields,
            schema,
            ("actions", "chassis"),
        )

        self.obs_left_arm_check.setChecked(bool(_get(schema, ("observations", "arms", "left", "enabled"), True)))
        self.obs_right_arm_check.setChecked(bool(_get(schema, ("observations", "arms", "right", "enabled"), True)))
        self.obs_head_check.setChecked(bool(_get(schema, ("observations", "head", "enabled"), False)))
        self.obs_lift_pos_check.setChecked(bool(_get(schema, ("observations", "lift", "position"), False)))
        self.obs_lift_vel_check.setChecked(bool(_get(schema, ("observations", "lift", "velocity"), False)))

        self.action_left_arm_check.setChecked(bool(_get(schema, ("actions", "arms", "left", "enabled"), True)))
        self.action_right_arm_check.setChecked(bool(_get(schema, ("actions", "arms", "right", "enabled"), True)))
        self.action_head_check.setChecked(bool(_get(schema, ("actions", "head", "enabled"), False)))
        action_lift_position = bool(_get(schema, ("actions", "lift", "position"), False))
        action_lift_velocity = bool(_get(schema, ("actions", "lift", "velocity"), False))
        self.action_lift_pos_check.setChecked(action_lift_position)
        self.action_lift_vel_check.setChecked(action_lift_velocity)

        for key in self.camera_enable:
            self.camera_enable[key].setChecked(bool(_get(schema, ("observations", "cameras", key, "enabled"), False)))
            self.camera_rgb[key].setChecked(bool(_get(schema, ("observations", "cameras", key, "rgb"), True)))
            self.camera_depth[key].setChecked(bool(_get(schema, ("observations", "cameras", key, "depth"), False)))

        self.lio_topic_edit.setText(str(_get(schema, ("observations", "chassis", "lio_velocity", "topic"), "/fastlio2/lio_odom")))
        self.fk_topic_edit.setText(str(_get(schema, ("observations", "chassis", "fk_velocity", "topic"), "/odom")))
        self.imu_topic_edit.setText(str(_get(schema, ("observations", "chassis", "imu", "topic"), "/livox/imu")))
        self.cmd_vel_source_edit.setText(str(_get(schema, ("actions", "chassis", "velocity", "source_topic"), "/cmd_vel")))
        self.cmd_vel_command_edit.setText(str(_get(schema, ("actions", "chassis", "velocity", "command_topic"), "/cmd_vel")))

    def _set_schema_checkbox(
        self,
        groups: dict[str, QCheckBox],
        fields: dict[tuple[str, str], QCheckBox],
        schema: dict[str, Any],
        base_path: tuple[str, ...],
    ) -> None:
        for key, cb in groups.items():
            cb.setChecked(bool(_get(schema, base_path + (key, "enabled"), False)))
        for (group_key, field), cb in fields.items():
            cb.setChecked(bool(_get(schema, base_path + (group_key, "fields", field), False)))

    def _build_schema_from_controls(self) -> dict[str, Any]:
        cameras = {}
        default_cameras = _get(self._default_schema, ("observations", "cameras"), {})
        for key in self.camera_enable:
            base_cfg = dict(default_cameras.get(key, {})) if isinstance(default_cameras, dict) else {}
            base_cfg.update(
                {
                    "enabled": self.camera_enable[key].isChecked(),
                    "rgb": self.camera_rgb[key].isChecked(),
                    "depth": self.camera_depth[key].isChecked(),
                }
            )
            cameras[key] = base_cfg

        return {
            "schema_name": "gui_dataset_convert",
            "version": 1,
            "observations": {
                "chassis": {
                    "lio_pose": {
                        "enabled": _checked(self.obs_chassis_enable, "lio_pose"),
                        "topic": self.lio_topic_edit.text().strip() or "/fastlio2/lio_odom",
                        "relative": "episode",
                        "fields": self._fields("obs", "lio_pose", ("x", "y", "theta")),
                    },
                    "lio_velocity": {
                        "enabled": _checked(self.obs_chassis_enable, "lio_velocity"),
                        "topic": self.lio_topic_edit.text().strip() or "/fastlio2/lio_odom",
                        "fields": self._fields("obs", "lio_velocity", ("vx", "vy", "wz")),
                    },
                    "map_pose": {
                        "enabled": _checked(self.obs_chassis_enable, "map_pose"),
                        "source": "tf",
                        "map_frame": "map",
                        "base_frame": "base_link",
                        "fields": self._fields("obs", "map_pose", ("x", "y", "theta")),
                    },
                    "fk_velocity": {
                        "enabled": _checked(self.obs_chassis_enable, "fk_velocity"),
                        "topic": self.fk_topic_edit.text().strip() or "/odom",
                        "fields": self._fields("obs", "fk_velocity", ("vx", "vy", "wz")),
                    },
                    "imu": {
                        "enabled": _checked(self.obs_chassis_enable, "imu"),
                        "topic": self.imu_topic_edit.text().strip() or "/livox/imu",
                        "fields": self._fields(
                            "obs",
                            "imu",
                            (
                                "angular_vel_x",
                                "angular_vel_y",
                                "angular_vel_z",
                                "linear_acc_x",
                                "linear_acc_y",
                                "linear_acc_z",
                            ),
                        ),
                    },
                },
                "arms": {
                    "left": {"enabled": self.obs_left_arm_check.isChecked(), "positions": True},
                    "right": {"enabled": self.obs_right_arm_check.isChecked(), "positions": True},
                },
                "head": {"enabled": self.obs_head_check.isChecked(), "positions": True},
                "lift": {
                    "enabled": self.obs_lift_pos_check.isChecked() or self.obs_lift_vel_check.isChecked(),
                    "position": self.obs_lift_pos_check.isChecked(),
                    "velocity": self.obs_lift_vel_check.isChecked(),
                },
                "cameras": cameras,
            },
            "actions": {
                "chassis": {
                    "velocity": {
                        "enabled": _checked(self.action_chassis_enable, "velocity"),
                        "source_topic": self.cmd_vel_source_edit.text().strip() or "/cmd_vel",
                        "command_topic": self.cmd_vel_command_edit.text().strip() or "/cmd_vel",
                        "fields": self._fields("action", "velocity", ("vx", "vy", "wz")),
                    }
                },
                "arms": {
                    "left": {"enabled": self.action_left_arm_check.isChecked(), "positions": True},
                    "right": {"enabled": self.action_right_arm_check.isChecked(), "positions": True},
                },
                "head": {"enabled": self.action_head_check.isChecked(), "positions": True},
                "lift": {
                    "enabled": self.action_lift_pos_check.isChecked() or self.action_lift_vel_check.isChecked(),
                    "position": self.action_lift_pos_check.isChecked(),
                    "velocity": self.action_lift_vel_check.isChecked(),
                },
            },
        }

    def _fields(self, kind: str, group: str, names: tuple[str, ...]) -> dict[str, bool]:
        if kind == "obs":
            source = self.obs_chassis_fields
        else:
            source = self.action_chassis_fields
        return {name: bool(source[(group, name)].isChecked()) for name in names}

    def _browse_dataset(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择输入数据集", self.dataset_edit.text())
        if path:
            self.dataset_edit.setText(path)
            if not self.output_edit.text().strip():
                self.output_edit.setText(path.rstrip("/") + "_schema")

    def _browse_output(self) -> None:
        start = self.output_edit.text().strip() or str(DEFAULT_DATASET_ROOT)
        path = QFileDialog.getExistingDirectory(self, "选择输出数据集目录", start)
        if path:
            self.output_edit.setText(path)

    def _sync_manage_root(self, text: str, source: QLineEdit) -> None:
        if self._syncing_manage_paths:
            return
        self._syncing_manage_paths = True
        for edit in self.manage_root_edits:
            if edit is not source:
                edit.setText(text)
        self._syncing_manage_paths = False

    def _sync_manage_repo(self, text: str, source: QLineEdit) -> None:
        if self._syncing_manage_paths:
            return
        self._syncing_manage_paths = True
        for edit in self.manage_repo_edits:
            if edit is not source:
                edit.setText(text)
        self._syncing_manage_paths = False

    def _current_manage_root(self) -> str:
        return self.manage_root_edits[0].text().strip() if self.manage_root_edits else ""

    def _current_manage_repo(self) -> str:
        return self.manage_repo_edits[0].text().strip() if self.manage_repo_edits else ""

    def _browse_manage_root(self) -> None:
        start = self._current_manage_root() or str(DEFAULT_DATASET_ROOT)
        path = QFileDialog.getExistingDirectory(self, "选择数据集根目录", start)
        if path:
            if self.manage_root_edits:
                self.manage_root_edits[0].setText(path)

    def _browse_manage_dataset(self) -> None:
        start = self._current_manage_root() or str(DEFAULT_DATASET_ROOT)
        path = QFileDialog.getExistingDirectory(self, "选择数据集目录", start)
        if not path:
            return
        dataset_path = Path(path).expanduser().resolve()
        if self.manage_root_edits:
            self.manage_root_edits[0].setText(str(dataset_path.parent))
        if self.manage_repo_edits:
            self.manage_repo_edits[0].setText(dataset_path.name)
        if not self.merge_output_repo_edit.text().strip():
            self.merge_output_repo_edit.setText(f"{dataset_path.name}_merged")

    def _browse_merge_dataset(self) -> None:
        start = self._current_manage_root() or str(DEFAULT_DATASET_ROOT)
        path = QFileDialog.getExistingDirectory(self, "选择要合并的数据集目录", start)
        if not path:
            return
        dataset_path = Path(path).expanduser().resolve()
        self.merge_pick_edit.setText(str(dataset_path))
        repo_name = dataset_path.name
        existing = [item.strip() for item in self.merge_repo_ids_edit.text().split(",") if item.strip()]
        if repo_name not in existing:
            existing.append(repo_name)
        self.merge_repo_ids_edit.setText(", ".join(existing))

    def _browse_schema_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 schema YAML",
            str(DEFAULT_SCHEMA.parent),
            "YAML files (*.yaml *.yml);;All files (*)",
        )
        if path:
            self.existing_schema_edit.setText(path)
            self._load_schema_to_controls(_load_yaml(Path(path)))

    def _browse_generated_schema(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "保存生成 schema",
            self.generated_schema_edit.text(),
            "YAML files (*.yaml *.yml);;All files (*)",
        )
        if path:
            self.generated_schema_edit.setText(path)

    def _on_schema_mode_changed(self) -> None:
        self.existing_schema_edit.setEnabled(self.radio_existing.isChecked())
        self.generated_schema_edit.setEnabled(self.radio_generated.isChecked())

    def _on_split_mode_changed(self) -> None:
        ratio_mode = self.split_ratio_radio.isChecked()
        self.split_ratio_widget.setEnabled(ratio_mode)
        self.split_episode_widget.setEnabled(not ratio_mode)

    def _selected_edit_operation(self) -> str:
        operations = ("modify-task", "delete-episodes", "split", "merge")
        return operations[self.manage_edit_tabs.currentIndex()]

    def _on_edit_operation_changed(self) -> None:
        return

    def _reset_management_form(self) -> None:
        for edit in self.manage_root_edits:
            edit.setText(str(DEFAULT_DATASET_ROOT))
        for edit in self.manage_repo_edits:
            edit.clear()
        self.manage_new_repo_edit.clear()
        self.manage_new_task_edit.clear()
        self.manage_delete_repo_edit.clear()
        self.manage_episode_indices_edit.clear()
        self.split_train_ratio_edit.setText("0.8")
        self.split_val_ratio_edit.setText("0.2")
        self.split_train_episodes_edit.clear()
        self.split_val_episodes_edit.clear()
        self.merge_output_repo_edit.clear()
        self.merge_pick_edit.clear()
        self.merge_repo_ids_edit.clear()
        self.manage_edit_tabs.setCurrentIndex(0)
        self.split_ratio_radio.setChecked(True)

    def _start_selected_edit_operation(self) -> None:
        self._start_dataset_management(self._selected_edit_operation())

    def _parse_episode_range_text(self, text: str) -> list[int]:
        values: list[int] = []
        for raw_part in text.split(","):
            part = raw_part.strip()
            if not part:
                continue
            if "-" in part:
                start_text, end_text = part.split("-", 1)
                start = int(start_text.strip())
                end = int(end_text.strip())
                if end < start:
                    raise ValueError(f"非法区间: {part}")
                values.extend(range(start, end + 1))
            else:
                values.append(int(part))
        deduped = sorted(set(values))
        if not deduped:
            raise ValueError("请至少输入一个 episode")
        return deduped

    def _build_split_config(self) -> str:
        if self.split_ratio_radio.isChecked():
            train_ratio = float(self.split_train_ratio_edit.text().strip())
            val_ratio = float(self.split_val_ratio_edit.text().strip())
            if train_ratio <= 0 or val_ratio <= 0:
                raise ValueError("分割比例必须大于 0")
            if train_ratio + val_ratio > 1.0:
                raise ValueError("train + val 比例之和必须 <= 1.0")
            payload = {"train": train_ratio, "val": val_ratio}
        else:
            train_episodes = self._parse_episode_range_text(self.split_train_episodes_edit.text().strip())
            val_episodes = self._parse_episode_range_text(self.split_val_episodes_edit.text().strip())
            overlap = sorted(set(train_episodes) & set(val_episodes))
            if overlap:
                raise ValueError(f"train/val episode 不能重复: {overlap}")
            payload = {"train": train_episodes, "val": val_episodes}
        return json.dumps(payload, ensure_ascii=True)

    def _build_merge_repo_ids(self) -> str:
        repo_ids = [item.strip() for item in self.merge_repo_ids_edit.text().split(",") if item.strip()]
        if len(repo_ids) < 2:
            raise ValueError("合并至少需要 2 个输入数据集")
        return json.dumps(repo_ids, ensure_ascii=True)

    def _save_generated_schema(self) -> Path:
        path = Path(self.generated_schema_edit.text().strip()).expanduser()
        if not path.is_absolute():
            path = WORKSPACE_ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        schema = self._build_schema_from_controls()
        with path.open("w", encoding="utf-8") as f:
            yaml.safe_dump(schema, f, sort_keys=False, allow_unicode=False)
        self._log(f"generated schema: {path}")
        return path.resolve()

    def _selected_schema_path(self) -> Path:
        if self.radio_existing.isChecked():
            return Path(self.existing_schema_edit.text().strip()).expanduser().resolve()
        return self._save_generated_schema()

    def _start_conversion(self, *, dry_run: bool) -> None:
        self._current_log_context = "conversion"
        dataset = self.dataset_edit.text().strip()
        if not dataset:
            self._log("error: 请选择输入数据集")
            return

        try:
            schema_path = self._selected_schema_path()
        except Exception as exc:
            self._log(f"error: 生成 schema 失败: {exc}")
            return

        args = [
            str(CONVERTER),
            "--dataset",
            dataset,
            "--schema-config",
            str(schema_path),
        ]
        output = self.output_edit.text().strip()
        if output:
            args.extend(["--output-dataset", output])
        if self.allow_missing_check.isChecked():
            args.append("--allow-missing")
        if self.overwrite_check.isChecked():
            args.append("--overwrite-output")
        if self.no_backup_check.isChecked():
            args.append("--no-backup")
        base_dt = self.base_dt_edit.text().strip()
        if base_dt:
            args.extend(["--base-trajectory-dt", base_dt])
        if dry_run:
            args.append("--dry-run")

        self._start_process(sys.executable, args)

    def _start_dataset_management(self, command: str) -> None:
        if command in {"modify-task", "delete-episodes", "split", "merge"}:
            self._current_log_context = "manage_edit"
        else:
            self._current_log_context = "manage_view"
        self._last_management_command = command
        root = self._current_manage_root()
        if not root:
            self._log("error: 请选择数据集根目录")
            return
        repo_id = self._current_manage_repo()
        if command != "merge" and not repo_id:
            self._log("error: 请输入数据集名称")
            return

        args = [str(DATASET_MANAGER), command, "--root", root]
        if command != "merge":
            args.extend(["--repo_id", repo_id])
        if command == "modify-task":
            new_repo_id = self.manage_new_repo_edit.text().strip()
            new_task = self.manage_new_task_edit.text().strip()
            if not new_repo_id:
                self._log("error: modify-task 需要新数据集名称")
                return
            if not new_task:
                self._log("error: modify-task 需要新任务描述")
                return
            args.extend(["--new_repo_id", new_repo_id, "--new_task", new_task])
        elif command == "delete-episodes":
            new_repo_id = self.manage_delete_repo_edit.text().strip()
            if not new_repo_id:
                self._log("error: delete-episodes 需要新数据集名称")
                return
            try:
                episode_indices = json.dumps(
                    self._parse_episode_range_text(self.manage_episode_indices_edit.text().strip()),
                    ensure_ascii=True,
                )
            except Exception as exc:
                self._log(f"error: delete-episodes 输入无效: {exc}")
                return
            args.extend(["--new_repo_id", new_repo_id, "--episode_indices", episode_indices])
        elif command == "split":
            try:
                split_config = self._build_split_config()
            except Exception as exc:
                self._log(f"error: split 配置无效: {exc}")
                return
            args.extend(["--splits", split_config])
        elif command == "merge":
            output_repo = self.merge_output_repo_edit.text().strip()
            if not output_repo:
                self._log("error: merge 需要合并后的新数据集名称")
                return
            try:
                repo_ids = self._build_merge_repo_ids()
            except Exception as exc:
                self._log(f"error: merge 输入无效: {exc}")
                return
            args = [str(DATASET_MANAGER), "merge", "--root", root, "--new_repo_id", output_repo, "--repo_ids", repo_ids]

        self._start_process("bash", args)

    def _start_process(self, program: str, args: list[str]) -> None:
        if self._proc is not None:
            self._log("已有进程正在运行")
            return

        self._proc = QProcess(self)
        self._proc.setWorkingDirectory(str(WORKSPACE_ROOT))
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        self._proc.setProcessEnvironment(env)
        self._proc.readyReadStandardOutput.connect(self._read_stdout)
        self._proc.readyReadStandardError.connect(self._read_stderr)
        self._proc.finished.connect(self._process_finished)
        self._proc.errorOccurred.connect(self._process_error)

        self._set_running(True)
        if self._current_log_context == "manage_edit":
            self.tabs.setCurrentIndex(2)
        elif self._current_log_context == "manage_view":
            self.tabs.setCurrentIndex(1)
        else:
            self.tabs.setCurrentIndex(0)
            self.convert_tabs.setCurrentWidget(self.log_tab)
        self._log("=" * 80)
        self._log(time.strftime("%Y-%m-%d %H:%M:%S"))
        self._log("running: " + " ".join([program] + args))
        self._proc.start(program, args)

    def _read_stdout(self) -> None:
        if self._proc is None:
            return
        data = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self._log(data.rstrip())

    def _read_stderr(self) -> None:
        if self._proc is None:
            return
        data = bytes(self._proc.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self._log(data.rstrip())

    def _process_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._log(f"process finished: exit_code={exit_code}")
        self._proc = None
        self._set_running(False)

    def _process_error(self, _error: QProcess.ProcessError) -> None:
        if self._proc is None:
            return
        self._log(f"process error: {self._proc.errorString()}")

    def _stop_process(self) -> None:
        if self._proc is not None:
            self._log("terminating process...")
            self._proc.terminate()

    def _set_running(self, running: bool) -> None:
        self.btn_check.setEnabled(not running)
        self.btn_convert.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        for button in self.manage_buttons:
            button.setEnabled(not running)

    def _log(self, text: str) -> None:
        if self._current_log_context == "conversion":
            self.log_view.append(text)
            self.log_view.moveCursor(QTextCursor.End)
        elif self._current_log_context == "manage_view" and hasattr(self, "manage_log_view"):
            self.manage_log_view.append(text)
            self.manage_log_view.moveCursor(QTextCursor.End)
        elif self._current_log_context == "manage_edit" and hasattr(self, "manage_edit_log_view"):
            self.manage_edit_log_view.append(text)
            self.manage_edit_log_view.moveCursor(QTextCursor.End)


def main() -> int:
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
