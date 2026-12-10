"""Read framed tactile data from a FlexiTac sensor over serial.

Wire protocol per frame: ``0xAA 0x55`` followed by ``rows * cols`` uint8 bytes.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from threading import Event

import numpy as np
import serial
from numpy.typing import NDArray

MARKER = b"\xaa\x55"


class CalibrationError(RuntimeError):
    """Calibration did not finish with a stable baseline within its total budget."""


@dataclass(frozen=True)
class FlexiTacFrame:
    """One tactile frame in raw and processed form."""

    seq: int
    timestamp_s: float
    raw: NDArray[np.uint8]
    normalized: NDArray[np.float32]


class FlexiTacSensor:
    """Blocking serial reader for a FlexiTac sensor."""

    def __init__(
        self,
        port: str,
        *,
        rows: int = 12,
        cols: int = 32,
        baud: int = 2_000_000,
        threshold: float = 25.0,
        noise_scale: float = 30.0,
        init_frames: int = 30,
        read_timeout_s: float = 5.0,
        warmup_frames: int = 100,
        calibration_timeout_s: float = 10.0,
        baseline_stability_adc: float = 3.0,
        baseline: NDArray[np.float32] | float | None = None,
    ) -> None:
        """Initialize a FlexiTac sensor.

        Args:
            port: Serial device path (e.g. ``/dev/ttyUSB0``).
            rows: Number of tactile rows (default 12).
            cols: Number of tactile columns (default 32).
            baud: Serial baud rate matching the flashed firmware (default 2_000_000).
            threshold: Contact-detection threshold in ADC counts above baseline.
            noise_scale: Divisor used to normalize readings below ``threshold``.
            init_frames: Number of frames sampled during ``calibrate()`` (default 30).
                Higher values give a more robust baseline at the cost of startup time.
            read_timeout_s: Maximum time ``read()`` will wait for a full frame.
            warmup_frames: Complete raw frames discarded before each calibration.
            calibration_timeout_s: Total budget for warmup and candidate batches.
            baseline_stability_adc: Maximum per-pixel drift between half-batch medians.
            baseline: If provided, skips auto-calibration on first ``read()``. Pass a
                ``(rows, cols)`` array of per-pixel baselines, or a scalar applied to
                every pixel. Typical resting ADC values land around 10-40 for an
                unloaded sensor, so a scalar like ``20.0`` is a reasonable default
                when you can't afford the startup delay of a full calibration. For
                accurate contact detection, prefer letting ``calibrate()`` run.
        """
        self.port = port
        self.rows = rows
        self.cols = cols
        self.baud = baud
        self.threshold = threshold
        self.noise_scale = noise_scale
        self.init_frames = init_frames
        self.read_timeout_s = read_timeout_s
        self.warmup_frames = warmup_frames
        self.calibration_timeout_s = calibration_timeout_s
        self.baseline_stability_adc = baseline_stability_adc

        self._frame_bytes = rows * cols
        self._serial: serial.Serial | None = None
        self._buf = bytearray()
        self._baseline: NDArray[np.float32] | None = None
        self._seq = 0

        if baseline is not None:
            self._baseline = np.broadcast_to(np.float32(baseline), (rows, cols)).copy()

    def open(self) -> FlexiTacSensor:
        """Open the serial port if not already open."""
        if self._serial is None or not self._serial.is_open:
            self._serial = serial.Serial(self.port, self.baud, timeout=0.05)
            self._serial.reset_input_buffer()
            self._buf.clear()
        return self

    def close(self) -> None:
        if self._serial is not None and self._serial.is_open:
            self._serial.close()
        self._serial = None

    def __enter__(self) -> FlexiTacSensor:
        return self.open()

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def baseline(self) -> NDArray[np.float32] | None:
        """Per-pixel baseline learned during calibration, or ``None``."""
        return self._baseline

    def calibrate(
        self, n: int | None = None, *, cancel_event: Event | None = None,
    ) -> NDArray[np.float32]:
        """Warm up, then commit a stable median baseline within one total budget.

        Failed or cancelled attempts leave the previous baseline untouched.
        """
        n = n if n is not None else self.init_frames
        if n < 2:
            raise ValueError("baseline calibration requires at least two frames")
        self.open()
        deadline = time.monotonic() + self.calibration_timeout_s
        phase = "clearing queued frames"
        last_drift = None
        self._buf.clear()
        self._serial.reset_input_buffer()

        def check_deadline() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("baseline calibration cancelled")
            if time.monotonic() >= deadline:
                raise CalibrationError("total calibration budget expired")

        try:
            for index in range(self.warmup_frames):
                phase = f"warmup {index}/{self.warmup_frames}"
                check_deadline()
                self._read_raw(deadline=deadline, cancel_event=cancel_event)
            attempt = 0
            while True:
                attempt += 1
                frames = []
                for index in range(n):
                    phase = f"candidate batch {attempt}, frames {index}/{n}"
                    check_deadline()
                    frames.append(self._read_raw(deadline=deadline, cancel_event=cancel_event))
                stack = np.stack(frames).astype(np.float32)
                split = n // 2
                first = np.median(stack[:split], axis=0)
                second = np.median(stack[split:], axis=0)
                drift = float(np.max(np.abs(second - first)))
                last_drift = drift
                phase = f"batch {attempt}, drift {drift:g} ADC (limit {self.baseline_stability_adc:g})"
                check_deadline()
                if drift <= self.baseline_stability_adc:
                    baseline = np.median(stack, axis=0).astype(np.float32)
                    check_deadline()
                    self._baseline = baseline
                    return self._baseline
        except CalibrationError as exc:
            detail = "" if last_drift is None else f"; last batch drift {last_drift:g} ADC"
            raise CalibrationError(
                f"baseline calibration exceeded {self.calibration_timeout_s:g}s total ({phase}){detail}"
            ) from exc

    def read(self) -> FlexiTacFrame:
        """Read one frame, calibrating on first call."""
        if self._baseline is None:
            self.calibrate()
        raw = self._read_raw()
        normalized = self._normalize(raw)
        frame = FlexiTacFrame(seq=self._seq, timestamp_s=time.time(), raw=raw, normalized=normalized)
        self._seq += 1
        return frame

    def __iter__(self) -> Iterator[FlexiTacFrame]:
        while True:
            yield self.read()

    def read_latest(self) -> FlexiTacFrame:
        """Read one frame, discarding older frames already queued in the serial buffer.

        Use this for live visualizations so renders never lag behind the sensor.
        """
        if self._baseline is None:
            self.calibrate()
        if self._serial is None or not self._serial.is_open:
            raise RuntimeError("serial port is not open")

        pending = self._serial.in_waiting
        if pending:
            self._buf.extend(self._serial.read(pending))

        raw = self._latest_buffered_frame()
        if raw is None:
            raw = self._read_raw()
        normalized = self._normalize(raw)
        frame = FlexiTacFrame(seq=self._seq, timestamp_s=time.time(), raw=raw, normalized=normalized)
        self._seq += 1
        return frame

    def _latest_buffered_frame(self) -> NDArray[np.uint8] | None:
        latest: NDArray[np.uint8] | None = None
        while (frame := self._pop_frame()) is not None:
            latest = frame
        return latest

    def _pop_frame(self) -> NDArray[np.uint8] | None:
        """Extract one frame from ``self._buf``; trim leading garbage if no marker."""
        idx = self._buf.find(MARKER)
        if idx < 0:
            if len(self._buf) > 1:
                del self._buf[:-1]
            return None
        if len(self._buf) - idx - 2 < self._frame_bytes:
            return None
        del self._buf[: idx + 2]
        payload = bytes(self._buf[: self._frame_bytes])
        del self._buf[: self._frame_bytes]
        return np.frombuffer(payload, dtype=np.uint8).reshape(self.rows, self.cols).copy()

    def _normalize(self, raw: NDArray[np.uint8]) -> NDArray[np.float32]:
        assert self._baseline is not None
        signal = raw.astype(np.float32) - self._baseline - self.threshold
        signal = np.clip(signal, 0.0, 100.0)
        peak = float(signal.max())
        scale = peak + 1e-6 if peak >= self.threshold else self.noise_scale
        return np.clip(signal / scale, 0.0, 1.0).astype(np.float32)

    def _read_raw(
        self, *, deadline: float | None = None, cancel_event: Event | None = None,
    ) -> NDArray[np.uint8]:
        if self._serial is None or not self._serial.is_open:
            raise RuntimeError("serial port is not open")

        read_deadline = time.monotonic() + self.read_timeout_s
        if deadline is not None:
            read_deadline = min(read_deadline, deadline)
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("baseline calibration cancelled")
            if time.monotonic() >= deadline:
                raise CalibrationError("total calibration budget expired")
            # Calibration counts each queued frame before waiting for more bytes.
            frame = self._pop_frame()
            if frame is not None:
                return frame
        read_size = max(1024, self._frame_bytes * 2)

        while time.monotonic() < read_deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("baseline calibration cancelled")
            if deadline is None:
                chunk = self._serial.read(read_size)
            else:
                previous_timeout = self._serial.timeout
                self._serial.timeout = min(previous_timeout, max(0.0, read_deadline - time.monotonic()))
                try:
                    chunk = self._serial.read(read_size)
                finally:
                    self._serial.timeout = previous_timeout
            if chunk:
                self._buf.extend(chunk)
                if len(self._buf) > 50_000:
                    del self._buf[: len(self._buf) - 50_000]

            frame = self._pop_frame()
            if frame is not None:
                return frame

        if deadline is not None and time.monotonic() >= deadline:
            raise CalibrationError("total calibration budget expired")
        raise TimeoutError(f"timed out after {self.read_timeout_s:.2f}s waiting for a frame")
