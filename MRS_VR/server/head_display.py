"""Shared head-display profile for the web renderer and ROS launch arguments."""

import argparse
import json
import os
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'head-display.json'
IMMERSIVE_CONFIG_PATH = CONFIG_PATH.with_name('head-immersive.json')


def load_head_display_config():
    config = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    if os.environ.get('OPENFLEX_HAND_EYE_PREVIEW') == '1':
        config['source']['calibrationId'] = 'ad5a988ab9640bfb949eaf53d3dbee8eab32de1c9e58eb24ce600e9c7d4c1cbc'
    return config


def load_head_immersive_config():
    config = json.loads(IMMERSIVE_CONFIG_PATH.read_text(encoding='utf-8'))
    if os.environ.get('OPENFLEX_HAND_EYE_PREVIEW') == '1':
        profile = json.loads(CONFIG_PATH.with_name('handeye-preview.json').read_text(encoding='utf-8'))
        config['registration'].update(profile['registration'])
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
    for name, value in values.items():
        yield '-p'
        encoded = value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))
        yield f'{name}:={encoded}'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ros-args', action='store_true')
    args = parser.parse_args()
    if args.ros_args:
        print('\n'.join(lens_ros_arguments()))
    else:
        print(json.dumps(load_head_display_config(), ensure_ascii=False, indent=2))
