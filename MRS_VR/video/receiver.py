"""UDP client for the ROS VR forwarder's OARH/OAR3/OARF video protocol."""

import asyncio
import socket
import struct
import time

from .oar3 import AccessUnit, Oar3Assembler


class Oar3Stream:
    def __init__(self, host: str, port: int, on_frame=None):
        self.on_frame = on_frame
        self.host = host
        self.port = port
        self.sock: socket.socket | None = None
        self.assembler = Oar3Assembler()
        self._last_hello = 0.0
        self._last_feedback = time.monotonic()

    async def open(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Provide headroom for IDR bursts while WebSocket writes briefly yield.
        # Linux caps this request at the host's rmem_max; do not change host sysctls.
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        self.sock.setblocking(False)
        await asyncio.get_running_loop().sock_connect(self.sock, (self.host, self.port))
        await self.send_hello()

    async def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    async def send_hello(self):
        if self.sock is not None:
            await asyncio.get_running_loop().sock_sendall(self.sock, b"OARH\x01\x00\x00\x00")
            self._last_hello = time.monotonic()

    async def send_feedback(self):
        if self.sock is None:
            return
        stats = self.assembler
        payload = struct.pack(">4sB3xIIII8x", b"OARF", 1, stats.frames_received,
                              0, stats.chunks_received, stats.chunks_lost)
        await asyncio.get_running_loop().sock_sendall(self.sock, payload)
        stats.frames_received = 0
        stats.chunks_received = 0
        stats.chunks_lost = 0
        self._last_feedback = time.monotonic()

    async def next_frame(self) -> AccessUnit:
        if self.sock is None:
            raise RuntimeError("Video stream has not been opened")
        loop = asyncio.get_running_loop()
        while True:
            now = time.monotonic()
            if now - self._last_hello >= 0.5:
                await self.send_hello()
            if now - self._last_feedback >= 1.0:
                await self.send_feedback()
            try:
                datagram = await asyncio.wait_for(loop.sock_recv(self.sock, 2048), 0.1)
            except asyncio.TimeoutError:
                continue
            unit = self.assembler.push(datagram)
            if unit is not None:
                if self.on_frame is not None:
                    self.on_frame(unit, time.time_ns(), time.perf_counter_ns())
                return unit
