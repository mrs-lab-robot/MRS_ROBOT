"""接线冒烟测试：采集页回合数双向同步"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).parent.parent))

from openflex_gui.main_window import MainWindow


class CollectionRoundsSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        test_tmp = tempfile.mkdtemp(prefix='rounds-sync-test-')
        os.environ['MRS_ROBOT_SIMULATION_CONFIG_DIR'] = os.path.join(test_tmp, 'profiles')
        os.environ['XDG_CONFIG_HOME'] = os.path.join(test_tmp, 'xdg')
        os.makedirs(os.environ['MRS_ROBOT_SIMULATION_CONFIG_DIR'], exist_ok=True)
        os.makedirs(os.environ['XDG_CONFIG_HOME'], exist_ok=True)
        from PySide6.QtCore import QSettings
        settings = QSettings(os.path.join(test_tmp, 'settings.ini'), QSettings.IniFormat)
        self.window = MainWindow(settings=settings)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()

    def test_collection_rounds_sync(self):
        """测试采集页回合数与 Arena 面板双向同步"""
        w = self.window

        # a) 初始同步：页 spin == arena spin == 10
        self.assertEqual(w.collection_total_rounds_spin.value(), 10)
        self.assertEqual(w.arena_control_panel.episode_count_spin.value(), 10)

        # b) 页 spin setValue(15) → arena spin == 15
        w.collection_total_rounds_spin.setValue(15)
        self.assertEqual(w.arena_control_panel.episode_count_spin.value(), 15)

        # c) arena spin setValue(7) → 页 spin == 7
        w.arena_control_panel.episode_count_spin.setValue(7)
        self.assertEqual(w.collection_total_rounds_spin.value(), 7)

        # d) 触觉控件状态：默认不勾且可用
        self.assertFalse(w.sim_tactile_enabled.isChecked())
        self.assertTrue(w.sim_tactile_enabled.isEnabled())


if __name__ == '__main__':
    unittest.main()
