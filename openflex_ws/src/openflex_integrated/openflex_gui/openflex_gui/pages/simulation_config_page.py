"""Single-entry Isaac Lab simulation and capture configuration page."""
from __future__ import annotations

from ..main_window import (
    ARENA_BACKEND,
    ISAACSIM_BACKEND,
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QGroupBox,
    QFont,
    QFormLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('simulationConfigurationPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(14)

    title = QLabel('仿真启动')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    root.addWidget(title)

    subtitle = QLabel(
        "正式采集统一由 Isaac Lab 在唯一 Isaac Sim/Kit 进程中管理。"
        "ROS 2、VR、键盘和 RViz 只作为外围服务；Arena 不再作为第二套采集入口。"
    )
    subtitle.setObjectName("pageSubtitle")
    subtitle.setWordWrap(True)
    root.addWidget(subtitle)

    session_card = QGroupBox("单入口采集会话")
    session_card.setObjectName("unifiedSessionCard")
    session_form = QFormLayout(session_card)
    self.unified_session_backend = QLabel("Isaac Lab → Isaac Sim/Kit")
    self.unified_session_backend.setObjectName("unifiedSessionBackend")
    self.unified_session_state = QLabel("尚未完成环境检查")
    self.unified_session_state.setObjectName("unifiedSessionState")
    self.unified_session_selection = QLabel("机器人、场景、任务和传感器在后续页面统一选择")
    self.unified_session_selection.setObjectName("unifiedSessionSelection")
    self.unified_session_selection.setWordWrap(True)
    session_form.addRow("采集后端", self.unified_session_backend)
    session_form.addRow("会话状态", self.unified_session_state)
    session_form.addRow("配置来源", self.unified_session_selection)
    root.addWidget(session_card)

    backend_card = QGroupBox("仿真后端（互斥）")
    backend_card.setObjectName("simulationBackendSelector")
    # Kept as a hidden compatibility object so old settings and diagnostic
    # tests can be migrated. Formal UI no longer exposes a backend switch.
    backend_card.setVisible(False)
    backend_layout = QVBoxLayout(backend_card)
    backend_hint = QLabel(
        "一次只运行一个仿真后端；后续传感、环境任务和采集页面会随选择切换。"
    )
    backend_hint.setWordWrap(True)
    backend_layout.addWidget(backend_hint)
    backend_buttons = QHBoxLayout()
    self.simulation_backend_group = QButtonGroup(backend_card)
    self.simulation_backend_group.setExclusive(True)
    self.simulation_backend_buttons = {}
    for backend, label, object_name in (
        (ISAACSIM_BACKEND, "Isaac Sim · ROS 2", "simulationBackendIsaacSim"),
        (ARENA_BACKEND, "IsaacLab-Arena", "simulationBackendArena"),
    ):
        button = QPushButton(label)
        button.setObjectName(object_name)
        button.setCheckable(True)
        button.setMinimumHeight(42)
        button.clicked.connect(
            lambda _checked=False, selected=backend:
            self._on_simulation_backend_selected(selected)
        )
        self.simulation_backend_group.addButton(button)
        self.simulation_backend_buttons[backend] = button
        backend_buttons.addWidget(button)
    backend_layout.addLayout(backend_buttons)
    self.simulation_backend_status = QLabel()
    self.simulation_backend_status.setObjectName("simulationBackendStatus")
    self.simulation_backend_status.setWordWrap(True)
    backend_layout.addWidget(self.simulation_backend_status)
    root.addWidget(backend_card)

    for widget in (
        self.simulation_control_panel,
        self.arena_control_panel.launch_panel,
    ):
        parent = widget.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().removeWidget(widget)
        widget.setParent(page)
        widget.setVisible(True)
        root.addWidget(widget)
    # The hidden Isaac Sim/Arena launchers remain available to diagnostics and
    # legacy tests, but this formal workflow launches only the unified worker.
    self.simulation_launch_card.setVisible(False)
    self.simulation_rviz_launch_card.setVisible(False)
    self.simulation_robot_control_card.setVisible(False)
    self.arena_control_panel.launch_panel.setVisible(False)

    diagnostic_card, self.simulation_configuration_log, _ = self._build_log_panel(
        '诊断日志', 'simulationConfigurationLogCard',
        'simulationConfigurationLog',
        '',
    )
    root.addWidget(diagnostic_card, 1)
    return page
