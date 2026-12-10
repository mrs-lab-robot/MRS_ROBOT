# OpenArmX JD Battery Monitor (RViz Overlay)

English | [中文](./README-CN.md)

---

This package reads JD battery BMS data via RS485/Modbus and displays a graphical battery level overlay in the top-right corner of the RViz 3D viewport.

The production path follows JD RS485 protocol V1.9. It detects single/dual-pack mode
from registers `#206~#208` and gives the charger a 300 ms silent window on every cycle.
When both pack capacities are configured, SOC is capacity-weighted; otherwise the
average is only appropriate for equal-capacity packs.

## 1. Hardware Connection

### 1.1 Wiring and Interface (2+6)

Based on JD battery documentation and field validation, common communication pins:

- `pin3`: `485A` (typically orange)
- `pin5`: `485B` (typically gray)
- `pin4`: Discharge identification (typically yellow)
- `pin6`: Charge identification (typically white)

Power lines are typically red and black (P+/P-).

### 1.2 USB-to-485 Connection
- Battery `485A` -> Converter `A/+`
- Battery `485B` -> Converter `B/-`
- Converter USB plugs into the host, serial port is usually `/dev/ttyUSB0`

### 1.3 Parallel Pack Communication Key Points
- After two batteries are connected in parallel via a 3-in-1 harness, the BMS typically reports only "one SOC result under the current strategy."
- The discharge identification wire (yellow) must be shorted to `P+` per specification in parallel/discharge communication scenarios; otherwise communication may fail or data may not be reported.

## 2. Software Architecture

### 2.1 Data Pipeline
1. `serial_modbus_rtu.py`: Low-level Modbus RTU client
2. `jd_battery_master_dual_node.py`: Reads registers and publishes `/battery_state`
3. `openarmx_battery_overlay_display`: RViz Display plugin, shows battery icon and percentage
4. RViz config `auto_pack_overlay.rviz`: Fixed overlay in top-right corner

### 2.2 Key Registers (Protocol 1 - RS485)
- `#114`: Total voltage, unit `0.01V`
- `#115`: Total current, `S16`, unit `0.01A` (positive=charging, negative=discharging)
- `#116`: SOC, unit `%` (single-pack or fallback value)
- `#118`: BMS system status (bit10=charging, bit11=discharging, bit12=charger connected)
- `#206`: SOC master pack, unit `%`
- `#207`: SOC slave pack, unit `%`
- `#208`: work mode, `0` single pack, `1` dual pack

### 2.3 Current SOC Display Logic (Production Version)
- In single-pack mode (`#208=0`), use `#206` (fallback `#116`)
- In dual-pack mode (`#208=1`), combine `#206` and `#207`; configured capacities are used as weights
- Registers `#206~#208` are the V1.9 topology source; address-4 probing is an opt-in legacy fallback
- If communication failures reach threshold: publishes offline status, RViz overlay auto-hides (`Hide When Offline=true`)
- Pack-count changes require two consecutive valid observations to avoid transient topology flicker

## 3. Running

### 3.1 Build
```bash
source /opt/ros/humble/setup.bash
cd /path/to/MRS_ROBOT/openflex_ws
colcon build --symlink-install --packages-select openarmx_battery_monitor
```

### 3.2 Launch (Recommended)
```bash
source /opt/ros/humble/setup.bash
source /path/to/MRS_ROBOT/openflex_ws/install/setup.bash
pkill -f jd_battery_master_dual_node || true
pkill -f "ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py" || true
ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py start_rviz:=true
```

The default `bus_mode:=controller` follows the JD controller arbitration cycle on the
shared vehicle bus. It waits for an existing transaction to finish, reads one register
block, sends the exact `03 10 FE 33 00 01 02 01 2C A5 71` 300 ms grant, then performs no
serial I/O during that 300 ms. Use `bus_mode:=passive` only for a read-only diagnostic
listener, or `bus_mode:=active` on an isolated BMS bus with no other master.

Controller mode disables active serial-port discovery by default. Use a stable udev alias
or `/dev/serial/by-id/...` for `serial_port` so unrelated serial devices are never probed.

### 3.3 View Topic Data Only
```bash
source /opt/ros/humble/setup.bash
source /path/to/MRS_ROBOT/openflex_ws/install/setup.bash
ros2 topic echo /battery_state --once
```

## 4. Parameters (auto_pack_overlay.launch.py)

Core parameters:
- `serial_port`: Default `/dev/ttyACM0`
- `baudrate`: Default `19200`
- `master_slave_id`: Default `3`
- `poll_hz`: Default `6.0`
- `timeout_sec`: Default and minimum `0.5`
- `read_retries`: Default `1`
- `offline_after_failures`: Default `3`
- `hold_on_read_fail_sec`: Default `0.6`
- `bus_mode`: Default `controller`
- `controller_charger_window_ms`: Default `300`
- `controller_transaction_timeout_sec`: Default and minimum `0.5`
- `controller_frame_gap_sec`: Default `0.012`, minimum `0.010`
- `pack_register_poll_cycles`: Default `5`
- `pack_change_confirmations`: Default `2`
- `address4_fallback_enabled`: Default `true`; enabled after standard topology registers are unavailable
- `address4_absence_confirmations`: Default `3`; only consecutive clean timeouts imply absence
- `master_pack_capacity_ah`, `secondary_pack_capacity_ah`: Default `0`; both must be set for weighted SOC
- `auto_discover_serial_port`: Default `false` for shared-bus safety

Notes:
- These parameters are tuned for stability to suppress occasional serial jitter in the field.
- If the environment is clean, `poll_hz` can be increased further.

## 5. RViz Display Details

Plugin type: `openarmx_battery_overlay_display/BatteryOverlayDisplay`

Key behaviors:
- Overlay is attached to the RViz render viewport, unaffected by dock panel width changes
- Percentage text is drawn inside the battery icon
- Color levels:
  - `>=21%` green
  - `11%-20%` orange
  - `0%-10%` red
- `Use Message Location=false` (no business labels displayed)
- `Hide When Offline=true` (auto-hide when offline)

## 6. Troubleshooting

### 6.1 Battery connected but shows offline
1. Check if `A/B` wires are reversed
2. Check serial port number (`ls -l /dev/ttyUSB*`)
3. Check baud rate is `19200 8N1`
4. Check that the discharge identification wire (yellow) is shorted to `P+` as required

### 6.2 Display flickering
1. Confirm only one node instance is running (avoid multiple processes publishing `/battery_state`)
2. Keep current default timeout/retry parameters; do not over-tune them

## 7. Version Notes

This version targets:
- Single display slot
- Direct SOC pass-through display (#116)
- No label inference
- Controller-arbitrated single/dual-pack and charger use case
