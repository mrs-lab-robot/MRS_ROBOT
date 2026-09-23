#!/usr/bin/env python3

import math
import os
import glob
import subprocess
import time
from dataclasses import dataclass
from dataclasses import replace

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import BatteryState

from openarmx_battery_monitor.battery_pack_state import decode_parallel_pack_registers
from openarmx_battery_monitor.battery_pack_state import PackSocTracker
from openarmx_battery_monitor.battery_pack_state import snapshot_is_current
from openarmx_battery_monitor.passive_modbus_rtu import ObservedRegisterRead
from openarmx_battery_monitor.passive_modbus_rtu import PassiveModbusRtuMonitor
from openarmx_battery_monitor.serial_modbus_rtu import ModbusError
from openarmx_battery_monitor.serial_modbus_rtu import ModbusTimeout
from openarmx_battery_monitor.serial_modbus_rtu import SerialModbusRtuClient
from openarmx_battery_monitor.serial_modbus_rtu import to_signed_16


def _clamp_soc(raw: int) -> float:
    return max(0.0, min(100.0, float(raw)))


def _soc_valid(raw: int) -> bool:
    return raw != 0xFFFF and 0 <= raw <= 100


def _voltage_valid(voltage: float) -> bool:
    return 5.0 <= voltage <= 120.0


@dataclass
class MasterSnapshot:
    voltage: float
    current: float
    state_soc: float
    bms_status: int


class JDBatteryMasterDualNode(Node):
    """Publish one/two parallel battery packs without starving charger traffic."""

    def __init__(self) -> None:
        super().__init__("jd_battery_master_dual_node")

        self._serial_port = str(self.declare_parameter("serial_port", "/dev/ttyUSB0").value)
        raw_port_candidates = str(
            self.declare_parameter(
                "serial_port_candidates",
                "/dev/ttyACM0,/dev/ttyUSB0,/dev/ttyACM1,/dev/ttyUSB1,"
                "/dev/ttyACM2,/dev/ttyUSB2,/dev/ttyACM3,/dev/ttyUSB3",
            ).value
        )
        self._baudrate = int(self.declare_parameter("baudrate", 19200).value)
        self._master_slave_id = int(self.declare_parameter("master_slave_id", 3).value)
        self._bus_mode = str(
            self.declare_parameter("bus_mode", "controller").value
        ).strip().lower()
        if self._bus_mode not in ("active", "passive", "controller"):
            raise ValueError("bus_mode must be 'active', 'passive' or 'controller'")
        self._poll_hz = float(self.declare_parameter("poll_hz", 6.0).value)
        # V1.9 defines 500 ms as the response timeout.
        self._timeout_sec = max(
            0.5, float(self.declare_parameter("timeout_sec", 0.5).value)
        )
        self._flush_before_write = bool(
            self.declare_parameter("flush_before_write", False).value
        )
        self._read_retries = max(0, int(self.declare_parameter("read_retries", 1).value))
        self._offline_after_failures = max(
            1, int(self.declare_parameter("offline_after_failures", 3).value)
        )
        self._hold_on_read_fail_sec = max(
            0.0, float(self.declare_parameter("hold_on_read_fail_sec", 0.6).value)
        )
        self._passive_stale_timeout_sec = max(
            1.0, float(self.declare_parameter("passive_stale_timeout_sec", 3.0).value)
        )
        self._controller_charger_window_ms = max(
            100,
            min(
                900,
                int(self.declare_parameter("controller_charger_window_ms", 300).value),
            ),
        )
        self._controller_transaction_timeout_sec = max(
            0.5,
            min(
                2.0,
                float(
                    self.declare_parameter(
                        "controller_transaction_timeout_sec", 0.5
                    ).value
                ),
            ),
        )
        self._controller_frame_gap_sec = max(
            0.010,
            float(self.declare_parameter("controller_frame_gap_sec", 0.012).value),
        )
        self._controller_reclaim_idle_sec = max(
            0.02,
            float(self.declare_parameter("controller_reclaim_idle_sec", 0.03).value),
        )
        self._controller_startup_idle_sec = max(
            0.3,
            float(self.declare_parameter("controller_startup_idle_sec", 0.35).value),
        )
        self._pack_register_poll_cycles = max(
            2, int(self.declare_parameter("pack_register_poll_cycles", 5).value)
        )
        self._pack_change_confirmations = max(
            1, int(self.declare_parameter("pack_change_confirmations", 2).value)
        )
        self._address4_fallback_enabled = bool(
            # Old V1.9-compatible BMS firmware may reject #206..#208. Enable
            # the non-invasive address-4 probe by default so pack count remains
            # automatic on those controllers; it only activates after repeated
            # invalid-address responses from the standard topology registers.
            self.declare_parameter("address4_fallback_enabled", True).value
        )
        self._address4_absence_confirmations = max(
            1,
            int(
                self.declare_parameter("address4_absence_confirmations", 3).value
            ),
        )
        self._master_pack_capacity_ah = max(
            0.0, float(self.declare_parameter("master_pack_capacity_ah", 0.0).value)
        )
        self._secondary_pack_capacity_ah = max(
            0.0,
            float(self.declare_parameter("secondary_pack_capacity_ah", 0.0).value),
        )
        self._current_neutral_deadband_a = max(
            0.0, float(self.declare_parameter("current_neutral_deadband_a", 0.1).value)
        )

        self._state_start_register = int(self.declare_parameter("state_start_register", 114).value)
        self._state_register_count = int(self.declare_parameter("state_register_count", 5).value)

        self._battery_frame_id = str(
            self.declare_parameter("battery_frame_id", "battery_link").value
        )
        self._battery_topic = str(
            self.declare_parameter("battery_topic", "/battery_state").value
        )
        # Keep overlay label empty by default.
        self._battery_location = str(self.declare_parameter("battery_location", "").value)
        self._auto_discover_serial_port = bool(
            self.declare_parameter(
                "auto_discover_serial_port", self._bus_mode != "controller"
            ).value
        )
        self._port_rescan_interval_sec = max(
            0.5, float(self.declare_parameter("port_rescan_interval_sec", 2.0).value)
        )
        self._fix_serial_permission = bool(
            self.declare_parameter("fix_serial_permission", True).value
        )

        self._serial_port_candidates = self._build_port_candidates(
            primary=self._serial_port,
            csv_list=raw_port_candidates,
        )

        self._pub = self.create_publisher(BatteryState, self._battery_topic, 10)
        client_timeout_sec = (
            min(self._timeout_sec, self._controller_transaction_timeout_sec)
            if self._bus_mode == "controller"
            else self._timeout_sec
        )
        self._client = SerialModbusRtuClient(
            port=self._serial_port,
            baudrate=self._baudrate,
            timeout_sec=client_timeout_sec,
            flush_before_write=self._flush_before_write,
        )
        self._passive_monitor = PassiveModbusRtuMonitor(
            port=self._serial_port,
            baudrate=self._baudrate,
        )

        self._consecutive_failures = 0
        self._is_online = False
        self._last_error_log_time = 0.0
        self._last_good_snapshot: MasterSnapshot | None = None
        self._last_good_time = 0.0
        self._last_port_scan_time = time.monotonic()
        self._last_permission_hint_time = 0.0
        self._last_permission_fix_time = 0.0
        self._passive_candidate_index = -1
        self._passive_port_confirmed = False
        self._controller_has_bus = False
        self._controller_quiet_until = 0.0
        self._controller_cycle = 0
        self._controller_last_grant_time = 0.0
        self._controller_grant_failures = 0
        self._pack_tracker = PackSocTracker(self._pack_change_confirmations)
        self._last_master_soc = math.nan
        self._parallel_register_failures = 0
        self._parallel_registers_available: bool | None = None
        self._fallback_topology_cycles = 0
        self._secondary_absence_timeouts = 0
        self._active_cycle = 0

        period = 0.2 if self._poll_hz <= 0.0 else 1.0 / self._poll_hz
        self.create_timer(period, self._on_timer)

        self.get_logger().info(
            f"JD master node started: port={self._serial_port}, baud={self._baudrate}, "
            f"bus_mode={self._bus_mode}, "
            f"master_slave_id={self._master_slave_id}, "
            f"state_regs=[{self._state_start_register}.."
            f"{self._state_start_register + self._state_register_count - 1}], "
            f"battery_topic={self._battery_topic}, "
            f"offline_after_failures={self._offline_after_failures}, "
            f"hold_on_read_fail_sec={self._hold_on_read_fail_sec}, "
            f"passive_stale_timeout_sec={self._passive_stale_timeout_sec}, "
            f"charger_window_ms={self._controller_charger_window_ms}, "
            f"controller_timeout_sec={self._controller_transaction_timeout_sec}, "
            f"address4_fallback_enabled={self._address4_fallback_enabled}, "
            f"auto_discover_serial_port={self._auto_discover_serial_port}, "
            f"fix_serial_permission={self._fix_serial_permission}, "
            f"port_candidates={self._serial_port_candidates}"
        )

    @staticmethod
    def _build_port_candidates(primary: str, csv_list: str) -> list[str]:
        ports: list[str] = []
        if primary:
            ports.append(primary)
        for item in csv_list.split(","):
            candidate = item.strip()
            if candidate and candidate not in ports:
                ports.append(candidate)
        for pattern in ("/dev/ttyACM*", "/dev/ttyUSB*"):
            for candidate in sorted(glob.glob(pattern)):
                if candidate not in ports:
                    ports.append(candidate)
        return ports

    def destroy_node(self) -> bool:
        self._client.close()
        self._passive_monitor.close()
        return super().destroy_node()

    def _make_client(self, port: str) -> SerialModbusRtuClient:
        return SerialModbusRtuClient(
            port=port,
            baudrate=self._baudrate,
            timeout_sec=self._timeout_sec,
            flush_before_write=self._flush_before_write,
        )

    def _decode_snapshot(self, state_values: list[int]) -> MasterSnapshot:
        if len(state_values) < 5:
            raise RuntimeError(f"State register response too short: len={len(state_values)}")

        voltage = state_values[0] * 0.01
        current = to_signed_16(state_values[1]) * 0.01
        state_soc = _clamp_soc(state_values[2]) if _soc_valid(state_values[2]) else math.nan
        bms_status = state_values[4]

        return MasterSnapshot(
            voltage=voltage,
            current=current,
            state_soc=state_soc,
            bms_status=bms_status,
        )

    def _snapshot_looks_like_battery(self, snap: MasterSnapshot) -> bool:
        return _voltage_valid(snap.voltage) and math.isfinite(snap.state_soc)

    def _read_snapshot_with_client(self, client: SerialModbusRtuClient) -> MasterSnapshot:
        state_values = self._read_registers_with_client(
            client,
            self._master_slave_id,
            self._state_start_register,
            self._state_register_count,
        )
        snap = self._decode_snapshot(state_values)
        if not self._snapshot_looks_like_battery(snap):
            raise RuntimeError(
                f"Unexpected battery registers: voltage={snap.voltage:.2f}, soc={snap.state_soc}"
            )
        return snap

    def _log_permission_hint(self, port: str) -> None:
        now = time.monotonic()
        if now - self._last_permission_hint_time < 5.0:
            return
        self.get_logger().warn(
            f"No permission to open {port}."
        )
        self._last_permission_hint_time = now

    def _try_fix_serial_permission(self, port: str) -> bool:
        if not self._fix_serial_permission:
            return False
        now = time.monotonic()
        if now - self._last_permission_fix_time < 5.0:
            return False
        self._last_permission_fix_time = now
        self.get_logger().warn(
            f"Trying to grant temporary permission for {port}. "
            "If sudo asks for a password, enter it in this terminal."
        )
        try:
            result = subprocess.run(
                ["sudo", "chmod", "a+rw", port],
                check=False,
                timeout=30.0,
            )
        except subprocess.TimeoutExpired:
            self.get_logger().warn(f"Permission fix timed out for {port}")
            return False
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warn(f"Permission fix failed for {port}: {exc}")
            return False
        if result.returncode != 0:
            self.get_logger().warn(
                f"Permission fix failed for {port}: sudo exit={result.returncode}"
            )
            return False
        self.get_logger().info(f"Temporary serial permission granted for {port}")
        return True

    def _refresh_serial_port_candidates(self) -> None:
        self._serial_port_candidates = self._build_port_candidates(
            primary=self._serial_port,
            csv_list=",".join(self._serial_port_candidates),
        )

    def _switch_to_available_port(self) -> None:
        if not self._auto_discover_serial_port:
            return
        now = time.monotonic()
        if now - self._last_port_scan_time < self._port_rescan_interval_sec:
            return
        self._last_port_scan_time = now
        self._refresh_serial_port_candidates()
        active_port = self._client.port
        for candidate in self._serial_port_candidates:
            if not os.path.exists(candidate):
                continue
            probe = self._make_client(candidate)
            try:
                snap = self._read_snapshot_with_client(probe)
            except PermissionError:
                self._log_permission_hint(candidate)
                probe.close()
                if not self._try_fix_serial_permission(candidate):
                    continue
                probe = self._make_client(candidate)
                try:
                    snap = self._read_snapshot_with_client(probe)
                except Exception:
                    continue
            except Exception:
                continue
            finally:
                probe.close()
            if candidate != active_port:
                self.get_logger().warn(
                    f"Battery serial port selected: {active_port} -> {candidate} "
                    f"(voltage={snap.voltage:.2f}V, soc={snap.state_soc:.0f}%)"
                )
                self._client.set_port(candidate)
                self._serial_port = candidate
            return

    def _switch_passive_port(self, force: bool = False) -> None:
        if not self._auto_discover_serial_port:
            return
        if self._passive_port_confirmed and os.path.exists(self._passive_monitor.port):
            return
        now = time.monotonic()
        if not force and now - self._last_port_scan_time < self._port_rescan_interval_sec:
            return
        self._last_port_scan_time = now
        self._refresh_serial_port_candidates()
        available = [port for port in self._serial_port_candidates if os.path.exists(port)]
        if not available:
            return

        current = self._passive_monitor.port
        try:
            current_index = available.index(current)
        except ValueError:
            current_index = self._passive_candidate_index
        next_index = (current_index + 1) % len(available)
        candidate = available[next_index]
        self._passive_candidate_index = next_index
        if candidate != current:
            self._passive_monitor.set_port(candidate)
            self._serial_port = candidate
            self._passive_port_confirmed = False
            self.get_logger().info(f"Passive battery listener selected serial port: {candidate}")

    def _read_registers_with_client(
        self,
        client: SerialModbusRtuClient,
        slave_id: int,
        start_addr: int,
        register_count: int,
    ) -> list[int]:
        last_exc: Exception | None = None
        attempts = 1 + self._read_retries
        for attempt in range(attempts):
            try:
                return client.read_holding_registers(
                    slave_id=slave_id,
                    start_addr=start_addr,
                    register_count=register_count,
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.03)
                    continue
                break
        raise last_exc if last_exc is not None else RuntimeError("Unknown read error")

    def _read_registers(self, slave_id: int, start_addr: int, register_count: int) -> list[int]:
        return self._read_registers_with_client(
            self._client,
            slave_id,
            start_addr,
            register_count,
        )

    def _read_master_snapshot(self) -> MasterSnapshot:
        state_values = self._read_registers(
            self._master_slave_id,
            self._state_start_register,
            self._state_register_count,
        )
        snap = self._decode_snapshot(state_values)
        if not self._snapshot_looks_like_battery(snap):
            raise RuntimeError(
                f"Unexpected battery registers: voltage={snap.voltage:.2f}, soc={snap.state_soc}"
            )
        return snap

    def _read_master_snapshot_once(self) -> MasterSnapshot:
        state_values = self._client.read_holding_registers(
            slave_id=self._master_slave_id,
            start_addr=self._state_start_register,
            register_count=self._state_register_count,
            strict_timeout=True,
        )
        snap = self._decode_snapshot(state_values)
        if not self._snapshot_looks_like_battery(snap):
            raise RuntimeError(
                f"Unexpected battery registers: voltage={snap.voltage:.2f}, "
                f"soc={snap.state_soc}"
            )
        self._last_master_soc = snap.state_soc
        return snap

    def _aggregate_snapshot(self, snap: MasterSnapshot) -> MasterSnapshot:
        combined_soc = self._pack_tracker.combined_soc(snap.state_soc)
        return replace(snap, state_soc=combined_soc)

    def _pack_capacities(self) -> tuple[float, float] | None:
        if self._master_pack_capacity_ah <= 0.0:
            return None
        if self._secondary_pack_capacity_ah <= 0.0:
            return None
        return (self._master_pack_capacity_ah, self._secondary_pack_capacity_ah)

    def _read_pack_topology(self) -> None:
        values = self._client.read_holding_registers(
            slave_id=self._master_slave_id,
            start_addr=206,
            register_count=3,
            strict_timeout=True,
        )
        fallback_soc = (
            self._last_master_soc
            if math.isfinite(self._last_master_soc)
            else math.nan
        )
        summary = decode_parallel_pack_registers(
            values,
            fallback_soc,
            capacities=self._pack_capacities(),
        )
        if summary is None:
            raise RuntimeError(
                "Invalid parallel-pack registers: "
                f"master_soc={values[0]}, slave_soc={values[1]}, work_mode={values[2]}"
            )
        self._parallel_registers_available = True
        self._parallel_register_failures = 0
        self._update_pack_summary(summary)

    def _read_secondary_pack_topology(self) -> None:
        if not math.isfinite(self._last_master_soc):
            raise RuntimeError("Primary battery SOC is not available for fallback detection")

        try:
            values = self._client.read_holding_registers(
                slave_id=4,
                start_addr=self._state_start_register,
                register_count=self._state_register_count,
                strict_timeout=True,
            )
            secondary = self._decode_snapshot(values)
            if not self._snapshot_looks_like_battery(secondary):
                raise RuntimeError(
                    f"Unexpected secondary battery registers: voltage={secondary.voltage:.2f}, "
                    f"soc={secondary.state_soc}"
                )
            summary = decode_parallel_pack_registers(
                [round(self._last_master_soc), round(secondary.state_soc), 1],
                self._last_master_soc,
                capacities=self._pack_capacities(),
            )
            self._secondary_absence_timeouts = 0
        except ModbusTimeout:
            self._secondary_absence_timeouts += 1
            if self._secondary_absence_timeouts < self._address4_absence_confirmations:
                return
            summary = decode_parallel_pack_registers(
                [round(self._last_master_soc), 0xFFFF, 0],
                self._last_master_soc,
            )
            if summary is not None:
                self._update_pack_summary(summary)
            return
        except Exception:
            self._secondary_absence_timeouts = 0
            raise

        if summary is not None:
            self._update_pack_summary(summary)

    def _update_pack_summary(self, summary) -> None:
        changed = self._pack_tracker.update(summary)
        if changed:
            soc_text = ", ".join(f"{value:.0f}%" for value in summary.pack_socs)
            self.get_logger().info(
                f"Battery pack count confirmed: {summary.pack_count}, "
                f"pack_soc=[{soc_text}], combined_soc={summary.combined_soc:.1f}%"
            )
        if self._last_good_snapshot is not None:
            self._last_good_snapshot = self._aggregate_snapshot(self._last_good_snapshot)

    @staticmethod
    def _status_bit(value: int, bit: int) -> bool:
        if value == 0xFFFF:
            return False
        return ((value >> bit) & 0x1) == 1

    def _power_status(self, snap: MasterSnapshot) -> int:
        fully_charged = self._status_bit(snap.bms_status, 8)
        charging = self._status_bit(snap.bms_status, 10)
        discharging = self._status_bit(snap.bms_status, 11)
        charger_connected = self._status_bit(snap.bms_status, 12)
        if fully_charged and not charging and not discharging:
            return BatteryState.POWER_SUPPLY_STATUS_FULL
        if charging and not discharging:
            return BatteryState.POWER_SUPPLY_STATUS_CHARGING
        if charger_connected and not discharging:
            return BatteryState.POWER_SUPPLY_STATUS_CHARGING
        if discharging and not charging:
            return BatteryState.POWER_SUPPLY_STATUS_DISCHARGING
        if snap.current >= self._current_neutral_deadband_a:
            return BatteryState.POWER_SUPPLY_STATUS_CHARGING
        if snap.current <= -self._current_neutral_deadband_a:
            return BatteryState.POWER_SUPPLY_STATUS_DISCHARGING
        return BatteryState.POWER_SUPPLY_STATUS_NOT_CHARGING

    def _publish_online(self, snap: MasterSnapshot) -> None:
        msg = BatteryState()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = self._battery_frame_id
        msg.location = self._battery_location
        msg.serial_number = ""
        msg.voltage = snap.voltage
        msg.current = snap.current
        msg.percentage = snap.state_soc / 100.0
        msg.charge = math.nan
        msg.capacity = math.nan
        msg.design_capacity = math.nan
        msg.present = True
        msg.power_supply_status = self._power_status(snap)
        msg.power_supply_health = BatteryState.POWER_SUPPLY_HEALTH_GOOD
        msg.power_supply_technology = BatteryState.POWER_SUPPLY_TECHNOLOGY_LION
        self._pub.publish(msg)

    def _publish_offline(self) -> None:
        msg = BatteryState()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = self._battery_frame_id
        msg.location = ""
        msg.serial_number = ""
        msg.voltage = math.nan
        msg.current = math.nan
        msg.percentage = math.nan
        msg.charge = math.nan
        msg.capacity = math.nan
        msg.design_capacity = math.nan
        msg.present = False
        msg.power_supply_status = BatteryState.POWER_SUPPLY_STATUS_UNKNOWN
        msg.power_supply_health = BatteryState.POWER_SUPPLY_HEALTH_UNKNOWN
        msg.power_supply_technology = BatteryState.POWER_SUPPLY_TECHNOLOGY_UNKNOWN
        self._pub.publish(msg)

    def _publish_from_snapshot(self, snap: MasterSnapshot) -> None:
        if math.isfinite(snap.state_soc):
            self._publish_online(snap)
            return
        self._publish_offline()

    def _on_active_timer(self) -> None:
        now = time.monotonic()
        snapshot: MasterSnapshot | None = None
        read_exc: Exception | None = None

        try:
            snapshot = self._read_master_snapshot()
        except Exception as exc:  # noqa: BLE001
            read_exc = exc

        if snapshot is not None:
            if not self._is_online:
                self.get_logger().info("Master battery link recovered.")
            self._is_online = True
            self._consecutive_failures = 0
            self._last_master_soc = snapshot.state_soc
            topology_cycle = self._active_cycle % self._pack_register_poll_cycles == 1
            self._active_cycle += 1
            if topology_cycle:
                try:
                    idle = self._client.wait_for_bus_idle(
                        idle_sec=self._controller_frame_gap_sec,
                        max_wait_sec=max(0.05, self._controller_frame_gap_sec * 4.0),
                    )
                    if not idle:
                        raise ModbusError("Bus remained busy before topology query")
                    self._read_pack_topology()
                except Exception as exc:  # noqa: BLE001
                    if now - self._last_error_log_time >= 3.0:
                        self.get_logger().warn(f"Battery topology read failed: {exc}")
                        self._last_error_log_time = now
            snapshot = self._aggregate_snapshot(snapshot)
            self._last_good_snapshot = snapshot
            self._last_good_time = now
            self._publish_from_snapshot(snapshot)
            return

        self._consecutive_failures += 1
        self._client.close()
        self._switch_to_available_port()

        age = now - self._last_good_time if self._last_good_snapshot is not None else math.inf
        if snapshot_is_current(
            has_snapshot=self._last_good_snapshot is not None,
            age_sec=age,
            consecutive_failures=self._consecutive_failures,
            offline_after_failures=self._offline_after_failures,
            max_age_sec=self._hold_on_read_fail_sec,
        ):
            self._publish_from_snapshot(self._last_good_snapshot)
            return

        if self._consecutive_failures >= self._offline_after_failures:
            if self._is_online:
                self.get_logger().warn("Master battery link offline, waiting reconnect...")
            self._is_online = False
            self._publish_offline()

        if now - self._last_error_log_time >= 3.0:
            self.get_logger().warn(
                f"Battery read failed: consecutive_failures={self._consecutive_failures}, "
                f"error={read_exc if read_exc is not None else 'unknown'}"
            )
            self._last_error_log_time = now

    def _controller_publish_last_or_offline(self, now: float) -> None:
        age = now - self._last_good_time if self._last_good_snapshot is not None else math.inf
        if snapshot_is_current(
            has_snapshot=self._last_good_snapshot is not None,
            age_sec=age,
            consecutive_failures=self._consecutive_failures,
            offline_after_failures=self._offline_after_failures,
            max_age_sec=max(self._hold_on_read_fail_sec, 2.0),
        ):
            self._publish_from_snapshot(self._last_good_snapshot)
            return
        if self._is_online:
            self.get_logger().warn("Controller battery data is stale, waiting reconnect...")
        self._is_online = False
        self._publish_offline()

    def _controller_wait_for_startup_idle(self, now: float) -> bool:
        try:
            idle = self._client.wait_for_bus_idle(
                idle_sec=self._controller_startup_idle_sec,
                max_wait_sec=self._controller_startup_idle_sec + 0.15,
            )
        except PermissionError:
            self._log_permission_hint(self._client.port)
            self._client.close()
            self._try_fix_serial_permission(self._client.port)
            self._controller_publish_last_or_offline(now)
            return False
        except Exception as exc:  # noqa: BLE001
            self._client.close()
            if now - self._last_error_log_time >= 3.0:
                self.get_logger().warn(f"Waiting for controller bus ownership failed: {exc}")
                self._last_error_log_time = now
            self._controller_publish_last_or_offline(now)
            return False

        if not idle:
            self._controller_publish_last_or_offline(now)
            return False
        self._controller_has_bus = True
        self.get_logger().info(
            "Controller bus mode active; charger arbitration window is enabled."
        )
        return True

    def _grant_charger_window(self) -> Exception | None:
        error: Exception | None = None
        grant_sent = False
        try:
            idle = self._client.wait_for_bus_idle(
                idle_sec=self._controller_frame_gap_sec,
                max_wait_sec=max(0.05, self._controller_frame_gap_sec * 4.0),
            )
            if not idle:
                raise ModbusError("Bus remained busy before charger arbitration grant")
            grant_sent = True
            self._client.write_multiple_registers(
                slave_id=self._master_slave_id,
                start_addr=0xFE33,
                values=[self._controller_charger_window_ms],
                strict_timeout=True,
            )
            self._controller_last_grant_time = time.monotonic()
            if self._controller_grant_failures > 0:
                self.get_logger().info("Charger arbitration grant recovered.")
            self._controller_grant_failures = 0
        except Exception as exc:  # noqa: BLE001
            error = exc
            self._controller_grant_failures += 1
        finally:
            # The BMS may have received the write even if its acknowledgement was lost.
            # Staying silent is therefore mandatory on both success and timeout.
            quiet_sec = (
                self._controller_charger_window_ms / 1000.0 if grant_sent else 0.05
            )
            self._controller_quiet_until = time.monotonic() + quiet_sec
        return error

    def _on_controller_timer(self) -> None:
        now = time.monotonic()
        if now < self._controller_quiet_until:
            self._controller_publish_last_or_offline(now)
            return

        if not self._controller_has_bus and not self._controller_wait_for_startup_idle(now):
            return

        try:
            bus_idle = self._client.wait_for_bus_idle(
                idle_sec=self._controller_reclaim_idle_sec,
                max_wait_sec=0.2,
            )
        except Exception as exc:  # noqa: BLE001
            bus_idle = False
            if now - self._last_error_log_time >= 3.0:
                self.get_logger().warn(f"Controller bus-idle check failed: {exc}")
                self._last_error_log_time = now
        if not bus_idle:
            # A charger frame is still in progress. Defer instead of colliding with it.
            self._controller_quiet_until = time.monotonic() + 0.05
            self._controller_publish_last_or_offline(now)
            return

        query_error: Exception | None = None
        topology_cycle = self._controller_cycle % self._pack_register_poll_cycles == 1
        secondary_cycle = False
        if (
            topology_cycle
            and self._address4_fallback_enabled
            and self._parallel_registers_available is False
        ):
            self._fallback_topology_cycles += 1
            # Periodically retry the standard registers so a transient failure recovers.
            secondary_cycle = self._fallback_topology_cycles % 5 != 0
        elif topology_cycle:
            self._fallback_topology_cycles = 0
        queried_state = not topology_cycle
        try:
            if queried_state:
                snapshot = self._read_master_snapshot_once()
                snapshot = self._aggregate_snapshot(snapshot)
                if not self._is_online:
                    self.get_logger().info("Controller battery link recovered.")
                self._is_online = True
                self._consecutive_failures = 0
                self._last_good_snapshot = snapshot
                self._last_good_time = time.monotonic()
            elif secondary_cycle:
                self._read_secondary_pack_topology()
            else:
                self._read_pack_topology()
        except Exception as exc:  # noqa: BLE001
            query_error = exc
            if queried_state:
                self._consecutive_failures += 1
            elif not secondary_cycle:
                self._parallel_register_failures += 1
                if self._parallel_register_failures >= 2:
                    if self._parallel_registers_available is not False:
                        action = (
                            "using address-4 compatibility fallback"
                            if self._address4_fallback_enabled
                            else "retaining the last confirmed topology"
                        )
                        self.get_logger().warn(
                            f"Parallel-pack registers unavailable; {action}."
                        )
                    self._parallel_registers_available = False

        grant_error = self._grant_charger_window()
        self._controller_cycle += 1

        if self._consecutive_failures >= self._offline_after_failures:
            if self._is_online:
                self.get_logger().warn("Controller battery link offline, waiting reconnect...")
            self._is_online = False

        self._controller_publish_last_or_offline(time.monotonic())

        if query_error is not None and now - self._last_error_log_time >= 3.0:
            self.get_logger().warn(f"Controller battery query failed: {query_error}")
            self._last_error_log_time = now
        if grant_error is not None and now - self._last_error_log_time >= 3.0:
            self.get_logger().warn(
                f"Charger arbitration grant failed: {grant_error}; "
                f"failures={self._controller_grant_failures}"
            )
            self._last_error_log_time = now

        if self._controller_grant_failures >= self._offline_after_failures:
            self._client.close()
            self._controller_has_bus = False

    def _observation_snapshot(
        self, observation: ObservedRegisterRead
    ) -> MasterSnapshot | None:
        if observation.slave_id != self._master_slave_id:
            return None
        state_end = self._state_start_register + self._state_register_count
        observed_end = observation.start_addr + len(observation.values)
        if observation.start_addr > self._state_start_register or observed_end < state_end:
            return None
        offset = self._state_start_register - observation.start_addr
        values = observation.values[offset:offset + self._state_register_count]
        snap = self._decode_snapshot(values)
        return snap if self._snapshot_looks_like_battery(snap) else None

    def _observe_pack_topology(self, observation: ObservedRegisterRead) -> None:
        if observation.slave_id != self._master_slave_id:
            return
        topology_end = 209
        observed_end = observation.start_addr + len(observation.values)
        if observation.start_addr > 206 or observed_end < topology_end:
            return
        offset = 206 - observation.start_addr
        values = observation.values[offset:offset + 3]
        fallback_soc = self._last_master_soc
        summary = decode_parallel_pack_registers(
            values,
            fallback_soc,
            capacities=self._pack_capacities(),
        )
        if summary is not None:
            self._update_pack_summary(summary)

    def _on_passive_timer(self) -> None:
        now = time.monotonic()
        snapshot: MasterSnapshot | None = None
        read_exc: Exception | None = None
        try:
            for observation in self._passive_monitor.read_observations():
                self._observe_pack_topology(observation)
                candidate = self._observation_snapshot(observation)
                if candidate is not None:
                    snapshot = candidate
        except PermissionError:
            port = self._passive_monitor.port
            self._log_permission_hint(port)
            self._passive_monitor.close()
            if self._try_fix_serial_permission(port):
                try:
                    for observation in self._passive_monitor.read_observations():
                        self._observe_pack_topology(observation)
                        candidate = self._observation_snapshot(observation)
                        if candidate is not None:
                            snapshot = candidate
                except Exception as exc:  # noqa: BLE001
                    read_exc = exc
                    self._passive_monitor.close()
            else:
                read_exc = PermissionError(f"Cannot open {port}")
        except Exception as exc:  # noqa: BLE001
            read_exc = exc
            self._passive_monitor.close()
            if not os.path.exists(self._passive_monitor.port):
                self._passive_port_confirmed = False

        if snapshot is not None:
            self._last_master_soc = snapshot.state_soc
            snapshot = self._aggregate_snapshot(snapshot)
            if not self._is_online:
                self.get_logger().info("Passive battery data recovered.")
            self._is_online = True
            self._passive_port_confirmed = True
            self._last_good_snapshot = snapshot
            self._last_good_time = now
            self._publish_from_snapshot(snapshot)
            return

        age = now - self._last_good_time if self._last_good_snapshot is not None else math.inf
        if self._last_good_snapshot is not None and age <= self._passive_stale_timeout_sec:
            self._publish_from_snapshot(self._last_good_snapshot)
            return

        if self._is_online:
            self.get_logger().warn("Passive battery data is stale, waiting for BMS traffic...")
        self._is_online = False
        self._publish_offline()
        self._switch_passive_port()
        if read_exc is not None and now - self._last_error_log_time >= 3.0:
            self.get_logger().warn(f"Passive battery listener failed: {read_exc}")
            self._last_error_log_time = now

    def _on_timer(self) -> None:
        if self._bus_mode == "passive":
            self._on_passive_timer()
            return
        if self._bus_mode == "controller":
            self._on_controller_timer()
            return
        self._on_active_timer()


def main(args=None) -> None:
    rclpy.init(args=args)
    node = JDBatteryMasterDualNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        try:
            node.destroy_node()
        except Exception:  # noqa: BLE001
            pass
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
