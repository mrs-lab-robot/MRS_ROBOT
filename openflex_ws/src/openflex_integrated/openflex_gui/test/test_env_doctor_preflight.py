"""环境医生（preflight 附带检查）的 GUI offscreen 单测。

点真实「连接并检查环境」按钮 → 真实 QProcess 跑 preflight 脚本 →
断言仿真日志含环境医生明细行、连接状态行汇总格式正确。
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import openflex_gui.main_window as main_window_module
from openflex_gui.main_window import MainWindow
from openflex_gui.arena_teleop import ArenaTeleopCommandBuilder, ENV_DOCTOR_LINE_PREFIX


_GUI_SRC = Path(__file__).resolve().parents[1]


class _FakeMotorAdapter:
    def __init__(self, manager_dir):
        self.manager_dir = manager_dir
        from PySide6.QtWidgets import QFrame

        self.page = QFrame()
        self.page.setObjectName("motorManagementPage")

    def set_theme(self, theme):
        pass

    def create_page(self):
        return self.page

    def initialize_controller(self):
        pass

    def has_active_connection(self):
        return False

    def activate(self):
        pass

    def release(self):
        pass

    def shutdown(self):
        pass


class EnvDoctorSummaryTest(unittest.TestCase):
    """纯逻辑：GPU 解析、短名、缺项汇总。"""

    @classmethod
    def setUpClass(cls):
        cls.harness = main_window_module.SimulationMixin.__new__(
            main_window_module.SimulationMixin
        )

    def test_parse_gpu(self):
        name, used, total = self.harness._arena_env_doctor_parse_gpu(
            "NVIDIA RTX 6000 Ada Generation, 5214, 49140"
        )
        self.assertEqual(name, "NVIDIA RTX 6000 Ada Generation")
        self.assertEqual((used, total), (5214, 49140))
        self.assertEqual(
            self.harness._arena_env_doctor_parse_gpu("未检测到"), (None, 0, 0)
        )

    def test_gpu_short_name(self):
        shorten = self.harness._arena_env_doctor_gpu_short_name
        self.assertEqual(shorten("NVIDIA RTX 6000 Ada Generation"), "6000Ada")
        self.assertEqual(shorten("NVIDIA GeForce RTX 4090"), "4090")
        self.assertEqual(shorten("NVIDIA A100-SXM4-80GB"), "A100-SXM4-80GB")

    def test_summary_all_healthy(self):
        healthy, summary, missing = self.harness._arena_env_doctor_summary({
            "lerobot_convert": "0.4.3",
            "lerobot_train": "0.4.3",
            "gpu": "NVIDIA RTX 6000 Ada Generation, 5214, 49140",
            "ffmpeg": "6.1.1",
        })
        self.assertTrue(healthy)
        self.assertEqual(missing, [])
        self.assertEqual(summary, "lerobot 0.4.3 · GPU[6000Ada] 空闲43G · ffmpeg✓")

    def test_summary_missing_lerobot_and_ffmpeg(self):
        healthy, _summary, missing = self.harness._arena_env_doctor_summary({
            "lerobot_convert": "0.4.3",
            "lerobot_train": "未装",
            "gpu": "NVIDIA RTX 6000 Ada Generation, 5214, 49140",
            "ffmpeg": "未装",
        })
        self.assertFalse(healthy)
        self.assertEqual(missing, ["lerobot 0.4.3未装(训练env)", "ffmpeg未装"])

    def test_summary_missing_gpu_and_both_lerobot(self):
        healthy, _summary, missing = self.harness._arena_env_doctor_summary({
            "lerobot_convert": "未装",
            "lerobot_train": "未装",
            "gpu": "未检测到",
            "ffmpeg": "4.4.2",
        })
        self.assertFalse(healthy)
        self.assertEqual(missing, ["lerobot未装", "GPU未检测到"])

    def test_summary_empty_results_keeps_legacy_path(self):
        healthy, summary, missing = self.harness._arena_env_doctor_summary({})
        self.assertTrue(healthy)
        self.assertEqual((summary, missing), ("", []))


class EnvDoctorBuilderTest(unittest.TestCase):
    """命令构造：本机脚本段与远端 ssh 包装都携带环境医生检查。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        arena_repo = Path(self.tmp.name) / "arena"
        (arena_repo / "scripts").mkdir(parents=True)
        (arena_repo / "scripts" / "teleop_vr_openflex.py").write_text("")
        (arena_repo / "scripts" / "run_native_isaac.sh").write_text("#!/bin/sh\n")
        (arena_repo / "scripts" / "run_native_isaac.sh").chmod(0o755)
        fake_python = Path(self.tmp.name) / "python"
        fake_python.write_text("#!/bin/sh\n")
        fake_python.chmod(0o755)
        self.arena_repo = str(arena_repo)
        self.fake_python = str(fake_python)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_script_contains_env_doctor_before_probe(self):
        command = ArenaTeleopCommandBuilder.build_preflight(
            arena_root=self.arena_repo,
            python_path=self.fake_python,
            remote_profile=None,
            env_doctor={
                "conversion_python": "/opt/lerobot/bin/python",
                "training_python": "conda:lerobot",
                "dataset_paths": ["~/data", "~/datasets"],
            },
        )
        self.assertEqual(command.program, "/usr/bin/setsid")
        script = command.arguments[-1]
        doctor_index = script.index(ENV_DOCTOR_LINE_PREFIX)
        probe_index = script.index("ARENA_PREFLIGHT_OK")
        # 医生报告在 isaaclab 探针之前：探针失败也能看到环境明细
        self.assertLess(doctor_index, probe_index)
        self.assertIn(
            f"{ENV_DOCTOR_LINE_PREFIX}lerobot_convert=", script
        )
        self.assertIn(
            f"{ENV_DOCTOR_LINE_PREFIX}lerobot_train=", script
        )
        self.assertIn(f"{ENV_DOCTOR_LINE_PREFIX}which_python=", script)
        self.assertIn(f"{ENV_DOCTOR_LINE_PREFIX}conda_prefix=", script)
        self.assertIn("nvidia-smi --query-gpu=name,memory.used,memory.total", script)
        self.assertIn(f"{ENV_DOCTOR_LINE_PREFIX}ffmpeg=", script)
        self.assertIn(f"{ENV_DOCTOR_LINE_PREFIX}data_dirs=", script)
        self.assertIn("conda run -n lerobot", script)
        # 缺项只标"未装"，不改变退出码（医生段 set +e，结束恢复 set -e）
        self.assertIn("set +e", script)
        self.assertIn("set -e", script)

    def test_local_script_without_env_doctor_keeps_legacy_shape(self):
        command = ArenaTeleopCommandBuilder.build_preflight(
            arena_root=self.arena_repo,
            python_path=self.fake_python,
            remote_profile=None,
        )
        self.assertNotIn(ENV_DOCTOR_LINE_PREFIX, command.arguments[-1])

    def test_remote_command_wraps_env_doctor(self):
        command = ArenaTeleopCommandBuilder.build_preflight(
            arena_root="/remote/arena",
            python_path="/remote/arena/.venv/bin/python",
            remote_profile={"host": "192.0.2.30", "user": "testuser", "port": 22},
            env_doctor={
                "conversion_python": "/remote/lerobot/bin/python",
                "training_python": "/remote/lerobot/bin/python",
                "dataset_paths": ["~/data"],
            },
        )
        self.assertEqual(command.program, "ssh")
        self.assertIn("testuser@192.0.2.30", command.arguments)
        script = command.arguments[-1]
        self.assertIn(f"{ENV_DOCTOR_LINE_PREFIX}lerobot_convert=", script)
        self.assertIn("/remote/lerobot/bin/python", script)
        self.assertIn("~/data", script)

    def test_unconfigured_conversion_python_marks_missing(self):
        command = ArenaTeleopCommandBuilder.build_preflight(
            arena_root=self.arena_repo,
            python_path=self.fake_python,
            remote_profile=None,
            env_doctor={
                "conversion_python": "",
                "training_python": "PATH",
                "dataset_paths": [],
            },
        )
        script = command.arguments[-1]
        self.assertIn(f'echo "{ENV_DOCTOR_LINE_PREFIX}lerobot_convert=未装"', script)
        self.assertIn("command -v python", script)


class EnvDoctorGuiOffscreenTest(unittest.TestCase):
    """本机 case：点真实按钮 → 真 QProcess → 日志含环境医生行。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings_dir = tempfile.TemporaryDirectory()
        self.fixture_root = Path(self.settings_dir.name)
        self.settings = QSettings(
            os.path.join(self.settings_dir.name, "openflex-test.ini"),
            QSettings.Format.IniFormat,
        )
        self.settings.setValue("runtime/mode", "sim")
        self.settings.sync()

        arena_root = self.fixture_root / "arena"
        arena_scripts = arena_root / "scripts"
        arena_scripts.mkdir(parents=True)
        (arena_scripts / "teleop_vr_openflex.py").write_text("")
        arena_launcher = arena_scripts / "run_native_isaac.sh"
        arena_launcher.write_text("#!/bin/sh\nexit 0\n")
        arena_launcher.chmod(0o755)

        fixture_python = self.fixture_root / "python"
        fixture_python.write_text("#!/bin/sh\nexit 0\n")
        fixture_python.chmod(0o755)

        workspace = self.fixture_root / "openflex_ws"
        workspace.mkdir()
        dataset_root = workspace / "datasets" / "lerobot"
        dataset_root.mkdir(parents=True)
        ros_setup = self.fixture_root / "ros-setup.bash"
        underlay_setup = self.fixture_root / "underlay.bash"
        ros_setup.write_text("")
        underlay_setup.write_text("")

        self.profile_dir = Path(self.settings_dir.name) / "simulation_machines"
        profile_store = main_window_module.SimulationMachineProfileStore(
            self.profile_dir
        )
        profile_store.save({
            "id": "local",
            "name": "本机（环境医生测试）",
            "local": True,
            "ros_setup": str(ros_setup),
            "underlay_setup": str(underlay_setup),
            "repo_root": str(self.fixture_root),
            "isaac_path": "",
            "vla_workspace": str(workspace),
            "lerobot_python": str(fixture_python),
            "lerobot_pythonpath": "",
            "dataset_root": str(dataset_root),
            "isaac_lab_python": str(fixture_python),
            "episode_root": "",
            "sim_client_address": "",
            "arena_repo_root": str(arena_root),
            "arena_python_path": str(fixture_python),
            "arena_client_address": "",
            "arena_hdf5_root": "",
        })
        self.window = MainWindow(
            settings=self.settings,
            motor_adapter_factory=_FakeMotorAdapter,
            simulation_profile_directory=self.profile_dir,
        )
        self.window.btn_runtime_mode_simulation.click()

    def tearDown(self):
        self.window.close()
        self.settings_dir.cleanup()

    def _wait_for_preflight(self, timeout_s=120.0):
        # 先让事件循环转起来（页面构建里的 singleShot 都落地），再点按钮
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            self.app.processEvents()
            if self.window.btn_simulation_preflight.isEnabled():
                break
            time.sleep(0.02)
        self.window.btn_simulation_preflight.click()
        self.assertFalse(self.window.btn_simulation_preflight.isEnabled())
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.app.processEvents()
            runner = self.window.arena_preflight_runner
            status = self.window.simulation_connection_status.text()
            if (
                not runner.is_running
                and status not in ("未连接", "检查 Arena 目标…")
                and not status.startswith("Arena")
            ):
                return
            time.sleep(0.05)

    def test_click_preflight_logs_env_doctor_and_summarizes(self):
        self._wait_for_preflight()

        log_text = self.window.simulation_log_view.toPlainText()
        # 环境医生明细行齐全
        self.assertIn("[环境医生] 转换 env lerobot：", log_text)
        self.assertIn("[环境医生] 训练 env lerobot：", log_text)
        self.assertIn("[环境医生] which python：", log_text)
        self.assertIn("[环境医生] CONDA_PREFIX：", log_text)
        self.assertIn("[环境医生] GPU：", log_text)
        self.assertIn("[环境医生] ffmpeg：", log_text)
        self.assertIn("[环境医生] 数据集目录：", log_text)
        # 原始协议行不进日志
        self.assertNotIn("ENVDOCTOR:", log_text)

        status = self.window.simulation_connection_status.text()
        self.assertTrue(
            status.startswith("已连接 · 环境✅ (")
            or status.startswith("已连接 · 环境⚠️ 缺:"),
            f"连接状态行格式不符：{status}",
        )
        self.assertEqual(self.window.simulation_status_label.text(), "Arena 环境就绪")
        self.assertTrue(self.window._arena_preflight_passed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
