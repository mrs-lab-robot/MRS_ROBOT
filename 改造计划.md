
# MRS_ROBOT_sim 仓库重构需求说明

## 1. 项目背景

当前仓库 `MRS_ROBOT_sim` 已经完成较完整的 Isaac Sim 机器人仿真系统，包括：

- MRS_Robot 机器人 USD 资产
- 机器人 URDF / description
- 双臂、底盘、升降、头部等机构
- RealSense、MID360、IMU 等传感器
- Isaac Sim 与 ROS2 通信
- ROS2 控制接口
- VR 遥操作
- 仿真机器人状态读取与动作控制
- 传感器发布
- 基础数据采集
- 初步 Isaac Lab-Arena 接入

版本：Isaac Sim 6.0 + Isaac Lab 3.0 + Arena release/0.3.0

当前系统本身已经能够运行，因此本次工作**不是重新搭建机器人，也不是重新制作 USD / URDF / ROS2 / VR 系统**。

本次工作的目标是：

> 在保留现有 Isaac Sim + ROS2 + VR 系统的基础上，对仓库进行职责重构，并增加清晰的 Isaac Lab 接口层和 Isaac Lab-Arena Benchmark 层。

最终需要形成：

```text
Isaac Sim Runtime
        ↓
Isaac Lab Learning Interface
        ↓
Isaac Lab-Arena Benchmark
```

三个层级清晰、单向依赖、互不重复定义。

---

# 2. 当前仓库结构

当前大致结构如下：

```text
MRS_ROBOT_sim/
├── isaac_sim_core/
│   ├── assets/robots/
│   ├── assets/environments/
│   ├── components/sensors/mid360/
│   ├── config/sensor_params/
│   └── scenarios/
│
├── ros2_pkgs/openflex_isaac_sim/
│   ├── openflex_isaac_description/
│   ├── openflex_isaac_contract/
│   ├── openflex_isaac_controllers/
│   ├── openflex_isaac_sensors/
│   ├── openflex_isaac_bridge/
│   └── openflex_isaac_bringup/
│
├── arena/
│   ├── third_party/isaaclab-arena/
│   ├── integrations/ros2/mrs_robot_arena_bridge/
│   ├── configs/runtime/versions.yaml
│   ├── src/mrs_robot_arena/
│   │   ├── assets/resolver.py
│   │   ├── contracts.py
│   │   ├── embodiments/
│   │   ├── environments/openflex_smoke.py
│   │   ├── teleoperation/
│   │   ├── recording/teleop_episode.py
│   │   └── runners/joint_teleop.py
│   ├── scripts/
│   ├── tests/unit/
│   └── docs/
│
├── config/dependencies.repos
├── tools/model_converter/
├── test/
├── reports/
└── docs/
```

当前主要问题是：

`arena/` 中同时包含：

- Arena Benchmark 逻辑
- Isaac Lab Robot Wrapper
- ROS2 Bridge
- VR teleoperation
- recorder
- keyboard teleop
- asset resolver
- robot contract

导致 Isaac Sim、Isaac Lab、Arena 三个层次边界不清晰。

---

# 3. 重构核心原则

整个重构必须遵循以下原则。

## 3.1 不重新构建机器人资产

已有：

```text
MRS_Robot.usd
URDF
mesh
material
传感器结构
ROS2接口
VR系统
```

原则上全部复用。

禁止因为接入 Isaac Lab 而：

```text
重新导入 URDF
重新制作 USD
重新建 articulation
重新制作 mesh
重新制作传感器
重新实现 ROS2
重新实现 VR
```

Isaac Lab 应直接引用已有 MRS_Robot USD。

---

## 3.2 Single Source of Truth

机器人核心定义只能存在一份。

包括：

```text
joint names
link names
frame names
sensor names
action interface
observation interface
机器人各子系统命名
```

Isaac Lab 和 Arena 不允许重新复制一套。

现有：

```text
openflex_isaac_contract
```

应作为机器人接口定义的重要来源。

如果需要，可进一步抽象为统一 contract。

例如：

```text
contracts/
├── joints.yaml
├── frames.yaml
├── actions.yaml
├── observations.yaml
└── sensors.yaml
```

但不要同时维护多份重复配置。

---

# 4. 推荐最终仓库结构

暂时保持：

> 一个 Git Repository

不要立即拆成三个独立 Git 仓库。

但是内部按照三个独立子项目组织。

最终目标：

```text
MRS_ROBOT_sim/
│
├── sim_runtime/
│
├── isaaclab_ext/
│
├── arena_benchmark/
│
├── third_party/
│
├── configs/
│
├── tools/
│
├── tests/
│
├── docs/
│
├── reports/
│
└── README.md
```

三个核心模块：

```text
sim_runtime
    ↓
isaaclab_ext
    ↓
arena_benchmark
```

注意箭头表示“上层依赖下层”。

严格禁止反向依赖。

---

# 5. 第一层：sim_runtime

## 5.1 定位

`sim_runtime` 负责：

> MRS_Robot 在 Isaac Sim 中是什么，以及机器人如何与 ROS2、VR 和传感器系统交互。

它是机器人仿真基础设施层。

这一层完全不应该知道：

```text
Arena
Benchmark
Task
Predicate
VLA Evaluation
```

---

## 5.2 推荐结构

```text
sim_runtime/
├── assets/
│   ├── robots/
│   │   └── mrs_robot/
│   │       ├── usd/
│   │       ├── meshes/
│   │       ├── materials/
│   │       └── config/
│   │
│   ├── environments/
│   ├── objects/
│   └── fixtures/
│
├── sensors/
│   ├── realsense/
│   ├── mid360/
│   └── imu/
│
├── scenarios/
│   ├── robot_test/
│   ├── sensor_test/
│   └── ros2_test/
│
├── ros2/
│   ├── openflex_isaac_description/
│   ├── openflex_isaac_contract/
│   ├── openflex_isaac_controllers/
│   ├── openflex_isaac_sensors/
│   ├── openflex_isaac_bridge/
│   └── openflex_isaac_bringup/
│
├── teleoperation/
│   ├── vr/
│   ├── keyboard/
│   └── protocol/
│
└── config/
    ├── robot/
    ├── sensors/
    └── runtime/
```

---

# 6. 第二层：isaaclab_ext

## 6.1 定位

`isaaclab_ext` 是：

> MRS_Robot 对 Isaac Lab 的适配层。

这一层不重新定义机器人本体。

它负责把已有 Isaac Sim Robot 转换为 Isaac Lab 可管理的：

```text
Articulation
Sensor
Action
Observation
Controller
Environment
Recorder
```

---

## 6.2 推荐结构

```text
isaaclab_ext/
├── pyproject.toml
├── README.md
│
├── src/
│   └── mrs_robot_lab/
│       ├── __init__.py
│       │
│       ├── assets/
│       │   ├── mrs_robot_cfg.py
│       │   └── asset_resolver.py
│       │
│       ├── sensors/
│       │   ├── head_camera_cfg.py
│       │   ├── wrist_camera_cfg.py
│       │   ├── imu_cfg.py
│       │   └── lidar_cfg.py
│       │
│       ├── actions/
│       │   ├── base_actions.py
│       │   ├── lift_actions.py
│       │   ├── arm_actions.py
│       │   ├── head_actions.py
│       │   └── gripper_actions.py
│       │
│       ├── observations/
│       │   ├── proprioception.py
│       │   ├── vision.py
│       │   └── pointcloud.py
│       │
│       ├── controllers/
│       │   ├── arm_ik.py
│       │   └── whole_body.py
│       │
│       ├── events/
│       ├── recorders/
│       ├── adapters/
│       │   └── teleop_adapter.py
│       │
│       └── environments/
│           └── smoke/
│
├── scripts/
│   ├── spawn_robot.py
│   ├── test_joint_control.py
│   ├── test_camera.py
│   ├── test_actions.py
│   └── teleop_robot.py
│
└── tests/
```

---

# 7. Isaac Lab RobotCfg 要求

必须直接引用已有机器人 USD，例如：

```python
MRS_ROBOT_CFG = ArticulationCfg(
    prim_path="{ENV_REGEX_NS}/Robot",
    spawn=sim_utils.UsdFileCfg(
        usd_path=MRS_ROBOT_USD_PATH,
    ),
    ...
)
```

其中：

```text
MRS_ROBOT_USD_PATH
```

必须解析到：

```text
sim_runtime/assets/robots/mrs_robot/...
```

禁止：

```text
isaaclab_ext/assets/mrs_robot.usd
```

中再复制一份机器人 USD。

---

# 8. Sensor 处理原则

已有 Isaac Sim Sensor 尽可能复用。

Isaac Lab 可以提供：

```text
CameraCfg
TiledCameraCfg
ImuCfg
ContactSensorCfg
RayCasterCfg
```

等 wrapper。

但不要重新创建与机器人 USD 完全重复的传感器体系。

需要明确区分：

```text
Isaac Sim Sensor
```

和：

```text
Isaac Lab Sensor Interface
```

前者是物理/仿真资产。

后者是算法访问接口。

---

# 9. VR 遥操作处理原则

VR 系统本身属于：

```text
sim_runtime/teleoperation/
```

而不是 Arena。

推荐架构：

```text
VR
 ↓
Teleoperation Protocol
 ↓
MRSRobotCommand
 ├── ROS2 Backend
 │      ↓
 │   Sim / Real Robot
 │
 └── IsaacLab Adapter
        ↓
     Isaac Lab Env
```

也就是说：

Isaac Lab 只需要实现：

```text
VR command → Isaac Lab action
```

的 adapter。

不要重写 VR 通信本身。

---

# 10. 第三层：arena_benchmark

## 10.1 定位

这一层只负责：

> 使用 Isaac Lab-Arena 构建工业任务、场景、Benchmark 和评测系统。

Arena 不负责：

```text
底层 Robot USD
ROS2 Runtime
VR通信协议
基础传感器实现
```

---

## 10.2 推荐结构

```text
arena_benchmark/
├── pyproject.toml
├── README.md
│
├── src/
│   └── mrs_arena/
│       ├── __init__.py
│       │
│       ├── embodiments/
│       │   └── mrs_robot.py
│       │
│       ├── scenes/
│       │   ├── assembly_station.py
│       │   ├── loading_station.py
│       │   ├── sorting_station.py
│       │   └── warehouse.py
│       │
│       ├── tasks/
│       │   ├── atomic/
│       │   │   ├── pick.py
│       │   │   ├── place.py
│       │   │   ├── align.py
│       │   │   ├── insert.py
│       │   │   └── press.py
│       │   │
│       │   └── composite/
│       │       ├── assembly.py
│       │       └── loading.py
│       │
│       ├── predicates/
│       │   ├── grasped.py
│       │   ├── aligned.py
│       │   ├── inserted.py
│       │   └── pressed.py
│       │
│       ├── variations/
│       │   ├── object_pose.py
│       │   ├── camera_pose.py
│       │   ├── occlusion.py
│       │   ├── lighting.py
│       │   └── distractors.py
│       │
│       ├── environments/
│       │
│       ├── benchmarks/
│       │   └── industrial/
│       │       ├── benchmark.yaml
│       │       ├── task_suite.yaml
│       │       └── variations.yaml
│       │
│       ├── policies/
│       │   └── adapters/
│       │       ├── act.py
│       │       ├── openpi.py
│       │       └── smolvla.py
│       │
│       └── evaluation/
│           ├── runner.py
│           ├── metrics.py
│           └── analysis.py
│
├── scripts/
│   ├── run_environment.py
│   ├── collect_demos.py
│   ├── evaluate_policy.py
│   └── run_benchmark.py
│
└── tests/
```

---

# 11. Arena Embodiment 原则

Arena 中：

```text
MRSRobotEmbodiment
```

不能重新定义机器人。

正确关系：

```text
sim_runtime
    ↓
MRS_Robot.usd

isaaclab_ext
    ↓
MRS_ROBOT_CFG

arena_benchmark
    ↓
MRSRobotEmbodiment
```

即：

```text
USD
 ↓
ArticulationCfg
 ↓
Embodiment
```

禁止：

```text
Embodiment
 ↓
重新定义 USD
重新定义 joint
重新定义 actuator
```

---

# 12. Scene 与 Asset 的区别

例如已有：

```text
factory.usd
workbench.usd
shelf.usd
fixture.usd
```

这些属于：

```text
sim_runtime/assets/
```

Arena Scene 只是引用它们。

例如：

```text
AssemblyStationScene
```

定义：

```text
workbench
fixture
parts
lighting
placement
```

因此：

```text
USD Asset
 ↓
Arena Scene
```

而不是再复制一个 Scene USD。

---

# 13. Task 组织原则

建议将任务分成：

```text
Atomic Task
```

和：

```text
Composite Task
```

Atomic Task：

```text
Pick
Place
Align
Insert
Press
Open
Close
```

Composite Task：

```text
Assembly
Loading
Sorting
Valve Operation
```

例如：

```text
AssemblyTask

Pick
 ↓
Align
 ↓
Insert
 ↓
Press
```

---

# 14. Predicate 设计原则

Benchmark 中 success 判断尽量使用可解释 predicate。

例如：

```text
is_grasped
is_aligned
is_inserted
is_pressed
is_object_in_region
is_contacting
```

最终支持：

```text
Episode Success
```

以及：

```text
Subtask Progress
```

例如：

```text
Grasp       success
Align       success
Insert      failed
Press       not reached
```

后续 Benchmark 需要利用这些结果进行失败原因分析。

---

# 15. Variation 设计原则

工业 Benchmark 后续需要支持受控变量：

```text
object pose
camera pose
lighting
occlusion
distractors
object replacement
initial robot pose
sensor noise
```

Variation 不能散落在 task 中。

统一放：

```text
arena_benchmark/variations/
```

---

# 16. Third Party 管理

当前：

```text
arena/third_party/isaaclab-arena/
```

应迁移到：

```text
third_party/
└── IsaacLab-Arena/
```

如果后续 Isaac Lab 也需要固定源码版本，可以：

```text
third_party/
├── IsaacLab/
└── IsaacLab-Arena/
```

第三方代码与本项目业务代码严格分离。

不要直接修改 upstream。

如确实需要修改，应：

- patch
- adapter
- subclass
- wrapper

优先在本项目中实现。

---

# 17. 全局版本配置

当前：

```text
arena/configs/runtime/versions.yaml
```

应迁移为：

```text
configs/
├── versions.yaml
└── runtime.yaml
```

建议至少记录：

```yaml
isaac_sim:
isaac_lab:
isaaclab_arena:
python:
ros2:
cuda:
pytorch:
```

版本信息属于整个仓库，而不是 Arena。

---

# 18. 当前文件迁移建议

建议按如下方式迁移：


| 当前路径                                                   | 推荐路径                                                  |
| ------------------------------------------------------------ | ----------------------------------------------------------- |
| `isaac_sim_core/assets/robots`                             | `sim_runtime/assets/robots`                               |
| `isaac_sim_core/assets/environments`                       | `sim_runtime/assets/environments`                         |
| `isaac_sim_core/components/sensors`                        | `sim_runtime/sensors`                                     |
| `isaac_sim_core/config/sensor_params`                      | `sim_runtime/config/sensors`                              |
| `isaac_sim_core/scenarios`                                 | `sim_runtime/scenarios`                                   |
| `ros2_pkgs/openflex_isaac_sim/*`                           | `sim_runtime/ros2/*`                                      |
| `arena/src/mrs_robot_arena/assets/resolver.py`             | `isaaclab_ext/src/mrs_robot_lab/assets/asset_resolver.py` |
| `arena/src/mrs_robot_arena/contracts.py`                   | 合并到统一 robot contract                                 |
| `arena/src/mrs_robot_arena/embodiments`                    | `arena_benchmark/src/mrs_arena/embodiments`               |
| `arena/src/mrs_robot_arena/environments/openflex_smoke.py` | `isaaclab_ext/.../environments/smoke`                     |
| `arena/src/mrs_robot_arena/teleoperation`                  | 拆到`sim_runtime/teleoperation` + `isaaclab_ext/adapters` |
| `arena/src/mrs_robot_arena/recording`                      | `isaaclab_ext/recorders`                                  |
| `arena/src/mrs_robot_arena/runners/joint_teleop.py`        | `isaaclab_ext/scripts`                                    |
| `arena/integrations/ros2`                                  | 拆分至 runtime ROS2 和 Lab Adapter                        |
| `arena/third_party/isaaclab-arena`                         | `/third_party/IsaacLab-Arena`                             |
| `arena/configs/runtime/versions.yaml`                      | `/configs/versions.yaml`                                  |

---

# 19. 测试结构

建议分为三层测试。

## sim_runtime

测试：

```text
USD 加载
ROS2 communication
camera
depth
lidar
IMU
VR
joint control
```

---

## isaaclab_ext

测试：

```text
ArticulationCfg 加载
joint name
joint count
joint limits
joint command
camera observation
sensor observation
action manager
observation manager
parallel env
reset
```

必须提供最小 smoke test。

---

## arena_benchmark

测试：

```text
Embodiment 注册
Scene 注册
Task 注册
Scene + Task + Embodiment 组合
Predicate
Variation
Benchmark execution
```

---

# 20. 必须首先完成的 Smoke Test

在任何工业 Benchmark 开发前，必须先完成：

```text
MRS_Robot
+
Empty / Simple Scene
+
No Task
```

验证：

```text
Robot spawn
Joint state
Joint command
Head camera RGB
Depth
Base
Left arm
Right arm
Head
Gripper
```

能够正常工作。

之后再做：

```text
MRS_Robot
+
Simple Table Scene
+
Pick Cube
```

最后才开始复杂 Benchmark。

---

# 21. 重构实施顺序

不要一次性把所有文件大规模移动后再调试。

按照以下阶段执行。

## Phase 1：分析

首先扫描整个仓库。

输出：

```text
现有目录结构
模块依赖
Python imports
ROS package dependency
asset path dependency
launch dependency
Arena dependency
```

不要立即修改代码。

---

## Phase 2：建立新目录

创建：

```text
sim_runtime/
isaaclab_ext/
arena_benchmark/
third_party/
configs/
```

先保持现有逻辑仍可运行。

---

## Phase 3：迁移 Sim Runtime

迁移：

```text
assets
sensors
scenarios
ROS2 packages
VR
```

修复路径。

确保原 Isaac Sim + ROS2 + VR 功能仍然运行。

---

## Phase 4：独立 Isaac Lab Layer

从当前 `arena` 中提取：

```text
asset resolver
smoke environment
joint teleop
recording
Lab-related control
sensor access
```

形成：

```text
mrs_robot_lab
```

实现：

```text
MRS_ROBOT_CFG
SensorCfg
Action
Observation
```

---

## Phase 5：最小 Isaac Lab Smoke Test

实现：

```text
spawn_robot.py
test_joint_control.py
test_camera.py
```

确认 Lab 层独立于 Arena 可以运行。

这是关键验收点。

---

## Phase 6：精简 Arena

Arena 中只保留：

```text
Embodiment
Scene
Task
Predicate
Variation
Benchmark
Policy Adapter
Evaluation
```

其余功能全部下沉。

---

## Phase 7：Arena Smoke Test

完成：

```text
MRSRobotEmbodiment
+
Simple Scene
+
Simple Task
```

验证 Arena 正常组合。

---

# 22. 禁止事项

重构过程中禁止：

### 禁止复制 Robot USD

不得出现：

```text
sim_runtime/mrs_robot.usd

isaaclab_ext/mrs_robot.usd

arena_benchmark/mrs_robot.usd
```

机器人资产只能维护一份。

---

### 禁止复制机器人接口配置

例如：

```text
joint_names
joint_limits
frames
sensor_names
```

必须由统一 contract 提供。

---

### 禁止 Arena 依赖 ROS2 业务实现

Arena 可以有 ROS adapter。

但：

```text
Arena Task
Arena Scene
Arena Predicate
```

不能直接依赖：

```text
rclpy
ROS topic
ROS service
```

---

### 禁止 sim_runtime import Isaac Lab-Arena

错误：

```text
sim_runtime
    import arena
```

---

### 禁止 isaaclab_ext import benchmark

错误：

```text
mrs_robot_lab
    import mrs_arena.tasks
```

依赖方向必须保持：

```text
arena
↓
isaaclab
↓
sim
```

---

### 禁止改变现有机器人行为

重构不是重新设计控制器。

原有：

```text
joint ordering
ROS topic
control frequency
VR mapping
sensor frame
TF
```

原则上保持不变。

---

# 23. Git 策略

当前阶段：

> 保持一个 Git 仓库。

但：

```text
sim_runtime
isaaclab_ext
arena_benchmark
```

应尽可能具备独立 package 特征。

例如：

```text
isaaclab_ext/
├── pyproject.toml
├── README.md
└── tests/
```

未来可以很容易独立成：

```text
mrs_robot_sim.git
mrs_robot_lab.git
mrs_industrial_benchmark.git
```

目前不要为了形式拆 Git repo。

---

# 24. 最终依赖结构

最终必须保证：

```text
                 VLA / Policy
                      │
                      ▼
             arena_benchmark
          Scene / Task / Metric
                      │
                      ▼
               isaaclab_ext
       Action / Observation / Env
                      │
                      ▼
                sim_runtime
      USD / Sensor / Physics / ROS
                  │       │
                  ▼       ▼
                 VR      Real Robot
```

---

# 25. 最终模块职责

必须保证以下三句话成立。

## sim_runtime

> MRS_Robot 是什么，以及它如何在 Isaac Sim 中运行、感知和通信。

---

## isaaclab_ext

> MRS_Robot 如何被 Isaac Lab 和机器人学习算法观测、控制和并行运行。

---

## arena_benchmark

> MRS_Robot 在什么场景执行什么任务，以及如何进行系统 Benchmark 和策略评价。

---

# 26. Agent 工作要求

Agent 在执行重构时：

1. 首先完整分析仓库，不要直接删除或大规模移动代码。
2. 优先保持现有功能。
3. 每次迁移一个逻辑模块后检查 import 和路径。
4. 所有已有功能尽量通过 wrapper / adapter 复用。
5. 不重新创建已有机器人资产。
6. 不重写已经正常工作的 ROS2 / VR 功能。
7. 所有不确定的模块先判断职责，再决定位置。
8. 对旧路径暂时可以提供兼容 wrapper。
9. 优先进行渐进式重构，不进行 Big Bang Rewrite。
10. 任何删除操作前确认代码是否仍被 launch、script、test 或 config 使用。

---

# 27. Agent 第一阶段不要直接编码

请首先输出一份：

```text
Repository Refactoring Analysis
```

至少包含：

### A. 当前真实目录树

扫描当前仓库后给出真实结构。

### B. 当前依赖关系

包括：

```text
Python imports
asset paths
ROS package dependencies
launch dependencies
Arena dependencies
```

### C. 文件分类

将当前所有重要文件分类成：

```text
SIM_RUNTIME
ISAACLAB
ARENA
SHARED
THIRD_PARTY
UNKNOWN
```

### D. Migration Plan

列出：

```text
旧路径
→
新路径
```

### E. 风险项

包括：

```text
hard-coded paths
ROS workspace paths
USD references
extension paths
Python package imports
symlink
submodule
environment variables
launch files
```

---

# 28. Agent 第二阶段再开始执行迁移

只有完成分析后，才按照：

```text
sim_runtime
→
isaaclab_ext
→
arena_benchmark
```

逐层迁移。

每完成一层都要求可以独立验证。

不要同时大范围修改三层。

---

# 29. 最终验收标准

重构完成后必须满足：

### Isaac Sim Runtime

```text
原 MRS_Robot 仿真可以正常启动
ROS2 正常
VR 正常
传感器正常
```

---

### Isaac Lab

不依赖 Arena，可以独立执行：

```text
spawn MRS_Robot

read joint state

control robot joints

read RGB

read depth

read proprioception

reset environment
```

---

### Arena

可以运行：

```text
MRSRobotEmbodiment
+
Simple Scene
+
Simple Task
```

并能够：

```text
reset
step
evaluate success
record metrics
```

---

# 30. 最终目标

本次重构不是单纯“整理文件夹”。

最终要形成一个长期可扩展架构：

```text
现有 Isaac Sim 数字孪生
          ↓
Isaac Lab 学习接口
          ↓
工业 Arena Benchmark
          ↓
仿真数据生成
          ↓
VLA 训练
          ↓
VLA Evaluation
          ↓
Sim-to-Real
```

未来可以在不修改底层机器人系统的情况下持续增加：

```text
Scene
Task
Robot Policy
Dataset
Benchmark
Variation
Evaluation Metric
```

从而支持 MRS_Robot 后续工业 VLA、双臂操作、移动操作和具身智能 Benchmark 研究。
