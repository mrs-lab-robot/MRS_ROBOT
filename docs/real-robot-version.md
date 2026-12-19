# 真机、导航与语音集成版本（2026-12-19）

本文记录当前真机使用的最终集成基线。三个仓库均使用各自 `main` 分支，
保留独立 Git 历史：

| 组件 | 仓库位置 | 分支 | 源码基线提交 | 远程仓库 |
| --- | --- | --- | --- | --- |
| 本体控制、GUI、动作服务与 VR | `.` | `main` | `58c3c70`（本文件所在文档提交在其后） | `mrs-lab-robot/MRS_ROBOT` |
| 导航栈与导航服务 | `MRS_ROBOT_NAV/` | `main` | `30805ae` | `mrs-lab-robot/MRS_ROBOT_NAV` |
| 独立语音应用 | `MRS_ROBOT_voice/` | `main` | `4ee40ad` | `mrs-lab-robot/MRS_ROBOT_voice` |

`MRS_ROBOT_NAV/` 与 `MRS_ROBOT_voice/` 是独立仓库，不随主仓克隆，也不随
主仓提交；需要分别获取对应分支/提交。主仓 `MRS_VR/` 中其他人的未提交改动
不属于本基线，未纳入本次提交。

## 当前功能范围

### 主仓 GUI 与整机控制

- **整机控制**：一键启动/停止 `integrated_robot_bringup.launch.py`，支持
  CAN、电机状态、电量监控、VR 遥操作与组合启动。
- **整机与导航联动**：只点击“启动整机控制”只启动整机，不启动导航；点击
  “启动导航”会检查整机是否已启动，未启动时以导航兼容模式一并启动
  （`cmd_vel_topic:=/rtabmap/cmd_vel_final enable_odom_tf:=false`），已启动时
  复用现有整机控制；由导航自动带起的整机在停止导航时一并停止。
- **导航卡片**：启动/停止导航栈与导航服务；导览站点等待讲解播报结束再前往
  下一站，支持暂停/继续、到站确认与失败跳站；停止后显示“导航已结束”；
  支持人工设置初始位姿。
- **语音卡片**：显示语音进程状态；GUI 自己启动时显示“运行中”，外部已启动的
  语音显示“运行中（外部启动）”，停止按钮可停止外部语音；导航不会自动启动
  语音。
- **关闭清理**：关闭 GUI 时同步停止导航栈、导航服务、RViz 和残留子进程。

### 导航仓 `MRS_ROBOT_NAV`

- 当前主地图：`map_cli_03`（`maps/map_cli_03/`，2D 占据栅格 + 3D 激光点云
  `map_cli_03_lidar_cloud.ply`；`map_cli_03.db` 为本地数据库，不入库）。
- 默认启动自动全局雷达重定位：多帧 2D 距离场搜索 + 射线可见性/净空约束，
  在存在 3D 地图点云时对 2D 候选做 3D 最近邻重排与局部细化；高置信候选等待
  RTAB-Map 就绪后发布 `/initialpose` 先验。
- 导航服务 `openflex_nav_service`：Unix socket HTTP JSON，支持
  `/status`、`/places`、`/goto`、`/cancel`、`/pause`、`/resume`、
  `/relocalize`；扫描验证综合端点匹配、射线遮挡与机器人中心净空，
  自动启动阈值 0.70、人工初始位姿阈值 0.55。
- 整机兼容模式：主仓整机 bringup 持有控制器并发布 `odom -> base_link`，
  导航 launch 使用 `start_base:=false`，避免两个 `ros2_control_node` 冲突。
- 已验证：连续重启导航在起点和门口自动定位到当前实际位置；门口重启后
  RTAB-Map 定位到 `(-2.187, -1.347, -1.625)`，距地点表门口约 0.05 m / 3°。

### 语音仓 `MRS_ROBOT_voice`

- 本地 Qwen3-ASR-0.6B（Whisper 回退）、KWS + ASR 混合唤醒、Ollama
  `qwen3:4b-instruct`、Edge TTS「晓晓」（Piper 离线回退）。
- 导航工具：`go_to`、`nav_status`、`nav_pause`、`nav_resume`、`nav_cancel`；
  到达播报由后台监听导航完成，不依赖用户再次询问。
- 任务编排 `run_task`：支持“导航到点 + 动作/头部手势”多步任务；执行前预检
  导航、定位、地点和动作 bridge，不自动启动整机控制；到达后先做位置/朝向
  确认再执行动作。
- 短句回复按语境轮换扩展，不再固定追加“我明白了”；任务到达播报更完整。
- 所有本体动作统一走主仓 `openflex_action_bridge`；语音不导入 ROS。

## 验证状态

已完成的验证：

- 导航服务单元测试 11 项通过（含扫描验证、暂停/继续、射线遮挡与净空）。
- 导航启动自动全局定位：起点、门口分别验证；门口连续两次全新启动均定位到
  门口，未再回到起点附近；错误杂物/原点位姿被验证拒绝。
- 任务编排实机测试“到起点后抬起左臂”：到达确认 0.04 m / 2°，动作 bridge
  返回 completed，末帧关节误差约 0.011 rad。
- 导览/任务播报确认：`speak` 等待真实播放结束后才返回，导航卡片导览在播报
  结束后再移动。
- GUI 整机与导航联动、外部语音状态显示已在现场界面确认。

仍需现场继续验证的事项：

- 完整多站点导览全流程（暂停/继续、失败跳站、连续多站）的长时间稳定性。
- 真人声学端到端验收（唤醒词、Qwen3 识别率、播报打断/双讲、TTS 时延）。
- 地图 `map_cli_03` 门口区域 2D 重影的现场精修或重新建图；当前 3D 定位可
  补偿，但 2D 端点得分在门口约 0.78–0.86。
- 导航避障、低电量处理、长时间运行、异常断连和多地图切换。

## 启动与控制入口

日常现场使用 GUI 控制页统一启动：

1. 打开 MRS 控制台 GUI（`./openflex_ws/launch_gui.sh`）。
2. 在整机控制页按需启动整机控制；直接点击“启动导航”也会自动补齐导航兼容
   模式的整机控制。
3. 需要语音时点击语音卡片“启动语音控制”；若语音已在外部启动，卡片会显示
   “运行中（外部启动）”。
4. 停止导航后由导航自动带起的整机会一并停止；语音需在语音卡片单独停止。

命令行启动顺序、接口参数与各仓库说明见：

- [导航仓 README](https://github.com/mrs-lab-robot/MRS_ROBOT_NAV/blob/main/README.md)
- [定位与初始位姿架构](https://github.com/mrs-lab-robot/MRS_ROBOT_NAV/blob/main/docs/localization.md)
- [全局定位方案与现场记录](https://github.com/mrs-lab-robot/MRS_ROBOT_NAV/blob/main/docs/global-localization-proposal.md)
- [语音仓 README](https://github.com/mrs-lab-robot/MRS_ROBOT_voice/blob/main/README.md)
- [语音导航接入](https://github.com/mrs-lab-robot/MRS_ROBOT_voice/blob/main/docs/navigation-integration.md)
- [语音任务编排器](https://github.com/mrs-lab-robot/MRS_ROBOT_voice/blob/main/docs/task-orchestrator.md)

本版本记录不等于所有硬件、语音声学和全流程场景均已完成验收。
