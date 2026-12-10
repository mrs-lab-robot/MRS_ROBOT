import json
import os
from pathlib import Path
import queue
import signal
import socket
import socketserver
import threading
import time
import uuid

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication


class VrCollectionBridge(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.prepared = None
        self.phase = 'idle'
        self.phase_started = time.monotonic()
        self.pending_action = ''
        self.instance = uuid.uuid4().hex
        self.version = 0
        self.state_key = None
        self.state = {}
        self.commands = queue.Queue(maxsize=1)
        runtime = os.environ.get('XDG_RUNTIME_DIR', f'/tmp/openflex-vr-{os.getuid()}')
        self.path = Path(os.environ.get('OPENFLEX_VR_COLLECTION_SOCKET',
                                       str(Path(runtime) / 'openflex-vr-collection.sock')))
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.exists():
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(0.2)
                try:
                    probe.connect(str(self.path))
                except (ConnectionRefusedError, FileNotFoundError):
                    self.path.unlink(missing_ok=True)
                else:
                    raise OSError('已有桌面程序提供 VR 采集连接')
        bridge = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(4)
                try:
                    request = json.loads(self.rfile.readline(4096))
                    if request.get('action') == 'status':
                        result = bridge.state
                    else:
                        completed = threading.Event()
                        result = {}
                        bridge.commands.put_nowait((request, completed, result, time.monotonic() + 3))
                        if not completed.wait(3.5):
                            result = {'accepted': False, 'error': '桌面操作超时，请确认采集状态'}
                    self.wfile.write(json.dumps(result, ensure_ascii=False).encode() + b'\n')
                except (OSError, ValueError, queue.Full):
                    return

        self.server = socketserver.ThreadingUnixStreamServer(str(self.path), Handler)
        self.server.daemon_threads = True
        os.chmod(self.path, 0o600)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.button = window._button('准备 VR 采集', 'secondary')
        self.button.setToolTip('在戴头显前检查配置与保存目录，随后可从 VR 开始采集')
        self.button.clicked.connect(self.prepare)
        controls = window.btn_data_collection_start.parentWidget().layout()
        actions = next(controls.itemAt(index).layout() for index in range(controls.count())
                       if controls.itemAt(index).layout()
                       and controls.itemAt(index).layout().indexOf(window.btn_data_collection_start) >= 0)
        actions.insertWidget(1, self.button)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.tick()
        self.timer.start()
        QApplication.instance().aboutToQuit.connect(self.close)

    def close(self):
        self.timer.stop()
        self.server.shutdown()
        self.server.server_close()
        self.path.unlink(missing_ok=True)

    def fingerprint(self):
        window = self.window
        return (
            window.runtime_mode,
            *(getattr(window, name).text().strip() for name in (
                'edit_data_schema', 'edit_data_camera', 'edit_data_repo',
                'edit_data_task', 'edit_data_output_dir')),
            *(getattr(window, name).value() for name in (
                'spin_data_episodes', 'spin_data_fps', 'spin_data_episode_time', 'spin_data_reset_time')),
            tuple(sorted(window._selected_data_source_keys())),
            window.chk_data_display.isChecked(),
        )

    def prepare(self):
        window = self.window
        if window.runtime_mode != 'real' or window._process_running(window._proc_data_collection):
            return
        issue = window._real_control_process_issue()
        if issue:
            window.data_collection_status.setText(issue)
            return
        if not window._on_data_preflight() or not window._confirm_and_prepare_data_collection_target():
            return
        self.prepared = self.fingerprint()
        self.phase = 'ready'
        window._set_data_collection_progress(saved=0, current=0, total=window.spin_data_episodes.value())
        window.data_collection_status.setText('VR 采集已准备 · 戴上头显后点击开始采集')
        self.tick()

    def phase_changed(self, phase):
        labels = {
            '正在启动': 'starting', '录制中': 'recording', '复位中': 'resetting',
            '正在重录': 'rerecording', '已保存': 'saved', '已停止': 'stopped',
            '已结束': 'stopped', '正在保存当前集': 'saving',
            '正在放弃并重录当前集': 'rerecording',
            '采集异常': 'error',
        }
        self.phase = labels.get(phase, self.phase)
        self.version += 1
        self.phase_started = time.monotonic()
        self.pending_action = ''

    def recorder_pid(self):
        process = self.window._proc_data_collection
        if not self.window._process_running(process):
            return None
        group = os.getpgid(int(process.processId()))
        for directory in Path('/proc').iterdir():
            if not directory.name.isdigit():
                continue
            try:
                arguments = (directory / 'cmdline').read_bytes().split(b'\0')
                if (any(Path(os.fsdecode(argument)).name == 'lerobot_record_openflex.py'
                        for argument in arguments[1:3])
                        and os.getpgid(int(directory.name)) == group):
                    return int(directory.name)
            except (OSError, ValueError):
                continue
        return None

    def tick(self):
        window = self.window
        running = window._process_running(window._proc_data_collection)
        if self.prepared is not None and self.prepared != self.fingerprint():
            self.prepared = None
        phase = self.phase
        actions = []
        total = window._data_collection_total_episodes
        saved = window._data_collection_saved_episodes
        current = window._data_collection_current_episode
        if window.runtime_mode != 'real':
            phase = 'unsupported'
        elif not running:
            self.pending_action = ''
            if phase == 'error':
                phase = 'error'
            elif total and saved >= total:
                phase = 'completed'
            elif self.prepared is not None:
                phase = 'ready'
                if (window.btn_data_collection_start.isEnabled()
                        and not Path(window._data_collection_dataset_root()).exists()
                        and getattr(window, '_data_runtime_schema', None)):
                    actions = ['start']
            else:
                phase = 'stopped' if current else 'idle'
        elif self.pending_action:
            phase = self.pending_action
        elif phase == 'recording':
            actions = ['save', 'redo', 'stop']
        elif phase == 'resetting':
            actions = ['next', 'redo', 'stop']
        elif phase in {'starting', 'rerecording', 'saved'}:
            actions = ['stop'] if phase != 'saved' else []
        duration = (window.spin_data_reset_time.value() if phase == 'resetting'
                    else window.spin_data_episode_time.value())
        key = (phase, saved, current, total, tuple(actions), self.prepared is not None,
               int(window._proc_data_collection.processId()) if running else 0)
        if key != self.state_key:
            self.version += 1
            self.state_key = key
        self.button.setEnabled(window.runtime_mode == 'real' and not running)
        self.button.setText('VR 采集已准备' if self.prepared else '准备 VR 采集')
        self.state = {
            'phase': phase, 'revision': f'{self.instance}:{self.version}',
            'saved': saved, 'current': current, 'total': total,
            'elapsed_s': max(0, time.monotonic() - self.phase_started) if running else 0,
            'duration_s': duration, 'actions': actions,
            'message': window.data_collection_status.text(),
        }
        try:
            request, completed, result, deadline = self.commands.get_nowait()
        except queue.Empty:
            return
        try:
            if time.monotonic() > deadline:
                result.update(accepted=False, error='操作已过期，请重新确认采集状态')
            elif request.get('revision') != self.state['revision']:
                result.update(accepted=False, error='采集状态已变化，请重新操作')
            elif request.get('action') not in actions:
                result.update(accepted=False, error='当前阶段不能执行该操作')
            else:
                result.update(self.command(request['action']))
        except (OSError, ValueError) as error:
            result.update(accepted=False, error=str(error))
        finally:
            completed.set()

    def command(self, action):
        window = self.window
        if action == 'start':
            self.prepared = None
            window._vr_collection_start = True
            try:
                window._on_start_data_collection()
            finally:
                window._vr_collection_start = False
            if not window._process_running(window._proc_data_collection):
                return {'accepted': False, 'error': window.data_collection_status.text()}
        elif action == 'stop':
            self.pending_action = 'stopping'
            window._on_stop_data_collection()
        else:
            recorder = self.recorder_pid()
            if recorder is None:
                return {'accepted': False, 'error': '录制进程尚未就绪，请稍后再试'}
            os.kill(recorder, signal.SIGUSR2 if action == 'redo' else signal.SIGUSR1)
            self.pending_action = 'rerecording' if action == 'redo' else 'saving' if action == 'save' else 'starting'
        return {'accepted': True}
