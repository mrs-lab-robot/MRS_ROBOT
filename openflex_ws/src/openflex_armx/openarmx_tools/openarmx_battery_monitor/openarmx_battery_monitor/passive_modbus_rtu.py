#!/usr/bin/env python3

import os
import termios
from dataclasses import dataclass
from typing import Dict
from typing import List

from openarmx_battery_monitor.serial_modbus_rtu import modbus_crc16
from openarmx_battery_monitor.serial_modbus_rtu import lock_serial_port


@dataclass(frozen=True)
class ObservedRegisterRead:
    slave_id: int
    start_addr: int
    values: List[int]


class ModbusRtuSniffer:
    """Reconstruct function-0x03 responses without transmitting on the bus."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._pending_reads: Dict[int, tuple[int, int]] = {}

    @staticmethod
    def _valid_crc(frame: bytes) -> bool:
        if len(frame) < 4:
            return False
        received = frame[-2] | (frame[-1] << 8)
        return modbus_crc16(frame[:-2]) == received

    def reset(self) -> None:
        self._buffer.clear()
        self._pending_reads.clear()

    def feed(self, data: bytes) -> List[ObservedRegisterRead]:
        if data:
            self._buffer.extend(data)
        if len(self._buffer) > 8192:
            del self._buffer[:-1024]

        observations: List[ObservedRegisterRead] = []
        while len(self._buffer) >= 5:
            parsed = False

            for offset in range(max(0, len(self._buffer) - 4)):
                if offset + 1 >= len(self._buffer):
                    break
                slave_id = self._buffer[offset]
                function_code = self._buffer[offset + 1]
                if not 1 <= slave_id <= 247:
                    continue

                if function_code == 0x83 and offset + 5 <= len(self._buffer):
                    frame = bytes(self._buffer[offset:offset + 5])
                    if self._valid_crc(frame):
                        del self._buffer[: offset + 5]
                        self._pending_reads.pop(slave_id, None)
                        parsed = True
                        break

                if function_code != 0x03:
                    continue

                pending = self._pending_reads.get(slave_id)
                byte_count = self._buffer[offset + 2] if offset + 2 < len(self._buffer) else 0
                response_len = 3 + byte_count + 2
                if (
                    pending is not None
                    and byte_count == pending[1] * 2
                    and offset + response_len <= len(self._buffer)
                ):
                    frame = bytes(self._buffer[offset:offset + response_len])
                    if self._valid_crc(frame):
                        values = [
                            (frame[index] << 8) | frame[index + 1]
                            for index in range(3, 3 + byte_count, 2)
                        ]
                        observations.append(
                            ObservedRegisterRead(
                                slave_id=slave_id,
                                start_addr=pending[0],
                                values=values,
                            )
                        )
                        del self._buffer[: offset + response_len]
                        self._pending_reads.pop(slave_id, None)
                        parsed = True
                        break

                if offset + 8 <= len(self._buffer):
                    request = bytes(self._buffer[offset:offset + 8])
                    register_count = (request[4] << 8) | request[5]
                    if 1 <= register_count <= 125 and self._valid_crc(request):
                        start_addr = (request[2] << 8) | request[3]
                        self._pending_reads[slave_id] = (start_addr, register_count)
                        del self._buffer[: offset + 8]
                        parsed = True
                        break

            if parsed:
                continue

            # Keep enough trailing data for a frame split across serial reads.
            if len(self._buffer) > 512:
                del self._buffer[:-512]
            break

        return observations


class PassiveModbusRtuMonitor:
    _BAUD_MAP = {
        9600: termios.B9600,
        19200: termios.B19200,
        38400: termios.B38400,
        57600: termios.B57600,
        115200: termios.B115200,
    }

    def __init__(self, port: str, baudrate: int) -> None:
        if baudrate not in self._BAUD_MAP:
            raise ValueError(f"Unsupported baudrate: {baudrate}")
        self._port = port
        self._baudrate = baudrate
        self._fd = None
        self._sniffer = ModbusRtuSniffer()

    @property
    def port(self) -> str:
        return self._port

    def set_port(self, port: str) -> None:
        if port == self._port:
            return
        self.close()
        self._port = port

    def open(self) -> None:
        if self._fd is not None:
            # A USB reconnect can replace the device behind the same by-id path.
            # Reads from the removed tty may return empty bytes without raising.
            try:
                current = os.stat(self._port)
                opened = os.fstat(self._fd)
            except OSError:
                self.close()
                raise
            if (current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino):
                return
            self.close()
        fd = os.open(self._port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            lock_serial_port(fd, self._port)
            attrs = termios.tcgetattr(fd)
            attrs[0] = 0
            attrs[1] = 0
            attrs[2] &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)
            attrs[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
            attrs[3] = 0
            attrs[4] = self._BAUD_MAP[self._baudrate]
            attrs[5] = self._BAUD_MAP[self._baudrate]
            attrs[6][termios.VMIN] = 0
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            os.set_blocking(fd, False)
        except Exception:
            os.close(fd)
            raise
        self._fd = fd

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        self._sniffer.reset()

    def read_observations(self) -> List[ObservedRegisterRead]:
        self.open()
        observations: List[ObservedRegisterRead] = []
        while True:
            try:
                chunk = os.read(self._fd, 4096)
            except BlockingIOError:
                break
            if not chunk:
                break
            observations.extend(self._sniffer.feed(chunk))
        return observations
