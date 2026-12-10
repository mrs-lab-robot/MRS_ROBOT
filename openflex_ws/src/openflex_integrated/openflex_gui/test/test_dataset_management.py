"""Dataset operation isolation tests; no recorder or robot process is started."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QByteArray, QProcess, QProcessEnvironment
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFrame, QPushButton, QTextEdit, QVBoxLayout, QWidget, QMessageBox

from openflex_gui.dataset_management import build_management_args, OUTPUT_FIELDS

if importlib.util.find_spec('openflex_gui.data_collection_mixin'):
    from openflex_gui import data_collection_mixin as handlers
    from openflex_gui.data_collection_mixin import DataCollectionMixin as Methods
    from openflex_gui.pages.datasets_page import build as build_page
else:
    from openflex_gui import main_window as handlers
    from openflex_gui.main_window import MainWindow as Methods
    build_page = Methods._build_data_management_page


class Signal:
    def connect(self, callback):
        pass


class FakeProcess:
    MergedChannels = QProcess.MergedChannels

    def __init__(self, parent):
        self.readyReadStandardOutput = Signal()
        self.finished = Signal()
        self.running = False

    def setProcessChannelMode(self, mode):
        pass

    def setProcessEnvironment(self, environment):
        pass

    def start(self, program, arguments):
        self.program, self.arguments, self.running = program, arguments, True

    def waitForStarted(self, timeout):
        return True

    def state(self):
        return QProcess.Running if self.running else QProcess.NotRunning

    def readAllStandardOutput(self):
        return QByteArray()

    def deleteLater(self):
        self.running = False


class ProfileStore:
    def load(self):
        return {'local': {'id': 'local', 'name': '本机', 'local': True, 'role': 'local'}}


class Host(QWidget):
    runtime_mode = 'real'
    simulation_profile_store = ProfileStore()
    _on_choose_manage_root_for_machine = lambda self: None
    _on_choose_manage_dataset_for_machine = lambda self: None
    _on_dataset_machine_changed = lambda self, index: None
    _on_hdf5_source_directory_browse = lambda self: None
    _scan_hdf5_source_episodes = lambda self: None
    _start_hdf5_to_lerobot_conversion = lambda self: None
    _process_running = staticmethod(lambda proc: proc is not None and proc.state() != QProcess.NotRunning)
    _ros_process_environment = staticmethod(QProcessEnvironment.systemEnvironment)
    _button = staticmethod(lambda text, style: QPushButton(text))
    _on_choose_manage_root = lambda self: None
    _on_choose_manage_dataset = lambda self: None
    _use_current_collection_dataset = lambda self: None

    def _build_log_panel(self, *args):
        frame, log = QFrame(), QTextEdit()
        QVBoxLayout(frame).addWidget(log)
        return frame, log, None


for name in ('_run_dataset_management', '_set_dataset_management_running', '_append_data_management_log',
             '_on_data_management_output', '_on_data_management_finished', '_update_data_management_defaults'):
    setattr(Host, name, getattr(Methods, name))


class DatasetManagementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.host = Host()
        self.host._proc_data_collection = self.host._proc_data_management = None
        self.page = build_page(self.host)
        self.host.edit_manage_root.setText(self.temp.name)
        self.host.edit_manage_repo.setText('source')
        self.script = str(Path(self.temp.name) / 'manager.sh')
        Path(self.script).write_text('# fixture only; never executed\n')
        config_patch = patch.object(handlers, 'DATASET_MANAGEMENT_CONFIG_PATH', Path(self.temp.name) / 'management.yaml')
        config_patch.start()
        self.addCleanup(config_patch.stop)

    def tearDown(self):
        self.page.close()
        self.host.close()
        self.temp.cleanup()

    def fill(self, command):
        h = self.host
        if command == 'modify-task':
            h.edit_manage_modify_repo.setText('task_v2'); h.edit_manage_task.setText('new task')
        elif command == 'delete-episodes':
            h.edit_manage_delete_repo.setText('drop_v2'); h.edit_manage_episodes.setText('0,2-3')
        elif command == 'split':
            h.edit_manage_splits.setText('{"train": [0], "val": [1]}')
        elif command == 'merge':
            h.edit_manage_merge_repo.setText('merged_v2'); h.edit_manage_merge_inputs.setText('a,b')

    def args(self, command):
        return build_management_args(self.host, command, self.script)

    def start(self, command, answer=QMessageBox.Yes):
        with patch.object(handlers, '_DATASET_MANAGER_SCRIPT', self.script), \
             patch.object(handlers, 'QProcess', FakeProcess), \
             patch.object(QMessageBox, 'question', return_value=answer):
            self.host._run_dataset_management(command)

    def test_examples_are_gray_placeholders_and_not_values(self):
        for attribute in (*OUTPUT_FIELDS.values(), 'edit_manage_task', 'edit_manage_episodes',
                          'edit_manage_splits', 'edit_manage_merge_inputs'):
            field = getattr(self.host, attribute)
            self.assertEqual(field.text(), '')
            self.assertTrue(field.placeholderText())
            self.assertEqual(field.palette().color(QPalette.PlaceholderText).name(), '#8a8f98')

    def test_each_command_does_not_read_other_operations_fields(self):
        allowed = {
            'modify-task': {'edit_manage_modify_repo', 'edit_manage_task'},
            'delete-episodes': {'edit_manage_delete_repo', 'edit_manage_episodes'},
            'split': {'edit_manage_splits'},
            'merge': {'edit_manage_merge_repo', 'edit_manage_merge_inputs'},
        }
        fields = set().union(*allowed.values())
        for command, own in allowed.items():
            with self.subTest(command=command):
                self.fill(command)
                saved = {name: getattr(self.host, name) for name in fields - own}
                for name in saved:
                    setattr(self.host, name, Mock(text=Mock(side_effect=AssertionError(f'read unrelated {name}'))))
                repo = self.host.edit_manage_repo
                if command == 'merge':
                    self.host.edit_manage_repo = Mock(text=Mock(side_effect=AssertionError('merge read source box')))
                try:
                    args = self.args(command)
                    self.assertEqual(args[1], command)
                    expected = {'modify-task': '--new_task', 'delete-episodes': '--episode_indices',
                                'split': '--splits', 'merge': '--repo_ids'}
                    self.assertIn(expected[command], args)
                    for other in set(expected.values()) - {expected[command]}:
                        self.assertNotIn(other, args)
                finally:
                    self.host.edit_manage_repo = repo
                    for name, field in saved.items():
                        setattr(self.host, name, field)

    def test_all_three_operations_need_their_own_output_name(self):
        for command, attribute in OUTPUT_FIELDS.items():
            self.fill(command)
            getattr(self.host, attribute).clear()
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, '重新输入'):
                self.args(command)

    def test_start_consumes_only_selected_name_and_requires_reentry(self):
        for command, attribute in OUTPUT_FIELDS.items():
            for other in OUTPUT_FIELDS:
                self.fill(other)
            before = {name: getattr(self.host, name).text() for name in OUTPUT_FIELDS.values()}
            self.start(command)
            proc = self.host._proc_data_management
            self.assertIsNotNone(proc)
            self.assertEqual(proc.arguments[1], command)
            self.assertEqual(getattr(self.host, attribute).text(), '')
            for other, value in before.items():
                if other != attribute:
                    self.assertEqual(getattr(self.host, other).text(), value)
            self.host._on_data_management_finished(0, None, proc)
            self.start(command)
            self.assertIsNone(self.host._proc_data_management)

    def test_split_has_no_new_repo_argument_and_is_not_prefilled(self):
        with self.assertRaisesRegex(ValueError, '填写分割配置'):
            self.args('split')
        self.fill('split')
        args = self.args('split')
        self.assertNotIn('--new_repo_id', args)
        self.assertEqual(json.loads(args[args.index('--splits') + 1]), {'train': [0], 'val': [1]})

    def test_existing_outputs_rejected_before_process_or_confirmation(self):
        self.fill('modify-task')
        target = Path(self.temp.name) / 'task_v2'
        target.mkdir(); (target / 'keep').write_text('original')
        with patch.object(handlers, '_DATASET_MANAGER_SCRIPT', self.script), \
             patch.object(handlers, 'QProcess', FakeProcess), \
             patch.object(QMessageBox, 'question') as confirmation:
            self.host._run_dataset_management('modify-task')
            confirmation.assert_not_called()
        self.assertIsNone(self.host._proc_data_management)
        self.assertEqual((target / 'keep').read_text(), 'original')

    def test_split_rejects_existing_target(self):
        self.fill('split')
        (Path(self.temp.name) / 'source_val').mkdir()
        with self.assertRaisesRegex(ValueError, 'source_val'):
            self.args('split')

    def test_invalid_split_logs_json_location_and_input_without_starting(self):
        self.host.edit_manage_splits.setText("{'train':[0], 'val':[1]}")
        self.start('split')
        text = self.host.data_management_log.toPlainText()
        self.assertIn('不是合法 JSON', text)
        self.assertIn('第 1 行', text)
        self.assertIn('train', text)
        self.assertIsNone(self.host._proc_data_management)

    def test_confirmation_cancel_keeps_output_name(self):
        self.fill('modify-task')
        self.start('modify-task', QMessageBox.No)
        self.assertEqual(self.host.edit_manage_modify_repo.text(), 'task_v2')
        self.assertIsNone(self.host._proc_data_management)

    def test_buttons_remain_blue_until_finish_and_then_gray(self):
        self.fill('modify-task')
        self.start('modify-task')
        proc = self.host._proc_data_management
        for command, button in self.host.dataset_management_buttons.items():
            self.assertEqual(button.property('datasetManagementRunning'), command == 'modify-task')
            self.assertFalse(button.isEnabled())
        self.host._on_data_management_finished(1, None, proc)
        for button in self.host.dataset_management_buttons.values():
            self.assertFalse(button.property('datasetManagementRunning'))
            self.assertTrue(button.isEnabled())


if __name__ == '__main__':
    unittest.main()
