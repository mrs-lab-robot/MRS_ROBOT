"""Cross-page view of currently running simulation and model jobs."""
from __future__ import annotations

from ..main_window import QFont, QGridLayout, QGroupBox, QLabel, QTimer, QVBoxLayout, QWidget


_TASKS = (
    ('isaacsim', '经典仿真'),
    ('rviz', 'RViz'),
    ('arena_kit', 'Arena Kit'),
    ('arena_ros', 'Arena ROS 桥'),
    ('collection', '数据采集'),
    ('data_management', '数据整理'),
    ('training', '模型训练'),
    ('evaluation', '模型评测'),
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('taskCenterPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(14)

    title = QLabel('任务中心')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('汇总仿真、采集、数据整理、训练和评测进程；启动与停止仍在各业务页面操作。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    root.addWidget(title)
    root.addWidget(subtitle)

    status_card = QGroupBox('运行状态')
    status_grid = QGridLayout(status_card)
    status_grid.setHorizontalSpacing(18)
    status_grid.setVerticalSpacing(12)
    self.task_center_status_labels = {}
    for row, (key, label) in enumerate(_TASKS):
        name = QLabel(label)
        state = QLabel('空闲')
        state.setObjectName(f'taskCenterStatus_{key}')
        state.setProperty('state', 'idle')
        status_grid.addWidget(name, row, 0)
        status_grid.addWidget(state, row, 1)
        self.task_center_status_labels[key] = state
    root.addWidget(status_card)

    parent = self.simulation_log_panel.parentWidget()
    if parent is not None and parent.layout() is not None:
        parent.layout().removeWidget(self.simulation_log_panel)
    self.simulation_log_panel.setParent(page)
    self.simulation_log_panel.setVisible(True)
    root.addWidget(self.simulation_log_panel, 1)

    self.task_center_refresh_timer = QTimer(self)
    self.task_center_refresh_timer.setInterval(1000)
    self.task_center_refresh_timer.timeout.connect(self._refresh_task_center_status)
    self.task_center_refresh_timer.start()
    self._refresh_task_center_status()
    return page
