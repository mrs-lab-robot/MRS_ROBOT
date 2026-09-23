from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    rviz_default = (
        get_package_share_directory("openarmx_battery_monitor")
        + "/config/auto_pack_overlay.rviz"
    )

    return LaunchDescription(
        [
            DeclareLaunchArgument("start_rviz", default_value="true"),
            DeclareLaunchArgument("rviz_config", default_value=rviz_default),
            DeclareLaunchArgument("serial_port", default_value="/dev/ttyACM0"),
            DeclareLaunchArgument(
                "serial_port_candidates",
                default_value=(
                    "/dev/ttyACM0,/dev/ttyUSB0,/dev/ttyACM1,/dev/ttyUSB1,"
                    "/dev/ttyACM2,/dev/ttyUSB2,/dev/ttyACM3,/dev/ttyUSB3"
                ),
            ),
            DeclareLaunchArgument("baudrate", default_value="19200"),
            DeclareLaunchArgument("master_slave_id", default_value="3"),
            DeclareLaunchArgument("bus_mode", default_value="controller"),
            DeclareLaunchArgument("battery_topic", default_value="/battery_state"),
            DeclareLaunchArgument("poll_hz", default_value="6.0"),
            DeclareLaunchArgument("timeout_sec", default_value="0.5"),
            DeclareLaunchArgument("flush_before_write", default_value="false"),
            DeclareLaunchArgument("read_retries", default_value="1"),
            DeclareLaunchArgument("offline_after_failures", default_value="3"),
            DeclareLaunchArgument("hold_on_read_fail_sec", default_value="0.6"),
            DeclareLaunchArgument("passive_stale_timeout_sec", default_value="3.0"),
            DeclareLaunchArgument("controller_charger_window_ms", default_value="300"),
            DeclareLaunchArgument("controller_transaction_timeout_sec", default_value="0.5"),
            DeclareLaunchArgument("controller_frame_gap_sec", default_value="0.012"),
            DeclareLaunchArgument("controller_reclaim_idle_sec", default_value="0.03"),
            DeclareLaunchArgument("controller_startup_idle_sec", default_value="0.35"),
            DeclareLaunchArgument("pack_register_poll_cycles", default_value="5"),
            DeclareLaunchArgument("pack_change_confirmations", default_value="2"),
            DeclareLaunchArgument("address4_fallback_enabled", default_value="true"),
            DeclareLaunchArgument("address4_absence_confirmations", default_value="3"),
            DeclareLaunchArgument("master_pack_capacity_ah", default_value="0.0"),
            DeclareLaunchArgument("secondary_pack_capacity_ah", default_value="0.0"),
            DeclareLaunchArgument("current_neutral_deadband_a", default_value="0.1"),
            DeclareLaunchArgument("battery_location", default_value=""),
            DeclareLaunchArgument("auto_discover_serial_port", default_value="false"),
            DeclareLaunchArgument("port_rescan_interval_sec", default_value="2.0"),
            DeclareLaunchArgument("fix_serial_permission", default_value="true"),
            Node(
                package="openarmx_battery_monitor",
                executable="jd_battery_master_dual_node",
                output="screen",
                parameters=[
                    {
                        "serial_port": LaunchConfiguration("serial_port"),
                        "serial_port_candidates": LaunchConfiguration(
                            "serial_port_candidates"
                        ),
                        "baudrate": LaunchConfiguration("baudrate"),
                        "master_slave_id": LaunchConfiguration("master_slave_id"),
                        "bus_mode": LaunchConfiguration("bus_mode"),
                        "battery_topic": LaunchConfiguration("battery_topic"),
                        "poll_hz": LaunchConfiguration("poll_hz"),
                        "timeout_sec": LaunchConfiguration("timeout_sec"),
                        "flush_before_write": LaunchConfiguration("flush_before_write"),
                        "read_retries": LaunchConfiguration("read_retries"),
                        "offline_after_failures": LaunchConfiguration(
                            "offline_after_failures"
                        ),
                        "hold_on_read_fail_sec": LaunchConfiguration("hold_on_read_fail_sec"),
                        "passive_stale_timeout_sec": LaunchConfiguration(
                            "passive_stale_timeout_sec"
                        ),
                        "controller_charger_window_ms": LaunchConfiguration(
                            "controller_charger_window_ms"
                        ),
                        "controller_transaction_timeout_sec": LaunchConfiguration(
                            "controller_transaction_timeout_sec"
                        ),
                        "controller_frame_gap_sec": LaunchConfiguration(
                            "controller_frame_gap_sec"
                        ),
                        "controller_reclaim_idle_sec": LaunchConfiguration(
                            "controller_reclaim_idle_sec"
                        ),
                        "controller_startup_idle_sec": LaunchConfiguration(
                            "controller_startup_idle_sec"
                        ),
                        "pack_register_poll_cycles": LaunchConfiguration(
                            "pack_register_poll_cycles"
                        ),
                        "pack_change_confirmations": LaunchConfiguration(
                            "pack_change_confirmations"
                        ),
                        "address4_fallback_enabled": LaunchConfiguration(
                            "address4_fallback_enabled"
                        ),
                        "address4_absence_confirmations": LaunchConfiguration(
                            "address4_absence_confirmations"
                        ),
                        "master_pack_capacity_ah": LaunchConfiguration(
                            "master_pack_capacity_ah"
                        ),
                        "secondary_pack_capacity_ah": LaunchConfiguration(
                            "secondary_pack_capacity_ah"
                        ),
                        "current_neutral_deadband_a": LaunchConfiguration(
                            "current_neutral_deadband_a"
                        ),
                        "battery_location": LaunchConfiguration("battery_location"),
                        "auto_discover_serial_port": LaunchConfiguration(
                            "auto_discover_serial_port"
                        ),
                        "port_rescan_interval_sec": LaunchConfiguration(
                            "port_rescan_interval_sec"
                        ),
                        "fix_serial_permission": LaunchConfiguration("fix_serial_permission"),
                    }
                ],
            ),
            Node(
                condition=IfCondition(LaunchConfiguration("start_rviz")),
                package="rviz2",
                executable="rviz2",
                name="rviz2",
                output="screen",
                arguments=["-d", LaunchConfiguration("rviz_config")],
            ),
        ]
    )
