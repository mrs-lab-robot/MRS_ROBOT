#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Configuration dialogs for training servers and simulation machines.
Extracted from main_window.py to reduce coupling.
"""

import os

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QLineEdit, QSpinBox,
    QLabel, QDialogButtonBox, QGroupBox
)


class TrainingServerDialog(QDialog):
    """Edit one local or SSH training target without exposing credentials in logs."""

    def __init__(self, server: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('服务器配置')
        self.setMinimumWidth(520)
        server = server or {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(server.get('name', ''))
        self.host_edit = QLineEdit(server.get('host', ''))
        self.port_edit = QSpinBox()
        self.port_edit.setRange(1, 65535)
        try:
            self.port_edit.setValue(int(server.get('port', 22)))
        except (TypeError, ValueError):
            self.port_edit.setValue(22)
        self.user_edit = QLineEdit(server.get('user', ''))
        self.key_edit = QLineEdit(server.get('key_path', ''))
        self.remote_root_edit = QLineEdit(server.get('remote_root', ''))
        self.python_edit = QLineEdit(server.get('python', ''))
        self.env_edit = QLineEdit(server.get('environment', ''))
        self.key_edit.setPlaceholderText('例如 ~/.ssh/train_server（可留空，使用 ssh-agent）')
        self.remote_root_edit.setPlaceholderText('例如 /home/user/data/lerobot')
        self.python_edit.setPlaceholderText('例如 /home/user/miniforge3/envs/lerobot/bin/python')
        self.env_edit.setPlaceholderText('例如 lerobot-pi05')
        for label, widget in (
            ('名称', self.name_edit), ('服务器地址', self.host_edit),
            ('SSH 端口', self.port_edit), ('用户名', self.user_edit),
            ('SSH 私钥路径', self.key_edit), ('远程数据目录', self.remote_root_edit),
            ('Python 路径', self.python_edit), ('Conda 环境', self.env_edit),
        ):
            form.addRow(label, widget)
        layout.addLayout(form)
        hint = QLabel('本机不需要填写 SSH 信息；远程训练建议配置 SSH 密钥或 ssh-agent。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def server(self) -> dict:
        return {
            'name': self.name_edit.text().strip(),
            'host': self.host_edit.text().strip(),
            'port': self.port_edit.value(),
            'user': self.user_edit.text().strip(),
            'key_path': os.path.expanduser(self.key_edit.text().strip()),
            'remote_root': self.remote_root_edit.text().strip(),
            'python': self.python_edit.text().strip(),
            'environment': self.env_edit.text().strip(),
        }


class SimulationMachineConfigDialog(QDialog):
    """Edit the stable software/connection environment for one YAML machine profile."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('simulationMachineConfigDialog')
        self.setWindowTitle('机器配置')
        self.setMinimumWidth(620)
        root = QVBoxLayout(self)
        self.profile_title = QLabel()
        self.profile_title.setObjectName('simulationMachineConfigTitle')
        self.profile_title.setStyleSheet('font-weight: 700; font-size: 15px;')
        root.addWidget(self.profile_title)

        connection_group = QGroupBox('连接信息')
        connection_form = QFormLayout(connection_group)
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName('simulationMachineName')
        self.host_edit = QLineEdit()
        self.host_edit.setObjectName('simulationHost')
        self.user_edit = QLineEdit()
        self.user_edit.setObjectName('simulationUser')
        self.port_spin = QSpinBox()
        self.port_spin.setObjectName('simulationPort')
        self.port_spin.setRange(1, 65535)
        self.key_edit = QLineEdit()
        self.key_edit.setObjectName('simulationKeyPath')
        self.key_edit.setPlaceholderText('可留空，使用启动端 ssh-agent')
        connection_form.addRow('显示名称', self.name_edit)
        connection_form.addRow('主机地址', self.host_edit)
        connection_form.addRow('SSH 用户', self.user_edit)
        connection_form.addRow('SSH 端口', self.port_spin)
        connection_form.addRow('启动端私钥路径（可选）', self.key_edit)
        root.addWidget(connection_group)

        environment_group = QGroupBox('软件与运行环境')
        environment_form = QFormLayout(environment_group)
        self.ros_setup_edit = QLineEdit()
        self.ros_setup_edit.setObjectName('simulationRosSetup')
        self.isaac_ros2_utils_setup_edit = QLineEdit()
        self.isaac_ros2_utils_setup_edit.setObjectName('simulationIsaacRos2UtilsSetup')
        self.isaac_ros2_utils_setup_edit.setPlaceholderText('可留空；需要 isaac_ros2_scripts 时填写其工作区 setup.bash')
        self.underlay_edit = QLineEdit()
        self.underlay_edit.setObjectName('simulationUnderlaySetup')
        self.repo_edit = QLineEdit()
        self.repo_edit.setObjectName('simulationRepoRoot')
        self.isaac_edit = QLineEdit()
        self.isaac_edit.setObjectName('simulationIsaacPath')
        self.vla_workspace_edit = QLineEdit()
        self.vla_workspace_edit.setObjectName('simulationVlaWorkspace')
        self.lerobot_python_edit = QLineEdit()
        self.lerobot_python_edit.setObjectName('simulationLeRobotPython')
        self.lerobot_pythonpath_edit = QLineEdit()
        self.lerobot_pythonpath_edit.setObjectName('simulationLeRobotPythonpath')
        self.display_edit = QLineEdit()
        self.display_edit.setObjectName('simulationDisplay')
        for label, widget in (
            ('ROS 2 setup.bash', self.ros_setup_edit),
            ('Isaac ROS 工具 underlay（可选）', self.isaac_ros2_utils_setup_edit),
            ('OpenFleX underlay', self.underlay_edit),
            ('Isaac 仿真仓库', self.repo_edit),
            ('Isaac Sim 安装目录', self.isaac_edit),
            ('VLA / LeRobot 工作区', self.vla_workspace_edit),
            ('LeRobot Python', self.lerobot_python_edit),
            ('LeRobot Python 扩展路径', self.lerobot_pythonpath_edit),
            ('DISPLAY', self.display_edit),
        ):
            environment_form.addRow(label, widget)
        root.addWidget(environment_group)
        self.arena_environment_group = QGroupBox('统一仿真运行与数据路径')
        self.arena_environment_group.setObjectName('arenaMachineEnvironment')
        arena_form = QFormLayout(self.arena_environment_group)
        self.arena_repo_edit = QLineEdit()
        self.arena_repo_edit.setObjectName('arenaRepoRoot')
        self.arena_python_edit = QLineEdit()
        self.arena_python_edit.setObjectName('arenaPythonPath')
        self.arena_client_address_edit = QLineEdit()
        self.arena_client_address_edit.setObjectName('arenaClientAddress')
        self.arena_client_address_edit.setPlaceholderText(
            '留空时自动探测；探测失败时使用此回退地址'
        )
        self.arena_hdf5_root_edit = QLineEdit()
        self.arena_hdf5_root_edit.setObjectName('arenaHdf5Root')
        self.arena_hdf5_root_edit.setPlaceholderText('仿真机上的 HDF5 保存目录，例如 /data/arena/hdf5')
        arena_form.addRow('仿真仓库目录', self.arena_repo_edit)
        arena_form.addRow('Isaac Lab Python', self.arena_python_edit)
        arena_form.addRow('仿真客户端回连地址（自动探测失败时回退）', self.arena_client_address_edit)
        arena_form.addRow('原始 Episode 根目录', self.arena_hdf5_root_edit)
        # New names point to the same widgets. Legacy attributes stay alive for
        # migration and diagnostic commands that still reference Arena names.
        self.isaac_lab_python_edit = self.arena_python_edit
        self.episode_root_edit = self.arena_hdf5_root_edit
        self.sim_client_address_edit = self.arena_client_address_edit
        root.addWidget(self.arena_environment_group)

        hint = QLabel(
            '这些稳定环境值保存在当前机器 YAML 中；远程路径填写目标机器上的绝对路径。'
            'Arena 旧字段仅作为兼容别名，正式采集由 Isaac Lab 单入口管理。'
        )
        hint.setWordWrap(True)
        hint.setStyleSheet('color: #708096;')
        root.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._profile_id = 'local'
        self._local = True

    def set_profile(self, profile: dict):
        """Load profile data into the dialog form."""
        # Import here to avoid circular dependency
        from .main_window import MainWindow

        self._profile_id = str(profile['id'])
        self._local = bool(profile['local'])
        self.setWindowTitle(f"机器配置 · {profile['name']}")
        self.profile_title.setText(f"{profile['name']}  ·  {self._profile_id}")
        self.name_edit.setText(str(profile['name']))
        self.host_edit.setText(str(profile.get('host', '')))
        self.user_edit.setText(str(profile.get('user', '')))
        self.port_spin.setValue(MainWindow._bounded_int(profile.get('port', 22), 22, 1, 65535))
        self.key_edit.setText(str(profile.get('key_path', '')))
        self.ros_setup_edit.setText(str(profile.get('ros_setup', '')))
        self.isaac_ros2_utils_setup_edit.setText(
            str(profile.get('isaac_ros2_utils_setup', ''))
        )
        self.underlay_edit.setText(str(profile.get('underlay_setup', '')))
        self.repo_edit.setText(str(profile.get('repo_root', '')))
        self.isaac_edit.setText(str(profile.get('isaac_path', '')))
        self.vla_workspace_edit.setText(str(profile.get('vla_workspace', '')))
        self.lerobot_python_edit.setText(str(profile.get('lerobot_python', '')))
        self.lerobot_pythonpath_edit.setText(str(profile.get('lerobot_pythonpath', '')))
        self.display_edit.setText(str(profile.get('display', ':0')))
        self.arena_repo_edit.setText(
            str(profile.get('arena_repo_root', '') or profile.get('repo_root', ''))
        )
        self.arena_python_edit.setText(
            str(profile.get('isaac_lab_python', '') or profile.get('arena_python_path', ''))
        )
        self.arena_client_address_edit.setText(
            str(profile.get('sim_client_address', '') or profile.get('arena_client_address', ''))
        )
        self.arena_hdf5_root_edit.setText(
            str(profile.get('episode_root', '') or profile.get('arena_hdf5_root', ''))
        )
        for widget in (self.host_edit, self.user_edit, self.port_spin, self.key_edit):
            widget.setEnabled(not self._local)
        self.arena_environment_group.setVisible(True)

    def profile(self, base: dict) -> dict:
        """Extract profile data from the dialog form."""
        updated = dict(base)
        updated.update({
            'id': self._profile_id,
            'name': self.name_edit.text().strip(),
            'local': self._local,
            'host': self.host_edit.text().strip(),
            'user': self.user_edit.text().strip(),
            'port': self.port_spin.value(),
            'key_path': os.path.expanduser(self.key_edit.text().strip()),
            'ros_setup': self.ros_setup_edit.text().strip(),
            'isaac_ros2_utils_setup': self.isaac_ros2_utils_setup_edit.text().strip(),
            'underlay_setup': self.underlay_edit.text().strip(),
            'repo_root': self.repo_edit.text().strip(),
            'isaac_path': self.isaac_edit.text().strip(),
            'vla_workspace': self.vla_workspace_edit.text().strip(),
            'lerobot_python': self.lerobot_python_edit.text().strip(),
            'lerobot_pythonpath': self.lerobot_pythonpath_edit.text().strip(),
            'display': self.display_edit.text().strip(),
        })
        updated['isaac_lab_python'] = self.arena_python_edit.text().strip()
        updated['episode_root'] = self.arena_hdf5_root_edit.text().strip()
        updated['sim_client_address'] = self.arena_client_address_edit.text().strip()
        # Keep the old keys synchronized for the diagnostic rollback path.
        updated['arena_repo_root'] = self.arena_repo_edit.text().strip()
        updated['arena_python_path'] = updated['isaac_lab_python']
        updated['arena_client_address'] = updated['sim_client_address']
        updated['arena_hdf5_root'] = updated['episode_root']
        return updated
