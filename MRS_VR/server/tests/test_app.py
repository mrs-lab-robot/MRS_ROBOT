import socket
import time

from fastapi.testclient import TestClient
from fastapi import WebSocketDisconnect
import pytest

from server.app import create_app
from server.tests.test_protocol import controller, frame, pose


def test_websocket_streams_real_udp_and_neutralizes_when_closed():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(1)
    app = create_app(udp_host="127.0.0.1", udp_port=receiver.getsockname()[1])

    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # Initial page configuration.
                ws.send_json(frame({"role": "head", "pose": pose(1)},
                                   controller(buttons=[0, 1, 0, 0, 1, 0]),
                                   controller("right", buttons=[0, 1, 0, 0, 0, 1])))
                seen = set()
                for _ in range(5):
                    seen.add(receiver.recvfrom(2048)[0].decode())
                assert any(packet.startswith("HEAD 1 ") for packet in seen)
                assert any(packet.startswith("LEFT 0.1 ") for packet in seen)
                assert any(packet.startswith("RIGHT 0.1 ") for packet in seen)
                assert any(packet.startswith("BTN LEFT X 1 ") for packet in seen)
                assert any(packet.startswith("BTN RIGHT B 1 ") for packet in seen)
            neutral = set()
            for _ in range(8):
                neutral.add(receiver.recvfrom(2048)[0].decode())
            assert any(packet.startswith("RELEASE LEFT 0 0 ") for packet in neutral)
            assert any(packet.startswith("RELEASE RIGHT 0 0 ") for packet in neutral)
            assert any(packet.startswith("BTN LEFT X 0 ") for packet in neutral)
            assert any(packet.startswith("BTN RIGHT B 0 ") for packet in neutral)
    finally:
        receiver.close()


def test_stale_xr_stream_releases_even_while_websocket_stays_open():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(1)
    app = create_app(udp_host="127.0.0.1", udp_port=receiver.getsockname()[1],
                     frame_timeout=0.2)
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()
                ws.send_json(frame(controller(buttons=[0, 1, 0, 0, 0, 0])))
                assert receiver.recvfrom(2048)[0].decode().startswith("LEFT ")
                assert receiver.recvfrom(2048)[0].decode().startswith("RELEASE LEFT 0 0 ")
                ws.send_json(frame(controller()))
                assert any(receiver.recvfrom(2048)[0].decode().startswith("LEFT ")
                           for _ in range(6))
    finally:
        receiver.close()


def test_second_client_is_denied_without_stealing_control():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(0.2)
    app = create_app(udp_host="127.0.0.1", udp_port=receiver.getsockname()[1])
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as first:
                first.receive_json()
                with client.websocket_connect("/ws") as second:
                    assert second.receive_json()["type"] == "deny"
                first.send_json(frame(controller()))
                assert receiver.recvfrom(2048)[0].decode().startswith("LEFT ")
    finally:
        receiver.close()


def test_video_router_is_mounted_at_existing_stream_names():
    app = create_app()
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as error:
            with client.websocket_connect("/video/invalid"):
                pass
        assert error.value.code == 1008


def test_grip_blocked_mode_change_reports_authoritative_mode():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(1)
    app = create_app(udp_host="127.0.0.1", udp_port=receiver.getsockname()[1])
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()
                ws.send_json(frame(controller(buttons=[0, 1, 0, 0, 0, 0])))
                receiver.recvfrom(2048)
                ws.send_json({"type": "vr_config", "data": {"pose_mode": "hand"}})
                assert ws.receive_json() == {"type": "vr_config_status", "data": {
                    "pose_mode": "gripper", "accepted": False}}
    finally:
        receiver.close()


def test_repeated_config_does_not_keep_stale_xr_control_engaged():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(1)
    app = create_app(udp_host="127.0.0.1", udp_port=receiver.getsockname()[1],
                     frame_timeout=0.2)
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()
                ws.send_json(frame(controller(buttons=[0, 1, 0, 0, 0, 0])))
                receiver.recvfrom(2048)
                time.sleep(0.12)
                ws.send_json({"type": "vr_config", "data": {"linear_speed": 0.3}})
                ws.receive_json()
                receiver.recvfrom(2048)  # CFG LIN
                time.sleep(0.12)
                ws.send_json({"type": "vr_config", "data": {"angular_speed": 0.4}})
                ws.receive_json()
                packets = [receiver.recvfrom(2048)[0].decode() for _ in range(4)]
                assert any(packet.startswith("RELEASE LEFT 0 0 ") for packet in packets)
    finally:
        receiver.close()
