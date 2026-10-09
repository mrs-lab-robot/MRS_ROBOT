# 构建问题修复记录

## 问题1: stb链接错误
链接失败，报错：`undefined reference to stbi_*` 系列函数

**原因**：
- `conformance_framework_pbr` 和 `conformance_framework_tinygltf` 库使用了 stb_image 函数
- 但这两个库的 CMakeLists.txt 只包含了 stb 头文件，没有链接 stb 库

**解决方案**：
在以下两个 CMakeLists.txt 中添加 stb 库链接：

1. `/Samples/3rdParty/khronos/openxr/OpenXR-CTS/src/conformance/framework/pbr/CMakeLists.txt`
   - `target_link_libraries` 添加 `stb`

2. `/Samples/3rdParty/khronos/openxr/OpenXR-CTS/src/conformance/framework/CMakeLists.txt`
   - 为 `conformance_framework_tinygltf` 添加 `target_link_libraries(conformance_framework_tinygltf PUBLIC stb)`

**结果**：✅ 构建成功

---

## 问题2: D8编译器API Level警告

**警告信息**：
```
An API level of 32 is not supported by this compiler.
Please use an API level of 31 or earlier
```

**原因**：
- AGP版本：7.0.3（较旧）
- 配置：`compileSdk 32`, `targetSdk 32`
- AGP 7.0.3 的 D8 编译器不完全支持 API 32

**解决方案**：
降级API到31（Android 12）

**修改文件**：`project/android/build.gradle`
- `compileSdk 32` → `compileSdk 31`
- `targetSdk 32` → `targetSdk 31`

**影响**：
- API 31 vs 32 差异极小（仅Android 12L部分特性）
- 不影响PICO设备运行
- 消除D8警告

**结果**：✅ 构建成功，无警告
