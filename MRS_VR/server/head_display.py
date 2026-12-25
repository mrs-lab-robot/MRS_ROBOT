"""Shared head-display profile for the web renderer and ROS launch arguments."""

import argparse
import json
from pathlib import Path

if __package__:
    from .calibration_config import (selected_calibration, calibration_label,
                                     registration_for_calibration, select_calibration, list_calibrations)
else:
    from calibration_config import (selected_calibration, calibration_label,
                                    registration_for_calibration, select_calibration, list_calibrations)

CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'head-display.json'
IMMERSIVE_CONFIG_PATH = CONFIG_PATH.with_name('head-immersive.json')


def load_head_display_config():
    config = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    selected = selected_calibration()
    if selected:
        calibration, _ = selected
        config['source'].update(zip(('horizontalFovDeg', 'verticalFovDeg'),
                                    calibration['stereo']['output']['equirectangular_fov_deg']))
        config['source']['layout'] = 'equirectangular_sbs'
        config['source']['calibrationId'] = calibration['stereo']['calibration_sha256']
        config['calibration'] = calibration_label(calibration)
    return config


def load_head_immersive_config():
    config = json.loads(IMMERSIVE_CONFIG_PATH.read_text(encoding='utf-8'))
    selected = selected_calibration()
    if selected:
        calibration, _ = selected
        config['registration'].update(registration_for_calibration(calibration))
        config['registration'].update(enabled=True, mode='static-comparison')
        # Keep timestampClock=unverified: static comparison uses current feedback.
        config['calibration'] = calibration_label(calibration)
    return config


def lens_ros_arguments():
    config = load_head_display_config()
    lens = config['lens']
    values = {
        'stream_layout': config['source']['layout'],
        'fisheye_projection': lens['projection'],
        'fisheye_fov_deg': float(lens['fovDeg']),
        'fisheye_swap_eyes': lens['swapEyes'],
        'fisheye_flip_y': lens['flipY'],
        **{f'fisheye_{side}': [float(lens[side][key]) for key in
                              ('centerX', 'centerY', 'radius', 'verticalScale')]
           for side in ('left', 'right')},
    }
    selected = selected_calibration()
    if selected:
        calibration, map_path = selected
        values.update(calibration_map=str(map_path),
                      calibration_id=calibration['stereo']['calibration_sha256'])
    for name, value in values.items():
        yield '-p'
        encoded = value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))
        yield f'{name}:={encoded}'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ros-args', action='store_true')
    parser.add_argument('--calibration', metavar='PROFILE|YAML|off',
                        help='Select a YAML for static comparison in normal WebXR')
    parser.add_argument('--list-calibrations', action='store_true')
    args = parser.parse_args()
    if args.calibration:
        select_calibration(args.calibration)
    elif args.list_calibrations:
        list_calibrations()
    elif args.ros_args:
        print('\n'.join(lens_ros_arguments()))
    else:
        print(json.dumps(load_head_display_config(), ensure_ascii=False, indent=2))
