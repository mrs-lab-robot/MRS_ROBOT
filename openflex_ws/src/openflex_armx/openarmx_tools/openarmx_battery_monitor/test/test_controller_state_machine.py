from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import openarmx_battery_monitor.jd_battery_master_dual_node as controller_module
from openarmx_battery_monitor.jd_battery_master_dual_node import (
    JDBatteryMasterDualNode,
)
from openarmx_battery_monitor.jd_battery_master_dual_node import MasterSnapshot
from openarmx_battery_monitor.serial_modbus_rtu import ModbusInvalidResponse
from openarmx_battery_monitor.serial_modbus_rtu import ModbusTimeout


class GrantClient:
    def __init__(self, *, idle: bool = True, write_error: Exception | None = None) -> None:
        self.idle = idle
        self.write_error = write_error
        self.wait_calls = []
        self.write_calls = []

    def wait_for_bus_idle(self, **kwargs) -> bool:
        self.wait_calls.append(kwargs)
        return self.idle

    def write_multiple_registers(self, **kwargs) -> None:
        self.write_calls.append(kwargs)
        if self.write_error is not None:
            raise self.write_error


def _grant_node(client: GrantClient) -> SimpleNamespace:
    return SimpleNamespace(
        _client=client,
        _controller_frame_gap_sec=0.012,
        _master_slave_id=3,
        _controller_charger_window_ms=300,
        _controller_last_grant_time=0.0,
        _controller_grant_failures=0,
        _controller_quiet_until=0.0,
        get_logger=lambda: SimpleNamespace(info=Mock()),
    )


def test_successful_grant_uses_protocol_values_and_300_ms_quiet(monkeypatch) -> None:
    monkeypatch.setattr(controller_module.time, "monotonic", lambda: 100.0)
    client = GrantClient()
    node = _grant_node(client)

    error = JDBatteryMasterDualNode._grant_charger_window(node)

    assert error is None
    assert client.wait_calls == [{"idle_sec": 0.012, "max_wait_sec": 0.05}]
    assert client.write_calls == [
        {
            "slave_id": 3,
            "start_addr": 0xFE33,
            "values": [300],
            "strict_timeout": True,
        }
    ]
    assert node._controller_last_grant_time == 100.0
    assert node._controller_quiet_until == pytest.approx(100.3)
    assert node._controller_grant_failures == 0


def test_lost_grant_ack_still_enforces_full_quiet_window(monkeypatch) -> None:
    monkeypatch.setattr(controller_module.time, "monotonic", lambda: 200.0)
    client = GrantClient(write_error=ModbusTimeout("ack lost"))
    node = _grant_node(client)

    error = JDBatteryMasterDualNode._grant_charger_window(node)

    assert isinstance(error, ModbusTimeout)
    assert len(client.write_calls) == 1
    assert node._controller_quiet_until == pytest.approx(200.3)
    assert node._controller_grant_failures == 1


def test_busy_bus_does_not_send_grant(monkeypatch) -> None:
    monkeypatch.setattr(controller_module.time, "monotonic", lambda: 300.0)
    client = GrantClient(idle=False)
    node = _grant_node(client)

    error = JDBatteryMasterDualNode._grant_charger_window(node)

    assert error is not None
    assert client.write_calls == []
    assert node._controller_quiet_until == pytest.approx(300.05)


def test_failure_threshold_publishes_offline_instead_of_fresh_cache() -> None:
    publish_online = Mock()
    publish_offline = Mock()
    node = SimpleNamespace(
        _last_good_snapshot=MasterSnapshot(52.0, -1.0, 70.0, 1 << 11),
        _last_good_time=9.9,
        _consecutive_failures=3,
        _offline_after_failures=3,
        _hold_on_read_fail_sec=0.6,
        _is_online=True,
        _publish_from_snapshot=publish_online,
        _publish_offline=publish_offline,
        get_logger=lambda: SimpleNamespace(warn=Mock()),
    )

    JDBatteryMasterDualNode._controller_publish_last_or_offline(node, 10.0)

    publish_online.assert_not_called()
    publish_offline.assert_called_once_with()
    assert node._is_online is False


class SecondaryClient:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)

    def read_holding_registers(self, **kwargs):
        del kwargs
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _secondary_node(outcomes: list[object]) -> SimpleNamespace:
    return SimpleNamespace(
        _last_master_soc=80.0,
        _client=SecondaryClient(outcomes),
        _state_start_register=114,
        _state_register_count=5,
        _address4_absence_confirmations=3,
        _secondary_absence_timeouts=0,
        _pack_capacities=lambda: None,
        _decode_snapshot=lambda values: MasterSnapshot(
            values[0] * 0.01,
            0.0,
            float(values[2]),
            values[4],
        ),
        _snapshot_looks_like_battery=lambda snapshot: snapshot.voltage >= 5.0,
        _update_pack_summary=Mock(),
    )


def test_address4_requires_three_clean_timeouts_before_single_pack() -> None:
    node = _secondary_node(
        [ModbusTimeout("no response") for _ in range(3)]
    )

    for _ in range(2):
        JDBatteryMasterDualNode._read_secondary_pack_topology(node)
        node._update_pack_summary.assert_not_called()

    JDBatteryMasterDualNode._read_secondary_pack_topology(node)

    node._update_pack_summary.assert_called_once()
    assert node._update_pack_summary.call_args.args[0].pack_count == 1


def test_address4_invalid_response_never_becomes_single_pack() -> None:
    node = _secondary_node([ModbusInvalidResponse("bad crc")])
    node._secondary_absence_timeouts = 2

    with pytest.raises(ModbusInvalidResponse):
        JDBatteryMasterDualNode._read_secondary_pack_topology(node)

    node._update_pack_summary.assert_not_called()
    assert node._secondary_absence_timeouts == 0


def test_valid_address4_response_confirms_dual_pack_candidate() -> None:
    node = _secondary_node([[5200, 0, 60, 100, 0]])

    JDBatteryMasterDualNode._read_secondary_pack_topology(node)

    node._update_pack_summary.assert_called_once()
    summary = node._update_pack_summary.call_args.args[0]
    assert summary.pack_count == 2
    assert summary.pack_socs == (80.0, 60.0)
