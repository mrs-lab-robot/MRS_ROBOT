import threading
from types import SimpleNamespace

from openarmx_head_teleop_vr_pico.head_teleop_node import (
    DEFAULT_HEAD_POSE_TIMEOUT_SEC,
    HeadTeleopNode,
    is_pose_fresh,
)


def make_node_stub():
    node = object.__new__(HeadTeleopNode)
    node.mutex = threading.Lock()
    node.vr_control_requested = False
    node.button_b_pressed = False
    node.control_request_generation = 0
    node.control_request_pose_sequence = 0
    node.head_pose_sequence = 7
    return node


def test_button_b_toggles_on_press_edge_and_ignores_release():
    node = make_node_stub()

    node._button_b_cb(SimpleNamespace(data=True))
    assert node.vr_control_requested is True
    assert node.control_request_generation == 1
    assert node.control_request_pose_sequence == 7

    node._button_b_cb(SimpleNamespace(data=True))
    assert node.vr_control_requested is True
    assert node.control_request_generation == 1

    node.head_pose_sequence = 11
    node._button_b_cb(SimpleNamespace(data=False))
    assert node.vr_control_requested is True
    assert node.control_request_generation == 1
    assert node.control_request_pose_sequence == 7

    node._button_b_cb(SimpleNamespace(data=True))
    assert node.vr_control_requested is False
    assert node.control_request_generation == 2
    assert node.control_request_pose_sequence == 11


def test_head_pose_timeout_allows_brief_tracking_packet_gaps():
    assert DEFAULT_HEAD_POSE_TIMEOUT_SEC == 1.0
    assert is_pose_fresh(0.4, DEFAULT_HEAD_POSE_TIMEOUT_SEC)
    assert not is_pose_fresh(1.01, DEFAULT_HEAD_POSE_TIMEOUT_SEC)
