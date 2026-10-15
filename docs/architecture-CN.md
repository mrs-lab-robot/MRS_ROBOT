# 项目架构

本图概览本仓库的 ROS 2/实体机器人软件结构，以及需要单独获取的仿真仓库 `MRS_ROBOT_sim/`；后者不是本仓库子模块，不会随本仓库克隆。

机器 profile 的位置、字段、变量展开和网络要求见[配置指南](configuration.md)；项目入口与依赖边界见[仓库 README](../README.md)。

## 真机仓库：MRS_ROBOT/

```text
MRS_ROBOT/
├── openflex_ws/src/
│   ├── openflex_integrated/                  上层：整机集成 + GUI + Manager
│   │   ├── openflex_gui/openflex_gui/        PySide6 控制中心
│   │   │   ├── main_window.py                控制台装配、模式切换、任务协调
│   │   │   ├── pages/                        控制/传感器/采集/数据/训练/推理/电机/部署
│   │   │   ├── arena_control_panel.py        Arena 仿真与 VR 采集控制面板
│   │   │   ├── arena_runtime.py              Arena Kit 与 ROS 桥进程管理
│   │   │   └── simulation_tasks.py           仿真及配套进程启停与日志管理
│   │   ├── openflex_manager/                 控制器、电机管理、硬件状态工具
│   │   ├── openarmx_integrated_description/  底盘 / 升降 / 双臂整机描述
│   │   └── openarmx_integrated_bringup/      真机整机 + VR 控制启动
│   ├── openflex_armx/                        双臂、夹爪描述与驱动
│   ├── openflex_chassis/                     底盘驱动 / 定位 / 建图 / 导航
│   ├── openflex_head/                        头部执行器与传感器
│   ├── openflex_lift_slide/                  升降机构描述、驱动与控制
│   ├── openflex_tactile/                     触觉传感器驱动与消息
│   ├── openflex_vr_bridge/                   VR 控制器接入 + ROS 指令桥接
│   └── openflex_vla/                         LeRobot 主从端、数据采集与 VLA 接口
│       ├── lerobot_robot_openflex_follower_ros2/  从端：真机接口、相机与触觉观测
│       ├── lerobot_teleoperator_openflex_leader_ros2/  主端遥操作接口
│       ├── openarmx_lerobot/                 相机转发 + VLA/VR ROS 启动配置
│       ├── lerobot_scripts/                  数据采集 / 回放 / 训练 / 推理入口
│       └── config/                           相机、触觉、观测/动作格式配置
├── openflex_drivers/                         真机驱动安装包 + 硬件配置
├── openflex_vr_apk/                          Quest/Pico VR 控制端应用（APK）
├── README.md                                 项目入口、依赖边界与基本使用说明
└── docs/
    ├── architecture-CN.md                    项目架构说明
    └── configuration.md                      机器 profile 配置指南
```

## 仿真仓库：MRS_ROBOT_sim/

三层单向依赖：sim_runtime → isaaclab_ext → arena_benchmark。

```text
MRS_ROBOT_sim/
│
├ sim_runtime/                                底层：仿真运行时
│ ├── assets/                                 USD权威 / environments / sensors / textures
│ ├── components/                             controllers / sensors / utils
│ ├── config/                                 运行时配置：physics / rendering / scenes / sensors
│ ├── ros2/openflex_isaac_sim/                6 个 ROS 2 包：描述 / 合同 / 控制器 / 传感器 / 桥接 / 启动
│ ├── ros2/mrs_robot_arena_bridge/            Arena ROS VR 桥接包
│ ├── scenarios/                              独立相机、雷达等复现场景
│ ├── sensors/mid360/                         MID360 仿真点云语义处理
│ └── teleoperation/                          通用遥操作 Python 包
│
├ isaaclab_ext/                               中层：Isaac Lab 扩展（mrs_robot_lab）
│ ├── src/mrs_robot_lab/                      Articulation / Action / Observation 适配
│ ├── scripts/                                关节 / 相机 / smoke / PPO 等 Isaac Lab 脚本
│ └── tests/                                  Isaac Lab 层单元测试
│
├ arena_benchmark/                            顶层：Arena Benchmark（mrs_arena）
│ ├── src/mrs_arena/                          Embodiment / Scene / Task / 评测扩展
│ ├── src/mrs_robot_arena/                    OpenFleX 机器人 Arena 实现
│ │   ├── assets/resolver.py                  权威 USD 与接口配置解析
│ │   ├── contracts.py                        动作 / 观测接口校验
│ │   ├── embodiments/                        机器人 / 动作项 / 底盘模型
│ │   ├── environments/                       环境与场景
│ │   ├── teleoperation/                      VR 协议 / 动作映射 / Kit 面板
│ │   ├── recording/                          Episode 采集 / HDF5 / LeRobot 导出
│ │   └── runners/                            键盘 / VR 遥操作运行器
│ ├── configs/                                benchmark / environments / experiments / runtime
│ ├── integrations/ros2/                      ROS VR 数据 ↔ Arena UDP 桥
│ ├── scripts/                                冒烟 / 遥操作 / 评估 / 数据导出
│ ├── tests/                                  unit / integration / acceptance
│ └── docs/                                   遥操作 / 采集 / PPO 评估文档
│
├── third_party/IsaacLab-Arena/               上游 Arena 子模块（只读、固定版本）
├── configs/versions.yaml                     全局版本锁：Isaac Sim / Lab / Arena
├── config/dependencies.repos                 ROS 第三方依赖版本
├── tools/                                    资产工具：calibrator / model_converter / data_collector
├── test/                                     历史测试：sim 单元 / ROS 集成 / 性能 / 端到端
├── tests/                                    新分层测试：migration / sim_runtime
├── reports/                                  迁移 / 运行 / 性能验证记录
└── docs/                                     架构 / 部署 / 运行 / 报告规范
```
