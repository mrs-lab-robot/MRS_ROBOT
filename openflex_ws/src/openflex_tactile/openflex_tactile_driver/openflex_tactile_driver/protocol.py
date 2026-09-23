"""Framed serial protocol used by the OpenFlex flexible tactile boards.

The parser is derived from PyFlexiTac's MIT-licensed frame parser. It supports
the legacy marker-plus-uint8 stream and the installed board's
``0xAA 0x55 + uint16 sequence + little-endian uint16 samples`` stream.
"""

from __future__ import annotations

import numpy as np


MARKER = b"\xaa\x55"


class FrameParser:
    def __init__(
        self,
        rows: int,
        cols: int,
        *,
        sample_bytes: int = 1,
        sequence_bytes: int = 0,
        max_buffer_bytes: int = 50_000,
    ):
        if rows <= 0 or cols <= 0:
            raise ValueError("rows and cols must be positive")
        self.rows = rows
        self.cols = cols
        if sample_bytes not in (1, 2):
            raise ValueError("sample_bytes must be 1 or 2")
        if sequence_bytes not in (0, 2):
            raise ValueError("sequence_bytes must be 0 or 2")
        self.sample_bytes = sample_bytes
        self.sequence_bytes = sequence_bytes
        self.frame_bytes = rows * cols * sample_bytes + sequence_bytes
        self.max_buffer_bytes = max(max_buffer_bytes, self.frame_bytes + len(MARKER))
        self._buffer = bytearray()

    def clear(self) -> None:
        self._buffer.clear()

    def feed(self, data: bytes) -> list[np.ndarray]:
        if data:
            self._buffer.extend(data)
        if len(self._buffer) > self.max_buffer_bytes:
            del self._buffer[: len(self._buffer) - self.max_buffer_bytes]

        frames: list[np.ndarray] = []
        while True:
            frame = self._pop_frame()
            if frame is None:
                return frames
            frames.append(frame)

    def _pop_frame(self) -> np.ndarray | None:
        marker_index = self._buffer.find(MARKER)
        if marker_index < 0:
            if len(self._buffer) > 1:
                del self._buffer[:-1]
            return None
        payload_start = marker_index + len(MARKER)
        payload_end = payload_start + self.frame_bytes
        if len(self._buffer) < payload_end:
            if marker_index:
                del self._buffer[:marker_index]
            return None
        payload = bytes(
            self._buffer[payload_start + self.sequence_bytes : payload_end]
        )
        del self._buffer[:payload_end]
        dtype = np.uint8 if self.sample_bytes == 1 else np.dtype("<u2")
        return np.frombuffer(payload, dtype=dtype).reshape(self.rows, self.cols).copy()
