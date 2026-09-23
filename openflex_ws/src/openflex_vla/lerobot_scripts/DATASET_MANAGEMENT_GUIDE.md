# LeRobot 数据集管理工具 - 完整使用指南

## 📋 概述

统一的数据集管理工具，集成了查看、修改、删除等所有数据集操作功能。

**脚本位置**: `/home/openarmx/openflex_all/openflex_ws/src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh`

---

## 🚀 快速开始

### 查看帮助信息
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh --help
```

### 使用 GUI
```bash
python3 ./src/openflex_vla/lerobot_scripts/openflex_dataset_converter_gui.py
```

GUI 中的“数据集管理”页当前支持：

- `info`
- `show-tasks`
- `list-episodes`
- `modify-task`
- `delete-episodes`
- `split`
- `merge`

说明：

- `remove-feature` 暂未并入这个页，避免和现有其他 GUI 功能重复。
- `split` 在 2026-06-29 已做本地实测，按 episode 列表分割可正常生成子数据集并通过 `info` 校验。

---

## 📖 命令详解

### 1️⃣ 显示任务名称

查看数据集中包含哪些任务。

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh show-tasks \
  --root <数据集根目录> \
  --repo_id <数据集名称>
```

**实际示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh show-tasks \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2
```

**输出示例**:
```
数据集: pick_yellow_cuboid_to_blue_30fps2
路径: /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME/pick_yellow_cuboid_to_blue_30fps2

任务列表:
共 1 个任务:

1. "Pick up the yellow cuboid from the table and place it into the blue box on the floor."
```

---

### 2️⃣ 列出所有Episode

查看数据集中每个episode的详细信息（索引、帧数、时长、任务）。

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh list-episodes \
  --root <数据集根目录> \
  --repo_id <数据集名称>
```

**实际示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh list-episodes \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2
```

**输出示例**:
```
总Episode数: 100
总帧数: 89614
FPS: 30

==========================================================================================
Episode列表:
==========================================================================================
Episode   0:   944 frames ( 31.5s) | Task: Pick up the yellow cuboid...
Episode   1:   997 frames ( 33.2s) | Task: Pick up the yellow cuboid...
Episode   2:  1140 frames ( 38.0s) | Task: Pick up the yellow cuboid...
...
```

---

### 3️⃣ 修改任务名称（创建副本）

复制数据集并修改任务名称，原数据集保持不变。

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh modify-task \
  --root <数据集根目录> \
  --repo_id <源数据集> \
  --new_repo_id <新数据集名称> \
  --new_task "<新任务描述>"
```

**实际示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh modify-task \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue \
  --new_repo_id pick_yellow_to_blue_floor \
  --new_task "Pick up the yellow cuboid from the table and place it into the blue box on the floor."
```

**说明**:
- ✅ 创建新数据集 `pick_yellow_to_blue_floor`
- ✅ 原数据集 `pick_yellow_cuboid_to_blue` 保持不变
- ✅ 自动验证修改结果

---

### 4️⃣ 删除Episode（创建副本）

复制数据集并删除指定的episode，原数据集保持不变。

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh delete-episodes \
  --root <数据集根目录> \
  --repo_id <源数据集> \
  --new_repo_id <新数据集名称> \
  --episode_indices "<JSON数组>"
```

**实际示例（删除单个）**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh delete-episodes \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2 \
  --new_repo_id pick_yellow_cleaned \
  --episode_indices "[0]"
```

**实际示例（删除多个）**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh delete-episodes \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2 \
  --new_repo_id pick_yellow_cleaned \
  --episode_indices "[0,5,10,15,20]"
```

**说明**:
- ✅ 创建新数据集，删除指定的episode
- ✅ 原数据集保持不变
- ✅ 显示删除前后的统计信息

---

### 5️⃣ 显示数据集统计信息

显示数据集的基本统计信息。

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh info \
  --root <数据集根目录> \
  --repo_id <数据集名称>
```

**实际示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh info \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2
```

**输出示例**:
```
======Info /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME/pick_yellow_cuboid_to_blue_30fps2
Repository ID: /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME/pick_yellow_cuboid_to_blue_30fps2 
Total episode: 100 
Total task: 1 
Total frame(Actual Count): 89614(89614) 
Average frame per episode: 896.1
Average episode time(sec): 29.9
FPS: 30
Size: 2257.3 MB
```

---

### 6️⃣ 分割数据集

支持两种方式：

- 按比例分割
- 按 episode 列表分割

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh split \
  --root <数据集根目录> \
  --repo_id <源数据集> \
  --splits '<JSON配置>'
```

**按比例分割示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh split \
  --root /home/openarmx/.cache/huggingface/lerobot/local \
  --repo_id my_dataset \
  --splits '{"train": 0.8, "val": 0.2}'
```

**按 episode 列表示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh split \
  --root /home/openarmx/.cache/huggingface/lerobot/local \
  --repo_id my_dataset \
  --splits '{"train": [0,1,2], "val": [3,4]}'
```

**GUI 输入说明**:

- 比例模式下直接填写 `Train 比例` 和 `Val 比例`
- Episode 模式下填写：
  - `0,1,2`
  - `0-9`
  - `0-9,12,15`

**约束**:

- 比例模式下 `train + val <= 1.0`
- Episode 模式下 train 和 val 不能有重复 episode
- 输出会生成到 `<repo_id>_train`、`<repo_id>_val`
- 原数据集保持不变

**已验证结果**:

- 2026-06-29 使用本地样本 `openflex_full_vla_002`
- 配置：`{"train": [0,1], "val": [2]}`
- 结果：
  - `openflex_full_vla_002_train`: 2 episodes / 991 frames
  - `openflex_full_vla_002_val`: 1 episode / 630 frames

---

### 7️⃣ 合并多个数据集

**命令格式**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh merge \
  --root <数据集根目录> \
  --new_repo_id <合并后数据集名称> \
  --repo_ids '<JSON数组>'
```

**示例**:
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh merge \
  --root /home/openarmx/.cache/huggingface/lerobot/local \
  --new_repo_id merged_dataset \
  --repo_ids '["dataset_a","dataset_b"]'
```

**GUI 输入说明**:

- `合并输出名称`：新数据集名
- `输入数据集列表`：逗号分隔，例如 `dataset_a, dataset_b, dataset_c`

**说明**:

- 所有输入数据集必须位于同一个 `--root` 下
- 至少提供 2 个输入数据集
- 所有源数据集保持不变

---

## 🎯 实际工作流程示例

### 场景1: 为现有数据集重命名任务（你的需求）

你有一个数据集，现在想明确标注任务是"放到地上的盒子"：

```bash
# 步骤1: 查看当前任务名称
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh show-tasks \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2

# 步骤2: 修改任务名称（如果你想保留原数据集的话）
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh modify-task \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id pick_yellow_cuboid_to_blue_30fps2 \
  --new_repo_id pick_yellow_to_blue_floor \
  --new_task "Pick up the yellow cuboid from the table and place it into the blue box on the floor."

# 步骤3: 收集新任务数据（桌子上的盒子）
# 使用推理脚本时指定新任务：
--dataset_repo_id=local/pick_yellow_to_blue_table \
--task "Pick up the yellow cuboid from the table and place it into the blue box on the table."
```

---

### 场景2: 清理数据集（删除失败的episode）

```bash
# 步骤1: 列出所有episode，找出质量差的
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh list-episodes \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id my_dataset

# 假设你发现episode 0, 5, 10质量不好，需要删除

# 步骤2: 删除这些episode
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh delete-episodes \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id my_dataset \
  --new_repo_id my_dataset_cleaned \
  --episode_indices "[0,5,10]"

# 步骤3: 验证结果
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh info \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id my_dataset_cleaned
```

---

### 场景3: 组合操作 - 删除episode后修改任务名称

```bash
# 步骤1: 先清理episode
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh delete-episodes \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id original_dataset \
  --new_repo_id cleaned_dataset \
  --episode_indices "[0,2,5]"

# 步骤2: 然后修改任务名称
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh modify-task \
  --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
  --repo_id cleaned_dataset \
  --new_repo_id final_dataset \
  --new_task "Pick up the yellow cuboid from the table and place it into the blue box on the floor."
```

---

## 💡 重要提示

1. **所有修改操作都会创建新数据集**
   - `modify-task` 和 `delete-episodes` 都会复制数据集
   - 原数据集始终保持不变
   - 适合安全地进行实验

2. **任务名称要清晰描述关键区别**
   - 使用明确的位置词：`on the floor` vs `on the table`
   - 帮助VLA模型区分不同的任务
   - 保持一致的语法结构

3. **先查看再操作**
   - 使用 `list-episodes` 查看episode详情后再删除
   - 使用 `show-tasks` 确认当前任务名称
   - 使用 `info` 查看数据集统计信息

4. **数据集路径说明**
   - 默认根目录：`/home/openarmx/.cache/huggingface/lerobot/YOUR_NAME`
   - 可以使用相对或绝对路径
   - 确保有足够的磁盘空间（复制操作会占用额外空间）

---

## 🔧 环境变量

可选的环境变量配置：

```bash
# LeRobot Python环境
export LEROBOT_PYTHON=/home/openarmx/anaconda3/envs/lerobot_pi0/bin/python

# LeRobot edit-dataset命令路径
export LEROBOT_EDIT_DATASET_BIN=/home/openarmx/anaconda3/envs/lerobot_pi0/bin/lerobot-edit-dataset
```

---

## 📚 其他LeRobot原生操作

脚本也支持其他LeRobot原生操作，直接传递操作类型即可：

```bash
# 分割数据集
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh split \
  --root <root> --repo_id <repo> --operation.splits=<配置>

# 合并数据集
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh merge \
    --root /home/openarmx/.cache/huggingface/lerobot/YOUR_NAME \
    --new_repo_id pick_up_tasks \
    --repo_ids '["repo1","repo2"]'

# 删除特征
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh remove-feature \
  --root <root> --repo_id <repo> --operation.feature_names='["feature1"]'
```

---

## 🆘 故障排除

### 错误: 数据集不存在
```
错误: 数据集不存在: /path/to/dataset
```
**解决**: 检查 `--root` 和 `--repo_id` 路径是否正确

### 错误: 目标数据集已存在
```
错误: 目标数据集已存在: /path/to/new_dataset
```
**解决**: 使用不同的 `--new_repo_id` 或删除现有数据集

### 错误: 缺少参数
```
错误: 缺少 --root 参数
```
**解决**: 确保提供了所有必需参数

---

## 📞 获取帮助

运行以下命令查看完整帮助信息：
```bash
./src/openflex_vla/lerobot_scripts/lerobot-edit-dataset.sh --help
```

---

**创建日期**: 2026-06-25
**更新日期**: 2026-06-29
**版本**: 1.1
**作者**: OpenFlex VLA Team
