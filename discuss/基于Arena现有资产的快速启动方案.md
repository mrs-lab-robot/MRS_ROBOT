# 基于 Arena 现有资产的快速启动方案

## 核心理念
**先复用，后自建** — 先用 Arena 现有的桌面抓取任务走通整个流程，再扩展到工业场景

## 一、Arena 现有资产盘点

### 1. 可用场景（18个 YAML）

**简单桌面场景（推荐先用）：**
```
banana_bowl.yaml                    # 香蕉+碗（最简单，2个物体）
rubiks_cube_bowl.yaml              # 魔方+碗
butter_raisin_box.yaml             # 黄油+葡萄干盒
mustard_raisin_box.yaml            # 芥末酱+葡萄干盒
```

**中等复杂度场景：**
```
bagel_plate_banana_bowl.yaml       # 百吉饼+盘子+香蕉+碗
bin_mug_mustard_marker_bowl.yaml   # 箱子+杯子+芥末+笔+碗
foodpacking_1bin_1box_1can.yaml    # 食品包装（3个物体）
```

**复杂场景：**
```
workdesk.yaml                      # 办公桌（13个物体：鼠标、键盘、杯子等）
workdesk_snacks.yaml               # 办公桌+零食
bin_condiments.yaml                # 调料箱（多物体）
clutter_fruit_bottle_bluebin.yaml # 杂乱场景（多物体）
```

### 2. 可用任务（10+ 个 YAML）

**推荐先用的简单任务：**
```yaml
# 单物体抓取放置
任务模式：PickAndPlaceTask
参数：
  - pick_up_object: banana        # 抓取香蕉
  - destination_location: bowl     # 放到碗里
  - episode_length_s: 70.0
```

**可用的任务类型：**
- `PickAndPlaceTask` - 抓取放置（最常用）
- `LiftObjectTask` - 抬升物体
- `AssemblyTask` - 装配
- `PressButtonTask` - 按按钮
- `OpenDoorTask` - 开门
- `TurnKnobTask` - 旋转旋钮

### 3. 物体库（数百种）

**Arena 已注册的物体（来自 YCB、HOT3D、HOPE 数据集）：**
- 日常用品：杯子、碗、盘子、键盘、鼠标、眼镜
- 食品：香蕉、百吉饼、酸奶、燕麦、饼干
- 工具：扳手、螺丝刀、锤子、标记笔
- 玩具：魔方、蜥蜴玩偶

### 4. 背景资产

**已有背景：**
- `maple_table_robolab` - 枫木桌子
- 其他桌子、地面、墙壁等

---

## 二、快速启动三步走

### 第一步：从最简单的场景开始（本周）

**选择场景：** `banana_bowl.yaml` （只有 2 个物体，最简单）

**目标：** 让 OpenFleX 在 IsaacSim 中加载这个场景并完成数据采集

#### 2.1 复用 Arena 场景到 IsaacSim

**方案 A：创建 IsaacSim 场景加载器（推荐）**

```python
# sim_runtime/scenarios/task_scenarios/arena_scene_loader.py

import yaml
from pathlib import Path
from omni.isaac.core.utils.stage import add_reference_to_stage
from isaaclab_arena.assets.register import OBJECT_REGISTRY, BACKGROUND_REGISTRY

class ArenaSceneLoader:
    """加载 Arena YAML 场景到 IsaacSim"""
    
    def __init__(self, yaml_path: str):
        """
        Args:
            yaml_path: Arena 场景 YAML 路径
                例：third_party/IsaacLab-Arena/isaaclab_arena_environments/
                    robolab/scenes/banana_bowl.yaml
        """
        self.yaml_path = yaml_path
        with open(yaml_path, 'r') as f:
            self.scene_def = yaml.safe_load(f)
    
    def load_to_isaac_sim(self, base_prim_path: str = "/World"):
        """加载场景到 Isaac Sim"""
        
        # 1. 加载背景（桌子）
        bg = self.scene_def['background']
        bg_asset = BACKGROUND_REGISTRY[bg['registry_name']]
        bg_usd_path = bg_asset.usd_path
        
        add_reference_to_stage(
            usd_path=bg_usd_path,
            prim_path=f"{base_prim_path}/Background"
        )
        
        # 2. 加载物体（香蕉、碗）
        for obj in self.scene_def['objects']:
            obj_asset = OBJECT_REGISTRY[obj['registry_name']]
            obj_usd_path = obj_asset.usd_path
            
            add_reference_to_stage(
                usd_path=obj_usd_path,
                prim_path=f"{base_prim_path}/{obj['id']}"
            )
            
            # 3. 根据 relations 设置位置
            self._place_object_from_relations(obj['id'])
    
    def _place_object_from_relations(self, object_id: str):
        """根据关系（on、in、near）放置物体"""
        for rel in self.scene_def['relations']:
            if rel['subject'] == object_id:
                if rel['kind'] == 'on':
                    # 放在桌子上（使用物理引擎自动放置）
                    pass
```

**集成到 ROS 2 launch：**

```python
# sim_runtime/ros2/openflex_isaac_sim/openflex_isaac_bringup/launch/
# sim_with_arena_scene.launch.py

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration

def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument(
            'arena_scene',
            default_value='banana_bowl',
            description='Arena scene name (e.g., banana_bowl, workdesk)'
        ),
        # ... 启动 Isaac Sim
        # ... 调用 ArenaSceneLoader 加载场景
    ])
```

#### 2.2 更新 GUI 以支持 Arena 场景选择

**目标：** 简化 GUI，专注数据采集

**当前 GUI 问题诊断：**
- ✗ 代码量过大（27,594 行）
- ✗ 功能混杂（电机管理、CAN、VR、训练、推理、Arena等）
- ✗ 模式切换复杂（真机/仿真、不同运行时）
- ✗ 缺少清晰的任务/场景选择界面

**建议重构方案：**

```python
# openflex_gui/openflex_gui/tabs/data_collection_tab.py

class DataCollectionTab(QWidget):
    """数据采集专用 Tab（简化版）"""
    
    def __init__(self):
        super().__init__()
        
        # === 运行时选择 ===
        self.runtime_group = QGroupBox("运行时选择")
        self.runtime_real_radio = QRadioButton("真机")
        self.runtime_sim_radio = QRadioButton("IsaacSim 仿真")
        
        # === 场景选择（仿真专用）===
        self.scene_group = QGroupBox("场景选择")
        self.scene_combo = QComboBox()
        self.scene_combo.addItems([
            "无场景（空环境）",
            "--- Arena 桌面场景 ---",
            "香蕉+碗（banana_bowl）",
            "魔方+碗（rubiks_cube_bowl）",
            "黄油+葡萄干盒（butter_raisin_box）",
            "办公桌（workdesk）",
            "--- 自定义场景 ---",
            "单箱搬运（未实现）",
            "简单码垛（未实现）",
        ])
        
        # === 任务定义（可选）===
        self.task_group = QGroupBox("任务定义（可选）")
        self.task_desc = QTextEdit()
        self.task_desc.setPlaceholderText(
            "例：将香蕉放入碗中\n"
            "留空表示自由遥操作"
        )
        
        # === 数据集配置 ===
        self.dataset_group = QGroupBox("数据集配置")
        self.repo_id_input = QLineEdit()
        self.repo_id_input.setPlaceholderText("username/dataset_name")
        self.episode_num_input = QSpinBox()
        
        # === 启动按钮 ===
        self.start_btn = QPushButton("启动数据采集")
        self.start_btn.clicked.connect(self.start_collection)
        
    def start_collection(self):
        """启动数据采集"""
        runtime = "sim" if self.runtime_sim_radio.isChecked() else "real"
        scene = self.scene_combo.currentText()
        
        if runtime == "sim":
            # 解析场景名称
            if "banana_bowl" in scene:
                arena_scene = "banana_bowl"
            elif "rubiks_cube_bowl" in scene:
                arena_scene = "rubiks_cube_bowl"
            # ...
            
            if arena_scene:
                # 启动 sim_with_arena_scene.launch.py
                self._launch_sim_with_arena_scene(arena_scene)
            else:
                # 启动空场景
                self._launch_empty_sim()
        else:
            # 真机数据采集（不需要场景）
            self._launch_real_robot_collection()
```

**简化后的 GUI 结构：**

```
main_window.py
├── Tab 1: 数据采集（优先）
│   ├── 运行时选择：真机 / 仿真
│   ├── 场景选择（仅仿真）：Arena 场景列表
│   ├── 任务描述（可选）
│   ├── 数据集配置
│   └── 启动按钮
│
├── Tab 2: 模型训练（保留）
│   └── （现有功能）
│
├── Tab 3: 模型推理（保留）
│   └── （现有功能）
│
└── Tab 4: 系统监控（可选）
    ├── 电机状态（仅真机）
    ├── ROS 话题监控
    └── 日志输出
```

#### 2.3 验证流程

**测试步骤：**

1. **启动 GUI**
   ```bash
   cd openflex_ws
   source install/setup.bash
   ros2 run openflex_gui main_window
   ```

2. **选择配置**
   - 运行时：IsaacSim 仿真
   - 场景：香蕉+碗（banana_bowl）
   - 任务：将香蕉放入碗中
   - 数据集：test-user/banana_bowl_demo

3. **点击"启动数据采集"**
   - GUI 自动启动 Isaac Sim
   - 加载 Arena 的 banana_bowl 场景
   - 启动 VR 遥操作
   - 启动 LeRobot 录制器

4. **完成采集**
   - VR 遥操作完成任务
   - 数据保存到 LeRobot 格式
   - 验证数据集完整性

**交付物：**
- ✓ OpenFleX 可以加载 Arena 的 banana_bowl 场景
- ✓ GUI 有清晰的场景选择界面
- ✓ 采集 10+ episodes 数据集

---

### 第二步：适配任务定义（下周）

**目标：** 让 Arena 的任务定义能在 IsaacSim 中指导数据采集

#### 2.1 Arena 任务如何用于 IsaacSim？

**Arena 任务配置示例：**
```yaml
# bagels_on_plate.yaml
env_name: bagels_on_plate
external_yaml: ../scenes/bagel_plate_banana_bowl.yaml
task:
  description: Put the bagels on the plate
  subtasks:
  - kind: PickAndPlaceTask
    params:
      pick_up_object: bagel_1
      destination_location: plate
      episode_length_s: 70.0
```

**在 IsaacSim 中的作用：**
1. **场景加载：** 加载 `bagel_plate_banana_bowl.yaml` 场景
2. **任务提示：** 显示 "Put the bagels on the plate"
3. **成功判定：** 判断 bagel_1 是否在 plate 上
4. **自动重置：** Episode 结束后重置场景

**实现方案：**

```python
# sim_runtime/scenarios/task_scenarios/arena_task_loader.py

class ArenaTaskLoader:
    """加载 Arena 任务配置"""
    
    def __init__(self, task_yaml: str):
        with open(task_yaml, 'r') as f:
            self.task_def = yaml.safe_load(f)
    
    def get_scene_yaml(self) -> str:
        """返回场景 YAML 路径"""
        return self.task_def['external_yaml']
    
    def get_task_description(self) -> str:
        """返回任务描述"""
        return self.task_def['task']['description']
    
    def check_success(self, scene_state) -> bool:
        """判断任务是否成功"""
        for subtask in self.task_def['task']['subtasks']:
            if subtask['kind'] == 'PickAndPlaceTask':
                obj = subtask['params']['pick_up_object']
                dest = subtask['params']['destination_location']
                # 检查物体是否在目标位置
                if not self._is_object_at_location(scene_state, obj, dest):
                    return False
        return True
```

**集成到 GUI：**

```python
class DataCollectionTab:
    def __init__(self):
        # 添加任务选择
        self.task_combo = QComboBox()
        self.task_combo.addItems([
            "无任务（自由遥操作）",
            "--- Arena 任务 ---",
            "百吉饼放到盘子上（bagels_on_plate）",
            "香蕉放到碗里（banana_then_bowl）",
            "芥末酱放到葡萄干上（mustard_above_raisin）",
            "食品包装（food_packing_1_boxes）",
        ])
        
        # 任务描述自动填充
        self.task_combo.currentTextChanged.connect(self.update_task_description)
    
    def update_task_description(self, task_name: str):
        """自动填充任务描述"""
        if "bagels_on_plate" in task_name:
            self.task_desc.setText("Put the bagels on the plate")
            self.scene_combo.setCurrentText("百吉饼+盘子+香蕉+碗")
```

#### 2.2 添加成功判定和自动重置

**目标：** Episode 完成后自动判定成功并重置

```python
# sim_runtime/ros2/.../openflex_isaac_bringup/scripts/task_monitor.py

class TaskMonitor:
    """监控任务完成情况"""
    
    def __init__(self, task_loader: ArenaTaskLoader):
        self.task_loader = task_loader
        self.episode_start_time = None
        
    def on_episode_start(self):
        """Episode 开始"""
        self.episode_start_time = time.time()
        print(f"Task: {self.task_loader.get_task_description()}")
    
    def check_and_reset(self, scene_state):
        """检查是否成功，并重置"""
        elapsed = time.time() - self.episode_start_time
        
        # 检查成功
        if self.task_loader.check_success(scene_state):
            print(f"✓ Task succeeded in {elapsed:.1f}s")
            self.reset_scene()
            return True
        
        # 检查超时
        if elapsed > 70.0:  # episode_length_s
            print(f"✗ Task failed (timeout)")
            self.reset_scene()
            return False
    
    def reset_scene(self):
        """重置场景"""
        # 调用 Isaac Sim API 重置物体位置
        pass
```

---

### 第三步：接入 Arena 训练评测（本月）

**目标：** 用采集的数据在 Arena 中训练，并在 Arena 中评测

#### 3.1 数据格式转换（如果需要）

**LeRobot → Arena Episode**

```python
# isaaclab_ext/src/mrs_robot_lab/learning/lerobot_to_arena.py

from lerobot.common.datasets.lerobot_dataset import LeRobotDataset
from isaaclab.envs import ManagerBasedRLEnv

class LeRobotToArenaConverter:
    """将 LeRobot 数据集转换为 Arena Episode"""
    
    def load_lerobot_dataset(self, repo_id: str):
        """加载 LeRobot 数据集"""
        return LeRobotDataset(repo_id)
    
    def to_arena_episodes(self, dataset):
        """转换为 Arena Episode 格式"""
        episodes = []
        for episode_idx in range(len(dataset)):
            episode_data = dataset[episode_idx]
            
            # 提取观测、动作、奖励
            observations = episode_data['observation']
            actions = episode_data['action']
            
            episodes.append({
                'observations': observations,
                'actions': actions,
                'rewards': self._compute_rewards(observations),
            })
        
        return episodes
```

#### 3.2 在 Arena 中训练

**使用 Arena 的任务定义 + LeRobot 数据**

```python
# arena_benchmark/src/mrs_arena/learning/train_from_lerobot.py

from mrs_arena.tasks import OpenFlexPickCubeTask
from isaaclab_arena.evaluation import evaluate_policy

# 1. 创建 Arena 环境
task = OpenFlexPickCubeTask()
env = task.create_env(num_envs=4096)

# 2. 加载 LeRobot 数据（或转换后的数据）
converter = LeRobotToArenaConverter()
episodes = converter.to_arena_episodes("test-user/banana_bowl_demo")

# 3. 训练（BC 或 RL）
policy = train_bc(env, episodes)

# 4. 在 Arena 中评测
results = evaluate_policy(env, policy, num_episodes=100)
print(f"Success rate: {results['success_rate']:.2%}")
```

#### 3.3 建立端到端流程

**完整流程：**

```
1. IsaacSim 数据采集（GUI）
   ↓
   场景：Arena banana_bowl.yaml
   任务：将香蕉放入碗中
   数据：test-user/banana_bowl_demo（LeRobot 格式）
   
2. 数据转换（可选）
   ↓
   LeRobot HDF5 → Arena Episode（如果需要）
   
3. Arena 训练
   ↓
   任务：OpenFlexPickCubeTask（适配 banana_bowl）
   算法：BC / PPO / SAC
   输出：trained_policy.pth
   
4. Arena 评测
   ↓
   批量环境：4096 envs
   Episode：100 次
   指标：成功率、平均时长、碰撞率
```

---

## 三、工作优先级与时间规划

### P0 - 本周（3-4天）

**目标：** 让 OpenFleX 可以加载 Arena 的 banana_bowl 场景并采集数据

1. **实现 ArenaSceneLoader**（1天）
   - 读取 Arena YAML
   - 加载背景和物体到 Isaac Sim
   - 根据 relations 放置物体

2. **创建 sim_with_arena_scene.launch.py**（0.5天）
   - 接收 arena_scene 参数
   - 调用 ArenaSceneLoader

3. **简化 GUI 数据采集 Tab**（1.5天）
   - 移除冗余功能
   - 添加 Arena 场景下拉框
   - 连接到新的 launch 文件

4. **端到端测试**（1天）
   - GUI 选择 banana_bowl
   - 启动 Isaac Sim
   - VR 遥操作
   - 采集 10 episodes

**验收标准：**
- ✓ GUI 可以选择 "香蕉+碗（banana_bowl）"
- ✓ Isaac Sim 自动加载场景
- ✓ 采集的数据集格式正确

### P1 - 下周（3-4天）

**目标：** 添加任务定义和自动重置

5. **实现 ArenaTaskLoader**（1天）
   - 读取任务 YAML
   - 提取任务描述和成功条件

6. **实现 TaskMonitor**（1天）
   - 判断任务成功
   - 自动重置场景

7. **更新 GUI 任务选择**（1天）
   - 添加 Arena 任务下拉框
   - 任务选择自动关联场景

8. **测试 3+ 个 Arena 任务**（1天）
   - banana_bowl
   - rubiks_cube_bowl
   - bagels_on_plate

**验收标准：**
- ✓ GUI 可以选择具体任务
- ✓ Episode 完成后自动重置
- ✓ 3+ 个 Arena 任务可用

### P2 - 本月底（5-7天）

**目标：** 打通 Arena 训练评测流程

9. **研究数据格式兼容性**（1天）
   - LeRobot 格式 vs Arena 格式
   - 是否需要转换

10. **实现数据转换器（如果需要）**（2天）
    - LeRobot → Arena Episode

11. **适配一个 Arena 任务**（2天）
    - 修改 embodiment 为 OpenFleX
    - 调整初始位置

12. **完成端到端训练测试**（2天）
    - 加载数据
    - 训练策略
    - Arena 评测

**验收标准：**
- ✓ 至少 1 个任务完成端到端
- ✓ 训练出可用策略
- ✓ Arena 评测成功率 >20%

---

## 四、推荐的 Arena 场景/任务优先级

### Tier 1：最简单（先用这些）

**场景：**
1. `banana_bowl.yaml` — 2个物体，最简单
2. `rubiks_cube_bowl.yaml` — 2个物体
3. `butter_raisin_box.yaml` — 2个物体

**任务：**
1. 将香蕉放入碗中
2. 将魔方放入碗中

### Tier 2：中等复杂度

**场景：**
4. `bagel_plate_banana_bowl.yaml` — 4个物体
5. `mustard_raisin_box.yaml` — 2个物体

**任务：**
3. 将百吉饼放到盘子上
4. 将芥末酱放到葡萄干盒上

### Tier 3：复杂场景（最后）

**场景：**
6. `workdesk.yaml` — 13个物体
7. `bin_condiments.yaml` — 多物体

**任务：**
5. 办公桌整理
6. 调料分类

---

## 五、GUI 重构建议

### 当前问题
- ✗ 27,594 行代码过于庞大
- ✗ 功能混杂（电机、训练、推理、Arena 等）
- ✗ 缺少清晰的导航

### 重构原则
1. **单一职责：** 每个 Tab 只做一件事
2. **渐进式披露：** 高级功能折叠隐藏
3. **默认值优化：** 90% 场景用默认配置
4. **清晰反馈：** 操作结果明确提示

### 建议的新结构

```
openflex_gui/
├── main_window.py              # 主窗口（简化到 < 500 行）
├── tabs/                       # 各功能 Tab
│   ├── data_collection_tab.py  # 数据采集（重点优化）
│   ├── training_tab.py         # 模型训练
│   ├── inference_tab.py        # 模型推理
│   └── system_monitor_tab.py   # 系统监控（可选）
├── widgets/                    # 可复用组件
│   ├── scene_selector.py       # 场景选择器
│   ├── task_selector.py        # 任务选择器
│   └── dataset_config.py       # 数据集配置
├── workflows/                  # 业务逻辑
│   ├── simulation_tasks.py     # 仿真任务（已有）
│   ├── arena_runtime.py        # Arena 运行时（已有）
│   └── data_collection.py      # 数据采集流程（新增）
└── utils/
    └── theme_manager.py        # 主题管理（已有）
```

### 简化示例：数据采集 Tab

**Before（复杂）：**
```
数据采集 Tab
├── 运行时选择（真机/仿真）
├── 仿真配置（机器、SSH、路径等）
├── VLA 配置（Python、工作区等）
├── 相机配置（30fps/15fps）
├── 触觉配置（4pad）
├── 数据集配置（repo_id、分支等）
├── 启动按钮
└── 日志输出
```

**After（简化）：**
```
数据采集 Tab
├── 【核心配置】
│   ├── 运行时：○ 真机  ● 仿真
│   ├── 场景：[下拉框: 香蕉+碗]
│   ├── 任务：[下拉框: 将香蕉放入碗中]
│   └── 数据集：test-user/banana_bowl_demo
│
├── 【高级选项】（折叠）
│   ├── 仿真机器：[下拉框: 本机]
│   ├── 相机帧率：30fps
│   └── Episode 时长：70s
│
├── [启动数据采集]
└── 日志输出
```

---

## 六、快速启动检查清单

### 前置条件检查

- [ ] IsaacSim 已安装且可启动
- [ ] Arena 仓库已克隆到 `third_party/IsaacLab-Arena`
- [ ] ROS 2 环境已配置
- [ ] LeRobot 已安装
- [ ] VR 设备已连接（如果使用 VR 采集）

### 第一个 Arena 场景（明天）

**步骤：**

1. **手动测试 Arena 场景加载**
   ```python
   # 在 Isaac Sim Script Editor 中运行
   from isaaclab_arena.assets.register import OBJECT_REGISTRY, BACKGROUND_REGISTRY
   
   # 查看可用物体
   print("可用物体：", list(OBJECT_REGISTRY.keys())[:10])
   
   # 查看可用背景
   print("可用背景：", list(BACKGROUND_REGISTRY.keys()))
   
   # 加载一个物体
   banana = OBJECT_REGISTRY['banana_ycb_robolab']
   print("香蕉 USD 路径：", banana.usd_path)
   ```

2. **实现最简 ArenaSceneLoader**（100 行代码）
   ```bash
   cd sim_runtime/scenarios/task_scenarios/
   touch arena_scene_loader.py
   # 实现基础加载功能（只加载物体，先不考虑位置）
   ```

3. **创建 launch 文件**
   ```bash
   cd sim_runtime/ros2/.../openflex_isaac_bringup/launch/
   cp sim.launch.py sim_arena.launch.py
   # 添加 arena_scene 参数
   ```

4. **GUI 添加场景选择**（50 行代码）
   ```python
   # 在 simulation_tasks.py 添加
   self.scene_combo = QComboBox()
   self.scene_combo.addItems(["banana_bowl", "rubiks_cube_bowl"])
   ```

5. **端到端测试**
   ```bash
   # 启动 GUI
   ros2 run openflex_gui main_window
   
   # 选择：仿真 + banana_bowl
   # 点击启动
   # 验证场景加载
   ```

### 本周交付物

- ✓ `arena_scene_loader.py` — Arena 场景加载器
- ✓ `sim_arena.launch.py` — 带场景参数的 launch
- ✓ GUI 场景选择下拉框
- ✓ 10 episodes 数据集（banana_bowl）

---

## 七、总结

### 核心改变

**从：** 自己构建所有资产（物料箱、工厂场景等）
**到：** 先复用 Arena 的桌面场景和任务

**从：** 复杂的 GUI（27k+ 行代码）
**到：** 简化的 GUI（专注数据采集）

**从：** 完全从零开始
**到：** 先走通流程，再扩展

### 三步走路线图

1. **本周：** 加载 Arena 的 banana_bowl 场景 → 采集数据
2. **下周：** 添加任务定义 → 自动重置 → 测试 3+ 任务
3. **本月：** 接入 Arena 训练 → 完成端到端流程

### 最小可行产品（MVP）

**目标：** 用最少代码走通整个流程

**需要实现：**
- `arena_scene_loader.py` — 100 行
- `sim_arena.launch.py` — 修改现有文件
- GUI 场景选择 — 50 行
- 测试脚本 — 50 行

**总代码量：** < 300 行新代码

### 验收标准

**第一周完成：**
- [x] GUI 可以选择 Arena 场景
- [x] Isaac Sim 加载场景成功
- [x] 采集 10+ episodes 数据

**第一个月完成：**
- [x] 3+ Arena 任务可用
- [x] 完成端到端训练
- [x] Arena 评测成功率 >20%

---

## 附录：Arena 场景清单

```bash
# 查看所有 Arena 场景
ls third_party/IsaacLab-Arena/isaaclab_arena_environments/robolab/scenes/

# 输出：
bagel_plate_banana_bowl.yaml       # 百吉饼+盘子+香蕉+碗
banana_bowl.yaml                   # 香蕉+碗（最简单）✓
bin_condiments.yaml                # 调料箱
bin_mug_mustard_marker_bowl.yaml  # 箱子+杯子+芥末+笔+碗
bottles_crate.yaml                 # 瓶子+箱子
butter_raisin_box_grey_bin.yaml   # 黄油+葡萄干+灰箱
butter_raisin_box.yaml            # 黄油+葡萄干盒
clutter_fruit_bottle_bluebin.yaml # 杂乱场景
foodpacking_1bin_1box_1can.yaml   # 食品包装
mustard_raisin_box.yaml           # 芥末+葡萄干盒
rubiks_cube_banana_bowl.yaml      # 魔方+香蕉+碗
rubiks_cube_bowl.yaml             # 魔方+碗✓
tools_container.yaml               # 工具容器
two_bin.yaml                       # 双箱
workdesk_bin.yaml                  # 办公桌+箱子
workdesk_snacks.yaml              # 办公桌+零食
workdesk.yaml                      # 办公桌（13物体）
```

**推荐先用（标记 ✓）：**
1. `banana_bowl.yaml` — 2个物体，最简单
2. `rubiks_cube_bowl.yaml` — 2个物体

这两个场景物体少、任务简单，最适合快速验证流程！
