"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

from ..main_window import (
    DEPLOYMENT_TASKS,
    DeploymentCommandBuilder,
    QFont,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
    _DEPLOYMENT_SCRIPT,
    _WORKSPACE_DIR
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('deployPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(12)

    heading = QVBoxLayout()
    eyebrow = QLabel('Workspace / Installer')
    eyebrow.setObjectName('deploymentEyebrow')
    title = QLabel('部署中心')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('对应 install_openflex_drivers_and_build.sh 的全部安装与编译入口。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    heading.addWidget(eyebrow)
    heading.addWidget(title)
    heading.addWidget(subtitle)
    root.addLayout(heading)

    cards = QWidget()
    cards.setObjectName('deploymentCardGrid')
    card_grid = QGridLayout(cards)
    card_grid.setContentsMargins(0, 0, 0, 0)
    card_grid.setHorizontalSpacing(10)
    card_grid.setVerticalSpacing(10)
    self.deployment_card_buttons = []
    self.deployment_card_statuses = {}
    self._deployment_task_id = next(iter(DEPLOYMENT_TASKS))
    for index, task in enumerate(DEPLOYMENT_TASKS.values()):
        card = QFrame()
        card.setObjectName('deploymentTaskCard')
        card.setProperty('taskId', task.task_id)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 13, 14, 13)
        card_layout.setSpacing(7)

        card_title = QLabel(task.label)
        card_title.setObjectName('deploymentCardTitle')
        flag = QLabel(task.script_flag)
        flag.setObjectName('deploymentCardFlag')
        copy = QLabel(task.risk)
        copy.setObjectName('deploymentCardCopy')
        copy.setWordWrap(True)
        card_footer = QHBoxLayout()
        status = QLabel('待执行')
        status.setObjectName('deploymentCardStatus')
        status.setProperty('state', 'idle')
        run_button = self._button('执行', 'primary')
        run_button.setObjectName(f'deploymentRunButton_{task.task_id.replace("-", "_")}')
        run_button.clicked.connect(
            lambda checked=False, task_id=task.task_id: self._on_deployment_card_run(task_id)
        )
        card_footer.addWidget(status)
        card_footer.addStretch(1)
        card_footer.addWidget(run_button)
        card_layout.addWidget(card_title)
        card_layout.addWidget(flag)
        card_layout.addWidget(copy, 1)
        card_layout.addLayout(card_footer)
        card_grid.addWidget(card, index // 2, index % 2)
        self.deployment_card_buttons.append(run_button)
        self.deployment_card_statuses[task.task_id] = status
    card_grid.setColumnStretch(0, 1)
    card_grid.setColumnStretch(1, 1)
    root.addWidget(cards)

    options = QFrame()
    options.setObjectName('deploymentActions')
    options_layout = QVBoxLayout(options)
    options_layout.setContentsMargins(14, 12, 14, 12)
    options_layout.setSpacing(9)

    action_row = QHBoxLayout()
    self.btn_deployment_cancel = self._button('取消任务', 'danger')
    self.btn_deployment_cancel.setEnabled(False)
    self.deployment_status = QLabel('待执行')
    self.deployment_status.setObjectName('deploymentStatus')
    action_row.addWidget(self.btn_deployment_cancel)
    action_row.addStretch(1)
    action_row.addWidget(self.deployment_status)
    options_layout.addLayout(action_row)

    root.addWidget(options)

    log_card, self.deployment_log, _ = self._build_log_panel(
        '部署日志', 'deploymentLogCard', 'deploymentLog',
        '部署和编译命令的实时输出将在这里显示。',
    )

    self.deployment_command_builder = DeploymentCommandBuilder(
        _DEPLOYMENT_SCRIPT, _WORKSPACE_DIR
    )
    self.deployment_runner = self._deployment_runner_factory(
        self.deployment_command_builder
    )
    self._deployment_dialog = None
    self._sudo_prompt_shown = False
    self.deployment_runner.output.connect(self._on_deployment_output)
    self.deployment_runner.state_changed.connect(self._on_deployment_state_changed)
    self.deployment_runner.finished.connect(self._on_deployment_finished)
    self.btn_deployment_cancel.clicked.connect(self.deployment_runner.cancel)

    root.addWidget(log_card, 1)
    return page
