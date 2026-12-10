"""UI builder for one OpenFleX control-center page."""
from __future__ import annotations

from ..main_window import (
    QCheckBox,
    QComboBox,
    QFont,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    TRAINING_LOCAL_ENV_SETTING_KEY
)


def build(self) -> QWidget:
    page = QWidget()
    page.setObjectName('trainingPage')
    root = QVBoxLayout(page)
    root.setContentsMargins(28, 24, 28, 28)
    root.setSpacing(14)

    title = QLabel('模型训练')
    title.setObjectName('pageTitle')
    title.setFont(QFont('Sans', 22, QFont.Bold))
    root.addWidget(title)
    subtitle = QLabel('检查目标训练环境后，可上传本机数据，也可从仿真主机流式复制数据集到当前训练机，再启动训练并取回模型。')
    subtitle.setObjectName('pageSubtitle')
    subtitle.setWordWrap(True)
    root.addWidget(subtitle)
    self.training_page_notice = QLabel(
        '当前仅提供单作业 LeRobot 离线训练；Arena 仿真训练、在线强化学习与并行调度尚未接入。'
    )
    self.training_page_notice.setObjectName('trainingBackendNotice')
    self.training_page_notice.setWordWrap(True)
    root.addWidget(self.training_page_notice)

    target_card = QFrame()
    target_card.setObjectName('sensorCard')
    target_layout = QGridLayout(target_card)
    target_layout.setContentsMargins(20, 18, 20, 18)
    target_layout.setHorizontalSpacing(10)
    target_layout.addWidget(QLabel('执行机器'), 0, 0)
    self.training_server_combo = QComboBox()
    self.training_server_combo.setObjectName('trainingServerCombo')
    self.training_server_combo.currentIndexChanged.connect(self._on_training_server_changed)
    target_layout.addWidget(self.training_server_combo, 0, 1, 1, 2)
    self.btn_training_connect = self._button('连接', 'primary')
    self.btn_training_connect.setObjectName('trainingConnectButton')
    self.btn_training_connect.clicked.connect(self._connect_training_server)
    target_layout.addWidget(self.btn_training_connect, 0, 3)
    self.btn_training_server_settings = self._button('服务器配置', 'secondary')
    self.btn_training_server_settings.clicked.connect(self._configure_training_servers)
    target_layout.addWidget(self.btn_training_server_settings, 0, 4)
    self.training_connection_status = QLabel('未连接')
    self.training_connection_status.setObjectName('trainingConnectionStatus')
    target_layout.addWidget(self.training_connection_status, 1, 1, 1, 4)
    root.addWidget(target_card)

    workflow_card = QGroupBox('训练流程')
    workflow_layout = QGridLayout(workflow_card)
    workflow_layout.setHorizontalSpacing(10)
    workflow_layout.setVerticalSpacing(10)
    workflow_layout.addWidget(QLabel('本地数据集'), 0, 0)
    self.training_dataset_edit = QLineEdit()
    self.training_dataset_edit.setObjectName('trainingDatasetPath')
    self.training_dataset_edit.setPlaceholderText('选择已整理好的 LeRobot 数据集目录')
    workflow_layout.addWidget(self.training_dataset_edit, 0, 1, 1, 3)
    choose_dataset = self._button('选择', 'secondary')
    self.training_dataset_browse_button = choose_dataset
    choose_dataset.clicked.connect(self._choose_training_dataset)
    workflow_layout.addWidget(choose_dataset, 0, 4)
    self.training_dataset_remote_check = QCheckBox('数据已在训练服务器')
    self.training_dataset_remote_check.setObjectName('trainingDatasetRemote')
    self.training_dataset_remote_check.setToolTip(
        '勾选后将直接使用训练服务器上的路径，不再上传或校验本机目录。'
    )
    self.training_dataset_remote_check.toggled.connect(
        self._on_training_dataset_location_changed
    )
    workflow_layout.addWidget(self.training_dataset_remote_check, 0, 5)
    workflow_layout.addWidget(QLabel('数据集 ID'), 1, 0)
    self.training_repo_id_edit = QLineEdit()
    self.training_repo_id_edit.setObjectName('trainingDatasetRepoId')
    self.training_repo_id_edit.setPlaceholderText('例如 your_name/pick_cube')
    workflow_layout.addWidget(self.training_repo_id_edit, 1, 1)
    workflow_layout.addWidget(QLabel('模型类型'), 1, 2)
    self.training_model_combo = QComboBox()
    self.training_model_combo.setObjectName('trainingModelCombo')
    self.training_model_combo.addItems(['ACT', 'Diffusion', 'Pi0.5', 'GR00T N1.6', 'Pi0', 'XVLA'])
    self.training_model_combo.currentTextChanged.connect(self._on_training_model_changed)
    workflow_layout.addWidget(self.training_model_combo, 1, 3, 1, 2)
    self.training_pretrained_label = QLabel('预训练模型路径')
    workflow_layout.addWidget(self.training_pretrained_label, 2, 0)
    self.training_pretrained_path_edit = QLineEdit()
    self.training_pretrained_path_edit.setObjectName('trainingPretrainedPath')
    self.training_pretrained_path_edit.setPlaceholderText('Pi0 / Pi0.5 / XVLA 必填')
    workflow_layout.addWidget(self.training_pretrained_path_edit, 2, 1, 1, 4)
    self.training_tokenizer_label = QLabel('XVLA tokenizer')
    workflow_layout.addWidget(self.training_tokenizer_label, 3, 0)
    self.training_tokenizer_path_edit = QLineEdit()
    self.training_tokenizer_path_edit.setObjectName('trainingTokenizerPath')
    self.training_tokenizer_path_edit.setPlaceholderText('仅 XVLA 必填')
    workflow_layout.addWidget(self.training_tokenizer_path_edit, 3, 1, 1, 4)
    workflow_layout.addWidget(QLabel('训练步数'), 4, 0)
    self.training_steps_spin = QSpinBox()
    self.training_steps_spin.setRange(1, 10_000_000)
    self.training_steps_spin.setValue(50_000)
    workflow_layout.addWidget(self.training_steps_spin, 4, 1)
    workflow_layout.addWidget(QLabel('Batch size'), 4, 2)
    self.training_batch_spin = QSpinBox()
    self.training_batch_spin.setRange(1, 4096)
    self.training_batch_spin.setValue(8)
    workflow_layout.addWidget(self.training_batch_spin, 4, 3)
    workflow_layout.addWidget(QLabel('本机 Conda 环境'), 5, 0)
    self.training_local_environment_edit = QLineEdit(
        str(self.settings.value(TRAINING_LOCAL_ENV_SETTING_KEY, '') or '')
    )
    self.training_local_environment_edit.setObjectName('trainingLocalEnvironment')
    self.training_local_environment_edit.setPlaceholderText('例如 lerobot-act；留空使用当前 PATH')
    self.training_local_environment_edit.editingFinished.connect(self._save_training_local_environment)
    workflow_layout.addWidget(self.training_local_environment_edit, 5, 1, 1, 4)
    workflow_layout.addWidget(QLabel('输出目录'), 6, 0)
    self.training_output_edit = QLineEdit()
    self.training_output_edit.setObjectName('trainingOutputPath')
    self.training_output_edit.setPlaceholderText('本地或服务器上的训练输出目录')
    workflow_layout.addWidget(self.training_output_edit, 6, 1, 1, 4)
    self.btn_training_use_sim_dataset = self._button('使用仿真采集数据', 'secondary')
    self.btn_training_use_sim_dataset.setObjectName('trainingUseSimulationDatasetButton')
    self.btn_training_use_sim_dataset.setToolTip(
        '切换到当前仿真主机作为训练环境，并直接读取刚采集的数据集。'
    )
    self.btn_training_use_sim_dataset.clicked.connect(self._use_simulation_dataset_for_training)
    workflow_layout.addWidget(self.btn_training_use_sim_dataset, 6, 5)
    root.addWidget(workflow_card)

    transfer_card = QGroupBox('数据传输')
    transfer_layout = QGridLayout(transfer_card)
    transfer_layout.setHorizontalSpacing(12)
    transfer_layout.setVerticalSpacing(10)
    transfer_layout.addWidget(QLabel('源机器'), 0, 0)
    self.transfer_source_machine_combo = QComboBox()
    self.transfer_source_machine_combo.setObjectName('transferSourceMachineCombo')
    transfer_layout.addWidget(self.transfer_source_machine_combo, 0, 1, 1, 2)
    transfer_layout.addWidget(QLabel('目标机器'), 0, 4)
    self.transfer_target_machine_combo = QComboBox()
    self.transfer_target_machine_combo.setObjectName('transferTargetMachineCombo')
    transfer_layout.addWidget(self.transfer_target_machine_combo, 0, 5, 1, 2)
    transfer_layout.addWidget(QLabel('源路径'), 1, 0)
    self.transfer_source_path_edit = QLineEdit()
    self.transfer_source_path_edit.setObjectName('transferSourcePath')
    self.transfer_source_path_edit.setPlaceholderText('数据集目录')
    transfer_layout.addWidget(self.transfer_source_path_edit, 1, 1, 1, 2)
    self.btn_transfer_source_browse = self._button('浏览', 'secondary')
    self.btn_transfer_source_browse.setObjectName('transferSourceBrowseButton')
    self.btn_transfer_source_browse.clicked.connect(self._browse_transfer_source)
    transfer_layout.addWidget(self.btn_transfer_source_browse, 1, 3)
    transfer_layout.addWidget(QLabel('目标路径'), 1, 4)
    self.transfer_target_path_edit = QLineEdit()
    self.transfer_target_path_edit.setObjectName('transferTargetPath')
    self.transfer_target_path_edit.setPlaceholderText('~/data/<dataset_id>/')
    transfer_layout.addWidget(self.transfer_target_path_edit, 1, 5, 1, 2)
    self.btn_transfer_target_browse = self._button('浏览', 'secondary')
    self.btn_transfer_target_browse.setObjectName('transferTargetBrowseButton')
    self.btn_transfer_target_browse.clicked.connect(self._browse_transfer_target)
    transfer_layout.addWidget(self.btn_transfer_target_browse, 1, 7)
    self.btn_execute_transfer = self._button('传输', 'primary')
    self.btn_execute_transfer.setObjectName('executeTransferButton')
    self.btn_execute_transfer.clicked.connect(self._execute_data_transfer)
    transfer_layout.addWidget(self.btn_execute_transfer, 2, 3, 1, 2)
    root.addWidget(transfer_card)

    action_card = QGroupBox('操作')
    action_layout = QHBoxLayout(action_card)
    self.btn_training_upload = self._button('上传数据', 'secondary')
    self.btn_training_upload.clicked.connect(self._upload_training_dataset)
    self.btn_training_transfer_sim_dataset = self._button('复制仿真数据到训练机', 'secondary')
    self.btn_training_transfer_sim_dataset.setObjectName('trainingTransferSimulationDatasetButton')
    self.btn_training_transfer_sim_dataset.setVisible(False)
    self.btn_training_transfer_sim_dataset.setToolTip(
        '将仿真主机上的完整 LeRobot 数据集通过本机 SSH 管道复制到当前远程训练机；不占用本机磁盘，目标已存在时拒绝覆盖。'
    )
    self.btn_training_transfer_sim_dataset.clicked.connect(
        self._transfer_simulation_dataset_to_training_server
    )
    self.btn_training_env = self._button('检查环境', 'secondary')
    self.btn_training_env.clicked.connect(self._check_training_environment)
    self.btn_training_start = self._button('开始训练', 'primary')
    self.btn_training_start.clicked.connect(self._start_training)
    self.btn_training_stop = self._button('停止训练', 'danger')
    self.btn_training_stop.clicked.connect(self._stop_training)
    self.btn_training_download = self._button('下载模型', 'secondary')
    self.btn_training_download.clicked.connect(self._download_training_model)
    for button in (self.btn_training_upload, self.btn_training_transfer_sim_dataset,
                   self.btn_training_env, self.btn_training_start,
                   self.btn_training_stop, self.btn_training_download):
        action_layout.addWidget(button)
    root.addWidget(action_card)
    self.training_progress = QProgressBar()
    self.training_progress.setObjectName('trainingProgress')
    self.training_progress.setRange(0, 0)
    self.training_progress.setVisible(False)
    root.addWidget(self.training_progress)
    training_log_card, self.training_log, _ = self._build_log_panel(
        '训练日志', 'trainingLogCard', 'trainingLog',
        '训练进程、检查和数据传输输出将在这里显示。',
    )
    root.addWidget(training_log_card, 1)
    self._on_training_model_changed(self.training_model_combo.currentText())
    self._on_training_dataset_location_changed(self.training_dataset_remote_check.isChecked())
    self._set_training_controls_enabled(False)
    self._refresh_training_server_combo()
    self._refresh_transfer_machine_combos()
    return page
