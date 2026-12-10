"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ..main_window import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFont,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QProgressBar,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    Qt,
    _WORKSPACE_DIR,
    os
)
from ..arena_evaluation import OPENFLEX_BATCH_TASKS


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('inferencePage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 22, 28, 20)
    root.setSpacing(14)

    header = QFrame()
    header.setObjectName('inferenceHeader')
    header_layout = QHBoxLayout(header)
    header_layout.setContentsMargins(0, 0, 0, 2)
    title_stack = QVBoxLayout()
    title = QLabel('模型推理')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    subtitle = QLabel('选择模型、启动输入传感器并运行推理。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    self.inference_page_title = title
    self.evaluation_page_notice = QLabel(
        '选择模型后，可在 Arena 后端上按任务、seed range 和回合数运行评测。'
    )
    self.evaluation_page_notice.setObjectName('evaluationBackendNotice')
    self.evaluation_page_notice.setWordWrap(True)
    title_stack.addWidget(title)
    title_stack.addWidget(subtitle)
    title_stack.addWidget(self.evaluation_page_notice)
    header_layout.addLayout(title_stack, 1)
    root.addWidget(header)

    content = QWidget()
    content.setObjectName('inferenceContent')
    content_layout = QVBoxLayout(content)
    content_layout.setContentsMargins(0, 0, 4, 0)
    content_layout.setSpacing(12)

    model_card = QFrame()
    self.inference_model_card = model_card
    model_card.setObjectName('inferenceModelCard')
    model_card.setProperty('workflowCard', True)
    model_card_layout = QVBoxLayout(model_card)
    model_card_layout.setContentsMargins(14, 12, 14, 14)
    model_card_layout.setSpacing(10)
    model_title = QLabel('模型配置')
    model_title.setObjectName('cardTitle')
    model_card_layout.addWidget(model_title)
    model_layout = QGridLayout()
    model_layout.setHorizontalSpacing(10)
    model_layout.setVerticalSpacing(8)
    model_card_layout.addLayout(model_layout)
    model_layout.addWidget(QLabel('推理环境'), 0, 0)
    self.inference_backend_combo = QComboBox()
    self.inference_backend_combo.setObjectName('inferenceBackend')
    self.inference_backend_combo.addItem('LeRobot 策略', 'lerobot')
    self.inference_backend_combo.addItem('GR00T N1.6（本机）', 'groot16')
    self.inference_backend_combo.currentIndexChanged.connect(
        self._on_inference_backend_changed
    )
    model_layout.addWidget(self.inference_backend_combo, 0, 1, 1, 3)

    model_layout.addWidget(QLabel('模型目录'), 1, 0)
    self.inference_model_path_edit = QLineEdit(os.path.join(_WORKSPACE_DIR, 'outputs'))
    self.inference_model_path_edit.setObjectName('inferenceModelPath')
    self.inference_model_path_edit.setPlaceholderText('例如：/home/user/openflex_ws/outputs')
    model_layout.addWidget(self.inference_model_path_edit, 1, 1)
    model_browse = self._button('选择目录', 'secondary')
    self.inference_model_browse_button = model_browse
    model_browse.setObjectName('inferenceModelBrowseButton')
    model_browse.clicked.connect(self._choose_inference_model)
    model_layout.addWidget(model_browse, 1, 2)
    refresh_models = self._button('刷新', 'secondary')
    self.inference_model_refresh_button = refresh_models
    refresh_models.setObjectName('inferenceModelRefreshButton')
    refresh_models.setToolTip('重新扫描模型和 checkpoint')
    refresh_models.clicked.connect(self._refresh_inference_model_catalog)
    model_layout.addWidget(refresh_models, 1, 3)

    model_layout.addWidget(QLabel('模型'), 2, 0)
    self.inference_experiment_combo = QComboBox()
    self.inference_experiment_combo.setObjectName('inferenceExperiment')
    self.inference_experiment_combo.addItem('请选择模型', None)
    self.inference_experiment_combo.currentIndexChanged.connect(
        self._on_inference_experiment_changed
    )
    model_layout.addWidget(self.inference_experiment_combo, 2, 1)
    model_layout.addWidget(QLabel('Checkpoint'), 2, 2)
    self.inference_checkpoint_combo = QComboBox()
    self.inference_checkpoint_combo.setObjectName('inferenceCheckpoint')
    self.inference_checkpoint_combo.addItem('请先选择模型', None)
    self.inference_checkpoint_combo.currentIndexChanged.connect(
        self._on_inference_checkpoint_changed
    )
    model_layout.addWidget(self.inference_checkpoint_combo, 2, 3)

    model_type_label = QLabel('请选择模型和 checkpoint')
    model_type_label.setObjectName('inferenceDetectedModel')
    model_type_label.setWordWrap(True)
    self.inference_detected_model = model_type_label
    model_layout.addWidget(model_type_label, 3, 0, 1, 4)

    inputs_card = QFrame()
    self.inference_inputs_card = inputs_card
    inputs_card.setObjectName('inferenceInputsCard')
    inputs_layout = QGridLayout(inputs_card)
    inputs_layout.setContentsMargins(10, 6, 10, 6)
    inputs_layout.setHorizontalSpacing(14)
    inputs_layout.setVerticalSpacing(4)
    inputs_layout.addWidget(QLabel('自动解析的输入'), 0, 0, 1, 4)
    self.inference_input_summary = QLabel('等待选择 checkpoint')
    self.inference_input_summary.setObjectName('inferenceInputSummary')
    self.inference_input_summary.setWordWrap(True)
    inputs_layout.addWidget(self.inference_input_summary, 1, 0, 1, 4)
    self.inference_schema_edit = QLineEdit('auto')
    self.inference_schema_edit.setObjectName('inferenceSchemaPath')
    self.inference_schema_edit.setReadOnly(True)
    self.inference_camera_edit = QLineEdit('auto')
    self.inference_camera_edit.setObjectName('inferenceCameraConfig')
    self.inference_camera_edit.setReadOnly(True)
    model_layout.addWidget(inputs_card, 3, 0, 1, 4)

    model_hint = QLabel('选择 checkpoint 后自动解析输入。')
    model_hint.setObjectName('inferenceHint')
    model_hint.setWordWrap(True)
    model_layout.addWidget(model_hint, 4, 0, 1, 4)

    sensor_card = QFrame()
    sensor_card.setObjectName('inferenceSensorsCard')
    sensor_card.setProperty('workflowCard', True)
    sensor_layout = QVBoxLayout(sensor_card)
    sensor_layout.setContentsMargins(14, 12, 14, 14)
    sensor_layout.setSpacing(8)
    self.inference_sensors_card = sensor_card
    sensor_title = QLabel('推理检查')
    sensor_title.setObjectName('cardTitle')
    sensor_layout.addWidget(sensor_title)
    sensor_hint = QLabel('检查模型、整机控制及当前 checkpoint 所需的输入传感器。')
    sensor_hint.setObjectName('inferenceHint')
    sensor_hint.setWordWrap(True)
    sensor_layout.addWidget(sensor_hint)
    sensor_actions = QHBoxLayout()
    self.inference_sensor_prepare_button = self._button('启动所需传感器', 'primary')
    self.inference_sensor_prepare_button.setObjectName('inferenceSensorPrepareButton')
    self.inference_sensor_prepare_button.clicked.connect(self._on_prepare_inference_sensors)
    self.inference_sensor_close_button = self._button('关闭本页传感器', 'secondary')
    self.inference_sensor_close_button.setObjectName('inferenceSensorCloseButton')
    self.inference_sensor_close_button.clicked.connect(self._on_close_inference_sensors)
    sensor_actions.addWidget(self.inference_sensor_prepare_button)
    sensor_actions.addWidget(self.inference_sensor_close_button)
    self.inference_sensor_status = QLabel('所需传感器请在“传感启动”页面开启。')
    self.inference_sensor_status.setObjectName('inferenceSensorStatus')
    self.inference_sensor_status.setWordWrap(True)
    sensor_actions.addWidget(self.inference_sensor_status, 1)
    sensor_layout.addLayout(sensor_actions)
    self.inference_sensor_condition_labels = {}
    condition_layout = QGridLayout()
    self.inference_sensor_check_grid = condition_layout
    condition_layout.setHorizontalSpacing(10)
    condition_layout.setVerticalSpacing(8)
    for key, title in (
        ('model', '模型 / Checkpoint'),
        ('wholebody', '整机控制'),
        ('camera', '相机'),
        ('tactile', '触觉'),
        ('radar', '雷达'),
        ('localization', '定位'),
    ):
        condition_row = QFrame()
        condition_row.setObjectName(f'inferenceCheckCard{key.title()}')
        condition_row.setProperty('workflowCard', True)
        condition_row_layout = QHBoxLayout(condition_row)
        condition_row_layout.setContentsMargins(10, 6, 10, 6)
        condition_title = QLabel(title)
        condition_title.setObjectName('cardCopy')
        condition_row_layout.addWidget(condition_title, 1)
        condition_state = QLabel('等待 checkpoint')
        condition_state.setObjectName(f'inferenceSensorCondition{key.title()}')
        condition_state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        condition_state.setProperty('state', 'unknown')
        self.inference_sensor_condition_labels[key] = condition_state
        condition_row_layout.addWidget(condition_state)
        row, column = divmod(len(self.inference_sensor_condition_labels) - 1, 2)
        condition_layout.addWidget(condition_row, row, column)
    sensor_layout.addLayout(condition_layout)
    self.inference_sensor_detail = QLabel('等待选择 checkpoint')
    self.inference_sensor_detail.setObjectName('inferenceSensorDetail')
    self.inference_sensor_detail.setWordWrap(True)
    sensor_layout.addWidget(self.inference_sensor_detail)

    task_card = QFrame()
    self.inference_task_card = task_card
    self.inference_topology_card = task_card
    task_card.setObjectName('inferenceTaskCard')
    task_card.setProperty('workflowCard', True)
    task_card_layout = QVBoxLayout(task_card)
    task_card_layout.setContentsMargins(14, 12, 14, 14)
    task_card_layout.setSpacing(10)
    task_title = QLabel('推理配置')
    task_title.setObjectName('cardTitle')
    task_card_layout.addWidget(task_title)
    task_layout = QGridLayout()
    task_layout.setHorizontalSpacing(10)
    task_layout.setVerticalSpacing(8)
    task_card_layout.addLayout(task_layout)
    task_layout.addWidget(QLabel('推理名称'), 0, 0)
    self.inference_name_edit = QLineEdit('inference_run')
    self.inference_name_edit.setObjectName('inferenceName')
    self.inference_name_edit.setPlaceholderText('例如：pick_test06_real_001')
    task_layout.addWidget(self.inference_name_edit, 0, 1, 1, 2)
    task_layout.addWidget(QLabel('任务指令'), 0, 3)
    self.inference_task_edit = QLineEdit()
    self.inference_task_edit.setObjectName('inferenceTask')
    self.inference_task_edit.setPlaceholderText('例如：pick up the object')
    task_layout.addWidget(self.inference_task_edit, 0, 4, 1, 4)
    task_layout.addWidget(QLabel('运行拓扑'), 1, 0)
    self.inference_topology_combo = QComboBox()
    self.inference_topology_combo.setObjectName('inferenceTopologyCombo')
    self.inference_topology_combo.addItem('本机同步', 'sync_local')
    self.inference_topology_combo.addItem('本机异步', 'async_local')
    self.inference_topology_combo.addItem('远程异步', 'async_remote')
    task_layout.addWidget(self.inference_topology_combo, 1, 1, 1, 7)
    self.inference_server_host_label = QLabel('服务主机')
    task_layout.addWidget(self.inference_server_host_label, 2, 0)
    self.inference_server_host_edit = QLineEdit('127.0.0.1')
    self.inference_server_host_edit.setObjectName('inferenceServerHost')
    self.inference_server_host_edit.setPlaceholderText('机器人可访问的主机地址')
    task_layout.addWidget(self.inference_server_host_edit, 2, 1, 1, 2)
    self.inference_server_port_label = QLabel('端口')
    task_layout.addWidget(self.inference_server_port_label, 2, 3)
    self.inference_server_port_spin = QSpinBox()
    self.inference_server_port_spin.setObjectName('inferenceServerPort')
    self.inference_server_port_spin.setRange(1, 65535)
    self.inference_server_port_spin.setValue(8080)
    task_layout.addWidget(self.inference_server_port_spin, 2, 4, 1, 4)
    task_layout.addWidget(QLabel('评估数据集 ID'), 3, 0)
    self.inference_dataset_edit = QLineEdit('local/eval_openflex_policy')
    self.inference_dataset_edit.setObjectName('inferenceDatasetRepo')
    task_layout.addWidget(self.inference_dataset_edit, 3, 1, 1, 7)
    task_layout.addWidget(QLabel('评估数据目录'), 4, 0)
    self.inference_output_edit = QLineEdit(os.path.join(_WORKSPACE_DIR, 'datasets', 'inference'))
    self.inference_output_edit.setObjectName('inferenceOutputDirectory')
    output_browse = self._button('…', 'secondary')
    output_browse.setObjectName('inferenceOutputBrowseButton')
    output_browse.setFixedWidth(36)
    output_browse.setToolTip('选择评估数据保存目录')
    output_browse.clicked.connect(self._choose_inference_output_dir)
    task_layout.addWidget(self.inference_output_edit, 4, 1, 1, 6)
    task_layout.addWidget(output_browse, 4, 7)
    self.inference_save_checkbox = QCheckBox('保存评估数据')
    self.inference_save_checkbox.setObjectName('inferenceSaveData')
    self.inference_save_checkbox.setChecked(True)
    self.inference_save_checkbox.toggled.connect(self._on_inference_save_toggled)
    task_layout.addWidget(self.inference_save_checkbox, 5, 0, 1, 2)
    self.inference_push_checkbox = QCheckBox('上传到 Hugging Face Hub')
    self.inference_push_checkbox.setObjectName('inferencePushToHub')
    self.inference_push_checkbox.setChecked(False)
    task_layout.addWidget(self.inference_push_checkbox, 5, 2, 1, 3)
    task_layout.addWidget(QLabel('策略设备'), 6, 0)
    self.inference_device_combo = QComboBox()
    self.inference_device_combo.setObjectName('inferenceDevice')
    self.inference_device_combo.addItems(['自动选择', 'CPU', 'CUDA'])
    task_layout.addWidget(self.inference_device_combo, 6, 1)
    task_layout.addWidget(QLabel('回合数'), 6, 2)
    self.inference_episodes_spin = QSpinBox()
    self.inference_episodes_spin.setObjectName('inferenceEpisodes')
    self.inference_episodes_spin.setRange(1, 1000)
    self.inference_episodes_spin.setValue(1)
    task_layout.addWidget(self.inference_episodes_spin, 6, 3)
    task_layout.addWidget(QLabel('单回合时长 (s)'), 6, 4)
    self.inference_episode_time_spin = QSpinBox()
    self.inference_episode_time_spin.setObjectName('inferenceEpisodeTime')
    self.inference_episode_time_spin.setRange(1, 3600)
    self.inference_episode_time_spin.setValue(120)
    task_layout.addWidget(self.inference_episode_time_spin, 6, 5)
    task_layout.addWidget(QLabel('FPS'), 6, 6)
    self.inference_fps_spin = QSpinBox()
    self.inference_fps_spin.setObjectName('inferenceFps')
    self.inference_fps_spin.setRange(1, 120)
    self.inference_fps_spin.setValue(15)
    self.inference_fps_spin.valueChanged.connect(self._on_inference_fps_changed)
    task_layout.addWidget(self.inference_fps_spin, 6, 7)
    task_layout.addWidget(QLabel('执行机器'), 7, 0)
    self.inference_machine_combo = QComboBox()
    self.inference_machine_combo.setObjectName('inferenceExecutionMachineCombo')
    self.inference_machine_combo.currentIndexChanged.connect(
        self._invalidate_simulation_inference_preflight
    )
    task_layout.addWidget(self.inference_machine_combo, 7, 1, 1, 7)

    arena_card = QFrame()
    self.arena_inference_card = arena_card
    arena_card.setObjectName('arenaInferenceCard')
    arena_card.setProperty('workflowCard', True)
    arena_layout = QGridLayout(arena_card)
    arena_layout.setContentsMargins(14, 12, 14, 14)
    arena_layout.setHorizontalSpacing(10)
    arena_layout.setVerticalSpacing(8)
    arena_layout.addWidget(QLabel('Arena 任务 ID'), 0, 0)
    self.arena_inference_task_id_edit = QLineEdit('openflex_dual_arm_box_transport')
    self.arena_inference_task_id_edit.setObjectName('arenaInferenceTaskId')
    arena_layout.addWidget(self.arena_inference_task_id_edit, 0, 1, 1, 3)
    arena_layout.addWidget(QLabel('起始 seed'), 1, 0)
    self.arena_inference_seed_start_spin = QSpinBox()
    self.arena_inference_seed_start_spin.setObjectName('arenaInferenceSeedStart')
    self.arena_inference_seed_start_spin.setRange(0, 2_147_483_647)
    self.arena_inference_seed_start_spin.setValue(1000)
    arena_layout.addWidget(self.arena_inference_seed_start_spin, 1, 1)
    arena_layout.addWidget(QLabel('结果 JSON'), 1, 2)
    self.arena_inference_result_edit = QLineEdit(
        os.path.join(_WORKSPACE_DIR, 'outputs', 'arena_evaluation.json')
    )
    self.arena_inference_result_edit.setObjectName('arenaInferenceResultPath')
    arena_layout.addWidget(self.arena_inference_result_edit, 1, 3)
    self.arena_inference_status = QLabel('Arena 后端未选择')
    self.arena_inference_status.setObjectName('arenaInferenceStatus')
    self.arena_inference_status.setWordWrap(True)
    arena_layout.addWidget(self.arena_inference_status, 2, 0, 1, 4)
    content_layout.addWidget(model_card)
    content_layout.addWidget(task_card)
    content_layout.addWidget(arena_card)

    batch_card = QFrame()
    self.arena_batch_evaluation_card = batch_card
    batch_card.setObjectName('arenaBatchEvaluationCard')
    batch_card.setProperty('workflowCard', True)
    batch_layout = QGridLayout(batch_card)
    batch_layout.setContentsMargins(14, 12, 14, 14)
    batch_layout.setHorizontalSpacing(10)
    batch_layout.setVerticalSpacing(8)
    batch_layout.addWidget(QLabel('批量评测 · Tasks'), 0, 0)
    self.arena_batch_task_checks = {}
    task_row = QHBoxLayout()
    for task_id, task_name in OPENFLEX_BATCH_TASKS:
        task_check = QCheckBox(task_name)
        task_check.setObjectName(f'arenaBatchTask_{task_id}')
        task_check.setProperty('taskId', task_id)
        task_check.stateChanged.connect(
            lambda _state: self._refresh_simulation_task_buttons()
        )
        task_row.addWidget(task_check)
        self.arena_batch_task_checks[task_id] = task_check
    self.arena_batch_task_checks[OPENFLEX_BATCH_TASKS[0][0]].setChecked(True)
    batch_layout.addLayout(task_row, 0, 1, 1, 5)

    batch_layout.addWidget(QLabel('Checkpoints'), 1, 0)
    self.arena_batch_checkpoint_list = QListWidget()
    self.arena_batch_checkpoint_list.setObjectName('arenaBatchCheckpoints')
    self.arena_batch_checkpoint_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
    self.arena_batch_checkpoint_list.setMaximumHeight(92)
    batch_layout.addWidget(self.arena_batch_checkpoint_list, 1, 1, 1, 5)
    self.arena_batch_checkpoint_path_edit = QLineEdit()
    self.arena_batch_checkpoint_path_edit.setObjectName('arenaBatchCheckpointPath')
    self.arena_batch_checkpoint_path_edit.setPlaceholderText(
        '可填写执行机器可访问的 checkpoint 或 pretrained_model 目录'
    )
    batch_layout.addWidget(self.arena_batch_checkpoint_path_edit, 2, 1, 1, 4)
    self.arena_batch_add_path_button = self._button('添加路径', 'secondary')
    self.arena_batch_add_path_button.clicked.connect(
        self._on_arena_batch_add_checkpoint_path
    )
    batch_layout.addWidget(self.arena_batch_add_path_button, 2, 5)
    checkpoint_actions = QHBoxLayout()
    self.arena_batch_add_selected_button = self._button('添加所选 checkpoint', 'secondary')
    self.arena_batch_add_selected_button.clicked.connect(
        self._on_arena_batch_add_selected_checkpoint
    )
    self.arena_batch_add_experiment_button = self._button('添加当前模型全部 checkpoint', 'secondary')
    self.arena_batch_add_experiment_button.clicked.connect(
        self._on_arena_batch_add_experiment_checkpoints
    )
    self.arena_batch_remove_button = self._button('移除选中项', 'secondary')
    self.arena_batch_remove_button.clicked.connect(self._on_arena_batch_remove_checkpoints)
    for button in (
        self.arena_batch_add_selected_button,
        self.arena_batch_add_experiment_button,
        self.arena_batch_remove_button,
    ):
        checkpoint_actions.addWidget(button)
    batch_layout.addLayout(checkpoint_actions, 3, 1, 1, 5)

    batch_layout.addWidget(QLabel('每任务 episodes'), 4, 0)
    self.arena_batch_episodes_spin = QSpinBox()
    self.arena_batch_episodes_spin.setObjectName('arenaBatchEpisodesPerJob')
    self.arena_batch_episodes_spin.setRange(1, 1000)
    self.arena_batch_episodes_spin.setValue(1)
    batch_layout.addWidget(self.arena_batch_episodes_spin, 4, 1)
    batch_layout.addWidget(QLabel('seed_start'), 4, 2)
    self.arena_batch_seed_start_spin = QSpinBox()
    self.arena_batch_seed_start_spin.setObjectName('arenaBatchSeedStart')
    self.arena_batch_seed_start_spin.setRange(0, 2_147_483_647)
    self.arena_batch_seed_start_spin.setValue(1000)
    batch_layout.addWidget(self.arena_batch_seed_start_spin, 4, 3)
    batch_layout.addWidget(QLabel('GPU ID'), 4, 4)
    self.arena_batch_gpu_spin = QSpinBox()
    self.arena_batch_gpu_spin.setObjectName('arenaBatchGpuId')
    self.arena_batch_gpu_spin.setRange(0, 7)
    batch_layout.addWidget(self.arena_batch_gpu_spin, 4, 5)

    batch_layout.addWidget(QLabel('远端结果目录'), 5, 0)
    self.arena_batch_result_dir_edit = QLineEdit()
    self.arena_batch_result_dir_edit.setObjectName('arenaBatchResultDirectory')
    batch_layout.addWidget(self.arena_batch_result_dir_edit, 5, 1, 1, 5)
    batch_layout.addWidget(QLabel('本机汇总 JSON'), 6, 0)
    self.arena_batch_result_path_edit = QLineEdit(
        os.path.join(_WORKSPACE_DIR, 'outputs', 'arena_batch_evaluation.json')
    )
    self.arena_batch_result_path_edit.setObjectName('arenaBatchResultPath')
    batch_layout.addWidget(self.arena_batch_result_path_edit, 6, 1, 1, 5)
    self.arena_batch_result_summary = QLabel('评测完成后显示 task × checkpoint 成功率。')
    self.arena_batch_result_summary.setObjectName('arenaBatchResultSummary')
    self.arena_batch_result_summary.setWordWrap(True)
    batch_layout.addWidget(self.arena_batch_result_summary, 7, 0, 1, 6)
    self.arena_batch_status = QLabel('批量评测就绪。')
    self.arena_batch_status.setObjectName('arenaBatchStatus')
    batch_layout.addWidget(self.arena_batch_status, 8, 0, 1, 6)
    batch_actions = QHBoxLayout()
    self.arena_batch_start_button = self._button('开始批量评测', 'primary')
    self.arena_batch_start_button.setObjectName('arenaBatchStartButton')
    self.arena_batch_start_button.clicked.connect(self._on_start_arena_batch_evaluation)
    self.arena_batch_open_result_button = self._button('打开结果 JSON', 'secondary')
    self.arena_batch_open_result_button.setObjectName('arenaBatchOpenResultButton')
    self.arena_batch_open_result_button.setEnabled(False)
    self.arena_batch_open_result_button.clicked.connect(
        lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.arena_batch_result_path_edit.text().strip())
        )
    )
    batch_actions.addWidget(self.arena_batch_start_button)
    batch_actions.addWidget(self.arena_batch_open_result_button)
    batch_layout.addLayout(batch_actions, 9, 0, 1, 6)
    self.arena_batch_evaluation_card.setVisible(False)
    self.inference_machine_combo.currentIndexChanged.connect(
        self._on_arena_batch_machine_changed
    )
    content_layout.addWidget(batch_card)
    content_layout.addWidget(sensor_card)

    runtime_card = QFrame()
    self.inference_runtime_card = runtime_card
    runtime_card.setObjectName('inferenceRuntimeCard')
    runtime_card.setProperty('workflowCard', True)
    runtime_layout = QVBoxLayout(runtime_card)
    runtime_layout.setContentsMargins(14, 12, 14, 14)
    runtime_layout.setSpacing(8)
    runtime_title = QLabel('推理进度')
    runtime_title.setObjectName('cardTitle')
    runtime_layout.addWidget(runtime_title)
    self.inference_runtime_status = QLabel('请选择模型，并在“传感启动”页面开启所需传感器。')
    self.inference_runtime_status.setObjectName('inferenceRuntimeStatus')
    self.inference_runtime_status.setWordWrap(True)
    runtime_layout.addWidget(self.inference_runtime_status)
    self.inference_start_button = self._button('开始推理', 'primary')
    self.inference_start_button.setObjectName('inferenceStartButton')
    self.inference_pause_button = self._button('暂停', 'secondary')
    self.inference_pause_button.setObjectName('inferencePauseButton')
    self.inference_resume_button = self._button('继续', 'secondary')
    self.inference_resume_button.setObjectName('inferenceResumeButton')
    self.inference_stop_button = self._button('停止推理', 'danger')
    self.inference_stop_button.setObjectName('inferenceStopButton')
    self.inference_human_takeover_button = self._button('启用遥操作接管', 'primary')
    self.inference_human_takeover_button.setObjectName('inferenceHumanTakeoverButton')
    self.inference_human_takeover_button.setToolTip(
        '启用 VR 遥操作接管通道：推理保持运行；按住 Pico Grip 接管手臂/夹爪，松开恢复策略'
    )
    for button in (
        self.inference_start_button,
        self.inference_pause_button, self.inference_resume_button,
        self.inference_stop_button,
        self.inference_human_takeover_button,
    ):
        button.setEnabled(False)
    self.inference_start_button.clicked.connect(self._on_start_simulation_inference)
    self.inference_pause_button.clicked.connect(self._on_pause_simulation_inference)
    self.inference_resume_button.clicked.connect(self._on_resume_simulation_inference)
    self.inference_stop_button.clicked.connect(self._on_stop_simulation_inference)
    self.inference_human_takeover_button.clicked.connect(self._on_inference_human_takeover)
    inference_controls = QHBoxLayout()
    inference_controls.setSpacing(8)
    for button in (
        self.inference_start_button, self.inference_pause_button,
        self.inference_resume_button, self.inference_human_takeover_button,
        self.inference_stop_button,
    ):
        inference_controls.addWidget(button)
    inference_controls.addStretch(1)
    self.inference_controls_layout = inference_controls
    self.inference_saved_count = QLabel('0 / 1')
    self.inference_saved_count.setObjectName('inferenceSavedCount')
    runtime_layout.addWidget(QLabel('已完成回合'))
    runtime_layout.addWidget(self.inference_saved_count)
    self.inference_progress = QLabel('0 / 0 集 · 未开始')
    self.inference_progress.setObjectName('inferenceProgress')
    runtime_layout.addWidget(self.inference_progress)
    self.inference_progress_bar = QProgressBar()
    self.inference_progress_bar.setObjectName('inferenceProgressBar')
    self.inference_progress_bar.setTextVisible(False)
    self.inference_progress_bar.setFixedHeight(7)
    runtime_layout.addWidget(self.inference_progress_bar)
    runtime_layout.addLayout(inference_controls)
    content_layout.addWidget(runtime_card)

    log_card, self.inference_log, _ = self._build_log_panel(
        '推理日志', 'inferenceLogCard', 'inferenceLog',
        '传感器、策略进程和数据输出会显示在这里。',
    )
    self.inference_log.append('[界面] 推理页已就绪；请选择模型和 checkpoint。')
    content_layout.addWidget(log_card)
    inference_scroll = self._scroll_page(content)
    inference_scroll.setObjectName('inferenceScroll')
    inference_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    root.addWidget(inference_scroll, 1)

    for widget in (
        self.inference_task_edit, self.inference_dataset_edit,
        self.inference_name_edit,
        self.inference_output_edit,
        self.arena_inference_task_id_edit,
        self.arena_inference_result_edit,
    ):
        widget.textChanged.connect(self._invalidate_simulation_inference_preflight)
    for widget in (
        self.inference_fps_spin, self.inference_episode_time_spin,
        self.inference_episodes_spin, self.inference_device_combo,
        self.inference_push_checkbox,
        self.arena_inference_seed_start_spin,
    ):
        signal = getattr(widget, 'valueChanged', None) or getattr(widget, 'currentIndexChanged', None) or getattr(widget, 'toggled', None)
        if signal is not None:
            signal.connect(self._invalidate_simulation_inference_preflight)
    self.inference_episodes_spin.valueChanged.connect(self._reset_inference_progress)
    self.inference_model_path_edit.editingFinished.connect(
        self._refresh_inference_model_catalog
    )
    self.inference_model_path_edit.textChanged.connect(
        self._on_inference_model_path_changed
    )
    self._configure_inference_runtime_mode(self.runtime_mode == 'sim')
    self._reset_inference_progress()
    self._refresh_inference_model_catalog()
    return page
