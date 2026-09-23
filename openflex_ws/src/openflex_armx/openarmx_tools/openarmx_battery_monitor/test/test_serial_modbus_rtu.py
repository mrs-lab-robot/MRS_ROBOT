from collections import deque

import pytest

from openarmx_battery_monitor.serial_modbus_rtu import ModbusInvalidResponse
from openarmx_battery_monitor.serial_modbus_rtu import ModbusTimeout
from openarmx_battery_monitor.serial_modbus_rtu import SerialModbusRtuClient
from openarmx_battery_monitor.serial_modbus_rtu import modbus_crc16


class BufferedClient(SerialModbusRtuClient):
    def __init__(self, chunks: list[bytes]) -> None:
        super().__init__("/dev/null", 19200, 0.001)
        self._chunks = deque(chunks)

    def _read_available(self, max_bytes: int, timeout_sec: float) -> bytes:
        del max_bytes, timeout_sec
        return self._chunks.popleft() if self._chunks else b""


class WriteCaptureClient(SerialModbusRtuClient):
    def __init__(self, acknowledgement: bytes) -> None:
        super().__init__("/dev/null", 19200, 0.5)
        self.acknowledgement = acknowledgement
        self.written = b""

    def _write(self, payload: bytes) -> None:
        self.written = payload

    def _read_write_ack_frame(self, **kwargs) -> bytes:
        assert kwargs == {
            "slave_id": 3,
            "start_addr": 0xFE33,
            "register_count": 1,
            "strict_timeout": True,
        }
        return self.acknowledgement


def _read_response(slave_id: int, values: list[int]) -> bytes:
    payload = bytearray([slave_id, 0x03, len(values) * 2])
    for value in values:
        payload.extend([(value >> 8) & 0xFF, value & 0xFF])
    crc = modbus_crc16(bytes(payload))
    return bytes(payload) + bytes([crc & 0xFF, (crc >> 8) & 0xFF])


def test_no_response_is_reported_as_timeout() -> None:
    client = BufferedClient([])

    with pytest.raises(ModbusTimeout):
        client._read_response_frame(3, 2, strict_timeout=True)


def test_bad_crc_is_not_reported_as_absent_device() -> None:
    response = bytearray(_read_response(3, [50]))
    response[-1] ^= 0xFF
    client = BufferedClient([bytes(response)])

    with pytest.raises(ModbusInvalidResponse):
        client._read_response_frame(3, 2, strict_timeout=True)


def test_actual_write_method_builds_protocol_charger_grant() -> None:
    acknowledgement = bytes.fromhex("03 10 FE 33 00 01 C1 CC")
    client = WriteCaptureClient(acknowledgement)

    client.write_multiple_registers(
        slave_id=3,
        start_addr=0xFE33,
        values=[300],
        strict_timeout=True,
    )

    assert client.written.hex(" ").upper() == (
        "03 10 FE 33 00 01 02 01 2C A5 71"
    )
