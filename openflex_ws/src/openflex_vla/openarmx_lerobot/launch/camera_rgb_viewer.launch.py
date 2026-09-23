#!/usr/bin/env python3

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _default_camera_config() -> str:
    return str(
        Path(get_package_share_directory('openarmx_lerobot'))
        / 'config'
        / 'cameras'
        / 'cameras_config_30fps.yaml'
    )


def generate_launch_description():
    package_share = Path(get_package_share_directory('openarmx_lerobot'))
    camera_config = LaunchConfiguration('camera_config')

    camera_publisher = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            str(package_share / 'launch' / 'camera_publisher.launch.py')
        ),
        launch_arguments={
            'camera_config': camera_config,
            'enable_base_camera': 'true',
            'enable_depth': 'false',
            'enable_compressed': 'false',
        }.items(),
    )

    rviz = Node(
        package='rviz2',
        executable='rviz2',
        name='openflex_camera_viewer',
        arguments=['-d', str(package_share / 'config' / 'rviz' / 'camera_rgb_viewer.rviz')],
        output='screen',
    )

    return LaunchDescription([
        DeclareLaunchArgument(
            'camera_config',
            default_value=_default_camera_config(),
            description='OpenFlex camera hardware configuration YAML',
        ),
        camera_publisher,
        rviz,
    ])
