"""Read the recorder's selected YAML files without importing robot drivers."""

from pathlib import Path

import yaml


def _mapping(value, description):
    if not isinstance(value, dict):
        raise ValueError(f'{description}必须是配置对象')
    return value


def load_config(path):
    try:
        with Path(path).expanduser().open(encoding='utf-8') as stream:
            data = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f'无法读取配置：{Path(path).name}') from exc
    data = _mapping(data, '配置文件')
    if data.get('version', 1) != 1:
        raise ValueError('仅支持 version: 1 的配置文件')
    return data


def schema_dependencies(path):
    schema = load_config(path)
    observations = _mapping(schema.get('observations'), 'observations')
    chassis = _mapping(observations.get('chassis', {}), 'chassis')
    localization = set()
    for name in ('lio_pose', 'lio_velocity'):
        entry = _mapping(chassis.get(name, {}), name)
        if entry.get('enabled', False):
            localization.add(entry.get('topic') or '/fastlio2/lio_odom')
    if len(localization) > 1:
        raise ValueError('定位位置与速度必须使用同一话题')
    lidar = {'/livox/lidar', '/livox/imu'} if localization else set()
    imu = _mapping(chassis.get('imu', {}), 'imu')
    if imu.get('enabled', False):
        lidar.add(imu.get('topic') or '/livox/imu')
    return schema, {'lidar': lidar, 'fast_lio': localization}


def collection_requirements(schema_path, camera_path):
    schema, required = schema_dependencies(schema_path)
    cameras = load_config(camera_path)
    defaults = _mapping(cameras.get('defaults', {}), '相机 defaults')
    hardware = _mapping(cameras.get('cameras'), '相机 cameras')
    selected = _mapping(schema['observations'].get('cameras', {}), 'Schema cameras')
    topics = set()
    for name, stream in selected.items():
        stream = _mapping(stream, name)
        if not stream.get('enabled', False) or not (stream.get('rgb') or stream.get('depth')):
            continue
        config = dict(defaults)
        config.update(_mapping(hardware.get(name, {}), name))
        key = 'rgb_topic' if config.get('use_compressed', False) else 'raw_rgb_topic'
        topic = config.get(key)
        if not isinstance(topic, str) or not topic.startswith('/'):
            raise ValueError(f'相机 {name} 缺少有效的 {key}')
        topics.add(topic)
        if stream.get('depth', False):
            topic = config.get('depth_topic')
            if config.get('depth_use_compressed', False):
                topic = config.get('depth_compressed_topic') or (f'{topic}/compressedDepth' if topic else None)
            if not isinstance(topic, str) or not topic.startswith('/'):
                raise ValueError(f'相机 {name} 缺少有效的深度话题')
            topics.add(topic)
    required['camera'] = topics
    return required


def tactile_topics(path):
    """Return every enabled 柔电触觉 topic required by the VLA config."""
    config = load_config(path)
    sensors = _mapping(config.get('sensors'), '柔电触觉 sensors')
    topics = set()
    for name, sensor in sensors.items():
        sensor = _mapping(sensor, f'柔电触觉 {name}')
        if not sensor.get('enabled', False):
            continue
        topic = sensor.get('topic')
        if not isinstance(topic, str) or not topic.startswith('/'):
            raise ValueError(f'柔电触觉 {name} 缺少有效话题')
        topics.add(topic)
    if not topics:
        raise ValueError('柔电触觉配置未启用任何传感器')
    return topics
