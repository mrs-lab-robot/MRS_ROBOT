"""
仿真传感页 Arena 接入的固定契约测试

验证以下用户可见行为：
1. 仿真模式下，运行时活跃时相机状态正确（已启动 + 显示可用）
2. 运行时失活时状态正确（未启动 + 显示禁用）
3. 真机模式不受影响
4. 未启用的相机显示正确状态

NOTE(2026-10 收尾): 契约断言通过 patch `ArenaRuntimeProbe.is_active` 固定运行时
结果，不依赖真实 24105 / 用户正在运行的 Arena kit，也不受探测缓存影响；
urlopen→24105 的探测链路本身由 test_main_window_ui.py 的
test_arena_simulation_runtime_is_detected_from_local_status_api 覆盖。
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from pathlib import Path
import json
import time
import yaml

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest

# 复用既有测试的 Fake 基础设施
import openflex_gui.main_window as main_window_module
from openflex_gui.main_window import MainWindow, SIM_MODE
import openflex_gui.simulation_sensor_runtime as sensor_runtime
from openflex_gui.simulation_sensor_runtime import ArenaCameraStreamReceiver

# 导入既有测试的 Fake 类
from test_main_window_ui import (
    FakeMotorManagerAdapter,
    FakeDeploymentRunner,
    FakeTrainingProcess,
    FakeIsaacSimRunner,
    FakeSimulationTaskRunner,
)

_PROBE_PATCH_TARGET = "openflex_gui.simulation_sensor_runtime.ArenaRuntimeProbe.is_active"


class _FakeCameraDatagramSocket:
    def __init__(self):
        self.sent = []
        self.bound = None

    def setblocking(self, _enabled):
        pass

    def settimeout(self, _timeout):
        pass

    def bind(self, address):
        self.bound = address

    def getsockname(self):
        # 真实 socket 绑完会回报实际端口（receiver.start() 用它记录真实端口）
        return self.bound or ("127.0.0.1", 0)

    def sendto(self, packet, address):
        self.sent.append((packet, address, time.monotonic()))
        return len(packet)

    def recvfrom(self, _size):
        raise BlockingIOError

    def close(self):
        pass


class ArenaCameraStreamReceiverRegistrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_receiver_sends_registration_burst_heartbeat_and_stops(self):
        fake_socket = _FakeCameraDatagramSocket()
        target = ("simulator.example", 24106)
        receiver = ArenaCameraStreamReceiver(
            lambda *_args: None,
            lambda _message: None,
            port=0,
            register_target=target,
        )
        try:
            # 全量套件里 Qt 定时器会被前面的用例拖慢（实测突发间隔能被拖到 ~1.9s），
            # 按真实 200ms/1000ms 比间隔不可靠。这里把两个间隔压小，测的仍是
            # 「3 连突发 → 一次明显更慢的心跳 → stop 后静默」这条逻辑链。
            with patch(
                "openflex_gui.simulation_sensor_runtime.socket.socket", return_value=fake_socket
            ), patch.object(
                sensor_runtime, "_CAMERA_REGISTER_BURST_INTERVAL_MS", 30
            ), patch.object(
                sensor_runtime, "_CAMERA_REGISTER_HEARTBEAT_INTERVAL_MS", 400
            ):
                self.assertTrue(receiver.start())
                deadline = time.monotonic() + 15.0
                while len(fake_socket.sent) < 4 and time.monotonic() < deadline:
                    QTest.qWait(10)
                self.assertEqual(
                    len(fake_socket.sent),
                    4,
                    f"注册包数量不对（stamps={[round(t - fake_socket.sent[0][2], 3) for *_x, t in fake_socket.sent]}）",
                )
                self.assertEqual(
                    [(packet, address) for packet, address, _stamp in fake_socket.sent],
                    [(b"MRSR1", target)] * 4,
                )
                # 时序不用墙上时间断言：全量套件下主线程会被前面的 Qt 用例卡住
                # （实测两跳之间能卡 1s+），间隔断言必然抖。改为断言「节拍状态」：
                # 突发已发完（计数器归零），定时器已切到心跳周期。
                self.assertEqual(receiver._register_burst_remaining, 0)
                self.assertEqual(
                    receiver._register_timer.interval(),
                    sensor_runtime._CAMERA_REGISTER_HEARTBEAT_INTERVAL_MS,
                )
                self.assertTrue(receiver._register_timer.isActive())

                receiver.stop()
                stopped_count = len(fake_socket.sent)
                QTest.qWait(600)
                self.assertEqual(len(fake_socket.sent), stopped_count)
        finally:
            receiver.stop()

    def test_receiver_without_registration_target_sends_nothing(self):
        fake_socket = _FakeCameraDatagramSocket()
        receiver = ArenaCameraStreamReceiver(
            lambda *_args: None,
            lambda _message: None,
            port=0,
            register_target=None,
        )
        try:
            with patch("openflex_gui.simulation_sensor_runtime.socket.socket", return_value=fake_socket):
                self.assertTrue(receiver.start())
                QTest.qWait(350)
                self.assertEqual(fake_socket.sent, [])
        finally:
            receiver.stop()


class SimulationSensorArenaRuntimeTest(unittest.TestCase):
    """仿真传感页 Arena 运行时固定契约测试"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        """每个测试前创建独立的 MainWindow 实例"""
        self.settings_dir = tempfile.TemporaryDirectory()
        self.settings = QSettings(
            os.path.join(self.settings_dir.name, "test-arena-runtime.ini"),
            QSettings.Format.IniFormat,
        )
        self.profile_dir = Path(self.settings_dir.name) / "simulation_machines"
        profile_store = main_window_module.SimulationMachineProfileStore(self.profile_dir)
        for profile in (
            {
                "id": "local",
                "name": "Local test machine",
                "local": True,
                "arena_client_address": "127.0.0.1",
            },
            {
                "id": "workstation-6000ada",
                "name": "Remote test workstation",
                "local": False,
                "host": "192.0.2.30",
                "user": "testuser",
                "arena_client_address": "192.0.2.81",
            },
        ):
            profile_store.save(profile)

        self.motor_adapter = None
        self.deployment_runner = None
        self.isaacsim_runner = None
        self.simulation_task_runners = []
        self.arena_task_runners = []

        def create_motor_adapter(manager_dir):
            self.motor_adapter = FakeMotorManagerAdapter(manager_dir)
            return self.motor_adapter

        def create_deployment_runner(builder):
            self.deployment_runner = FakeDeploymentRunner(builder)
            return self.deployment_runner

        def create_isaacsim_runner():
            self.isaacsim_runner = FakeIsaacSimRunner()
            return self.isaacsim_runner

        def create_simulation_task_runner():
            runner = FakeSimulationTaskRunner()
            self.simulation_task_runners.append(runner)
            return runner

        def create_arena_task_runner():
            runner = FakeSimulationTaskRunner()
            self.arena_task_runners.append(runner)
            return runner

        with patch.object(MainWindow, "_refresh_can_ui_state", lambda self: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=create_motor_adapter,
                deployment_runner_factory=create_deployment_runner,
                training_process_factory=FakeTrainingProcess,
                isaacsim_runner_factory=create_isaacsim_runner,
                simulation_task_runner_factory=create_simulation_task_runner,
                arena_task_runner_factory=create_arena_task_runner,
                simulation_profile_directory=self.profile_dir,
            )

    def tearDown(self):
        self.window.close()
        self.settings_dir.cleanup()

    # ─── 契约 1：固定接口名 ─────────────────────────────────────────
    def test_fixed_interface_simulation_runtime_active_exists(self):
        """契约：MainWindow._simulation_runtime_active() 必须存在"""
        self.assertTrue(hasattr(self.window, '_simulation_runtime_active'))
        self.assertTrue(callable(getattr(self.window, '_simulation_runtime_active')))

    def test_real_mode_simulation_runtime_always_false(self):
        """契约：真机模式下 _simulation_runtime_active() 必须返回 False"""
        self.window.btn_runtime_mode_real.click()
        self.assertEqual(self.window.runtime_mode, 'real')

        # 即使外部启动了 Arena，真机模式也必须返回 False
        with patch(_PROBE_PATCH_TARGET, return_value=True):
            result = self.window._simulation_runtime_active()

        self.assertFalse(result)

    # ─── 契约 2：运行时活跃状态（仿真 + Arena + 运行时可用）─────────
    def test_arena_runtime_active_camera_status_started(self):
        """契约：运行时活跃时，相机行状态 = '● 已启动'"""
        self.window.btn_runtime_mode_sim.click()
        self.assertEqual(self.window.simulation_target_combo.currentData(), 'local')

        with patch(_PROBE_PATCH_TARGET, return_value=True):
            # 刷新相机控件状态
            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：相机行状态 = '● 已启动'
            for key in ('head', 'left', 'right', 'base'):
                status_text = self.window.camera_controls[key]['status'].text()
                self.assertIn('已启动', status_text, f'相机 {key} 状态错误')
                self.assertIn('●', status_text, f'相机 {key} 缺少状态指示器')

    def test_arena_runtime_active_camera_preview_enabled(self):
        """契约：运行时活跃时，「显示」复选框 enabled=True（本机 target）"""
        self.window.btn_runtime_mode_sim.click()
        self.assertEqual(self.window.simulation_target_combo.currentData(), 'local')

        with patch(_PROBE_PATCH_TARGET, return_value=True):
            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：「显示」复选框 enabled=True
            for key in ('head', 'left', 'right', 'base'):
                preview_check = self.window.camera_controls[key]['preview']
                self.assertTrue(
                    preview_check.isEnabled(),
                    f'相机 {key} 的「显示」复选框应当启用'
                )

    def test_arena_runtime_active_top_status_shows_started(self):
        """契约：运行时活跃时，顶部状态条：相机 = '● 4/4 已启动'"""
        self.window.btn_runtime_mode_sim.click()

        with patch(_PROBE_PATCH_TARGET, return_value=True):
            # 启用全部 4 路相机
            for key in ('head', 'left', 'right', 'base'):
                self.window.camera_controls[key]['enabled'].setChecked(True)

            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：顶部相机运行时标签显示 '● 4/4 已启动'
            camera_status_text = self.window.sensor_runtime_labels['camera'].text()
            self.assertIn('4/4', camera_status_text, '顶部状态条未显示 4/4')
            self.assertIn('已启动', camera_status_text, '顶部状态条未显示已启动')
            self.assertIn('●', camera_status_text, '顶部状态条缺少状态指示器')

    # ─── 契约 3：运行时失活状态 ─────────────────────────────────────
    def test_arena_runtime_inactive_camera_status_not_started(self):
        """契约：运行时失活时，相机行状态 = '● 未启动'"""
        self.window.btn_runtime_mode_sim.click()

        with patch(_PROBE_PATCH_TARGET, return_value=False):
            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：相机行状态 = '● 未启动'
            for key in ('head', 'left', 'right', 'base'):
                status_text = self.window.camera_controls[key]['status'].text()
                self.assertIn('未启动', status_text, f'相机 {key} 状态错误')
                self.assertNotIn('已启动', status_text, f'相机 {key} 不应显示已启动')

    def test_arena_runtime_inactive_camera_preview_disabled(self):
        """契约：运行时失活时，「显示」enabled=False"""
        self.window.btn_runtime_mode_sim.click()

        with patch(_PROBE_PATCH_TARGET, return_value=False):
            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：「显示」复选框 enabled=False
            for key in ('head', 'left', 'right', 'base'):
                preview_check = self.window.camera_controls[key]['preview']
                self.assertFalse(
                    preview_check.isEnabled(),
                    f'相机 {key} 的「显示」复选框应当禁用'
                )

    def test_arena_runtime_inactive_top_status_not_started(self):
        """契约：运行时失活时，顶部相机 = '● 环境未启动'"""
        self.window.btn_runtime_mode_sim.click()

        with patch(_PROBE_PATCH_TARGET, return_value=False):
            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：顶部状态条不再显示 '等待仿真接口'，改为 '环境未启动'
            camera_status_text = self.window.sensor_runtime_labels['camera'].text()
            self.assertNotIn('等待仿真接口', camera_status_text, '不应再显示旧提示')
            self.assertIn('环境未启动', camera_status_text, '应显示环境未启动')

    # ─── 契约 4：未启用的相机 ───────────────────────────────────────
    def test_disabled_camera_shows_not_enabled(self):
        """契约：未启用的相机，状态 = '● 未启用'"""
        self.window.btn_runtime_mode_sim.click()

        with patch(_PROBE_PATCH_TARGET, return_value=True):
            # 取消勾选 base 相机的「启用」
            self.window.camera_controls['base']['enabled'].setChecked(False)

            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：base 相机状态 = '● 未启用'
            base_status = self.window.camera_controls['base']['status'].text()
            self.assertIn('未启用', base_status, 'base 相机应显示未启用')
            self.assertNotIn('已启动', base_status, 'base 相机不应显示已启动')

            # 其他已启用的相机仍然显示 '已启动'
            for key in ('head', 'left', 'right'):
                status_text = self.window.camera_controls[key]['status'].text()
                self.assertIn('已启动', status_text, f'相机 {key} 应显示已启动')

    # ─── 契约 5：远程 target（2026-10：GUI 启动仿真后即可预览）───────
    def test_remote_target_preview_disabled_before_simulation_runs(self):
        """契约：远程 target 且仿真未运行时，「显示」禁用并给出说明提示"""
        self.window.btn_runtime_mode_sim.click()

        # 切换到远程 target
        remote_index = self.window.simulation_target_combo.findData('workstation-6000ada')
        self.assertGreaterEqual(remote_index, 0, '需要远程 target 配置')
        self.window.simulation_target_combo.setCurrentIndex(remote_index)
        self.assertNotEqual(self.window.simulation_target_combo.currentData(), 'local')

        # 即使运行时探测为活跃（本机探针），远程 target 在仿真未启动时也必须禁用预览
        with patch(_PROBE_PATCH_TARGET, return_value=True):
            self.assertFalse(self.window._simulation_runtime_active())

            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()

            # 断言：「显示」复选框禁用 + 提示需先启动仿真
            for key in ('head', 'left', 'right', 'base'):
                preview_check = self.window.camera_controls[key]['preview']
                self.assertFalse(
                    preview_check.isEnabled(),
                    f'远程 target 未运行仿真时，相机 {key} 的「显示」应禁用'
                )
                self.assertIn('启动仿真', preview_check.toolTip())

    def test_remote_target_preview_enabled_while_gui_simulation_running(self):
        """契约：远程 target 且 GUI 已启动仿真（runner 运行中）时，「显示」可用、状态为已启动"""
        self.window.btn_runtime_mode_sim.click()

        remote_index = self.window.simulation_target_combo.findData('workstation-6000ada')
        self.assertGreaterEqual(remote_index, 0, '需要远程 target 配置')
        self.window.simulation_target_combo.setCurrentIndex(remote_index)

        runner = self.window.arena_kit_runner
        runner.is_running = True
        try:
            self.assertTrue(self.window._arena_runtime_visible())

            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window._refresh_simulation_sensor_controls()
            self.window._refresh_sensor_runtime_statuses(write_log=False)

            for key in ('head', 'left', 'right', 'base'):
                preview_check = self.window.camera_controls[key]['preview']
                self.assertTrue(
                    preview_check.isEnabled(),
                    f'远程仿真运行中，相机 {key} 的「显示」应可用'
                )
                self.assertEqual(preview_check.toolTip(), '')
                status_text = self.window.camera_controls[key]['status'].text()
                self.assertIn('已启动', status_text, f'相机 {key} 状态应为已启动')
        finally:
            runner.is_running = False

    # ─── 契约 6：真机模式不受影响 ────────────────────────────────────
    def test_preview_receiver_registration_target_tracks_selected_machine(self):
        class FakeReceiver:
            def __init__(self, *args, register_target=None, **kwargs):
                self.register_target = register_target
                self.port = 24104
                self.is_running = False

            def start(self):
                self.is_running = True
                return True

            def stop(self):
                self.is_running = False

        fake_receiver = FakeReceiver()
        with patch(_PROBE_PATCH_TARGET, return_value=True), \
                patch.object(self.window, '_arena_runtime_visible', return_value=True), \
                patch(
                    'openflex_gui.simulation_mixin.ArenaCameraStreamReceiver',
                    return_value=fake_receiver,
                ) as receiver_factory:
            self.window.btn_runtime_mode_sim.click()
            self.window._set_page(main_window_module.PAGE_SENSORS)
            self.window.sim_camera_controls['head']['enabled'].setChecked(True)
            self.window.sim_camera_controls['head']['preview'].setChecked(True)
            self.window._sync_arena_camera_preview()

            self.assertEqual(
                receiver_factory.call_args.kwargs['register_target'],
                ('127.0.0.1', 24106),
            )

            remote_id = 'workstation-6000ada'
            remote_index = self.window.simulation_target_combo.findData(remote_id)
            self.assertGreaterEqual(remote_index, 0)
            self.window.simulation_target_combo.setCurrentIndex(remote_index)
            self.window._sync_arena_camera_preview()
            self.assertEqual(
                fake_receiver.register_target,
                (self.window.simulation_targets[remote_id]['host'], 24106),
            )

    def test_real_mode_sensor_page_unchanged(self):
        """契约：真机模式不受仿真逻辑弄脏"""
        self.window.btn_runtime_mode_real.click()
        self.assertEqual(self.window.runtime_mode, 'real')

        # 模拟外部 Arena 可达（不应影响真机页面）
        with patch(_PROBE_PATCH_TARGET, return_value=True):
            self.assertFalse(self.window._simulation_runtime_active())

        self.window._set_page(main_window_module.PAGE_SENSORS)

        # 断言：真机页面为当前页
        self.assertIs(
            self.window.sensor_runtime_pages.currentWidget(),
            self.window.real_sensor_page
        )

        # 轻量断言：真机相机控件不受仿真逻辑影响
        # （真机相机控件存在且可操作）
        for key in ('head', 'left', 'right', 'base'):
            real_controls = self.window.real_camera_controls[key]
            self.assertIsNotNone(real_controls['enabled'])
            self.assertTrue(real_controls['enabled'].isEnabled())


if __name__ == '__main__':
    unittest.main()
