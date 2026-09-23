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

未勾选“柔电触觉”时，录制命令不会传递触觉配置，现有数据集结构保持不变。
勾选后，桌面端要求配置中所有启用的话题已经发布；录制期间任何传感器无帧、
帧无效、尺寸不符或超过最大帧龄都会中止当前采集调用，不会用全零矩阵代替。

## 当前目录

```text
openflex_tactile/
├── README.md
├── LICENSES/
│   └── PyFlexiTac-LICENSE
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

当前已按机器上的 udev 规则启用左夹爪内侧传感器
`/dev/openflex/left_inner`。增加其余触觉片时，再把对应配置设为
`enabled: true`，然后执行：

```bash
source /opt/ros/humble/setup.bash
source /home/1024201092WYH/openflex_all/openflex_ws/install/setup.bash
ros2 launch openflex_tactile_driver tactile.launch.py
```

当前左夹爪内侧硬件使用 `2,000,000` baud、`AA 55 + uint16 帧号 + 16x32
uint16 ADC` 的串口帧格式。驱动配置与 VLA 配置中的传感器编号、话题、行数和列数必须一致。

### CH340 被 BRLTTY 占用

当前机器上的 CH340（USB `1a86:7523`）会被系统的 BRLTTY 规则识别成盲文设备，
这种情况下不会生成 `/dev/openflex/left_inner`。请在确认该 USB 设备就是触觉传感器后执行：

```bash
sudo systemctl stop brltty.service
sudo systemctl disable brltty.service
```

然后拔插传感器，确认串口出现：

```bash
ls -l /dev/openflex/left_inner
```

当前登录用户还需要有串口读写权限。如果下面命令没有输出 `dialout`，请加入该组并重新登录：

```bash
id -nG | tr ' ' '\n' | grep '^dialout$'
sudo usermod -aG dialout "$USER"
```

也可以把本机 udev 规则中的 `OWNER` 改成当前登录用户名；不要沿用其他用户的所有者配置。

如果系统必须保留 BRLTTY，请改用更高优先级的本机 udev 规则，仅屏蔽该设备的
`1a86:7523`，不要全局停用 BRLTTY。
