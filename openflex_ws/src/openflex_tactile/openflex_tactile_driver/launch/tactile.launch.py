from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory

import os


def generate_launch_description():
    default_config = os.path.join(
        get_package_share_directory("openflex_tactile_driver"),
        "config",
        "tactile_4pad.yaml",
    )
    config_arg = DeclareLaunchArgument("config", default_value=default_config)
    node = Node(
        package="openflex_tactile_driver",
        executable="tactile_node",
        name="openflex_tactile_driver",
        output="screen",
        parameters=[{"config": LaunchConfiguration("config")}],
    )
    return LaunchDescription([config_arg, node])
