# PICO Enterprise SDK 集成指南

## ⚠️ 当前状态

✅ **代码已编译通过**，但使用的是 **stub 占位符类**
❌ **二维码扫描功能不可用**，需要真正的 PICO SDK

---

## 修复内容总结

### 1. 修改了 `build.gradle`
**文件**: `/home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/project/android/build.gradle`

**添加了 PICO Maven 仓库**:
```gradle
repositories {
    google()
    mavenCentral()
    maven { url 'https://sdk.picovr.com/repository/maven-public/' }
}
```

### 2. 恢复了 `QRCodeHelper.java`
**文件**: `/home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/java/com/pxr/nativesdk/BasicDemoAim/QRCodeHelper.java`

- ✅ 使用 PICO 官方 `PXR_Enterprise.ScanQRCode()` API
- ✅ 不会退出 VR Session（与 ZXing 不同）
- ✅ 原生 VR 扫码体验

### 3. 创建了临时 stub 类
**文件**: `/home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/java/com/picoxr/client/PXR_Enterprise.java`

- ⚠️ 这只是占位符，让代码能编译通过
- ❌ 不提供真实扫码功能
- 🔄 下载真正的 SDK 后需要删除此文件

---

## 如何获取真正的 PICO Enterprise SDK

### 方法 1：从 PICO 开发者网站下载（推荐）

#### 步骤 1：访问开发者网站
```
https://developer-global.pico-interactive.com/
或
https://developer-cn.picovr.com/（中国）
```

#### 步骤 2：注册/登录账号
- 使用企业邮箱注册
- 申请开发者权限

#### 步骤 3：下载 SDK
1. 进入 **SDK 下载** 页面
2. 选择设备型号（如 PICO 4 Enterprise）
3. 下载 **Platform Services SDK** 或 **Enterprise SDK**
4. SDK 包中包含:
   - `pico-platform-sdk-x.x.x.aar`
   - 或 `picoxr-enterprise-x.x.x.aar`

#### 步骤 4：集成到项目

**方案 A：使用本地 AAR 文件**
```bash
# 复制下载的 AAR 文件到项目
cp ~/Downloads/pico-platform-sdk-3.1.8.aar \
   /home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/project/android/libs/pico-enterprise-sdk.aar

# 删除 stub 文件
rm /home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/java/com/picoxr/client/PXR_Enterprise.java

# 修改 build.gradle，解除注释
# implementation files('libs/pico-enterprise-sdk.aar')

# 重新编译
cd /home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/project/android
./gradlew assembleDebug
```

**方案 B：使用 Maven 依赖（如果 PICO 提供了）**
```gradle
// 在 build.gradle 的 dependencies 中
implementation 'com.picoxr.sdk:platform-sdk:3.1.8'
```

---

## 验证 SDK 是否正确集成

### 1. 编译成功
```bash
cd /home/openarmx/vr_ws/OpenXR_Native_SDK/Samples/samples/basicdemo/project/android
./gradlew assembleDebug
```

### 2. 查看日志（安装后）
```bash
adb logcat | grep -E "PXR_Enterprise|QRCodeHelper"
```

**成功的日志**：
```
✓ PXR_Enterprise service bound successfully
✓ PXR_Enterprise.ScanQRCode called
✓ QR Code scanned successfully: {...}
```

**失败的日志（使用 stub）**：
```
⚠️ 使用的是 STUB 版本，请下载真正的 PICO SDK
⚠️ STUB: 模拟绑定失败
```

---

## 为什么使用 PICO 官方 SDK？

| 特性 | ZXing 库 | PICO Enterprise SDK |
|------|----------|---------------------|
| VR Session | ❌ 会中断（启动新Activity） | ✅ 不中断（VR内弹窗） |
| 用户体验 | ❌ 跳出 VR，显示2D界面 | ✅ VR 原生扫码体验 |
| 性能 | 🟡 中等 | ✅ 优化过 |
| 稳定性 | 🟡 可能崩溃 | ✅ 官方支持 |
| 设备兼容 | 🟡 通用但未优化 | ✅ PICO 设备专用优化 |

---

## 常见问题

### Q1: 我没有企业版 PICO 设备怎么办？
**A**: PXR_Enterprise API 只在企业版设备上可用。如果是消费者版：
- 考虑使用 ZXing（会退出VR）
- 或使用手动输入 IP 的方式

### Q2: 下载的 SDK 文件名不一样怎么办？
**A**: 重命名为 `pico-enterprise-sdk.aar` 或修改 build.gradle 中的文件名：
```gradle
implementation files('libs/你的文件名.aar')
```

### Q3: 编译提示找不到 PXR_Enterprise？
**A**: 检查：
1. ✅ AAR 文件是否在 `libs/` 目录
2. ✅ build.gradle 是否解除了注释
3. ✅ 是否删除了 stub 文件
4. 🔄 运行 `./gradlew clean` 后重新编译

### Q4: 运行时提示 "Service not available"？
**A**:
1. 确认设备是企业版
2. 检查系统服务是否启用
3. 查看设备是否需要激活企业功能

---

## 项目文件清单

### 核心文件
- ✅ `BasicDemo.cpp` - C++ 主逻辑（已完成）
- ✅ `QRCodeHelper.java` - Java 扫码辅助类（使用 PXR_Enterprise）
- ✅ `NativeBridge.java` - JNI 桥接（已完成）
- ✅ `MainActivity.java` - Android 主 Activity（已完成）

### 配置文件
- ✅ `build.gradle` - 已添加 PICO Maven 仓库
- ✅ `AndroidManifest.xml` - 权限配置（已完成）

### 临时文件（下载 SDK 后需删除）
- ⚠️ `java/com/picoxr/client/PXR_Enterprise.java` - Stub 类

---

## 完整工作流程

### 开发阶段（当前）
```
C++ 创建信号文件
    ↓
Java 轮询检测
    ↓
调用 PXR_Enterprise.ScanQRCode() [STUB - 失败]
    ↓
返回错误到 C++
```

### 集成真实 SDK 后
```
C++ 创建信号文件
    ↓
Java 轮询检测
    ↓
调用 PXR_Enterprise.ScanQRCode() [真实 API]
    ↓
VR 内弹出扫码界面 ✨
    ↓
扫描成功 → 返回二维码数据到 C++
    ↓
C++ 解析 JSON → 保存配对信息 → 连接 ROS PC
```

---

## 技术支持

### PICO 官方文档
- 开发者文档: https://developer-global.pico-interactive.com/docs
- SDK 下载: https://developer-global.pico-interactive.com/sdk
- API 参考: https://developer-global.pico-interactive.com/reference

### 联系方式
- 官方论坛: https://forum.picoxr.com/
- 技术支持邮箱: devsupport@picoxr.com

---

## 总结

✅ **已完成**：
- 代码结构完整
- 编译通过
- 使用 PICO 官方 API（stub）

🔲 **待完成**：
- 下载真正的 PICO Enterprise SDK
- 替换 stub 类
- 在真实设备上测试

📝 **下一步**：
1. 从 PICO 开发者网站下载 SDK
2. 复制 AAR 文件到 `libs/` 目录
3. 删除 stub 文件
4. 修改 build.gradle 解除注释
5. 重新编译并安装到设备
6. 测试扫码功能
