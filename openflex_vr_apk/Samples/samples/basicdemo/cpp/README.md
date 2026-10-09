# BasicDemo - OpenXR VR Controller Demo

OpenXR 示例项目，用于通过 UDP 将 VR 手柄数据发送到 ROS。

## 功能概览（当前版本）
- UDP 发送控制器姿态与输入（`updateControllers()` → `SendHandSample()`）  
  - 普通夹爪模式使用 AIM 位姿，灵巧手模式使用 GRIP 位姿；两种模式可在 VR 主面板切换  
  - Grip 按下后发送相对位姿，松开时发送 `RELEASE`；按键、扳机和摇杆独立发送
- VR 内 IP 配置窗口（`BuildIpWindow()` / `AddGuiPlane()`）  
  - 数字键盘输入，IPv4 校验，通过 `ros_ip.txt` 持久化，`InitUdpSender()` 即时重建 UDP
- 运行倍率控制（`updateControllers()`）  
  - 启动倍率 0.1，右手 A 键边沿切换 0.1 ↔ 1.0，GUI 实时显示
- Passthrough 透视（`CustomizedPreRenderFrame()` / `CustomizedExtensionAndFeaturesInit()`）  
  - Session 聚焦后启用 XR_FB_passthrough 扩展，强制 Alpha Blend
- GUI 显示  
  - 主窗口展示倍率、IP 配置入口；日志与统计在代码中保留，便于调试

## 文件说明

- `BasicDemo.cpp` - 主程序源码
- `TodoList.md` - 版本演进文档，详细说明各版本功能差异
- `BasicDemo3换主机遇到的problem.md` - 问题记录文档
- `.gitignore` - Git 忽略文件配置
- `README.md` - 本文档

## UDP 报文格式

```
hand px py pz qx qy qz qw trigger grip A B X Y rate timestamp
```

当前控制器位姿报文使用 `HAND LEFT/RIGHT ...`，模式切换使用：

```text
CFG POSE_MODE 0|1 timestamp
```

其中 `0` 为普通夹爪/AIM，`1` 为灵巧手/GRIP。

### 字段说明
- `hand`: 手柄标识（L=左手，R=右手）
- `px py pz`: AIM 姿态位置坐标（米）
- `qx qy qz qw`: 四元数旋转
- `trigger`: 扳机值 [0.0, 1.0]
- `grip`: 握把值 [0.0, 1.0]
- `A B X Y`: 按键状态（0/1）
- `rate`: 运行倍率（0.1 或 1.0）
- `timestamp`: 纳秒级时间戳

## 使用说明

### 配置 ROS IP
1. 在 VR 头显中启动应用
2. 点击主窗口的 "Reconfigure ROS IP" 按钮
3. 使用数字键盘输入目标 IP 地址
4. 点击 "Confirm" 确认保存

### 控制运行倍率
- 按右手柄的 **A 键**切换倍率
- 10% 模式：慢速运动（精细控制）
- 100% 模式：全速运动（正常控制）

## 版本信息

当前版本特性：可配置 IP、倍率切换、Passthrough、触发/握把联动发送、配置持久化。历史版本（基础版）仅固定 IP、无倍率，可参考 `BasicDemo4已实现功能.md` 获取演进记录。

## 开发环境

- OpenXR SDK
- C++17 或更高版本
- Meta Quest 设备（支持 Passthrough 扩展）

## 依赖项

- OpenXR Runtime
- XR_FB_PASSTHROUGH_EXTENSION（Meta Quest Passthrough 扩展）
- UDP Socket（Linux/Android）

## 编译说明

请参考上级目录的编译配置文件进行构建。

## 许可证

请遵循 OpenXR SDK 的许可协议。

## 贡献

如有问题或建议，请参考项目文档或联系开发团队。
