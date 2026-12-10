"""Real localhost HTTPS/WebSocket to UDP loop check, without ROS hardware."""

import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import time

from websockets.sync.client import connect


ROOT = Path(__file__).resolve().parents[1]


def _free_port():
    with socket.socket() as temporary:
        temporary.bind(("127.0.0.1", 0))
        return temporary.getsockname()[1]


def run_smoke():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(0.1)
    https_port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "server.app", "--host", "127.0.0.1", "--port",
         str(https_port), "--udp-host", "127.0.0.1", "--udp-port",
         str(receiver.getsockname()[1])],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    # Trust is disabled only for this ephemeral, strictly localhost loopback probe.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    socket_url = f"wss://127.0.0.1:{https_port}/ws"
    packets = []

    def wait_for(predicate, seconds=2):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate(packets):
                return True
            try:
                packets.append(receiver.recvfrom(2048)[0].decode("ascii"))
            except socket.timeout:
                pass
        return predicate(packets)

    pose = {"position": {"x": 0.1, "y": 0, "z": -0.2},
            "orientation": {"x": 0, "y": 0, "z": 0, "w": 1}}
    def device(hand, primary, secondary):
        return {"role": "controller", "handedness": hand,
                "aimPose": pose, "gripPose": pose,
                "gamepad": {"buttons": [
                    {"value": int(i == 1 or (i == 4 and primary) or (i == 5 and secondary)),
                     "pressed": i == 1 or (i == 4 and primary) or (i == 5 and secondary)}
                    for i in range(6)], "axes": [0, 0, 0, 0]}}

    state = {"type": "xr_state", "data": {"devices": [
        {"role": "head", "pose": pose}, device("left", True, False),
        device("right", False, True)]}}
    try:
        deadline = time.monotonic() + 5
        while True:
            try:
                ws = connect(socket_url, ssl=context, open_timeout=0.3)
                break
            except (OSError, TimeoutError):
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Local HTTPS/WSS server did not start")
                time.sleep(0.05)

        with ws:
            config = json.loads(ws.recv(timeout=2))
            assert config["type"] == "config"
            ws.send(json.dumps(state))
            assert wait_for(lambda values: all(any(packet.startswith(prefix) for packet in values)
                                            for prefix in ("HEAD ", "LEFT ", "RIGHT ",
                                                           "BTN LEFT X 1 ", "BTN RIGHT B 1 ")))
            time.sleep(0.22)
            ws.send(json.dumps(state))
            assert wait_for(lambda values: sum(packet.startswith("BTN LEFT X 1 ")
                                               for packet in values) >= 2)
        assert wait_for(lambda values: all(any(packet.startswith(prefix) for packet in values)
                                        for prefix in ("RELEASE LEFT 0 0 ",
                                                       "RELEASE RIGHT 0 0 ",
                                                       "BTN LEFT X 0 ", "BTN RIGHT B 0 ")))
        return True
    finally:
        receiver.close()
        server.terminate()  # Exact subprocess PID created above; never touch editor processes.
        try:
            server.wait(timeout=2)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=2)


if __name__ == "__main__":
    print("Local WSS -> UDP smoke:", "PASS" if run_smoke() else "FAIL")
