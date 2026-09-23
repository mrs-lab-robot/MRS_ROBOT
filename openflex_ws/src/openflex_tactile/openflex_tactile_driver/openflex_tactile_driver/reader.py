from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .config import SensorConfig
from .sensor import TactileSerialSensor


STATUS_OK = 0
STATUS_CONNECTING = 1
STATUS_CALIBRATING = 2
STATUS_DISCONNECTED = 3
STATUS_TIMEOUT = 4
STATUS_ERROR = 5


@dataclass(frozen=True)
class ReaderSnapshot:
    sensor_id: str
    stream_id: str
    sequence: int
    source_time_ns: int
    raw: np.ndarray
    normalized: np.ndarray
    valid: bool
    status: int
    status_message: str
    frame_rate_hz: float


class TactileReader:
    def __init__(
        self,
        config: SensorConfig,
        *,
        sensor_factory: Callable[[SensorConfig], TactileSerialSensor] = TactileSerialSensor,
    ):
        self.config = config
        self._sensor_factory = sensor_factory
        self._sensor: TactileSerialSensor | None = None
        self._stop_event = threading.Event()
        self._calibrate_event = threading.Event()
        self._calibration_samples = config.init_frames
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stream_id = ""
        self._sequence = 0
        self._frame_times: list[float] = []
        self._snapshot = self._empty_snapshot(STATUS_DISCONNECTED, "not started")

    def _empty_snapshot(self, status: int, message: str) -> ReaderSnapshot:
        shape = (self.config.rows, self.config.cols)
        return ReaderSnapshot(
            sensor_id=self.config.sensor_id,
            stream_id=self._stream_id,
            sequence=self._sequence,
            source_time_ns=0,
            raw=np.zeros(shape, dtype=np.uint16 if self.config.sample_bytes == 2 else np.uint8),
            normalized=np.zeros(shape, dtype=np.float32),
            valid=False,
            status=status,
            status_message=message,
            frame_rate_hz=0.0,
        )

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"tactile-{self.config.sensor_id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=max(2.0, self.config.read_timeout_s + 0.5))
        self._thread = None
        if self._sensor is not None:
            self._sensor.close()
            self._sensor = None

    def request_calibration(self, samples: int = 0) -> None:
        self._calibration_samples = samples if samples > 0 else self.config.init_frames
        self._calibrate_event.set()

    def snapshot(self) -> ReaderSnapshot:
        with self._lock:
            sample = self._snapshot
            return ReaderSnapshot(
                **{
                    **sample.__dict__,
                    "raw": sample.raw.copy(),
                    "normalized": sample.normalized.copy(),
                }
            )

    def _set_status(self, status: int, message: str) -> None:
        with self._lock:
            previous = self._snapshot
            self._snapshot = ReaderSnapshot(
                **{
                    **previous.__dict__,
                    "valid": False,
                    "status": status,
                    "status_message": message,
                }
            )

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._set_status(STATUS_CONNECTING, f"opening {self.config.port}")
                self._sensor = self._sensor_factory(self.config)
                self._sensor.open()
                self._stream_id = uuid.uuid4().hex
                self._sequence = 0
                self._frame_times.clear()
                self._calibrate(self.config.init_frames)
                while not self._stop_event.is_set():
                    if self._calibrate_event.is_set():
                        self._calibrate_event.clear()
                        self._calibrate(self._calibration_samples)
                    raw = self._sensor.read_raw()
                    normalized = self._sensor.normalize(raw)
                    self._sequence += 1
                    now_monotonic = time.monotonic()
                    self._frame_times.append(now_monotonic)
                    cutoff = now_monotonic - 1.0
                    self._frame_times = [stamp for stamp in self._frame_times if stamp >= cutoff]
                    fps = float(max(0, len(self._frame_times) - 1))
                    snapshot = ReaderSnapshot(
                        sensor_id=self.config.sensor_id,
                        stream_id=self._stream_id,
                        sequence=self._sequence,
                        source_time_ns=time.time_ns(),
                        raw=raw.copy(),
                        normalized=normalized.copy(),
                        valid=True,
                        status=STATUS_OK,
                        status_message="ok",
                        frame_rate_hz=fps,
                    )
                    with self._lock:
                        self._snapshot = snapshot
            except TimeoutError as exc:
                self._set_status(STATUS_TIMEOUT, str(exc))
            except Exception as exc:
                self._set_status(STATUS_ERROR, f"{type(exc).__name__}: {exc}")
            finally:
                if self._sensor is not None:
                    self._sensor.close()
                    self._sensor = None
            if not self._stop_event.wait(self.config.reconnect_interval_s):
                self._set_status(STATUS_DISCONNECTED, "waiting to reconnect")

    def _calibrate(self, samples: int) -> None:
        if self._sensor is None:
            raise RuntimeError("sensor is not connected")
        self._set_status(STATUS_CALIBRATING, f"collecting {samples} baseline frames")
        self._sensor.calibrate(samples)
