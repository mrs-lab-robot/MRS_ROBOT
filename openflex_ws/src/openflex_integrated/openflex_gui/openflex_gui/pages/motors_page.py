"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from ..main_window import (
    _SRC_DIR,
    os
)


def build(self) -> QWidget:
    manager_dir = os.path.join(
        _SRC_DIR, 'openflex_integrated', 'openflex_manager'
    )
    try:
        adapter = self._motor_adapter_factory(manager_dir)
        adapter.set_theme(self.theme_manager.current_theme)
        page = adapter.create_page()
        if hasattr(page, 'btn_theme_toggle'):
            page.btn_theme_toggle.hide()
        self.motor_manager_adapter = adapter
        return page
    except Exception as exc:
        self.motor_manager_adapter = None
        self._log_err(f'电机管理加载失败: {exc}')
        error_page = self._placeholder_page(
            '电机管理不可用',
            f'无法加载 {manager_dir}\n{exc}',
        )
        error_page.setObjectName('motorManagementErrorPage')
        return error_page
