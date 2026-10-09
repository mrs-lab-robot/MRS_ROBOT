from pathlib import Path
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import json
import yaml
import importlib
from types import SimpleNamespace
from unittest.mock import Mock, patch
import openflex_gui.main_window as main_window_module

from PySide6.QtCore import QByteArray, QMetaMethod, QProcess, QSettings, Qt
from PySide6.QtGui import QImage, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QTextEdit,
    QPushButton,
    QSpinBox,
    QScrollArea,
    QSplitter,
    QSizePolicy,
    QToolButton,
    QDialog,
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QMessageBox,
)

from openflex_gui.main_window import (
    COMBINED_VR_START_DELAY_MS,
    DEACTIVATE_TIMEOUT_SECONDS,
    FORCE_STOP_TIMEOUT_MS,
    MainWindow,
    TrainingServerDialog,
    DATA_COLLECTION_PROFILES,
    PAGE_CONTROL,
    PAGE_DATA_COLLECTION,
    PAGE_DATA_MANAGEMENT,
    PAGE_DEPLOYMENT,
    PAGE_INFERENCE,
    PAGE_TRAINING,
    PAGE_MOTOR,
    PAGE_SENSORS,
    PAGE_SIMULATION_CONFIG,
    PAGE_SCENE_TASK,
    PAGE_TASK_CENTER,
    SIM_MODE,
    _ICON_FILE,
    CameraPreviewBridge,
)


class FakeMotorManagerAdapter:
    def __init__(self, manager_dir):
        self.manager_dir = manager_dir
        self.page = QFrame()
        self.page.setObjectName("motorManagementPage")
        self.themes = []
        self.is_shutdown = False
        self.shutdown_calls = 0
        self.initialize_calls = 0
        self.active = False

    def create_page(self):
        return self.page

    def set_theme(self, theme):
        self.themes.append(theme)

    def initialize_controller(self):
        self.initialize_calls += 1
        self.active = True

    def has_active_connection(self):
        return self.active

    def activate(self):
        self.active = True
        self.initialize_controller()

    def release(self):
        self.active = False
        self.shutdown_calls += 1

    def shutdown(self):
        self.shutdown_calls += 1
        self.is_shutdown = True


class FakeDeploymentRunner:
    def __init__(self, *args, **kwargs):
        self.output = type("Signal", (), {"connect": lambda self, callback: None})()
        self.state_changed = type("Signal", (), {"connect": lambda self, callback: None})()
        self.finished = type("Signal", (), {"connect": lambda self, callback: None})()
        self.is_running = False
        self.active_task = None
        self.starts = []
        self.cancel_calls = 0
        self.inputs = []

    def start(self, task_id, *, dry_run=False, jobs=1, input_lines=None):
        self.starts.append((task_id, dry_run, list(input_lines or [])))
        self.is_running = True
        self.active_task = task_id

    def cancel(self):
        self.cancel_calls += 1

    def send_input(self, text):
        self.inputs.append(text)


class FakeSignal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        for callback in tuple(self.callbacks):
            callback(*args)


class FakeHttpResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self._payload


class FakeTrainingProcess:
    def __init__(self):
        self.readyReadStandardOutput = FakeSignal()
        self.finished = FakeSignal()
        self.errorOccurred = FakeSignal()
        self.program = None
        self.arguments = None
        self.started = False
        self.terminated = False
        self.killed = False
        self.writes = []

    def setProcessChannelMode(self, _mode):
        pass

    def setProcessEnvironment(self, _environment):
        pass

    def setWorkingDirectory(self, _path):
        pass

    def start(self, program, arguments):
        self.program = program
        self.arguments = list(arguments)
        self.started = True

    def state(self):
        return QProcess.Running if self.started and not self.killed else QProcess.NotRunning

    def processId(self):
        return 0

    def readAllStandardOutput(self):
        return QByteArray()

    def errorString(self):
        return "simulated process start failure"

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def write(self, data):
        self.writes.append(bytes(data))
        return len(data)

    def waitForFinished(self, _timeout_ms):
        self.killed = True
        return True


class FakeIsaacSimRunner:
    def __init__(self):
        self.output = FakeSignal()
        self.state_changed = FakeSignal()
        self.preflight_finished = FakeSignal()
        self.launch_finished = FakeSignal()
        self.is_running = False
        self.checks = []
        self.starts = []
        self.stop_calls = 0
        self.cancel_calls = 0

    def check(self, config):
        self.checks.append(config)
        self.state_changed.emit("checking")

    def start(self, config):
        self.starts.append(config)
        self.is_running = True
        self.state_changed.emit("running")

    def stop(self):
        self.stop_calls += 1
        self.is_running = False
        self.state_changed.emit("stopping")

    def cancel(self):
        self.cancel_calls += 1
        self.stop()

    def wait_for_finished(self, _timeout_ms=8000):
        self.is_running = False
        return True


class FakeSimulationTaskRunner:
    def __init__(self):
        self.output = FakeSignal()
        self.state_changed = FakeSignal()
        self.finished = FakeSignal()
        self.is_running = False
        self.process = None
        self.starts = []
        self.stop_calls = 0

    def start(self, config, command):
        self.starts.append((config, command))
        self.process = object()
        self.is_running = True

    def start_local(self, command, working_directory):
        self.starts.append((working_directory, command))
        self.process = object()
        self.is_running = True

    def start_remote(self, command):
        self.starts.append(("remote", command))
        self.process = object()
        self.is_running = True

    def stop(self):
        self.stop_calls += 1
        self.is_running = False

    def force_stop(self):
        self.is_running = False

    def finish(self, code):
        self.is_running = False
        self.process = None
        self.finished.emit(code)


class RecordingCameraPreviewBridge:
    def __init__(self):
        self.domain_id = 0
        self.localhost_only = None
        self.starts = []
        self.stop_calls = 0

    def set_domain_id(self, domain_id):
        self.domain_id = domain_id

    def set_localhost_only(self, value):
        self.localhost_only = value

    def start(self, topics, tactile_topics=None):
        self.starts.append((dict(topics), dict(tactile_topics or {})))

    def stop(self):
        self.stop_calls += 1


class MainWindowUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings_dir = tempfile.TemporaryDirectory()
        self.settings = QSettings(
            os.path.join(self.settings_dir.name, "openflex-test.ini"),
            QSettings.Format.IniFormat,
        )
        self.profile_dir = Path(self.settings_dir.name) / "simulation_machines"
        profile_store = main_window_module.SimulationMachineProfileStore(self.profile_dir)
        for profile in main_window_module.SIMULATION_TARGETS.values():
            profile_store.save(profile)
        self.motor_adapter = None
        self.motor_adapters = []
        self.deployment_runner = None
        self.isaacsim_runner = None
        self.training_processes = []
        self.simulation_task_runners = []
        self.arena_task_runners = []
        self.isaaclab_runners = []

        def create_motor_adapter(manager_dir):
            self.motor_adapter = FakeMotorManagerAdapter(manager_dir)
            self.motor_adapters.append(self.motor_adapter)
            return self.motor_adapter

        def create_deployment_runner(builder):
            self.deployment_runner = FakeDeploymentRunner(builder)
            return self.deployment_runner

        def create_training_process():
            process = FakeTrainingProcess()
            self.training_processes.append(process)
            return process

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

        def create_isaaclab_worker_runner():
            runner = FakeSimulationTaskRunner()
            self.isaaclab_runners.append(runner)
            return runner

        with patch.object(MainWindow, "_refresh_can_ui_state", lambda self: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=create_motor_adapter,
                deployment_runner_factory=create_deployment_runner,
                training_process_factory=create_training_process,
                isaacsim_runner_factory=create_isaacsim_runner,
                simulation_task_runner_factory=create_simulation_task_runner,
                arena_task_runner_factory=create_arena_task_runner,
                simulation_profile_directory=self.profile_dir,
                isaaclab_worker_runner_factory=create_isaaclab_worker_runner,
            )

    def tearDown(self):
        self.window.close()
        self.settings_dir.cleanup()

    def test_window_uses_vla_workflow_page_navigation(self):
        self.assertEqual(self.window.page_stack.count(), 11)
        self.assertEqual(self.window.page_stack.currentIndex(), PAGE_CONTROL)
        self.assertEqual(
            [button.text() for button in self.window.nav_buttons],
            ["整机控制", "传感启动", "数据采集", "数据管理", "模型训练", "模型推理", "电机调试", "部署中心"],
        )
        self.assertEqual(
            [PAGE_CONTROL, PAGE_SENSORS, PAGE_DATA_COLLECTION, PAGE_DATA_MANAGEMENT, PAGE_TRAINING, PAGE_INFERENCE, PAGE_MOTOR, PAGE_DEPLOYMENT],
            list(range(8)),
        )
        self.assertTrue(any("模型训练" in label.text() for label in self.window.findChildren(QLabel)))
        self.assertTrue(any("数据采集" in label.text() for label in self.window.findChildren(QLabel)))

    def test_page_builders_delegate_to_feature_modules(self):
        page_builders = (
            ("control_page", "_build_control_page"),
            ("sensors_page", "_build_sensors_page"),
            ("datasets_page", "_build_data_management_page"),
            ("training_page", "_build_training_page"),
            ("inference_page", "_build_inference_page"),
            ("motors_page", "_build_motor_management_page"),
            ("deployment_page", "_build_deploy_page"),
        )
        for module_name, builder_name in page_builders:
            with self.subTest(page=module_name):
                module = importlib.import_module(f"openflex_gui.pages.{module_name}")
                with patch.object(module, "build", return_value=QWidget()) as build:
                    page = getattr(self.window, builder_name)()
                self.assertIsInstance(page, QWidget)
                build.assert_called_once_with(self.window)

    def test_data_collection_page_composes_real_and_simulation_segments(self):
        real_module = importlib.import_module("openflex_gui.pages.real_collection_page")
        sim_module = importlib.import_module("openflex_gui.pages.simulation_collection_page")
        real_segment = QWidget()
        sim_segment = QWidget()
        with patch.object(real_module, "build_real", return_value=real_segment) as build_real, \
                patch.object(sim_module, "build_simulation", return_value=sim_segment) as build_simulation:
            page = self.window._build_data_collection_page()
        self.assertIsInstance(page, QWidget)
        build_real.assert_called_once_with(self.window)
        build_simulation.assert_called_once_with(self.window)
        self.assertEqual(page.objectName(), "dataCollectionPage")
        self.assertIs(self.window.real_collection_segment, real_segment)
        self.assertIs(self.window.sim_collection_segment, sim_segment)

    def test_collection_segments_show_only_the_active_mode(self):
        page = self.window.page_stack.widget(PAGE_DATA_COLLECTION).widget()
        self.assertTrue(page.isAncestorOf(self.window.real_collection_segment))
        self.assertTrue(page.isAncestorOf(self.window.sim_collection_segment))

        self.window.btn_runtime_mode_sim.click()
        self.assertTrue(self.window.real_collection_segment.isHidden())
        self.assertFalse(self.window.sim_collection_segment.isHidden())

        self.window.btn_runtime_mode_real.click()
        self.assertFalse(self.window.real_collection_segment.isHidden())
        self.assertTrue(self.window.sim_collection_segment.isHidden())

    def test_runtime_mode_switch_persists_and_locks_real_robot_pages_in_simulation(self):
        self.assertEqual(self.window.runtime_mode, "real")
        self.assertTrue(self.window.btn_runtime_mode_real.isChecked())
        self.assertFalse(self.window.btn_runtime_mode_simulation.isChecked())

        self.window.btn_runtime_mode_simulation.click()

        self.assertEqual(self.window.runtime_mode, "sim")
        self.assertEqual(self.settings.value("runtime/mode"), "sim")
        self.assertTrue(self.window.btn_runtime_mode_simulation.isChecked())
        self.assertTrue(self.window.page_stack.widget(PAGE_CONTROL).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_SENSORS).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_DATA_COLLECTION).isEnabled())
        self.assertFalse(self.window.page_stack.widget(PAGE_MOTOR).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_DEPLOYMENT).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_TRAINING).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_DATA_MANAGEMENT).isEnabled())
        self.assertIn("Isaac Sim", self.window.runtime_mode_status.toolTip())
        self.window.btn_bringup_start.click()
        self.assertIsNone(self.window._proc_bringup)
        self.assertTrue(self.window.simulation_control_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.configuration_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.runtime_panel.isHidden())
        self.assertTrue(self.window.control_splitter.isHidden())

        self.window.btn_runtime_mode_real.click()

        self.assertEqual(self.window.runtime_mode, "real")
        self.assertEqual(self.settings.value("runtime/mode"), "real")
        self.assertTrue(self.window.page_stack.widget(PAGE_CONTROL).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_SENSORS).isEnabled())

    def test_runtime_mode_selector_exposes_only_real_and_simulation(self):
        self.assertEqual(
            [button.text() for button in self.window.runtime_mode_button_group.buttons()],
            ["真机", "仿真"],
        )
        self.assertEqual(len(self.window.runtime_mode_button_group.buttons()), 2)
        self.assertTrue(self.window.btn_runtime_mode_sim.isCheckable())
        self.assertFalse(hasattr(self.window, "btn_runtime_mode_arena"))

    def test_simulation_workflow_starts_with_four_pages_and_has_no_assets_page(self):
        self.window.btn_runtime_mode_sim.click()

        visible_labels = [
            button.text()
            for button in self.window.simulation_nav_buttons
            if not button.isHidden()
        ]
        self.assertEqual(
            visible_labels[:4],
            ["仿真配置", "任务配置", "传感配置", "数据采集"],
        )
        self.assertNotIn("资产管理", visible_labels)
        self.assertEqual(self.window.page_stack.count(), 11)

    def test_backend_selector_reveals_arena_capture_and_launch_panels(self):
        self.window.btn_runtime_mode_sim.click()
        isaacsim_backend = self.window.findChild(
            QPushButton, "simulationBackendIsaacSim"
        )
        arena_backend = self.window.findChild(
            QPushButton, "simulationBackendArena"
        )

        self.assertIsNotNone(isaacsim_backend)
        self.assertIsNotNone(arena_backend)
        self.assertTrue(isaacsim_backend.isChecked())
        self.assertTrue(self.window.findChild(QGroupBox, "arenaCaptureCard").isHidden())

        arena_backend.click()

        self.assertTrue(arena_backend.isChecked())
        self.assertFalse(isaacsim_backend.isChecked())
        self.assertFalse(self.window.findChild(QGroupBox, "simulationBackendSelector").isHidden())
        self.window._set_page(PAGE_DATA_COLLECTION)
        self.assertFalse(self.window.findChild(QGroupBox, "arenaCaptureCard").isHidden())
        debug_toggle = self.window.findChild(QToolButton, "arenaDebugToolsToggle")
        self.assertIsNotNone(debug_toggle)
        self.assertTrue(debug_toggle.isHidden())
        self.assertFalse(debug_toggle.isChecked())
        debug_toggle.click()
        self.assertFalse(self.window.findChild(QGroupBox, "arenaCaptureCard").isHidden())
        self.assertTrue(self.window.findChild(QFrame, "dataCollectionConfig").isHidden())
        self.window._set_page(PAGE_SCENE_TASK)
        self.assertFalse(self.window.arena_control_panel.selection_panel.isHidden())
        self.assertTrue(self.window.scene_task_classic_card.isHidden())

    def test_arena_episode_capture_controls_are_part_of_the_formal_workflow(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window._set_page(PAGE_DATA_COLLECTION)

        debug_toggle = self.window.findChild(QToolButton, "arenaDebugToolsToggle")
        capture_card = self.window.findChild(QGroupBox, "arenaCaptureCard")
        self.assertIsNotNone(debug_toggle)
        self.assertIsNotNone(capture_card)
        self.assertTrue(debug_toggle.isHidden())
        self.assertFalse(debug_toggle.isChecked())
        self.assertFalse(capture_card.isHidden())
        self.assertTrue(self.window.arena_debug_tools_warning.isHidden())

        debug_toggle.click()
        self.assertFalse(capture_card.isHidden())

        self.window.simulation_backend_buttons[main_window_module.ISAACSIM_BACKEND].click()
        self.assertTrue(debug_toggle.isHidden())
        self.assertTrue(capture_card.isHidden())

    def test_arena_backend_setting_exposes_one_capture_flow(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()

        self.assertEqual(self.window.runtime_mode, "sim")
        self.assertEqual(self.settings.value("runtime/mode"), "sim")
        self.assertFalse(self.window.arena_control_panel.configuration_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.runtime_panel.isHidden())
        self.assertTrue(self.window.simulation_control_panel.isHidden())
        self.assertIn("Arena 采集", self.window.data_collection_subtitle.text())
        self.assertFalse(self.window.arena_control_panel.launch_panel.isHidden())
        self.assertFalse(self.window.arena_control_panel.sensor_panel.isHidden())
        self.assertFalse(self.window.findChild(QGroupBox, "arenaCaptureCard").isHidden())
        self.assertIsNone(
            self.window.page_stack.widget(PAGE_DATA_COLLECTION).findChild(
                QComboBox, "simulationDataBackend"
            )
        )
        self.assertTrue(self.window.control_splitter.isHidden())
        self.assertEqual(
            [button.text() for button in self.window.simulation_nav_buttons if not button.isHidden()],
            [
                "仿真配置", "任务配置", "传感配置", "数据采集",
                "数据管理", "模型训练", "模型评测", "任务中心",
            ],
        )
        self.assertIn("真机已锁定", self.window.runtime_mode_status.text())

    def test_simulation_capture_has_one_formal_launch_entry(self):
        self.window.btn_runtime_mode_sim.click()

        backend_selector = self.window.findChild(QGroupBox, "simulationBackendSelector")
        launch_card = self.window.findChild(QGroupBox, "simulationLaunchCard")
        rviz_card = self.window.findChild(QGroupBox, "simulationRvizLaunchCard")
        collection_button = self.window.findChild(
            QPushButton, "singleEntrySessionStartButton"
        )

        self.assertIsNotNone(backend_selector)
        self.assertIsNotNone(launch_card)
        self.assertIsNotNone(rviz_card)
        self.assertIsNotNone(collection_button)
        self.assertFalse(backend_selector.isHidden())
        self.assertTrue(launch_card.isHidden())
        self.assertTrue(rviz_card.isHidden())
        self.assertEqual(collection_button.text(), "启动采集环境")

    def test_formal_capture_entry_runs_worker_preflight_not_legacy_isaacsim(self):
        self.window.btn_runtime_mode_sim.click()
        profile = dict(self.window.simulation_targets["local"])
        profile["episode_root"] = self.settings_dir.name
        profile["isaac_lab_python"] = str(
            profile.get("isaac_lab_python") or profile.get("arena_python_path")
        )
        self.window.simulation_targets["local"] = profile
        self.window.simulation_machine_config_dialog.set_profile(profile)

        self.window.btn_single_entry_session_start.click()

        preflight_runner = self.isaaclab_runners[0]
        self.assertEqual(len(preflight_runner.starts), 1)
        self.assertEqual(preflight_runner.starts[0][1].arguments[-1], "--preflight-only")
        self.assertEqual(self.isaacsim_runner.checks, [])
        self.assertEqual(self.isaacsim_runner.starts, [])
        self.assertTrue(self.window._single_entry_launch_pending)
        self.assertFalse(self.window.scene_task_combo.isEnabled())
        self.assertFalse(self.window.sim_camera_profile.isEnabled())

    def test_worker_preflight_failure_keeps_kit_unstarted_and_displays_reason(self):
        self.window.btn_runtime_mode_sim.click()
        profile = dict(self.window.simulation_targets["local"])
        profile["episode_root"] = self.settings_dir.name
        profile["isaac_lab_python"] = str(
            profile.get("isaac_lab_python") or profile.get("arena_python_path")
        )
        self.window.simulation_targets["local"] = profile
        self.window.simulation_machine_config_dialog.set_profile(profile)
        self.window.btn_single_entry_session_start.click()

        preflight_runner = self.isaaclab_runners[0]
        preflight_runner.output.emit(
            'ISAACLAB_PREFLIGHT_RESULT {"passed":false,"message":"相机适配器未实现"}\n'
        )
        preflight_runner.finish(2)

        self.assertFalse(self.window._single_entry_launch_pending)
        self.assertIn("相机适配器未实现", self.window.single_entry_session_status.text())
        self.assertEqual(self.isaaclab_runners[1].starts, [])
        self.assertEqual(self.isaacsim_runner.starts, [])
        self.assertTrue(self.window.scene_task_combo.isEnabled())

    def test_single_entry_worker_status_explains_quarantined_episode(self):
        self.window.isaaclab_worker_runner.is_running = True
        payload = {
            "state": "env_ready",
            "ready": True,
            "recording": False,
            "steps": 4,
            "config_hash": "abc123",
            "last_quarantined_path": "/data/episodes/quarantine/ep-1.hdf5",
            "last_qc_failure_reasons": ["相机帧缺失", "时间戳无效"],
        }
        with patch(
            "openflex_gui.main_window.urllib.request.urlopen",
            return_value=FakeHttpResponse(200, json.dumps(payload).encode("utf-8")),
        ):
            self.window._poll_isaaclab_worker_status()

        self.assertIn("质检未通过，已隔离", self.window.single_entry_episode_status.text())
        self.assertIn("/data/episodes/quarantine/ep-1.hdf5", self.window.single_entry_episode_status.text())
        self.assertIn("相机帧缺失、时间戳无效", self.window.single_entry_episode_status.text())

    def test_single_entry_worker_status_shows_existing_vr_sidecar_readiness(self):
        self.window.isaaclab_worker_runner.is_running = True
        payload = {
            "state": "env_ready",
            "ready": True,
            "recording": False,
            "teleop_mode": "vr",
            "teleop_ready": True,
            "teleop_message": "Pico ROS 2 control nodes are ready",
        }
        with patch(
            "openflex_gui.main_window.urllib.request.urlopen",
            return_value=FakeHttpResponse(200, json.dumps(payload).encode("utf-8")),
        ):
            self.window._poll_isaaclab_worker_status()

        status_text = self.window.single_entry_session_status.text()
        self.assertIn("VR / ROS 2 节点就绪", status_text)
        self.assertIn("Pico UDP 输入仍需确认", status_text)
        self.assertNotIn("Pico VR / ROS 2 已连接", status_text)

    def test_single_entry_export_failure_keeps_hdf5_and_exposes_retry(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.isaaclab_worker_runner.is_running = True
        payload = {
            "state": "env_ready",
            "ready": True,
            "recording": False,
            "steps": 0,
            "last_saved_path": "/data/episodes/ep-2.hdf5",
            "last_export_error": "LeRobot 环境暂不可用",
        }
        with patch(
            "openflex_gui.main_window.urllib.request.urlopen",
            return_value=FakeHttpResponse(200, json.dumps(payload).encode("utf-8")),
        ):
            self.window._poll_isaaclab_worker_status()

        self.assertTrue(self.window.btn_single_entry_episode_export_retry.isEnabled())
        self.assertIn("HDF5 已保存", self.window.single_entry_episode_status.text())
        self.assertIn("LeRobot 环境暂不可用", self.window.single_entry_episode_status.text())

        with patch(
            "openflex_gui.main_window.urllib.request.urlopen",
            return_value=FakeHttpResponse(202, b'{"accepted":true}'),
        ) as urlopen:
            self.window.btn_single_entry_episode_export_retry.click()

        self.assertEqual(
            urlopen.call_args.args[0].full_url,
            "http://127.0.0.1:24105/api/v1/episode/export",
        )

    def test_unified_session_config_uses_shared_camera_profile_and_localization_source(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.sim_camera_profile.setCurrentIndex(
            self.window.sim_camera_profile.findData('stable_15fps')
        )
        self.window.sim_sensor_configuration_controls['lidar']['enabled'].setChecked(True)
        self.window.sim_sensor_configuration_controls['imu']['enabled'].setChecked(True)
        self.window.sim_tactile_enabled.setChecked(True)
        self.window.sim_tactile_profile.setCurrentIndex(1)
        self.window.sim_localization_source_combo.setCurrentIndex(
            self.window.sim_localization_source_combo.findData('fastlio2')
        )

        config = self.window._build_unified_session_config()

        self.assertEqual(config.sensors['base_camera'], 15.0)
        self.assertEqual(config.sensors['head_camera'], 15.0)
        self.assertEqual(config.sensors['lidar'], 30.0)
        self.assertEqual(config.sensors['imu'], 30.0)
        self.assertEqual(config.sensors['fastlio2'], 30.0)
        self.assertEqual(config.sensors['tactile_proxy_left_inner'], 15.0)

    def test_simulation_configuration_exposes_control_frequency_and_gpu(self):
        self.window.btn_runtime_mode_sim.click()

        self.assertEqual(self.window.sim_control_spin.value(), 30)
        self.assertIsNone(self.window.sim_gpu_combo.currentData())
        self.assertIn("未连接", self.window.sim_gpu_combo.currentText())
        self.assertEqual(self.window.sim_physics_spin.value(), 120)
        self.assertEqual(self.window.sim_render_spin.value(), 30)

    def test_simulation_control_frequency_and_gpu_are_persisted_per_machine(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.sim_control_spin.setValue(20)
        self.window.sim_gpu_combo.addItem("cuda:2 · 测试设备", 2)
        self.window.sim_gpu_combo.setCurrentIndex(self.window.sim_gpu_combo.findData(2))
        self.window._save_simulation_profile("local")

        saved = json.loads(self.settings.value("simulation/profiles/local"))
        self.assertEqual(saved["control_hz"], 20)
        self.assertEqual(saved["gpu_id"], 2)

        self.window.sim_control_spin.blockSignals(True)
        self.window.sim_control_spin.setValue(30)
        self.window.sim_control_spin.blockSignals(False)
        self.window.sim_gpu_combo.blockSignals(True)
        self.window.sim_gpu_combo.setCurrentIndex(self.window.sim_gpu_combo.findData(0))
        self.window.sim_gpu_combo.blockSignals(False)
        self.window._load_simulation_profile("local")
        self.assertEqual(self.window.sim_control_spin.value(), 20)
        # 列表在「连接成功」后才重建（占位语义）；gpu_id=2 已存入 settings（上方已断言）
        self.assertIsNone(self.window.sim_gpu_combo.currentData())

    def test_single_entry_capture_outputs_are_visible_and_frozen_into_session(self):
        self.window.btn_runtime_mode_sim.click()
        profile = dict(self.window.simulation_targets["local"])
        profile.update({
            "episode_root": "/data/raw-episodes",
            "dataset_root": "/data/lerobot",
        })
        self.window.simulation_targets["local"] = profile
        self.window._load_simulation_profile("local")

        self.assertFalse(self.window.single_entry_capture_config_card.isHidden())
        self.assertIn("/data/raw-episodes", self.window.single_entry_episode_root_path.text())
        self.assertFalse(self.window.single_entry_dataset_id_edit.isHidden())
        self.assertFalse(self.window.single_entry_output_fps_combo.isHidden())
        self.assertFalse(self.window.single_entry_dataset_root_edit.isHidden())

        self.window.single_entry_dataset_id_edit.setText("openflex_sim/box_transport_v1")
        self.window.single_entry_dataset_root_edit.setText("/mnt/datasets")
        self.window.single_entry_output_fps_combo.setCurrentIndex(
            self.window.single_entry_output_fps_combo.findData("rate_15hz")
        )
        config = self.window._build_unified_session_config()

        self.assertEqual(config.dataset_id, "openflex_sim/box_transport_v1")
        self.assertEqual(config.dataset_root, "/mnt/datasets")
        self.assertEqual(config.output_fps, 15.0)
        self.assertIn("/mnt/datasets/openflex_sim/box_transport_v1", self.window.single_entry_output_preview.text())

    def test_single_entry_dataset_id_root_and_fps_persist_per_machine(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.single_entry_dataset_id_edit.setText("openflex_sim/navigation_v2")
        self.window.single_entry_dataset_root_edit.setText("/data/lerobot-v2")
        self.window.single_entry_output_fps_combo.setCurrentIndex(
            self.window.single_entry_output_fps_combo.findData("rate_15hz")
        )
        self.window._save_simulation_profile("local")

        saved = json.loads(self.settings.value("simulation/profiles/local"))
        self.assertEqual(saved["dataset_id"], "openflex_sim/navigation_v2")
        self.assertEqual(saved["dataset_root"], "/data/lerobot-v2")
        self.assertEqual(saved["output_fps"], 15.0)

        self.window.single_entry_dataset_id_edit.setText("temporary")
        self.window.single_entry_dataset_root_edit.setText("/tmp/dataset")
        self.window.single_entry_output_fps_combo.blockSignals(True)
        self.window.single_entry_output_fps_combo.setCurrentIndex(
            self.window.single_entry_output_fps_combo.findData("rate_30hz")
        )
        self.window.single_entry_output_fps_combo.blockSignals(False)
        self.window._load_simulation_profile("local")
        self.assertEqual(self.window.single_entry_dataset_id_edit.text(), "openflex_sim/navigation_v2")
        self.assertEqual(self.window.single_entry_dataset_root_edit.text(), "/data/lerobot-v2")
        self.assertEqual(self.window.single_entry_output_fps_combo.currentData(), "rate_15hz")

    def test_arena_backend_keeps_shared_machine_and_runtime_options_visible(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()

        self.assertTrue(self.window.simulation_control_panel.isHidden())
        self.assertTrue(self.window.simulation_connection_card.isHidden())
        self.assertTrue(self.window.simulation_options_card.isHidden())
        self.assertTrue(
            self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].property("selected")
        )
        self.assertFalse(self.window.arena_control_panel.start_kit_button.isHidden())
        self.assertFalse(self.window.arena_control_panel.start_ros_button.isHidden())

    def test_arena_backend_status_reports_starting_running_stopping_and_failure(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()

        expected = (
            ("starting", "启动中"),
            ("running", "运行中"),
            ("stopping", "停止中"),
            ("error", "失败"),
        )
        for state, label in expected:
            with self.subTest(state=state):
                self.window._on_arena_task_state_changed("Arena Kit", state)
                self.assertIn(label, self.window.arena_kit_status.text())
                self.assertIn(label, self.window.simulation_backend_status.text())

    def test_arena_reset_randomization_only_shows_declared_scene_options(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        panel = self.window.arena_control_panel
        scene_index = panel.scene_combo.findData("robolab/scenes/banana_bowl")
        self.assertGreaterEqual(scene_index, 0)
        panel.scene_combo.setCurrentIndex(scene_index)
        task_index = panel.task_combo.findData("robolab/tasks/banana_in_bowl")
        self.assertGreaterEqual(task_index, 0)
        panel.task_combo.setCurrentIndex(task_index)

        controls = panel.reset_randomization_checkboxes
        self.assertEqual(set(controls), {"object:banana", "light"})
        self.assertIn("±0.02 m", controls["object:banana"].text())
        self.assertIn("偏航", controls["object:banana"].text())
        self.assertIn("1000–1800", controls["light"].text())
        self.assertEqual(panel.reset_randomization, {})

        controls["object:banana"].setChecked(True)
        controls["light"].setChecked(True)

        self.assertEqual(
            panel.reset_randomization,
            {
                "objects": {
                    "banana": {
                        "position_xy_m": [-0.02, 0.02],
                        "yaw_deg": [-15.0, 15.0],
                    }
                },
                "light": {
                    "prim_path": "/World/Light",
                    "intensity": [1000.0, 1800.0],
                },
            },
        )

    def test_remote_machine_configuration_exposes_arena_and_return_network_fields(self):
        dialog = self.window.simulation_machine_config_dialog
        dialog.set_profile(self.window.simulation_targets["workstation-6000ada"])

        self.assertFalse(dialog.arena_environment_group.isHidden())
        self.assertIsNotNone(dialog.findChild(QLineEdit, "arenaClientAddress"))
        self.assertIsNotNone(dialog.findChild(QLineEdit, "arenaHdf5Root"))
        dialog.arena_client_address_edit.setText("100.100.2.81")
        dialog.arena_hdf5_root_edit.setText("/data/arena/hdf5")
        updated = dialog.profile(self.window.simulation_targets["workstation-6000ada"])
        self.assertEqual(updated["arena_client_address"], "100.100.2.81")
        self.assertEqual(updated["arena_hdf5_root"], "/data/arena/hdf5")

    def test_simulation_sidebar_routes_the_eight_four_character_workflow_pages(self):
        self.window.btn_runtime_mode_sim.click()
        expected = [
            "仿真配置", "任务配置", "传感配置", "数据采集",
            "数据管理", "模型训练", "模型评测", "任务中心",
        ]
        buttons = [
            button for button in self.window.findChildren(QPushButton, "simulationNavButton")
            if not button.isHidden()
        ]

        self.assertEqual([button.text() for button in buttons], expected)
        self.assertTrue(all(len(label) == 4 for label in expected))
        for button, label in zip(buttons, expected):
            with self.subTest(page=label):
                button.click()
                page_title = self.window.page_stack.currentWidget().findChild(
                    QLabel, "pageTitle"
                )
                self.assertIsNotNone(page_title)
                if button.text() == "传感配置":
                    self.assertEqual(self.window.simulation_sensors_page_title.text(), label)
                elif button.text() == "数据采集":
                    self.assertEqual(page_title.text(), "启动与采集")
                else:
                    self.assertEqual(page_title.text(), label)
                self.assertTrue(button.isChecked())
        self.assertIn(
            "QPushButton#navButton:checked, QPushButton#simulationNavButton:checked",
            self.window.styleSheet(),
        )

    def test_simulation_workflows_place_runtime_controls_on_their_pages(self):
        self.window.btn_runtime_mode_sim.click()
        collection_page = self.window.page_stack.widget(PAGE_DATA_COLLECTION)
        configuration_page = self.window.page_stack.widget(PAGE_SIMULATION_CONFIG)
        self.assertTrue(
            configuration_page.isAncestorOf(self.window.simulation_control_panel)
        )
        self.assertIsNone(
            configuration_page.findChild(QPushButton, "simulationOpenSensorsButton")
        )
        self.assertIsNone(
            configuration_page.findChild(QPushButton, "simulationOpenCollectionButton")
        )
        subtitle = configuration_page.findChild(QLabel, "pageSubtitle")
        self.assertIsNotNone(subtitle)
        self.assertIn("Isaac Lab", subtitle.text())
        self.assertIsNone(configuration_page.findChild(QLabel, "simulationRvizHint"))
        self.assertTrue(configuration_page.isAncestorOf(
            self.window.btn_simulation_machine_config
        ))
        machine_dialog = self.window.simulation_machine_config_dialog
        self.assertIsNotNone(machine_dialog.findChild(QLineEdit, "arenaRepoRoot"))
        self.assertIsNotNone(machine_dialog.findChild(QLineEdit, "arenaPythonPath"))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_arena_start_all))
        self.assertFalse(collection_page.isAncestorOf(self.window.btn_arena_start_all))
        self.assertTrue(
            self.window.page_stack.widget(PAGE_SCENE_TASK).isAncestorOf(
                self.window.findChild(QComboBox, "arenaSceneCombo")
            )
        )
        self.assertTrue(configuration_page.isAncestorOf(
            self.window.findChild(QGroupBox, "simulationLaunchCard")
        ))
        self.assertTrue(configuration_page.isAncestorOf(
            self.window.findChild(QGroupBox, "simulationRvizLaunchCard")
        ))
        self.assertIsNone(self.window.findChild(QComboBox, "simulationRvizLayout"))
        self.assertTrue(configuration_page.isAncestorOf(
            self.window.simulation_rviz_show_cameras
        ))
        self.assertTrue(configuration_page.isAncestorOf(
            self.window.simulation_rviz_show_lidar
        ))
        self.assertFalse(self.window.simulation_rviz_show_cameras.isChecked())
        self.assertFalse(self.window.simulation_rviz_show_lidar.isChecked())
        robot_control_card = self.window.findChild(
            QGroupBox, "simulationRobotControlCard"
        )
        self.assertTrue(configuration_page.isAncestorOf(robot_control_card))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_vr_start))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_vr_stop))
        self.assertTrue(self.window.simulation_launch_card.isAncestorOf(robot_control_card))
        self.assertFalse(collection_page.isAncestorOf(robot_control_card))
        self.assertFalse(collection_page.isAncestorOf(
            self.window.findChild(QGroupBox, "simulationLaunchCard")
        ))
        self.assertTrue(
            self.window.page_stack.widget(PAGE_TASK_CENTER).isAncestorOf(
                self.window.simulation_log_panel
            )
        )

    def test_simulation_collection_page_only_shows_relevant_capture_workflow(self):
        self.window.btn_runtime_mode_sim.click()

        self.assertFalse(self.window.btn_arena_start_all.isEnabled())
        self.assertTrue(self.window.findChild(QGroupBox, "simulationLaunchCard").isHidden())
        self.assertTrue(self.window.findChild(QGroupBox, "simulationRobotControlCard").isHidden())
        self.assertTrue(self.window.data_config_card.isHidden())
        self.assertTrue(self.window.findChild(QFrame, "dataCollectionControls").isHidden())
        self.assertFalse(self.window.single_entry_session_card.isHidden())
        self.assertFalse(self.window.single_entry_session_controls.isHidden())
        self.assertEqual(self.window.single_entry_teleop_combo.currentData(), "vr")
        self.assertFalse(self.window.btn_data_collection_start.isEnabled())

        self.window.btn_runtime_mode_real.click()

        self.assertTrue(self.window.findChild(QGroupBox, "simulationLaunchCard").isHidden())
        self.assertFalse(self.window.data_config_card.isHidden())
        self.assertFalse(self.window.findChild(QFrame, "dataCollectionControls").isHidden())

    def test_real_collection_and_isaaclab_session_use_distinct_capture_controls(self):
        self.window.btn_runtime_mode_sim.click()
        page = self.window.page_stack.widget(PAGE_DATA_COLLECTION).widget()
        self.assertIsNone(page.findChild(QComboBox, "simulationDataBackend"))
        self.assertIsNone(page.findChild(QPushButton, "arenaStartAllButton"))
        self.assertFalse(page.isAncestorOf(self.window.arena_control_panel.runtime_panel))
        self.assertIn("Isaac Lab Worker", self.window.data_collection_subtitle.text())
        self.assertIn("LeRobot", self.window.data_collection_subtitle.text())
        self.assertTrue(page.isAncestorOf(self.window.data_config_card))
        self.assertTrue(page.isAncestorOf(self.window.btn_data_collection_start))
        self.assertTrue(self.window.data_config_card.isHidden())
        self.assertFalse(self.window.single_entry_session_card.isHidden())

        sim_fields = (
            self.window.edit_data_schema,
            self.window.edit_data_camera,
            self.window.edit_data_repo,
            self.window.edit_data_task,
            self.window.spin_data_episodes,
            self.window.combo_data_profile,
            self.window.btn_data_collection_start,
        )
        self.window.btn_runtime_mode_real.click()
        self.assertFalse(self.window.data_config_card.isHidden())
        self.assertTrue(self.window.single_entry_session_card.isHidden())
        real_page = self.window.page_stack.widget(PAGE_DATA_COLLECTION).widget()
        self.assertIs(real_page, page)
        self.assertTrue(
            all(real_page.isAncestorOf(field) for field in sim_fields),
            [field.objectName() for field in sim_fields if not real_page.isAncestorOf(field)],
        )

        self.assertEqual(
            self.window.btn_single_entry_session_start.property("variant"), "primary"
        )
        self.assertFalse(self.window.btn_arena_start_all.isEnabled())
        self.assertFalse(self.window.btn_simulation_start.isEnabled())

    def test_arena_capture_export_notice_is_shown_in_the_simulation_collection_flow(self):
        notice = self.window.findChild(QLabel, "arenaDataBackendNotice")
        self.assertIsNotNone(notice)
        self.assertTrue(notice.isHidden())

        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()

        self.assertFalse(notice.isHidden())

        self.window.btn_runtime_mode_real.click()
        self.assertTrue(notice.isHidden())

    def test_simulation_runtime_keeps_legacy_launch_controls_hidden_and_uses_worker_entry(self):
        self.window.btn_runtime_mode_sim.click()
        collection_page = self.window.page_stack.widget(PAGE_DATA_COLLECTION)
        configuration_page = self.window.page_stack.widget(PAGE_SIMULATION_CONFIG)
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_preflight))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_start))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_rviz_start))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_vr_start))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_vr_stop))
        self.assertFalse(collection_page.isAncestorOf(self.window.btn_simulation_vr_start))
        self.assertTrue(self.window.simulation_robot_control_card.isHidden())
        self.assertFalse(self.window.single_entry_session_card.isHidden())
        self.assertFalse(self.window.single_entry_session_controls.isHidden())
        self.assertFalse(self.window.btn_simulation_vr_start.isEnabled())

        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")

        self.assertTrue(self.window.data_config_card.isHidden())
        self.assertTrue(self.window.simulation_robot_control_card.isHidden())
        self.assertEqual(self.window.simulation_status_label.text(), "仿真运行中")
        self.assertFalse(self.window.btn_simulation_vr_start.isEnabled())
        self.assertFalse(self.window.data_source_controls["camera_head"]["checkbox"].isEnabled())

        self.isaacsim_runner.is_running = False
        self.window._on_isaacsim_state_changed("idle")
        self.assertTrue(self.window.data_config_card.isHidden())
        self.assertTrue(self.window.simulation_robot_control_card.isHidden())
        self.assertFalse(self.window.btn_simulation_vr_start.isEnabled())

    def test_rviz_is_a_worker_option_not_a_separate_legacy_process(self):
        self.window.btn_runtime_mode_sim.click()
        configuration_page = self.window.page_stack.widget(PAGE_SIMULATION_CONFIG)

        self.assertTrue(self.window.simulation_launch_card.isHidden())
        self.assertTrue(self.window.simulation_rviz_launch_card.isHidden())
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_rviz_start))
        self.assertFalse(self.window.btn_simulation_rviz_start.isEnabled())
        self.assertFalse(self.window.btn_simulation_rviz_stop.isEnabled())
        collection_page = self.window.page_stack.widget(PAGE_DATA_COLLECTION)
        self.assertTrue(collection_page.isAncestorOf(self.window.simulation_rviz_optional_check))
        self.window.simulation_rviz_optional_check.setChecked(True)
        self.assertTrue(self.window._build_unified_session_config().enable_rviz)
        self.window.simulation_rviz_optional_check.setChecked(False)
        self.assertFalse(self.window._build_unified_session_config().enable_rviz)
        self.assertFalse(self.window.btn_simulation_rviz_start.isEnabled())
        self.assertEqual(self.window.simulation_rviz_runner.starts, [])

    def test_legacy_saved_simulation_mode_migrates_to_sim(self):
        self.settings.setValue("runtime/mode", "simulation")
        self.window.close()
        with patch.object(MainWindow, "_refresh_can_ui_state", lambda _window: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=lambda manager_dir: FakeMotorManagerAdapter(manager_dir),
                deployment_runner_factory=lambda builder: FakeDeploymentRunner(builder),
                training_process_factory=FakeTrainingProcess,
                simulation_profile_directory=self.profile_dir,
            )

        self.assertEqual(self.window.runtime_mode, "sim")
        self.assertEqual(self.settings.value("runtime/mode"), "sim")
        self.assertTrue(self.window.simulation_control_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.configuration_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.runtime_panel.isHidden())

    def test_legacy_saved_arena_mode_migrates_to_simulation_mode(self):
        self.settings.setValue("runtime/mode", "arena")
        self.window.close()
        with patch.object(MainWindow, "_refresh_can_ui_state", lambda _window: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=lambda manager_dir: FakeMotorManagerAdapter(manager_dir),
                deployment_runner_factory=lambda builder: FakeDeploymentRunner(builder),
                training_process_factory=FakeTrainingProcess,
                simulation_profile_directory=self.profile_dir,
            )

        self.assertEqual(self.window.runtime_mode, "sim")
        self.assertEqual(self.settings.value("runtime/mode"), "sim")
        self.assertTrue(self.window.btn_runtime_mode_sim.isChecked())
        self.assertTrue(self.window.arena_control_panel.configuration_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.runtime_panel.isHidden())

    def test_simulation_sensor_page_configures_rates_without_launching_a_second_runtime(self):
        self.window.btn_runtime_mode_simulation.click()
        self.window._set_page(PAGE_SENSORS)

        self.assertEqual(self.window.simulation_sensors_page_title.text(), "传感配置")
        self.assertFalse(self.window.sensor_content_container.isHidden())
        self.assertFalse(self.window.sim_camera_controls["head"]["enabled"].isHidden())
        self.assertFalse(self.window.sim_camera_profile.isHidden())
        self.assertTrue(self.window.simulation_sensor_camera_frequency_header.isHidden())
        self.assertTrue(self.window.btn_camera_ros.isHidden())
        self.assertTrue(self.window.btn_camera_stop.isHidden())
        self.assertTrue(self.window.sim_sensor_controls["camera_head"].isHidden())
        self.assertFalse(self.window.sim_radar_enabled.isHidden())
        self.assertFalse(self.window.sim_localization_enabled.isHidden())
        self.assertFalse(self.window.sim_tactile_enabled.isHidden())
        self.assertFalse(self.window.sim_sensor_configuration_controls['lidar']['enabled'].isHidden())
        self.assertFalse(self.window.sim_sensor_configuration_controls['imu']['enabled'].isHidden())
        self.assertEqual(self.isaaclab_runners[0].starts, [])
        self.assertEqual(self.simulation_task_runners[-1].starts, [])

    def test_simulation_sensor_configuration_is_separate_from_the_real_sensor_page(self):
        self.window.btn_runtime_mode_simulation.click()
        self.window._set_page(PAGE_SENSORS)

        simulation_page = self.window.findChild(
            QWidget, "simulationSensorConfigurationPage"
        )
        self.assertIsNotNone(simulation_page)
        self.assertEqual(
            simulation_page.findChild(QLabel, "pageTitle").text(), "传感配置"
        )
        self.assertIs(
            self.window.sensor_runtime_pages.currentWidget(), simulation_page
        )
        self.assertEqual(self.window.simulation_nav_buttons[2].text(), "传感配置")
        self.assertEqual(self.window.nav_buttons[1].text(), "传感启动")

        for key in ("head", "left", "right", "base"):
            self.assertIsNot(
                self.window.sim_camera_controls[key]["enabled"],
                self.window.real_camera_controls[key]["enabled"],
            )
            self.assertNotIn("frequency", self.window.sim_camera_controls[key])
            self.assertIn("frequency", self.window.real_camera_controls[key])

        self.assertIsNotNone(
            simulation_page.findChild(QCheckBox, "simulationRadarEnabled")
        )
        self.assertIsNotNone(
            simulation_page.findChild(QCheckBox, "simulationLocalizationEnabled")
        )
        self.assertIsNotNone(
            simulation_page.findChild(QCheckBox, "simulationTactileEnabled")
        )
        self.assertIsNotNone(
            simulation_page.findChild(QTextEdit, "simulationSensorLog")
        )
        self.assertFalse(
            any(button.text() == "创建传感器"
                and button.isVisible()
                for button in simulation_page.findChildren(QPushButton))
        )

        self.window.btn_runtime_mode_real.click()
        self.window._set_page(PAGE_SENSORS)
        self.assertIs(
            self.window.sensor_runtime_pages.currentWidget(),
            self.window.real_sensor_page,
        )
        self.assertEqual(self.window.nav_buttons[1].text(), "传感启动")

    def test_simulation_sensor_configuration_uses_shared_real_style_profiles(self):
        self.window.btn_runtime_mode_simulation.click()
        self.window._set_page(PAGE_SENSORS)

        profile = getattr(self.window, "sim_camera_profile", None)
        self.assertIsNotNone(profile)
        if profile is None:
            return
        self.assertEqual(
            [
                profile.itemData(index)
                for index in range(profile.count())
            ],
            ["vla_30fps", "stable_15fps", "stable_10fps"],
        )
        profile.setCurrentIndex(1)
        self.assertEqual(profile.currentData(), "stable_15fps")
        for controls in self.window.sim_camera_controls.values():
            self.assertNotIn("frequency", controls)

        simulation_page = self.window.simulation_sensor_page
        self.assertFalse(profile.isHidden())
        self.assertTrue(self.window.simulation_sensor_camera_frequency_header.isHidden())
        self.assertTrue(self.window.sim_lidar_frequency.isHidden())
        self.assertTrue(self.window.sim_imu_frequency.isHidden())
        self.assertTrue(self.window.sim_localization_frequency_combo.isHidden())
        self.assertTrue(self.window.sim_tactile_frequency.isHidden())
        self.assertFalse(self.window.sim_radar_enabled.isHidden())
        self.assertFalse(self.window.sim_localization_enabled.isHidden())
        self.assertFalse(self.window.sim_tactile_enabled.isHidden())

        lifecycle_texts = {
            "启动相机", "停止相机", "启动雷达", "停止雷达", "启动定位",
            "停止定位", "启动图传", "停止图传", "启动触觉", "停止",
            "创建传感器", "销毁传感器",
        }
        self.assertFalse(
            any(
                button.isVisible() and button.text() in lifecycle_texts
                for button in simulation_page.findChildren(QPushButton)
            )
        )

    def test_simulation_page_reuses_real_sensor_card_structure_without_actions(self):
        self.window.btn_runtime_mode_simulation.click()
        self.window._set_page(PAGE_SENSORS)
        simulation_page = self.window.simulation_sensor_page

        for object_name in ("sensorCameraCard", "sensorRadarCard", "sensorTactileCard"):
            self.assertIsNotNone(simulation_page.findChild(QFrame, object_name))
        self.assertIsNotNone(simulation_page.findChild(QComboBox, "sensorCameraProfile"))
        self.assertIsNotNone(simulation_page.findChild(QComboBox, "sensorTactileProfile"))

        lifecycle_prefixes = ("启动", "停止", "创建", "销毁")
        self.assertFalse(
            any(
                button.isVisible()
                and button.text().startswith(lifecycle_prefixes)
                for button in simulation_page.findChildren(QPushButton)
            )
        )

    def test_radar_layout_keeps_real_fast_lio_actions_and_simulation_keeps_one_clean_copy(self):
        self.window.btn_runtime_mode_real.click()
        self.window._set_page(PAGE_SENSORS)
        real_radar = self.window.real_sensor_page.findChild(QFrame, "sensorRadarCard")
        real_localization = real_radar.findChild(QFrame, "sensorLocalizationCard")
        self.assertFalse(self.window.real_btn_fast_lio_start.isHidden())
        self.assertFalse(self.window.real_btn_fast_lio_stop.isHidden())
        self.assertTrue(real_radar.isAncestorOf(self.window.real_btn_fast_lio_start))
        self.assertEqual(
            real_localization.findChildren(QLabel, "cardTitle")[0].text(),
            "FAST-LIO 定位 / 建图",
        )

        self.window.btn_runtime_mode_simulation.click()
        self.window._set_page(PAGE_SENSORS)
        simulation_radar = self.window.simulation_sensor_page.findChild(
            QFrame, "sensorRadarCard"
        )
        simulation_lidar = simulation_radar.findChild(QFrame, "sensorLidarCard")
        simulation_localization = simulation_radar.findChild(
            QFrame, "sensorLocalizationCard"
        )
        self.assertEqual(
            simulation_radar.findChildren(QLabel, "cardTitle")[0].text(),
            "雷达传感",
        )
        self.assertEqual(
            simulation_lidar.findChildren(QLabel, "cardTitle")[0].text(),
            "Livox MID360S 雷达",
        )
        self.assertEqual(
            simulation_localization.findChildren(QLabel, "cardTitle")[0].text(),
            "FAST-LIO 定位 / 建图",
        )
        self.assertFalse(simulation_lidar.isHidden())
        self.assertTrue(simulation_lidar.isAncestorOf(self.window.sim_radar_enabled))
        self.assertTrue(self.window.btn_fast_lio_start.isHidden())
        self.assertTrue(self.window.btn_fast_lio_stop.isHidden())

    def test_simulation_sensor_page_has_separate_configuration_cards(self):
        self.window.btn_runtime_mode_sim.click()
        sensor_page = self.window.simulation_sensor_page
        camera_card = sensor_page.findChild(QFrame, "sensorCameraCard")
        radar_card = sensor_page.findChild(QFrame, "sensorRadarCard")
        tactile_card = sensor_page.findChild(QFrame, "sensorTactileCard")

        self.assertEqual(self.window.simulation_sensors_page_title.text(), "传感配置")
        self.assertFalse(self.window.sensor_content_container.isHidden())
        self.assertTrue(sensor_page.isAncestorOf(camera_card))
        self.assertTrue(sensor_page.isAncestorOf(radar_card))
        self.assertTrue(sensor_page.isAncestorOf(tactile_card))
        self.assertTrue(camera_card.isAncestorOf(self.window.sim_camera_controls["head"]["enabled"]))
        self.assertTrue(radar_card.isAncestorOf(self.window.sim_radar_enabled))
        self.assertTrue(radar_card.isAncestorOf(self.window.sim_radar_enabled))
        self.assertTrue(tactile_card.isAncestorOf(self.window.sim_tactile_enabled))
        self.assertIs(
            self.window.sim_sensor_preview_checks["camera_head"],
            self.window.sim_camera_controls["head"]["preview"],
        )
        self.assertIs(
            self.window.sim_sensor_preview_labels["camera_head"],
            self.window.sim_camera_preview_labels["head"],
        )
        self.assertEqual(self.window.sim_camera_preview_labels["head"].minimumHeight(), 160)
        self.assertTrue(self.window.btn_camera_ros.isHidden())
        self.assertTrue(self.window.btn_camera_stop.isHidden())
        self.assertTrue(self.window.sensor_camera_frequency_header.isHidden())
        self.assertFalse(self.window.sim_camera_profile.isHidden())
        self.assertFalse(self.window.sensor_lidar_title.isHidden())
        self.assertTrue(self.window.btn_lidar.isHidden())
        self.assertTrue(self.window.btn_lidar_stop.isHidden())
        self.assertFalse(self.window.sim_sensor_configuration_controls['lidar']['enabled'].isHidden())
        self.assertTrue(self.window.sim_sensor_configuration_controls['imu']['frequency'].isHidden())
        self.assertFalse(self.window.sensor_localization_card.isHidden())
        self.assertTrue(self.window.btn_fast_lio_start.isHidden())
        self.assertTrue(self.window.btn_fast_lio_stop.isHidden())
        self.assertFalse(self.window.sim_localization_source_combo.isHidden())
        self.assertTrue(self.window.sim_sensor_controls["lidar"].isHidden())
        self.assertTrue(self.window.sim_sensor_controls["imu"].isHidden())
        self.assertTrue(self.window.sim_sensor_tactile_panel.isHidden())
        self.assertFalse(self.window.sensor_tactile_hardware_panel.isHidden())
        self.assertIsNotNone(self.window.findChild(QTextEdit, "simulationSensorLog"))

    def test_simulation_radar_buttons_create_and_destroy_lidar_and_imu_together(self):
        self.window.btn_runtime_mode_sim.click()
        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window._set_page(PAGE_SENSORS)
        runner = self.window.simulation_sensor_runner

        def emit_sensor_status(active):
            topics = {
                "camera_head": "/cam_head/color/image",
                "camera_left": "/cam_left/color/image",
                "camera_right": "/cam_right/color/image",
                "camera_base": "/cam_base/color/image",
                "lidar": "/openflex/livox_frame/lidar",
                "imu": "/livox/imu",
            }
            sensors = {
                sensor_id: {
                    "state": "active" if sensor_id in active else "inactive",
                    "active": sensor_id in active,
                    "topic": topic,
                }
                for sensor_id, topic in topics.items()
            }
            runner.output.emit(json.dumps({"ready": True, "sensors": sensors}) + "\n")
            runner.finish(0)

        emit_sensor_status(set())
        self.window.sim_radar_enabled.setChecked(True)
        self.assertTrue(self.window.btn_lidar.isEnabled())
        self.window.btn_lidar.click()
        self.assertIn('"action":"create"', runner.starts[-1][1].arguments[-1])
        self.assertIn("lidar", runner.starts[-1][1].arguments[-1])

        emit_sensor_status({"lidar"})
        self.assertIn('"action":"create"', runner.starts[-1][1].arguments[-1])
        self.assertIn("imu", runner.starts[-1][1].arguments[-1])
        emit_sensor_status({"lidar", "imu"})

        self.assertTrue(self.window.btn_lidar_stop.isEnabled())
        self.window.btn_lidar_stop.click()
        self.assertIn('"action":"destroy"', runner.starts[-1][1].arguments[-1])
        self.assertIn("lidar", runner.starts[-1][1].arguments[-1])
        emit_sensor_status({"imu"})
        self.assertIn('"action":"destroy"', runner.starts[-1][1].arguments[-1])
        self.assertIn("imu", runner.starts[-1][1].arguments[-1])

    def test_simulation_localization_reuses_real_mode_controls_on_sim_host(self):
        self.window.btn_runtime_mode_sim.click()
        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window._set_page(PAGE_SENSORS)
        sensor_runner = self.window.simulation_sensor_runner
        sensor_states = {
            "camera_head": "inactive", "camera_left": "inactive",
            "camera_right": "inactive", "camera_base": "inactive",
            "lidar": "active", "imu": "active",
        }
        sensor_runner.output.emit(json.dumps({
            "ready": True,
            "sensors": {
                sensor_id: {
                    "state": state, "active": state == "active",
                    "topic": f"/{sensor_id}",
                }
                for sensor_id, state in sensor_states.items()
            },
        }))
        sensor_runner.finish(0)
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states.update({
            "lidar": "active", "imu": "active",
        })
        self.window._refresh_simulation_sensor_controls()

        self.assertFalse(self.window.sensor_localization_card.isHidden())
        self.assertEqual(self.window.sensor_localization_mode.currentData(), "navigation")
        self.assertTrue(self.window.btn_fast_lio_start.isEnabled())
        self.window.btn_fast_lio_start.click()

        self.assertEqual(len(self.window.simulation_localization_runner.starts), 1)
        config, command = self.window.simulation_localization_runner.starts[0]
        self.assertEqual(config.simulation.target_id, "local")
        self.assertIn("ros2 launch fast_livo swerve_lio.launch.py", command.arguments[-1])
        self.assertIn("livo_navigation.yaml", command.arguments[-1])
        self.assertIn("bridge_navigation.yaml", command.arguments[-1])
        self.assertIn("lio_odom_estimated", command.arguments[-1])
        self.assertTrue(self.window.btn_fast_lio_stop.isEnabled())
        self.window.btn_fast_lio_stop.click()
        self.assertEqual(self.window.simulation_localization_runner.stop_calls, 1)

    def test_simulation_localization_requires_both_simulated_lidar_and_imu(self):
        self.window.btn_runtime_mode_sim.click()
        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states.update({"lidar": "active", "imu": "inactive"})
        self.window._refresh_simulation_sensor_controls()

        self.assertFalse(self.window.btn_fast_lio_start.isEnabled())
        self.window._on_start_fast_lio()

        self.assertFalse(self.window.simulation_localization_runner.starts)
        self.assertIn("先启动仿真雷达与 IMU", self.window.sensor_log_view.toPlainText())

    def test_simulation_sensor_page_exposes_camera_video_selection_and_controls(self):
        self.window.btn_runtime_mode_sim.click()
        self.window._set_page(PAGE_SENSORS)

        # Match the real page's compact header treatment; each camera row
        # still exposes its own 图传/显示 checkboxes.
        self.assertTrue(self.window.sensor_camera_header_labels[2].isHidden())
        for key in ("head", "left", "right", "base"):
            self.assertFalse(self.window.camera_controls[key]["video"].isHidden())
            self.assertTrue(self.window.camera_controls[key]["video"].isEnabled())
        self.assertTrue(self.window.btn_video_start.isHidden())
        self.assertTrue(self.window.btn_video_stop.isHidden())

    def test_simulation_video_uses_dedicated_runner_and_requires_active_selected_camera(self):
        self.window.btn_runtime_mode_sim.click()
        self.window._set_page(PAGE_SENSORS)
        self.isaacsim_runner.is_running = True
        self.window._simulation_sensor_ready = True
        self.window.camera_controls["head"]["video"].setChecked(True)
        self.window._simulation_sensor_states["camera_head"] = "inactive"
        self.window._refresh_simulation_video_controls()

        self.assertFalse(self.window.btn_video_start.isEnabled())
        self.window._on_start_video()
        self.assertFalse(self.window.simulation_video_runner.starts)

        self.window._simulation_sensor_states["camera_head"] = "active"
        self.window._refresh_simulation_video_controls()
        self.assertTrue(self.window.btn_video_start.isEnabled())
        self.window.btn_video_start.click()

        self.assertEqual(len(self.window.simulation_video_runner.starts), 1)
        config, command = self.window.simulation_video_runner.starts[0]
        self.assertEqual(config.simulation.target_id, "local")
        script = command.arguments[-1]
        self.assertIn("/cam_head/color/image", script)
        self.assertNotIn("/cam_left/color/image", script)
        self.assertIsNone(self.window._proc_video)
        self.assertTrue(self.window.btn_video_stop.isEnabled())

        self.window.btn_video_stop.click()
        self.assertEqual(self.window.simulation_video_runner.stop_calls, 1)

    def test_bulk_camera_stop_stops_selected_vr_video_before_destroying_sensor(self):
        self.window.btn_runtime_mode_sim.click()
        self.isaacsim_runner.is_running = True
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "active"
        self.window.camera_controls["head"]["video"].setChecked(True)
        self.window.simulation_video_runner.is_running = True
        self.window._refresh_simulation_sensor_controls()

        self.window.btn_camera_stop.click()

        self.assertEqual(self.window.simulation_video_runner.stop_calls, 1)
        self.assertFalse(self.simulation_task_runners[-1].starts)
        self.window.simulation_video_runner.finish(0)

        self.assertEqual(len(self.simulation_task_runners[-1].starts), 1)
        command = self.simulation_task_runners[-1].starts[-1][1]
        self.assertIn("camera_head", command.arguments[-1])
        self.assertIn('"action":"destroy"', command.arguments[-1])

    def test_simulation_camera_in_use_by_vr_video_cannot_be_destroyed(self):
        self.window.btn_runtime_mode_sim.click()
        self.isaacsim_runner.is_running = True
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "active"
        self.window.camera_controls["head"]["video"].setChecked(True)
        self.window.simulation_video_runner.is_running = True

        self.window._on_simulation_sensor_action("camera_head")

        self.assertFalse(self.simulation_task_runners[-1].starts)
        self.assertIn("请先停止图传", self.window.sensor_log_view.toPlainText())

    def test_simulation_core_launch_does_not_create_sensor_prims(self):
        self.window.btn_runtime_mode_simulation.click()
        config = self.window._simulation_config()

        self.assertEqual(config.sensor_profile, "none")
        self.assertEqual(config.sensor_control_port, 8086)
        self.assertIsNone(self.window.findChild(QComboBox, "simulationSensorProfile"))

    def test_sensor_cleanup_error_offers_destroy_retry_not_duplicate_create(self):
        self.window.btn_runtime_mode_simulation.click()
        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "error"
        self.window._simulation_sensor_cleanup_required.add("camera_head")

        self.window._refresh_simulation_sensor_controls()
        control = self.window.btn_camera_stop
        self.assertTrue(control.isEnabled())

        control.click()
        command = self.simulation_task_runners[-1].starts[-1][1]
        self.assertIn('"action":"destroy"', command.arguments[-1])
        self.assertIn("camera_head", command.arguments[-1])

    def test_remote_simulation_explains_localhost_isolated_camera_preview(self):
        target_index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(target_index)
        self.window.btn_runtime_mode_simulation.click()
        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "active"

        self.window._refresh_simulation_sensor_controls()
        preview = self.window.sim_sensor_preview_checks["camera_head"]
        self.assertFalse(preview.isEnabled())
        self.assertIn("ROS_LOCALHOST_ONLY", preview.toolTip())

        self.window._sync_preview_bridge()
        self.assertIn("远程 DDS 已隔离", self.window.sim_sensor_preview_labels["camera_head"].text())

    def test_legacy_vr_control_button_cannot_launch_a_second_ros_stack(self):
        target_index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(target_index)
        self.window.btn_runtime_mode_simulation.click()
        self.assertFalse(self.window.btn_simulation_vr_start.isEnabled())

        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window.btn_simulation_vr_start.click()

        self.assertFalse(self.window.btn_simulation_vr_start.isEnabled())
        self.assertFalse(self.window.btn_simulation_vr_stop.isEnabled())
        self.assertEqual(self.simulation_task_runners[0].starts, [])

    def test_simulation_inference_disables_unimplemented_async_topologies(self):
        self.window.btn_runtime_mode_simulation.click()
        model = self.window.inference_topology_combo.model()

        self.assertTrue(model.item(0).isEnabled())
        self.assertFalse(model.item(1).isEnabled())
        self.assertFalse(model.item(2).isEnabled())
        self.assertIn("仿真", self.window.inference_runtime_status.text())
        self.assertFalse(self.window.inference_start_button.isEnabled())

    def test_inference_sensor_readiness_uses_topic_presence(self):
        self.window._inference_sensor_requirements = {
            "cameras": {"head"},
            "tactile": set(),
            "lidar": False,
        }
        self.window._data_source_rates = {"camera_head": 0.0}
        topics = {"/cam_head/color/image", "/joint_states"}
        self.assertFalse(self.window._refresh_inference_sensor_readiness(topics))
        self.window._inference_publisher_ready = True

        ready = self.window._refresh_inference_sensor_readiness(topics)

        self.assertTrue(ready)
        self.assertTrue(self.window._inference_sensor_ready)

    def test_inference_progress_tracks_episode_target_and_recorder_markers(self):
        self.window.inference_episodes_spin.setValue(4)

        self.assertIn("0 / 4 集", self.window.inference_progress.text())
        self.window._update_inference_progress_from_output(
            "OPENFLEX_PROGRESS phase=recording saved=1 current=2 total=4"
        )

        self.assertIn("1 / 4 集", self.window.inference_progress.text())
        self.assertIn("第 2 集", self.window.inference_progress.text())
        self.assertIn("推理中", self.window.inference_progress.text())

    def test_inference_sensor_conditions_follow_selected_checkpoint_requirements(self):
        self.window._inference_sensor_requirements = {
            "cameras": {"head"}, "tactile": set(), "lidar": False,
        }
        self.window._refresh_inference_sensor_readiness({})
        camera = self.window.inference_sensor_condition_labels["camera"]
        self.assertEqual(camera.property("state"), "missing")
        self.assertIn("未就绪", camera.text())

        self.window._inference_sensor_requirements["cameras"] = set()
        self.window._refresh_inference_sensor_readiness({})
        self.assertEqual(camera.property("state"), "unused")
        self.assertIn("未启用", camera.text())

    def test_real_inference_prepare_stops_on_existing_control_conflict(self):
        requirements = {'cameras': set(), 'tactile': set(), 'lidar': False, 'fast_lio': False}
        with (
            patch.object(self.window, '_load_inference_sensor_requirements', return_value=requirements),
            patch.object(self.window, '_apply_inference_sensor_requirements'),
            patch.object(self.window, '_real_control_process_issue', return_value='发现重复控制'),
            patch.object(self.window, '_prepare_real_inference_sensors') as start_sensors,
        ):
            self.window._on_prepare_inference_sensors()
        start_sensors.assert_not_called()
        self.assertIn('发现重复控制', self.window.inference_sensor_status.text())
        self.assertTrue(self.window.inference_sensor_prepare_button.isEnabled())

    def test_real_inference_offers_sensor_controls_only_in_real_mode(self):
        prepare = self.window.findChild(QPushButton, "inferenceSensorPrepareButton")
        close = self.window.findChild(QPushButton, "inferenceSensorCloseButton")
        self.assertIsNotNone(prepare)
        self.assertIsNotNone(close)
        self.assertFalse(prepare.isHidden())
        self.assertFalse(close.isHidden())
        self.window._set_runtime_mode(SIM_MODE)
        self.assertTrue(prepare.isHidden())
        self.assertTrue(close.isHidden())

    def test_selecting_checkpoint_does_not_change_sensor_start_page_selection(self):
        camera_enabled = self.window.camera_controls["head"]["enabled"]
        tactile_key = next(iter(self.window.tactile_controls))
        tactile_enabled = self.window.tactile_controls[tactile_key]["enabled"]
        camera_enabled.setChecked(False)
        tactile_enabled.setChecked(False)
        requirements = {
            "model_path": "/tmp/model/checkpoints/100/pretrained_model",
            "experiment_name": "model",
            "checkpoint_name": "100",
            "model_type": "ACT",
            "training_steps": 100,
            "config": {"input_features": {}, "output_features": {}},
            "cameras": {"head"},
            "tactile": {tactile_key},
            "lidar": False,
            "fast_lio": False,
        }
        self.window.inference_checkpoint_combo.addItem("100", requirements["model_path"])
        self.window._inference_selected_experiment = {"name": "model"}
        with patch.object(self.window, "_load_inference_sensor_requirements", return_value=requirements):
            self.window._on_inference_checkpoint_changed(
                self.window.inference_checkpoint_combo.count() - 1
            )

        self.assertFalse(camera_enabled.isChecked())
        self.assertFalse(tactile_enabled.isChecked())

    def test_inference_radar_and_localization_are_checked_separately(self):
        self.window._inference_sensor_requirements = {
            "cameras": set(), "tactile": set(), "lidar": True,
        }

        self.window._refresh_inference_sensor_readiness({"/joint_states"})
        self.assertEqual(
            self.window.inference_sensor_condition_labels["radar"].property("state"),
            "missing",
        )
        self.assertEqual(
            self.window.inference_sensor_condition_labels["localization"].property("state"),
            "missing",
        )

        self.window._refresh_inference_sensor_readiness({
            "/joint_states", "/livox/lidar", "/livox/imu", "/fastlio2/lio_pose",
        })
        self.assertEqual(
            self.window.inference_sensor_condition_labels["radar"].property("state"),
            "ready",
        )
        self.assertEqual(
            self.window.inference_sensor_condition_labels["localization"].property("state"),
            "ready",
        )

    def test_inference_preflight_separates_automatic_checks_from_manual_safety(self):
        self.assertIsNone(self.window.findChild(QGroupBox, "inferencePreflightCard"))
        self.assertFalse(hasattr(self.window, "inference_preflight_button"))
        self.assertFalse(hasattr(self.window, "inference_preflight_checks"))

    def test_closing_window_stops_simulation_tasks_before_simulator(self):
        self.isaacsim_runner.is_running = True
        self.simulation_task_runners[0].is_running = True
        self.simulation_task_runners[2].is_running = True

        self.window.close()

        self.assertEqual(self.simulation_task_runners[0].stop_calls, 1)
        self.assertEqual(self.simulation_task_runners[2].stop_calls, 1)
        self.assertEqual(self.isaacsim_runner.cancel_calls, 1)

    def test_inference_preflight_and_manual_safety_confirmations_gate_execution(self):
        target_index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(target_index)
        self.window.btn_runtime_mode_simulation.click()
        self.isaacsim_runner.is_running = True
        self.window._on_isaacsim_state_changed("running")
        self.window.inference_model_path_edit.setText("/models/policy/pretrained_model")
        self.window.inference_task_edit.setText("Move to the table")

        self.assertFalse(hasattr(self.window, "inference_preflight_button"))
        self.assertFalse(self.window.inference_start_button.isEnabled())

    def test_simulation_recording_dataset_can_be_selected_for_training_on_same_host(self):
        target_index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(target_index)
        self.window.btn_runtime_mode_simulation.click()

        self.window._use_simulation_dataset_for_training()

        selected_server = self.window._selected_training_server()
        self.assertEqual(selected_server["host"], "100.100.2.30")
        self.assertTrue(self.window.training_dataset_remote_check.isChecked())
        self.assertEqual(
            self.window.training_dataset_edit.text(),
            "/home/1024201092WYH/openflex_all/datasets/lerobot/pick_TEST01",
        )
        self.assertEqual(self.window.training_repo_id_edit.text(), "1024201092WYH/pick_TEST01")
        self.assertFalse(self.window.btn_training_upload.isEnabled())

    def test_simulation_dataset_can_be_streamed_to_selected_remote_training_server(self):
        self.window._training_servers = [{
            "name": "A100", "host": "172.28.62.17", "user": "trainer", "port": 22,
            "remote_root": "/nvme3/data_wyh/datasets/lerobot",
            "python": "/home/trainer/.conda/envs/lerobot/bin/python",
        }]
        self.window.simulation_target_combo.setCurrentIndex(
            self.window.simulation_target_combo.findData("workstation-6000ada")
        )
        self.window.btn_runtime_mode_simulation.click()
        self.window._refresh_training_server_combo()
        self.window.training_server_combo.setCurrentIndex(
            self.window.training_server_combo.findText("A100")
        )
        self.window._training_connected = True
        self.window._set_training_controls_enabled(True)

        transfer_button = self.window.findChild(
            QPushButton, "trainingTransferSimulationDatasetButton"
        )
        self.assertIsNotNone(transfer_button)
        self.assertTrue(transfer_button.isEnabled())
        transfer_button.click()

        self.assertTrue(self.training_processes, self.window.training_log.toPlainText())
        transfer = self.training_processes[-1]
        self.assertEqual(transfer.arguments[0], "/bin/bash")
        self.assertIn("100.100.2.30", transfer.arguments[-1])
        self.assertIn("172.28.62.17", transfer.arguments[-1])
        self.assertIn("set -o pipefail", transfer.arguments[-1])
        transfer.finished.emit(0, QProcess.NormalExit)

        self.assertTrue(self.window.training_dataset_remote_check.isChecked())
        self.assertEqual(
            self.window.training_dataset_edit.text(),
            "/nvme3/data_wyh/datasets/lerobot/1024201092WYH/pick_TEST01",
        )
        self.assertEqual(self.window.training_repo_id_edit.text(), "1024201092WYH/pick_TEST01")

    def test_simulation_collection_preflight_starts_remote_recording_and_stops_safely(self):
        target_index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(target_index)
        self.window.btn_runtime_mode_simulation.click()
        self.window.findChild(QComboBox, "simulationVrInputSource").setCurrentIndex(
            self.window.findChild(QComboBox, "simulationVrInputSource").findData("external")
        )
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.isaacsim_runner.is_running = True

        self.window._on_start_data_collection()

        preflight_runner = self.simulation_task_runners[1]
        self.assertEqual(len(preflight_runner.starts), 1)
        self.assertIn("/joint_states", preflight_runner.starts[0][1].arguments[-1])
        self.assertFalse(self.simulation_task_runners[2].starts)

        preflight_runner.finish(0)

        self.assertIn("60 秒", self.window.data_collection_status.text())
        self.assertIn("左右手柄", self.window.data_collection_status.text())

        record_runner = self.simulation_task_runners[2]
        self.assertEqual(len(record_runner.starts), 1)
        self.assertIn(
            "--dataset.root=/home/1024201092WYH/openflex_all/datasets/lerobot/pick_TEST01",
            record_runner.starts[0][1].arguments[-1],
        )
        self.assertTrue(self.window.btn_data_collection_stop.isEnabled())
        self.window._on_stop_data_collection()
        self.assertEqual(record_runner.stop_calls, 1)
        record_runner.finish(130)

    def test_simulation_collection_starts_synthetic_vr_before_preflight_and_recording(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.isaacsim_runner.is_running = True

        source = self.window.findChild(QComboBox, "simulationVrInputSource")
        self.assertIsNotNone(source)
        self.assertEqual(source.currentData(), "simulated")

        self.window._on_start_data_collection()

        vr_runner, preflight_runner, record_runner = self.simulation_task_runners[:3]
        self.assertEqual(len(vr_runner.starts), 1)
        self.assertIn(
            "listen_address:=127.0.0.1",
            vr_runner.starts[0][1].arguments[-1],
        )
        self.assertFalse(preflight_runner.starts)
        self.assertFalse(record_runner.starts)

        vr_runner.output.emit("SIMULATED_VR_INPUT_READY\n")

        self.assertEqual(len(preflight_runner.starts), 1)
        self.assertIn("/pico_left_controller/pose", preflight_runner.starts[0][1].arguments[-1])
        preflight_runner.finish(0)

        self.assertEqual(len(record_runner.starts), 1)
        self.assertTrue(self.window.btn_data_collection_stop.isEnabled())
        self.window._on_stop_data_collection()
        record_runner.finish(130)

    def test_simulated_vr_uses_the_single_entry_worker_not_legacy_recorder(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.isaacsim_runner.is_running = True

        with patch.object(self.window, "_start_data_rate_monitor"):
            self.window._set_page(PAGE_DATA_COLLECTION)

        self.assertFalse(self.simulation_task_runners[1].starts)
        self.assertTrue(self.window.btn_single_entry_session_start.isEnabled())
        self.assertFalse(self.window.btn_data_collection_start.isEnabled())

    def test_local_sensor_api_detects_isaac_sim_started_outside_this_gui(self):
        import io

        response = io.BytesIO(
            b'{"ready":true,"error":"","sensors":{"camera_head":{"state":"active","active":true}}}'
        )
        response.status = 200

        with patch("urllib.request.urlopen", return_value=response):
            self.window.btn_runtime_mode_sim.click()
            self.assertEqual(self.window.simulation_target_combo.currentData(), "local")
            self.assertTrue(self.window._isaacsim_launch_is_active())

    def test_external_isaac_sim_does_not_enable_legacy_collection_controls(self):
        import io

        sensors = {
            sensor: {"state": "active", "active": True}
            for sensor in ("camera_head", "camera_left", "camera_right", "camera_base")
        }
        response = io.BytesIO(
            json.dumps({"ready": True, "error": "", "sensors": sensors}).encode()
        )
        response.status = 200

        with patch("urllib.request.urlopen", return_value=response):
            self.window.btn_runtime_mode_sim.click()
            self.window._isaacsim_preflight_passed = True
            with patch.object(self.window, "_start_data_rate_monitor"):
                self.window._set_page(PAGE_DATA_COLLECTION)

        self.assertFalse(self.simulation_task_runners[1].starts)
        self.assertTrue(self.window.btn_single_entry_session_start.isEnabled())
        self.assertFalse(self.window.btn_data_collection_start.isEnabled())
        self.assertFalse(self.window.btn_simulation_start.isEnabled())

    def test_classic_sim_preflight_uses_the_shared_sensor_selection_and_runtime_schema(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_target_combo.setCurrentIndex(
            self.window.simulation_target_combo.findData("workstation-6000ada")
        )
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.isaacsim_runner.is_running = True

        self.window._on_simulation_data_preflight()

        _config, command = self.simulation_task_runners[1].starts[0]
        script = command.arguments[-1]
        self.assertIn("/cam_head/color/image", script)
        self.assertNotIn("/cam_left/color/image", script)
        self.assertNotIn("/cam_right/color/image", script)
        self.assertNotIn("/cam_base/color/image", script)
        self.assertNotIn("/fastlio2/lio_odom", script)
        self.assertIn("camera_head", script)
        self.assertIn("base64 --decode", script)
        self.assertIn(".cache/openflex_gui/", script)
        self.assertNotIn("arena", script.lower())

    def test_failed_simulation_preflight_does_not_arm_a_later_unrequested_recording(self):
        target_index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(target_index)
        self.window.btn_runtime_mode_simulation.click()
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)

        self.window._on_start_data_collection()
        self.assertFalse(self.window._simulation_record_start_pending)

        self.isaacsim_runner.is_running = True
        self.window._on_data_preflight()
        self.simulation_task_runners[1].finish(0)

        self.assertFalse(self.simulation_task_runners[2].starts)

    def test_failed_simulation_record_preflight_explains_live_pico_requirement(self):
        source = self.window.findChild(QComboBox, "simulationVrInputSource")
        source.setCurrentIndex(source.findData("external"))
        self.window._on_simulation_record_preflight_finished(8)

        status = self.window.data_collection_status.text()
        self.assertIn("查看下方日志", status)
        self.assertIn("左右 Pico 位姿", status)
        self.assertIn("双臂、头部、升降、底盘动作话题", status)
        self.assertIn("ROS PC IP Address", status)
        self.assertIn("UDP 5100", status)

    def test_simulation_vr_panel_has_no_static_setup_explanation_and_reports_status(self):
        self.assertEqual(self.window.simulation_vr_setup_hint.text(), "")
        self.assertTrue(self.window.simulation_vr_setup_hint.isHidden())

        self.window.btn_runtime_mode_simulation.click()
        self.assertEqual(self.window.simulation_rviz_status.text(), "未启动")
        self.isaacsim_runner.is_running = True
        self.window._refresh_simulation_task_buttons()
        self.simulation_task_runners[0].is_running = True
        self.window._refresh_simulation_task_buttons()

        self.assertEqual(
            self.window.simulation_vr_status.text(), "VR 运行中 · 等待头显"
        )

    def test_arena_vr_capture_controls_are_integrated_in_existing_simulation_panel(self):
        self.assertIsNotNone(self.window.findChild(QGroupBox, "arenaControlPanel"))
        self.assertIsNotNone(self.window.findChild(QLineEdit, "arenaRepoRoot"))
        self.assertIsNotNone(self.window.findChild(QPushButton, "arenaStartAllButton"))
        self.assertIsNotNone(self.window.findChild(QPushButton, "arenaStopAllButton"))
        self.assertIsNotNone(self.window.findChild(QGroupBox, "arenaCaptureCard"))
        self.assertIsNotNone(self.window.findChild(QPushButton, "arenaExportLeRobotButton"))
        self.assertEqual(len(self.arena_task_runners), 2)

    def test_arena_panel_defaults_to_integrated_sim_repository_directory(self):
        arena_root = Path(self.window.arena_repo_edit.text())
        self.assertEqual(arena_root.parts[-2:], ("MRS_ROBOT_sim", "arena_benchmark"))
        canonical_python = arena_root / ".venv" / "bin" / "python"
        legacy_python = arena_root.parents[1] / "MRS_ROBOT_arena" / ".venv" / "bin" / "python"
        expected_python = (
            canonical_python if canonical_python.exists()
            else legacy_python if legacy_python.exists()
            else canonical_python
        )
        self.assertEqual(
            Path(self.window.arena_python_edit.text()),
            expected_python,
        )

    def test_arena_collection_panel_selects_upstream_and_first_party_scene_tasks(self):
        from PySide6.QtWidgets import QComboBox

        scenes = self.window.findChild(QComboBox, "arenaSceneCombo")
        tasks = self.window.findChild(QComboBox, "arenaTaskCombo")

        self.assertIsNotNone(scenes)
        self.assertIsNotNone(tasks)
        self.assertEqual(scenes.count(), 54)
        self.assertGreaterEqual(scenes.findData("openflex_box_transport"), 0)
        self.assertEqual(
            scenes.findData("robolab/scenes/banana_bowl") >= 0,
            True,
        )

        scenes.setCurrentIndex(scenes.findData("robolab/scenes/banana_bowl"))

        self.assertEqual(
            [tasks.itemData(index) for index in range(tasks.count())],
            ["", "robolab/tasks/banana_in_bowl"],
        )
        self.assertTrue(
            self.window.arena_control_panel.selected_scene_yaml_path.endswith(
                "robolab/scenes/banana_bowl.yaml"
            )
        )

        tasks.setCurrentIndex(tasks.findData("robolab/tasks/banana_in_bowl"))
        self.assertIsNone(self.window.arena_control_panel.selected_scene_yaml_path)

    def test_arena_panel_is_a_launchable_capture_backend(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()

        panel = self.window.arena_control_panel
        self.assertFalse(panel.configuration_panel.isHidden())
        self.assertFalse(panel.selection_panel.isHidden())
        self.assertFalse(panel.launch_panel.isHidden())
        self.assertTrue(panel.start_all_button.isEnabled())
        self.assertFalse(self.window.btn_single_entry_session_start.isHidden())

    def test_arena_capture_page_uses_hdf5_controls_instead_of_the_lerobot_form(self):
        page = self.window.page_stack.widget(PAGE_DATA_COLLECTION).widget()
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window._set_page(PAGE_DATA_COLLECTION)

        self.assertIsNone(page.findChild(QComboBox, "simulationDataBackend"))
        self.assertIsNone(page.findChild(QPushButton, "arenaStartAllButton"))
        self.assertFalse(self.window.arena_capture_card.isHidden())
        self.assertTrue(self.window.arena_debug_tools_toggle.isHidden())
        self.assertIsNotNone(page.findChild(QPushButton, "arenaCaptureStartButton"))
        self.assertTrue(self.window.data_config_card.isHidden())
        self.assertFalse(self.window.arena_capture_start_button.isEnabled())

    def test_arena_capture_commands_use_only_the_versioned_loopback_api(self):
        response = FakeHttpResponse(202, b'{"accepted":true}')
        with patch(
            "openflex_gui.main_window.urllib.request.urlopen", return_value=response
        ) as urlopen:
            self.window._on_arena_capture_start()

        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "http://127.0.0.1:24105/api/v1/recording/start",
        )
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, b"{}")

    def test_arena_capture_status_drives_recording_controls_and_saved_hdf5_path(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window.arena_kit_runner.is_running = True
        with tempfile.TemporaryDirectory() as directory:
            episode = Path(directory) / "episode.hdf5"
            episode.write_bytes(b"HDF5 fixture")
            payload = {
                "api_version": 1,
                "ready": True,
                "recording": True,
                "steps": 7,
                "last_saved_path": str(episode),
                "message": "正在采集",
            }
            response = FakeHttpResponse(200, json.dumps(payload).encode("utf-8"))
            with patch(
                "openflex_gui.main_window.urllib.request.urlopen",
                return_value=response,
            ) as urlopen:
                self.window._refresh_arena_capture_status()

            self.assertTrue(self.window.arena_capture_save_button.isEnabled())
            self.assertTrue(self.window.arena_capture_discard_button.isEnabled())
            self.assertFalse(self.window.arena_capture_start_button.isEnabled())
            self.assertEqual(self.window.arena_last_episode_path.text(), str(episode))
            self.assertEqual(
                urlopen.call_args.args[0].full_url,
                "http://127.0.0.1:24105/api/v1/status",
            )

    def test_remote_arena_capture_accepts_only_hdf5_paths_under_the_configured_root(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window.simulation_target_combo.setCurrentIndex(
            self.window.simulation_target_combo.findData("workstation-6000ada")
        )
        profile = self.window.simulation_targets["workstation-6000ada"]
        profile.update({
            "arena_hdf5_root": "/data/arena/hdf5",
            "arena_repo_root": "/home/robot/MRS_ROBOT_sim/arena_benchmark",
            "arena_python_path": "/home/robot/.venv/arena/bin/python",
        })
        self.window.arena_kit_runner.is_running = True
        payload = {
            "api_version": 1, "ready": True, "recording": False, "steps": 0,
            "last_saved_path": "/data/arena/hdf5/episode_01.hdf5",
            "message": "已保存",
        }
        with patch(
            "openflex_gui.main_window.urllib.request.urlopen",
            return_value=FakeHttpResponse(200, json.dumps(payload).encode()),
        ):
            self.window._refresh_arena_capture_status()

        self.assertTrue(self.window.arena_export_button.isEnabled())
        self.assertTrue(
            self.window._arena_hdf5_path_is_valid("/data/arena/hdf5/episode_01.hdf5")
        )
        self.assertFalse(
            self.window._arena_hdf5_path_is_valid("/tmp/episode_01.hdf5")
        )

    def test_arena_selection_change_confirms_then_restarts_with_the_new_configuration(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        panel = self.window.arena_control_panel
        original = self.window._arena_capture_current_selection()
        self.window._arena_running_selection = original
        self.window.arena_kit_runner.is_running = True
        alternate = next(
            index
            for index in range(panel.scene_combo.count())
            if panel.scene_combo.itemData(index) != original["scene"]
        )
        panel.scene_combo.blockSignals(True)
        panel.scene_combo.setCurrentIndex(alternate)
        panel.scene_combo.blockSignals(False)

        with (
            patch(
                "openflex_gui.main_window.QMessageBox.question",
                return_value=QMessageBox.Yes,
            ),
            patch.object(self.window.arena_runtime_controller, "stop_all") as stop_all,
        ):
            self.window._on_arena_scene_task_changed()

        self.assertTrue(self.window._arena_restart_pending)
        stop_all.assert_called_once_with()
        self.window.arena_kit_runner.is_running = False
        with patch.object(
            self.window.arena_runtime_controller, "start_all"
        ) as start_all:
            self.window._restart_arena_after_configuration_change()

        self.assertFalse(self.window._arena_restart_pending)
        start_all.assert_called_once()
        self.assertTrue(start_all.call_args.kwargs["synthetic_vr"])
        self.assertFalse(start_all.call_args.kwargs["enable_vr_udp"])

    def test_arena_lerobot_export_is_wired_to_the_training_dataset_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "episode.hdf5"
            source.write_bytes(b"HDF5 fixture")
            destination = Path(directory) / "openflex" / "arena_demo"
            (destination / "meta").mkdir(parents=True)
            (destination / "meta" / "info.json").write_text("{}", encoding="utf-8")
            self.window.simulation_targets["local"]["lerobot_python"] = sys.executable
            self.window._arena_capture_status["last_saved_path"] = str(source)
            self.window.arena_export_repo_id_edit.setText("openflex/arena_demo")
            self.window._arena_export_destination = destination
            self.window._arena_export_repo_id = "openflex/arena_demo"

            self.window._on_arena_export_finished(0)

        self.assertEqual(self.window.training_dataset_edit.text(), str(destination.resolve()))
        self.assertEqual(self.window.training_repo_id_edit.text(), "openflex/arena_demo")
        self.assertFalse(self.window.training_dataset_remote_check.isChecked())
        self.assertIn("已填入", self.window.arena_export_status.text())

    def test_remote_arena_export_runs_on_the_selected_machine_and_marks_training_path_remote(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window.simulation_target_combo.setCurrentIndex(
            self.window.simulation_target_combo.findData("workstation-6000ada")
        )
        profile = self.window.simulation_targets["workstation-6000ada"]
        profile.update({
            "arena_repo_root": "/home/robot/MRS_ROBOT_sim/arena_benchmark",
            "arena_python_path": "/home/robot/.venv/arena/bin/python",
            "arena_hdf5_root": "/data/arena/hdf5",
            "lerobot_python": "/home/robot/.venv/lerobot/bin/python",
            "dataset_root": "/data/lerobot",
        })
        self.window.sim_dataset_root_edit.setText("/data/lerobot")
        source = "/data/arena/hdf5/episode_01.hdf5"
        self.window._arena_capture_status["last_saved_path"] = source
        self.window.arena_export_repo_id_edit.setText("openflex/arena_demo")
        command = SimpleNamespace(program="ssh", arguments=[])
        with patch.object(
            main_window_module.ArenaDatasetExportCommandBuilder,
            "build_remote", return_value=command,
        ) as build_remote, patch.object(
            self.window.arena_export_runner, "start_remote"
        ) as start_remote:
            self.window._on_arena_export_lerobot()

        build_remote.assert_called_once()
        start_remote.assert_called_once_with(command)
        self.window._arena_export_destination = "/data/lerobot/openflex/arena_demo"
        self.window._arena_export_repo_id = "openflex/arena_demo"
        self.window._arena_export_is_remote = True
        self.window._on_arena_export_finished(0)

        self.assertTrue(self.window.training_dataset_remote_check.isChecked())
        self.assertEqual(
            self.window.training_dataset_edit.text(),
            "/data/lerobot/openflex/arena_demo",
        )
        self.assertEqual(self.window._selected_training_server()["host"], profile["host"])

    def test_arena_task_selection_does_not_overwrite_the_shared_lerobot_task_field(self):
        self.window.btn_runtime_mode_sim.click()
        original_task = self.window.edit_data_task.text()
        scenes = self.window.findChild(QComboBox, "arenaSceneCombo")
        tasks = self.window.findChild(QComboBox, "arenaTaskCombo")
        scenes.setCurrentIndex(scenes.findData("robolab/scenes/banana_bowl"))
        tasks.setCurrentIndex(tasks.findData("robolab/tasks/banana_in_bowl"))

        self.assertEqual(self.window.edit_data_task.text(), original_task)

    def test_arena_panel_migrates_saved_legacy_repository_path(self):
        self.settings.setValue("arena/repo_root", "/old/MRS_ROBOT_arena")
        self.settings.remove(main_window_module.SIMULATION_PROFILE_MIGRATION_KEY)
        self.window.close()
        with patch.object(MainWindow, "_refresh_can_ui_state", lambda _window: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=lambda path: FakeMotorManagerAdapter(path),
                deployment_runner_factory=lambda builder: FakeDeploymentRunner(builder),
                training_process_factory=FakeTrainingProcess,
                isaacsim_runner_factory=FakeIsaacSimRunner,
                simulation_task_runner_factory=FakeSimulationTaskRunner,
                arena_task_runner_factory=FakeSimulationTaskRunner,
                simulation_profile_directory=self.profile_dir,
            )
        arena_root = Path(self.window.arena_repo_edit.text())
        self.assertEqual(arena_root.parts[-2:], ("MRS_ROBOT_sim", "arena_benchmark"))
        saved_local = yaml.safe_load(
            self.window.simulation_profile_store.path_for("local").read_text(encoding="utf-8")
        )
        self.assertEqual(Path(saved_local["arena_repo_root"]), arena_root.parent)
        self.assertFalse(self.settings.contains("arena/repo_root"))
        self.assertTrue(self.settings.value(
            main_window_module.SIMULATION_PROFILE_MIGRATION_KEY, type=bool
        ))

    def test_simulation_start_page_exposes_only_the_unified_worker_entry(self):
        self.window.btn_runtime_mode_sim.click()

        self.assertEqual(self.window.control_page_title.text(), "仿真配置")
        self.assertTrue(
            not self.window.findChild(QGroupBox, "simulationBackendSelector").isHidden()
        )
        self.assertTrue(self.window.simulation_launch_card.isHidden())
        self.assertTrue(self.window.arena_control_panel.isHidden())
        self.assertEqual(self.window.btn_single_entry_session_start.text(), "启动采集环境")
        self.assertIn("Isaac Lab 单入口", self.window.control_page_subtitle.text())
        self.assertIn("真机控制在仿真模式下锁定", self.window.control_page_subtitle.text())

    def test_arena_start_button_launches_the_selected_capture_kit(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window.arena_python_edit.setText(sys.executable)
        self.window.simulation_target_combo.setCurrentIndex(
            self.window.simulation_target_combo.findData("local")
        )
        self.window.arena_capture_vr_input_combo.setCurrentIndex(
            self.window.arena_capture_vr_input_combo.findData("external")
        )
        self.window.btn_arena_start_all.click()

        self.assertEqual(self.window.runtime_mode, "sim")
        arena_runner, bridge_runner = self.arena_task_runners
        self.assertEqual(len(arena_runner.starts), 1)
        self.assertIn("--task-id openflex_dual_arm_box_transport", arena_runner.starts[0][1].arguments[-1])
        self.assertTrue(self.window.data_config_card.isHidden())
        self.assertFalse(self.window.arena_capture_card.isHidden())

    def test_arena_remote_configuration_is_a_capture_start_path(self):
        self.window.btn_arena_start_all.click()
        self.assertFalse(any(runner.starts for runner in self.arena_task_runners))

        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        self.window.arena_python_edit.setText(sys.executable)
        self.window.simulation_target_combo.setCurrentIndex(
            self.window.simulation_target_combo.findData("workstation-6000ada")
        )
        self.assertTrue(self.window.simulation_control_panel.isHidden())
        self.assertFalse(self.window.arena_control_panel.configuration_panel.isHidden())
        self.assertTrue(self.window.arena_control_panel.runtime_panel.isHidden())
        self.assertFalse(self.window.btn_arena_start_all.isEnabled())

        remote_profile = self.window.simulation_targets["workstation-6000ada"]
        remote_profile.update({
            "arena_repo_root": "/home/robot/MRS_ROBOT_sim/arena_benchmark",
            "arena_python_path": "/home/robot/MRS_ROBOT_sim/arena_benchmark/.venv/bin/python",
            "arena_client_address": "192.168.10.20",
            "arena_hdf5_root": "/data/arena/hdf5",
        })
        self.window.arena_repo_edit.setText(remote_profile["arena_repo_root"])
        self.window.arena_python_edit.setText(remote_profile["arena_python_path"])
        self.window.btn_arena_start_all.click()
        self.assertEqual(self.arena_task_runners[0].starts, [])
        self.assertEqual(self.arena_task_runners[1].starts, [])

    def test_arena_processes_must_stop_before_switching_to_real_robot_mode(self):
        self.window.btn_runtime_mode_sim.click()
        self.arena_task_runners[0].is_running = True

        with patch("openflex_gui.main_window.QMessageBox.warning") as warning:
            self.window.btn_runtime_mode_real.click()

        self.assertEqual(self.window.runtime_mode, "sim")
        self.assertTrue(self.window.btn_runtime_mode_sim.isChecked())
        warning.assert_called_once()

    def test_vr_log_surfaces_private_lan_ip_and_filters_tailscale_and_container_ips(self):
        self.window._on_simulation_control_output("  192.168.3.")
        self.window._on_simulation_control_output("102/24 dev eno1" + chr(10))
        self.window._on_simulation_control_output("  100.100.2.30/32 dev tailscale0" + chr(10))
        self.window._on_simulation_control_output("  172.17.0.1/16 dev docker0" + chr(10))

        self.assertEqual(
            self.window.simulation_vr_setup_hint.text(),
            "VR 地址：192.168.3.102 · UDP 5100",
        )
        self.assertNotIn(
            "100.100.2.30", self.window.simulation_vr_setup_hint.text()
        )
        self.assertNotIn(
            "172.17.0.1", self.window.simulation_vr_setup_hint.text()
        )

    def test_legacy_simulation_preflight_and_launch_buttons_are_disabled(self):
        self.window.btn_runtime_mode_simulation.click()
        for field, value in (
            (self.window.sim_ros_setup_edit, "/opt/ros/humble/setup.bash"),
            (self.window.sim_underlay_edit, "/home/test/openflex_ws/install/setup.bash"),
            (self.window.sim_repo_edit, "/home/test/MRS_ROBOT_sim"),
            (self.window.sim_isaac_edit, "/home/test/isaacsim-6.0"),
        ):
            field.setText(value)

        self.assertFalse(self.window.btn_simulation_start.isEnabled())
        self.window.btn_simulation_preflight.click()

        self.assertEqual(self.isaacsim_runner.checks, [])
        self.assertEqual(self.isaacsim_runner.starts, [])
        self.assertTrue(self.window.btn_single_entry_session_start.isEnabled())
        self.window.btn_simulation_start.click()
        self.assertEqual(self.isaacsim_runner.starts, [])

    def test_machine_environment_paths_are_only_available_in_machine_configuration(self):
        configuration_page = self.window.page_stack.widget(PAGE_SIMULATION_CONFIG)
        collection_page = self.window.page_stack.widget(PAGE_DATA_COLLECTION)
        dialog = self.window.simulation_machine_config_dialog

        for object_name in (
            "simulationHost", "simulationUser", "simulationKeyPath",
            "simulationRosSetup", "simulationIsaacRos2UtilsSetup",
            "simulationUnderlaySetup",
            "simulationRepoRoot", "simulationIsaacPath",
            "simulationVlaWorkspace", "simulationLeRobotPython",
            "simulationLeRobotPythonpath",
            "simulationDisplay",
        ):
            with self.subTest(field=object_name):
                field = dialog.findChild(QLineEdit, object_name)
                self.assertIsNotNone(field)
                self.assertFalse(configuration_page.isAncestorOf(field))

        self.assertTrue(configuration_page.isAncestorOf(self.window.simulation_target_combo))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_machine_config))
        self.assertTrue(configuration_page.isAncestorOf(self.window.btn_simulation_preflight))
        self.assertFalse(configuration_page.isAncestorOf(self.window.sim_dataset_root_edit))
        self.assertTrue(collection_page.isAncestorOf(self.window.sim_dataset_root_edit))
        self.window.btn_runtime_mode_simulation.click()
        self.assertFalse(self.window.sim_dataset_root_edit.isHidden())
        self.assertIsNone(configuration_page.findChild(QLineEdit, "simulationRosSetup"))

    def test_machine_configuration_save_updates_yaml_and_requires_a_fresh_connection(self):
        self.window.btn_runtime_mode_simulation.click()
        dialog = self.window.simulation_machine_config_dialog
        profile = dict(self.window.simulation_targets["local"])
        profile["isaac_lab_python"] = sys.executable
        profile["episode_root"] = str(self.settings_dir.name)
        self.window.simulation_targets["local"] = profile
        dialog.set_profile(profile)

        def accept_with_changed_path():
            dialog.isaac_lab_python_edit.setText("/opt/isaaclab-custom/bin/python")
            dialog.episode_root_edit.setText("/data/mrs-episodes")
            dialog.lerobot_pythonpath_edit.setText(
                "/home/test/openflex_ws/.cache/lerobot_runtime_py310/site-packages"
            )
            return QDialog.Accepted

        with patch.object(dialog, "exec", side_effect=accept_with_changed_path):
            self.window.btn_simulation_machine_config.click()

        profile_path = self.window.simulation_profile_store.path_for("local")
        saved_profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_profile["isaac_lab_python"], "/opt/isaaclab-custom/bin/python")
        self.assertEqual(saved_profile["episode_root"], "/data/mrs-episodes")
        self.assertEqual(
            saved_profile["lerobot_pythonpath"],
            "/home/test/openflex_ws/.cache/lerobot_runtime_py310/site-packages",
        )
        self.assertFalse(self.window.btn_simulation_start.isEnabled())
        self.assertFalse(self.window.btn_simulation_rviz_start.isEnabled())
        self.assertIn("重新连接", self.window.simulation_connection_status.text())
        self.assertTrue(self.window.btn_single_entry_session_start.isEnabled())
        self.window.btn_single_entry_session_start.click()
        self.assertEqual(len(self.isaaclab_runners[0].starts), 1)
        command = self.isaaclab_runners[0].starts[0][1]
        config_json = command.arguments[command.arguments.index("--config-json") + 1]
        self.assertEqual(json.loads(config_json)["isaac_lab_python"], "/opt/isaaclab-custom/bin/python")

    def test_canceled_machine_configuration_does_not_change_runtime_environment(self):
        original_path = self.window.sim_isaac_edit.text()
        dialog = self.window.simulation_machine_config_dialog

        def reject_after_editing():
            dialog.isaac_edit.setText("/discarded/isaac")
            return QDialog.Rejected

        with patch.object(dialog, "exec", side_effect=reject_after_editing):
            self.window.btn_simulation_machine_config.click()

        self.assertEqual(self.window.sim_isaac_edit.text(), original_path)
        saved_profile = yaml.safe_load(
            self.window.simulation_profile_store.path_for("local").read_text(encoding="utf-8")
        )
        self.assertEqual(saved_profile["isaac_path"], original_path)

    def test_6000_profile_uses_the_split_ros_workspace_and_asset_repository_defaults(self):
        index = self.window.simulation_target_combo.findData("workstation-6000ada")
        self.window.simulation_target_combo.setCurrentIndex(index)

        self.assertEqual(
            self.window.sim_underlay_edit.text(),
            "/home/1024201092WYH/Robot/openflex_ws/install/setup.bash",
        )
        self.assertEqual(
            self.window.sim_repo_edit.text(),
            "/home/1024201092WYH/Robot/isaacsim_robot",
        )

    def test_machine_yaml_is_the_authority_for_local_paths(self):
        profile = dict(self.window.simulation_targets["local"])
        profile.update({
            "repo_root": "/custom/sim-repository",
            "isaac_path": "/custom/isaac-runtime",
        })
        self.window.simulation_profile_store.save(profile)
        self.window.simulation_targets = self.window.simulation_profile_store.load()
        self.window._load_simulation_profile("local")

        self.assertEqual(self.window.sim_repo_edit.text(), "/custom/sim-repository")
        self.assertEqual(self.window.sim_isaac_edit.text(), "/custom/isaac-runtime")

    def test_legacy_machine_paths_migrate_once_into_the_machine_yaml(self):
        self.settings.remove(main_window_module.SIMULATION_PROFILE_MIGRATION_KEY)
        self.settings.setValue(
            "simulation/profiles/local",
            json.dumps({
                "ros_setup": "/custom/ros/setup.bash",
                "repo_root": "/custom/robot-sim",
                "isaac_path": "/custom/isaac",
            }),
        )
        self.window.close()
        with patch.object(MainWindow, "_refresh_can_ui_state", lambda _window: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=lambda path: FakeMotorManagerAdapter(path),
                deployment_runner_factory=lambda builder: FakeDeploymentRunner(builder),
                training_process_factory=FakeTrainingProcess,
                simulation_profile_directory=self.profile_dir,
            )

        saved_local = yaml.safe_load(
            self.window.simulation_profile_store.path_for("local").read_text(encoding="utf-8")
        )
        self.assertEqual(saved_local["ros_setup"], "/custom/ros/setup.bash")
        self.assertEqual(saved_local["repo_root"], "/custom/robot-sim")
        self.assertEqual(saved_local["isaac_path"], "/custom/isaac")
        migrated_settings = json.loads(self.settings.value("simulation/profiles/local"))
        self.assertNotIn("isaac_path", migrated_settings)
        self.assertTrue(self.settings.value(
            main_window_module.SIMULATION_PROFILE_MIGRATION_KEY, type=bool
        ))

    def test_local_isaacsim_default_uses_installed_6_runtime_not_legacy_shim(self):
        runtime = Path(self.window.simulation_targets['local']['isaac_path'])

        self.assertTrue((runtime / 'python.sh').is_file())
        self.assertEqual(runtime.name, 'runtime')

    def test_display_path_stays_in_machine_config_without_page_explanation(self):
        options = self.window.findChild(QGroupBox, "simulationOptionsCard")
        labels = [label.text() for label in options.findChildren(QLabel)]

        self.assertFalse(any("DISPLAY" in text for text in labels))
        machine_dialog_labels = [
            label.text()
            for label in self.window.simulation_machine_config_dialog.findChildren(QLabel)
        ]
        self.assertTrue(any("DISPLAY" in text for text in machine_dialog_labels))
        self.assertFalse(any(
            "无窗口" in label.text() and "DISPLAY" in label.text()
            for label in self.window.findChildren(QLabel)
        ))

    def test_cannot_switch_to_real_mode_while_simulation_launch_is_running(self):
        self.window.btn_runtime_mode_simulation.click()
        self.isaacsim_runner.is_running = True

        with patch("openflex_gui.main_window.QMessageBox.warning") as warning:
            self.window.btn_runtime_mode_real.click()

        self.assertEqual(self.window.runtime_mode, "sim")
        warning.assert_called_once()

    def test_runtime_mode_cannot_switch_while_real_robot_process_is_running(self):
        process = FakeTrainingProcess()
        process.start("robot-bringup", [])
        self.window._proc_bringup = process

        with patch("openflex_gui.main_window.QMessageBox.warning") as warning:
            self.window.btn_runtime_mode_simulation.click()

        self.assertEqual(self.window.runtime_mode, "real")
        self.assertTrue(self.window.btn_runtime_mode_real.isChecked())
        self.assertTrue(self.window.page_stack.widget(PAGE_CONTROL).isEnabled())
        warning.assert_called_once()

    def test_runtime_mode_cannot_switch_during_can_configuration(self):
        self.window.dot_can.set_state("running")
        self.window.btn_enable_can.setEnabled(False)
        self.window.btn_disable_can.setEnabled(False)

        with patch("openflex_gui.main_window.QMessageBox.warning") as warning:
            self.window.btn_runtime_mode_simulation.click()

        self.assertEqual(self.window.runtime_mode, "real")
        self.assertTrue(self.window.btn_runtime_mode_real.isChecked())
        self.assertIn("CAN 配置仍在执行", warning.call_args.args[2])

    def test_saved_simulation_mode_is_restored_on_next_start(self):
        self.settings.setValue("runtime/mode", "simulation")
        self.window.close()
        with patch.object(MainWindow, "_refresh_can_ui_state", lambda _window: None):
            self.window = MainWindow(
                settings=self.settings,
                motor_adapter_factory=lambda manager_dir: FakeMotorManagerAdapter(manager_dir),
                deployment_runner_factory=lambda builder: FakeDeploymentRunner(builder),
                training_process_factory=FakeTrainingProcess,
                simulation_profile_directory=self.profile_dir,
            )

        self.assertEqual(self.window.runtime_mode, "sim")
        self.assertTrue(self.window.btn_runtime_mode_simulation.isChecked())
        self.assertTrue(self.window.page_stack.widget(PAGE_CONTROL).isEnabled())
        self.assertTrue(self.window.page_stack.widget(PAGE_SENSORS).isEnabled())
        self.assertFalse(self.window.sensor_content_container.isHidden())

    def test_runtime_mode_switcher_fits_the_minimum_window_width(self):
        self.window.resize(1024, 700)
        self.window.show()
        self.app.processEvents()

        topbar = self.window.findChild(QFrame, "topBar")
        title = self.window.findChild(QLabel, "appTitle")
        mode_label = self.window.findChild(QLabel, "runtimeModeLabel")
        health = self.window.findChild(QLabel, "healthStatus")
        avatar = self.window.findChild(QLabel, "avatar")

        self.assertLessEqual(
            title.geometry().right(), self.window.runtime_mode_selector.geometry().left()
        )
        self.assertLessEqual(
            self.window.runtime_mode_status.geometry().right(),
            health.geometry().left(),
        )
        self.assertLessEqual(avatar.geometry().right(), topbar.width() - 8)

    def test_inference_page_matches_collection_workflow_without_fake_runtime_support(self):
        page = self.window.findChild(QWidget, "inferencePage")
        self.assertIsNotNone(page)
        self.assertIsInstance(page.layout(), QVBoxLayout)
        expected_cards = {
            "inferenceModelCard",
            "inferenceTaskCard",
            "inferenceSensorsCard",
            "inferenceRuntimeCard",
        }
        for card_name in expected_cards:
            card = self.window.findChild(QWidget, card_name)
            self.assertIsNotNone(card, card_name)
            self.assertTrue(card.property("workflowCard"), card_name)
        content = self.window.findChild(QWidget, "inferenceContent")
        self.assertIsNotNone(content)
        self.assertIsInstance(content.layout(), QVBoxLayout)
        self.assertIsNone(self.window.findChild(QFrame, "inferenceActionBar"))
        self.assertIsInstance(self.window.inference_runtime_card.parentWidget(), QWidget)
        self.assertEqual(
            [content.layout().itemAt(index).widget().objectName()
             for index in range(content.layout().count())
             if content.layout().itemAt(index).widget() is not None],
            ["inferenceModelCard", "inferenceTaskCard", "arenaInferenceCard",
             "inferenceSensorsCard", "inferenceRuntimeCard", "inferenceLogCard"],
        )
        self.assertEqual(
            set(self.window.inference_sensor_condition_labels),
            {"model", "wholebody", "camera", "tactile", "radar", "localization"},
        )
        self.assertIsInstance(self.window.inference_sensor_check_grid, QGridLayout)
        self.assertEqual(self.window.inference_sensor_check_grid.columnCount(), 2)
        self.assertIsNone(self.window.findChild(QPushButton, "inferenceSensorPrepareButton"))
        self.assertIsNone(self.window.findChild(QPushButton, "inferenceSensorCloseButton"))
        runtime_controls = self.window.inference_runtime_card.findChildren(
            QPushButton, "inferenceStartButton"
        )
        self.assertEqual(len(runtime_controls), 1)
        runtime_layout = self.window.inference_runtime_card.layout()
        self.assertEqual(
            runtime_layout.itemAt(runtime_layout.count() - 1).layout(),
            self.window.inference_controls_layout,
        )
        self.assertLess(
            runtime_layout.indexOf(self.window.inference_saved_count),
            runtime_layout.indexOf(self.window.inference_controls_layout),
        )
        task_grid = self.window.inference_task_card.layout().itemAt(1).layout()
        for widget in (
            self.window.inference_device_combo,
            self.window.inference_episodes_spin,
            self.window.inference_episode_time_spin,
            self.window.inference_fps_spin,
        ):
            self.assertEqual(task_grid.getItemPosition(task_grid.indexOf(widget))[0], 6)
        self.assertEqual(
            task_grid.getItemPosition(task_grid.indexOf(self.window.inference_topology_combo))[3],
            7,
        )
        self.assertEqual(
            task_grid.getItemPosition(task_grid.indexOf(self.window.inference_task_edit))[3],
            4,
        )
        self.assertTrue(self.window.findChild(QFrame, "inferenceLogCard").property("standardLogPanel"))

        topology = self.window.findChild(QComboBox, "inferenceTopologyCombo")
        self.assertIsNotNone(topology)
        self.window.btn_runtime_mode_simulation.click()
        self.assertEqual(
            [topology.itemData(index) for index in range(topology.count())],
            ["sync_local", "async_local", "async_remote"],
        )
        self.assertIn("本机异步", topology.itemText(1))
        self.assertIn("远程异步", topology.itemText(2))
        self.assertFalse(topology.view().isRowHidden(1))
        self.assertFalse(topology.view().isRowHidden(2))
        self.assertIsNotNone(self.window.findChild(QLineEdit, "inferenceModelPath"))
        self.assertIsNotNone(self.window.findChild(QLabel, "inferenceDetectedModel"))
        host = self.window.findChild(QLineEdit, "inferenceServerHost")
        topology.setCurrentIndex(1)
        self.assertTrue(host.isHidden())
        topology.setCurrentIndex(2)
        self.assertTrue(host.isHidden())

        self.assertEqual(len(self.window.findChildren(QGroupBox, "inferencePreflightCard")), 0)
        inference_log_panel = self.window.findChild(QFrame, "inferenceLogCard")
        inference_log_title = next(
            label for label in inference_log_panel.findChildren(QLabel)
            if label.property("standardLogTitle")
        )
        self.assertEqual(inference_log_title.text(), "推理日志")
        status = self.window.findChild(QLabel, "inferenceRuntimeStatus")
        self.assertIn("仿真模式", status.text())
        self.assertFalse(self.window.inference_start_button.isEnabled())
        for name in ("inferenceStartButton", "inferenceStopButton"):
            button = self.window.findChild(QPushButton, name)
            self.assertIsNotNone(button)
            self.assertFalse(button.isEnabled())

    def test_all_page_logs_share_one_panel_style_and_clear_behavior(self):
        log_panels = (
            ("runtimeLog", "runtimeLogCard"),
            ("dataCollectionLog", "dataLogCard"),
            ("dataManagementLog", "dataManagementLogCard"),
            ("trainingLog", "trainingLogCard"),
            ("inferenceLog", "inferenceLogCard"),
            ("sensorLog", "sensorLogCard"),
            ("deploymentLog", "deploymentLogCard"),
            ("motorManagerLog", "motorDiagnosticLogCard"),
            ("simulationConfigurationLog", "simulationConfigurationLogCard"),
            ("sceneTaskLog", "sceneTaskLogCard"),
            ("simulationLog", "simulationLogCard"),
        )
        for log_name, panel_name in log_panels:
            with self.subTest(log=log_name):
                log = self.window.findChild(QTextEdit, log_name)
                panel = self.window.findChild(QFrame, panel_name)
                self.assertIsNotNone(log)
                self.assertIsNotNone(panel)
                self.assertTrue(log.property("standardLogView"))
                self.assertTrue(panel.property("standardLogPanel"))
                self.assertTrue(log.isReadOnly())
                self.assertEqual(log.minimumHeight(), 180)
                self.assertEqual(log.document().maximumBlockCount(), 4000)
                self.assertEqual(log.font().pointSize(), 12)
                self.assertEqual(log.font().family(), "Monospace")
                self.assertEqual(
                    log.palette().color(QPalette.ColorRole.Text).name(),
                    "#e4edf8",
                )
                self.assertEqual(
                    log.palette().color(QPalette.ColorRole.PlaceholderText).name(),
                    "#a9b8cc",
                )
                title = next(
                    label for label in panel.findChildren(QLabel)
                    if label.property("standardLogTitle")
                )
                self.assertEqual(
                    title.palette().color(QPalette.ColorRole.WindowText).name(),
                    "#f2f6fb",
                )
                clear_buttons = [
                    button for button in panel.findChildren(QPushButton)
                    if button.property("standardLogClear")
                ]
                self.assertEqual(len(clear_buttons), 1)
                log.append("clear behavior check")
                clear_buttons[0].click()
                self.assertEqual(log.toPlainText(), "")

    def test_training_center_requires_connection_before_actions(self):
        self.window._set_page(PAGE_TRAINING)
        self.assertEqual(self.window.training_server_combo.currentText(), "本机")
        self.assertFalse(self.window.btn_training_start.isEnabled())
        self.window._connect_training_server()
        process = self.training_processes[-1]
        self.assertFalse(self.window._training_connected)
        self.assertEqual(process.program, "/usr/bin/setsid")
        self.assertEqual(process.arguments[0], "/bin/bash")
        process.finished.emit(0, QProcess.NormalExit)
        self.assertTrue(self.window._training_connected)
        self.assertTrue(self.window.btn_training_start.isEnabled())
        self.assertIn("环境就绪：本机", self.window.training_connection_status.text())

    def test_training_start_never_reports_placeholder_as_action(self):
        self.window._training_connected = True
        self.window._set_training_controls_enabled(True)
        self.window.btn_training_start.click()

        log = self.window.training_log.toPlainText()
        self.assertNotIn("具体任务执行器将在下一步接入", log)
        self.assertIn("数据集", log)

    def test_training_start_launches_lerobot_with_configured_values(self):
        dataset = Path(self.settings_dir.name) / "lerobot_data"
        (dataset / "meta").mkdir(parents=True)
        (dataset / "meta" / "info.json").write_text('{"codebase_version":"v2.1"}', encoding="utf-8")
        self.window.training_dataset_edit.setText(str(dataset))
        self.window.training_repo_id_edit.setText("openflex/pick_cube")
        self.window.training_steps_spin.setValue(1200)
        self.window.training_batch_spin.setValue(4)
        self.window._training_connected = True

        self.window._start_training()

        process = self.training_processes[-1]
        self.assertEqual(process.program, "/usr/bin/setsid")
        self.assertIn("--policy.type=act", process.arguments[-1])
        self.assertIn("--steps=1200", process.arguments[-1])
        self.assertIn("--batch_size=4", process.arguments[-1])
        self.assertFalse(self.window.training_progress.isHidden())
        process.finished.emit(0, QProcess.NormalExit)
        self.assertTrue(self.window.training_progress.isHidden())
        self.assertIn("[训练] 完成。", self.window.training_log.toPlainText())

    def test_remote_training_pipeline_connects_uploads_stops_and_downloads(self):
        dataset = Path(self.settings_dir.name) / "pick_cube"
        (dataset / "meta").mkdir(parents=True)
        (dataset / "meta" / "info.json").write_text(
            '{"codebase_version":"v2.1"}', encoding="utf-8"
        )
        self.window.training_dataset_edit.setText(str(dataset))
        self.window.training_repo_id_edit.setText("openflex/pick_cube")
        self.window._training_servers = [{
            "name": "gpu", "host": "10.0.0.8", "user": "trainer", "port": 2222,
            "remote_root": "/srv/lerobot", "environment": "lerobot-act",
        }]
        self.window._refresh_training_server_combo()
        self.window.training_server_combo.setCurrentIndex(1)

        self.window.btn_training_connect.click()
        check = self.training_processes[-1]
        self.assertEqual(check.arguments[0], "ssh")
        check.finished.emit(0, QProcess.NormalExit)
        self.assertTrue(self.window.btn_training_upload.isEnabled())

        self.window.btn_training_upload.click()
        upload = self.training_processes[-1]
        self.assertEqual(upload.arguments[0], "rsync")
        self.assertIn(
            "trainer@10.0.0.8:/srv/lerobot/openflex/pick_cube/", upload.arguments
        )
        upload.finished.emit(0, QProcess.NormalExit)

        self.window.btn_training_start.click()
        training = self.training_processes[-1]
        self.assertEqual(training.arguments[0], "ssh")
        self.assertIn("/srv/lerobot/openflex/pick_cube/meta/info.json", training.arguments[-1])
        self.assertIn("--policy.type=act", training.arguments[-1])
        self.assertTrue(self.window.btn_training_stop.isEnabled())
        self.window.btn_training_stop.click()
        self.assertEqual(training.writes, [b"\x03"])
        training.finished.emit(255, QProcess.NormalExit)
        self.assertIn("[训练] 已停止。", self.window.training_log.toPlainText())

        with patch(
            "openflex_gui.main_window.QFileDialog.getExistingDirectory",
            return_value=self.settings_dir.name,
        ):
            self.window.btn_training_download.click()
        download = self.training_processes[-1]
        self.assertEqual(download.arguments[0], "rsync")
        self.assertIn(
            "trainer@10.0.0.8:/srv/lerobot/outputs/pick_cube_act/",
            download.arguments,
        )
        download.finished.emit(0, QProcess.NormalExit)
        self.assertIsNone(self.window._training_process)

    def test_stale_server_check_cannot_connect_new_selection(self):
        self.window._training_servers = [{
            "name": "gpu", "host": "10.0.0.8", "user": "trainer", "port": 22,
            "remote_root": "/data/lerobot", "environment": "lerobot-act",
        }]
        self.window._refresh_training_server_combo()
        self.window.training_server_combo.setCurrentIndex(1)
        self.window._connect_training_server()
        old_process = self.training_processes[-1]

        self.window.training_server_combo.setCurrentIndex(0)
        old_process.finished.emit(0, QProcess.NormalExit)

        self.assertFalse(self.window._training_connected)
        self.assertEqual(self.window.training_connection_status.text(), "未连接")
        self.assertTrue(old_process.terminated)

    def test_failed_environment_process_start_leaves_controls_recoverable(self):
        self.window._connect_training_server()
        process = self.training_processes[-1]
        process.errorOccurred.emit(QProcess.FailedToStart)

        self.assertIsNone(self.window._training_connection_process)
        self.assertFalse(self.window._training_connected)
        self.assertTrue(self.window.btn_training_connect.isEnabled())
        self.assertIn("simulated process start failure", self.window.training_log.toPlainText())

    def test_changing_local_training_environment_requires_recheck(self):
        self.window._connect_training_server()
        self.training_processes[-1].finished.emit(0, QProcess.NormalExit)
        self.assertTrue(self.window._training_connected)

        self.window.training_local_environment_edit.setText("lerobot-pi0")
        self.window._save_training_local_environment()

        self.assertFalse(self.window._training_connected)
        self.assertEqual(self.window.training_connection_status.text(), "环境配置已更改，请重新连接")
        self.assertFalse(self.window.btn_training_start.isEnabled())

    def test_training_server_dialog_constrains_ssh_port(self):
        dialog = TrainingServerDialog({
            "name": "gpu", "host": "10.0.0.8", "user": "trainer", "port": 70000,
        })

        self.assertEqual(dialog.port_edit.minimum(), 1)
        self.assertEqual(dialog.port_edit.maximum(), 65535)
        self.assertEqual(dialog.server()["port"], 65535)

    def test_data_collection_rate_updates_use_cached_topics(self):
        self.window._topic_snapshot = {"/cam_head/color/image"}
        self.window._data_source_rates = {"camera_head": 30.0}
        with patch.object(self.window, "_ros_topics", side_effect=AssertionError("UI thread queried ROS graph")):
            self.window._on_data_source_rates({"camera_head": 30.0})
        self.assertEqual(self.window.data_source_controls["camera_head"]["status"].text(), "●")

    def test_sensor_runtime_refresh_uses_cached_topics(self):
        self.window._topic_snapshot = set()
        with patch.object(self.window, "_ros_topics", side_effect=AssertionError("UI thread queried ROS graph")):
            self.window._refresh_sensor_runtime_statuses(write_log=False)

    def test_topic_detection_keeps_last_good_snapshot_during_transient_empty_scan(self):
        self.window._on_topic_snapshot({"/cam_head/color/image"})
        self.window._on_topic_snapshot(set())
        self.assertIn("/cam_head/color/image", self.window._topic_snapshot)

    def test_data_collection_source_can_wait_for_rate_monitor_warmup(self):
        topics = {"/cam_head/color/image", "/joint_states"}
        self.window._data_rate_monitor_started_at = time.monotonic()
        self.window._data_source_rates = {"camera_head": 0.0, "robot_state": 0.0}
        self.window._refresh_data_source_statuses(topics)
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.assertTrue(self.window._on_data_preflight(prepare_runtime=False, topics=topics))

    def test_existing_dataset_target_requires_confirmation_and_is_deleted_when_confirmed(self):
        with tempfile.TemporaryDirectory() as parent:
            self.window.edit_data_output_dir.setText(parent)
            self.window.edit_data_repo.setText("1024201092WYH/repeated_pick")
            target = Path(parent) / "repeated_pick"
            target.mkdir()
            marker = target / "old.parquet"
            marker.write_text("old", encoding="utf-8")

            with patch("openflex_gui.main_window.QMessageBox.question", return_value=QMessageBox.No):
                self.assertFalse(self.window._confirm_and_prepare_data_collection_target())
            self.assertTrue(marker.exists())

            with patch("openflex_gui.main_window.QMessageBox.question", return_value=QMessageBox.Yes):
                self.assertTrue(self.window._confirm_and_prepare_data_collection_target())
            self.assertFalse(target.exists())

    def test_topic_detection_keeps_last_good_snapshot_during_transient_empty_scan(self):
        self.window._on_topic_snapshot({"/cam_head/color/image"})
        self.window._on_topic_snapshot(set())
        self.assertIn("/cam_head/color/image", self.window._topic_snapshot)

    def test_data_collection_source_can_wait_for_rate_monitor_warmup(self):
        topics = {"/cam_head/color/image", "/joint_states"}
        self.window._data_rate_monitor_started_at = time.monotonic()
        self.window._data_source_rates = {"camera_head": 0.0, "robot_state": 0.0}
        self.window._refresh_data_source_statuses(topics)
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.assertTrue(self.window._on_data_preflight(prepare_runtime=False, topics=topics))

    def test_existing_dataset_target_requires_confirmation_and_is_deleted_when_confirmed(self):
        with tempfile.TemporaryDirectory() as parent:
            self.window.edit_data_output_dir.setText(parent)
            self.window.edit_data_repo.setText("1024201092WYH/repeated_pick")
            target = Path(parent) / "repeated_pick"
            target.mkdir()
            marker = target / "old.parquet"
            marker.write_text("old", encoding="utf-8")

            with patch("openflex_gui.main_window.QMessageBox.question", return_value=QMessageBox.No):
                self.assertFalse(self.window._confirm_and_prepare_data_collection_target())
            self.assertTrue(marker.exists())

            with patch("openflex_gui.main_window.QMessageBox.question", return_value=QMessageBox.Yes):
                self.assertTrue(self.window._confirm_and_prepare_data_collection_target())
            self.assertFalse(target.exists())

    def test_data_collection_advanced_toggle_and_action_label_are_hidden_by_default(self):
        self.assertTrue(self.window.findChild(QToolButton, "dataAdvancedToggle").isHidden())
        self.assertTrue(self.window.findChild(QLabel, "dataActionMode").isHidden())

    def test_data_collection_save_card_stays_compact_for_status_panel(self):
        card = self.window.findChild(QFrame, "dataCollectionSaveCard")
        self.assertLess(card.sizeHint().height(), 210)
        self.assertLess(self.window.findChild(QFrame, "dataCollectionControls").sizeHint().height(), 360)

    def test_data_collection_shows_runtime_log_and_hides_only_advanced_paths(self):
        self.assertTrue(self.window.edit_data_schema.isHidden())
        self.assertTrue(self.window.edit_data_camera.isHidden())
        self.assertTrue(self.window.findChild(QLabel, "dataOutputPreview").isHidden())
        self.assertFalse(self.window.findChild(QLabel, "dataLogTitle").isHidden())
        self.assertFalse(self.window.findChild(QTextEdit, "dataCollectionLog").isHidden())

    def test_data_collection_profiles_explain_purpose_and_update_config(self):
        profile_combo = self.window.findChild(QComboBox, "dataCollectionProfile")
        self.assertIsNotNone(profile_combo)
        self.assertEqual(profile_combo.count(), len(DATA_COLLECTION_PROFILES))
        self.assertEqual(
            [profile_combo.itemData(index) for index in range(profile_combo.count())],
            ["rate_10hz", "rate_15hz", "rate_30hz"],
        )
        source_states = {
            key: control["checkbox"].isChecked()
            for key, control in self.window.data_source_controls.items()
        }
        for profile_id, expected_fps in (
            ("rate_10hz", 10), ("rate_15hz", 15), ("rate_30hz", 30),
        ):
            profile_combo.setCurrentIndex(profile_combo.findData(profile_id))
            self.assertEqual(self.window.spin_data_fps.value(), expected_fps)
            self.assertEqual(
                source_states,
                {
                    key: control["checkbox"].isChecked()
                    for key, control in self.window.data_source_controls.items()
                },
            )
        self.assertIsNone(self.window.findChild(QLabel, "dataProfileDescription"))

    def test_data_collection_sources_are_independent_and_lidar_is_monitor_only(self):
        controls = self.window.data_source_controls
        self.assertEqual(len(controls), 12)
        self.assertTrue(controls["robot_state"]["checkbox"].isChecked())
        self.assertTrue(controls["vr"]["checkbox"].isChecked())
        self.assertFalse(controls["robot_state"]["checkbox"].isEnabled())
        self.assertFalse(controls["vr"]["checkbox"].isVisible())
        self.assertFalse(controls["lidar"]["checkbox"].isEnabled())

        self.window._data_source_rates = {"camera_head": 30.0, "lidar": 10.0}
        self.window._refresh_data_source_statuses({
            "/cam_head/color/image", "/livox/lidar",
        })
        self.assertTrue(controls["camera_head"]["checkbox"].isEnabled())
        self.assertFalse(controls["lidar"]["checkbox"].isEnabled())
        self.assertIn("不写入数据集", controls["lidar"]["status"].toolTip())

    def test_data_collection_sources_use_two_row_group_grid(self):
        card = self.window.findChild(QFrame, "dataCollectionSourcesCard")
        grid = card.layout().itemAt(1).layout()
        self.assertEqual(grid.rowCount(), 2)
        self.assertEqual(grid.columnCount(), 2)

    def test_data_collection_uses_grouped_section_titles_and_status_panel(self):
        card_titles = [
            label.text()
            for label in self.window.findChildren(QLabel, "cardTitle")
        ]

        self.assertIn("采集频率", card_titles)
        self.assertIn("采集配置", card_titles)
        self.assertIn("保存参数", card_titles)
        self.assertIn("采集状态", card_titles)
        self.assertNotIn("状态检查", card_titles)
        self.assertNotIn("任务设置", card_titles)
        self.assertNotIn("采集条件检查", card_titles)
        self.assertIsNone(self.window.findChild(QLabel, "dataConditionSummary"))
        self.assertIsNone(self.window.findChild(QPushButton, "dataCollectionCheckButton"))

    def test_data_collection_required_sources_are_locked_and_status_is_color_only(self):
        controls = self.window.data_source_controls
        self.assertTrue(controls["robot_state"]["checkbox"].isChecked())
        self.assertFalse(controls["robot_state"]["checkbox"].isEnabled())
        self.assertTrue(controls["camera_head"]["checkbox"].isEnabled())

        self.window._data_source_rates = {"camera_head": 30.0}
        self.window._refresh_data_source_statuses({"/cam_head/color/image"})
        self.assertEqual(controls["camera_head"]["status"].text(), "●")

    def test_data_collection_start_button_is_below_recording_progress(self):
        controls = self.window.findChild(QFrame, "dataCollectionControls")
        progress = self.window.findChild(QLabel, "dataCollectionProgress")
        start = self.window.findChild(QPushButton, "dataCollectionStartButton")
        progress_index = controls.layout().indexOf(progress)
        action_index = next(
            index for index in range(controls.layout().count())
            if controls.layout().itemAt(index).layout() is not None
            and controls.layout().itemAt(index).layout().indexOf(start) >= 0
        )
        self.assertLess(progress_index, action_index)

    def test_shutdown_all_stops_collection_before_other_services(self):
        collection = Mock()
        collection.state.return_value = QProcess.Running
        self.window._proc_data_collection = collection
        self.window._on_stop_data_collection = Mock()
        self.window._continue_shutdown_all = Mock()

        self.window._on_shutdown_all()

        self.window._proc_data_collection = None
        self.window._shutdown_all_pending = False

        self.window._on_stop_data_collection.assert_called_once_with()
        self.window._continue_shutdown_all.assert_not_called()
        self.assertFalse(self.window.btn_shutdown_all.isEnabled())

    def test_shutdown_all_stops_runtime_services_and_control(self):
        running = Mock()
        running.state.return_value = QProcess.Running
        self.window._proc_video = running
        self.window._proc_fast_lio = running
        self.window._proc_lidar = running
        self.window._proc_camera_ros = running
        self.window._proc_vr = running
        self.window._proc_bringup = running
        self.window._on_stop_video = Mock()
        self.window._on_stop_fast_lio = Mock()
        self.window._on_stop_lidar_viewer = Mock()
        self.window._on_stop_camera_viewer = Mock()
        self.window._on_stop_vr = Mock()
        self.window._on_stop_bringup = Mock()

        with patch("openflex_gui.main_window.QTimer.singleShot"):
            self.window._on_shutdown_all()

        for attr in (
            "_proc_video", "_proc_fast_lio", "_proc_lidar", "_proc_camera_ros",
            "_proc_vr", "_proc_bringup",
        ):
            setattr(self.window, attr, None)
        self.window._shutdown_all_pending = False

        self.window._on_stop_video.assert_called_once_with()
        self.window._on_stop_fast_lio.assert_called_once_with()
        self.window._on_stop_lidar_viewer.assert_called_once_with()
        self.window._on_stop_camera_viewer.assert_called_once_with()
        self.window._on_stop_vr.assert_called_once_with()
        self.window._on_stop_bringup.assert_called_once_with()

    def test_camera_stop_is_blocked_while_collection_is_running(self):
        collection = Mock()
        collection.state.return_value = QProcess.Running
        camera = Mock()
        camera.state.return_value = QProcess.Running
        self.window._proc_data_collection = collection
        self.window._proc_camera_ros = camera
        self.window._terminate_camera_process = Mock()

        self.window._on_stop_camera_viewer()

        self.window._terminate_camera_process.assert_not_called()
        self.assertIn("请先停止采集", self.window.sensor_log_view.toPlainText())
        self.window._proc_data_collection = None
        self.window._proc_camera_ros = None

    def test_camera_stop_requests_video_stop_first(self):
        video = Mock()
        video.state.return_value = QProcess.Running
        camera = Mock()
        camera.state.return_value = QProcess.Running
        self.window._proc_video = video
        self.window._proc_camera_ros = camera
        self.window._on_stop_video = Mock()
        self.window._terminate_camera_process = Mock()

        self.window._on_stop_camera_viewer()

        self.assertTrue(self.window._camera_stop_pending)
        self.window._on_stop_video.assert_called_once_with()
        self.window._terminate_camera_process.assert_not_called()
        self.window._proc_video = None
        self.window._proc_camera_ros = None
        self.window._camera_stop_pending = False

    def test_data_collection_condition_status_cards(self):
        self.assertIsNone(self.window.findChild(QFrame, "dataCollectionConditions"))
        self.assertIsNotNone(self.window.findChild(QFrame, "dataCollectionControls"))
        with patch.object(self.window, "_ros_topics", return_value=set()):
            self.window._on_data_preflight(prepare_runtime=False)

        schema_state = self.window.findChild(QLabel, "dataConditionSchema")
        wholebody_state = self.window.findChild(QLabel, "dataConditionWholebody")
        self.assertEqual(schema_state.text(), "●")
        self.assertEqual(wholebody_state.text(), "●")
        self.assertIn("已就绪", schema_state.toolTip())
        self.assertIn("未就绪", wholebody_state.toolTip())
        self.assertIn("#2f80ed", schema_state.styleSheet())
        self.assertIn("#9aa4b2", wholebody_state.styleSheet())

    def test_data_collection_source_status_uses_four_frequency_states(self):
        control = self.window.data_source_controls["camera_head"]
        topics = {"/cam_head/color/image"}
        self.window.spin_data_fps.setValue(30)
        self.window._data_source_rates = {"camera_head": 30.0}
        self.window._refresh_data_source_statuses(topics)
        self.assertEqual(control["status"].text(), "●")
        self.assertIn("#9aa4b2", control["status"].styleSheet())

        control["checkbox"].setChecked(True)
        self.window._refresh_data_source_statuses(topics)
        self.assertIn("#2eae67", control["status"].styleSheet())

        self.window._data_source_rates["camera_head"] = 12.0
        self.window._refresh_data_source_statuses(topics)
        self.assertIn("#d89b18", control["status"].styleSheet())

        self.window._refresh_data_source_statuses(set())
        self.assertEqual(control["status"].text(), "●")
        self.assertIn("#e74c3c", control["status"].styleSheet())
        self.assertTrue(control["checkbox"].isEnabled())
        control["checkbox"].setChecked(False)
        self.window._refresh_data_source_statuses(set())
        self.assertFalse(control["checkbox"].isEnabled())

    def test_data_collection_tactile_selection_is_per_sensor(self):
        controls = self.window.data_source_controls
        topics = {"/tactile/l_l_inner/frame"}
        self.window._data_source_rates = {"tactile_l_l_inner": 30.0}
        self.window._refresh_data_source_statuses(topics)
        self.assertTrue(controls["tactile_l_l_inner"]["checkbox"].isEnabled())
        self.assertFalse(controls["tactile_l_r_inner"]["checkbox"].isEnabled())
        controls["tactile_l_l_inner"]["checkbox"].setChecked(True)
        self.assertIn("tactile_l_l_inner", self.window._selected_data_source_keys())
        self.assertNotIn("tactile_l_r_inner", self.window._selected_data_source_keys())

    def test_sensor_page_exposes_tactile_driver_controls(self):
        self.assertIsNotNone(self.window.findChild(QFrame, "sensorTactileCard"))
        start = self.window.findChild(QPushButton, "sensorTactileStartButton")
        stop = self.window.findChild(QPushButton, "sensorTactileStopButton")
        self.assertEqual(start.text(), "启动触觉")
        self.assertFalse(stop.isEnabled())
        command = self.window._sensor_tactile_command()
        self.assertIn("openflex_tactile_driver", command)
        self.assertIn("tactile_4pad.yaml", command)

    def test_sensor_cards_follow_dependency_rows(self):
        root = self.window.sensor_content_container.layout()

        content_cards = [
            root.itemAt(index).widget().objectName()
            for index in range(root.count())
            if root.itemAt(index).widget() is not None
        ]
        self.assertEqual(
            content_cards[-3:],
            ["sensorCameraCard", "sensorRadarCard", "sensorTactileCard"],
        )
        sensor_log_card = self.window.findChild(QFrame, "sensorLogCard")
        self.assertIsNotNone(sensor_log_card)
        self.assertIsNot(sensor_log_card.parentWidget(), self.window.sensor_content_container)
        video_card = self.window.findChild(QFrame, "videoTransferCard")
        self.assertIsNotNone(video_card)
        self.assertFalse(video_card.isVisible())

        radar_card = self.window.findChild(QFrame, "sensorRadarCard")
        self.assertIsNotNone(radar_card.findChild(QFrame, "sensorLidarCard"))
        self.assertIsNotNone(radar_card.findChild(QFrame, "sensorLocalizationCard"))

        tactile_card = self.window.findChild(QFrame, "sensorTactileCard")
        self.assertIsInstance(tactile_card, QFrame)
        self.assertEqual(tactile_card.objectName(), "sensorTactileCard")
        self.assertIn("QFrame#sensorTactileCard", self.window.styleSheet())

    def test_tactile_start_reports_serial_blocker_without_launching(self):
        self.window._launch_process = Mock()
        with patch.object(
            self.window,
            "_tactile_serial_blocker",
            return_value="测试串口不可用",
        ):
            self.window._on_start_tactile()
        self.window._launch_process.assert_not_called()
        self.assertIn("测试串口不可用", self.window.sensor_log_view.toPlainText())

    def test_data_collection_camera_check_matches_selected_stream_format(self):
        raw_topics = {
            "/cam_left/color/image",
            "/cam_right/color/image",
            "/cam_head/color/image",
            "/cam_base/color/image",
        }
        compressed_topics = {
            "/cam_left/color/image/compressed",
            "/cam_right/color/image/compressed",
            "/cam_head/color/image/compressed",
            "/cam_base/color/image/compressed",
        }
        self.assertTrue(self.window._camera_topics_ready(raw_topics, compressed=False))
        self.assertFalse(self.window._camera_topics_ready(compressed_topics, compressed=False))
        self.assertTrue(self.window._camera_topics_ready(compressed_topics, compressed=True))
        self.assertFalse(self.window._camera_topics_ready(raw_topics, compressed=True))

    def test_data_collection_command_maps_gui_values_to_recorder_arguments(self):
        self.window.edit_data_schema.setText("/tmp/schema.yaml")
        self.window.edit_data_camera.setText("/tmp/cameras.yaml")
        self.window.edit_data_repo.setText("1024201092WYH/demo_pick")
        self.window.edit_data_task.setText("pick the blue block")
        self.window.edit_data_output_dir.setText("/tmp/lerobot-data")
        self.window.spin_data_episodes.setValue(3)
        self.window.spin_data_fps.setValue(15)
        self.window.spin_data_episode_time.setValue(12)
        self.window.spin_data_reset_time.setValue(4)

        command = self.window._data_collection_command()

        self.assertIn("lerobot-record-openflex.sh", command)
        self.assertIn("--schema_config=/tmp/schema.yaml", command)
        self.assertIn("--camera_config=/tmp/cameras.yaml", command)
        self.assertNotIn("--robot.schema_config=/tmp/schema.yaml", command)
        self.assertNotIn("--teleop.schema_config=/tmp/schema.yaml", command)
        self.assertNotIn("--robot.camera_config=/tmp/cameras.yaml", command)
        self.assertIn("--dataset.repo_id=1024201092WYH/demo_pick", command)
        self.assertIn("--dataset.root=/tmp/lerobot-data/demo_pick", command)
        self.assertIn("--dataset.fps=15", command)
        self.assertIn("--robot.skip_send_action=true", command)
        self.assertNotIn("--robot.tactile_config=", command)

        self.window.data_source_controls["tactile_l_l_inner"]["checkbox"].setChecked(True)
        command = self.window._data_collection_command()
        self.assertIn("--robot.tactile_config=", command)
        self.assertIn("tactile_4pad.yaml", command)

    def test_data_collection_runtime_configs_follow_selected_sources(self):
        controls = self.window.data_source_controls
        controls["camera_head"]["checkbox"].setChecked(True)
        controls["fast_lio"]["checkbox"].setChecked(True)
        controls["tactile_l_l_inner"]["checkbox"].setChecked(True)
        controls["tactile_r_r_inner"]["checkbox"].setChecked(True)

        schema_path = self.window._prepare_data_runtime_schema()
        tactile_path = self.window._prepare_data_tactile_config()
        with open(schema_path, encoding="utf-8") as stream:
            schema = yaml.safe_load(stream)
        with open(tactile_path, encoding="utf-8") as stream:
            tactile = yaml.safe_load(stream)

        cameras = schema["observations"]["cameras"]
        self.assertTrue(cameras["head"]["enabled"])
        self.assertFalse(cameras["base"]["enabled"])
        self.assertTrue(schema["observations"]["chassis"]["lio_pose"]["enabled"])
        self.assertTrue(schema["observations"]["chassis"]["lio_velocity"]["enabled"])
        self.assertTrue(tactile["sensors"]["l_l_inner"]["enabled"])
        self.assertTrue(tactile["sensors"]["r_r_inner"]["enabled"])
        self.assertFalse(tactile["sensors"]["l_r_inner"]["enabled"])

        command = self.window._data_collection_command()
        self.assertIn(f"--schema_config={schema_path}", command)
        self.assertIn(f"--robot.tactile_config={tactile_path}", command)
        self.assertIn("--robot.skip_send_action=true", command)

    def test_data_collection_uses_dataset_name_as_final_directory(self):
        self.window.edit_data_output_dir.setText("/tmp/lerobot-data")
        self.window.edit_data_repo.setText("1024201092WYH/demo_pick")

        self.assertEqual(
            self.window._data_collection_dataset_root(),
            "/tmp/lerobot-data/demo_pick",
        )
        self.assertIn(
            "最终保存目录：/tmp/lerobot-data/demo_pick",
            self.window.findChild(QLabel, "dataOutputPreview").text(),
        )

    def test_data_collection_progress_is_updated_from_recorder_markers(self):
        self.window._set_data_collection_progress(saved=0, current=1, total=3, phase="正在启动")
        self.window._update_data_collection_progress_from_output(
            "OPENFLEX_PROGRESS phase=recording saved=0 current=1 total=3\n"
            "OPENFLEX_PROGRESS phase=saved saved=1 current=2 total=3"
        )

        progress = self.window.findChild(QLabel, "dataCollectionProgress").text()
        self.assertIn("1 / 3 集", progress)
        self.assertIn("第 2 集", progress)
        self.assertIn("已保存", progress)

    def test_data_collection_check_unlocks_start_only_when_dependencies_are_live(self):
        topics = {
            "/cam_head/color/image",
            "/joint_states",
            "/left_forward_position_controller/commands",
        }
        self.window._data_source_rates = {
            "camera_head": 8.0,
            "robot_state": 50.0,
            "vr": 20.0,
        }
        self.window._refresh_data_source_statuses(topics)
        self.window.data_source_controls["camera_head"]["checkbox"].setChecked(True)
        self.window._topic_snapshot = topics
        self.assertTrue(self.window._on_data_preflight())

        self.assertTrue(self.window.btn_data_collection_start.isEnabled())
        self.assertIn("可以开始", self.window.data_collection_status.text())
        self.assertIn(
            "#d89b18",
            self.window.data_source_controls["camera_head"]["status"].styleSheet(),
        )

    def test_data_collection_locks_settings_and_requires_recheck_after_finish(self):
        self.window.btn_data_collection_start.setEnabled(True)
        self.window._set_data_collection_running_ui(True)

        self.assertFalse(self.window.data_config_card.isEnabled())
        self.assertTrue(self.window.btn_data_collection_stop.isEnabled())

        self.window._on_data_collection_finished(0, None)

        self.assertTrue(self.window.data_config_card.isEnabled())
        self.assertFalse(self.window.btn_data_collection_start.isEnabled())
        self.assertIn("等待自动检查", self.window.data_collection_status.text())

    def test_data_collection_setting_change_invalidates_preflight(self):
        self.window.btn_data_collection_start.setEnabled(True)
        self.window.spin_data_episodes.setValue(
            self.window.spin_data_episodes.value() + 1
        )

        self.assertFalse(self.window.btn_data_collection_start.isEnabled())
        self.assertIn("等待自动检查", self.window.data_collection_status.text())

    def test_visible_brand_uses_mrs_robot(self):
        visible_texts = [
            widget.text()
            for widget in (
                self.window.findChildren(QLabel)
                + self.window.findChildren(QPushButton)
                + self.window.findChildren(QToolButton)
            )
            if widget.text()
        ]

        self.assertEqual(self.window.windowTitle(), "MRS_Robot VR 全身控制上位机")
        self.assertIn("MRS_Robot 控制中心", visible_texts)
        self.assertIs(self.window.motor_page, self.motor_adapter.page)
        self.assertIs(self.window.motor_manager_adapter, self.motor_adapter)
        self.assertEqual(self.motor_adapter.initialize_calls, 0)

        self.window._set_page(PAGE_MOTOR)

        self.assertEqual(self.window.page_stack.currentIndex(), PAGE_MOTOR)
        self.assertEqual(self.motor_adapter.initialize_calls, 1)
        self.assertEqual(self.motor_adapter.themes[-1], "day")

    def test_leaving_motor_page_releases_hardware_and_rebuilds_clean_page(self):
        self.window._set_page(PAGE_MOTOR)
        active_adapter = self.motor_adapter

        self.window._set_page(PAGE_CONTROL)

        self.assertEqual(active_adapter.shutdown_calls, 1)
        self.assertIsNot(self.motor_adapter, active_adapter)
        self.assertEqual(self.motor_adapter.initialize_calls, 0)
        self.assertIs(self.window.motor_page, self.motor_adapter.page)

    def test_active_motor_maintenance_blocks_bringup(self):
        self.motor_adapter.active = True

        self.window._on_start_bringup()

        self.assertIsNone(self.window._proc_bringup)
        self.assertEqual(self.window.dot_bringup._state, "error")
        self.assertIn("电机管理", self.window.log_view.toPlainText())

    def test_bringup_hand_mode_toggle_defaults_to_gripper_and_switches_to_o6(self):
        self.assertFalse(self.window.btn_hand_mode.isChecked())
        self.assertEqual(self.window.btn_hand_mode.text(), "夹爪")
        self.assertEqual(
            self.window.btn_hand_mode.toolTip(),
            "切换为灵巧手模式",
        )
        self.assertFalse(self.window._o6_mode)
        self.assertIs(
            self.window.btn_hand_mode.parent(),
            self.window.findChild(QFrame, "panelHeader"),
        )

        self.window.btn_hand_mode.click()

        self.assertTrue(self.window.btn_hand_mode.isChecked())
        self.assertEqual(self.window.btn_hand_mode.text(), "灵巧手")
        self.assertEqual(
            self.window.btn_hand_mode.toolTip(),
            "切换为夹爪模式",
        )
        self.assertTrue(self.window._o6_mode)

    def test_bringup_mode_only_changes_launch_file_and_keeps_original_parameters(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

        self.window._iface_exists = Mock(return_value=True)
        self.window._iface_up = Mock(return_value=True)
        self.window._start_battery_monitor = Mock()
        self.window._launch_process = Mock(return_value=RunningProcess())

        self.window._on_start_bringup()
        gripper_command = self.window._launch_process.call_args.args[0]

        self.window._proc_bringup = None
        self.window._on_proc_finished(
            0, None, self.window.dot_bringup,
            self.window.btn_bringup_start, self.window.btn_bringup_stop,
            "整机控制",
        )
        self.window.btn_hand_mode.click()
        self.window._on_start_bringup()
        o6_command = self.window._launch_process.call_args.args[0]
        self.window._proc_bringup = None

        common_parameters = (
            "use_fake_hardware:=false",
            "chassis_steering_can:=can5",
            "chassis_driving_can:=can4",
            "left_arm_can:=can1",
            "right_arm_can:=can0",
            "lift_can:=can3",
            "lift_node_id:=16",
            "head_can:=can2",
            "use_rviz:=true",
        )
        self.assertIn("integrated_robot_bringup.launch.py", gripper_command)
        self.assertIn("integrated_robot_o6_bringup.launch.py", o6_command)
        for parameter in common_parameters:
            self.assertIn(parameter, gripper_command)
            self.assertIn(parameter, o6_command)

    def test_active_motor_maintenance_blocks_vr(self):
        self.motor_adapter.active = True

        self.window._on_start_vr()

        self.assertIsNone(self.window._proc_vr)
        self.assertEqual(self.window.dot_vr._state, "error")
        self.assertIn("电机管理", self.window.log_view.toPlainText())

    def test_running_bringup_keeps_motor_controller_uninitialized(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window._proc_bringup = RunningProcess()

        self.window._set_page(PAGE_MOTOR)

        self.assertEqual(self.motor_adapter.initialize_calls, 0)
        self.assertFalse(self.window.motor_page.isEnabled())
        self.assertIn("暂不可用", self.window.log_view.toPlainText())
        self.window._proc_bringup = None

    def test_window_close_shuts_down_motor_manager_once(self):
        self.window.close()
        self.app.processEvents()

        self.assertEqual(self.motor_adapter.shutdown_calls, 1)

    def test_window_uses_pyside6(self):
        self.assertEqual(QApplication.__module__.split(".")[0], "PySide6")

    def test_theme_toggle_changes_mode_and_tooltip(self):
        self.assertTrue(hasattr(self.window, "theme_manager"))
        self.assertEqual(self.window.theme_manager.current_theme, "day")
        self.window.btn_theme.click()
        self.assertEqual(self.window.theme_manager.current_theme, "night")
        self.assertEqual(self.window.btn_theme.toolTip(), "切换到日间模式")
        self.assertEqual(self.window.btn_theme.text(), "☀")

    def test_ros_domain_id_is_visible_and_persisted(self):
        self.assertEqual(self.window.ros_domain_id, 0)
        self.assertIn("0", self.window.btn_ros_domain.text())

        self.window._set_ros_domain_id(37)

        self.assertEqual(self.window.ros_domain_id, 37)
        self.assertIn("37", self.window.btn_ros_domain.text())
        self.assertEqual(self.settings.value("ros/domain_id", type=int), 37)

    def test_simulation_and_arena_use_the_single_topbar_ros_domain_id(self):
        self.window.btn_runtime_mode_simulation.click()
        options = self.window.findChild(QGroupBox, "simulationOptionsCard")

        self.assertIsNone(options.findChild(QSpinBox, "simulationDomainId"))
        self.assertIsNotNone(options.findChild(QLabel, "simulationDomainIdValue"))

        self.window._set_ros_domain_id(37)

        self.assertEqual(self.window._simulation_config().ros_domain_id, 37)
        self.assertEqual(
            self.window.arena_runtime_controller._ros_domain_id_getter(), 37
        )
        self.assertIn(
            "37",
            self.window.findChild(QLabel, "simulationDomainIdValue").text(),
        )

    def test_camera_preview_bridge_tracks_ros_domain_id(self):
        bridge = CameraPreviewBridge(19)
        self.assertEqual(bridge.domain_id, 19)
        bridge.set_domain_id(37)
        self.assertEqual(bridge.domain_id, 37)

    def test_rclpy_context_initialization_scopes_localhost_only_policy(self):
        context = object()
        init = Mock(side_effect=lambda **_kwargs: self.assertEqual(
            os.environ.get("ROS_LOCALHOST_ONLY"), "1"
        ))

        with patch.dict(os.environ, {"ROS_LOCALHOST_ONLY": "0"}):
            main_window_module._initialize_rclpy_context(
                SimpleNamespace(init=init), context, 37, localhost_only=True
            )
            self.assertEqual(os.environ.get("ROS_LOCALHOST_ONLY"), "0")

        init.assert_called_once_with(args=[], context=context, domain_id=37)

    def test_camera_preview_bridge_keeps_worker_for_unchanged_topics(self):
        bridge = CameraPreviewBridge(19)
        release_worker = threading.Event()
        topics = {"camera_head": "/cam_head/color/image"}

        with patch.object(bridge, "_run", side_effect=lambda *_args: release_worker.wait(2)):
            try:
                bridge.start(topics)
                worker = bridge._thread
                bridge.start(dict(topics))
                self.assertIs(bridge._thread, worker)
            finally:
                release_worker.set()
                bridge.stop()

    def test_camera_preview_cache_keeps_only_latest_frame(self):
        bridge = CameraPreviewBridge(2)
        first = QImage(2, 2, QImage.Format_RGB888)
        second = QImage(3, 2, QImage.Format_RGB888)
        bridge._cache_image('camera', 'head', first, bridge._stop)
        bridge._cache_image('camera', 'head', second, bridge._stop)
        frames = bridge.take_frames()
        self.assertIs(frames[('camera', 'head')], second)
        self.assertEqual(bridge.take_frames(), {})
        old_worker_stop = bridge._stop
        bridge.stop()
        bridge._stop = threading.Event()
        bridge._cache_image('camera', 'head', first, old_worker_stop)
        self.assertEqual(bridge.take_frames(), {})

    def test_camera_preview_decodes_each_row_using_ros_image_step(self):
        # Two RGB pixels per row plus two bytes of row padding.
        message = SimpleNamespace(
            width=2,
            height=2,
            encoding="rgb8",
            step=8,
            data=bytes((255, 0, 0, 255, 0, 0, 17, 17,
                        0, 255, 0, 0, 255, 0, 17, 17)),
        )

        image = CameraPreviewBridge._decode_image_message(message)

        self.assertEqual((image.width(), image.height()), (2, 2))
        self.assertGreater(image.pixelColor(0, 1).green(), 200)
        self.assertLess(image.pixelColor(0, 1).red(), 20)

    def test_camera_preview_reports_unsupported_ros_image_encoding(self):
        message = SimpleNamespace(
            width=2, height=2, encoding="16UC1", step=4, data=bytes(8)
        )

        with self.assertRaisesRegex(ValueError, "16UC1"):
            CameraPreviewBridge._decode_image_message(message)

    def test_simulation_camera_preview_survives_sensor_status_refresh(self):
        self.window.btn_runtime_mode_simulation.click()
        self.window.isaacsim_runner.is_running = True
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "active"
        self.window.page_stack.setCurrentIndex(PAGE_SENSORS)
        self.window._refresh_simulation_sensor_controls()
        preview = self.window.sim_sensor_preview_checks["camera_head"]
        self.assertTrue(preview.isEnabled())

        bridge = RecordingCameraPreviewBridge()
        self.window._camera_preview_bridge = bridge
        preview.setChecked(True)
        self.assertEqual(
            bridge.starts[-1][0],
            {"camera_head": "/cam_head/color/image"},
        )

        frame = QImage(8, 6, QImage.Format_RGB888)
        frame.fill(Qt.red)
        self.window._on_camera_preview_frame("camera_head", frame)
        displayed = self.window.sim_sensor_preview_labels["camera_head"].pixmap()
        self.assertIsNotNone(displayed)
        self.assertFalse(displayed.isNull())
        self.assertIs(bridge.localhost_only, True)

        # Status polling calls preview synchronization repeatedly. It must not
        # blank a received frame while the same sensor remains selected/active.
        self.window._sync_preview_bridge()
        displayed = self.window.sim_sensor_preview_labels["camera_head"].pixmap()
        self.assertIsNotNone(displayed)
        self.assertFalse(displayed.isNull())

    def test_simulation_camera_preview_errors_are_logged_on_sensor_page(self):
        self.window.btn_runtime_mode_simulation.click()

        self.window._camera_preview_bridge.error.emit(
            "相机预览不可用：ROS 2 image subscription failed"
        )

        self.assertIn(
            "ROS 2 image subscription failed",
            self.window.sensor_log_view.toPlainText(),
        )

    def test_simulation_camera_preview_timeout_explains_missing_ros_frames(self):
        self.window.btn_runtime_mode_simulation.click()
        self.window.isaacsim_runner.is_running = True
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "active"
        self.window.page_stack.setCurrentIndex(PAGE_SENSORS)
        self.window._set_ros_domain_id(31)
        self.window._refresh_simulation_sensor_controls()

        self.window.sim_sensor_preview_checks["camera_head"].setChecked(True)
        self.window._on_simulation_camera_preview_timeout("camera_head")
        self.assertIn(
            "5 秒内未收到图像",
            self.window.sim_sensor_preview_labels["camera_head"].text(),
        )
        self.assertIn("ROS_DOMAIN_ID=31", self.window.sensor_log_view.toPlainText())

        image = QImage(8, 6, QImage.Format_RGB888)
        image.fill(Qt.green)
        self.window._on_camera_preview_frame("camera_head", image)
        self.assertEqual(
            self.window.sim_sensor_preview_labels["camera_head"].text(), ""
        )
        self.assertIn("已收到图像", self.window.sensor_log_view.toPlainText())

    def test_simulation_sensor_page_orders_camera_lidar_and_tactile_sections(self):
        self.window.btn_runtime_mode_simulation.click()
        panel = self.window.sensor_content_container
        layout = panel.layout()
        ordered_objects = [
            layout.itemAt(index).widget().objectName()
            for index in range(layout.count())
            if layout.itemAt(index).widget() is not None
        ]

        self.assertEqual(
            ordered_objects,
            [
                "sensorOverviewCard",
                "sensorCameraCard",
                "sensorRadarCard",
                "sensorTactileCard",
            ],
        )
        self.assertIn("柔电触觉", self.window.simulation_sensor_tactile_copy.text())

        sensor_page = self.window.simulation_sensor_page
        sensor_log = sensor_page.findChild(QTextEdit, "simulationSensorLog")
        self.assertIsNotNone(sensor_log)
        self.assertFalse(self.window.sensor_content_container.isAncestorOf(sensor_log))

    def test_ros_domain_id_is_injected_into_child_process_environment(self):
        self.window._set_ros_domain_id(19)

        environment = self.window._ros_process_environment()

        self.assertEqual(environment.value("ROS_DOMAIN_ID"), "19")

    def test_local_ros_child_environments_preserve_current_desktop_display(self):
        self.window.simulation_targets["local"]["display"] = ":0"
        xauthority = "/run/user/1000/gdm/Xauthority"
        with patch.dict(os.environ, {"DISPLAY": ":1", "XAUTHORITY": xauthority}):
            process_environment = self.window._ros_process_environment()
            subprocess_environment = self.window._ros_subprocess_environment()

        self.assertEqual(process_environment.value("DISPLAY"), ":1")
        self.assertEqual(process_environment.value("XAUTHORITY"), xauthority)
        self.assertEqual(subprocess_environment["DISPLAY"], ":1")
        self.assertEqual(subprocess_environment["XAUTHORITY"], xauthority)

    def test_changing_ros_domain_restarts_an_active_simulation_camera_subscription(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.isaacsim_runner.is_running = True
        self.window.isaacsim_runner.operation = "launch"
        self.window._simulation_sensor_ready = True
        self.window._simulation_sensor_states["camera_head"] = "active"
        self.window.page_stack.setCurrentIndex(PAGE_SENSORS)
        self.window._refresh_simulation_sensor_controls()

        bridge = RecordingCameraPreviewBridge()
        self.window._camera_preview_bridge = bridge
        self.window.sim_sensor_preview_checks["camera_head"].setChecked(True)
        self.assertEqual(len(bridge.starts), 1)

        self.window._set_ros_domain_id(3)

        self.assertEqual(bridge.domain_id, 3)
        self.assertEqual(len(bridge.starts), 2)
        self.assertEqual(
            bridge.starts[-1][0],
            {"camera_head": "/cam_head/color/image"},
        )

    def test_ros_domain_id_rejects_values_outside_ros_range(self):
        with self.assertRaises(ValueError):
            self.window._set_ros_domain_id(233)

    def test_control_page_uses_one_ordered_workflow_with_vr_and_log(self):
        workflow = self.window.findChild(QFrame, "controlWorkflow")
        self.assertIsNotNone(workflow)
        self.assertEqual(
            [
                label.text()
                for label in workflow.findChildren(QLabel, "controlStepTitle")
            ],
            ["CAN 总线", "电机状态", "启动整机控制"],
        )
        self.assertIsNotNone(self.window.findChild(QFrame, "vrCard"))
        self.assertEqual(self.window.log_view.objectName(), "runtimeLog")

    def test_every_page_has_its_own_standard_diagnostic_log(self):
        expected_logs = (
            "runtimeLog",
            "sensorLog",
            "dataCollectionLog",
            "dataManagementLog",
            "trainingLog",
            "inferenceLog",
            "motorManagerLog",
            "deploymentLog",
            "simulationConfigurationLog",
            "sceneTaskLog",
            "simulationLog",
        )

        self.assertEqual(self.window.page_stack.count(), 11)
        self.assertEqual(self.window.page_stack.count(), len(expected_logs))
        for page_index, log_name in enumerate(expected_logs):
            with self.subTest(page_index=page_index, log_name=log_name):
                page = self.window.page_stack.widget(page_index)
                log = page.findChild(QTextEdit, log_name)
                self.assertIsNotNone(log, f"页面 {page_index} 缺少诊断日志 {log_name}")
                self.assertTrue(log.isReadOnly())
                self.assertTrue(log.property("standardLogView"))

    def test_general_diagnostics_follow_the_active_page_without_losing_control_log(self):
        scene_log = self.window.findChild(QTextEdit, "sceneTaskLog")
        simulation_log = self.window.findChild(QTextEdit, "simulationLog")
        self.assertIsNotNone(scene_log)
        self.assertIsNotNone(simulation_log)
        self.window.log_view.clear()

        self.window.page_stack.setCurrentIndex(PAGE_SCENE_TASK)
        self.window._append_log("环境任务页诊断消息")

        self.assertIn("环境任务页诊断消息", scene_log.toPlainText())
        self.assertIn("环境任务页诊断消息", self.window.log_view.toPlainText())

        self.window.page_stack.setCurrentIndex(PAGE_TASK_CENTER)
        self.window._append_log_html("<b>任务中心错误消息</b>")

        self.assertIn("任务中心错误消息", simulation_log.toPlainText())
        self.assertIn("任务中心错误消息", self.window.log_view.toPlainText())
        self.assertEqual(self.window.page_stack.currentIndex(), PAGE_TASK_CENTER)

    def test_scene_refresh_action_writes_environment_page_diagnostics(self):
        scene_log = self.window.findChild(QTextEdit, "sceneTaskLog")
        scene_log.clear()

        self.window.scene_task_refresh_button.click()

        self.assertIn("场景与任务注册表检查完成", scene_log.toPlainText())

    def test_scene_task_page_exposes_shared_yaml_and_editable_randomization(self):
        scene_page = self.window.page_stack.widget(PAGE_SCENE_TASK)
        environment_combo = scene_page.findChild(QComboBox, "sceneEnvironmentCombo")
        task_combo = scene_page.findChild(QComboBox, "sceneTaskCombo")
        randomize = scene_page.findChild(QCheckBox, "sceneRandomizePerReset")
        apply_button = scene_page.findChild(QPushButton, "sceneTaskApplyButton")
        random_card = scene_page.findChild(QFrame, "sceneRandomizationCard")
        seed = scene_page.findChild(QSpinBox, "sceneRandomizeSeed")
        position_enable = scene_page.findChild(QCheckBox, "sceneRandomizePositionEnable")
        lighting_enable = scene_page.findChild(QCheckBox, "sceneRandomizeLightingEnable")

        self.assertIsNotNone(environment_combo)
        self.assertIsNotNone(task_combo)
        self.assertIsNotNone(randomize)
        self.assertIsNotNone(apply_button)
        self.assertIsNotNone(random_card)
        self.assertFalse(random_card.isHidden())
        self.assertFalse(position_enable.isEnabled())
        randomize.setChecked(True)
        self.assertTrue(seed.isEnabled())
        self.assertTrue(position_enable.isEnabled())
        self.assertTrue(position_enable.isChecked())
        self.assertFalse(lighting_enable.isEnabled())
        randomize.setChecked(False)
        self.assertEqual(environment_combo.currentData(), "flat_navigation")
        self.assertEqual(
            {environment_combo.itemData(index) for index in range(environment_combo.count())},
            {"flat_navigation", "dual_arm_box_tabletop"},
        )
        self.assertEqual(
            {task_combo.itemData(index) for index in range(task_combo.count())},
            {"navigation_to_goal"},
        )
        self.assertTrue(randomize.isEnabled())
        self.assertTrue(apply_button.isHidden())
        environment_combo.setCurrentIndex(environment_combo.findData("dual_arm_box_tabletop"))
        self.assertEqual(
            {task_combo.itemData(index) for index in range(task_combo.count())},
            {"dual_arm_box_transport"},
        )
        randomize.setChecked(True)
        self.assertTrue(position_enable.isChecked())
        self.assertFalse(lighting_enable.isEnabled())
        self.assertIsNotNone(
            self.window.page_stack.widget(PAGE_DATA_COLLECTION).findChild(
                QLabel, "activeSceneTaskLabel"
            )
        )

    def test_simulation_scene_task_page_exposes_backend_specific_yaml_selectors(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        scene_page = self.window.page_stack.widget(PAGE_SCENE_TASK)
        collection_page = self.window.page_stack.widget(PAGE_DATA_COLLECTION)

        self.assertTrue(
            scene_page.isAncestorOf(self.window.arena_control_panel.selection_panel),
            "Arena YAML selector must be reachable from the simulation scene/task page",
        )
        self.assertIsNotNone(scene_page.findChild(QComboBox, "arenaSceneCombo"))
        self.assertIsNotNone(scene_page.findChild(QComboBox, "arenaTaskCombo"))
        self.assertFalse(
            collection_page.isAncestorOf(self.window.arena_control_panel.selection_panel),
            "Arena selectors belong on the environment/task page",
        )
        self.assertTrue(
            self.window.page_stack.widget(PAGE_SIMULATION_CONFIG).isAncestorOf(
                self.window.btn_arena_start_all
            )
        )
        self.assertFalse(collection_page.isAncestorOf(self.window.btn_arena_start_all))
        self.assertTrue(collection_page.isAncestorOf(self.window.arena_capture_card))

    def test_arena_configuration_and_launch_panels_are_in_simulation_page_layout(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.simulation_backend_buttons[main_window_module.ARENA_BACKEND].click()
        page = self.window.page_stack.widget(PAGE_SIMULATION_CONFIG).widget()
        layout = page.layout()
        self.assertIsNotNone(layout)
        widgets = {
            layout.itemAt(index).widget().objectName()
            for index in range(layout.count())
            if layout.itemAt(index).widget() is not None
        }
        self.assertIn("arenaConfigurationPanel", widgets)
        self.assertIn("arenaLaunchPanel", widgets)

    def test_scene_task_selection_never_hot_adds_usd_to_a_running_stage(self):
        scene_page = self.window.page_stack.widget(PAGE_SCENE_TASK)
        environment_combo = scene_page.findChild(QComboBox, "sceneEnvironmentCombo")
        task_combo = scene_page.findChild(QComboBox, "sceneTaskCombo")
        environment_combo.setCurrentIndex(environment_combo.findData("dual_arm_box_tabletop"))
        task_combo.setCurrentIndex(task_combo.findData("dual_arm_box_transport"))
        self.window.btn_runtime_mode_sim.click()
        self.window.isaacsim_runner.is_running = True
        self.window.scene_task_runner = FakeSimulationTaskRunner()

        self.window._on_apply_scene_task()

        self.assertEqual(self.window.scene_task_runner.starts, [])
        self.assertIn("不再热叠加", self.window.scene_task_runtime_status.text())

    def test_simulation_diagnostics_are_visible_in_configuration_and_task_center(self):
        self.window.simulation_log_view.clear()
        self.window.simulation_configuration_log.clear()

        self.window._append_simulation_log("Isaac Sim 环境检查测试输出")

        self.assertIn("Isaac Sim 环境检查测试输出", self.window.simulation_log_view.toPlainText())
        self.assertIn(
            "Isaac Sim 环境检查测试输出",
            self.window.simulation_configuration_log.toPlainText(),
        )
        self.assertIsNot(self.window.simulation_log_view, self.window.simulation_configuration_log)

    def test_sensor_and_collection_diagnostics_remain_visible_in_simulation_mode(self):
        self.assertTrue(self.window._set_runtime_mode(SIM_MODE))
        self.window.show()
        self.window.page_stack.setCurrentIndex(PAGE_SENSORS)
        self.app.processEvents()

        self.assertTrue(self.window.sensor_content_container.isVisible())
        sensor_log_card = self.window.findChild(QFrame, "simulationSensorLogCard")
        self.assertIsNotNone(sensor_log_card)
        self.assertTrue(sensor_log_card.isVisible())

        self.window.page_stack.setCurrentIndex(PAGE_DATA_COLLECTION)
        self.app.processEvents()

        self.assertTrue(self.window.data_collection_log_card.isVisible())

    def test_control_page_gives_runtime_log_more_default_width(self):
        splitter = self.window.findChild(QSplitter)

        self.assertIsNotNone(splitter)
        self.window.resize(1200, 800)
        self.window.show()
        self.app.processEvents()
        left_size, right_size = splitter.sizes()
        self.assertGreater(right_size, left_size)

    def test_vr_card_is_below_workflow_in_left_column(self):
        left = self.window.findChild(QFrame, "controlLeftColumn")
        workflow = self.window.findChild(QFrame, "controlWorkflow")
        vr = self.window.findChild(QFrame, "vrCard")
        self.assertIsNotNone(left)
        self.assertIs(vr.parentWidget(), left)
        self.assertGreater(left.layout().indexOf(vr), left.layout().indexOf(workflow))
        self.assertEqual(left.layout().stretch(left.layout().indexOf(workflow)), 0)
        self.assertEqual(left.layout().stretch(left.layout().indexOf(vr)), 0)
        self.assertEqual(
            workflow.sizePolicy().verticalPolicy(),
            QSizePolicy.Policy.Preferred,
        )

    def test_runtime_log_owns_the_full_right_column(self):
        right = self.window.findChild(QFrame, "controlRightColumn")
        log_card = self.window.findChild(QFrame, "runtimeLogCard")
        self.assertIsNotNone(right)
        self.assertIsNotNone(log_card)
        self.assertIs(log_card.parentWidget(), right)
        self.assertEqual(
            log_card.sizePolicy().verticalPolicy(),
            QSizePolicy.Policy.Expanding,
        )

    def test_control_layout_toggle_moves_log_below_and_restores_side_layout(self):
        splitter = self.window.findChild(QSplitter)
        log_card = self.window.findChild(QFrame, "runtimeLogCard")
        self.window.log_view.setPlainText("保留的诊断日志")

        self.assertEqual(splitter.orientation(), Qt.Horizontal)
        self.assertFalse(self.window.btn_control_layout.icon().isNull())
        self.window.btn_control_layout.click()
        self.app.processEvents()

        self.assertEqual(splitter.orientation(), Qt.Vertical)
        self.assertFalse(self.window.btn_control_layout.icon().isNull())
        self.assertIs(self.window.findChild(QFrame, "runtimeLogCard"), log_card)
        self.assertEqual(self.window.log_view.toPlainText(), "保留的诊断日志")
        self.assertIn("左右", self.window.btn_control_layout.toolTip())

        self.window.btn_control_layout.click()
        self.app.processEvents()

        self.assertEqual(splitter.orientation(), Qt.Horizontal)
        self.assertIs(self.window.findChild(QFrame, "runtimeLogCard"), log_card)
        self.assertEqual(self.window.log_view.toPlainText(), "保留的诊断日志")
        self.assertIn("上下", self.window.btn_control_layout.toolTip())

    def test_vertical_control_layout_keeps_log_after_vr_card(self):
        splitter = self.window.findChild(QSplitter)
        left_column = self.window.findChild(QFrame, "controlLeftColumn")
        vr_card = self.window.findChild(QFrame, "vrCard")
        self.window.resize(1600, 2200)
        self.window.show()
        self.app.processEvents()

        self.window.btn_control_layout.click()
        self.app.processEvents()

        self.assertLessEqual(left_column.height(), vr_card.geometry().bottom() + 1)

    def test_night_theme_keeps_runtime_log_title_readable(self):
        self.window.btn_theme.click()
        log_title = self.window.findChild(QLabel, "logTitle")
        self.assertEqual(log_title.text(), "运行诊断")
        self.assertGreaterEqual(log_title.minimumWidth(), 72)
        self.assertEqual(
            log_title.palette().color(QPalette.ColorRole.WindowText).name(),
            "#f2f6fb",
        )
        self.assertEqual(
            self.window.log_view.palette().color(QPalette.ColorRole.Text).name(),
            "#e4edf8",
        )
        self.assertEqual(
            self.window.log_view.palette().color(QPalette.ColorRole.PlaceholderText).name(),
            "#a9b8cc",
        )

    def test_sensor_and_deploy_pages_keep_existing_scope(self):
        sensor_buttons = [
            self.window.btn_camera_ros,
            self.window.btn_camera,
            self.window.btn_camera_stop,
            self.window.btn_lidar,
            self.window.btn_lidar_stop,
            self.window.btn_fast_lio_start,
            self.window.btn_fast_lio_stop,
        ]
        self.assertTrue(all(button is not None for button in sensor_buttons))
        self.assertTrue(
            all(
                button.isSignalConnected(QMetaMethod.fromSignal(button.clicked))
                for button in sensor_buttons
            )
        )
        self.assertIsNotNone(self.window.btn_deployment_cancel)
        self.assertIsNotNone(self.window.deployment_log)
        self.assertIsNone(self.window.findChild(QLineEdit, "deploymentInput"))
        self.assertIsNone(self.window.findChild(QPushButton, "deploymentSendButton"))

    def test_sensor_profiles_include_plain_10hz_camera_and_tactile_presets(self):
        camera_profile = self.window.findChild(QComboBox, "sensorCameraProfile")
        self.assertEqual(
            [camera_profile.itemData(index) for index in range(camera_profile.count())],
            ["vla_30fps", "stable_15fps", "stable_10fps"],
        )
        self.assertTrue(all("VLA 标准" not in camera_profile.itemText(index)
                            for index in range(camera_profile.count())))
        tactile_profile = self.window.findChild(QComboBox, "sensorTactileProfile")
        self.assertIsNotNone(tactile_profile)
        self.assertEqual(
            [tactile_profile.itemData(index)['id'] for index in range(tactile_profile.count())],
            ["rate_30hz", "rate_15hz", "rate_10hz"],
        )

    def test_tactile_frequency_preset_is_written_to_runtime_config(self):
        profile = self.window.sensor_tactile_profile
        profile.setCurrentIndex(1)
        self.window._prepare_tactile_runtime_config()
        self.assertIsNotNone(self.window._tactile_runtime_config)
        config = yaml.safe_load(Path(self.window._tactile_runtime_config).read_text(encoding="utf-8"))
        self.assertEqual(config["publish_rate_hz"], 15.0)

    def test_tactile_driver_status_shares_start_stop_action_row(self):
        actions = self.window.real_sensor_tactile_hardware_panel.findChild(
            QHBoxLayout, "sensorTactileActions"
        )
        status = self.window.real_sensor_tactile_hardware_panel.findChild(
            QLabel, "sensorTactileDriverStatus"
        )
        self.assertIsNotNone(actions)
        self.assertIsNotNone(status)
        self.assertGreaterEqual(actions.indexOf(status), 0)
        self.assertGreaterEqual(actions.indexOf(self.window.btn_tactile_start), 0)
        self.assertGreaterEqual(actions.indexOf(self.window.btn_tactile_stop), 0)

    def test_sensor_table_headers_use_their_content_column_alignment(self):
        camera_grid = self.window.findChild(QFrame, "sensorCameraCard").layout().itemAt(3).layout()
        tactile_grid = self.window.sensor_tactile_hardware_panel.layout().itemAt(1).layout()
        for grid in (camera_grid, tactile_grid):
            self.assertGreater(grid.columnMinimumWidth(1), 0)
            self.assertGreater(grid.columnMinimumWidth(2), 0)

    def test_data_collection_log_is_separate_and_matches_sensor_log_sizing(self):
        log_card = self.window.findChild(QFrame, "dataLogCard")
        controls = self.window.findChild(QFrame, "dataCollectionControls")
        log = self.window.findChild(QTextEdit, "dataCollectionLog")
        self.assertIsNotNone(log_card)
        self.assertIsNone(controls.findChild(QTextEdit, "dataCollectionLog"))
        self.assertEqual(log.minimumHeight(), 180)
        self.assertEqual(log.sizePolicy().verticalPolicy(), QSizePolicy.Expanding)

    def test_data_collection_status_checks_are_the_four_required_conditions(self):
        self.assertEqual(
            set(self.window.data_condition_titles),
            {"wholebody", "camera", "tactile", "schema"},
        )

    def test_data_output_directory_browse_button_is_compact(self):
        button = self.window.findChild(QPushButton, "dataOutputBrowseButton")
        self.assertEqual(button.text(), "…")
        self.assertLessEqual(button.maximumWidth(), 48)

    def test_data_collection_status_message_is_visible_in_status_card(self):
        status = self.window.findChild(QLabel, "dataCollectionStatus")
        self.assertFalse(status.isHidden())
        self.assertEqual(status.text(), "尚未开始")

    def test_sensor_page_uses_driver_localization_workflow(self):
        self.assertIsNotNone(self.window.findChild(QFrame, "sensorOverviewCard"))
        self.assertIsNotNone(self.window.findChild(QFrame, "sensorCameraCard"))
        self.assertIsNotNone(self.window.findChild(QFrame, "sensorLidarCard"))
        self.assertIsNotNone(self.window.findChild(QFrame, "videoTransferCard"))
        self.assertIsNotNone(self.window.findChild(QFrame, "sensorLocalizationCard"))
        self.assertIsNotNone(self.window.findChild(QLabel, "sensorRuntimeVideo"))

        camera_profile = self.window.sensor_camera_profile
        localization_mode = self.window.findChild(QComboBox, "sensorLocalizationMode")
        self.assertEqual(camera_profile.count(), 3)
        self.assertEqual(localization_mode.count(), 2)
        self.assertEqual(
            [camera_profile.itemData(index) for index in range(camera_profile.count())],
            ["vla_30fps", "stable_15fps", "stable_10fps"],
        )
        self.assertEqual(
            [localization_mode.itemData(index) for index in range(localization_mode.count())],
            ["navigation", "mapping"],
        )
        for name in ("camera", "lidar", "fast_lio"):
            status = self.window.sensor_runtime_labels[name]
            self.assertIsNotNone(status)
            self.assertIn("未检测", status.text())

    def test_camera_rows_default_to_enabled_without_video_or_preview(self):
        for key in ("head", "left", "right", "base"):
            controls = self.window.camera_controls[key]
            self.assertTrue(controls["enabled"].isChecked())
            self.assertFalse(controls["video"].isChecked())
            self.assertTrue(controls["video"].isEnabled())
            self.assertFalse(controls["preview"].isChecked())
            self.assertTrue(controls["preview"].isEnabled())
            self.assertIn("未选择预览", self.window.camera_preview_labels[key].text())

    def test_real_sensor_page_keeps_camera_switches_and_hardware_radar_controls_visible(self):
        self.window.btn_runtime_mode_real.click()
        self.window._set_page(PAGE_SENSORS)

        for key in ("head", "left", "right", "base"):
            with self.subTest(camera=key):
                self.assertFalse(self.window.camera_controls[key]["enabled"].isHidden())
                self.assertFalse(self.window.camera_controls[key]["video"].isHidden())
                self.assertFalse(self.window.camera_controls[key]["preview"].isHidden())

        radar_card = self.window.findChild(QFrame, "sensorRadarCard")
        self.assertIsNotNone(radar_card)
        self.assertFalse(radar_card.isHidden())
        self.assertFalse(self.window.btn_lidar.isHidden())
        self.assertFalse(self.window.btn_fast_lio_start.isHidden())
        self.assertTrue(self.window.sim_sensor_configuration_controls["lidar"]["enabled"].isHidden())
        self.assertTrue(self.window.sim_sensor_configuration_controls["imu"]["enabled"].isHidden())

        self.window.btn_runtime_mode_sim.click()
        self.window.btn_runtime_mode_real.click()
        self.window._set_page(PAGE_SENSORS)
        self.assertFalse(self.window.camera_controls["head"]["enabled"].isHidden())
        self.assertFalse(self.window.btn_lidar.isHidden())

    def test_real_sensor_layout_hides_simulation_rows_but_simulation_keeps_them(self):
        self.window.btn_runtime_mode_real.click()

        self.assertIs(
            self.window.sensor_runtime_pages.currentWidget(),
            self.window.real_sensor_page,
        )
        for sensor_id in ("lidar", "imu"):
            self.assertTrue(self.window.sim_sensor_rows[sensor_id].isHidden())
        self.assertTrue(self.window.sim_sensor_tactile_panel.isHidden())
        for label in self.window.camera_preview_labels.values():
            self.assertEqual(label.minimumHeight(), 160)

        self.window.btn_runtime_mode_sim.click()

        self.assertIs(
            self.window.sensor_runtime_pages.currentWidget(),
            self.window.simulation_sensor_page,
        )
        for sensor_id in ("lidar", "imu"):
            self.assertTrue(self.window.sim_sensor_rows[sensor_id].isHidden())
        self.assertTrue(self.window.sim_sensor_tactile_panel.isHidden())
        self.assertEqual(self.window.sensor_camera_grid.columnMinimumWidth(4), 92)
        for label in self.window.camera_preview_labels.values():
            self.assertEqual(label.minimumHeight(), 160)

    def test_real_sensor_start_buttons_reenable_after_switching_from_simulation(self):
        self.window.btn_runtime_mode_sim.click()
        self.window.btn_runtime_mode_real.click()

        self.assertTrue(self.window.btn_camera_ros.isEnabled())
        self.assertTrue(self.window.btn_lidar.isEnabled())
        self.assertTrue(self.window.btn_fast_lio_start.isEnabled())

    def test_real_camera_rate_labels_use_sensor_name_without_changing_profiles(self):
        self.window.btn_runtime_mode_real.click()

        self.assertEqual(
            [self.window.sensor_camera_profile.itemText(i) for i in range(3)],
            ['相机传感 · 30 Hz', '相机传感 · 15 Hz', '相机传感 · 10 Hz'],
        )
        self.assertEqual(
            [self.window.sensor_camera_profile.itemData(i) for i in range(3)],
            ['vla_30fps', 'stable_15fps', 'stable_10fps'],
        )

    def test_data_collection_status_uses_automatic_check_timer(self):
        self.assertEqual(self.window._data_status_timer.interval(), 3000)
        self.assertIsNone(self.window.findChild(QPushButton, "dataCollectionCheckButton"))

    def test_camera_command_contains_independent_camera_switches(self):
        self.window.camera_controls["base"]["enabled"].setChecked(False)
        command = self.window._sensor_camera_command()
        self.assertIn("enable_head_camera:=true", command)
        self.assertIn("enable_left_camera:=true", command)
        self.assertIn("enable_right_camera:=true", command)
        self.assertIn("enable_base_camera:=false", command)

    def test_sensor_commands_follow_selected_profiles_without_rviz(self):
        camera_profile = self.window.sensor_camera_profile
        camera_profile.setCurrentIndex(1)
        camera_command = self.window._sensor_camera_command()
        self.assertIn("camera_publisher.launch.py", camera_command)
        self.assertIn("cameras_config.yaml", camera_command)
        self.assertNotIn("camera_rgb_viewer", camera_command)

        localization_mode = self.window.findChild(QComboBox, "sensorLocalizationMode")
        self.assertIn("swerve_lio.launch.py", self.window._sensor_localization_command())
        localization_mode.setCurrentIndex(1)
        mapping_command = self.window._sensor_localization_command()
        self.assertIn("swerve_lio.launch.py", mapping_command)
        self.assertIn("livo_mapping.yaml", mapping_command)
        self.assertIn("bridge_mapping.yaml", mapping_command)

    def test_ros_commands_read_setup_and_display_from_local_machine_profile(self):
        profile = self.window.simulation_targets["local"]
        profile["ros_setup"] = "/machine config/ros/setup.bash"
        profile["underlay_setup"] = "/workspace config/install/setup.bash"
        profile["display"] = ":7"

        source = self.window._local_ros_environment_source()
        camera_command = self.window._sensor_camera_command()
        topic_command = self.window._topic_snapshot_command()
        with patch.dict(os.environ, {"DISPLAY": "", "XAUTHORITY": ""}):
            process_environment = self.window._ros_process_environment()

        self.assertIn("'/machine config/ros/setup.bash'", source)
        self.assertIn("'/workspace config/install/setup.bash'", source)
        self.assertIn(source, camera_command)
        self.assertIn(source, " ".join(topic_command))
        self.assertNotIn("/opt/ros/humble/setup.bash", camera_command)
        self.assertEqual(process_environment.value("DISPLAY"), ":7")

    def test_sensor_status_refresh_uses_live_topics(self):
        self.window._topic_snapshot = {
            "/cam_left/color/image",
            "/cam_right/color/image",
            "/cam_head/color/image",
            "/cam_base/color/image",
            "/livox/lidar",
            "/livox/imu",
            "/fastlio2/lio_odom",
        }
        self.window._refresh_sensor_runtime_statuses()

        for name in ("Camera", "Lidar", "FastLio"):
            status = self.window.sensor_runtime_labels[name.lower() if name != "FastLio" else "fast_lio"]
            self.assertIn("已就绪", status.text())
            self.assertIn("#2f80ed", status.styleSheet())

    def test_sensor_status_does_not_claim_ready_from_process_alone(self):
        process = Mock()
        process.state.return_value = QProcess.Running
        self.window._proc_camera_ros = process
        self.window._proc_lidar = process
        self.window._proc_fast_lio = process

        with patch.object(self.window, "_ros_topics", return_value=set()):
            self.window._refresh_sensor_runtime_statuses()

        for name in ("Camera", "Lidar", "FastLio"):
            status = self.window.findChild(QLabel, f"sensorRuntime{name}")
            self.assertIn("未检测", status.text())
        self.window._proc_camera_ros = None
        self.window._proc_lidar = None
        self.window._proc_fast_lio = None

    def test_deployment_page_uses_web_task_card_layout(self):
        cards = self.window.findChildren(QFrame, "deploymentTaskCard")
        self.assertEqual(len(cards), 7)
        self.assertEqual(
            [card.property("taskId") for card in cards],
            ["environment", "compile", "kcan", "vr", "camera", "lidar", "sync-source"],
        )
        self.assertEqual(
            [card.findChild(QLabel, "deploymentCardTitle").text() for card in cards][-1],
            "下载与更新",
        )
        self.assertIsNotNone(self.window.findChild(QFrame, "deploymentActions"))
        self.assertIsNone(self.window.findChild(QCheckBox, "deploymentDryRun"))
        self.assertIsNone(self.window.findChild(QLabel, "deploymentSelection"))
        self.assertIsNone(self.window.findChild(QPushButton, "deploymentCheckButton"))
        self.assertIsNone(self.window.findChild(QPushButton, "deploymentPreviewButton"))
        self.assertIsNone(self.window.findChild(QPushButton, "deploymentStartButton"))

    def test_sensor_page_has_dedicated_log_and_sensor_output_is_routed_to_it(self):
        sensor_log = self.window.findChild(QTextEdit, "sensorLog")
        self.assertIsNotNone(sensor_log)
        self.assertIsNotNone(self.window.findChild(QFrame, "sensorLogCard"))

        stream = Mock()
        stream.data.return_value = b"camera node: device ready\n"
        process = Mock()
        process.readAllStandardOutput.return_value = stream
        self.window._on_sensor_proc_output(process)

        self.assertNotIn("camera node: device ready", sensor_log.toPlainText())
        self.window._flush_sensor_log()
        self.assertIn("camera node: device ready", sensor_log.toPlainText())
        self.assertNotIn("camera node: device ready", self.window.log_view.toPlainText())

    def test_sidebar_can_collapse_and_expand_without_changing_page(self):
        toggle = self.window.findChild(QToolButton, "sidebarToggle")
        sidebar = self.window.findChild(QFrame, "sideBar")
        self.assertIsNotNone(toggle)
        self.assertIsNotNone(sidebar)
        self.assertTrue(self.window.sidebar_expanded)
        self.window._set_page(PAGE_SENSORS)
        expanded_width = sidebar.width()

        toggle.click()
        self.app.processEvents()
        self.assertFalse(self.window.sidebar_expanded)
        self.assertEqual(self.window.page_stack.currentIndex(), PAGE_SENSORS)
        self.assertLess(sidebar.width(), expanded_width)
        self.assertTrue(all(button.toolTip() for button in self.window.nav_buttons))
        self.assertTrue(all(button.isHidden() for button in self.window.nav_buttons))
        self.assertTrue(self.window.workspace_label.isHidden())
        self.assertTrue(self.window.side_footer.isHidden())
        self.assertEqual(toggle.text(), "›")

        toggle.click()
        self.app.processEvents()
        self.assertTrue(self.window.sidebar_expanded)
        self.assertEqual(self.window.page_stack.currentIndex(), PAGE_SENSORS)
        self.assertEqual(sidebar.width(), expanded_width)
        self.assertTrue(all(not button.isHidden() for button in self.window.nav_buttons))
        self.assertFalse(self.window.workspace_label.isHidden())
        self.assertFalse(self.window.side_footer.isHidden())
        self.assertEqual(toggle.text(), "‹")

    def test_sensor_log_expands_with_sensor_page(self):
        self.window.show()
        self.window._set_page(PAGE_SENSORS)
        self.app.processEvents()
        sensor_log = self.window.findChild(QTextEdit, "sensorLog")
        self.assertIsNotNone(sensor_log)
        # The tactile card now occupies its own third row, so use viewports
        # large enough to compare the log's expanding behavior.
        self.window.resize(1200, 1600)
        self.app.processEvents()
        short_height = sensor_log.height()
        self.window.resize(1200, 1800)
        self.app.processEvents()
        self.assertGreater(sensor_log.height(), short_height)

    def test_deployment_card_executes_its_own_task(self):
        card = self.window.findChild(QFrame, "deploymentTaskCard")
        button = card.findChild(QPushButton)
        self.assertIsNotNone(button)
        with patch("openflex_gui.main_window.DeploymentConfigDialog") as dialog_type:
            dialog_type.return_value.configuration_ready.connect.side_effect = (
                lambda callback: callback({"input_lines": []})
            )
            button.click()
        self.assertEqual(self.deployment_runner.starts, [("environment", False, [])])

    def test_interactive_deployment_uses_task_specific_configuration(self):
        with patch("openflex_gui.main_window.DeploymentConfigDialog") as dialog_type:
            dialog = dialog_type.return_value
            dialog.configuration_ready.connect.side_effect = (
                lambda callback: callback({"input_lines": ["RW", "", "HEAD", "BASE"]})
            )
            self.window._select_deployment_task("camera")
            self.window._on_deployment_run()

        dialog_type.assert_called_once_with("camera", self.window)
        self.assertEqual(
            self.deployment_runner.starts,
            [("camera", False, ["RW", "", "HEAD", "BASE"])],
        )

    def test_cancelled_task_configuration_does_not_start_runner(self):
        with patch("openflex_gui.main_window.DeploymentConfigDialog") as dialog_type:
            dialog_type.return_value.exec.return_value = 0
            self.window._select_deployment_task("camera")
            self.window._on_deployment_run()

        self.assertEqual(self.deployment_runner.starts, [])

    def test_source_sync_starts_without_interactive_input(self):
        with patch("openflex_gui.main_window.DeploymentConfigDialog") as dialog_type:
            dialog_type.return_value.configuration_ready.connect.side_effect = (
                lambda callback: callback({"input_lines": []})
            )
            self.window._select_deployment_task("sync-source")
            self.window._on_deployment_run()

        self.assertEqual(self.deployment_runner.starts, [("sync-source", False, [])])

    def test_source_sync_failure_is_shown_in_result_dialog(self):
        class ResultDialog:
            def __init__(self):
                self.result = None

            def show_execution_result(self, success, exit_code, detail=""):
                self.result = (success, exit_code, detail)

        dialog = ResultDialog()
        self.window._deployment_dialog = dialog
        self.deployment_runner.output_tail = "ERROR: failed to read remote component metadata"

        self.window._on_deployment_finished("sync-source", 7, False)

        self.assertEqual(dialog.result, (False, 7, "ERROR: failed to read remote component metadata"))

    def test_sudo_prompt_uses_dedicated_password_dialog(self):
        self.deployment_runner.is_running = True
        popup = type("Popup", (), {"show_sudo_prompt": lambda self: setattr(self, "shown", True)})()
        self.window._deployment_dialog = popup
        self.window._on_deployment_output("[sudo] openflex 的密码：")

        self.assertTrue(popup.shown)
        self.assertTrue(self.window._sudo_prompt_shown)

    def test_all_deployment_card_actions_use_primary_style(self):
        cards = self.window.findChildren(QFrame, "deploymentTaskCard")
        buttons = [card.findChild(QPushButton) for card in cards]
        self.assertTrue(all(button.property("variant") == "primary" for button in buttons))

    def test_deployment_has_no_preview_or_thread_controls(self):
        self.assertIsNone(self.window.findChild(QSpinBox, "deploymentJobs"))
        self.assertIsNone(self.window.findChild(QCheckBox, "deploymentDryRun"))
        self.assertEqual(self.deployment_runner.starts, [])

    def test_motor_maintenance_blocks_deployment(self):
        self.motor_adapter.active = True

        self.window._on_deployment_run()

        self.assertEqual(self.deployment_runner.starts, [])
        self.assertIn("电机管理", self.window.deployment_log.toPlainText())

    def test_running_deployment_locks_robot_actions(self):
        self.window._on_deployment_state_changed("running")

        for button in (
            self.window.btn_enable_can,
            self.window.btn_bringup_start,
            self.window.btn_bringup_vr_start,
            self.window.btn_bringup_vr_stop,
            self.window.btn_vr_start,
            self.window.btn_camera_ros,
            self.window.btn_camera,
            self.window.btn_lidar,
        ):
            self.assertFalse(button.isEnabled())
        self.assertFalse(self.window.motor_page.isEnabled())

    def test_window_close_cancels_active_deployment(self):
        self.deployment_runner.is_running = True

        self.window.close()
        self.app.processEvents()

        self.assertEqual(self.deployment_runner.cancel_calls, 1)
        self.deployment_runner.is_running = False

    def test_window_applies_v13_theme_and_responsive_constraints(self):
        self.assertGreaterEqual(self.window.minimumWidth(), 1024)
        self.assertGreaterEqual(self.window.minimumHeight(), 700)
        self.assertIsNotNone(self.window.findChild(QFrame, "topBar"))
        self.assertIsNotNone(self.window.findChild(QFrame, "sideBar"))
        scroll_areas = self.window.findChildren(QScrollArea, "pageScroll")
        self.assertEqual(len(scroll_areas), 10)
        self.assertTrue(all(scroll.widgetResizable() for scroll in scroll_areas))
        self.assertEqual(self.window.log_view.document().maximumBlockCount(), 4000)
        self.assertIn("#eef2f7", self.window.styleSheet())
        self.assertIn("#1e5bd3", self.window.styleSheet())
        self.assertIn('QPushButton[variant="danger"]:disabled', self.window.styleSheet())

    def test_status_text_tracks_status_dot_state(self):
        self.window.dot_can.set_state("running")
        self.assertEqual(self.window.dot_can.status_label.text(), "通道在线")
        self.window.dot_bringup.set_state("error")
        self.assertEqual(self.window.dot_bringup.status_label.text(), "启动异常")

    def test_vr_chassis_control_is_checked_by_default(self):
        self.assertTrue(self.window.chk_vr_chassis.isChecked())

    def test_video_sources_are_off_by_default(self):
        self.assertFalse(self.window.btn_video_head.isChecked())
        self.assertFalse(self.window.btn_video_left.isChecked())
        self.assertFalse(self.window.btn_video_right.isChecked())
        self.assertEqual(self.window.btn_video_start.text(), "启动图传")
        self.assertEqual(self.window.btn_video_stop.text(), "停止图传")
        self.assertFalse(self.window.btn_video_stop.isEnabled())

    def test_video_start_requires_at_least_one_source(self):
        self.window._on_start_video()

        self.assertIsNone(self.window._proc_video)
        self.assertEqual(self.window.dot_video._state, "error")
        self.assertIn("至少选择一个图传源", self.window.log_view.toPlainText())

    def test_video_start_uses_independent_source_flags(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window.btn_video_head.setChecked(True)
        self.window._launch_process = Mock(return_value=RunningProcess())
        self.window._topic_snapshot = {"/cam_head/color/image"}
        self.window._on_start_video()

        command = self.window._launch_process.call_args.args[0]
        self.assertIn("ros2 run openarmx_head_vision_h264 vr_video_forwarder", command)
        self.assertIn("__node:=vr_video_head", command)
        self.assertIn("image_topic:=/cam_head/color/image", command)
        self.assertIn("udp_port:=5600", command)
        self.assertNotIn("d435i_vr.launch.py", command)
        self.assertNotIn("/cam_left/color/image", command)
        self.assertNotIn("/cam_right/color/image", command)
        self.assertFalse(self.window.btn_video_head.isEnabled())
        self.assertFalse(self.window.btn_video_left.isEnabled())
        self.assertFalse(self.window.btn_video_right.isEnabled())

    def test_video_start_requires_selected_camera_topics(self):
        self.window.btn_video_head.setChecked(True)
        self.window._launch_process = Mock()

        self.window._topic_snapshot = set()
        self.window._on_start_video()

        self.window._launch_process.assert_not_called()
        self.assertIsNone(self.window._proc_video)
        self.assertEqual(self.window.dot_video._state, "error")
        self.assertIn("请先在“传感启动”启动相机", self.window.log_view.toPlainText())

    def test_video_start_builds_unique_forwarders_for_all_sources(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

        self.window.btn_video_head.setChecked(True)
        self.window.btn_video_left.setChecked(True)
        self.window.btn_video_right.setChecked(True)
        self.window._launch_process = Mock(return_value=RunningProcess())
        topics = {
            "/cam_head/color/image",
            "/cam_left/color/image",
            "/cam_right/color/image",
        }

        self.window._topic_snapshot = topics
        self.window._on_start_video()

        command = self.window._launch_process.call_args.args[0]
        for node_name, port in (
            ("vr_video_head", 5600),
            ("vr_video_left", 5601),
            ("vr_video_right", 5602),
        ):
            self.assertIn(f"__node:={node_name}", command)
            self.assertIn(f"udp_port:={port}", command)
        self.assertEqual(command.count("vr_video_forwarder"), 3)
        self.assertIn("  wait", command)
        self.window._proc_video = None

    def test_video_process_exit_restores_source_buttons(self):
        self.window.btn_video_head.setChecked(True)
        self.window._set_video_source_buttons_enabled(False)
        self.window._proc_video = Mock()

        self.window._on_proc_finished(
            0, None, self.window.dot_video, self.window.btn_video_start,
            self.window.btn_video_stop, '图传'
        )

        self.assertIsNone(self.window._proc_video)
        self.assertTrue(self.window.btn_video_head.isEnabled())
        self.assertTrue(self.window.btn_video_left.isEnabled())
        self.assertTrue(self.window.btn_video_right.isEnabled())
        self.assertEqual(self.window.dot_video._state, "idle")

    def test_requested_video_stop_is_not_reported_as_an_error(self):
        self.window._video_stop_requested = True
        self.window._proc_video = Mock()

        self.window._on_proc_finished(
            130, None, self.window.dot_video, self.window.btn_video_start,
            self.window.btn_video_stop, "图传"
        )

        self.assertFalse(self.window._video_stop_requested)
        self.assertIsNone(self.window._proc_video)
        self.assertEqual(self.window.dot_video._state, "idle")
        self.assertIn("VR 图传已退出", self.window.sensor_log_view.toPlainText())

    def test_combined_bringup_vr_controls_are_available(self):
        self.assertEqual(self.window.btn_bringup_vr_start.text(), "启动整机+VR控制")
        self.assertEqual(self.window.btn_bringup_vr_stop.text(), "停止整机+VR控制")
        self.assertTrue(self.window.btn_bringup_vr_start.isEnabled())
        self.assertFalse(self.window.btn_bringup_vr_stop.isEnabled())

    def test_video_settings_button_opens_sensor_page(self):
        self.window._set_page(PAGE_CONTROL)
        button = self.window.findChild(QPushButton, "videoSettingsButton")

        button.click()

        self.assertEqual(self.window.page_stack.currentIndex(), PAGE_SENSORS)

    def test_bringup_actions_keep_original_vertical_layout(self):
        self.window.resize(1024, 760)
        self.window.show()
        self.app.processEvents()

        self.assertEqual(
            self.window.btn_bringup_start.x(), self.window.btn_bringup_stop.x()
        )
        self.assertEqual(
            self.window.btn_bringup_vr_start.x(), self.window.btn_bringup_vr_stop.x()
        )
        self.assertGreater(
            self.window.btn_bringup_stop.y(), self.window.btn_bringup_start.y()
        )
        self.assertGreater(
            self.window.btn_bringup_vr_start.y(), self.window.btn_bringup_stop.y()
        )
        self.assertGreaterEqual(self.window.btn_bringup_start.width(), 154)
        primary_step = next(
            step for step in self.window.findChildren(QFrame, "controlStep")
            if step.property("primaryStep")
        )
        self.assertGreaterEqual(primary_step.height(), 196)

    def test_control_splitter_keeps_log_only_slightly_wider(self):
        splitter = self.window.findChild(QSplitter)
        self.window.resize(1360, 820)
        self.window.show()
        self.app.processEvents()
        left_size, right_size = splitter.sizes()
        self.assertGreater(right_size, left_size)
        self.assertLess(right_size - left_size, 140)

    def test_combined_start_does_not_enable_can_and_schedules_four_second_vr_start(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window._iface_exists = Mock(return_value=True)
        self.window._iface_up = Mock(return_value=True)
        self.window._start_battery_monitor = Mock()
        self.window._launch_process = Mock(return_value=RunningProcess())
        with patch.object(self.window, "_start_enable_can") as enable_can, \
                patch("openflex_gui.main_window.QTimer.singleShot") as single_shot:
            self.window._on_start_bringup_vr()

        enable_can.assert_not_called()
        single_shot.assert_called_once_with(
            COMBINED_VR_START_DELAY_MS,
            self.window._start_combined_vr_after_delay,
        )
        self.assertTrue(self.window._auto_start_vr_pending)
        self.assertTrue(self.window.btn_bringup_vr_stop.isEnabled())

    def test_combined_delay_starts_vr_without_controller_state_check(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window._proc_bringup = RunningProcess()
        self.window._auto_start_vr_pending = True
        self.window._combined_start_active = True
        self.window._on_start_vr = Mock()
        with patch("openflex_gui.main_window.QTimer.singleShot") as single_shot:
            self.window._start_combined_vr_after_delay()

        self.window._on_start_vr.assert_called_once_with()
        single_shot.assert_not_called()
        self.assertFalse(self.window._auto_start_vr_pending)

    def test_combined_delay_uses_checked_vr_chassis_command(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window._proc_bringup = RunningProcess()
        self.window._auto_start_vr_pending = True
        self.window._combined_start_active = True
        self.window._launch_process = Mock(return_value=RunningProcess())
        with patch.object(self.window, "_start_battery_monitor"), \
                patch("openflex_gui.main_window.QTimer.singleShot"):
            self.window._start_combined_vr_after_delay()

        command = self.window._launch_process.call_args.args[0]
        self.assertIn("integrated_vr_teleop.launch.py vr_chassis:=true", command)

    def test_combined_delay_cancels_when_bringup_is_not_running(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window._auto_start_vr_pending = True
        self.window._combined_start_active = True
        self.window._combined_bringup_owned = True
        self.window._set_combined_buttons(False, True)
        with patch("openflex_gui.main_window.QTimer.singleShot") as single_shot:
            self.window._start_combined_vr_after_delay()

        single_shot.assert_not_called()
        self.assertFalse(self.window._auto_start_vr_pending)
        self.assertTrue(self.window.btn_bringup_vr_start.isEnabled())
        self.assertFalse(self.window.btn_bringup_vr_stop.isEnabled())

    def test_combined_stop_waits_for_vr_before_deactivating_bringup(self):
        class RunningProcess:
            @staticmethod
            def state():
                return QProcess.Running

            @staticmethod
            def processId():
                return 0

            @staticmethod
            def kill():
                return None

            @staticmethod
            def waitForFinished(_timeout):
                return True

        self.window._proc_bringup = RunningProcess()
        self.window._proc_vr = RunningProcess()
        self.window._combined_start_active = True
        self.window._combined_bringup_owned = True
        self.window._combined_vr_owned = True
        self.window._stop_process = Mock()
        self.window._deactivate_chassis = Mock()

        self.window._on_stop_bringup_vr()

        self.window._stop_process.assert_called_once()
        self.window._deactivate_chassis.assert_not_called()
        self.window._on_proc_finished(0, None, self.window.dot_vr,
                                      self.window.btn_vr_start,
                                      self.window.btn_vr_stop, 'VR 遥操作')
        self.window._deactivate_chassis.assert_called_once_with(then_stop_bringup=True)

    def test_stop_policy_uses_eight_second_force_timeout_and_four_second_deactivation(self):
        self.assertEqual(FORCE_STOP_TIMEOUT_MS, 8000)
        self.assertEqual(DEACTIVATE_TIMEOUT_SECONDS, 4)

    def test_generic_force_stop_kills_the_entire_process_group(self):
        process = Mock()
        process.state.return_value = QProcess.Running
        process.processId.return_value = 1234

        with patch("openflex_gui.main_window.os.getpgid", return_value=4321), \
                patch("openflex_gui.main_window.os.killpg") as killpg:
            self.window._force_kill(process, "测试进程")

        killpg.assert_called_once_with(4321, signal.SIGKILL)
        process.kill.assert_not_called()

    def test_deactivate_completion_dispatches_bringup_stop_on_gui_thread(self):
        class CompletedProcess:
            returncode = 0

            @staticmethod
            def communicate(timeout):
                self.assertEqual(timeout, DEACTIVATE_TIMEOUT_SECONDS)
                return b"", b""

        with patch.object(self.window, "_call_ui") as call_ui:
            self.window._wait_deactivate(CompletedProcess(), then_stop_bringup=True)

        call_ui.assert_called_once_with(self.window._do_stop_bringup)

    def test_deactivate_timeout_also_dispatches_bringup_stop_on_gui_thread(self):
        class TimedOutProcess:
            @staticmethod
            def communicate(timeout):
                raise subprocess.TimeoutExpired("ros2 control", timeout)

            kill = Mock()

        process = TimedOutProcess()
        with patch.object(self.window, "_call_ui") as call_ui:
            self.window._wait_deactivate(process, then_stop_bringup=True)

        process.kill.assert_called_once_with()
        call_ui.assert_called_once_with(self.window._do_stop_bringup)

    def test_window_icon_uses_transparent_mrs_robot_logo(self):
        self.assertTrue(_ICON_FILE.endswith("mrs_robot_logo.png"))
        self.assertTrue(os.path.isfile(_ICON_FILE))


if __name__ == "__main__":
    unittest.main()
