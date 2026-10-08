"""Small top-bar selector for the mutually exclusive runtime backends."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QWidget

from .runtime_modes import REAL_MODE, SIM_MODE


class RuntimeModeSelector(QWidget):
    mode_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        label = QLabel("运行模式")
        label.setObjectName("runtimeModeLabel")
        layout.addWidget(label)

        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(True)
        self.buttons = {}
        for mode, title, object_name in (
            (REAL_MODE, "真机", "runtimeModeRealButton"),
            (SIM_MODE, "仿真", "runtimeModeSimButton"),
        ):
            button = QPushButton(title)
            button.setObjectName(object_name)
            button.setCheckable(True)
            button.setFixedWidth(56)
            button.clicked.connect(lambda _checked=False, selected=mode: self.mode_selected.emit(selected))
            self.buttons[mode] = button
            self.button_group.addButton(button)
            layout.addWidget(button)

        self.btn_real = self.buttons[REAL_MODE]
        self.btn_sim = self.buttons[SIM_MODE]

    def set_mode(self, mode: str) -> None:
        button = self.buttons.get(mode)
        if button is not None:
            button.setChecked(True)
