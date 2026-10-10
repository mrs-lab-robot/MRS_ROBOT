#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""远程机器目录浏览（数据采集页「存放路径」的「浏览」按钮，远程 target 专用）。

通过 ssh 在目标机器上列出子目录：双击进入、支持手输路径与上一级，确定后返回所选目录。
"""

from __future__ import annotations

import posixpath
import shlex
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)


def _ssh_directory_args(target: dict, remote_path: str) -> list[str] | None:
    host = str(target.get('host', '')).strip()
    user = str(target.get('user', '')).strip()
    try:
        port = int(target.get('port', 22))
    except (TypeError, ValueError):
        return None
    if not host or not user or not 1 <= port <= 65535:
        return None
    arguments = ['-p', str(port), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6', '-T']
    key_path = str(target.get('key_path', '')).strip()
    if key_path:
        arguments.extend(('-i', str(Path(key_path).expanduser())))
    script = f'cd {shlex.quote(remote_path or "~")} && pwd && ls -1p'
    arguments.extend((f'{user}@{host}', f'bash -lc {shlex.quote(script)}'))
    return arguments


def list_remote_directories(
    target: dict, remote_path: str, *, timeout_s: float = 8.0
) -> tuple[str, list[str]]:
    """在目标机器上列出目录，返回 (解析后的绝对路径, 子目录名列表)。"""
    arguments = _ssh_directory_args(target, remote_path)
    if arguments is None:
        raise ValueError('远程机器配置不完整（需要 host/user/port）。')
    try:
        result = subprocess.run(
            ['ssh', *arguments],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'ssh 执行失败：{exc}') from exc
    if result.returncode != 0:
        lines = (result.stderr or '').strip().splitlines()
        raise RuntimeError(lines[-1] if lines else 'ssh 返回非零状态')
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError('目标目录不可达或为空。')
    resolved = lines[0].strip()
    directories = sorted(
        line.rstrip('/')
        for line in lines[1:]
        if line.endswith('/') and line not in ('./', '../')
    )
    return resolved, directories[:250]


class RemoteDirectoryChooserDialog(QDialog):
    """ssh 远程目录选择器（用 exec() 模态打开）。"""

    def __init__(self, parent, target: dict, initial_path: str = ''):
        super().__init__(parent)
        name = str(target.get('name') or target.get('host') or '远程机器')
        self.setWindowTitle(f'选择数据集存放目录 · {name}')
        self.resize(560, 420)
        self._target = dict(target)
        self._error = ''

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel('路径'))
        self.path_edit = QLineEdit(initial_path)
        self.path_edit.setPlaceholderText('例如 /nvme3/projects/MRS_ROBOT_sim/.../datasets')
        row.addWidget(self.path_edit, 1)
        self.goto_button = QPushButton('进入')
        row.addWidget(self.goto_button)
        layout.addLayout(row)

        self.hint_label = QLabel('双击进入子目录；确认后点「确定」。')
        layout.addWidget(self.hint_label)
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self
        )
        self.buttons.button(QDialogButtonBox.Ok).setText('确定')
        self.buttons.button(QDialogButtonBox.Cancel).setText('取消')
        layout.addWidget(self.buttons)

        self.goto_button.clicked.connect(self._on_goto_clicked)
        self.path_edit.returnPressed.connect(self._on_goto_clicked)
        self.list_widget.itemActivated.connect(self._on_item_activated)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.reload(initial_path)

    def selected_path(self) -> str:
        return self.path_edit.text().strip()

    def _on_goto_clicked(self):
        self.reload(self.path_edit.text())

    def _on_item_activated(self, item: QListWidgetItem):
        base = self.path_edit.text().strip() or '~'
        self.reload(posixpath.normpath(posixpath.join(base, item.text())))

    def reload(self, path: str):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            resolved, directories = list_remote_directories(self._target, path)
        except (OSError, ValueError, RuntimeError) as exc:
            self._error = str(exc)
            self.hint_label.setText(f'无法读取目录：{self._error}')
            self.list_widget.clear()
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._error = ''
        self.path_edit.setText(resolved)
        self.hint_label.setText('双击进入子目录；确认后点「确定」。')
        self.list_widget.clear()
        if resolved not in ('/', ''):
            parent_item = QListWidgetItem('..')
            parent_item.setToolTip('上一级目录')
            self.list_widget.addItem(parent_item)
        for directory in directories:
            self.list_widget.addItem(directory)

    def accept(self):
        if self._error:
            self.reload(self.path_edit.text())
            if self._error:
                return
        super().accept()
