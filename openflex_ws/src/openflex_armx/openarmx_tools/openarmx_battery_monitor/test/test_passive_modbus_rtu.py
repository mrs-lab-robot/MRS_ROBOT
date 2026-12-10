import os
import pty

import pytest

from openarmx_battery_monitor.passive_modbus_rtu import ModbusRtuSniffer
from openarmx_battery_monitor.passive_modbus_rtu import PassiveModbusRtuMonitor
from openarmx_battery_monitor.serial_modbus_rtu import modbus_crc16


def _frame(payload: bytes) -> bytes:
    crc = modbus_crc16(payload)
    return payload + bytes([crc & 0xFF, (crc >> 8) & 0xFF])


def _read_request(slave_id: int, start_addr: int, count: int) -> bytes:
    return _frame(
        bytes(
            [
                slave_id,
                0x03,
                (start_addr >> 8) & 0xFF,
                start_addr & 0xFF,
                (count >> 8) & 0xFF,
                count & 0xFF,
            ]
        )
    )


def _read_response(slave_id: int, values: list[int]) -> bytes:
    payload = bytearray([slave_id, 0x03, len(values) * 2])
    for value in values:
        payload.extend([(value >> 8) & 0xFF, value & 0xFF])
    return _frame(bytes(payload))


def test_extracts_fragmented_charger_read() -> None:
    sniffer = ModbusRtuSniffer()
    values = [
        0x0010,  # 113 cell info
        5234,  # 114 voltage
        0xFF9C,  # 115 current
        75,  # 116 SOC
        98,  # 117 SOH
        1 << 10,  # 118 charging
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ]
    stream = _read_request(3, 113, 15) + _read_response(3, values)

    observations = []
    for split in (stream[:5], stream[5:17], stream[17:31], stream[31:]):
        observations.extend(sniffer.feed(split))

    assert len(observations) == 1
    assert observations[0].slave_id == 3
    assert observations[0].start_addr == 113
    assert observations[0].values == values


def test_ignores_response_without_observed_request() -> None:
    sniffer = ModbusRtuSniffer()
    assert sniffer.feed(_read_response(3, [5200, 0, 50, 100, 0])) == []


def test_ignores_bad_crc_response() -> None:
    sniffer = ModbusRtuSniffer()
    sniffer.feed(_read_request(3, 114, 5))
    response = bytearray(_read_response(3, [5200, 0, 50, 100, 0]))
    response[-1] ^= 0xFF
    assert sniffer.feed(bytes(response)) == []


def test_reopens_when_stable_serial_path_points_to_new_device(tmp_path) -> None:
    first_master, first_slave = pty.openpty()
    second_master, second_slave = pty.openpty()
    port = tmp_path / "battery-by-id"
    port.symlink_to(os.ttyname(first_slave))
    monitor = PassiveModbusRtuMonitor(str(port), 19200)
    try:
        monitor.open()
        os.write(first_master, _read_request(3, 114, 5)[:4])
        assert monitor.read_observations() == []
        port.unlink()
        port.symlink_to(os.ttyname(second_slave))
        # A read must notice the new device and discard any partial old frame.
        assert monitor.read_observations() == []
        assert os.fstat(monitor._fd).st_rdev == os.fstat(second_slave).st_rdev
        values = [5200, 0, 50, 100, 0]
        os.write(second_master, _read_request(3, 114, 5) + _read_response(3, values))
        observations = monitor.read_observations()
        assert len(observations) == 1
        assert observations[0].values == values
    finally:
        monitor.close()
        for fd in (first_master, first_slave, second_master, second_slave):
            os.close(fd)


def test_closes_removed_serial_device_and_recovers_when_path_returns(tmp_path) -> None:
    master, slave = pty.openpty()
    port = tmp_path / "battery-by-id"
    port.symlink_to(os.ttyname(slave))
    monitor = PassiveModbusRtuMonitor(str(port), 19200)
    try:
        monitor.open()
        port.unlink()
        with pytest.raises(FileNotFoundError):
            monitor.read_observations()
        assert monitor._fd is None
        port.symlink_to(os.ttyname(slave))
        assert monitor.read_observations() == []
        assert monitor._fd is not None
    finally:
        monitor.close()
        os.close(master)
        os.close(slave)
