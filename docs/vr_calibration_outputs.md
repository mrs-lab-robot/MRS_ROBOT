# VR 标定文件交付

`future/vr/model_alignment` 保留 VR 功能开发、原始图像采集及离线标定。
标定工具只读取图像、实测关节和本地文件，输出结果；不启动 WebXR、
不新增网络端口，不修改生产显示配置或实时图传。正常 WebXR 使用原有启动入口。

## 采集与求解

双目采集使用 `scripts/head-calibration.sh`，步骤见
[双目与手眼流程](head_stereo_handeye_calibration.md)；球面优化见
[沉浸式双目求解](head_immersive_calibration.md)。
手眼采集、求解、验证继续使用 `scripts/head-handeye-calibration.sh`。
本地角点窗口 `head-handeye-live-preview-54e373d.sh` 只显示原始图像和角点，
不运行网络预览服务。向导 `head-handeye-immersive-wizard-54e373d.sh`
保留文件/数据校验，完成后自动导出 YAML，不再固定 Git 提交或运行测试脚本。
旧的带版本号头部运动辅助脚本仍保留原有版本限制，采集可使用已有头部控制流程。

## 导出配置

在仓库根目录执行；会话名替换为实际采集的名称：

```bash
bash scripts/export-vr-calibration.sh \
  --stereo-session stereo-session \
  --handeye-session head-session
```

输出位于 `.runtime/head-calibration/exports/stereo-session/`：

- `head-session.yaml`：双目 K/D、R/T、矫正矩阵、图像尺寸、输出范围、逐眼手眼矩阵、验证报告及标定来源哈希。
- `maps/*.yml.gz`：匹配的映射文件；YAML 使用相对路径及 SHA256 引用。

导出会核对双目标定、映射及手眼数据来源。手眼验证不通过也可以导出候选，
但会保留失败报告；所有结果默认 `registration.enabled: false`、
`timestampClock: unverified`，文件本身不会启用遥操作或声称时钟已同步。
单位为米，角度修正为度，轴位移修正为毫米，矩阵为行优先。

## 已有 A～E 候选

原有五份数值已移至本机 `.runtime/head-calibration/profile-inputs/c8cf7f8/`，
与运行时代码分开保存。它们是不同手眼/头部几何候选，共用一套双目标定。
可重新打包：

```bash
bash scripts/export-vr-calibration.sh \
  --stereo-session openflex-20mm-03-immersive-v1 \
  --profiles-dir .runtime/head-calibration/profile-inputs/c8cf7f8
```

输出同一目录下的 `A_tsai.yaml`、`B_m3.yaml`、`C_m3r7.yaml`、`D_m3r8.yaml`、
`E_m3_subset22.yaml` 和共享映射。原有开发误差、训练样本与验证说明保留，
它们尚未完成独立验收。`offline_reference_shift_mm` 仅用于离线分析，不应用到运行时。

真实标定结果和原始图像保存在 Git 忽略的 `.runtime/`，不提交到通用代码仓库。
在同一工作目录切换到 `main` 后文件仍在；使用另一工作树或另一机器时，复制完整的
`exports/stereo-session/` 目录。

## 在 main 的正常 WebXR 中比较

本地 `main` 已接入 YAML 读取。使用原有控制台和 WebXR 启动入口，
不启动独立预览服务或增加端口。选择记录保存在本机
`.runtime/head-calibration/active-profile.json`，不修改通用配置文件。

在仓库根目录执行：

```bash
bash scripts/select-vr-calibration.sh --list
bash scripts/select-vr-calibration.sh A
```

首次启用时，在控制台停止并重新启动头部图传；启动头部相机与实测关节反馈，
随后刷新头显中的正常 WebXR 页面，进入沉浸模式。
头部画面设置中应显示方案 A 和“图传映射已匹配”。
若图传未启动或仍是旧映射，会提示重启，不显示标定虚拟双臂。

比较下一组时执行：

```bash
bash scripts/select-vr-calibration.sh B
```

然后刷新头显页面，依次选择 C、D、E。这五组共用同一双目标定映射，
组间切换不需要重启头部图传；更换双目标定会话时需要重启。
也可以将字母替换为导出 YAML 的路径。
选择文件不会自动移动本体、启动控制台或重启图传。

每组使用相同头部与手臂姿态、相同显示缩放，待本体静止后比较左右眼中的轮廓、
腕部与指尖重合情况，并在多个静止姿态重复。虚拟双臂使用当前完整实测关节反馈；
反馈不完整、过期或图像过期时隐藏。
目前曝光与关节时钟仍未验证，因此该模式用于静态视觉比较，不能据此确认运动中的同步精度。
方案标签不会代表已经通过独立验收。它只改变视频映射与模型显示，遥操作控制仍走原有流程。

恢复默认显示：

```bash
bash scripts/select-vr-calibration.sh off
```

随后重启头部图传并刷新 WebXR 页面。
