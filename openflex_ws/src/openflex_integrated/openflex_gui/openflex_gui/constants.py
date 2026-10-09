#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Constants and configuration values used across the GUI.
Extracted from main_window.py to reduce coupling.
"""

import os

# ─── 项目路径 ──────────────────────────────────────────────────────
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_ICON_FILE = os.path.join(_SCRIPT_DIR, 'mrs_robot_logo.png')


def _find_workspace_dir(start_dir: str) -> str:
    """Find the Openflex workspace from either source or installed package paths."""
    current = os.path.abspath(start_dir)
    while True:
        if (
            os.path.exists(os.path.join(current, 'install', 'setup.bash'))
            and os.path.isdir(os.path.join(current, 'src'))
        ):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return os.path.abspath(os.path.join(_SCRIPT_DIR, '..', '..', '..', '..'))
        current = parent


WORKSPACE_DIR = _find_workspace_dir(_SCRIPT_DIR)
SRC_DIR = os.path.join(WORKSPACE_DIR, 'src')
ICON_FILE = _ICON_FILE
CAN_HELPER = os.path.join(_SCRIPT_DIR, 'enable_can_helper.sh')
DISABLE_CAN_HELPER = os.path.join(_SCRIPT_DIR, 'disable_can_helper.sh')
BATTERY_SERIAL_HELPER = os.path.join(_SCRIPT_DIR, 'enable_battery_serial_helper.sh')
CAMERA_CONFIG = os.path.join(
    WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'cameras', 'cameras_config_30fps.yaml'
)
CAMERA_CONFIG_15FPS = os.path.join(
    WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'cameras', 'cameras_config.yaml'
)
TACTILE_CONFIG = os.path.join(
    WORKSPACE_DIR, 'src', 'openflex_vla', 'config', 'tactile', 'tactile_4pad.yaml'
)
TACTILE_DRIVER_CONFIG = os.path.join(
    WORKSPACE_DIR, 'src', 'openflex_tactile', 'openflex_tactile_driver',
    'config', 'tactile_4pad.yaml'
)

# ─── ROS 配置 ──────────────────────────────────────────────────────
ROS_DOMAIN_ID_MIN = 0
ROS_DOMAIN_ID_MAX = 232

# ─── CAN 配置（与 en_all_can.py 一致）──────────────────────────────
ROBOT_CAN_CONFIG = {
    'can0': 1000000,   # 右臂 Robstride
    'can1': 1000000,   # 左臂 Robstride
    'can2': 1000000,   # 头部 Robstride
    'can3': 1000000,   # 升降台 CANopen
    'can4': 1000000,   # 底盘驱动 UM 轮毂电机
    'can5': 1000000,   # 底盘转向 RS06
}

# ─── 页面常量 ──────────────────────────────────────────────────────
PAGE_CONTROL = 0
PAGE_SENSORS = 1
PAGE_DATA_COLLECTION = 2
PAGE_DATA_MANAGEMENT = 3
PAGE_TRAINING = 4
PAGE_INFERENCE = 5
PAGE_MOTOR = 6
PAGE_DEPLOYMENT = 7
PAGE_SIMULATION_CONFIG = 8
PAGE_SCENE_TASK = 9
PAGE_TASK_CENTER = 10

SIMULATION_NAV_ITEMS = (
    ('仿真配置', PAGE_SIMULATION_CONFIG),
    ('任务配置', PAGE_SCENE_TASK),
    ('传感配置', PAGE_SENSORS),
    ('数据采集', PAGE_DATA_COLLECTION),
    ('数据管理', PAGE_DATA_MANAGEMENT),
    ('模型训练', PAGE_TRAINING),
    ('模型评测', PAGE_INFERENCE),
    ('任务中心', PAGE_TASK_CENTER),
)

SIMULATION_WORKFLOW_PAGES = frozenset(page for _label, page in SIMULATION_NAV_ITEMS)
SIMULATION_ONLY_PAGES = frozenset({
    PAGE_SIMULATION_CONFIG,
    PAGE_SCENE_TASK,
    PAGE_TASK_CENTER,
})
HARDWARE_BOUND_PAGES = frozenset({
    PAGE_MOTOR,
})

# ─── 数据采集配置 ──────────────────────────────────────────────────
DATA_COLLECTION_PROFILES = (
    {
        'id': 'rate_10hz',
        'label': '10 Hz',
        'fps': 10,
    },
    {
        'id': 'rate_15hz',
        'label': '15 Hz',
        'fps': 15,
    },
    {
        'id': 'rate_30hz',
        'label': '30 Hz',
        'fps': 30,
    },
)

SENSOR_CAMERA_PROFILES = {
    'vla_30fps': {
        'id': 'vla_30fps',
        'fps': 30,
        'camera_config': CAMERA_CONFIG,
    },
    'stable_15fps': {
        'id': 'stable_15fps',
        'fps': 15,
        'camera_config': CAMERA_CONFIG_15FPS,
    },
    'stable_10fps': {
        'id': 'stable_10fps',
        'fps': 10,
        'hardware_fps': 15,
        'camera_config': CAMERA_CONFIG_15FPS,
    },
}

# ─── 仿真后端配置 ──────────────────────────────────────────────────
# Arena 是唯一的仿真后端，支持数据采集和策略评测两种工作模式
ARENA_BACKEND = 'arena'
SIMULATION_BACKENDS = frozenset({ARENA_BACKEND})  # 保留向后兼容，但只有 Arena
ARENA_CAPTURE_API_HOST = '127.0.0.1'
ARENA_CAPTURE_API_PORT = 24105

# ─── 设置键 ────────────────────────────────────────────────────────
TRAINING_SERVERS_SETTING_KEY = 'training/servers'
TRAINING_LOCAL_ENV_SETTING_KEY = 'training/local_environment'
SIMULATION_PROFILE_MIGRATION_KEY = 'simulation/machine_profiles_migrated_v1'

# ─── 仿真机器配置字段 ──────────────────────────────────────────────
SIMULATION_MACHINE_ENV_FIELDS = (
    'host', 'user', 'port', 'key_path', 'ros_setup',
    'isaac_ros2_utils_setup', 'underlay_setup',
    'repo_root', 'isaac_path', 'vla_workspace', 'lerobot_python',
    'lerobot_pythonpath', 'display',
    'isaac_lab_python', 'episode_root', 'sim_client_address',
    'arena_repo_root', 'arena_python_path', 'arena_client_address',
    'arena_hdf5_root',
)

SIMULATION_RUNTIME_SETTING_FIELDS = (
    'dataset_root', 'dataset_id', 'output_fps', 'headless',
    'render_hz', 'physics_hz', 'control_hz', 'gpu_id',
)
