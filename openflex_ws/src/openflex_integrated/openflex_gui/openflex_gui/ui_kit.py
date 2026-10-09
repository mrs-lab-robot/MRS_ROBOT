"""Shared UI helpers that follow docs/ui-style-guide.md."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame, QLabel, QVBoxLayout, QHBoxLayout, QPushButton, QTextEdit,
    QWidget, QSizePolicy
)
from PySide6.QtGui import QFont
from PySide6.QtCore import QObject, Signal


def card(name: str) -> tuple[QFrame, QVBoxLayout]:
    """Create a card container with standard margins and spacing."""
    frame = QFrame()
    frame.setObjectName(name)
    frame.setProperty('card', True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    return frame, layout


def compact_card(name: str) -> tuple[QFrame, QVBoxLayout]:
    """Create a compact card container for status displays."""
    frame = QFrame()
    frame.setObjectName(name)
    frame.setProperty('card', True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)
    return frame, layout


def page_title(text: str) -> QLabel:
    """Create a page title label (follows ui-style-guide.md)."""
    label = QLabel(text)
    label.setObjectName('pageTitle')
    return label


def page_subtitle(text: str) -> QLabel:
    """Create a page subtitle label with word wrap."""
    label = QLabel(text)
    label.setObjectName('pageSubtitle')
    label.setWordWrap(True)
    return label


def card_title(text: str) -> QLabel:
    """Create a card title label."""
    label = QLabel(text)
    label.setObjectName('cardTitle')
    return label


def card_copy(text: str) -> QLabel:
    """Create a card description label with word wrap."""
    label = QLabel(text)
    label.setObjectName('cardCopy')
    label.setWordWrap(True)
    return label


def button(text: str, variant: str) -> QPushButton:
    """
    Create a styled button with variant.

    Args:
        text: Button text
        variant: 'primary', 'secondary', 'danger', or 'text'
    """
    btn = QPushButton(text)
    btn.setProperty('variant', variant)
    btn.setMinimumHeight(36)
    return btn


def build_log_panel(
    title: str,
    panel_name: str,
    log_name: str,
    placeholder: str,
    *,
    title_name: str | None = None,
    extra_header_widget: QWidget | None = None,
) -> tuple[QFrame, QTextEdit, QPushButton]:
    """
    Create a consistent log panel for control-center pages.

    Returns:
        (panel_frame, log_textedit, clear_button)
    """
    panel = QFrame()
    panel.setObjectName(panel_name)
    panel.setProperty('standardLogPanel', True)
    panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    layout = QVBoxLayout(panel)
    layout.setContentsMargins(15, 14, 15, 15)
    layout.setSpacing(8)

    header = QHBoxLayout()
    title_label = QLabel(title)
    title_label.setObjectName(title_name or f'{log_name}Title')
    title_label.setProperty('standardLogTitle', True)
    title_label.setMinimumWidth(72)
    header.addWidget(title_label)
    header.addStretch(1)

    if extra_header_widget is not None:
        header.addWidget(extra_header_widget)

    clear_button = button('清空', 'text')
    clear_button.setObjectName(f'{log_name}ClearButton')
    clear_button.setProperty('standardLogClear', True)
    header.addWidget(clear_button)

    log = QTextEdit()
    log.setObjectName(log_name)
    log.setProperty('standardLogView', True)
    log.setReadOnly(True)
    log.document().setMaximumBlockCount(4000)
    log.setFont(QFont('Monospace', 12))
    log.setMinimumHeight(180)
    log.setPlaceholderText(placeholder)
    log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    clear_button.clicked.connect(log.clear)

    layout.addLayout(header)
    layout.addWidget(log, 1)
    return panel, log, clear_button


class StatusDot(QLabel):
    """
    Small colored dot status indicator.

    States:
        idle: gray - not started
        pending: yellow - checking/connecting
        running: green - online/running
        error: red - failed/offline
    """
    _COLORS = {
        'idle':    '#888888',
        'pending': '#f1c40f',
        'running': '#2ecc71',
        'error':   '#e74c3c',
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.status_label = None
        self._state = 'idle'
        self._state_texts = {
            'idle': '待启动',
            'running': '运行中',
            'error': '异常',
        }
        self.set_state('idle')

    def bind_status_label(self, label: QLabel, state_texts: dict):
        """Bind a label to display state text alongside the dot."""
        self.status_label = label
        self._state_texts = state_texts
        label.setText(state_texts.get(self._state, self._state))

    def set_state(self, state: str):
        """Change the dot state and update bound label."""
        self._state = state
        c = self._COLORS.get(state, self._COLORS['idle'])
        self.setStyleSheet(
            f"background-color: {c}; border-radius: 8px; border: 1px solid #555;"
        )
        if self.status_label is not None:
            self.status_label.setText(self._state_texts.get(state, state))


def build_control_step(
    number: str,
    title: str,
    description: str,
    dot: StatusDot,
    buttons: tuple,
    state_texts: dict,
    primary: bool = False
) -> QFrame:
    """
    Build a control workflow step card.

    Args:
        number: Step number label (e.g., "1", "2", "3")
        title: Step title
        description: Step description
        dot: StatusDot widget for state indication
        buttons: Tuple of action buttons
        state_texts: Dict mapping state names to display text
        primary: Whether this is the primary/highlighted step
    """
    from PySide6.QtCore import Qt

    step = QFrame()
    step.setObjectName('controlStep')
    step.setProperty('primaryStep', primary)
    step.setMinimumHeight(196 if primary else 116)
    if primary:
        step.setMinimumWidth(430)
    layout = QHBoxLayout(step)
    layout.setContentsMargins(20, 15, 20, 15)
    layout.setSpacing(14)

    number_label = QLabel(number)
    number_label.setObjectName('stepNumber')
    number_label.setAlignment(Qt.AlignCenter)
    number_label.setFixedSize(30, 30)
    layout.addWidget(number_label, 0, Qt.AlignTop)

    copy_layout = QVBoxLayout()
    copy_layout.setSpacing(4)
    title_label = QLabel(title)
    title_label.setObjectName('controlStepTitle')
    title_label.setFont(QFont('Sans', 11, QFont.Weight.Bold))
    description_label = QLabel(description)
    description_label.setObjectName('controlStepCopy')
    description_label.setWordWrap(True)
    status_layout = QHBoxLayout()
    status_layout.setSpacing(6)
    status_label = QLabel()
    status_label.setObjectName('statusText')
    dot.bind_status_label(status_label, state_texts)
    status_layout.addWidget(dot)
    status_layout.addWidget(status_label)
    status_layout.addStretch(1)
    copy_layout.addWidget(title_label)
    copy_layout.addWidget(description_label)
    copy_layout.addLayout(status_layout)

    layout.addWidget(number_label, 0, Qt.AlignTop)
    layout.addLayout(copy_layout, 1)
    actions = QVBoxLayout()
    actions.setSpacing(6)
    for btn in buttons:
        btn.setFixedWidth(154)
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        actions.addWidget(btn)
    actions.addStretch(1)
    layout.addLayout(actions)
    return step
