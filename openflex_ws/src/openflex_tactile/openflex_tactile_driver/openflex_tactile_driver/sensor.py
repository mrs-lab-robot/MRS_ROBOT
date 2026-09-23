from __future__ import annotations

import time

import numpy as np
import serial

from .config import SensorConfig
from .protocol import FrameParser


class TactileSerialSensor:
    """Blocking serial source with explicit raw-frame and calibration APIs."""

    def __init__(self, config: SensorConfig):
        self.config = config
        self.parser = FrameParser(
            config.rows,
            config.cols,
            sample_bytes=config.sample_bytes,
            sequence_bytes=config.sequence_bytes,
        )
        self.serial: serial.Serial | None = None
        self.baseline: np.ndarray | None = None

    def open(self) -> None:
        if self.serial is not None and self.serial.is_open:
            return
        self.serial = serial.Serial(self.config.port, self.config.baud, timeout=0.05)
        self.serial.reset_input_buffer()
        self.parser.clear()

    def close(self) -> None:
        if self.serial is not None and self.serial.is_open:
            self.serial.close()
        self.serial = None

    def read_raw(self) -> np.ndarray:
        if self.serial is None or not self.serial.is_open:
            raise RuntimeError("serial port is not open")
        deadline = time.monotonic() + self.config.read_timeout_s
        read_size = max(1024, self.config.taxel_count * 2)
        latest: np.ndarray | None = None
        while time.monotonic() < deadline:
            pending = self.serial.in_waiting
            chunk = self.serial.read(pending or read_size)
            frames = self.parser.feed(chunk)
            if frames:
                latest = frames[-1]
                pending = self.serial.in_waiting
                if pending:
                    newer = self.parser.feed(self.serial.read(pending))
                    if newer:
                        latest = newer[-1]
                return latest
        raise TimeoutError(f"no complete frame from {self.config.port} in {self.config.read_timeout_s:.2f}s")

    def calibrate(self, samples: int | None = None) -> np.ndarray:
        count = samples or self.config.init_frames
        if count <= 0:
            raise ValueError("calibration sample count must be positive")
        stack = np.stack([self.read_raw() for _ in range(count)]).astype(np.float32)
        self.baseline = np.median(stack, axis=0).astype(np.float32)
        return self.baseline.copy()

    def normalize(self, raw: np.ndarray) -> np.ndarray:
        if self.baseline is None:
            raise RuntimeError("sensor is not calibrated")
        signal = raw.astype(np.float32) - self.baseline - self.config.threshold
        return np.clip(signal / self.config.max_signal, 0.0, 1.0).astype(np.float32)
