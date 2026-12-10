# OpenArmX 京东电池监控（RViz 叠加层）

[English](./README.md) | 中文

---

本项目用于读取京东电池 BMS 的 RS485/Modbus 数据，并在 RViz 3D 渲染区右上角显示图形化电量。

当前产品版按《RS485 通讯协议规范 V1.9》实现控制器轮询：通过 `#206~#208`
识别单包/双包，每轮给充电器保留 300 ms 总线空闲时间。已知两块电池容量时按
容量加权计算 SOC；未配置容量时仅适用于两块等容量电池，取两个 SOC 的平均值。

## 1. 硬件连接

### 1.1 线束与接口（2+6）
依据京东电池资料与现场验证，常用通信针脚如下：

- `pin3`：`485A`（常见橙色）
- `pin5`：`485B`（常见灰色）
- `pin4`：放电识别（常见黄色）
- `pin6`：充电识别（常见白色）

供电线通常是红黑两根（P+/P-）。

### 1.2 USB 转 485 连接
- 电池 `485A` -> 转换器 `A/+`
- 电池 `485B` -> 转换器 `B/-`
- 转换器 USB 插到主机，串口一般为 `/dev/ttyUSB0`

### 1.3 并包通信关键点
- 两块电池通过三合一线束并包后，BMS 对外通常只上报“当前策略下的一个 SOC 结果”。
- 放电识别线（黄色）在并包/放电通信场景下需要按规格要求短接到 `P+`，否则可能通讯异常或不上报。

## 2. 软件架构

## 2.1 数据链路
1. `passive_modbus_rtu.py`：整车共用总线的只读监听器，不发送报文
2. `serial_modbus_rtu.py`：独立直连调试使用的主动 Modbus RTU 客户端
3. `jd_battery_master_dual_node.py`：解析寄存器并发布 `/battery_state`
4. `openarmx_battery_overlay_display`：RViz Display 插件，显示电池图标和百分比
5. RViz 配置 `auto_pack_overlay.rviz`：固定渲染区右上角显示

## 2.2 主要寄存器（协议1-RS485）
- `#114`：总电压，单位 `0.01V`
- `#115`：总电流，`S16`，单位 `0.01A`（充电为正，放电为负）
- `#116`：BMS 总 SOC，单位 `%`（单包或备用值）
- `#118`：BMS 系统状态（bit10 充电、bit11 放电、bit12 充电器接入）
- `#206`：SOC 主包，单位 `%`
- `#207`：SOC 从包，单位 `%`
- `#208`：工作模式，`0` 单包，`1` 双包

## 2.3 当前 SOC 显示逻辑（产品版）
- `#208=0` 时显示主包 SOC；`#208=1` 时显示主、从包的组合 SOC
- 配置两块电池容量时按容量加权；未配置容量时按等容量平均
- `#206~#208` 是 V1.9 标准拓扑来源；地址 `0x04` 探测仅是显式开启的旧固件兼容功能
- 若通信失败达到阈值：发布离线状态，RViz 叠加层自动隐藏（`Hide When Offline=true`）
- 包数量切换需要连续两次读到相同结果，避免瞬时坏帧导致拓扑和图标闪动

## 3. 运行方式

## 3.1 编译
```bash
source /opt/ros/humble/setup.bash
cd /path/to/MRS_ROBOT/openflex_ws
colcon build --symlink-install --packages-select openarmx_battery_monitor
```

## 3.2 启动（推荐）
```bash
source /opt/ros/humble/setup.bash
source /path/to/MRS_ROBOT/openflex_ws/install/setup.bash
pkill -f jd_battery_master_dual_node || true
pkill -f "ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py" || true
ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py start_rviz:=true
```

默认 `bus_mode:=controller`，用于与中控、充电器共用同一条 RS485 总线的整机。
节点等待总线事务结束后读取一块寄存器，发送协议要求的 `FE33=300 ms`，随后严格
静默 300 ms，让充电器与 BMS 自由通信。因此节点启动、插入充电器、拔出充电器都
不会因为连续主动读取而切断充电。`passive` 仅用于只读诊断；没有其他主站的独立
BMS 总线才使用 `active`：

```bash
ros2 launch openarmx_battery_monitor auto_pack_overlay.launch.py \
  start_rviz:=true bus_mode:=active
```

控制器模式默认关闭串口主动扫描。建议把 USB-RS485 设备配置成稳定的 udev 别名或
`/dev/serial/by-id/...`，再通过 `serial_port` 指定，避免向其他串口设备发送探测帧。

## 3.3 仅看话题数据
```bash
source /opt/ros/humble/setup.bash
source /path/to/MRS_ROBOT/openflex_ws/install/setup.bash
ros2 topic echo /battery_state --once
```

## 4. 参数说明（auto_pack_overlay.launch.py）

核心参数：
- `serial_port`：默认 `/dev/ttyACM0`
- `baudrate`：默认 `19200`
- `master_slave_id`：默认 `3`
- `bus_mode`：默认 `controller`；整车共用总线必须使用该值
- `poll_hz`：默认 `6.0`
- `timeout_sec`：默认且最小 `0.5`，符合协议响应超时要求
- `read_retries`：默认 `1`
- `offline_after_failures`：默认 `3`
- `hold_on_read_fail_sec`：默认 `0.6`
- `passive_stale_timeout_sec`：默认 `3.0`
- `controller_charger_window_ms`：默认 `300`
- `controller_transaction_timeout_sec`：默认且最小 `0.5`
- `controller_frame_gap_sec`：默认 `0.012`，最小 `0.010`
- `pack_register_poll_cycles`：默认 `5`
- `pack_change_confirmations`：默认 `2`
- `address4_fallback_enabled`：默认 `true`，标准拓扑寄存器不可用时兼容旧固件
- `address4_absence_confirmations`：默认 `3`，连续纯超时才作为缺包候选
- `master_pack_capacity_ah`、`secondary_pack_capacity_ah`：默认 `0`；两者均大于 0 时按容量加权
- `auto_discover_serial_port`：默认 `false`；共享总线的控制器模式不要主动扫描

说明：
- 这组参数偏“稳定优先”，用于抑制现场偶发串口抖动。
- 若环境干净可进一步提高 `poll_hz`。

## 5. RViz 显示原理

插件类型：`openarmx_battery_overlay_display/BatteryOverlayDisplay`

关键行为：
- 叠加层挂在 RViz 渲染窗口，不受 Dock 面板宽度变化影响
- 百分比文字绘制在电池图标内部
- `BatteryState` 为充电状态或 BMS 报告充电器接入时，图标内显示闪电符号
- RViz 只订阅 `/battery_state`，`Direct Serial Read` 必须关闭
- 颜色分级：
  - `>=21%` 绿色
  - `11%~20%` 橙色
  - `0%~10%` 红色
- `Use Message Location=false`（不显示业务标签）
- `Hide When Offline=true`（离线自动隐藏）

## 6. 常见问题排查

### 6.1 明明有电池却显示离线
1. 检查 `A/B` 是否接反
2. 检查串口号（`ls -l /dev/ttyUSB*`）
3. 检查波特率是否 `19200 8N1`
4. 检查放电识别（黄线）是否按要求短接 `P+`

### 6.2 界面闪动
1. 先确认只启动了一个节点（避免多进程同时发布 `/battery_state`）
2. 保持当前默认超时/重试参数，不要过度调低

## 7. 版本说明

本版本定位：
- 单显示槽，支持自动单包/双包识别
- 双包总容量百分比显示
- 控制器轮巡与充电器 300 ms 让行窗口
