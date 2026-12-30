"""Load an offline calibration YAML for the normal WebXR/video startup path."""

import hashlib
import json
import math
from pathlib import Path

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CALIBRATION_ROOT = PROJECT_ROOT / '.runtime' / 'head-calibration'
SELECTION_PATH = CALIBRATION_ROOT / 'active-profile.json'


def read_calibration(path, *, verify_files=False):
    path = Path(path).resolve()
    config = yaml.safe_load(path.read_text(encoding='utf-8'))
    if config['schema_version'] != 1:
        raise ValueError('Unsupported calibration YAML schema')
    stereo = config['stereo']
    registration = config['registration']
    if (stereo['model'] != 'opencv_fisheye' or
            stereo['calibration_sha256'] != registration['videoCalibrationId']):
        raise ValueError('Stereo and hand-eye calibration IDs do not match')
    for side in ('left', 'right'):
        matrix = registration[f'{side}HeadFromRectifiedEyeGL']
        if (len(matrix) != 16 or not all(math.isfinite(v) for v in matrix) or
                matrix[12:] != [0, 0, 0, 1]):
            raise ValueError(f'Invalid {side} eye matrix')
    for key in ('axisTiltDeg', 'axisDisplacementMm'):
        if not math.isfinite(registration.get(key, 0)):
            raise ValueError(f'Invalid {key}')
    if 'v44Extra' in registration:
        extra = registration['v44Extra']
        kind = extra.get('kind') if isinstance(extra, dict) else None
        if kind not in (8, 9) or registration.get('headLink') != 'head_yaw_link':
            raise ValueError('Unsupported V4.4 head correction')
        fields = [('params', 8), ('origins', 6)] if kind == 8 else [('params', 24)]
        for key, length in fields:
            values = extra.get(key)
            if (not isinstance(values, list) or len(values) != length or
                    not all(type(x) in (int, float) and math.isfinite(x) for x in values)):
                raise ValueError(f'Invalid V4.4 {key}')
    mapping = config['maps']['equirectangular']
    map_path = (path.parent / mapping['path']).resolve()
    if not map_path.is_file():
        raise ValueError(f'Missing calibration map: {map_path}')
    if verify_files:
        if hashlib.sha256(map_path.read_bytes()).hexdigest() != mapping['sha256']:
            raise ValueError('Calibration map SHA256 mismatch')
        urdf = PROJECT_ROOT / ('openflex_ws/src/openflex_integrated/'
                               'openarmx_integrated_description/urdf/openarmx_integrated_robot.urdf.xacro')
        if hashlib.sha256(urdf.read_bytes()).hexdigest() != config['urdf_sha256']:
            raise ValueError('Calibration and current head URDF do not match')
    return config, map_path


def selected_calibration():
    if not SELECTION_PATH.is_file():
        return None
    selection = json.loads(SELECTION_PATH.read_text(encoding='utf-8'))
    return read_calibration(PROJECT_ROOT / selection['yaml'])


def registration_for_calibration(config):
    """The existing snapshot identity binds the complete selected YAML, including axis correction."""
    return {**config['registration'],
            'calibrationIdentity': hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
            'calibrationProfile': config['profile_id'],
            'axisTiltDeg': config['registration'].get('axisTiltDeg', 0),
            'axisDisplacementMm': config['registration'].get('axisDisplacementMm', 0)}


def calibration_label(config):
    return {'profile': config['profile_id'], 'method': config['method'],
            'mode': 'static-comparison', 'status': config['status']}


def select_calibration(value):
    if value == 'off':
        SELECTION_PATH.unlink(missing_ok=True)
        print('已恢复默认显示。重启头部图传并刷新 WebXR。')
        return
    path = Path(value).expanduser()
    if not path.is_file():
        matches = [p for p in sorted((CALIBRATION_ROOT / 'exports').glob('*/*.yaml'))
                   if yaml.safe_load(p.read_text())['profile_id'] == value.upper()]
        if len(matches) != 1:
            raise ValueError('未找到唯一方案，请用 --list-calibrations 查看，或传入 YAML 路径')
        path = matches[0]
    config, _ = read_calibration(path, verify_files=True)
    SELECTION_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = SELECTION_PATH.with_suffix('.json.tmp')
    temporary.write_text(json.dumps({'yaml': str(path.resolve().relative_to(PROJECT_ROOT))},
                                   ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(SELECTION_PATH)
    print(json.dumps(calibration_label(config), ensure_ascii=False))
    print('静态视觉比较；不代表动态标定已验收。首次启用请重启头部图传，再刷新 WebXR。')


def list_calibrations():
    for path in sorted((CALIBRATION_ROOT / 'exports').glob('*/*.yaml')):
        config = yaml.safe_load(path.read_text(encoding='utf-8'))
        print(f"{config['profile_id']}\t{config['method']}\t{path.relative_to(PROJECT_ROOT)}")
