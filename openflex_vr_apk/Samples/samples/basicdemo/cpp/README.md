# BasicDemo C++ 示例

BasicDemo 是 Android/OpenXR 手柄示例。原生代码通过 UDP 向 ROS PC 发送手柄与输入数据，也可以从该主机接收视频流。Android Activity 和构建配置分别位于同级的 `java/` 与 `project/android/` 目录。

## ROS PC 地址配置

应用启动时优先使用外部应用数据目录 `ros_ip.txt` 中有效的 IPv4 地址；没有有效的保存地址时，使用 `assets/video_config.json` 的 `ros_host`。示例默认值为 `192.0.2.1`（RFC 5737 TEST-NET-1 文档专用、不可路由地址），不能作为实际 ROS PC 目标地址。

首次使用前，请将 `ros_host` 替换为 ROS PC 可达的 IPv4 地址，或启动应用后使用 **Reconfigure ROS IP**。应用内数字键盘会校验并保存地址；之后启动时，有效的已保存地址仍优先于 asset 配置。

## 首次使用与网络协议

1. 确保头显能够通过当前网络访问 ROS PC。
2. 按上文配置 ROS PC 地址。手柄数据发送器的目标 UDP 端口为 `5100`，请相应配置 ROS 端接收器和防火墙。
3. 按照 [PICO SDK 配置指南](../PICO_SDK_%E9%9B%86%E6%88%90%E6%8C%87%E5%8D%97.md) 的前置条件与命令构建并安装 Android 示例。启动后确认界面显示的 ROS PC IP，并在接收端检查数据报。

发送端使用以空格分隔的文本 UDP 数据报。主位姿数据格式为：

```text
LEFT|RIGHT px py pz qx qy qz qw trigger grip joystick_x joystick_y rate timestamp
```

当前源码还会发送以 `HAND`、`RELEASE`、`BTN`、`JOY`、`TRIG` 和 `CFG` 开头的控制数据报。ROS 端接收器需要实现与当前示例版本相匹配的协议；UDP 本身不提供送达确认。

## 构建前置条件与限制

将 `PICO_SDK_ROOT` 设置为同时包含 `Samples/` 和 `OpenXR/` 的目录（在本仓库中为 `openflex_vr_apk/`）。Android 工程位于 `${PICO_SDK_ROOT}/Samples/samples/basicdemo/project/android`，其中包含 Gradle 7.6 wrapper，使用 Android Gradle Plugin 7.0.3，且 Gradle 依赖项列表为空。工程配置的 Android 工具链版本为 API 31、Build Tools 34.0.0、NDK 26.1.10909125 和 CMake 3.22.1；兼容的 JDK 与 Android SDK 需要在本机另行安装。

```bash
cd "${PICO_SDK_ROOT}/Samples/samples/basicdemo/project/android"
./gradlew assembleDebug
```

Gradle 配置的 APK 名称为 `OpenFlex.apk`。本文未验证 Android 构建、ROS 集成或头显运行；这些仍需在目标开发环境中确认。
