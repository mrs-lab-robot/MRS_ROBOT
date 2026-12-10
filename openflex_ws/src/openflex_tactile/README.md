# OpenFlex 柔电触觉：PyFlexiTac 链路

四块传感器采用本地 PyFlexiTac 样本的固件模板和 Python 核心。
基线建立扩展为预热、稳定性检查和总超时；归一化公式保持样本原样。
真机将模板的波特率参数设为1 Mbps：2 Mbps实测存在短帧，1 Mbps四板短时帧边界验证通过。
每块采集 **12×32**，对应默认 MUX 通道 **0–11**。

## 数据流程

```text
10位ADC → 右移2位 → uint8
→ AA55 + 384字节矩阵（无板端帧号，真机配置1 Mbps）
→ PyFlexiTac FlexiTacSensor
→ 丢弃100个完整原始帧进行预热
→ 收集30帧：前15帧和后15帧分别逐点取中位数
→ 两组中位数逐点差值的绝对值最大值 <= 3 ADC
    不通过：重新收集30帧；预热和所有候选批次合计最多10秒
→ 通过后，全部30帧逐点中位数作为基线B
→ signal = clip(raw - B - 25, 0, 100)
→ peak = max(signal)
→ scale = peak + 1e-6（peak >= 25），否则30
→ normalized = clip(signal / scale, 0, 1)，float32
→ 按当前方向，用同一位置映射重排raw和normalized（尺寸和数值类型不变）
→ ROS TactileFrame：raw + normalized + 主机序号、时间戳及方向/确认/锁定状态
    ├─ GUI：normalized，viridis固定色条[0,1]
    └─ LeRobot：同时保存raw和normalized
```

ROS实时链路使用样本的`read_latest()`取得最新完整帧；不增加时间平滑或动态基线。`seq`来自Python读取计数；时间戳来自主机，
不能当作板端采样时间或用于证明硬件无丢帧。
`openflex_tactile_driver/sensor.py`仅在标定及其读取时限上扩展PyFlexiTac样本；
串口格式、实时读取和归一化公式不变。MIT许可位于
`openflex_tactile_driver/LICENSE.PyFlexiTac`。

## 基线建立

启动、重连和手动标定均先预热，再采集候选批次。预热按解析到的完整原始矩阵计数，
不使用ROS发布次数或主机seq；本轮不检测原始ADC绝对上限。四路独立执行和计时。
每次标定先清除排队旧帧，100帧预热只执行一次，稳定性失败只重采候选批次。

每个传感器的驱动配置：`warmup_frames: 100`、`init_frames: 30`、
`baseline_stability_adc: 3.0`、`calibration_timeout_s: 10.0`。
总时限包含预热、候选采集和所有稳定性重试，不在重试时重置。
现有标定服务仍允许指定样本数（至少2）；默认30帧按前后各15帧比较。

超时不覆盖已有基线。首次标定失败后保持`valid=false`，等待通过`/tactile/calibrate`
明确重新请求；不会因为基线未建立而隐式重复标定。手动标定超时后恢复旧基线采集，
`status_message`保留失败提示，诊断级别为WARN，并通过驱动/GUI进程日志警告。
串口读超时或断开仍走原有通信错误和重连流程，和数据不稳定的标定超时分开。
停止驱动可中断标定，不提交候选基线。成功时才一次性替换正式基线。
标定时仍须保持触觉面无接触；稳定性检查不能识别持续不变的按压。

## 配置与存储

- 驱动配置：`openflex_tactile_driver/config/tactile_4pad.yaml`
- 采集配置：`../openflex_vla/config/tactile/tactile_4pad.yaml`，版本2，`representation: pyflexitac`
- 固件：`firmware/openflex_tactile_12x32/openflex_tactile_12x32.ino`

每个传感器的两列数据：

| 特征 | 类型 | 形状 |
| --- | --- | --- |
| `observation.tactile.<id>.raw` | uint8，0–255 | 12×32 |
| `observation.tactile.<id>.normalized` | float32，0–1 | 12×32 |

两列取自同一ROS帧。数据集`meta/tactile.json`记录字段和尺寸。
Parquet中的raw实际存储为uint8；当前LeRobot默认Torch读取器会将整数列表转换成int64张量，
不会改变文件的uint8存储或数值。使用时可按特征声明转回uint8。
旧的单列raw ADC数据集结构不适用于此版本；新录制应创建新数据集。

## 烧录与启动

使用Arduino CLI为实际Nano/ATmega328P引导程序编译，逐块通过配置中指定的稳定串口上传并校验。
每块均使用同一份12×32固件。烧录前停止占用串口的触觉驱动，保持引导程序、熔丝和EEPROM不变。

```bash
arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328 firmware/openflex_tactile_12x32
ros2 launch openflex_tactile_driver tactile.launch.py
```

GUI“传感启动→柔电触觉”可选择各板串口并启用显示。
GUI只消费驱动归一化结果，不重复减基线或按每帧raw峰值上色。
四块板的传感器ID、串口映射、ROS话题、尺寸必须与采集配置一致。

## 四路方向调整与录制

每路两个胶囊开关：上下翻转反转行，左右翻转反转列；默认均关闭。
原串口选择控件移除，串口继续由驱动配置中的稳定路径确定。
内部基线和归一化仍按硬件坐标处理，驱动在发布前同时重排两个矩阵，GUI不重复翻转。
GUI边预览边调整，开关以驱动确认和实际帧方向为准；旧方向缓存不会覆盖新方向图像。

点击“确认”后固定当前方向并重新标定所有已启用板；全部成功后才保存方向。
失败不覆盖上次保存配置，当前预览保留并禁止录制。重启默认加载上次保存方向，未改方向不必重复确认。
配置默认位于`~/.config/openflex/tactile_orientation.yaml`，遵循`XDG_CONFIG_HOME`；
也可通过`OPENFLEX_TACTILE_ORIENTATION_CONFIG`指定机器配置文件。GUI和独立驱动共用该配置。

`/tactile/control`使用`openflex_tactile_msgs/srv/TactileControl`，操作为`set`、`confirm`、
`lock`、`unlock`。方向设置按一条请求同时更新，确认异步等待基线结果；录制锁由录制进程持有。
录制期间驱动拒绝方向、确认和基线修改，GUI锁定八个开关、确认与停止触觉按钮。
正常结束和录制启动失败均释放锁；进程被强制杀死时可能保留锁，确认录制已停止后重启驱动恢复。

LeRobot开始录制时获取驱动锁并读取实际方向，保存到`meta/tactile.json`的`orientation`字段。
续录必须具有完整且一致的方向元数据；旧数据集缺少方向元数据时拒绝直接续录。
录制期间逐帧检查方向、确认、锁所有者和连接会话；发生变化立即报错停止，避免混入不同朝向。
文件中的raw仍是uint8，但矩阵顺序采用已确认的输出方向；normalized同方向、同帧。
本功能不修改单片机固件、扫描顺序或串口协议，也不建立传感器到本体的三维TF。
