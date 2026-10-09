#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Motor management methods extracted from MainWindow.
This mixin contains all motor and CAN bus related functionality.
"""

from PySide6.QtWidgets import QWidget, QVBoxLayout, QGroupBox, QHBoxLayout, QPushButton, QLabel
from PySide6.QtCore import QProcess, QTimer

from .helpers import process_running, iface_exists, iface_up
from .constants import WORKSPACE_DIR, ROBOT_CAN_CONFIG, PAGE_MOTOR
from .runtime_modes import is_simulated_mode


class MotorMixin:
    """Mixin providing motor management functionality for MainWindow."""

    def _release_motor_management(self):
        """Release motor management resources and rebuild clean page."""
        old_adapter = self.motor_manager_adapter
        old_page = self.motor_page
        if old_adapter is not None:
            old_adapter.shutdown()

        # Rebuild the page, which creates a fresh adapter via motors_page.build()
        replacement = self._build_motor_management_page()
        self.page_stack.removeWidget(old_page)
        self.page_stack.insertWidget(PAGE_MOTOR, replacement)
        self.motor_page = replacement
        if old_page is not None:
            old_page.deleteLater()
        self._append_log('已退出电机维护模式并释放直接硬件连接')

    def _activate_motor_management(self):
        """Activate motor management and connect to CAN bus."""
        adapter = self.motor_manager_adapter
        if adapter is None:
            return
        try:
            adapter.initialize_controller()
            adapter.set_theme(self.theme_manager.current_theme)
            self.motor_page.setEnabled(True)
            self.motor_page.setToolTip('')
        except Exception as exc:
            self.motor_page.setEnabled(False)
            self.motor_page.setToolTip(f'电机控制器初始化失败: {exc}')
            self._append_log(f'[Motor] 电机控制器初始化失败: {exc}')

    def _build_motor_management_page(self) -> QWidget:
        """Build the motor management and CAN control page."""
        from .pages.motors_page import build
        from PySide6.QtWidgets import QTextEdit, QFrame

        page = build(self)
        existing_log = page.findChild(QTextEdit, 'motorManagerLog')
        if existing_log is not None:
            self.motor_diagnostic_log = existing_log
            return page

        layout = page.layout()
        if layout is None:
            layout = QVBoxLayout(page)
            layout.setContentsMargins(14, 14, 14, 14)
            layout.setSpacing(12)
        diagnostic_card, self.motor_diagnostic_log, _ = self._build_log_panel(
            '诊断日志', 'motorDiagnosticLogCard', 'motorManagerLog',
            '电机维护页面的诊断信息会显示在这里。',
        )
        layout.addWidget(diagnostic_card, 1)
        return page

    def _on_enable_can(self):
        """Handle enable CAN button click."""
        if self._proc_can is not None and self._proc_can.state() != QProcess.NotRunning:
            self.can_status_label.setText('CAN 总线已在运行')
            return
        self._start_enable_can()

    def _start_enable_can(self):
        """Start the CAN enable process."""
        self._proc_can = QProcess(self)
        self._proc_can.readyReadStandardOutput.connect(
            lambda: self._append_log(self._proc_can.readAllStandardOutput().data().decode())
        )
        self._proc_can.readyReadStandardError.connect(
            lambda: self._append_log(self._proc_can.readAllStandardError().data().decode())
        )
        self._proc_can.finished.connect(self._enable_can_worker)

        self.can_status_label.setText('正在启动 CAN 总线...')
        self._set_can_buttons_enabled(False)
        self._append_log('[CAN] 启动 CAN 总线')

        from .constants import CAN_HELPER
        self._proc_can.start('pkexec', [CAN_HELPER])

    def _enable_can_worker(self, exit_code, exit_status):
        """Handle CAN enable process completion."""
        if exit_code == 0 and exit_status == QProcess.NormalExit:
            self.can_status_label.setText('CAN 总线已启动')
            self._append_log('[CAN] CAN 总线启动成功')
            self._set_can_buttons_enabled(True)
            self._refresh_can_ui_state()
        else:
            self.can_status_label.setText(f'CAN 总线启动失败（退出码 {exit_code}）')
            self._append_log(f'[CAN] CAN 总线启动失败（退出码 {exit_code}）')
            self._set_can_buttons_enabled(True)

    def _on_disable_can(self):
        """Handle disable CAN button click."""
        if self._proc_can_disable is not None and self._proc_can_disable.state() != QProcess.NotRunning:
            self.can_status_label.setText('CAN 总线正在停止中')
            return
        self._proc_can_disable = QProcess(self)
        self._proc_can_disable.readyReadStandardOutput.connect(
            lambda: self._append_log(self._proc_can_disable.readAllStandardOutput().data().decode())
        )
        self._proc_can_disable.readyReadStandardError.connect(
            lambda: self._append_log(self._proc_can_disable.readAllStandardError().data().decode())
        )
        self._proc_can_disable.finished.connect(self._disable_can_worker)

        self.can_status_label.setText('正在停止 CAN 总线...')
        self._set_can_buttons_enabled(False)
        self._append_log('[CAN] 停止 CAN 总线')

        from .constants import DISABLE_CAN_HELPER
        self._proc_can_disable.start('pkexec', [DISABLE_CAN_HELPER])

    def _disable_can_worker(self, exit_code, exit_status):
        """Handle CAN disable process completion."""
        if exit_code == 0 and exit_status == QProcess.NormalExit:
            self.can_status_label.setText('CAN 总线已停止')
            self._append_log('[CAN] CAN 总线已停止')
        else:
            self.can_status_label.setText(f'CAN 总线停止失败（退出码 {exit_code}）')
            self._append_log(f'[CAN] CAN 总线停止失败（退出码 {exit_code}）')
        self._set_can_buttons_enabled(True)
        self._refresh_can_ui_state()

    def _refresh_can_ui_state(self):
        """Refresh CAN button states based on current status."""
        existing = [iface for iface in ROBOT_CAN_CONFIG if iface_exists(iface)]
        up_ifaces = [iface for iface in existing if iface_up(iface)]

        if not existing:
            self.dot_can.set_state('error')
            self._set_can_buttons_enabled(False, False)
        elif len(up_ifaces) == len(existing):
            self.dot_can.set_state('running')
            self._set_can_buttons_enabled(False, True)
        elif up_ifaces:
            self.dot_can.set_state('error')
            self._set_can_buttons_enabled(True, True)
        else:
            self.dot_can.set_state('idle')
            self._set_can_buttons_enabled(True, False)

    def _set_can_buttons_enabled(self, enable_allowed: bool, disable_allowed: bool):
        """Set CAN button enabled states."""
        self.btn_enable_can.setEnabled(enable_allowed)
        self.btn_disable_can.setEnabled(disable_allowed)

    def _motor_maintenance_active(self) -> bool:
        """Check if motor maintenance mode is active."""
        return self.motor_manager_adapter is not None and self.motor_manager_adapter.has_active_connection()

    def _update_motor_page_lock(self):
        """Update motor page accessibility based on runtime mode."""
        motor_allowed = not is_simulated_mode(self.runtime_mode)
        if hasattr(self, 'nav_motor'):
            self.nav_motor.setEnabled(motor_allowed)

    def _battery_node_is_running(self) -> bool:
        """Check if battery monitor node is running."""
        return process_running(self._proc_battery)

    def _start_battery_monitor(self):
        """Start the battery monitoring node."""
        if self._battery_node_is_running():
            if hasattr(self, 'battery_status_label'):
                self.battery_status_label.setText('电池监控已在运行')
            return

        self._proc_battery = QProcess(self)
        self._proc_battery.readyReadStandardOutput.connect(
            lambda: self._append_log(self._proc_battery.readAllStandardOutput().data().decode())
        )
        self._proc_battery.readyReadStandardError.connect(
            lambda: self._append_log(self._proc_battery.readAllStandardError().data().decode())
        )
        self._proc_battery.finished.connect(self._on_battery_finished)

        if hasattr(self, 'battery_status_label'):
            self.battery_status_label.setText('正在启动电池监控...')
        if hasattr(self, 'btn_start_battery'):
            self.btn_start_battery.setEnabled(False)
        if hasattr(self, 'btn_stop_battery'):
            self.btn_stop_battery.setEnabled(False)
        self._append_log('[Battery] 启动电池监控节点')

        from .constants import BATTERY_SERIAL_HELPER
        self._proc_battery.start('pkexec', [BATTERY_SERIAL_HELPER])

        # 启动成功后更新状态
        QTimer.singleShot(2000, lambda: self._update_battery_ui_state())

    def _stop_battery_monitor(self):
        """Stop the battery monitoring node."""
        if not self._battery_node_is_running():
            if hasattr(self, 'battery_status_label'):
                self.battery_status_label.setText('电池监控未运行')
            return

        self._append_log('[Battery] 停止电池监控节点')
        self._proc_battery.terminate()
        if hasattr(self, 'battery_status_label'):
            self.battery_status_label.setText('正在停止电池监控...')
        if hasattr(self, 'btn_start_battery'):
            self.btn_start_battery.setEnabled(False)
        if hasattr(self, 'btn_stop_battery'):
            self.btn_stop_battery.setEnabled(False)

    def _on_battery_finished(self, exit_code, exit_status):
        """Handle battery monitor process termination."""
        if exit_code == 0 or exit_code in (130, -2):
            if hasattr(self, 'battery_status_label'):
                self.battery_status_label.setText('电池监控已停止')
            self._append_log('[Battery] 电池监控节点已停止')
        else:
            if hasattr(self, 'battery_status_label'):
                self.battery_status_label.setText(f'电池监控异常退出（退出码 {exit_code}）')
            self._append_log(f'[Battery] 电池监控异常退出（退出码 {exit_code}）')

        self._update_battery_ui_state()

    def _update_battery_ui_state(self):
        """Update battery monitor button states."""
        running = self._battery_node_is_running()
        if hasattr(self, 'btn_start_battery'):
            self.btn_start_battery.setEnabled(not running)
        if hasattr(self, 'btn_stop_battery'):
            self.btn_stop_battery.setEnabled(running)

        if running and hasattr(self, 'battery_status_label'):
            self.battery_status_label.setText('电池监控运行中')
