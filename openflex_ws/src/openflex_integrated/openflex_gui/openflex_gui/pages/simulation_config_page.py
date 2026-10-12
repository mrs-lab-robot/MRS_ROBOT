"""Single-entry Arena simulation configuration page."""
from __future__ import annotations

from pathlib import Path

from ..main_window import (
    process_failure_reason,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProcess,
    QTimer,
    QVBoxLayout,
    QWidget,
    Qt,
    StatusDot,
)
from ..ui_kit import card, card_title


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('simulationConfigurationPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(14)

    # ── 标题 ───────────────────────────────────────────────
    title = QLabel('仿真配置')
    title.setObjectName('pageTitle')
    root.addWidget(title)
    subtitle = QLabel(
        '配置 Arena 仿真运行机器、检查环境。'
        '完成后前往「任务配置」选择场景与任务，「传感启动」配置传感器，'
        '「数据采集」启动完整采集环境。'
    )
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    root.addWidget(subtitle)

    # ── 1. 运行机器 ───────────────────────────────────────
    machine_card, machine_layout = card('simulationMachineCard')
    machine_layout.addWidget(card_title('运行机器'))
    machine_form = QVBoxLayout()
    machine_form.setSpacing(10)

    # 行0: 运行机器下拉(左, 拉伸) + 机器配置按钮(右, 与检查环境同右缘)
    row0 = QHBoxLayout()
    row0.setSpacing(12)
    row0.addWidget(QLabel('运行机器'))
    row0.addWidget(self.simulation_target_combo, 1)
    row0.addWidget(self.btn_simulation_machine_config)
    machine_form.addLayout(row0)

    # 行1: 连接状态(左) + 连接机器 + 检查环境(右对齐)
    row1 = QHBoxLayout()
    row1.setSpacing(12)
    row1.addWidget(QLabel('连接状态'))
    status_row = QHBoxLayout()
    status_row.setSpacing(10)
    self.simulation_connection_status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    self.simulation_connection_status_dot = StatusDot()
    initial_status_text = self.simulation_connection_status.text()
    self.simulation_connection_status_dot.bind_status_label(
        self.simulation_connection_status,
        {state: initial_status_text for state in ('idle', 'pending', 'running', 'error')},
    )
    status_row.addWidget(self.simulation_connection_status_dot)
    status_row.addWidget(self.simulation_connection_status, 1)
    row1.addLayout(status_row, 1)
    self.btn_simulation_connect = self._button('连接机器', 'secondary')
    self.btn_simulation_connect.setObjectName('simulationConnectButton')
    row1.addWidget(self.btn_simulation_connect)
    self.btn_simulation_preflight.setText('检查环境')
    row1.addWidget(self.btn_simulation_preflight)
    machine_form.addLayout(row1)
    machine_layout.addLayout(machine_form)

    def _connect_simulation_target():
        target_id = self.simulation_target_combo.currentData()
        target = self.simulation_targets.get(target_id, {})
        machine_name = self.simulation_target_combo.currentText()
        self._append_simulation_log(f'[连接] 正在连接 {machine_name}…')
        if target.get('local', False):
            isaac_path_text = self.sim_isaac_edit.text().strip()
            isaac_path = Path(isaac_path_text).expanduser()
            connected = bool(isaac_path_text) and isaac_path.exists()
            self.simulation_connection_status.setText(
                '已连接' if connected else 'Isaac Sim 路径不存在'
            )
            self._append_simulation_log(
                f'[连接] {machine_name} 连接成功'
                if connected
                else f'[连接] {machine_name} 连接失败：Isaac Sim 路径不存在'
            )
            if connected:
                self._refresh_simulation_gpu_choices(target)
            return

        host = str(target.get('host', '')).strip()
        user = str(target.get('user', '')).strip()
        try:
            port = int(target.get('port', 22))
        except (TypeError, ValueError):
            port = 0
        if not host or not user or not 1 <= port <= 65535:
            self.simulation_connection_status.setText('远程机器配置无效')
            self._append_simulation_log(f'[连接] {machine_name} 连接失败：远程机器配置无效')
            return

        self.simulation_connection_status.setText('远程连接测试中…')
        process = QProcess(self)
        self._simulation_connect_process = process
        arguments = [
            '-p', str(port),
            '-o', 'BatchMode=yes',
            '-o', 'ConnectTimeout=3',
            '-T',
        ]
        key_path = str(target.get('key_path', '')).strip()
        if key_path:
            arguments.extend(('-i', str(Path(key_path).expanduser())))
        arguments.extend((f'{user}@{host}', 'echo ok'))

        def _on_connect_finished(exit_code, _exit_status):
            if getattr(self, '_simulation_connect_process', None) is process:
                if exit_code == 0:
                    self.simulation_connection_status.setText('已连接')
                    self._append_simulation_log(f'[连接] {machine_name} 连接成功')
                    self._refresh_simulation_gpu_choices(target)
                else:
                    self.simulation_connection_status.setText('远程连接失败')
                    self._append_simulation_log(
                        f'[连接] {machine_name} 连接失败：{process_failure_reason(process, exit_code)}'
                    )
                self._simulation_connect_process = None
            process.deleteLater()

        def _on_connect_error(_error):
            if getattr(self, '_simulation_connect_process', None) is process:
                self.simulation_connection_status.setText('远程连接失败')
                self._append_simulation_log(
                    f'[连接] {machine_name} 连接失败：{process.errorString()}'
                )
                self._simulation_connect_process = None
            process.deleteLater()

        process.finished.connect(_on_connect_finished)
        process.errorOccurred.connect(_on_connect_error)
        process.start('ssh', arguments)

    self.btn_simulation_connect.clicked.connect(_connect_simulation_target)

    def _refresh_simulation_connection_dot():
        status_text = self.simulation_connection_status.text()
        if any(word in status_text for word in ('失败', '错误', '未连接', '不存在', '无效')):
            state = 'error'
        elif any(word in status_text for word in ('就绪', '通过', '成功')):
            state = 'running'
        elif any(word in status_text for word in ('已连接', '连接测试中', '检查', '中')):
            state = 'pending'
        else:
            state = 'idle'

        # StatusDot's binding normally writes its state text into the label;
        # retain the status text owned by main_window.py instead.
        self.simulation_connection_status_dot.set_state(state)
        self.simulation_connection_status.setText(status_text)

        is_running = any(
            getattr(getattr(self, runner_name, None), 'is_running', False)
            for runner_name in ('isaacsim_runner', 'isaaclab_preflight_runner')
        )
        self.btn_simulation_connect.setEnabled(not is_running)
        self.btn_simulation_preflight.setEnabled(not is_running)

    _refresh_simulation_connection_dot()
    self.simulation_connection_status_timer = QTimer(self)
    self.simulation_connection_status_timer.setInterval(500)
    self.simulation_connection_status_timer.timeout.connect(
        _refresh_simulation_connection_dot
    )
    self.simulation_connection_status_timer.start()
    QTimer.singleShot(0, _refresh_simulation_connection_dot)

    root.addWidget(machine_card)

    # ── 2. 运行参数 ───────────────────────────────────────
    param_card, param_layout = card('simulationParamCard')
    param_layout.addWidget(card_title('运行参数'))
    param_form = QGridLayout()
    param_form.setHorizontalSpacing(12)
    param_form.setVerticalSpacing(10)
    display_row = QHBoxLayout()
    display_row.setContentsMargins(0, 0, 0, 0)
    display_row.addWidget(self.sim_headless_check)
    display_row.addWidget(self.sim_webrtc_check)
    display_row.addStretch()
    for row, (label_text, field) in enumerate((
        ('GPU', self.sim_gpu_combo),
        ('物理频率（Hz）', self.sim_physics_spin),
        ('控制频率（Hz）', self.sim_control_spin),
        ('渲染频率（Hz）', self.sim_render_spin),
    )):
        param_form.addWidget(QLabel(label_text), row, 0)
        param_form.addWidget(field, row, 1)
    param_form.addWidget(QLabel('显示模式'), 4, 0)
    param_form.addLayout(display_row, 4, 1)
    param_form.setColumnStretch(1, 1)
    param_layout.addLayout(param_form)
    root.addWidget(param_card)

    # ── 运行日志 ──────────────────────────────────────────
    diagnostic_card, self.simulation_configuration_log, _ = self._build_log_panel(
        '运行日志', 'simulationConfigurationLogCard',
        'simulationConfigurationLog',
        '',
    )
    root.addWidget(diagnostic_card, 1)

    self.btn_simulation_connect.setEnabled(True)
    self.btn_simulation_preflight.setEnabled(True)

    return page
