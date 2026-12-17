"""Replay a taught motion through the local action bridge.

Used by the control console's replay button:

    ros2 run openflex_action_bridge motion_play \
        --socket /path/to/bridge.sock --name 抬起左臂 --speed 1.0

SIGTERM/SIGINT asks the bridge to cancel the replay and exits.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
import socket
import sys
import threading
import uuid


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


def post(socket_path: str, path: str, payload: dict, timeout: float) -> dict:
    connection = UnixHTTPConnection(socket_path, timeout)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        connection.request("POST", path, body=body,
                           headers={"Content-Type": "application/json; charset=utf-8"})
        response = connection.getresponse()
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f"bridge HTTP {response.status}: {data[:200]!r}")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("bridge response is not an object")
        return result
    finally:
        connection.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Replay a taught motion via the action bridge")
    parser.add_argument("--socket", default=os.environ.get("MRS_ACTION_SOCKET", ""),
                        help="action bridge Unix socket (or set MRS_ACTION_SOCKET)")
    parser.add_argument("--name", required=True, help="motion key from index.json")
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args(argv)
    if not args.socket:
        print("ERROR 未配置动作服务 socket（--socket 或 MRS_ACTION_SOCKET）", flush=True)
        return 2

    request_id = uuid.uuid4().hex
    stop = threading.Event()

    def on_signal(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    print("PLAYING %s %.2fx" % (args.name, max(0.25, min(3.0, args.speed))), flush=True)
    box: dict = {}

    def run():
        try:
            box["result"] = post(args.socket, "/motions", {
                "request_id": request_id,
                "motion": args.name,
                "speed": max(0.25, min(3.0, args.speed)),
            }, timeout=120)
        except Exception as exc:  # noqa: BLE001
            box["error"] = str(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    while worker.is_alive():
        if stop.is_set():
            try:
                post(args.socket, "/cancel", {"request_id": request_id}, timeout=4)
            except Exception:  # noqa: BLE001
                pass
            worker.join(3)
            print("CANCELLED", flush=True)
            return 0
        worker.join(0.2)

    if "error" in box:
        print("ERROR %s" % box["error"], flush=True)
        return 3
    result = box.get("result") or {}
    status = result.get("status")
    if status == "completed":
        print("PLAYED", flush=True)
        return 0
    if status == "cancelled":
        print("CANCELLED", flush=True)
        return 0
    print("FAILED %s" % (result.get("detail") or status or "unknown"), flush=True)
    return 4


if __name__ == "__main__":
    sys.exit(main())
