#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Static helper methods extracted from MainWindow.
Utility functions that don't depend on instance state.
"""

import os
import re
import signal
import subprocess
import json
from pathlib import Path

from PySide6.QtWidgets import QWidget, QVBoxLayout, QScrollArea, QLabel, QFrame
from PySide6.QtCore import QProcess
from PySide6.QtGui import QFont

GPU_QUERY_ARGUMENTS = (
    '--query-gpu=index,name,memory.total,memory.used,memory.free',
    '--format=csv,noheader,nounits',
)


def parse_cuda_devices(output: str) -> list[tuple[int, str]]:
    """Parse nvidia-smi output into list of (device_id, name) tuples."""
    devices = []
    for line in output.splitlines():
        index, separator, name = line.partition(",")
        if not separator:
            continue
        try:
            devices.append((int(index.strip()), name.strip()))
        except ValueError:
            continue
    return devices


def parse_proc_cuda_devices() -> list[tuple[int, str]]:
    """Parse GPU information from /proc/driver/nvidia when nvidia-smi fails."""
    devices = []
    proc_path = Path('/proc/driver/nvidia/gpus')
    if not proc_path.exists():
        return devices
    for device_id, information_path in enumerate(
        sorted(proc_path.glob('*/information'))
    ):
        try:
            information = information_path.read_text()
        except OSError:
            continue
        match = re.search(r'^Model:\s*(.+)$', information, re.MULTILINE)
        if match:
            devices.append((device_id, match.group(1).strip()))
    return devices


def bounded_int(value, default: int, minimum: int, maximum: int) -> int:
    """Parse and clamp an integer value to the given range."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if minimum <= parsed <= maximum else default


def available_cuda_devices() -> list[tuple[int, str]]:
    """Enumerate local CUDA devices without making GPU detection a GUI dependency."""
    try:
        result = subprocess.run(
            ["nvidia-smi", *GPU_QUERY_ARGUMENTS],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    devices = []
    if result is not None and result.returncode == 0:
        devices = parse_cuda_devices(result.stdout)
    return devices or [(0, "默认设备（启动前检查可用性）")]


def gpu_query_command(target: dict) -> tuple[str, list[str]] | None:
    """Build the nvidia-smi query command for local or remote execution."""
    if target.get('local', False):
        return 'nvidia-smi', list(GPU_QUERY_ARGUMENTS)
    host = str(target.get('host', '')).strip()
    user = str(target.get('user', '')).strip()
    try:
        port = int(target.get('port', 22))
    except (TypeError, ValueError):
        return None
    if not host or not user or not 1 <= port <= 65535:
        return None
    arguments = ['-p', str(port), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-T']
    key_path = str(target.get('key_path', '')).strip()
    if key_path:
        arguments.extend(('-i', str(Path(key_path).expanduser())))
    remote_command = 'nvidia-smi ' + ' '.join(GPU_QUERY_ARGUMENTS)
    arguments.extend((f'{user}@{host}', remote_command))
    return 'ssh', arguments


def scroll_page(page: QWidget) -> QScrollArea:
    """Wrap a page widget in a scrollable container."""
    scroll = QScrollArea()
    scroll.setObjectName('pageScroll')
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidget(page)
    return scroll


def placeholder_page(title: str, description: str) -> QWidget:
    """Create a simple placeholder page with title and description."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(28, 26, 28, 28)
    heading = QLabel(title)
    heading.setFont(QFont('Sans', 18, QFont.Bold))
    layout.addWidget(heading)
    layout.addWidget(QLabel(description))
    layout.addStretch(1)
    return page


def management_episode_json(raw: str) -> str:
    """Parse episode range string (e.g., '0,5,10' or '0-9') into JSON array."""
    values = []
    for part in raw.replace(' ', '').split(','):
        if not part:
            continue
        if '-' in part:
            start, end = (int(value) for value in part.split('-', 1))
            values.extend(range(start, end + 1))
        else:
            values.append(int(part))
    return json.dumps(sorted(set(values)))


def sensor_camera_profile_by_id(profile_id: str) -> dict:
    """Resolve a camera profile by ID from the global registry."""
    from .constants import SENSOR_CAMERA_PROFILES
    return SENSOR_CAMERA_PROFILES[profile_id]


def process_running(process: QProcess | None) -> bool:
    """Check if a QProcess is currently running."""
    state = getattr(process, 'state', None)
    return callable(state) and state() != QProcess.NotRunning


def dataset_directory_name(repo_id: str) -> str:
    """Return the dataset portion of a LeRobot repo ID (``owner/name``)."""
    return repo_id.strip().rstrip('/').rsplit('/', 1)[-1]


def camera_topics_ready(topics: set[str], compressed: bool | None = None) -> bool:
    """
    Require all four cameras and match the stream format used by the recorder.

    Args:
        topics: Set of available topic names
        compressed: True for compressed, False for raw, None for either
    """
    camera_names = ('cam_left', 'cam_right', 'cam_head', 'cam_base')
    for name in camera_names:
        raw_topic = f'/{name}/color/image'
        compressed_topic = f'{raw_topic}/compressed'
        if compressed is True and compressed_topic not in topics:
            return False
        if compressed is False and raw_topic not in topics:
            return False
        if compressed is None and raw_topic not in topics and compressed_topic not in topics:
            return False
    return True


def process_is_running(process: QProcess | None) -> bool:
    """Alias for process_running for backward compatibility."""
    return process is not None and process.state() != QProcess.NotRunning


def build_control_step(number: str, title: str, description: str,
                      dot, buttons: tuple,
                      state_texts: dict,
                      primary: bool = False):
    """Delegate to ui_kit.build_control_step for consistency."""
    from .ui_kit import build_control_step as ui_build_control_step
    return ui_build_control_step(number, title, description, dot, buttons, state_texts, primary)


def run_ui_callback(callback):
    """Execute a UI callback function."""
    callback()


def iface_exists(iface: str) -> bool:
    """Check if a network interface exists."""
    ret = subprocess.run(
        ['ip', 'link', 'show', iface],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return ret.returncode == 0


def iface_up(iface: str) -> bool:
    """Check if a network interface is up."""
    ret = subprocess.run(
        ['ip', 'link', 'show', iface],
        capture_output=True,
        text=True,
    )
    if ret.returncode != 0:
        return False
    first_line = ret.stdout.splitlines()[0] if ret.stdout else ''
    flags_start = first_line.find('<')
    flags_end = first_line.find('>', flags_start + 1)
    if flags_start == -1 or flags_end == -1:
        return False
    flags = first_line[flags_start + 1:flags_end].split(',')
    return 'UP' in flags


def tactile_serial_blocker(required_sensor_ids: list[str] | None = None) -> str:
    """
    Explain the common CH340/BRLTTY failure before starting ROS.

    Returns diagnostic message if tactile serial ports are missing or inaccessible.
    """
    port_by_sensor = {
        'l_l_inner': 1, 'l_r_inner': 2,
        'r_l_inner': 3, 'r_r_inner': 4,
    }
    selected_ports = [
        port_by_sensor[sensor_id]
        for sensor_id in (required_sensor_ids or port_by_sensor)
        if sensor_id in port_by_sensor
    ]
    configured_ports = [
        f'/dev/serial/by-path/pci-0000:c6:00.3-usb-0:4.{port}:1.0-port0'
        for port in selected_ports
    ]
    missing = [path for path in configured_ports if not os.path.exists(path)]
    inaccessible = [
        path for path in configured_ports
        if os.path.exists(path) and not os.access(path, os.R_OK | os.W_OK)
    ]
    if inaccessible:
        return f'触觉串口存在，但当前用户没有读写权限：{", ".join(inaccessible)}'
    if not missing:
        return None
    usbfs_ports = []
    for port in selected_ports:
        usb_interface = f'/sys/bus/usb/devices/1-4.{port}/1-4.{port}:1.0/driver'
        driver = os.path.basename(os.path.realpath(usb_interface)) if os.path.exists(usb_interface) else ''
        if driver == 'usbfs':
            usbfs_ports.append(f'1-4.{port}')
    if usbfs_ports:
        return (
            f'触觉串口被 BRLTTY/usbfs 占用（USB {", ".join(usbfs_ports)}），'
            '请先停止 brltty.service 并重新插拔传感器'
        )
    return f'未找到所需柔电触觉串口，缺失：{", ".join(missing)}'


def terminate_camera_process(proc: QProcess | None, process_group: bool = False):
    """Gracefully terminate a camera process."""
    if proc is None or proc.state() == QProcess.NotRunning:
        return
    if process_group and proc.processId() > 0:
        try:
            os.killpg(os.getpgid(proc.processId()), signal.SIGTERM)
            return
        except (ProcessLookupError, OSError):
            pass
    proc.terminate()


def force_stop_camera_process(proc: QProcess | None, process_group: bool = False):
    """Forcefully stop a camera process."""
    if proc is None or proc.state() == QProcess.NotRunning:
        return
    if process_group and proc.processId() > 0:
        try:
            os.killpg(os.getpgid(proc.processId()), signal.SIGKILL)
            return
        except (ProcessLookupError, OSError):
            pass
    proc.kill()
