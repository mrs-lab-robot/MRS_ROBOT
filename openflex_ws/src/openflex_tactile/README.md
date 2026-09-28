# OpenFlex 柔电触觉

本目录统一存放 OpenFlex 平台的柔电触觉 ROS 2 接口。它不依赖 SO100/SO101，
也不包含 LeRobot fork。

- `openflex_tactile_msgs`：柔电触觉消息和校准服务。
- `openflex_tactile_driver`：串口采集、基线校准、重连、ROS 发布和诊断。

`openflex_tactile` 本身只是分组目录，不是 ROS 包；`colcon` 会递归发现两个子包。

用户界面和文档统一使用“柔电触觉”。底层第三方协议来源保留原许可证和引用信息。

## 与数据采集的边界

```text
柔电触觉硬件
  -> openflex_tactile_driver
  -> /tactile/<sensor>/frame
  -> openflex_vla follower
  -> observation.tactile.<sensor> (float32, 16 x 32, raw ADC)
  -> LeRobot 数据集
```

- 硬件串口配置：`openflex_tactile_driver/config/tactile_4pad.yaml`
- VLA 话题与数据结构配置：`openflex_vla/config/tactile/tactile_4pad.yaml`
- 桌面端入口：数据采集页的“柔电触觉”复选框

四片使用同一份 `firmware/openflex_tactile_16x32/openflex_tactile_16x32.ino`：
16×32、2,000,000 baud，帧为 `AA 55 + uint16 帧号 + 16×32 uint16 ADC`。
固件由本机 `LeFlexiTac/modify/sketch_apr17a/sketch_apr17a.ino` 复制而来；
上游 PyFlexiTac 的默认 12×32、uint8 帧固件不兼容当前驱动。
烧录前须确认控制板的 Arduino FQBN/引导程序及串口；CH340 的 USB 标识
不能区分这些控制板。使用 `arduino-cli` 对每块板分别编译、上传此草图，
不要依赖 PyFlexiTac 的默认烧录参数。

仓库只保留运行所需的这份固件、ROS 驱动/配置及已纳入的
`LICENSES/PyFlexiTac-LICENSE`（协议解析参考 PyFlexiTac）。本机
`LeFlexiTac/PyFlexiTac/`、`LeFlexiTac/lerobot_tactile/` 是上游源码副本，
`LeFlexiTac/modify/modify.py` 是未接入采集链路的实验可视化工具；
旧的 `LeFlexiTac/note/` 规划仍记录 12×32 占位设计，不应作为当前安装说明。
这些目录、其 Git 历史/测试数据/缓存以及 `openflex_ws/src/LeFlexiTac.zip`
都不纳入本项目；以本文件与两份 `tactile_4pad.yaml` 为准。

未勾选“柔电触觉”时，录制命令不会传递触觉配置，现有数据集结构保持不变。
勾选后，桌面端要求配置中所有启用的话题已经发布；录制期间任何传感器无帧、
帧无效、尺寸不符或超过最大帧龄都会中止当前采集调用，不会用全零矩阵代替。

## 当前目录

```text
openflex_tactile/
├── README.md
├── LICENSES/
│   └── PyFlexiTac-LICENSE
├── firmware/openflex_tactile_16x32/openflex_tactile_16x32.ino
├── openflex_tactile_msgs/
│   ├── msg/TactileFrame.msg
│   └── srv/CalibrateTactile.srv
└── openflex_tactile_driver/
    ├── config/tactile_4pad.yaml
    ├── launch/tactile.launch.py
    ├── openflex_tactile_driver/
    └── test/
```

## 启动示例

当前四片均已启用，按 USB 集线器物理端口固定为：

| 配置名 | 安装位置 | USB 物理端口 |
| --- | --- | --- |
| `l_l_inner` | 左手内侧靠左 | `1-4.1` |
| `l_r_inner` | 左手内侧靠右 | `1-4.2` |
| `r_l_inner` | 右手内侧靠左 | `1-4.3` |
| `r_r_inner` | 右手内侧靠右 | `1-4.4` |

驱动使用 `/dev/serial/by-path` 路径，不依赖 `/dev/ttyUSB0` 等动态编号。
请按上表安装，确认四个路径都存在后执行：

```bash
source /opt/ros/humble/setup.bash
source /home/1024201092WYH/openflex_all/openflex_ws/install/setup.bash
ros2 launch openflex_tactile_driver tactile.launch.py
```

四块硬件均使用 `2,000,000` baud、`AA 55 + uint16 帧号 + 16×32
uint16 ADC` 的串口帧格式。驱动配置与 VLA 配置中的传感器编号、话题、行数和列数必须一致。

### CH340 被 BRLTTY 占用

当前机器上的 CH340（USB `1a86:7523`）会被系统的 BRLTTY 规则识别成盲文设备，
这种情况下不会生成 `/dev/serial/by-path/...usb-0:4.[1-4]:1.0-port0`。请在确认这些 USB 设备就是触觉传感器后执行：

```bash
sudo systemctl stop brltty.service
sudo systemctl disable brltty.service
```

然后拔插传感器，确认串口出现：

```bash
ls -l /dev/serial/by-path/*usb-0:4.[1-4]:1.0-port0
```

当前登录用户还需要有串口读写权限。如果下面命令没有输出 `dialout`，请加入该组并重新登录：

```bash
id -nG | tr ' ' '\n' | grep '^dialout$'
sudo usermod -aG dialout "$USER"
```

也可以把本机 udev 规则中的 `OWNER` 改成当前登录用户名；不要沿用其他用户的所有者配置。

如果系统必须保留 BRLTTY，请改用更高优先级的本机 udev 规则，仅屏蔽该设备的
`1a86:7523`，不要全局停用 BRLTTY。
