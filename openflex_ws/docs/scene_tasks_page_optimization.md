# 任务配置页面优化

## 优化目标

用户反馈："优化任务配置页面，现在字太多了，而且UI跟交互跟运行不合理"

## 优化内容

### 1. 精简文字说明

**之前：**
```
选择 Arena 场景与任务、配置随机化参数。
配置完成后前往「传感配置」选择传感器，「数据采集」页面启动完整采集环境。
```

**之后：**
```
选择 Arena 场景/任务，配置随机种子与复位随机化。
```

- 减少了50%的文字量
- 移除了不必要的流程说明
- 更直接地描述页面功能

### 2. 优化UI布局

#### 隐藏不属于此页面的控件

**隐藏的控件：**
- 相机配置选项（camera_stream_check）
- 相机采集频率（camera_stream_hz_spin）
- 采集回合数（episode_count_spin）

**原因：**
这些配置应该在【数据采集】页面设置，因为它们与采集执行直接相关，而不是任务定义。

**保留的核心配置：**
- Arena 场景选择
- Arena 任务选择
- 随机种子模式（固定/随机）
- 随机种子值
- 每次复位随机化选项

#### 移除运行日志面板

- 移除了底部占用大量空间的"运行日志"面板
- 改为创建隐藏的`scene_task_log`对象，保持向后兼容性
- 运行日志更适合在【数据采集】或【仿真控制】页面显示

#### 添加有用的提示信息

新增提示：
```
💡 提示：修改场景/任务或随机化配置后，已运行的 Arena 仿真将自动重启。
```

- 告知用户配置变更的影响
- 避免用户疑惑为什么仿真重启了

### 3. 改进交互流程

**优化前的流程：**
1. 任务配置 → 配置场景/任务/相机/回合数
2. 传感配置 → 配置传感器
3. 数据采集 → 启动仿真

**优化后的流程：**
1. 任务配置 → 仅配置场景/任务/随机化（核心任务定义）
2. 传感配置 → 配置传感器
3. 数据采集 → 配置相机/回合数并启动仿真

**改进点：**
- 职责更清晰：任务配置页只关注"是什么任务"，不关注"如何采集"
- 减少页面跳转：采集相关的所有参数都在采集页面设置
- 更符合用户心智模型：先定义任务，再配置采集方式

## 技术实现

### 文件修改

`src/openflex_integrated/openflex_gui/openflex_gui/pages/scene_tasks_page.py`

### 关键修改点

1. **精简subtitle（第22-24行）**
   ```python
   subtitle = QLabel(
       "选择 Arena 场景/任务，配置随机种子与复位随机化。"
   )
   ```

2. **隐藏相机和回合数控件（第46-82行）**
   ```python
   # 隐藏采集回合数和相机配置
   episode_spin = self.arena_control_panel.episode_count_spin
   episode_spin.setVisible(False)
   camera_check = self.arena_control_panel.camera_stream_check
   camera_check.setVisible(False)
   camera_hz_spin = self.arena_control_panel.camera_stream_hz_spin
   camera_hz_spin.setVisible(False)
   
   # 查找并隐藏对应的标签...
   ```

3. **创建隐藏的log对象（第104-107行）**
   ```python
   # 创建隐藏的scene_task_log（供其他功能使用，但不在此页面显示）
   from PySide6.QtWidgets import QTextEdit
   self.scene_task_log = QTextEdit()
   self.scene_task_log.setVisible(False)
   ```

4. **添加提示信息（第109-116行）**
   ```python
   info_label = QLabel(
       "💡 提示：修改场景/任务或随机化配置后，已运行的 Arena 仿真将自动重启。"
   )
   info_label.setObjectName("infoLabel")
   info_label.setWordWrap(True)
   info_label.setStyleSheet("color: #666; font-size: 11px; padding: 8px;")
   root.addWidget(info_label)
   ```

5. **添加stretch（第118行）**
   ```python
   root.addStretch(1)
   ```
   使页面内容紧凑，避免控件拉伸变形。

## 向后兼容性

- `scene_task_log`对象仍然存在（虽然隐藏），因此`scene_arena_mixin.py`中的日志调用不会报错
- 所有隐藏的控件仍然存在于`arena_control_panel`中，其他页面可以重新显示它们
- 信号连接保持不变

## 测试验证

```bash
cd /media/y/workdisk/project/MRS_ROBOT/openflex_ws
QT_QPA_PLATFORM=offscreen python3 test_scene_tasks_page.py
```

## 预期效果

- ✅ 页面文字减少50%以上
- ✅ 布局更紧凑，不再有大片空白日志区域
- ✅ 用户能更快理解页面用途
- ✅ 交互流程更清晰合理
- ✅ 保持向后兼容性

## 后续建议

如果用户需要查看场景/任务配置的运行日志，可以考虑：
1. 在【仿真控制】页面显示统一的运行日志
2. 或者在【数据采集】页面显示采集相关的所有日志
3. 使用状态栏或toast通知显示重要的配置变更消息
