"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path

import subprocess

from PySide6.QtCore import QCoreApplication, QProcess, QTimer
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QComboBox, QLayout

from ..constants import SENSOR_CAMERA_PROFILES, ARENA_CAPTURE_API_PORT
from ..main_window import (
    ArenaControlPanel,
    ArenaRuntimeController,
    PAGE_SENSORS,
    QCheckBox,
    QFont,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
    Qt,
    StatusDot,
)

from .navigation_card import NavigationCard


# ── 语音控制：一键启动 / 停止 ──────────────────────────────────
# 控制台可能从源码目录运行，也可能从 install/ 运行；不能再用 __file__
# 的层级推算主仓根目录。默认取 $HOME/openflex_all，可用环境变量覆盖。
OPENFLEX_ROOT = Path(os.environ.get("MRS_OPENFLEX_ROOT", str(Path.home() / "openflex_all")))
VOICE_ASSISTANT_SCRIPT = str(OPENFLEX_ROOT / "MRS_ROBOT_voice" / "start_voice.sh")
VOICE_CONTROL_SOCKET = str(OPENFLEX_ROOT / "MRS_ROBOT_voice" / ".runtime" / "voice-control.sock")

# ── 动作示教录制 / 回放（统一走主仓 openflex_action_bridge）──
MOTIONS_DIR = os.environ.get(
    "MRS_MOTIONS_DIR", str(Path.home() / "respeaker_fw" / "motions")
)
MOTION_INDEX_FILE = os.path.join(MOTIONS_DIR, "index.json")
MOTION_TMP_FILE = "/tmp/motion_rec_tmp.json"
MOTION_ARM_JOINTS = 7
# 示教动作回放速度（助手读取）
MOTION_SPEED_FILE = "/tmp/motion_playback_speed"
# 外部急停信号（助手 0.5 秒轮询一次）
ESTOP_FILE = "/tmp/openflex_estop"
# 主仓动作服务的入口；与 voice.local.toml 的 actions.socket_path 保持一致。
MOTION_RECORDER_ARGS = ["run", "openflex_action_bridge", "motion_recorder"]
MOTION_PLAY_ARGS = ["run", "openflex_action_bridge", "motion_play"]
MOTION_BRIDGE_SOCKET = os.environ.get(
    "MRS_ACTION_SOCKET",
    str(OPENFLEX_ROOT / ".runtime" / "head-actions" / "socket" / "bridge.sock"),
)
def _motion_bridge_alive(socket_path: str) -> bool:
    """检查动作 bridge 的 Unix socket 是否能正常响应 /status。"""
    if not os.path.exists(socket_path):
        return False
    sock = QLocalSocket()
    sock.connectToServer(socket_path)
    if not sock.waitForConnected(250):
        sock.abort()
        return False
    try:
        sock.write(b"GET /status HTTP/1.0\r\nHost: localhost\r\n\r\n")
        sock.flush()
        if not sock.waitForReadyRead(500):
            return False
        data = bytes(sock.readAll())
        first_line = data.split(b"\r\n", 1)[0]
        return b"200" in first_line and b'"status"' in data
    except Exception:  # noqa: BLE001
        return False
    finally:
        sock.disconnectFromServer()


def ensure_action_bridge(win) -> bool:
    """回放前确保主仓动作 bridge 已启动；首次点击时自动拉起。"""
    if _motion_bridge_alive(MOTION_BRIDGE_SOCKET):
        return True
    proc = getattr(win, '_motion_bridge_proc', None)
    if proc is None or proc.state() == QProcess.NotRunning:
        main_setup = OPENFLEX_ROOT / 'openflex_ws' / 'install' / 'setup.bash'
        socket_dir = os.path.dirname(MOTION_BRIDGE_SOCKET)
        command = (
            'set +u; '
            f'mkdir -p {shlex.quote(socket_dir)} && '
            f'chmod 700 {shlex.quote(socket_dir)} 2>/dev/null || true; '
            'source /opt/ros/humble/setup.bash && '
            f'source {shlex.quote(str(main_setup))} && '
            'exec ros2 run openflex_action_bridge action_bridge --ros-args '
            f'-p socket_path:={shlex.quote(MOTION_BRIDGE_SOCKET)}'
        )
        proc = QProcess(win)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.setProcessEnvironment(win._ros_process_environment())
        proc.readyReadStandardOutput.connect(
            lambda p=proc: win._append_log(
                bytes(p.readAllStandardOutput()).decode(errors='replace')))
        proc.finished.connect(
            lambda code, status: win._log_err(f'动作 bridge 退出（code={code}）')
            if code != 0 else win._log('动作 bridge 已退出'))
        proc.start('setsid', ['--wait', 'bash', '-c', command])
        if not proc.waitForStarted(3000):
            win._log_err('动作 bridge 启动失败（检查 openflex_action_bridge 是否已安装）')
            proc.deleteLater()
            return False
        win._motion_bridge_proc = proc
        win._log('动作 bridge 启动中...')
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if _motion_bridge_alive(MOTION_BRIDGE_SOCKET):
            win._log_ok('动作 bridge 已就绪')
            return True
        QCoreApplication.processEvents()
        time.sleep(0.1)
    win._log_err(
        f'动作 bridge 未就绪：{MOTION_BRIDGE_SOCKET}；请检查主仓动作包和整机控制')
    return False


def _motion_safe_key(name):
    """把动作名转成安全文件名。"""
    keep = []
    for ch in name:
        keep.append(ch if (ch.isalnum() or ch in "-_") else "_")
    key = "".join(keep).strip("_")
    return key or "motion"


def _motion_save(win, name, phrases):
    """把 /tmp 里录好的轨迹存进动作库，并更新 index.json。

    动作库格式与 ~/respeaker_fw/motion_lib.py 保持一致：
      index.json = {key: {name, file, arm, duration, phrases}}
      动作文件   = {name, arm, duration, phrases, keyframes:[{t, joints, gripper}]}
    """
    if not os.path.isfile(MOTION_TMP_FILE):
        win._log_err('没有录制数据（%s 不存在）' % MOTION_TMP_FILE)
        return None
    try:
        with open(MOTION_TMP_FILE, encoding='utf-8') as f:
            payload = json.load(f)
    except Exception as exc:  # noqa: BLE001
        win._log_err(f'读取录制数据失败：{exc}')
        return None

    kfs = payload.get('keyframes') or []
    if not kfs:
        win._log_err('录制数据为空')
        return None

    # 自动选活动幅度更大的那条手臂
    arm = 'left'
    spans = {}
    for side in ('left', 'right'):
        vals = [k[side]['joints'] for k in kfs if side in k]
        if vals:
            spans[side] = sum(max(v[i] for v in vals) - min(v[i] for v in vals)
                              for i in range(MOTION_ARM_JOINTS))
    if spans:
        arm = max(spans, key=spans.get)

    frames = [{'t': round(k['t'], 4), 'joints': k[arm]['joints'],
               'gripper': k[arm]['gripper']} for k in kfs if arm in k]
    if not frames:
        win._log_err(f'{arm} 手臂没有录到数据')
        return None

    os.makedirs(MOTIONS_DIR, exist_ok=True)
    try:
        with open(MOTION_INDEX_FILE, encoding='utf-8') as f:
            index = json.load(f)
        if not isinstance(index, dict):
            index = {}
    except Exception:  # noqa: BLE001
        index = {}

    key = _motion_safe_key(name)
    base, n = key, 2
    while key in index:
        key = f'{base}_{n}'
        n += 1

    data = {'name': name, 'arm': arm, 'duration': round(frames[-1]['t'], 3),
            'phrases': phrases, 'keyframes': frames}
    path = os.path.join(MOTIONS_DIR, key + '.json')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        index[key] = {'name': name, 'file': key + '.json', 'arm': arm,
                      'duration': data['duration'], 'phrases': phrases}
        with open(MOTION_INDEX_FILE, 'w', encoding='utf-8') as f:
            json.dump(index, f, ensure_ascii=False, indent=1)
    except Exception as exc:  # noqa: BLE001
        win._log_err(f'保存动作失败：{exc}')
        return None

    win._log_ok(f'动作已保存：{name}（{arm} 臂，{len(frames)} 关键帧，'
                f'{data["duration"]:.1f}s）→ {path}')
    win._log(f'触发词：{"、".join(phrases)}')
    try:
        win._motion_refresh_list()      # 新动作立刻出现在「动作回放」下拉里
    except Exception:  # noqa: BLE001
        pass
    return key


def _motion_proc_output(win):
    """读录制器输出；收到 SAVED 就弹对话框命名并入库。"""
    proc = getattr(win, '_motion_proc', None)
    if proc is None:
        return
    data = bytes(proc.readAllStandardOutput()).decode(errors='replace')
    for line in data.splitlines():
        line = line.strip()
        if line.startswith('SAVED'):
            parts = line.split()
            frames = int(parts[2]) if len(parts) > 2 else 0
            secs = float(parts[3]) if len(parts) > 3 else 0.0
            win._log(f'录制完成：{frames} 帧，{secs:.1f} 秒')
            _motion_prompt_save(win)
        elif line == 'EMPTY':
            win._log_err('没录到数据（手臂没动，或整机控制没启动）')
            win._motion_set_buttons(idle=True)
        elif line == 'READY':
            pass


def _motion_prompt_save(win):
    """弹两个对话框：动作名称 + 触发词，然后存入动作库。"""
    from PySide6.QtWidgets import QInputDialog

    name, ok = QInputDialog.getText(win, '保存动作', '动作名称（例如：挥手）：')
    if not ok or not name.strip():
        win._log('已取消保存动作')
        win._motion_set_buttons(idle=True)
        return
    name = name.strip()

    default_phrases = name + '，' + name + '一下'
    text, ok2 = QInputDialog.getText(
        win, '语音触发词',
        '用哪些说法可以触发这个动作？（用中文逗号或英文逗号分隔）',
        text=default_phrases)
    if not ok2 or not text.strip():
        phrases = [name]
    else:
        phrases = [p.strip() for p in text.replace('，', ',').split(',') if p.strip()]
        if not phrases:
            phrases = [name]

    _motion_save(win, name, phrases)
    win._motion_set_buttons(idle=True)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('controlPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(18)
    # 让页面最小高度跟随内容，窗口变矮时由外层滚动区接管，
    # 避免语音与动作卡片被直接裁掉。
    root.setSizeConstraint(QLayout.SetMinimumSize)

    title = QLabel('整机控制')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('按启动顺序完成 CAN、执行器检查，再启动整机控制。')
    subtitle.setObjectName('pageSubtitle')
    self.control_page_title = title
    self.control_page_subtitle = subtitle
    root.addWidget(title)
    root.addWidget(subtitle)

    self.simulation_control_panel = self._build_simulation_control_panel()
    root.addWidget(self.simulation_control_panel, 1)

    local_machine_profile = self.simulation_targets['local']
    active_machine_profile = self.simulation_targets.get(
        self.simulation_target_combo.currentData(), local_machine_profile
    )
    configured_arena_root = str(active_machine_profile.get('arena_repo_root', '')).strip()
    configured_path = Path(configured_arena_root).expanduser()
    arena_repo_root = configured_arena_root
    if (
        configured_path.is_dir()
        and not (configured_path / 'scripts' / 'teleop_vr_openflex.py').is_file()
        and (configured_path / 'arena_benchmark' / 'scripts' / 'teleop_vr_openflex.py').is_file()
    ):
        arena_repo_root = str(configured_path / 'arena_benchmark')
    arena_python_path = active_machine_profile.get('arena_python_path', '')
    if not str(arena_python_path).strip() and arena_repo_root:
        candidate_python = Path(arena_repo_root).expanduser() / '.venv' / 'bin' / 'python'
        if candidate_python.is_file():
            arena_python_path = str(candidate_python)
    local_configured_root = str(local_machine_profile.get('arena_repo_root', '')).strip()
    local_path = Path(local_configured_root).expanduser()
    local_catalog_root = local_path / 'arena_benchmark' if (
        local_path.is_dir()
        and (local_path / 'arena_benchmark' / 'configs').is_dir()
    ) else local_path
    self.arena_control_panel = ArenaControlPanel(
        arena_repo_root,
        arena_python_path,
        catalog_repo_root=str(local_catalog_root),
        catalog_additional_roots=(
            str(local_catalog_root / 'configs'),
        ),
        parent=self,
    )
    # Graceful shutdown endpoint; for remote targets the SSH -L tunnel makes the
    # remote loopback port reachable at this same local address.
    self.arena_kit_runner.set_app_stop_url(
        f"http://127.0.0.1:{ARENA_CAPTURE_API_PORT}/api/v1/session/stop"
    )
    self.arena_runtime_controller = ArenaRuntimeController(
        repo_path_getter=lambda: self.arena_control_panel.repo_root,
        python_path_getter=lambda: self.arena_control_panel.python_path,
        settings=self.settings,
        kit_runner=self.arena_kit_runner,
        ros_runner=self.arena_ros_runner,
        openflex_setup_path=lambda: self.simulation_targets['local']['underlay_setup'],
        ros_setup_getter=lambda: self.simulation_targets['local']['ros_setup'],
        ros_domain_id_getter=lambda: self.ros_domain_id,
        log=self._append_simulation_log,
        refresh_buttons=self._refresh_simulation_task_buttons,
        task_yaml_path_getter=lambda: self.arena_control_panel.selected_task_yaml_path,
        scene_yaml_path_getter=lambda: self.arena_control_panel.selected_scene_yaml_path,
        task_id_getter=lambda: self.arena_control_panel.selected_native_task_id,
        scene_id_getter=lambda: self.arena_control_panel.selected_scene_id,
        random_seed_getter=lambda: self.arena_control_panel.random_seed,
        episodes_getter=lambda: self.arena_control_panel.episode_count_spin.value(),
        session_metadata_path_getter=lambda: (
            str(Path(self.simulation_targets.get(
                self.simulation_target_combo.currentData(), {}
            ).get('arena_hdf5_root', '') or 'outputs/datasets') / 'session.json')
        ),
        enable_cameras_getter=lambda: (
            any(self.sim_camera_controls[key]['enabled'].isChecked()
                for key in self.sim_camera_controls)
            if hasattr(self, 'sim_camera_controls') else True
        ),
        record_image_hz_getter=lambda: (
            float(SENSOR_CAMERA_PROFILES.get(
                self.sim_camera_profile.currentData(), {}
            ).get('fps', 15.0))
            if hasattr(self, 'sim_camera_profile') and self.sim_camera_profile.currentData()
            else 15.0
        ),
        synthetic_vr_getter=lambda: self._arena_synthetic_input(),
        machine_profile_getter=lambda: self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ),
        local_repo_path_getter=lambda: self.arena_control_panel.repo_root,
        yaml_catalog_root_getter=lambda: self.arena_control_panel.catalog_environments_root,
        headless_getter=lambda: self.sim_headless_check.isChecked(),
        webrtc_getter=lambda: self.sim_webrtc_check.isChecked(),
        render_hz_getter=lambda: self.sim_render_spin.value(),
        physics_hz_getter=lambda: self.sim_physics_spin.value(),
        record_dir_getter=lambda: self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ).get('arena_hdf5_root', '') or None,
        data_mode_getter=lambda: self.data_mode_combo.currentData(),
        lidar_enabled_getter=lambda: self.sim_sensor_configuration_controls[
            'lidar'
        ]['enabled'].isChecked(),
        client_address_getter=lambda: self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ).get('arena_client_address') or self.simulation_targets.get(
            self.simulation_target_combo.currentData(), {}
        ).get('sim_client_address', ''),
        reset_randomization_getter=lambda: self.arena_control_panel.reset_randomization,
        runtime_state_changed=lambda component, state: self._on_arena_task_state_changed(
            'Arena Kit' if component == 'kit' else 'Arena ROS 桥', state
        ),
    )
    self.arena_control_panel.start_all_button.clicked.connect(self._on_arena_start_all)
    self.arena_control_panel.classic_sim_import_button.clicked.connect(
        self._on_arena_import_to_classic_sim
    )
    self.arena_control_panel.start_kit_button.clicked.connect(self._on_arena_start_kit)
    self.arena_control_panel.start_ros_button.clicked.connect(self._on_arena_start_ros)
    self.arena_control_panel.stop_kit_button.clicked.connect(self._on_arena_stop_kit)
    self.arena_control_panel.stop_ros_button.clicked.connect(self._on_arena_stop_ros)
    self.arena_control_panel.stop_all_button.clicked.connect(self._on_arena_stop_all)
    self.arena_control_panel.seed_mode_combo.currentIndexChanged.connect(
        lambda _index: self._on_arena_scene_task_changed()
    )
    self.arena_control_panel.seed_spin.valueChanged.connect(
        lambda _value: self._on_arena_scene_task_changed()
    )
    self.arena_control_panel.episode_count_spin.valueChanged.connect(
        lambda _value: self._on_arena_scene_task_changed()
    )
    # Compatibility aliases keep the existing runner and UI tests stable.
    self.arena_repo_edit = self.arena_control_panel.repo_path_edit
    self.arena_python_edit = self.arena_control_panel.python_path_edit
    self.btn_arena_browse = self.arena_control_panel.browse_button
    self.arena_kit_status = self.arena_control_panel.kit_status
    self.arena_ros_status = self.arena_control_panel.ros_status
    self.btn_arena_start_all = self.arena_control_panel.start_all_button
    self.btn_arena_start_kit = self.arena_control_panel.start_kit_button
    self.btn_arena_start_ros = self.arena_control_panel.start_ros_button
    self.btn_arena_stop_all = self.arena_control_panel.stop_all_button
    # ArenaControlPanel 的子面板已经分散到各个页面：
    # - configuration_panel: 在仿真配置页面（或机器配置对话框，待确认）
    # - selection_panel: 在任务配置页面
    # - launch_panel: 未使用，其功能已被数据采集页面的自定义启动控件替代
    # - episode_count_spin: 从selection_panel移到数据采集页面
    # sensor_panel 已彻底删除，相机状态改走每路相机控件聚合
    # 所以不需要在整机控制页面显示整个 arena_control_panel
    # 但保留对象引用，因为其他地方需要访问其属性和控件
    #
    # 关键：必须先隐藏再处理子面板，避免在子面板reparent过程中短暂显示
    self.arena_control_panel.setVisible(False)
    self.arena_control_panel.hide()

    self.simulation_log_panel, self.simulation_log_view, _ = self._build_log_panel(
        '仿真运行日志', 'simulationLogCard', 'simulationLog',
        '当前运行模式的启动输出、错误和进程状态会显示在这里。',
    )
    root.addWidget(self.simulation_log_panel, 1)

    splitter = QSplitter(Qt.Horizontal)
    splitter.setChildrenCollapsible(False)
    self.control_splitter = splitter
    self._control_layout_vertical = False
    root.addWidget(splitter, 1)

    workflow = QFrame()
    workflow.setObjectName('controlWorkflow')
    # 整机控制流程卡片随左列一起收窄；高度按内容展开，不随 splitter 拉伸。
    workflow.setMinimumWidth(360)
    workflow.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    workflow_layout = QVBoxLayout(workflow)
    workflow_layout.setContentsMargins(0, 0, 0, 0)
    workflow_layout.setSpacing(0)

    workflow_header = QFrame()
    workflow_header.setObjectName('panelHeader')
    workflow_header_layout = QHBoxLayout(workflow_header)
    workflow_header_layout.setContentsMargins(20, 17, 20, 16)
    workflow_header_layout.setSpacing(12)
    workflow_title_layout = QVBoxLayout()
    workflow_title_layout.setContentsMargins(0, 0, 0, 0)
    workflow_title_layout.setSpacing(5)
    workflow_title = QLabel('整机控制')
    workflow_title.setObjectName('panelTitle')
    workflow_title.setFont(QFont('Sans', 15, QFont.Bold))
    workflow_copy = QLabel('日常使用只需一键启动、停止和参考标定；故障排查可展开高级控制')
    workflow_copy.setObjectName('panelCopy')
    workflow_title_layout.addWidget(workflow_title)
    workflow_title_layout.addWidget(workflow_copy)
    workflow_header_layout.addLayout(workflow_title_layout)
    workflow_header_layout.addStretch(1)
    workflow_layout.addWidget(workflow_header)

    self.dot_can = StatusDot()
    self.btn_enable_can = self._button('启用全部 CAN', 'primary')
    self.btn_enable_can.clicked.connect(self._on_enable_can)
    self.btn_disable_can = self._button('禁用全部', 'danger')
    self.btn_disable_can.clicked.connect(self._on_disable_can)
    self.can_step = self._build_control_step(
        '1', 'CAN 总线', '先启用并确认 can0–can5 接口', self.dot_can,
        (self.btn_enable_can, self.btn_disable_can),
        {'idle': '待启动', 'running': '通道在线', 'error': '接口异常'},
    )
    workflow_layout.addWidget(self.can_step)

    self.dot_status = StatusDot()
    self.btn_status = self._button('检查全部状态', 'secondary')
    self.btn_status.clicked.connect(self._on_check_status)
    self.status_step = self._build_control_step(
        '2', '电机状态', '检查全部控制器、节点和电机反馈', self.dot_status,
        (self.btn_status,),
        {'idle': '待检查', 'running': '检查中', 'error': '状态异常'},
    )
    workflow_layout.addWidget(self.status_step)

    self.dot_bringup = StatusDot()
    self.btn_bringup_start = self._button('启动整机控制', 'primary')
    self.btn_bringup_start.clicked.connect(self._on_start_bringup)
    self.btn_hand_mode = self._button('夹爪', 'secondary')
    self.btn_hand_mode.setObjectName('handModeButton')
    self.btn_hand_mode.setCheckable(True)
    self.btn_hand_mode.setToolTip('切换为灵巧手模式')
    self.btn_hand_mode.toggled.connect(self._on_hand_mode_toggled)
    workflow_header_layout.addWidget(self.btn_hand_mode, 0, Qt.AlignTop)
    self.btn_advanced_controls = QToolButton()
    self.btn_advanced_controls.setText('高级/手动控制')
    self.btn_advanced_controls.setCheckable(True)
    self.btn_advanced_controls.setToolTip('展开 CAN、状态、单独 VR、手套和桥接等手动控制')
    workflow_header_layout.addWidget(self.btn_advanced_controls, 0, Qt.AlignTop)
    self.btn_bringup_stop = self._button('停止整机', 'danger')
    self.btn_bringup_stop.setEnabled(False)
    self.btn_bringup_stop.clicked.connect(self._on_stop_bringup)
    self.btn_bringup_vr_start = self._button('启动整机+VR控制', 'primary')
    self.btn_bringup_vr_start.setToolTip(
        '一键启动网页服务、CAN、状态检查、整机、VR和灵巧手；不包含相机图传'
    )
    self.btn_bringup_vr_start.clicked.connect(self._on_start_bringup_vr)
    self.btn_bringup_vr_stop = self._button('停止整机+VR控制', 'danger')
    self.btn_bringup_vr_stop.setEnabled(False)
    self.btn_bringup_vr_stop.clicked.connect(self._on_stop_bringup_vr)
    self.bringup_step = self._build_control_step(
        '3', '启动整机控制', '加载全部控制器并进入可操作状态', self.dot_bringup,
        (
            self.btn_bringup_start,
            self.btn_bringup_stop,
            self.btn_bringup_vr_start,
            self.btn_bringup_vr_stop,
        ),
        {'idle': '待启动', 'running': '运行中', 'error': '启动异常'},
        primary=True,
    )
    workflow_layout.addWidget(self.bringup_step)

    self.o6_hand_panel = QFrame()
    self.o6_hand_panel.setObjectName('o6HandPanel')
    hand_layout = QVBoxLayout(self.o6_hand_panel)
    hand_layout.setContentsMargins(18, 14, 18, 14)
    hand_layout.setSpacing(8)
    hand_header = QHBoxLayout()
    hand_title = QLabel('灵巧手控制')
    hand_title.setFont(QFont('Sans', 14, QFont.Bold))
    hand_header.addWidget(hand_title)
    hand_header.addStretch(1)
    hand_header.addWidget(QLabel('HIGVR 手套 → O6 手指；VR 手柄 → 双臂'))
    hand_layout.addLayout(hand_header)
    hand_hint = QLabel(
        '启动整机+VR控制时会自动启动手套数据和 HIGVR→O6 桥接。'
        '“VR参考标定”只记录手柄相对参考位，不写入电机零位。'
    )
    hand_hint.setWordWrap(True)
    hand_layout.addWidget(hand_hint)

    self.dot_higvr = StatusDot()
    self.btn_higvr_start = self._button('启动HIGVR手套', 'secondary')
    self.btn_higvr_start.clicked.connect(self._on_start_higvr)
    self.btn_higvr_stop = self._button('停止手套', 'danger')
    self.btn_higvr_stop.setEnabled(False)
    self.btn_higvr_stop.clicked.connect(self._on_stop_higvr)
    self.higvr_step = self._build_control_step(
        '手套', 'HIGVR输入', '读取左右手套的手指数据', self.dot_higvr,
        (self.btn_higvr_start, self.btn_higvr_stop),
        {'idle': '待启动', 'running': '数据中', 'error': '输入异常'},
    )
    hand_layout.addWidget(self.higvr_step)
    self.higvr_step.setVisible(False)

    self.dot_hand_bridge = StatusDot()
    self.btn_hand_bridge_start = self._button('启动手桥', 'secondary')
    self.btn_hand_bridge_start.clicked.connect(self._on_start_hand_bridge)
    self.btn_hand_bridge_stop = self._button('停止手桥', 'danger')
    self.btn_hand_bridge_stop.setEnabled(False)
    self.btn_hand_bridge_stop.clicked.connect(self._on_stop_hand_bridge)
    self.hand_bridge_step = self._build_control_step(
        '桥接', 'HIGVR→O6', '把手套数据转换为 O6 手指命令', self.dot_hand_bridge,
        (self.btn_hand_bridge_start, self.btn_hand_bridge_stop),
        {'idle': '待启动', 'running': '桥接中', 'error': '桥接异常'},
    )
    hand_layout.addWidget(self.hand_bridge_step)
    self.hand_bridge_step.setVisible(False)

    hand_actions = QHBoxLayout()
    self.btn_vr_reference_capture = self._button('VR参考标定', 'secondary')
    self.btn_vr_reference_capture.setToolTip(
        '双手柄放在自然中位、机器人保持静止后点击；不修改电机零位'
    )
    self.btn_vr_reference_capture.clicked.connect(self._on_capture_vr_reference)
    hand_actions.addWidget(self.btn_vr_reference_capture)
    hand_actions.addStretch(1)
    hand_layout.addLayout(hand_actions)
    self.o6_hand_panel.setVisible(False)
    # Keep the workflow card at its content height; spare column space
    # belongs below the cards so the VR panel stays directly underneath.

    left_column = QFrame()
    left_column.setObjectName('controlLeftColumn')
# 左列（整机控制流程 + VR/语音卡片）收窄，把空间让给右侧运行诊断。
    left_column.setMinimumWidth(470)
    left_column_layout = QVBoxLayout(left_column)
    left_column_layout.setContentsMargins(0, 0, 0, 0)
    left_column_layout.setSpacing(12)
    left_column_layout.setSizeConstraint(QLayout.SetMinimumSize)
    left_column_layout.addWidget(workflow)
    left_column_layout.addWidget(self.o6_hand_panel)

    right_column = QFrame()
    right_column.setObjectName('controlRightColumn')
# 运行诊断列保持原宽度，左列收窄后由 splitter 自动补足。
    right_column.setMinimumWidth(360)
    right_column_layout = QVBoxLayout(right_column)
    right_column_layout.setContentsMargins(0, 0, 0, 0)
    right_column_layout.setSpacing(0)
    right_column_layout.setSizeConstraint(QLayout.SetMinimumSize)

    vr_card = QFrame()
    vr_card.setObjectName('vrCard')
    vr_layout = QVBoxLayout(vr_card)
    vr_layout.setContentsMargins(18, 17, 18, 18)
    vr_layout.setSpacing(9)
    vr_kicker = QLabel('OPENXR')
    vr_kicker.setObjectName('kicker')
    vr_title = QLabel('VR 遥操作')
    vr_title.setObjectName('cardTitle')
    vr_copy = QLabel('控制双臂、头部、升降台与可选底盘。')
    vr_copy.setObjectName('cardCopy')
    vr_copy.setWordWrap(True)
    self.dot_vr = StatusDot()
    vr_status_row = QHBoxLayout()
    vr_status = QLabel()
    vr_status.setObjectName('statusText')
    self.dot_vr.bind_status_label(vr_status, {
        'idle': '设备待启动',
        'running': '运行中',
        'error': '连接异常',
    })
    vr_status_row.addWidget(self.dot_vr)
    vr_status_row.addWidget(vr_status)
    vr_status_row.addStretch(1)
    self.chk_vr_chassis = QCheckBox('VR 控制底盘速度')
    self.chk_vr_chassis.setChecked(True)
    self.chk_vr_chassis.setToolTip('勾选后使用 VR 发来的底盘线速度/角速度上限')
    self.btn_vr_start = self._button('启动 VR', 'primary')
    self.btn_vr_start.clicked.connect(self._on_start_vr)
    self.btn_vr_stop = self._button('停止', 'secondary')
    self.btn_vr_stop.setEnabled(False)
    self.btn_vr_stop.clicked.connect(self._on_stop_vr)
    btn_video_settings = self._button('图传设置', 'secondary')
    btn_video_settings.setObjectName('videoSettingsButton')
    btn_video_settings.clicked.connect(lambda: self._set_page(PAGE_SENSORS))
    self.btn_vr_web = self._button('启动网页服务', 'primary')
    self.btn_vr_web.setObjectName('vrWebServiceButton')
    self.btn_vr_web.setToolTip('启动 WebXR 网页服务，并在 VR 头显中打开当前局域网地址')
    self.btn_vr_web.clicked.connect(self._on_start_vr_web)
    self.btn_vr_web_stop = self._button('停止网页服务', 'danger')
    self.btn_vr_web_stop.setObjectName('vrWebServiceStopButton')
    self.btn_vr_web_stop.setToolTip('停止 WebXR 网页服务')
    self.btn_vr_web_stop.setEnabled(False)
    self.btn_vr_web_stop.clicked.connect(self._on_stop_vr_web)
    # 按钮分两行排布，避免卡片变窄后按钮文字被挤压看不清。
    for _vr_btn in (
        self.btn_vr_start, self.btn_vr_stop, self.btn_vr_web,
        self.btn_vr_web_stop, btn_video_settings,
    ):
        _vr_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    vr_actions = QHBoxLayout()
    vr_actions.setSpacing(8)
    vr_actions.addWidget(self.btn_vr_start, 1)
    vr_actions.addWidget(self.btn_vr_stop, 1)
    vr_actions.addWidget(btn_video_settings, 1)
    vr_web_actions = QHBoxLayout()
    vr_web_actions.setSpacing(8)
    vr_web_actions.addWidget(self.btn_vr_web, 1)
    vr_web_actions.addWidget(self.btn_vr_web_stop, 1)
    vr_layout.addWidget(vr_kicker)
    vr_layout.addWidget(vr_title)
    vr_layout.addWidget(vr_copy)
    vr_layout.addLayout(vr_status_row)
    vr_layout.addWidget(self.chk_vr_chassis)
    vr_layout.addLayout(vr_actions)
    vr_layout.addLayout(vr_web_actions)
    vr_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    left_column_layout.addWidget(vr_card)

    # ── 导航控制 ──────────────────────────────────────────────
    self.navigation_card = NavigationCard(self)
    left_column_layout.addWidget(self.navigation_card)

    # ── 语音控制 ──────────────────────────────────────────────
    self._proc_voice = None
    self._voice_standby = False
    self._voice_disabled = False

    def _voice_socket_alive():
        if not os.path.exists(VOICE_CONTROL_SOCKET):
            return False
        sock = QLocalSocket(self)
        sock.connectToServer(VOICE_CONTROL_SOCKET)
        alive = sock.waitForConnected(200)
        sock.abort()
        return alive

    def _voice_process_running_externally():
        try:
            result = subprocess.run(
                ['pgrep', '-f', '[m]rs_robot_voice.* run'],
                capture_output=True, text=True, timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return bool(result.stdout.strip())

    def _voice_control(command: str):
        sock = QLocalSocket(self)
        sock.connectToServer(VOICE_CONTROL_SOCKET)
        if not sock.waitForConnected(300):
            if os.path.exists(VOICE_CONTROL_SOCKET):
                self._log_err(
                    "语音会话控制不可用：socket 存在但无法连接，"
                    "通常是重复启动后残留的旧实例；请停止语音后重新启动")
            else:
                self._log_err("语音会话控制未连接（语音可能未启动）")
            return False
        sock.write((json.dumps({"cmd": command}) + "\n").encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        self._log(f"语音控制：{command}")
        return True

    def _set_voice_session_controls(enabled):
        self.btn_voice_session.setEnabled(enabled)
        self.btn_voice_enable.setEnabled(enabled)

    def _on_voice_session_toggle():
        standby = not self._voice_standby
        if not _voice_control("standby" if standby else "wake"):
            return
        self._voice_standby = standby
        self.btn_voice_session.setText("唤醒" if standby else "待机")

    def _on_voice_enable_toggle():
        disabled = not self._voice_disabled
        if not _voice_control("disable" if disabled else "enable"):
            return
        self._voice_disabled = disabled
        self.btn_voice_enable.setText("恢复" if disabled else "暂停")

    self._voice_socket_timer = QTimer(self)
    self._voice_socket_timer.setInterval(1000)
    self._voice_socket_attempts = 0

    def _poll_voice_socket():
        if _voice_socket_alive():
            _set_voice_session_controls(True)
            self._voice_socket_timer.stop()
            return
        self._voice_socket_attempts += 1
        if self._voice_socket_attempts >= 30:
            self._voice_socket_timer.stop()
            self._log_err('语音控制 socket 30 秒内未就绪，请查看语音日志')

    self._voice_socket_timer.timeout.connect(_poll_voice_socket)

    def _on_voice_start():
        if self._deployment_blocks_action('打开语音控制'):
            return
        self._voice_stop_requested = False
        self._voice_standby = False
        self._voice_disabled = False
        if hasattr(self, 'btn_voice_session'):
            self.btn_voice_session.setText('待机')
            self.btn_voice_enable.setText('暂停')
        if not os.path.isfile(VOICE_ASSISTANT_SCRIPT):
            self._log_err(f'语音助手脚本不存在：{VOICE_ASSISTANT_SCRIPT}')
            self.dot_voice.set_state('error')
            return
        # 重复实例会在启动时 unlink 同一个 control socket，导致 GUI 的
        # 待机/暂停按钮失效；这里先拒绝重复启动。
        if _voice_socket_alive() or _voice_process_running_externally():
            self._log_err(
                '检测到语音进程已在运行；请先点击“停止”或在终端结束旧实例，'
                '再启动新的语音控制')
            return
        self._log('=' * 50)
        self._log('打开语音控制...')
        self._log('语音入口将按需启动 Ollama；音频路由由 start_voice.sh 读取 .env')
        cmd = f'bash {shlex.quote(VOICE_ASSISTANT_SCRIPT)}'
        self._proc_voice = self._launch_process(
            cmd, self.dot_voice, self.btn_voice_start, self.btn_voice_stop, '语音控制')
        self._voice_socket_attempts = 0
        self._voice_socket_timer.start()

    def _on_voice_stop():
        self._voice_stop_requested = True
        self._voice_standby = False
        self._voice_disabled = False
        self._voice_socket_timer.stop()
        if hasattr(self, 'btn_voice_session'):
            self.btn_voice_session.setText('待机')
            self.btn_voice_enable.setText('暂停')
            _set_voice_session_controls(False)
        if self._proc_voice is not None and self._proc_voice.state() != QProcess.NotRunning:
            self._stop_process(self._proc_voice, self.dot_voice,
                               self.btn_voice_start, self.btn_voice_stop, '语音控制')
            return
        # 外部启动的语音进程不归本次 GUI 的 QProcess 管理，按进程名停止。
        try:
            result = subprocess.run(
                ['pgrep', '-f', '[m]rs_robot_voice.* run'],
                capture_output=True, text=True, timeout=2,
            )
            pids = [int(token) for token in result.stdout.split() if token.isdigit()]
        except (OSError, subprocess.SubprocessError):
            pids = []
        if not pids and not _voice_socket_alive():
            self._log('语音控制未在运行')
            return
        if pids:
            self._log('正在停止外部启动的语音控制...')
            for pid in pids:
                try:
                    os.kill(pid, 15)  # SIGTERM
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            QTimer.singleShot(800, _refresh_voice_status)
        else:
            self._log_err('检测到残留语音 socket，但未找到语音进程；请检查语音日志')

    def _refresh_voice_status():
        proc_running = (
            self._proc_voice is not None
            and self._proc_voice.state() != QProcess.NotRunning
        )
        socket_alive = _voice_socket_alive()
        external_running = (
            False if (proc_running or socket_alive)
            else _voice_process_running_externally()
        )
        if proc_running or socket_alive or external_running:
            self.dot_voice.set_state('running')
            self.voice_status_label.setText(
                '运行中' if proc_running else '运行中（外部启动）')
            self.btn_voice_start.setEnabled(False)
            self.btn_voice_stop.setEnabled(True)
            _set_voice_session_controls(socket_alive)
        else:
            self.dot_voice.set_state('idle')
            self.voice_status_label.setText('设备待启动')
            self.btn_voice_start.setEnabled(True)
            self.btn_voice_stop.setEnabled(False)
            _set_voice_session_controls(False)

    self._voice_status_timer = QTimer(self)
    self._voice_status_timer.setInterval(1000)
    self._voice_status_timer.timeout.connect(_refresh_voice_status)
    self._voice_status_timer.start()
    QTimer.singleShot(0, _refresh_voice_status)

    voice_card = QFrame()
    voice_card.setObjectName('voiceCard')
    voice_layout = QVBoxLayout(voice_card)
    voice_layout.setContentsMargins(18, 17, 18, 18)
    voice_layout.setSpacing(9)

    voice_kicker = QLabel('VOICE')
    voice_kicker.setObjectName('kicker')
    voice_title = QLabel('语音控制')
    voice_title.setObjectName('cardTitle')
    voice_copy = QLabel('一键启动天智语音对话；音频路由由 start_voice.sh 读取 .env。')
    voice_copy.setObjectName('cardCopy')
    voice_copy.setWordWrap(True)

    self.dot_voice = StatusDot()
    voice_status_row = QHBoxLayout()
    voice_status = QLabel()
    voice_status.setObjectName('statusText')
    self.voice_status_label = voice_status
    self.dot_voice.bind_status_label(voice_status, {
        'idle': '设备待启动',
        'running': '运行中',
        'error': '连接异常',
    })
    voice_status_row.addWidget(self.dot_voice)
    voice_status_row.addWidget(voice_status)
    voice_status_row.addStretch(1)

    self.btn_voice_start = self._button('启动语音控制', 'primary')
    self.btn_voice_start.clicked.connect(_on_voice_start)
    self.btn_voice_stop = self._button('停止', 'danger')
    self.btn_voice_stop.setEnabled(False)
    self.btn_voice_stop.clicked.connect(_on_voice_stop)
    self.btn_voice_session = self._button('待机', 'secondary')
    self.btn_voice_session.setToolTip('进入待机：停止当前会话，仍可用“天智”唤醒')
    self.btn_voice_session.clicked.connect(_on_voice_session_toggle)
    self.btn_voice_session.setEnabled(False)
    self.btn_voice_enable = self._button('暂停', 'secondary')
    self.btn_voice_enable.setToolTip('暂停语音：不响应唤醒和停止词，但语音进程保持运行')
    self.btn_voice_enable.clicked.connect(_on_voice_enable_toggle)
    self.btn_voice_enable.setEnabled(False)
    voice_actions = QHBoxLayout()
    voice_actions.addWidget(self.btn_voice_start)
    voice_actions.addWidget(self.btn_voice_stop)
    voice_actions.addWidget(self.btn_voice_session)
    voice_actions.addWidget(self.btn_voice_enable)
    voice_actions.addStretch(1)

    voice_layout.addWidget(voice_kicker)
    voice_layout.addWidget(voice_title)
    voice_layout.addWidget(voice_copy)
    voice_layout.addLayout(voice_status_row)
    voice_layout.addLayout(voice_actions)

    # ── 动作示教：录制 / 保存 ──
    # ── 动作示教卡片（从语音控制卡片里独立出来）──
    motion_card = QFrame()
    motion_card.setObjectName('voiceCard')
    motion_layout = QVBoxLayout(motion_card)
    motion_layout.setContentsMargins(18, 17, 18, 18)
    motion_layout.setSpacing(9)

    motion_kicker = QLabel('MOTION')
    motion_kicker.setObjectName('kicker')
    motion_title = QLabel('动作示教与回放')
    motion_title.setObjectName('cardTitle')
    motion_copy = QLabel('用 VR 录一段动作，之后可用语音触发或直接回放。')
    motion_copy.setObjectName('cardCopy')
    motion_copy.setWordWrap(True)
    motion_layout.addWidget(motion_kicker)
    motion_layout.addWidget(motion_title)
    motion_layout.addWidget(motion_copy)

    motion_head = QHBoxLayout()
    motion_head.setSpacing(8)
    motion_label = QLabel('动作示教')
    motion_label.setObjectName('cardCopy')
    motion_label.setMinimumWidth(56)
    self.btn_motion_start = self._button('开始录制', 'primary')
    self.btn_motion_stop = self._button('结束录制', 'secondary')
    self.btn_motion_stop.setEnabled(False)

    speed_label = QLabel('速度')
    speed_label.setObjectName('cardCopy')
    self.motion_speed_combo = QComboBox()
    for _txt, _val in (('0.5x', 0.5), ('0.75x', 0.75), ('1.0x', 1.0),
                       ('1.25x', 1.25), ('1.5x', 1.5), ('2.0x', 2.0)):
        self.motion_speed_combo.addItem(_txt, _val)
    self.motion_speed_combo.setCurrentIndex(2)      # 默认 1.0x

    def _write_motion_speed(val):
        try:
            with open(MOTION_SPEED_FILE, 'w', encoding='utf-8') as f:
                f.write(str(float(val)))
        except OSError:
            pass

    self.motion_speed_combo.currentIndexChanged.connect(
        lambda i: _write_motion_speed(self.motion_speed_combo.itemData(i)))
    _write_motion_speed(1.0)                         # 启动时落一次默认值

    motion_head.addWidget(motion_label)
    motion_head.addWidget(self.btn_motion_start)
    motion_head.addWidget(self.btn_motion_stop)
    motion_head.addStretch(1)
    motion_layout.addLayout(motion_head)

    # ── 动作回放（含速度、急停）──
    self.btn_estop = self._button('紧急停止', 'danger')

    def _on_estop():
        # 先停 GUI 自己启动的回放，再通知语音助手；语音未运行时也能生效。
        _on_motion_play_stop()
        try:
            with open(ESTOP_FILE, 'w', encoding='utf-8') as f:
                f.write('1')
        except OSError as exc:
            self._log_err(f'发送急停信号失败：{exc}')
            return
        self._log_err('已发送紧急停止：已停止回放并通知语音助手刹停')

    self.btn_estop.clicked.connect(_on_estop)

    play_row = QHBoxLayout()
    play_row.setSpacing(8)
    play_label = QLabel('动作回放')
    play_label.setObjectName('cardCopy')
    play_label.setMinimumWidth(56)
    self.motion_pick_combo = QComboBox()
    self.motion_pick_combo.setMinimumWidth(140)
    self.btn_motion_play = self._button('回放', 'primary')
    self.btn_motion_play_stop = self._button('停止回放', 'secondary')
    self.btn_motion_play_stop.setEnabled(False)
    self.btn_motion_delete = self._button('删除', 'danger')
    play_row.addWidget(play_label)
    play_row.addWidget(self.motion_pick_combo)
    play_row.addWidget(self.btn_motion_play)
    play_row.addWidget(self.btn_motion_play_stop)
    play_row.addWidget(self.btn_motion_delete)
    play_row.addStretch(1)
    motion_layout.addLayout(play_row)

    play_row2 = QHBoxLayout()
    play_row2.setSpacing(8)
    speed_spacer = QLabel('')
    speed_spacer.setMinimumWidth(56)
    self.motion_speed_combo.setMinimumWidth(80)
    play_row2.addWidget(speed_spacer)
    play_row2.addWidget(speed_label)
    play_row2.addWidget(self.motion_speed_combo)
    play_row2.addStretch(1)
    play_row2.addWidget(self.btn_estop)
    motion_layout.addLayout(play_row2)

    def _motion_refresh_list():
        try:
            with open(MOTION_INDEX_FILE, encoding='utf-8') as f:
                idx = json.load(f)
            if not isinstance(idx, dict):
                idx = {}
        except Exception:  # noqa: BLE001
            idx = {}
        cur = self.motion_pick_combo.currentData()
        self.motion_pick_combo.blockSignals(True)
        self.motion_pick_combo.clear()
        for key, meta in idx.items():
            self.motion_pick_combo.addItem(meta.get('name', key), key)
        self.motion_pick_combo.blockSignals(False)
        if cur:
            i = self.motion_pick_combo.findData(cur)
            if i >= 0:
                self.motion_pick_combo.setCurrentIndex(i)

    self._motion_refresh_list = _motion_refresh_list
    _motion_refresh_list()

    def _motion_play_set_buttons(playing):
        self.btn_motion_play.setEnabled(not playing)
        self.btn_motion_play_stop.setEnabled(playing)

    self._motion_play_set_buttons = _motion_play_set_buttons

    def _on_motion_play():
        key = self.motion_pick_combo.currentData()
        if not key:
            self._log_err('动作库是空的，先录一条动作')
            return
        proc = getattr(self, '_motion_play_proc', None)
        if proc is not None and proc.state() != QProcess.NotRunning:
            self._log('上一个回放还没结束')
            return
        if not _motion_bridge_alive(MOTION_BRIDGE_SOCKET):
            if not ensure_action_bridge(self):
                return
        speed = self.motion_speed_combo.currentData() or 1.0
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.setProcessEnvironment(self._ros_process_environment())

        def _out():
            text = bytes(proc.readAllStandardOutput()).decode(errors='replace').strip()
            if text:
                self._log(text)

        def _done(code, status):
            _motion_play_set_buttons(False)
            self._log(f'回放结束（退出码 {code}）')

        proc.readyReadStandardOutput.connect(_out)
        proc.finished.connect(_done)
        proc.start("ros2", MOTION_PLAY_ARGS + [
            "--socket", MOTION_BRIDGE_SOCKET,
            "--name", key, "--speed", str(speed),
        ])
        if not proc.waitForStarted(1500):
            self._log_err('回放进程启动失败（检查 ROS 环境与 openflex_action_bridge 是否已安装）')
            return
        self._motion_play_proc = proc
        _motion_play_set_buttons(True)
        self._log(f'回放「{self.motion_pick_combo.currentText()}」 {speed}x')

    def _on_motion_play_stop():
        proc = getattr(self, '_motion_play_proc', None)
        if proc is not None and proc.state() != QProcess.NotRunning:
            proc.terminate()          # 客户端收到 SIGTERM 会请求 bridge 取消回放
            self._log('已请求停止回放')
        _motion_play_set_buttons(False)

    self.btn_motion_play.clicked.connect(_on_motion_play)
    self.btn_motion_play_stop.clicked.connect(_on_motion_play_stop)

    def _on_motion_delete():
        key = self.motion_pick_combo.currentData()
        if not key:
            self._log_err('没有选中任何动作')
            return
        name = self.motion_pick_combo.currentText()
        from PySide6.QtWidgets import QMessageBox
        ret = QMessageBox.question(
            self, '删除动作', f'确定删除动作「{name}」吗？此操作不可撤销。',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        try:
            with open(MOTION_INDEX_FILE, encoding='utf-8') as f:
                idx = json.load(f)
            if not isinstance(idx, dict):
                idx = {}
        except Exception:  # noqa: BLE001
            idx = {}
        meta = idx.pop(key, None)
        if meta is None:
            self._log_err(f'索引里找不到 {key}')
            return
        path = os.path.join(MOTIONS_DIR, meta.get('file', key + '.json'))
        try:
            os.remove(path)
        except OSError:
            pass
        try:
            with open(MOTION_INDEX_FILE, 'w', encoding='utf-8') as f:
                json.dump(idx, f, ensure_ascii=False, indent=1)
        except Exception as exc:  # noqa: BLE001
            self._log_err(f'更新动作索引失败：{exc}')
            return
        self._log_ok(f'已删除动作「{name}」')
        _motion_refresh_list()

    self.btn_motion_delete.clicked.connect(_on_motion_delete)

    def _motion_set_buttons(idle=True):
        self.btn_motion_start.setEnabled(idle)
        self.btn_motion_stop.setEnabled(not idle)

    self._motion_set_buttons = _motion_set_buttons

    def _motion_ensure_proc():
        """拿到常驻录制器进程，没起就起一个。"""
        proc = getattr(self, '_motion_proc', None)
        if proc is not None and proc.state() != QProcess.NotRunning:
            return proc
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.setProcessEnvironment(self._ros_process_environment())
        proc.readyReadStandardOutput.connect(lambda: _motion_proc_output(self))
        proc.start("ros2", MOTION_RECORDER_ARGS)
        if not proc.waitForStarted(5000):
            self._log_err('录制器启动失败（检查 ROS 环境与 openflex_action_bridge 是否已安装）')
            return None
        self._motion_proc = proc
        proc.waitForReadyRead(800)    # 短暂等待 READY，避免阻塞界面
        return proc

    def _on_motion_start():
        proc = _motion_ensure_proc()
        if proc is None:
            return
        proc.write(b'start\n')
        _motion_set_buttons(idle=False)
        self._log('=' * 50)
        self._log('开始录制动作：请在 VR 里做一遍动作，做完点「结束录制」')

    def _on_motion_stop():
        proc = getattr(self, '_motion_proc', None)
        if proc is None or proc.state() == QProcess.NotRunning:
            _motion_set_buttons(idle=True)
            return
        self._log('结束录制，正在整理数据…')
        proc.write(b'stop\n')

    self.btn_motion_start.clicked.connect(_on_motion_start)
    self.btn_motion_stop.clicked.connect(_on_motion_stop)

    left_column_layout.addWidget(voice_card)
    voice_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    motion_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    left_column_layout.addWidget(motion_card)

    # VR / 语音卡片按内容高度显示，剩余空间全部放在下方，
    # 卡片之间保留间距：VR 卡片在前，语音控制卡片紧随其下。
    left_column_layout.addStretch(1)
    self._control_left_layout = left_column_layout
    self._control_left_stretch_item = left_column_layout.takeAt(
        left_column_layout.count() - 1
    )
    left_column_layout.addItem(self._control_left_stretch_item)
    self._control_left_stretch_added = True

    self.btn_control_layout = QToolButton()
    self.btn_control_layout.setObjectName('controlLayoutToggle')
    self.btn_control_layout.setFixedSize(34, 30)
    self.btn_control_layout.setToolButtonStyle(Qt.ToolButtonIconOnly)
    self.btn_control_layout.clicked.connect(self._toggle_control_layout)

    # 普通整机启动/停止属于日常操作，始终可见；
    # CAN、状态检查和单独的 VR 控件才收进“高级/手动控制”。
    manual_widgets = (
        self.can_step,
        self.status_step,
        self.btn_vr_start,
        self.btn_vr_stop,
        self.btn_vr_web,
        self.btn_vr_web_stop,
    )

    def _set_advanced_controls(visible):
        for widget in manual_widgets:
            widget.setVisible(visible)

    self.btn_advanced_controls.toggled.connect(_set_advanced_controls)
    _set_advanced_controls(False)

    log_card, self.log_view, _ = self._build_log_panel(
        '运行诊断', 'runtimeLogCard', 'runtimeLog',
        '整机控制与运行诊断输出将在这里显示。',
        title_name='logTitle', extra_header_widget=self.btn_control_layout,
    )
    right_column_layout.addWidget(log_card, 1)
    splitter.addWidget(left_column)
    splitter.addWidget(right_column)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 1)
    self._apply_control_layout(False)
    return page
