import math

from openarmx_battery_monitor.battery_pack_state import decode_parallel_pack_registers
from openarmx_battery_monitor.battery_pack_state import make_pack_summary
from openarmx_battery_monitor.battery_pack_state import PackSocTracker
from openarmx_battery_monitor.battery_pack_state import snapshot_is_current
from openarmx_battery_monitor.serial_modbus_rtu import modbus_crc16


def test_single_pack_uses_master_soc():
    summary = decode_parallel_pack_registers([73, 0xFFFF, 0], fallback_soc=70.0)

    assert summary is not None
    assert summary.pack_count == 1
    assert summary.pack_socs == (73.0,)
    assert summary.combined_soc == 73.0


def test_dual_pack_soc_is_total_capacity_percentage():
    summary = decode_parallel_pack_registers([80, 60, 1], fallback_soc=50.0)

    assert summary is not None
    assert summary.pack_count == 2
    assert summary.pack_socs == (80.0, 60.0)
    assert summary.combined_soc == 70.0


def test_weighted_soc_is_used_when_per_pack_capacities_are_known():
    summary = make_pack_summary([80.0, 40.0], "test", capacities=[30.0, 10.0])

    assert summary.combined_soc == 70.0


def test_parallel_registers_use_configured_pack_capacities():
    summary = decode_parallel_pack_registers(
        [80, 40, 1],
        fallback_soc=50.0,
        capacities=[30.0, 10.0],
    )

    assert summary is not None
    assert summary.combined_soc == 70.0


def test_failure_threshold_prevents_stale_online_publication():
    assert snapshot_is_current(
        has_snapshot=True,
        age_sec=0.2,
        consecutive_failures=2,
        offline_after_failures=3,
        max_age_sec=0.6,
    )
    assert not snapshot_is_current(
        has_snapshot=True,
        age_sec=0.2,
        consecutive_failures=3,
        offline_after_failures=3,
        max_age_sec=0.6,
    )


def test_expired_snapshot_is_not_current_without_failures():
    assert not snapshot_is_current(
        has_snapshot=True,
        age_sec=2.1,
        consecutive_failures=0,
        offline_after_failures=3,
        max_age_sec=2.0,
    )


def test_pack_count_change_requires_consecutive_confirmations():
    tracker = PackSocTracker(confirmations=2)
    one_pack = make_pack_summary([70.0], "test")
    two_packs = make_pack_summary([70.0, 50.0], "test")

    assert tracker.update(one_pack) is False
    assert tracker.pack_count == 0
    assert tracker.update(one_pack) is True
    assert tracker.pack_count == 1
    assert tracker.combined_soc(math.nan) == 70.0

    assert tracker.update(two_packs) is False
    assert tracker.pack_count == 1
    assert tracker.combined_soc(math.nan) == 70.0
    assert tracker.update(two_packs) is True
    assert tracker.pack_count == 2
    assert tracker.combined_soc(math.nan) == 60.0


def test_charger_window_command_matches_protocol_example():
    payload = bytes.fromhex("03 10 FE 33 00 01 02 01 2C")
    crc = modbus_crc16(payload)
    request = payload + bytes([crc & 0xFF, (crc >> 8) & 0xFF])

    assert request.hex(" ").upper() == "03 10 FE 33 00 01 02 01 2C A5 71"
