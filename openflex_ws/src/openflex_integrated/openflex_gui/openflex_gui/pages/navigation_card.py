"""整机控制页的导航卡片。

提供地图选择、地点选择、启动/停止导航栈、提交/取消目标、打开 RViz、
初始定位和多站点导览。语音与文字接口统一走导航服务的 Unix socket。
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import shlex
import signal
import socket
import subprocess
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QProcess, QTimer, Qt
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
)

from ..ui_kit import StatusDot


OPENFLEX_ROOT = Path(os.environ.get(
    "MRS_OPENFLEX_ROOT", str(Path.home() / "openflex_all")))
NAV_ROOT = Path(os.environ.get(
    "MRS_NAV_ROOT", str(OPENFLEX_ROOT / "MRS_ROBOT_NAV")))
NAV_MAP_ROOTS = [
    Path(os.environ.get("MRS_NAV_MAPS_ROOT", str(NAV_ROOT / "maps"))),
    OPENFLEX_ROOT / "openflex_maps",
]
NAV_SOCKET = os.environ.get(
    "MRS_NAV_SOCKET", str(OPENFLEX_ROOT / ".runtime" / "nav-service.sock"))
VOICE_CONTROL_SOCKET = str(
    OPENFLEX_ROOT / "MRS_ROBOT_voice" / ".runtime" / "voice-control.sock")
NAV_RVIZ_CONFIG = (
    NAV_ROOT / "openflex_rtabmap_ws" / "install" / "openflex_rtabmap"
    / "share" / "openflex_rtabmap" / "rviz" / "navigation.rviz"
)

TOUR_ORDER = ["门口", "工作台", "工位", "起点"]
TOUR_WELCOME = (
    "欢迎参观 MRS 实验室，我是天智。接下来我会带大家依次参观门口、"
    "工作台和师兄工位，最后回到起点。"
)
TOUR_END = "导览到此结束，感谢参观 MRS 实验室。"
TOUR_END_PARTIAL = "导览到此结束，部分站点未能到达，感谢参观 MRS 实验室。"
TOUR_END_FAILED = "导览未能完成，目标站点暂时无法到达。"
TOUR_STOPPED = "导览已停止。"
TOUR_SPEECH_TIMEOUT_MS = 40000
TOUR_ARRIVAL_MIN_TOLERANCE = 0.35
TOUR_ARRIVAL_EXTRA_TOLERANCE = 0.10
TOUR_ARRIVAL_YAW_TOLERANCE = 0.70
TOUR_ARRIVAL_RETRIES = 3
TOUR_ARRIVAL_RETRY_MS = 600
TOUR_ARRIVAL_SETTLE_MS = 800
TOUR_ARRIVAL_TAIL_MS = 1000
TOUR_FAILURE_SKIP_MS = 800


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 0.5):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def _nav_request(method: str, path: str, payload=None, timeout: float = 0.5):
    connection = None
    try:
        connection = _UnixHTTPConnection(NAV_SOCKET, timeout)
        body = None
        headers = {}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = {"error": "invalid json"}
        if not isinstance(data, dict):
            data = {"data": data}
        return response.status, data
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return None, {"error": str(exc)}
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001
                pass


def _scan_maps():
    results = []
    seen = set()
    for root in NAV_MAP_ROOTS:
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            map_id = child.name
            if not re.fullmatch(r"[A-Za-z0-9_-]+", map_id) or "_aborted_" in map_id:
                continue
            if not ((child / "export" / f"{map_id}.yaml").is_file()
                    or (child / f"{map_id}.yaml").is_file()):
                continue
            resolved_root = str(root.resolve())
            key = (resolved_root, map_id)
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "map_id": map_id,
                "maps_root": resolved_root,
                "db": (child / f"{map_id}.db").is_file(),
            })
    return results


def _read_places_yaml():
    candidates = [
        NAV_ROOT / "openflex_ws" / "src" / "openflex_integrated"
        / "openflex_nav_service" / "config" / "places.yaml",
        NAV_ROOT / "maps" / "map_cli_03" / "places.yaml",
        NAV_ROOT / "maps" / "map_cli_02" / "places.yaml",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            import yaml  # 延迟导入，未安装 PyYAML 时仍可由导航服务提供地点
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        raw = data.get("places") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            continue
        places = []
        for key, item in raw.items():
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or key).strip()
            if not name:
                continue
            places.append({
                "key": str(key),
                "name": name,
                "aliases": item.get("aliases") or [],
                "description": str(item.get("description") or ""),
                "guide_text": str(item.get("guide_text") or ""),
                "x": item.get("x"),
                "y": item.get("y"),
                "yaw": item.get("yaw", 0.0),
                "tolerance": item.get("tolerance", 0.30),
            })
        if places:
            return places
    return []


def _process_exists(pattern: str) -> bool:
    try:
        result = subprocess.run(
            ["pgrep", "-f", pattern], capture_output=True, text=True, timeout=1)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(result.stdout.strip())


def _process_children(pid: int) -> list[int]:
    children: list[int] = []
    task_dir = Path(f"/proc/{pid}/task")
    try:
        tasks = list(task_dir.iterdir())
    except OSError:
        return children
    for task in tasks:
        try:
            text = (task / "children").read_text().strip()
        except OSError:
            continue
        for token in text.split():
            try:
                children.append(int(token))
            except ValueError:
                pass
    return children


def _process_tree_pids(pid: int) -> list[int]:
    seen: list[int] = []
    stack = [int(pid)]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.append(current)
        stack.extend(_process_children(current))
    return seen


def _signal_process_tree(pid: int, sig: int) -> None:
    try:
        root_pid = int(pid)
    except (TypeError, ValueError):
        return
    for current in reversed(_process_tree_pids(root_pid)):
        try:
            os.kill(current, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def _find_pids(patterns) -> set[int]:
    found: set[int] = set()
    for pattern in patterns:
        try:
            result = subprocess.run(
                ["pgrep", "-f", pattern], capture_output=True, text=True, timeout=1)
        except (OSError, subprocess.SubprocessError):
            continue
        for token in result.stdout.split():
            try:
                found.add(int(token))
            except ValueError:
                pass
    return found


def _cleanup_stale_nav_socket() -> bool:
    """Remove a leftover Unix socket when no process is listening on it."""
    path = Path(NAV_SOCKET)
    if not path.exists():
        return False
    alive = False
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.2)
        probe.connect(str(path))
        alive = True
    except OSError:
        alive = False
    finally:
        try:
            probe.close()
        except OSError:
            pass
    if alive:
        return False
    try:
        path.unlink()
        return True
    except OSError:
        return False


STALE_NAV_PATTERNS = (
    r"ros2 launch openflex_rtabmap navigation\.launch\.py",
    r"ros2 run openflex_nav_service nav_service",
    r"/openflex_rtabmap_ws/install/",
    r"openflex_ws/install/openflex_nav_service/",
    r"/livox_ros_driver2/lib/livox_ros_driver2/livox_ros_driver2_node",
)


class NavigationCard(QFrame):
    """整机控制页中的导航控制卡片。"""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("voiceCard")
        self._stack_proc: QProcess | None = None
        self._service_proc: QProcess | None = None
        self._rviz_proc: QProcess | None = None
        self._stopping = False
        self._stop_requested = False
        self._nav_ended = False
        self._stop_trees: list[int] = []
        self._shutting_down = False
        self._last_verified = False
        self._last_loc_error = ""
        self._active_request: str | None = None
        self._places_signature = None
        self._places_map: dict[str, dict] = {}
        self._relocalize_locked = False
        self._relocalize_place: str | None = None
        self._relocalize_target: dict | None = None
        self._relocalize_settled = False
        self._relocalize_requested_at = 0.0
        self._voice_missing_logged = False
        self._tour_active = False
        self._tour_paused = False
        self._tour_phase = "idle"
        self._tour_stops: list[str] = []
        self._tour_index = 0
        self._tour_request_id: str | None = None
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_target: dict | None = None
        self._tour_skipped: list[str] = []
        self._tour_deferred = None
        self._tour_generation = 0
        self._speak_sockets: list[QLocalSocket] = []
        self._build_ui()
        self._refresh_maps()
        self._refresh_places()
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh_status)
        self._timer.start()
        QTimer.singleShot(600, self._refresh_status)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    # ── UI ──────────────────────────────────────────────────────
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 17, 18, 18)
        layout.setSpacing(9)

        kicker = QLabel("NAVIGATION")
        kicker.setObjectName("kicker")
        title = QLabel("导航")
        title.setObjectName("cardTitle")
        copy = QLabel(
            "选择地图和地点；启动导航后可前往、取消目标、设为初始定位或开始导览。")
        copy.setObjectName("cardCopy")
        copy.setWordWrap(True)
        layout.addWidget(kicker)
        layout.addWidget(title)
        layout.addWidget(copy)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.dot_nav = StatusDot()
        self.nav_status_label = QLabel("导航未启动")
        self.nav_status_label.setObjectName("statusText")
        status_row.addWidget(self.dot_nav)
        status_row.addWidget(self.nav_status_label, 1)
        layout.addLayout(status_row)

        map_row = QHBoxLayout()
        map_row.setSpacing(8)
        map_label = QLabel("地图")
        map_label.setObjectName("cardCopy")
        map_label.setMinimumWidth(56)
        self.nav_map_combo = QComboBox()
        self.nav_map_combo.setMinimumWidth(140)
        self.nav_map_combo.setToolTip("选择导航地图；缺少 .db 时定位可能失败")
        self.btn_nav_rviz = self.win._button("打开 RViz", "secondary")
        self.btn_nav_rviz.setToolTip("单独打开导航 RViz；导航栈启动时默认已带 RViz")
        self.btn_nav_rviz.clicked.connect(self._on_open_rviz)
        map_row.addWidget(map_label)
        map_row.addWidget(self.nav_map_combo, 1)
        map_row.addWidget(self.btn_nav_rviz)
        layout.addLayout(map_row)

        place_row = QHBoxLayout()
        place_row.setSpacing(8)
        place_label = QLabel("地点")
        place_label.setObjectName("cardCopy")
        place_label.setMinimumWidth(56)
        self.nav_place_combo = QComboBox()
        self.nav_place_combo.setMinimumWidth(140)
        self.nav_place_combo.setToolTip("选择命名地点后点击“前往”")
        self.nav_place_combo.currentIndexChanged.connect(self._on_place_changed)
        self.btn_nav_go = self.win._button("前往", "primary")
        self.btn_nav_go.clicked.connect(self._on_go)
        self.btn_nav_go.setEnabled(False)
        place_row.addWidget(place_label)
        place_row.addWidget(self.nav_place_combo, 1)
        place_row.addWidget(self.btn_nav_go)
        layout.addLayout(place_row)

        # 四个操作按钮放在同一排。
        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        self.btn_nav_start = self.win._button("启动导航", "primary")
        self.btn_nav_start.clicked.connect(self._on_start)
        self.btn_nav_stop = self.win._button("停止导航", "danger")
        self.btn_nav_stop.setEnabled(False)
        self.btn_nav_stop.clicked.connect(self._on_stop)
        self.btn_nav_relocalize = self.win._button("设为初始定位", "primary")
        self.btn_nav_relocalize.setToolTip(
            "把当前选中的地点作为 RTAB-Map 的初始位姿；只用于定位，不会修改地点坐标")
        self.btn_nav_relocalize.clicked.connect(self._on_relocalize)
        self.btn_nav_cancel = self.win._button("取消目标", "secondary")
        self.btn_nav_cancel.setEnabled(False)
        self.btn_nav_cancel.clicked.connect(self._on_cancel)
        actions_row.addWidget(self.btn_nav_start)
        actions_row.addWidget(self.btn_nav_stop)
        actions_row.addWidget(self.btn_nav_relocalize)
        actions_row.addWidget(self.btn_nav_cancel)
        actions_row.addStretch(1)
        layout.addLayout(actions_row)

        tour_row = QHBoxLayout()
        tour_row.setSpacing(8)
        self.btn_nav_tour = self.win._button("开始导览", "primary")
        self.btn_nav_tour.setToolTip(
            "依次前往门口、工作台、工位并返回起点，到达后语音讲解")
        self.btn_nav_tour.clicked.connect(self._on_tour_toggle)
        self.btn_nav_tour.setEnabled(False)
        self.btn_nav_tour_pause = self.win._button("暂停导览", "secondary")
        self.btn_nav_tour_pause.setToolTip("暂停或继续当前多站点导览")
        self.btn_nav_tour_pause.clicked.connect(self._on_tour_pause_toggle)
        self.btn_nav_tour_pause.setEnabled(False)
        tour_row.addWidget(self.btn_nav_tour)
        tour_row.addWidget(self.btn_nav_tour_pause)
        tour_row.addStretch(1)
        layout.addLayout(tour_row)

        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    # ── 下拉数据 ────────────────────────────────────────────────
    def _refresh_maps(self):
        maps = _scan_maps()
        current = self.nav_map_combo.currentData()
        current_key = None
        if isinstance(current, dict):
            current_key = (current.get("map_id"), current.get("maps_root"))
        self.nav_map_combo.blockSignals(True)
        self.nav_map_combo.clear()
        for item in maps:
            label = item["map_id"]
            if not item.get("db"):
                label += "（缺数据库）"
            self.nav_map_combo.addItem(label, item)
        if maps:
            if current_key:
                for index in range(self.nav_map_combo.count()):
                    data = self.nav_map_combo.itemData(index)
                    if isinstance(data, dict) and (
                            data.get("map_id"), data.get("maps_root")) == current_key:
                        self.nav_map_combo.setCurrentIndex(index)
                        break
            else:
                preferred = None
                for index in range(self.nav_map_combo.count()):
                    data = self.nav_map_combo.itemData(index)
                    if isinstance(data, dict) and data.get("db"):
                        preferred = index
                if preferred is None:
                    for index in range(self.nav_map_combo.count()):
                        data = self.nav_map_combo.itemData(index)
                        if isinstance(data, dict) and data.get("map_id") == "map_cli_03":
                            preferred = index
                            break
                if preferred is not None:
                    self.nav_map_combo.setCurrentIndex(preferred)
        else:
            self.nav_map_combo.addItem("未找到地图", None)
        self.nav_map_combo.blockSignals(False)

    def _refresh_places(self, places=None):
        if places is None:
            status, result = _nav_request("GET", "/places", timeout=0.3)
            if status == 200 and isinstance(result, dict):
                raw = result.get("places")
                if isinstance(raw, list) and raw:
                    places = raw
        if not places:
            places = _read_places_yaml()
        cleaned = []
        for item in places or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("key") or "").strip()
            if not name:
                continue
            cleaned.append({
                "key": str(item.get("key") or name),
                "name": name,
                "aliases": item.get("aliases") or [],
                "description": str(item.get("description") or ""),
                "guide_text": str(item.get("guide_text") or ""),
                "x": item.get("x"),
                "y": item.get("y"),
                "yaw": item.get("yaw", 0.0),
                "tolerance": item.get("tolerance", 0.30),
            })
        signature = tuple(
            (place["key"], place["name"], place["guide_text"],
             place["x"], place["y"], place["yaw"])
            for place in cleaned)
        if signature == self._places_signature:
            return
        self._places_signature = signature
        self._places_map = {place["name"]: place for place in cleaned}
        current = self.nav_place_combo.currentData()
        self.nav_place_combo.blockSignals(True)
        self.nav_place_combo.clear()
        for place in cleaned:
            self.nav_place_combo.addItem(place["name"], place["name"])
            tip = place.get("description") or place.get("guide_text")
            if tip:
                self.nav_place_combo.setItemData(
                    self.nav_place_combo.count() - 1, tip, Qt.ToolTipRole)
        if cleaned and current:
            index = self.nav_place_combo.findData(current)
            if index >= 0:
                self.nav_place_combo.setCurrentIndex(index)
        if not cleaned:
            self.nav_place_combo.addItem("暂无地点", None)
        self.nav_place_combo.blockSignals(False)
        self._sync_tour_buttons()
        self._update_relocalize_button()

    # ── 初始定位按钮状态 ────────────────────────────────────────
    def _update_relocalize_button(self):
        place_available = bool(self.nav_place_combo.currentData())
        self.btn_nav_relocalize.setEnabled(
            place_available and not self._relocalize_locked)

    def _set_relocalize_locked(self, locked: bool):
        self._relocalize_locked = bool(locked)
        if not locked:
            self._relocalize_place = None
            self._relocalize_target = None
            self._relocalize_settled = False
            self._relocalize_requested_at = 0.0
        self._update_relocalize_button()

    def _on_place_changed(self, _index):
        if self._relocalize_locked and self._relocalize_place != self.nav_place_combo.currentData():
            self._set_relocalize_locked(False)

    # ── 状态刷新 ────────────────────────────────────────────────
    @staticmethod
    def _proc_running(proc) -> bool:
        return proc is not None and proc.state() != QProcess.NotRunning

    def _set_status(self, state: str, text: str):
        self.dot_nav.set_state(state)
        self.nav_status_label.setText(text)

    def _refresh_status(self):
        status, state = _nav_request("GET", "/status", timeout=0.35)
        stack_running = self._proc_running(self._stack_proc)
        service_running = self._proc_running(self._service_proc) or status == 200
        procs_busy = any(
            self._proc_running(proc)
            for proc in (self._stack_proc, self._service_proc, self._rviz_proc))
        # 用户点击“停止导航”后，进程退出与旧服务应答有竞态；停止期间不能被
        # 旧 /status 误导显示成“导航启动中”。
        if self._stop_requested:
            if procs_busy:
                self._set_status("pending", "正在结束导航…")
                self.btn_nav_go.setEnabled(False)
                self.btn_nav_cancel.setEnabled(False)
                self._sync_tour_buttons()
                self._update_relocalize_button()
                self.btn_nav_start.setEnabled(False)
                self.btn_nav_stop.setEnabled(True)
                self.btn_nav_rviz.setEnabled(NAV_RVIZ_CONFIG.is_file())
                return
            self._stopping = False
            self._stop_requested = False
            self._nav_ended = True
            self._active_request = None
            self._last_verified = False
            self._last_loc_error = ""
            if self._relocalize_locked:
                self._set_relocalize_locked(False)
            self._set_status("idle", "导航已结束")
            self.btn_nav_go.setEnabled(False)
            self.btn_nav_cancel.setEnabled(False)
            self._update_relocalize_button()
            self._sync_tour_buttons()
            self.btn_nav_start.setEnabled(True)
            self.btn_nav_stop.setEnabled(False)
            self.btn_nav_rviz.setEnabled(NAV_RVIZ_CONFIG.is_file())
            return
        if status == 200 and isinstance(state, dict):
            self._nav_ended = False
            self._refresh_places(state.get("places"))
            ready = bool(state.get("ready"))
            phase = str(state.get("phase") or "idle")
            place = state.get("place")
            remaining = state.get("remaining_distance")
            loc_state = str(state.get("localization_state") or "")
            loc_ready = bool(state.get("localization_ready", loc_state in (
                "global", "tracking", "odom_tracking")))
            loc_verified = state.get("localization_verified")
            if loc_verified is None:
                loc_verified = loc_ready
            loc_verified = bool(loc_verified)
            loc_error = str(state.get("localization_error") or "")
            loc_score = state.get("localization_score")
            if loc_verified and not self._last_verified:
                if isinstance(loc_score, (int, float)):
                    self.win._log_ok(f"定位验证通过（扫描匹配 {float(loc_score):.2f}）")
                else:
                    self.win._log_ok("定位验证通过")
            self._last_verified = loc_verified
            if loc_error and loc_error != self._last_loc_error:
                self.win._log_err(loc_error)
            self._last_loc_error = loc_error
            if not ready:
                detail = str(state.get("detail") or "")
                if loc_error:
                    self._set_status("error", "初始定位未通过验证，请重试")
                elif not loc_ready:
                    self._set_status("pending", "导航启动中（等待定位）")
                elif not loc_verified:
                    if isinstance(loc_score, (int, float)):
                        self._set_status(
                            "pending", f"正在验证初始定位（匹配 {float(loc_score) * 100:.0f}%）")
                    else:
                        self._set_status("pending", "正在验证初始定位…")
                elif "定位" in detail:
                    self._set_status("pending", "导航启动中（等待定位）")
                else:
                    self._set_status("pending", "导航启动中（Nav2 未就绪）")
            elif phase in ("accepted", "navigating"):
                text = f"正在去{place}" if place else "正在导航"
                try:
                    if remaining is not None:
                        text += f" · 剩余 {float(remaining):.1f} m"
                except (TypeError, ValueError):
                    pass
                self._set_status("running", text)
            elif phase == "pausing":
                self._set_status("pending", "正在暂停导航")
            elif phase == "paused":
                self._set_status(
                    "pending", f"导航已暂停（{place}）" if place else "导航已暂停")
            elif phase == "cancelling":
                self._set_status("pending", "正在取消导航")
            elif phase == "completed":
                self._set_status("running", f"已到达{place}" if place else "已到达")
            elif phase == "failed":
                self._set_status("error", "导航失败")
            else:
                self._set_status("running", "导航就绪")

            active = state.get("active_request")
            self._active_request = active if isinstance(active, str) else None
            moving = phase in (
                "accepted", "navigating", "pausing", "paused", "cancelling")

            # 初始定位：扫描匹配验证通过后才锁定为灰色；验证失败或超时恢复蓝色。
            if self._relocalize_locked:
                if loc_verified and loc_state in ("global", "tracking", "odom_tracking"):
                    self._relocalize_settled = True
                changed = False
                if loc_error:
                    changed = True
                if (self._relocalize_place
                        and self.nav_place_combo.currentData() != self._relocalize_place):
                    changed = True
                pose = state.get("robot_pose")
                target = self._relocalize_target
                if (self._relocalize_settled
                        and isinstance(pose, dict) and isinstance(target, dict)):
                    try:
                        distance = math.hypot(
                            float(pose["x"]) - float(target["x"]),
                            float(pose["y"]) - float(target["y"]))
                        yaw_delta = abs(math.atan2(
                            math.sin(float(pose["yaw"]) - float(target["yaw"])),
                            math.cos(float(pose["yaw"]) - float(target["yaw"]))))
                        if distance > 0.5 or yaw_delta > 0.5:
                            changed = True
                    except (KeyError, TypeError, ValueError):
                        pass
                if self._relocalize_settled and loc_state in (
                        "lost", "searching", "uninitialized"):
                    changed = True
                if changed:
                    self._set_relocalize_locked(False)
                elif (self._relocalize_locked and not self._relocalize_settled
                      and self._relocalize_requested_at
                      and time.monotonic() - self._relocalize_requested_at > 20.0):
                    self.win._log_err(
                        f"初始定位 20 秒内未完成（当前定位状态：{loc_state or '未知'}），"
                        "请检查雷达和导航日志后重试")
                    self._set_relocalize_locked(False)

            place_available = bool(self.nav_place_combo.currentData())
            self.btn_nav_go.setEnabled(
                ready and place_available and not moving and not self._tour_active)
            self.btn_nav_cancel.setEnabled(
                ready and (bool(active) or moving or self._tour_active))
            self._update_relocalize_button()
            self._handle_tour_status(state)
            self._sync_tour_buttons()
            tour_text = self._tour_status_text(state)
            if tour_text:
                self._set_status("pending" if self._tour_paused else "running", tour_text)
        else:
            if stack_running or service_running:
                self._set_status("pending", "导航启动中…")
            elif self._nav_ended:
                self._set_status("idle", "导航已结束")
            else:
                self._set_status("idle", "导航未启动")
            self.btn_nav_go.setEnabled(False)
            self.btn_nav_cancel.setEnabled(False)
            self._active_request = None
            if self._relocalize_locked:
                self._set_relocalize_locked(False)
            self._last_verified = False
            self._last_loc_error = ""
            self._update_relocalize_button()
            self._sync_tour_buttons()
        running = stack_running or service_running
        self.btn_nav_start.setEnabled(not running)
        self.btn_nav_stop.setEnabled(running)
        self.btn_nav_rviz.setEnabled(NAV_RVIZ_CONFIG.is_file())

    # ── 进程管理 ────────────────────────────────────────────────
    def _read_output(self, proc):
        text = bytes(proc.readAllStandardOutput()).decode(errors="replace").rstrip()
        if not text:
            return
        for line in text.splitlines():
            self.win._append_log(line)

    def _start_process(self, command: str, label: str):
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.setProcessEnvironment(self.win._ros_process_environment())
        proc.readyReadStandardOutput.connect(lambda p=proc: self._read_output(p))
        proc.finished.connect(
            lambda code, _status, name=label: self._on_process_finished(name, code))
        proc.start("setsid", ["--wait", "bash", "-c", command])
        if not proc.waitForStarted(3000):
            self.win._log_err(f"{label}启动失败")
            proc.deleteLater()
            return None
        self.win._log_ok(f"{label}已启动（PID: {proc.processId()}）")
        return proc

    def _on_process_finished(self, label: str, code: int):
        if label == "导航栈":
            self._stack_proc = None
        elif label == "导航服务":
            self._service_proc = None
        elif label == "RViz":
            self._rviz_proc = None
        if self._stopping:
            self.win._log(f"{label}已停止")
        elif code != 0:
            self.win._log_err(f"{label}退出（code={code}）")
        else:
            self.win._log(f"{label}已退出")
        if not any(
                self._proc_running(proc)
                for proc in (self._stack_proc, self._service_proc, self._rviz_proc)):
            if self._stopping:
                self._stopping = False
            _cleanup_stale_nav_socket()
        self._refresh_status()

    def _cleanup_stale_navigation(self):
        """清理上一次 GUI 退出失败或崩溃留下的导航/雷达残留。"""
        roots = _find_pids(STALE_NAV_PATTERNS)
        # 不清理当前 GUI 自己拥有的进程（正常情况下此处为空）。
        own = set()
        for proc in (self._stack_proc, self._service_proc, self._rviz_proc):
            if self._proc_running(proc):
                own.add(int(proc.processId()))
        roots -= own
        if roots:
            self.win._log(f"检测到残留导航进程 {sorted(roots)}，正在清理")
            for pid in roots:
                _signal_process_tree(pid, signal.SIGINT)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline and any(_pid_alive(pid) for pid in roots):
                QCoreApplication.processEvents()
                time.sleep(0.05)
            for pid in roots:
                if _pid_alive(pid):
                    _signal_process_tree(pid, signal.SIGKILL)
            time.sleep(0.2)
        if _cleanup_stale_nav_socket():
            self.win._log("已清理残留的导航服务 socket")

    def _on_start(self):
        if self._proc_running(self._stack_proc) or self._proc_running(self._service_proc):
            self.win._log("导航已在运行")
            return
        self._cleanup_stale_navigation()
        item = self.nav_map_combo.currentData()
        if not isinstance(item, dict):
            self.win._log_err("没有可用地图：请检查导航仓 maps 目录")
            return
        rtabmap_setup = NAV_ROOT / "openflex_rtabmap_ws" / "install" / "setup.bash"
        service_script = NAV_ROOT / "scripts" / "start_nav.sh"
        main_setup = OPENFLEX_ROOT / "openflex_ws" / "install" / "setup.bash"
        if not rtabmap_setup.is_file():
            self.win._log_err(
                f"导航仓未构建：{rtabmap_setup} 不存在，请先运行 scripts/build.sh --all")
            return
        if not service_script.is_file():
            self.win._log_err(f"导航服务脚本不存在：{service_script}")
            return
        map_id = str(item["map_id"])
        maps_root = str(item["maps_root"])
        db_path = Path(maps_root) / map_id / f"{map_id}.db"
        if not db_path.is_file():
            self.win._log(
                f"提示：地图数据库不存在 {db_path}；定位可能失败，请确认地图目录完整")
        # 启动导航前检查整机控制：未启动时先以导航兼容模式启动整机；已启动
        # 时直接复用（导航栈不再启动自己的底盘 controller_manager）。
        ensure_bringup = getattr(self.win, "ensure_bringup_for_navigation", None)
        if ensure_bringup is not None and not ensure_bringup():
            self.win._log_err("整机控制未就绪，导航没有启动")
            self._set_status("error", "整机控制未就绪")
            return
        stack_cmd = (
            "set +u; "
            "source /opt/ros/humble/setup.bash && "
            f"source {shlex.quote(str(main_setup))} && "
            f"source {shlex.quote(str(rtabmap_setup))} && "
            "exec ros2 launch openflex_rtabmap navigation.launch.py "
            f"map_id:={shlex.quote(map_id)} maps_root:={shlex.quote(maps_root)} "
            "start_base:=false"
        )
        service_cmd = f"set +u; exec bash {shlex.quote(str(service_script))}"
        self._stopping = False
        self._stop_requested = False
        self._nav_ended = False
        self._stack_proc = self._start_process(stack_cmd, "导航栈")
        if self._stack_proc is None:
            return
        self._service_proc = self._start_process(service_cmd, "导航服务")
        self.win._log(f"启动导航：地图 {map_id}（{maps_root}）")
        self._set_status("pending", "导航启动中…")

    def _on_stop(self):
        if self._tour_active:
            self._stop_tour(announce=False, cancel=False)
        if getattr(self.win, "_bringup_auto_for_navigation", False):
            self.win._bringup_auto_for_navigation = False
            stop_bringup = getattr(self.win, "_on_stop_bringup", None)
            if stop_bringup is not None:
                self.win._log("整机控制由导航自动启动，正在一并停止…")
                QTimer.singleShot(0, stop_bringup)
        procs = (
            (self._stack_proc, "导航栈"),
            (self._service_proc, "导航服务"),
            (self._rviz_proc, "RViz"),
        )
        if not any(self._proc_running(proc) for proc, _ in procs):
            self.win._log("导航未在运行")
            _cleanup_stale_nav_socket()
            self._refresh_status()
            return
        self._stopping = True
        self._stop_requested = True
        self._nav_ended = False
        self._stop_trees = []
        for proc, label in procs:
            if self._proc_running(proc):
                pid = proc.processId()
                if pid:
                    self._stop_trees.extend(_process_tree_pids(int(pid)))
                    _signal_process_tree(int(pid), signal.SIGINT)
                else:
                    proc.terminate()
                self.win._log(f"正在停止 {label}...")
        self.win._log("正在结束导航…")
        self._set_status("pending", "正在结束导航…")
        QTimer.singleShot(6000, self._force_stop_remaining)

    def _force_stop_remaining(self):
        remaining = [
            (proc, label) for proc, label in (
                (self._stack_proc, "导航栈"),
                (self._service_proc, "导航服务"),
                (self._rviz_proc, "RViz"),
            ) if self._proc_running(proc)
        ]
        roots = [int(pid) for pid in self._stop_trees if _pid_alive(pid)]
        if not remaining and not roots:
            self._stop_trees = []
            _cleanup_stale_nav_socket()
            return
        for proc, label in remaining:
            pid = proc.processId()
            if pid:
                _signal_process_tree(int(pid), signal.SIGKILL)
            else:
                proc.kill()
            self.win._log_err(f"{label}未响应，已强制结束")
        for pid in roots:
            _signal_process_tree(pid, signal.SIGKILL)
        self._stop_trees = []
        QTimer.singleShot(500, self._refresh_status)

    def _on_open_rviz(self):
        if not NAV_RVIZ_CONFIG.is_file():
            self.win._log_err(f"RViz 配置不存在：{NAV_RVIZ_CONFIG}")
            return
        if self._proc_running(self._rviz_proc) or _process_exists(
                r"[r]viz2.*navigation\.rviz"):
            self.win._log("RViz 已在运行")
            return
        rtabmap_setup = NAV_ROOT / "openflex_rtabmap_ws" / "install" / "setup.bash"
        main_setup = OPENFLEX_ROOT / "openflex_ws" / "install" / "setup.bash"
        command = (
            "set +u; "
            "source /opt/ros/humble/setup.bash && "
            f"source {shlex.quote(str(main_setup))} && "
            f"source {shlex.quote(str(rtabmap_setup))} && "
            f"exec rviz2 -d {shlex.quote(str(NAV_RVIZ_CONFIG))}"
        )
        self._rviz_proc = self._start_process(command, "RViz")

    # ── 初始定位 ────────────────────────────────────────────────
    def _on_relocalize(self):
        place = self.nav_place_combo.currentData()
        if not place:
            self.win._log_err("没有可选择的地点")
            return
        status, result = _nav_request(
            "POST", "/relocalize", {"place": place}, timeout=1.5)
        if status == 200 and isinstance(result, dict) and result.get("status") == "accepted":
            self._relocalize_place = place
            target = result.get("target")
            self._relocalize_target = target if isinstance(target, dict) else None
            self._relocalize_settled = False
            self._set_relocalize_locked(True)
            self._relocalize_requested_at = time.monotonic()
            self.win._log_ok(
                f"已发送初始位姿：{result.get('place') or place}，正在验证扫描匹配")
            self._set_status("pending", "正在验证初始定位…")
            self._last_loc_error = ""
            self._refresh_status()
            return
        error = result.get("error") if isinstance(result, dict) else ""
        if status is None:
            self.win._log_err("导航服务未连接，请先启动导航")
        elif error == "unknown_place":
            self.win._log_err(f"地点不存在：{place}")
        elif error == "busy":
            self.win._log_err("已有导航任务在运行，请先取消导航")
        else:
            self.win._log_err(f"设置初始定位失败：{result}")

    # ── 导航 / 取消 ─────────────────────────────────────────────
    def _on_go(self):
        if self._tour_active:
            self.win._log("导览进行中，请先停止导览")
            return
        place = self.nav_place_combo.currentData()
        if not place:
            self.win._log_err("没有可前往的地点")
            return
        request_id = uuid.uuid4().hex
        status, result = _nav_request(
            "POST", "/goto",
            {"request_id": request_id, "place": place}, timeout=1.2)
        if status == 200 and isinstance(result, dict) and result.get("status") == "accepted":
            self._active_request = result.get("request_id") or request_id
            label = result.get("place") or place
            self.win._log_ok(f"导航任务已提交：{label}")
            self._refresh_status()
            return
        error = result.get("error") if isinstance(result, dict) else ""
        if status is None:
            self.win._log_err("导航服务未连接，无法提交导航")
        elif error == "unknown_place":
            self.win._log_err(f"地点不存在：{place}")
        elif error == "not_ready":
            self.win._log_err(
                f"定位或地图尚未就绪：{result.get('detail', '')}")
        elif error == "busy":
            self.win._log_err("已有导航任务在运行")
        else:
            self.win._log_err(f"导航请求失败：{result}")

    def _on_cancel(self):
        if self._tour_active:
            self._stop_tour(announce=True, cancel=True)
            return
        payload = {"request_id": self._active_request} if self._active_request else {}
        status, result = _nav_request("POST", "/cancel", payload, timeout=1.2)
        if status is None:
            self.win._log_err("导航服务未连接，无法取消导航")
        elif isinstance(result, dict) and result.get("status") in ("cancelling", "cancelled"):
            self._active_request = None
            self.win._log_ok("已请求取消导航")
            self._refresh_status()
        elif isinstance(result, dict) and result.get("status") == "not_running":
            self._active_request = None
            self.win._log("当前没有正在进行的导航")
            self._refresh_status()
        else:
            self.win._log_err(f"取消导航失败：{result}")

    # ── 多站点导览 ──────────────────────────────────────────────
    @staticmethod
    def _estimated_speech_ms(text: str) -> int:
        """Fallback dwell time when the voice service is not connected."""
        return min(30000, max(1500, len(text) * 230 + 700))

    def _speak(self, text: str, on_done=None):
        """Ask the voice service to speak and notify when playback finishes.

        The voice control socket now waits for ``speak_and_wait`` before
        replying, so the callback only fires after the audio has drained.
        When voice is unavailable, fall back to a reading-time estimate so a
        tour does not rush through its stops.
        """
        text = str(text).strip()
        if not text:
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return
        self.win._log(f"导览讲解：{text}")
        fallback_ms = self._estimated_speech_ms(text)

        def schedule_fallback():
            if on_done is not None:
                QTimer.singleShot(fallback_ms, on_done)

        sock = QLocalSocket(self)
        sock.connectToServer(VOICE_CONTROL_SOCKET)
        if not sock.waitForConnected(250):
            sock.abort()
            sock.deleteLater()
            if not self._voice_missing_logged:
                self.win._log("提示：语音未启动，导览按讲解文字长度估算停留时间")
                self._voice_missing_logged = True
            schedule_fallback()
            return
        self._voice_missing_logged = False
        self._speak_sockets.append(sock)
        state = {"done": False, "buffer": bytearray()}
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(TOUR_SPEECH_TIMEOUT_MS)

        def cleanup():
            timer.stop()
            try:
                sock.abort()
            except Exception:  # noqa: BLE001
                pass
            try:
                sock.deleteLater()
            except Exception:  # noqa: BLE001
                pass
            if sock in self._speak_sockets:
                self._speak_sockets.remove(sock)

        def finish(ok: bool):
            if state["done"]:
                return
            state["done"] = True
            cleanup()
            if ok:
                if on_done is not None:
                    QTimer.singleShot(0, on_done)
                return
            self.win._log_err("导览语音播报未确认结束，按预计时长继续")
            schedule_fallback()

        def read_response():
            try:
                state["buffer"].extend(bytes(sock.readAll()))
            except Exception:  # noqa: BLE001
                pass
            if b"\n" not in state["buffer"]:
                return
            line = bytes(state["buffer"]).split(b"\n", 1)[0]
            try:
                payload = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = {}
            finish(bool(payload.get("ok")) and payload.get("result") == "spoken")

        sock.readyRead.connect(read_response)
        sock.disconnected.connect(lambda: (read_response(), finish(False)))
        sock.errorOccurred.connect(lambda _error: finish(False))
        timer.timeout.connect(lambda: finish(False))
        timer.start()
        payload = json.dumps({"cmd": "speak", "text": text}, ensure_ascii=False) + "\n"
        sock.write(payload.encode("utf-8"))
        sock.flush()

    def _guide_for(self, place: str) -> str:
        data = self._places_map.get(place) or {}
        return str(data.get("guide_text") or data.get("description")
                   or f"这里是{place}。").strip()

    def _tour_place(self):
        if self._tour_active and 0 <= self._tour_index < len(self._tour_stops):
            return self._tour_stops[self._tour_index]
        return None

    def _sync_tour_buttons(self):
        place_available = bool(self.nav_place_combo.currentData())
        self.btn_nav_tour.setText("停止导览" if self._tour_active else "开始导览")
        self.btn_nav_tour.setEnabled(place_available and not self._stop_requested)
        pause_button = getattr(self, "btn_nav_tour_pause", None)
        if pause_button is not None:
            pause_button.setEnabled(self._tour_active and not self._stop_requested)
            pause_button.setText("继续导览" if self._tour_paused else "暂停导览")

    def _tour_status_text(self, state: dict) -> str:
        if not self._tour_active:
            return ""
        total = len(self._tour_stops)
        index = min(self._tour_index + 1, total) if self._tour_index >= 0 else 0
        place = self._tour_place() or ""
        phase = self._tour_phase
        if self._tour_paused:
            if phase == "speaking" and place:
                return f"导览已暂停（第 {index}/{total} 站：{place}讲解中）"
            if place:
                return f"导览已暂停（第 {index}/{total} 站：{place}）"
            return "导览已暂停"
        if phase == "welcome":
            return "导览准备中（播报欢迎词）"
        if phase == "confirming" and place:
            return f"导览 {index}/{total}：正在确认到达{place}…"
        if phase == "speaking" and place:
            return f"导览 {index}/{total}：正在讲解{place}…"
        if phase == "waiting_next":
            return f"导览 {index}/{total}：准备前往下一站…"
        if phase == "navigating" and place:
            text = f"导览 {index}/{total}：正在去{place}"
            remaining = state.get("remaining_distance")
            try:
                if remaining is not None:
                    text += f" · 剩余 {float(remaining):.1f} m"
            except (TypeError, ValueError):
                pass
            return text
        return ""

    def _tour_run_or_defer(self, generation: int, action):
        if not self._tour_active or self._tour_generation != generation:
            return
        if self._tour_paused:
            self._tour_deferred = action
            return
        action()

    def _tour_later(self, delay_ms: int, generation: int, action):
        QTimer.singleShot(
            max(0, int(delay_ms)),
            lambda: self._tour_run_or_defer(generation, action),
        )

    def _on_tour_toggle(self):
        if self._tour_active:
            self._stop_tour(announce=True, cancel=True)
            return
        status, state = _nav_request("GET", "/status", timeout=0.35)
        if status != 200 or not isinstance(state, dict):
            self.win._log_err("导航服务未连接，请先启动导航")
            return
        if not state.get("ready"):
            self.win._log_err("请先等待导航定位就绪，再开始导览")
            return
        phase = str(state.get("phase") or "idle")
        if phase in ("accepted", "navigating", "pausing", "paused", "cancelling"):
            self.win._log_err("当前有导航任务，请先等待完成或取消")
            return
        stops = [name for name in TOUR_ORDER if name in self._places_map]
        if not stops:
            stops = list(self._places_map.keys())
        if not stops:
            self.win._log_err("没有可用于导览的地点")
            return
        self._tour_active = True
        self._tour_paused = False
        self._tour_phase = "welcome"
        self._tour_stops = stops
        self._tour_index = -1
        self._tour_request_id = None
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_target = None
        self._tour_skipped = []
        self._tour_deferred = None
        self._tour_generation += 1
        generation = self._tour_generation
        self._sync_tour_buttons()
        self._set_status("pending", "导览准备中（播报欢迎词）")
        self.win._log_ok("开始多站点导览：" + " → ".join(stops))
        self._speak(
            TOUR_WELCOME,
            lambda: self._tour_run_or_defer(
                generation, lambda: self._start_tour_stop(0)),
        )

    def _on_tour_pause_toggle(self):
        if not self._tour_active:
            return
        if self._tour_paused:
            self._resume_tour()
        else:
            self._pause_tour()

    def _pause_tour(self):
        if not self._tour_active or self._tour_paused:
            return
        self._tour_paused = True
        self._sync_tour_buttons()
        self.win._log("导览已暂停")
        if self._tour_waiting and not self._tour_nav_paused:
            payload = ({"request_id": self._tour_request_id}
                       if self._tour_request_id else {})
            status, result = _nav_request(
                "POST", "/pause", payload, timeout=1.2)
            if status == 200 and isinstance(result, dict) and result.get("status") in (
                    "pausing", "paused"):
                self._tour_nav_paused = True
                self.win._log("已请求暂停当前站点导航")
            elif isinstance(result, dict) and result.get("status") == "not_running":
                self.win._log("当前导航任务已结束，暂停仅影响后续站点")
            else:
                self.win._log_err(f"暂停当前站点导航失败：{result}")
        self._refresh_status()
        if self._tour_active:
            self._set_status("pending", self._tour_status_text({}) or "导览已暂停")

    def _resume_tour(self):
        if not self._tour_active or not self._tour_paused:
            return
        self._tour_paused = False
        self._sync_tour_buttons()
        self.win._log("继续导览")
        if self._tour_nav_paused:
            payload = ({"request_id": self._tour_request_id}
                       if self._tour_request_id else {})
            status, result = _nav_request(
                "POST", "/resume", payload, timeout=1.2)
            if status == 200 and isinstance(result, dict) and result.get("status") in (
                    "resumed", "accepted", "navigating"):
                self._tour_nav_paused = False
                self.win._log_ok("已恢复前往当前站点")
            elif isinstance(result, dict) and result.get("status") == "not_running":
                self._tour_nav_paused = False
                self.win._log_err("恢复时导航任务已结束")
                self._tour_failed_stop(self._tour_place(), "恢复时导航任务已结束")
                return
            elif isinstance(result, dict) and result.get("error") == "busy":
                self._tour_paused = True
                self._sync_tour_buttons()
                self.win._log("导航正在切换状态，请稍后再继续导览")
                return
            else:
                self._tour_paused = True
                self._sync_tour_buttons()
                self.win._log_err(f"继续导览失败：{result}")
                return
        action = self._tour_deferred
        self._tour_deferred = None
        if action is not None:
            QTimer.singleShot(0, action)
        self._refresh_status()

    def _start_tour_stop(self, index: int):
        if not self._tour_active:
            return
        if self._tour_paused:
            self._tour_deferred = lambda: self._start_tour_stop(index)
            return
        if index >= len(self._tour_stops):
            self._finish_tour(success=True)
            return
        place = self._tour_stops[index]
        self._tour_index = index
        self._tour_target = None
        self._tour_request_id = None
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_phase = "requesting"
        request_id = uuid.uuid4().hex
        status, result = _nav_request(
            "POST", "/goto",
            {"request_id": request_id, "place": place}, timeout=1.2)
        if status == 200 and isinstance(result, dict) and result.get("status") == "accepted":
            self._tour_request_id = result.get("request_id") or request_id
            target = result.get("target")
            if not isinstance(target, dict):
                data = self._places_map.get(place) or {}
                if data.get("x") is not None and data.get("y") is not None:
                    target = {
                        "x": data.get("x"), "y": data.get("y"),
                        "yaw": data.get("yaw", 0.0),
                        "tolerance": data.get("tolerance", 0.30),
                    }
            self._tour_target = target if isinstance(target, dict) else None
            self._tour_waiting = True
            self._tour_phase = "navigating"
            self.win._log(
                f"导览第 {index + 1}/{len(self._tour_stops)} 站：前往{place}")
            self._refresh_status()
            return
        detail = result.get("detail") if isinstance(result, dict) else str(result)
        self._tour_failed_stop(place, f"无法提交导航：{detail}")

    def _tour_failed_stop(self, place: str | None, reason: str):
        if not self._tour_active:
            return
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_request_id = None
        self._tour_target = None
        if place and place not in self._tour_skipped:
            self._tour_skipped.append(place)
        self._tour_phase = "waiting_next"
        self.win._log_err(f"导览站点{place or '-'}跳过：{reason}")
        generation = self._tour_generation
        index = self._tour_index
        self._tour_later(
            TOUR_FAILURE_SKIP_MS,
            generation,
            lambda: self._start_tour_stop(index + 1),
        )

    def _handle_tour_status(self, state: dict):
        if not self._tour_active or not self._tour_waiting:
            return
        active = state.get("active_request")
        phase = str(state.get("phase") or "idle")
        if active == self._tour_request_id:
            if phase == "completed":
                self._tour_waiting = False
                self._tour_nav_paused = False
                self._tour_phase = "confirming"
                place = self._tour_place()
                self.win._log(
                    f"导览第 {self._tour_index + 1} 站已到目标，正在确认到达：{place}")
                generation = self._tour_generation
                self._tour_run_or_defer(
                    generation,
                    lambda: self._confirm_tour_arrival(generation, 0),
                )
            elif phase == "failed":
                place = self._tour_place()
                self._tour_failed_stop(place, "导航失败")
            elif phase == "cancelled":
                place = self._tour_place()
                self._tour_waiting = False
                self._tour_request_id = None
                self.win._log_err(f"导览站点{place}导航被取消，停止导览")
                self._finish_tour(success=False)
        elif active is not None and active != self._tour_request_id:
            self._tour_waiting = False
            self.win._log("导览任务被其他导航目标替换，停止导览")
            self._finish_tour(success=False)

    def _confirm_tour_arrival(self, generation: int, attempt: int = 0):
        if not self._tour_active or self._tour_generation != generation:
            return
        if self._tour_paused:
            self._tour_deferred = lambda: self._confirm_tour_arrival(
                generation, attempt)
            return
        place = self._tour_place()
        target = self._tour_target
        status, state = _nav_request("GET", "/status", timeout=0.5)
        pose = (state.get("robot_pose")
                if status == 200 and isinstance(state, dict) else None)
        if not isinstance(target, dict) or target.get("x") is None or target.get("y") is None:
            self._tour_arrived_confirmed(generation, place, "")
            return
        if not isinstance(pose, dict):
            self._retry_tour_arrival(generation, attempt, "无法读取机器人位姿")
            return
        try:
            distance = math.hypot(
                float(pose["x"]) - float(target["x"]),
                float(pose["y"]) - float(target["y"]),
            )
            yaw_delta = abs(math.atan2(
                math.sin(float(pose.get("yaw", 0.0)) - float(target.get("yaw", 0.0))),
                math.cos(float(pose.get("yaw", 0.0)) - float(target.get("yaw", 0.0))),
            ))
            tolerance = max(
                TOUR_ARRIVAL_MIN_TOLERANCE,
                float(target.get("tolerance", 0.30)) + TOUR_ARRIVAL_EXTRA_TOLERANCE,
            )
        except (KeyError, TypeError, ValueError):
            self._retry_tour_arrival(generation, attempt, "位姿或目标坐标无效")
            return
        if distance <= tolerance and yaw_delta <= TOUR_ARRIVAL_YAW_TOLERANCE:
            detail = (f"位置偏差 {distance:.2f} m，"
                      f"朝向偏差 {math.degrees(yaw_delta):.0f}°")
            self._tour_arrived_confirmed(generation, place, detail)
            return
        self._retry_tour_arrival(
            generation, attempt,
            f"位置偏差 {distance:.2f} m（允许 {tolerance:.2f} m），"
            f"朝向偏差 {math.degrees(yaw_delta):.0f}°",
        )

    def _retry_tour_arrival(self, generation: int, attempt: int, reason: str):
        if attempt < TOUR_ARRIVAL_RETRIES:
            self.win._log(
                f"到达确认重试 {attempt + 1}/{TOUR_ARRIVAL_RETRIES}：{reason}")
            self._tour_later(
                TOUR_ARRIVAL_RETRY_MS,
                generation,
                lambda: self._confirm_tour_arrival(generation, attempt + 1),
            )
            return
        place = self._tour_place()
        self._tour_failed_stop(place, f"到达确认失败：{reason}")

    def _tour_arrived_confirmed(self, generation: int, place: str, detail: str):
        if not self._tour_active or self._tour_generation != generation:
            return
        self._tour_phase = "speaking"
        self._tour_nav_paused = False
        text = f"导览到达确认：{place}"
        if detail:
            text += f"（{detail}）"
        self.win._log_ok(text)
        # Pause briefly at the station before starting narration; the speech
        # callback then waits for real paplay drain plus the tail below.
        self._tour_later(
            TOUR_ARRIVAL_SETTLE_MS,
            generation,
            lambda: self._tour_start_guide(generation, place),
        )

    def _tour_start_guide(self, generation: int, place: str):
        if not self._tour_active or self._tour_generation != generation:
            return
        if self._tour_paused:
            self._tour_deferred = lambda: self._tour_start_guide(generation, place)
            return
        self._speak(
            self._guide_for(place),
            lambda: self._tour_run_or_defer(
                generation,
                lambda: self._tour_after_speech(generation),
            ),
        )

    def _tour_after_speech(self, generation: int):
        if not self._tour_active or self._tour_generation != generation:
            return
        if self._tour_paused:
            self._tour_deferred = lambda: self._tour_after_speech(generation)
            return
        self._tour_phase = "waiting_next"
        index = self._tour_index
        self._tour_later(
            TOUR_ARRIVAL_TAIL_MS,
            generation,
            lambda: self._start_tour_stop(index + 1),
        )

    def _finish_tour(self, success: bool):
        skipped = list(self._tour_skipped)
        total = len(self._tour_stops)
        self._tour_active = False
        self._tour_paused = False
        self._tour_phase = "idle"
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_request_id = None
        self._tour_stops = []
        self._tour_target = None
        self._tour_deferred = None
        self._tour_generation += 1
        self._tour_skipped = []
        self._sync_tour_buttons()
        if success:
            summary = "多站点导览结束"
            if skipped:
                summary += "（跳过：" + "、".join(skipped) + "）"
            self.win._log_ok(summary)
            if not skipped:
                self._speak(TOUR_END)
            elif total and len(skipped) >= total:
                self._speak(TOUR_END_FAILED)
            else:
                self._speak(TOUR_END_PARTIAL)
        else:
            self.win._log("多站点导览未完成")
        self._refresh_status()

    def _stop_tour(self, announce: bool = True, cancel: bool = True):
        if not self._tour_active:
            return
        request_id = self._tour_request_id
        was_waiting = self._tour_waiting or self._tour_nav_paused
        self._tour_active = False
        self._tour_paused = False
        self._tour_phase = "idle"
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_request_id = None
        self._tour_stops = []
        self._tour_target = None
        self._tour_deferred = None
        self._tour_skipped = []
        self._tour_generation += 1
        self._sync_tour_buttons()
        if cancel and (was_waiting or request_id):
            payload = {"request_id": request_id} if request_id else {}
            _nav_request("POST", "/cancel", payload, timeout=1.2)
            self._active_request = None
        self.win._log("导览已停止")
        if announce:
            self._speak(TOUR_STOPPED)
        self._refresh_status()

    def shutdown(self):
        """同步停止 GUI 启动的导航栈、服务与 RViz，窗口退出时调用。"""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._timer.stop()
        self._tour_generation += 1
        self._tour_active = False
        self._tour_paused = False
        self._tour_phase = "idle"
        self._tour_waiting = False
        self._tour_nav_paused = False
        self._tour_deferred = None
        self._tour_stops = []
        self._tour_skipped = []
        for sock in list(self._speak_sockets):
            try:
                sock.abort()
            except Exception:  # noqa: BLE001
                pass
        self._speak_sockets.clear()
        self._stopping = True
        self._stop_requested = True
        procs = (
            (self._stack_proc, "导航栈"),
            (self._service_proc, "导航服务"),
            (self._rviz_proc, "RViz"),
        )
        active = [(proc, label) for proc, label in procs if self._proc_running(proc)]
        trees: list[int] = []
        for proc, label in active:
            pid = proc.processId()
            if pid:
                tree = _process_tree_pids(int(pid))
                trees.extend(tree)
                _signal_process_tree(int(pid), signal.SIGINT)
            else:
                proc.terminate()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and any(_pid_alive(pid) for pid in trees):
            QCoreApplication.processEvents()
            time.sleep(0.05)
        for pid in list(trees):
            if _pid_alive(pid):
                _signal_process_tree(pid, signal.SIGKILL)
        for proc, label in procs:
            if self._proc_running(proc):
                pid = proc.processId()
                if pid:
                    _signal_process_tree(int(pid), signal.SIGKILL)
                else:
                    proc.kill()
        for proc, label in procs:
            if proc is not None and proc.state() != QProcess.NotRunning:
                try:
                    proc.waitForFinished(500)
                except Exception:  # noqa: BLE001
                    pass
        self._stack_proc = None
        self._service_proc = None
        self._rviz_proc = None
        self._stop_trees = []
        _cleanup_stale_nav_socket()
        self._stopping = False
        self._shutting_down = False
