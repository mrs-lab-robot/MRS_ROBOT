#!/usr/bin/env python3
"""
仿真传感页 Arena 接入活体端到端冒烟测试

前提：用户自己启动了 Arena kit（24105 活着）
行为：
  - 如果 24105 不可达 → SKIP（优雅跳过，退出码 0）
  - 如果可达 → 走完整链路：仿真模式 → 传感页 → 运行时识别 → 相机状态 →
    勾选「显示」→ 等待应用内预览真实收到 Arena 画面 → 截图 → PASS/FAIL
"""
import sys
import os
import time
import socket
import json
import tempfile
import urllib.request
import urllib.error
from pathlib import Path

# offscreen 环境
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings, QTimer, QEventLoop

# 从本文件位置解析包路径（任何 checkout/副本都适用）
_PKG_ROOT = Path(__file__).resolve().parents[1]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from openflex_gui.main_window import MainWindow, PAGE_SENSORS

# ─── 常量 ───────────────────────────────────────────────────────────
ARENA_API_URL = 'http://127.0.0.1:24105/api/v1/status'
ARENA_CAPTURE_PORT = 24104  # UDP 相机流端口
EVIDENCE_DIR = Path(os.environ.get(
    'SENSOR_SMOKE_EVIDENCE_DIR', tempfile.gettempdir()
))


def settle(ms=500):
    """等待 Qt 事件循环稳定"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def check_arena_kit_alive():
    """探测 Arena Kit 24105 API 是否可达"""
    try:
        with urllib.request.urlopen(ARENA_API_URL, timeout=1.0) as response:
            if response.status == 200:
                payload = json.loads(response.read().decode('utf-8'))
                return payload.get('api_version') == 1
    except (OSError, urllib.error.URLError, ValueError, KeyError):
        pass
    return False


def check_udp_port_free(port: int) -> bool:
    """检查 UDP 端口是否空闲"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(('127.0.0.1', port))
        sock.close()
        return True
    except OSError:
        return False


def wait_for_app_preview(window, key='head', timeout_sec=15):
    """
    勾选「显示」，等待应用内预览真实收到一帧画面。
    返回：(成功, 描述)
    """
    preview_check = window.camera_controls[key]['preview']
    preview_check.setChecked(True)
    settle(300)
    label = window.camera_preview_labels[key]
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        settle(300)
        pixmap = label.pixmap()
        if pixmap is not None and not pixmap.isNull():
            return True, f'预览格已出画面（{pixmap.width()}x{pixmap.height()}）'
    log_text = window.sensor_log_view.toPlainText()
    return False, f'{timeout_sec}s 内应用预览未出画面；日志尾部：{log_text[-300:]}'


def main():
    print('=== 仿真传感页 Arena 接入活体冒烟测试 ===\n')

    # 探测 Arena Kit
    print(f'[1/6] 探测 Arena Kit @ {ARENA_API_URL}')
    if not check_arena_kit_alive():
        print('SKIP: no live arena kit')
        return 0  # 优雅跳过

    print('[OK] Arena Kit 活跃\n')

    # 创建 MainWindow（独立 /tmp ini）
    print('[2/6] 创建 MainWindow（独立 /tmp ini）')
    app = QApplication.instance() or QApplication(sys.argv)
    settings = QSettings(
        os.path.join(tempfile.gettempdir(), 'sensfix_smoke.ini'),
        QSettings.IniFormat,
    )
    window = MainWindow(settings=settings)
    window.resize(1280, 1400)
    window.show()
    settle(800)
    print('[OK] MainWindow 已创建\n')

    # 切换到仿真模式
    print('[3/6] 切换到仿真模式')
    window.btn_runtime_mode_sim.click()
    settle(500)
    if window.runtime_mode != 'sim':
        print(f'FAIL: 仿真模式切换失败，当前 {window.runtime_mode}')
        return 1

    if window.simulation_target_combo.currentData() != 'local':
        print(f'FAIL: 当前 target 不是 local，是 {window.simulation_target_combo.currentData()}')
        return 1

    print('[OK] 已切换到仿真模式（local target）\n')

    # 跳转到传感页，等待定时器运行
    print('[4/6] 跳转到传感页，等待定时器运行')
    window._set_page(PAGE_SENSORS)
    settle(2000)  # 让定时器有时间刷新状态
    print('[OK] 传感页已加载\n')

    # 验证运行时活跃
    print('[5/6] 验证运行时与相机状态')
    results = {}

    is_active = window._simulation_runtime_active()
    results['runtime_active'] = is_active
    print(f'  - _simulation_runtime_active(): {is_active}')

    if not is_active:
        print('FAIL: 运行时未活跃，Arena Kit 在线但未被检测到')
        return 1

    window._refresh_simulation_sensor_controls()

    camera_status_ok = True
    for key in ('head', 'left', 'right', 'base'):
        status_text = window.camera_controls[key]['status'].text()
        is_started = '已启动' in status_text and '●' in status_text
        results[f'camera_{key}_status'] = status_text
        print(f'  - 相机 {key} 状态: "{status_text}" → {"OK" if is_started else "FAIL"}')
        if not is_started:
            camera_status_ok = False

    if not camera_status_ok:
        print('FAIL: 至少一路相机状态不是"● 已启动"')
        return 1

    preview_enabled_ok = True
    for key in ('head', 'left', 'right', 'base'):
        preview = window.camera_controls[key]['preview']
        enabled = preview.isEnabled()
        results[f'camera_{key}_preview_enabled'] = enabled
        print(f'  - 相机 {key}「显示」enabled: {enabled}')
        if not enabled:
            preview_enabled_ok = False

    if not preview_enabled_ok:
        print('FAIL: 至少一路相机「显示」未启用')
        return 1

    print('[OK] 运行时活跃，所有相机状态正确\n')

    # 端到端：勾选「显示」→ 应用内预览收到真实画面
    print('[6/6] 勾选头部相机「显示」，等待应用内预览收到画面')
    if not check_udp_port_free(ARENA_CAPTURE_PORT):
        print(f'[SKIP] 端口 {ARENA_CAPTURE_PORT} 被其它进程占用，无法验证应用内预览')
        results['preview_frame'] = 'SKIP'
    else:
        ok, detail = wait_for_app_preview(window, key='head', timeout_sec=15)
        results['preview_frame'] = ok
        if ok:
            print(f'[OK] {detail}')
        else:
            print(f'FAIL: {detail}')
            return 1
    print()

    # 截图保存
    print('[截图] 保存传感页截图')
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime('%Y%m%d_%H%M%S')
    screenshot_path = EVIDENCE_DIR / f'live_smoke_{timestamp}.png'
    scroll = window.page_stack.currentWidget()
    inner = scroll.widget() or scroll
    inner.grab().save(str(screenshot_path))
    print(f'[OK] 已保存：{screenshot_path}\n')

    # 汇总结果
    print('=== 冒烟测试结果 ===')
    print(json.dumps(results, indent=2, ensure_ascii=False))
    print('\n[PASS] 所有核心检查通过')

    window.close()
    return 0


if __name__ == '__main__':
    exit_code = main()
    sys.exit(exit_code)
