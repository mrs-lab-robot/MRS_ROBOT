"""Inputs and command construction for independent local dataset operations."""
import json
import os

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QGridLayout, QGroupBox, QLabel, QLineEdit


EDIT_OPERATIONS = {'modify-task': '修改任务', 'delete-episodes': '删除 Episodes',
                   'split': '分割数据集', 'merge': '合并数据集'}
OUTPUT_FIELDS = {'modify-task': 'edit_manage_modify_repo',
                 'delete-episodes': 'edit_manage_delete_repo', 'merge': 'edit_manage_merge_repo'}


def output_name_field(host, command):
    attribute = OUTPUT_FIELDS.get(command)
    return getattr(host, attribute) if attribute else None


def build_edit_card(host, button_style):
    card = QGroupBox('编辑与整理（每项均生成新数据集）')
    layout = QGridLayout(card)
    layout.setHorizontalSpacing(14)
    layout.setVerticalSpacing(10)
    specs = [
        ('modify-task', [
            ('新数据集名称', 'edit_manage_modify_repo', '例如 pick_TEST08_task_v2'),
            ('新任务描述', 'edit_manage_task', '例如 grasp_block')]),
        ('delete-episodes', [
            ('新数据集名称', 'edit_manage_delete_repo', '例如 pick_TEST08_drop_ep0_v2'),
            ('删除 Episodes', 'edit_manage_episodes', '例如 0 或 0,5,10 或 0-9')]),
        ('split', [
            ('分割配置 JSON', 'edit_manage_splits', '{"train": [0], "val": [1]}')]),
        ('merge', [
            ('新数据集名称', 'edit_manage_merge_repo', '例如 pick_TEST06_08_merged_v2'),
            ('输入数据集', 'edit_manage_merge_inputs', '例如 pick_TEST06,pick_TEST08')]),
    ]
    for position, (command, fields) in enumerate(specs):
        group = QGroupBox(EDIT_OPERATIONS[command])
        group.setObjectName('datasetOperation_' + command)
        inputs = QGridLayout(group)
        for row, (label, attribute, example) in enumerate(fields):
            inputs.addWidget(QLabel(label), row, 0)
            field = QLineEdit()
            field.setObjectName(attribute)
            field.setPlaceholderText(example)
            palette = field.palette()
            palette.setColor(QPalette.PlaceholderText, QColor('#8a8f98'))
            field.setPalette(palette)
            setattr(host, attribute, field)
            inputs.addWidget(field, row, 1)
        if command == 'split':
            note = QLabel('自动命名为“源名称_分组名”；例如 pick_TEST08_train / pick_TEST08_val。')
            note.setWordWrap(True)
            inputs.addWidget(note, len(fields), 0, 1, 2)
            host.edit_manage_splits.setToolTip(
                '请实际输入 JSON；两个 episode 可用 {"train": [0], "val": [1]}。\n'
                '也支持 {"train": 0.8, "val": 0.2}，但每组至少需要一个 episode。\n'
                '再次分割可改用 train_v2 / val_v2，避免覆盖已有目录。')
        button = host._button(EDIT_OPERATIONS[command], 'secondary')
        button.setProperty('datasetManagementRunning', False)
        button.setStyleSheet(button_style)
        button.clicked.connect(lambda _checked=False, cmd=command: host._run_dataset_management(cmd))
        host.dataset_management_buttons[command] = button
        inputs.addWidget(button, len(fields) + 1, 0, 1, 2)
        inputs.setColumnStretch(1, 1)
        layout.addWidget(group, position // 2, position % 2)
    note = QLabel('每次只执行所选框内的操作。修改、删除、合并启动后清空本项输出名称，下次需重新填写。')
    note.setWordWrap(True)
    layout.addWidget(note, 2, 0, 1, 2)
    layout.setColumnStretch(0, 1)
    layout.setColumnStretch(1, 1)
    return card


def _local_name(value):
    if not value or value.startswith('.') or '/' in value or '\\' in value:
        raise ValueError('数据集名称必须是本地目录名，不能以点开头或包含路径分隔符。')
    return value


def _new_name(host, command, root, *, local=True):
    name = output_name_field(host, command).text().strip()
    if not name:
        raise ValueError(f'{EDIT_OPERATIONS[command]}：请重新输入本项的新数据集名称。')
    _local_name(name)
    if local and os.path.lexists(os.path.join(root, name)):
        raise ValueError(f'目标已存在，拒绝覆盖：{name}；请重新输入新的数据集名称。')
    return name


def _episodes(raw):
    if not raw.strip():
        raise ValueError('请填写要删除的 Episodes，例如 0 或 0,5,10 或 0-9。')
    values = []
    try:
        for part in raw.replace(' ', '').split(','):
            if not part:
                raise ValueError()
            if '-' in part:
                start, end = (int(v) for v in part.split('-', 1))
                if start < 0 or end < start:
                    raise ValueError()
                values.extend(range(start, end + 1))
            else:
                value = int(part)
                if value < 0:
                    raise ValueError()
                values.append(value)
    except ValueError:
        raise ValueError('Episodes 格式应为非负编号，例如 0,5,10 或 0-9。') from None
    return json.dumps(sorted(set(values)))


def build_management_args(host, command, script, *, local=True):
    """Read shared paths and only the fields belonging to the selected command."""
    if command not in {*EDIT_OPERATIONS, 'info', 'show-tasks', 'list-episodes'}:
        raise ValueError('未知数据管理操作。')
    root = host.edit_manage_root.text().strip()
    if local:
        root = os.path.expanduser(root)
    if not root:
        raise ValueError('请选择数据集根目录。')
    args = [script, command, '--root', root]
    if command != 'merge':
        repo = host.edit_manage_repo.text().strip()
        if local:
            repo = os.path.expanduser(repo)
        if not repo:
            raise ValueError('请输入源数据集名称。')
        if os.path.isabs(repo):
            root, repo = os.path.split(os.path.normpath(repo))
            args = [script, command, '--root', root]
        _local_name(repo)
        args += ['--repo_id', repo]
    if command == 'modify-task':
        new_repo = _new_name(host, command, root, local=local)
        task = host.edit_manage_task.text().strip()
        if not task:
            raise ValueError('修改任务：请填写新任务描述，例如 grasp_block。')
        args += ['--new_repo_id', new_repo, '--new_task', task]
    elif command == 'delete-episodes':
        new_repo = _new_name(host, command, root, local=local)
        args += ['--new_repo_id', new_repo, '--episode_indices', _episodes(host.edit_manage_episodes.text())]
    elif command == 'split':
        raw = host.edit_manage_splits.text().strip()
        if not raw:
            raise ValueError('请填写分割配置 JSON，例如 {"train": [0], "val": [1]}。')
        try:
            spec = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError(f'分割配置不是合法 JSON（第 {error.lineno} 行、第 {error.colno} 列）：'
                             f'{error.msg}；输入：{raw!r}') from None
        if not isinstance(spec, dict) or len(spec) < 2:
            raise ValueError('分割配置至少需要两个分组，例如 {"train": [0], "val": [1]}。')
        for group in spec:
            _local_name(group)
            target = f'{repo}_{group}'
            if local and os.path.lexists(os.path.join(root, target)):
                raise ValueError(f'分割目标已存在，拒绝覆盖：{target}；请使用新的分组名，例如 train_v2 / val_v2。')
        args += ['--splits', json.dumps(spec)]
    elif command == 'merge':
        new_repo = _new_name(host, command, root, local=local)
        names = [v.strip() for v in host.edit_manage_merge_inputs.text().split(',') if v.strip()]
        if len(names) < 2 or len(set(names)) != len(names):
            raise ValueError('合并需要至少两个不同的数据集名称，用英文逗号分隔。')
        for name in names:
            _local_name(name)
        args += ['--new_repo_id', new_repo, '--repo_ids', json.dumps(names)]
    return args
