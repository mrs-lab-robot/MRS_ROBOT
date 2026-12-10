"""Resident taught-motion recorder for the control console.

The GUI starts this process once and controls it over stdin:

    start        clear the buffer and begin recording
    stop         write /tmp/motion_rec_tmp.json and print SAVED <path> <frames> <seconds>
    quit         exit

stdout protocol: ``READY``, ``RECORDING``, ``SAVED ...``, ``EMPTY``.
"""

from __future__ import annotations

import argparse
import json
import threading
import time

import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState

ARMS = {"left": "openarmx_left", "right": "openarmx_right"}
ARM_JOINTS = 7
DEFAULT_OUTPUT = "/tmp/motion_rec_tmp.json"


class Daemon:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples: list[dict] = []
        self.recording = False
        self.t_start: float | None = None

    def callback(self, msg):
        with self.lock:
            if not self.recording:
                return
            now = time.time()
            if self.t_start is None:
                self.t_start = now
            values = dict(zip(msg.name, msg.position))
            row = {"t": round(now - self.t_start, 4)}
            got = False
            for side, prefix in ARMS.items():
                joints = []
                for index in range(1, ARM_JOINTS + 1):
                    value = values.get("%s_joint%d" % (prefix, index))
                    if value is None:
                        break
                    joints.append(round(float(value), 5))
                if len(joints) == ARM_JOINTS:
                    row[side] = {
                        "joints": joints,
                        "gripper": round(float(values.get("%s_finger_joint1" % prefix) or 0.0), 5),
                    }
                    got = True
            if got:
                self.samples.append(row)

    def start(self):
        with self.lock:
            self.samples = []
            self.t_start = None
            self.recording = True

    def stop(self, output: str) -> dict | None:
        with self.lock:
            self.recording = False
            samples = list(self.samples)
        if not samples:
            return None
        payload = {
            "duration": samples[-1]["t"],
            "raw_frames": len(samples),
            "keyframes": samples,
        }
        with open(output, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MRS taught-motion recorder")
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args, _ = parser.parse_known_args(argv)

    rclpy.init()
    node = rclpy.create_node("motion_recorder_daemon")
    daemon = Daemon()
    node.create_subscription(JointState, "/joint_states", daemon.callback,
                             qos_profile_sensor_data)
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    print("READY", flush=True)

    for line in __import__("sys").stdin:
        command = line.strip().lower()
        if command == "start":
            daemon.start()
            print("RECORDING", flush=True)
        elif command == "stop":
            payload = daemon.stop(args.output)
            if payload is None:
                print("EMPTY", flush=True)
            else:
                print("SAVED %s %d %.2f" % (
                    args.output, payload["raw_frames"], payload["duration"]), flush=True)
        elif command in ("quit", "exit"):
            break
    try:
        node.destroy_node()
        rclpy.shutdown()
    except Exception:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
