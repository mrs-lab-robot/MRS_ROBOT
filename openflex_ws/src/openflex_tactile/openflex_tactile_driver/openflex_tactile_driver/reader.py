from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .config import SensorConfig
from .sensor import CalibrationError, FlexiTacSensor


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
        sensor_factory: Callable[[SensorConfig], FlexiTacSensor] | None = None,
        on_calibration_warning: Callable[[str], None] | None = None,
        on_calibration_success: Callable[[str], None] | None = None,
    ):
        self.config = config
        self._sensor_factory = sensor_factory or (lambda cfg: FlexiTacSensor(
            cfg.port, rows=cfg.rows, cols=cfg.cols, baud=cfg.baud,
            threshold=cfg.threshold, noise_scale=cfg.noise_scale,
            init_frames=cfg.init_frames, read_timeout_s=cfg.read_timeout_s,
            warmup_frames=cfg.warmup_frames, calibration_timeout_s=cfg.calibration_timeout_s,
            baseline_stability_adc=cfg.baseline_stability_adc,
        ))
        self._warn_calibration = on_calibration_warning or logging.getLogger(__name__).warning
        self._report_calibration_success = on_calibration_success or logging.getLogger(__name__).info
        self.calibration_warning = ""
        self._sensor: FlexiTacSensor | None = None
        self._stop_event = threading.Event()
        self._calibrate_event = threading.Event()
        self._calibration_samples = config.init_frames
        self._calibration_request_id = 0
        self._calibration_completed_id = -1
        self._calibration_succeeded = False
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
            raw=np.zeros(shape, dtype=np.uint8),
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

    def request_calibration(self, samples: int = 0) -> int:
        with self._lock:
            self._calibration_samples = samples if samples > 0 else self.config.init_frames
            self._calibration_request_id += 1
            request_id = self._calibration_request_id
            self._calibrate_event.set()
        return request_id

    def calibration_result(self, request_id: int) -> bool | None:
        with self._lock:
            if self._calibration_completed_id != request_id:
                return None
            return self._calibration_succeeded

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
                self.calibration_warning = ""
                self._calibrate(self.config.init_frames)
                while not self._stop_event.is_set():
                    if self._calibrate_event.is_set():
                        with self._lock:
                            self._calibrate_event.clear()
                            samples = self._calibration_samples
                            request_id = self._calibration_request_id
                        self._calibrate(samples, request_id=request_id)
                    if self._sensor.baseline is None:
                        # A failed first calibration waits for an explicit new request.
                        self._stop_event.wait(0.1)
                        continue
                    frame = self._sensor.read_latest()
                    raw, normalized = frame.raw, frame.normalized
                    self._sequence = frame.seq
                    now_monotonic = time.monotonic()
                    self._frame_times.append(now_monotonic)
                    cutoff = now_monotonic - 1.0
                    self._frame_times = [stamp for stamp in self._frame_times if stamp >= cutoff]
                    fps = float(max(0, len(self._frame_times) - 1))
                    snapshot = ReaderSnapshot(
                        sensor_id=self.config.sensor_id,
                        stream_id=self._stream_id,
                        sequence=self._sequence,
                        source_time_ns=int(frame.timestamp_s * 1_000_000_000),
                        raw=raw.copy(),
                        normalized=normalized.copy(),
                        valid=True,
                        status=STATUS_OK,
                        status_message=self.calibration_warning or "ok",
                        frame_rate_hz=fps,
                    )
                    with self._lock:
                        self._snapshot = snapshot
            except InterruptedError as exc:
                if not self._stop_event.is_set():
                    self._set_status(STATUS_ERROR, str(exc))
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

    def _calibrate(self, samples: int, *, request_id: int = 0) -> None:
        if self._sensor is None:
            raise RuntimeError("sensor is not connected")
        self._set_status(
            STATUS_CALIBRATING,
            f"warmup {self.config.warmup_frames} frames, then {samples} stable frames "
            f"({self.config.calibration_timeout_s:g}s total)",
        )
        had_baseline = self._sensor.baseline is not None
        started_at = time.monotonic()
        try:
            self._sensor.calibrate(samples, cancel_event=self._stop_event)
        except CalibrationError as exc:
            if self._sensor.baseline is None:
                self.calibration_warning = f"{exc}; no baseline, request calibration again"
            else:
                self.calibration_warning = f"{exc}; using previous baseline"
            self._set_status(STATUS_ERROR, self.calibration_warning)
            with self._lock:
                self._calibration_completed_id = request_id
                self._calibration_succeeded = False
            self._warn_calibration(f"柔电触觉 {self.config.sensor_id}: {self.calibration_warning}")
        else:
            with self._lock:
                self._calibration_completed_id = request_id
                self._calibration_succeeded = True
            self.calibration_warning = ""
            self._frame_times.clear()
            result = "基线重新标定成功" if had_baseline else "基线建立成功"
            self._report_calibration_success(
                f"柔电触觉 {self.config.sensor_id}：{result}"
                f"（{self.config.rows}×{self.config.cols}，预热{self.config.warmup_frames}帧，"
                f"基线{samples}帧，耗时{time.monotonic() - started_at:.2f}秒）"
            )
