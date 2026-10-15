# PICO OpenXR 示例配置指南

本文说明本仓库当前 Android 工程的结构与构建方式，不代表已完成构建或硬件测试。

## 源码目录与 SDK 内容

将 `PICO_SDK_ROOT` 设置为包含 `Samples/` 和 `OpenXR/` 的目录。在本仓库中，该目录为 `openflex_vr_apk/`；如果将示例放入完整的外部 SDK 目录，则设置为对应 SDK 根目录。相关路径如下：

- 示例源码：`${PICO_SDK_ROOT}/Samples/samples/basicdemo/`
- Android 工程：`${PICO_SDK_ROOT}/Samples/samples/basicdemo/project/android/`
- 示例共享框架：`${PICO_SDK_ROOT}/Samples/framework/`
- 随仓库提供的 OpenXR loader 库：`${PICO_SDK_ROOT}/OpenXR/pico/loader/lib/`

仓库包含 BasicDemo C++ 源码、`MainActivity.java`、Gradle/CMake 配置、共享框架源码、OpenXR 头文件，以及预编译的 OpenXR loader `.so` 文件。JDK、Android SDK、NDK 和 CMake 工具本身需要在本机安装。当前 Android Gradle 文件没有声明依赖，Java 源码目录中只有示例 `MainActivity`；本仓库未包含 PICO Enterprise AAR、二维码辅助类或 `PXR_Enterprise` stub。

## 构建前置条件

仓库中的 wrapper 使用 Gradle 7.6，应用使用 Android Gradle Plugin 7.0.3。请安装兼容的 JDK 与 Android SDK，并提供工程配置指定的版本：

- Android platform/API 31
- Android Build Tools 34.0.0
- Android NDK 26.1.10909125
- CMake 3.22.1

Gradle 可能需要联网下载 Gradle 发行包并解析已配置的 Maven 仓库。工程目标 ABI 为 `arm64-v8a`，debug APK 配置的文件名为 `OpenFlex.apk`。

## 构建

在已设置 `PICO_SDK_ROOT` 的终端中运行：

```bash
cd "${PICO_SDK_ROOT}/Samples/samples/basicdemo/project/android"
./gradlew assembleDebug
```

Gradle 配置的 debug 输出目录为 `${PICO_SDK_ROOT}/Samples/samples/basicdemo/project/android/build/outputs/apk/debug/`。本次文档更新没有运行构建，因此 APK 是否生成及能否安装尚未验证。

## ROS 主机地址配置

示例从 `${PICO_SDK_ROOT}/Samples/samples/basicdemo/assets/video_config.json` 读取 `ros_host`。在头显上，有效的 `ros_ip.txt` 保存地址优先于该 asset 配置。仓库默认值 `192.0.2.1` 是 RFC 5737 TEST-NET-1 文档专用、不可路由地址，不能连接 ROS PC：请将其替换为 ROS PC 可达的 IPv4 地址，或在应用的 **Reconfigure ROS IP** 界面配置。通过界面保存的有效地址会在后续启动时继续优先使用。

本文不声称 Android 构建、ROS 接收端集成、PICO 设备安装或硬件行为已验证；请在预期开发环境中完成相应验证后再使用。
