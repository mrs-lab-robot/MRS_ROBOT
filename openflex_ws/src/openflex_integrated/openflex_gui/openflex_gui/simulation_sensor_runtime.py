"""Small Arena runtime probes and UDP camera preview receiver."""

from __future__ import annotations

import json
import socket
import struct
import time
import urllib.request

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QImage


ARENA_STATUS_URL = "http://127.0.0.1:24105/api/v1/status"
# 绑定 INADDR_ANY：本机仿真把帧发到 127.0.0.1，远程仿真发到本机私网/Tailscale IP，两者都要能收到。
ARENA_CAMERA_HOST = ""
ARENA_CAMERA_PORT = 24104
_CAMERA_HEADER = struct.Struct("!4sBIQHHI")
_CAMERA_KEYS = {1: "camera_base", 2: "camera_head", 3: "camera_left", 4: "camera_right"}
_MAX_CAMERA_FRAME_BYTES = 8 * 1024 * 1024
_CAMERA_REGISTER_PACKET = b"MRSR1"
_CAMERA_REGISTER_BURST_INTERVAL_MS = 200
_CAMERA_REGISTER_HEARTBEAT_INTERVAL_MS = 1000


class ArenaRuntimeProbe:
    """Cache the local Arena status endpoint briefly to avoid per-frame HTTP."""

    def __init__(self):
        self._expires_at = 0.0
        self._active = False

    def is_active(self) -> bool:
        now = time.monotonic()
        if now < self._expires_at:
            return self._active

        self._expires_at = now + 0.35
        self._active = False
        try:
            with urllib.request.urlopen(ARENA_STATUS_URL, timeout=0.3) as response:
                payload = json.loads(response.read().decode("utf-8"))
            self._active = isinstance(payload, dict) and payload.get("api_version") == 1
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            self._active = False
        return self._active


class CameraFrameAssembler:
    """Reassemble the MRC1 JPEG datagrams emitted by Arena teleoperation."""

    def __init__(self):
        self._pending = {}

    def feed(self, packet: bytes) -> tuple[str, bytes] | None:
        now = time.monotonic()
        for key, frame in tuple(self._pending.items()):
            if now - frame["updated"] > 1.0:
                del self._pending[key]
        if len(packet) <= _CAMERA_HEADER.size:
            return None
        try:
            magic, camera_id, frame_id, _sim_time_ns, chunk_index, chunk_count, total_bytes = (
                _CAMERA_HEADER.unpack_from(packet)
            )
        except struct.error:
            return None
        sensor_id = _CAMERA_KEYS.get(camera_id)
        payload = packet[_CAMERA_HEADER.size:]
        if (
            magic != b"MRC1"
            or sensor_id is None
            or chunk_count < 1
            or chunk_index >= chunk_count
            or total_bytes < 1
            or total_bytes > _MAX_CAMERA_FRAME_BYTES
            or len(payload) > total_bytes
        ):
            return None

        key = (camera_id, frame_id)
        frame = self._pending.get(key)
        if frame is None:
            if len(self._pending) >= 24:
                oldest = min(self._pending, key=lambda item: self._pending[item]["updated"])
                del self._pending[oldest]
            frame = {
                "count": chunk_count,
                "total": total_bytes,
                "chunks": {},
                "updated": now,
            }
            self._pending[key] = frame
        elif frame["count"] != chunk_count or frame["total"] != total_bytes:
            del self._pending[key]
            return None

        frame["updated"] = now
        previous = frame["chunks"].get(chunk_index)
        if previous is not None:
            if previous != payload:
                del self._pending[key]
            return None
        frame["chunks"][chunk_index] = payload
        if len(frame["chunks"]) != chunk_count:
            return None

        jpeg = b"".join(frame["chunks"][index] for index in range(chunk_count))
        del self._pending[key]
        return (sensor_id, jpeg) if len(jpeg) == total_bytes else None


class ArenaCameraStreamReceiver(QObject):
    """Poll a nonblocking local UDP socket and decode completed JPEG frames."""

    def __init__(
        self,
        on_frame,
        on_error,
        *,
        host: str = ARENA_CAMERA_HOST,
        # 0 = 临时端口。不要用 ARENA_CAMERA_PORT(24104)：那是 relay 的相机接收口，
        # GUI 预览再绑同一个口会和 relay 抢（bind 直接 EADDRINUSE 或抢走帧），
        # 表现为「Arena 相机流不可用」。预览走注册：先发 MRSR1 到 Kit 的 24106，
        # Kit 记住 peer 地址后直接往本 socket 发帧。
        port: int = 0,
        register_target: tuple[str, int] | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._on_frame = on_frame
        self._on_error = on_error
        self.host = host
        self.port = port
        self.register_target = register_target
        self._socket: socket.socket | None = None
        self._assembler = CameraFrameAssembler()
        self.timer = QTimer(self)
        self.timer.setInterval(5)
        self.timer.timeout.connect(self._poll)
        self._register_burst_remaining = 0
        self._register_timer = QTimer(self)
        self._register_timer.setSingleShot(True)
        self._register_timer.timeout.connect(self._send_registration)

    @property
    def is_running(self) -> bool:
        return self._socket is not None

    @property
    def address(self) -> tuple[str, int] | None:
        return self._socket.getsockname() if self._socket is not None else None

    def start(self) -> bool:
        if self._socket is not None:
            return True
        stream = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        stream.setblocking(False)
        try:
            stream.bind((self.host, self.port))
        except OSError as exc:
            stream.close()
            self._on_error(f"无法监听 {self.host}:{self.port}：{exc}")
            return False
        self.port = stream.getsockname()[1]
        self._socket = stream
        self._assembler = CameraFrameAssembler()
        self.timer.start()
        if self.register_target is not None:
            self._register_burst_remaining = 3
            self._send_registration()
        return True

    def stop(self) -> None:
        self.timer.stop()
        self._register_timer.stop()
        self._register_burst_remaining = 0
        stream, self._socket = self._socket, None
        if stream is not None:
            stream.close()
        self._assembler = CameraFrameAssembler()

    def _send_registration(self) -> None:
        stream = self._socket
        target = self.register_target
        if stream is None or target is None:
            self._register_burst_remaining = 0
            return
        try:
            stream.sendto(_CAMERA_REGISTER_PACKET, target)
        except OSError as exc:
            self._on_error(f"Arena 相机流注册发送失败：{exc}")
        if self._register_burst_remaining > 0:
            self._register_burst_remaining -= 1
        self._register_timer.start(
            _CAMERA_REGISTER_BURST_INTERVAL_MS
            if self._register_burst_remaining > 0
            else _CAMERA_REGISTER_HEARTBEAT_INTERVAL_MS
        )

    def process_datagram(self, packet: bytes) -> bool:
        assembled = self._assembler.feed(packet)
        if assembled is None:
            return False
        sensor_id, jpeg = assembled
        image = QImage.fromData(jpeg, "JPEG")
        if image.isNull():
            return False
        self._on_frame(sensor_id, image)
        return True

    def _poll(self) -> None:
        stream = self._socket
        if stream is None:
            return
        for _ in range(128):
            try:
                packet, _address = stream.recvfrom(65_535)
            except BlockingIOError:
                break
            except OSError as exc:
                self._on_error(f"Arena 相机流接收失败：{exc}")
                self.stop()
                break
            self.process_datagram(packet)
