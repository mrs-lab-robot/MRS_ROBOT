#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Utility functions for the GUI.
Extracted from main_window.py to reduce coupling.
"""

import os
import sys
import re
import ipaddress
import threading

from .constants import SRC_DIR, ROS_DOMAIN_ID_MIN, ROS_DOMAIN_ID_MAX


def parse_ros_domain_id(value) -> int:
    """Validate and normalize the ROS 2 domain ID used by child processes."""
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('ROS_DOMAIN_ID must be an integer from 0 to 232') from exc
    if not ROS_DOMAIN_ID_MIN <= parsed <= ROS_DOMAIN_ID_MAX:
        raise ValueError('ROS_DOMAIN_ID must be an integer from 0 to 232')
    return parsed


_RCLPY_CONTEXT_INIT_LOCK = threading.RLock()


def initialize_rclpy_context(rclpy, context, domain_id, *, localhost_only=None):
    """Initialize an isolated ROS context with an optional DDS interface policy.

    ROS_LOCALHOST_ONLY is read while the RMW context is initialized. Keep the
    override scoped to that synchronous call so existing GUI/hardware ROS
    contexts retain their process-wide network policy.
    """
    env_key = 'ROS_LOCALHOST_ONLY'
    with _RCLPY_CONTEXT_INIT_LOCK:
        had_previous = env_key in os.environ
        previous = os.environ.get(env_key)
        if localhost_only is not None:
            os.environ[env_key] = '1' if localhost_only else '0'
        try:
            rclpy.init(args=[], context=context, domain_id=domain_id)
        finally:
            if localhost_only is not None:
                if had_previous:
                    os.environ[env_key] = previous
                else:
                    os.environ.pop(env_key, None)


def find_motor_scripts_dir() -> str:
    """Find the directory containing can_utils.py and check_motor_status."""
    candidates = (
        os.path.join(SRC_DIR, 'openflex_integrated', 'openflex_manager', 'scripts'),
        os.path.join(SRC_DIR, 'openflex_armx', 'openarmx_motor_manager', 'scripts'),
    )
    for path in candidates:
        if os.path.exists(os.path.join(path, 'can_utils.py')):
            return path
    return candidates[0]


def simulation_lan_ipv4_addresses(line: str) -> list[str]:
    """Keep headset candidates and discard VPN, container and link-local IPs."""
    addresses = []
    ignored_interfaces = (
        'br-', 'cni', 'docker', 'tailscale', 'tun', 'veth', 'virbr', 'wg',
    )
    for match in re.finditer(
        r'(?P<address>(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?)'
        r'(?:\s+dev\s+(?P<interface>[A-Za-z0-9_.:-]+))?',
        line,
    ):
        try:
            address = ipaddress.ip_interface(match.group('address')).ip
        except ValueError:
            continue
        interface = (match.group('interface') or '').lower()
        if (
            not address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or interface.startswith(ignored_interfaces)
        ):
            continue
        candidate = str(address)
        if candidate not in addresses:
            addresses.append(candidate)
    return addresses


# Initialize motor scripts directory in sys.path
_MOTOR_SCRIPTS_DIR = find_motor_scripts_dir()
if _MOTOR_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _MOTOR_SCRIPTS_DIR)
