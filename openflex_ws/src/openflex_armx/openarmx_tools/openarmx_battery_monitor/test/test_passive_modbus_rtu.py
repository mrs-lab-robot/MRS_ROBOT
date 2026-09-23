from openarmx_battery_monitor.passive_modbus_rtu import ModbusRtuSniffer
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
