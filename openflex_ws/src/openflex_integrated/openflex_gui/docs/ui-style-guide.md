# OpenFlex GUI 统一 UI 风格规范

> 适用范围：控制台各页（真机整机控制、仿真配置、任务配置、传感启动、数据采集）。
> 数据来源：只读分析 `pages/control_page.py`、`pages/simulation_config_page.py`、`pages/scene_tasks_page.py`、`pages/sensors_page.py`、`pages/collection_page.py`、`workflow_ui.py`，并对照 `main_window.py` 的 `_apply_theme`（全局 QSS）与公共 helper。
> 参照基准：`control_page.py` 为最成熟写法；`simulation_config_page.py` 为任务书指定的“已对齐”页面，但其卡片形态与本规范不一致，见第 6 节。

本规范描述“新页面应该怎么写”。存量页面的差异见第 6 节，迁移不在本规范范围内。

---

## 1. 速查表

| 元素 | 标准写法 | 样式来源 |
|---|---|---|
| 页面标题 | `QLabel`，`objectName='pageTitle'`，**不调用 `setFont`** | 全局 QSS `QLabel#pageTitle` |
| 页面副标题 | `QLabel`，`objectName='pageSubtitle'`，`setWordWrap(True)` | 全局 QSS `QLabel#pageSubtitle` |
| 卡片容器 | `QFrame`，动态属性 `card=true`（见第 4 节） | 全局 QSS（待统一，见第 7 节） |
| 卡片标题 | `QLabel`，`objectName='cardTitle'`（15px 粗体） | 全局 QSS `QLabel#cardTitle` |
| 卡片说明 | `QLabel`，`objectName='cardCopy'`，`setWordWrap(True)` | 全局 QSS `QLabel#cardCopy` |
| 主按钮 | `self._button(text, 'primary')` | 全局 QSS `variant="primary"` |
| 次按钮 | `self._button(text, 'secondary')` | 全局 QSS 默认 `QPushButton` |
| 危险按钮 | `self._button(text, 'danger')` | 全局 QSS `variant="danger"` |
| 行内/清空类按钮 | `self._button(text, 'text')` | 全局 QSS `variant="text"` |
| 下拉框、输入框 | 不在 Python 中设样式，只用全局 QSS | 全局 QSS `QComboBox` / `QLineEdit` |
| 表单标签 | 普通 `QLabel`（无 objectName） | 页面背景色 |
| 状态灯 | `StatusDot` + `bind_status_label()`，灰/黄/绿/红语义（见第 3.7 节） | `StatusDot` 当前在 Python 中写死色值 |
| 日志面板 | `self._build_log_panel(...)`，标题统一为“运行日志” | 全局 QSS `standardLogTitle` |
| 页面骨架 | 外边距 `(28, 24, 28, 28)`，根布局间距 `14` | 代码 |

---

## 2. 页面骨架

```python
page = QWidget()
page.setObjectName('xxxPage')          # 如 sensorsPage、dataCollectionPage
root = QVBoxLayout(page)
root.setContentsMargins(28, 24, 28, 28)
root.setSpacing(14)
```

- 页面根对象名统一为 `<scope>Page`（驼峰）。
- 页头为一行：标题在左，页面级操作按钮在右（参考 `sensors_page.py` 的 `heading` 行）。页面没有页级操作时，不留空行。
- 页头下方直接接副标题，再接内容区。

---

## 3. 各元素规范

### 3.1 页面标题 `pageTitle`

```python
title = QLabel('传感启动')
title.setObjectName('pageTitle')
```

- **不在页面里调用 `setFont`**。字号、字重、颜色只在 QSS 中定义，单一来源。
- 文案为 2–4 个字的名词，不加句号，如“整机控制”“仿真配置”“任务配置”“传感启动”“数据采集”。
- 当前冲突：各页 `setFont(QFont('Sans', 22, Bold))` 与全局 QSS `font-size: 27px` 并存，且 22pt 约等于 29px。按样式表优先的 Qt 规则，实际渲染多半是 27px，但需要截图确认。字号以 QSS 为准，见第 8 节待决策项 1。

### 3.2 副标题 `pageSubtitle`

```python
subtitle = QLabel('按顺序完成 CAN、执行器检查，再启动整机控制。')
subtitle.setObjectName('pageSubtitle')
subtitle.setWordWrap(True)
```

- 一句话，说明“这页做什么、下一步做什么”。建议不超过 40 个字。
- 句内分隔用中文分号“；”，句末用“。”。
- 必须 `setWordWrap(True)`。`control_page.py` 漏写了，应补上。
- 页面状态变化时，副标题可以用 `setText` 动态替换（如 `main_window.py` 第 1695 行附近），但文案仍需保持一句话。

### 3.3 卡片

标准卡片结构：

```python
card = QFrame()
card.setObjectName('sensorCameraCard')
card.setProperty('card', True)           # 见第 4 节，替代 workflowCard
layout = QVBoxLayout(card)
layout.setContentsMargins(18, 16, 18, 16)
layout.setSpacing(10)
layout.addWidget(card_title('相机传感'))  # cardTitle
layout.addWidget(card_copy('选择帧率后启动。'))  # cardCopy
```

- 内边距：常规卡片 `(18, 16, 18, 16)`；紧凑信息卡（如采集状态条）`(12, 10, 12, 10)`。
- 卡片内间距 `8–10`；卡片之间的间距 `12`（网格列距 `12–16`）。
- **不再使用 `QGroupBox` 作为卡片**（见第 6 节 `simulation_config_page.py` / `scene_tasks_page.py`）。原因：`QGroupBox::title` 不支持字体属性，当前为此在页面 QSS 中对 `QGroupBox` 本体设 `font-size` / `font-weight`，存在向子控件继承的风险。
- 卡片标题用 `cardTitle`，卡片说明用 `cardCopy`，两者都不写颜色。

### 3.4 按钮

```python
self.btn_xxx_start = self._button('启动相机', 'primary')
self.btn_xxx_stop = self._button('停止', 'danger')
self.btn_xxx_stop.setEnabled(False)       # 初始状态在构建时设定
```

变体语义：

| variant | 用途 | 示例 |
|---|---|---|
| `primary` | 卡片或页面的主动作，每个区域最多 1 个 | 启动相机、开始采集、保存并质检 |
| `secondary` | 次要动作、刷新、选择文件、跳转 | 刷新状态、选择文件、前往数据采集 |
| `danger` | 停止、关闭、丢弃等会中断运行或丢失数据的动作 | 停止相机、停止采集、全部关闭 |
| `text` | 行内辅助动作，无边框 | 清空日志 |

规则：

- **一律使用 `self._button(text, variant)`**。直接写 `QPushButton('...')` 不带 variant，会落到默认的白底样式，且不会获得 `min-height` 以外的统一属性。现存 `collection_page.py` 4 处、`simulation_config_page.py` 1 处需要迁移。
- 按钮文案以动词开头，2–6 个字；“停止”“启动”“检查”“刷新”“保存”“丢弃”为首选动词。
- 同一卡片内按钮顺序：`primary` 在左，`danger` 在右（`addStretch(1)` 之后）。全部关闭类按钮放在最右。
- 对象名仅在测试或需要 QSS 精确定位时设置，格式为驼峰加 `Button` 后缀（如 `sceneTaskApplyButton`）。Python 属性名统一 `btn_<snake>`。

### 3.5 下拉框与输入框

- 样式只由全局 QSS 决定：`QComboBox` 最小高 34px、左右内边距 10px、边框 `#cbd7e5`、圆角 5px。
- **页面内不再为 `QComboBox`、`QLineEdit`、`QSpinBox` 单独写样式**。`workflow_styles()` 中为 `sensorsPage` / `dataCollectionPage` / `inferencePage` / `simulationConfigurationPage` 各写了一份 `min-height: 34px; padding: 0 9px; font-size: 12px` 的覆盖，与全局 QSS 的 `padding: 0 10px` 不一致，应删除其一，见第 8 节。
- 下拉框与输入框的显示文案用 `addItem(label, data)`，数据用 `data` 字段；默认值用 `findData(...)` 设置，不用硬编码索引。
- 输入框占位符用 `setPlaceholderText`，不要把提示文字当作默认值。
- 路径类输入框加一个 `secondary` 按钮，宽度 36px（“…”）或文字“浏览”。

### 3.6 标签与表单

表单布局统一为 `QGridLayout`：第 0 列为标签，第 1 列起为控件。

```python
form = QGridLayout()
form.setHorizontalSpacing(12)
form.setVerticalSpacing(10)
form.addWidget(QLabel('运行机器'), 0, 0)
form.addWidget(self.simulation_target_combo, 0, 1)
```

- 表单标签是普通 `QLabel`，**不给对象名、不写颜色**。
- 说明性的灰色文字用 `cardCopy` 或 `pageSubtitle`，不要用内联颜色。
- 只读路径展示用 `setTextInteractionFlags(Qt.TextSelectableByMouse)`。

### 3.7 状态灯

标准实现为 `StatusDot`（`main_window.py` 第 589 行）加 `bind_status_label()`，状态文字用 `statusText` 对象名：

```python
self.dot_can = StatusDot()
self.dot_can.bind_status_label(self.can_status_text, {
    'idle': '待启动', 'running': '通道在线', 'error': '接口异常',
})
```

语义统一如下，颜色只允许出现在 `StatusDot` 内部（见第 7 节）：

| 颜色 | 状态 | 含义 |
|---|---|---|
| 灰 `#888888` | `idle` | 未启动、未检测、待启动 |
| 黄 `#f1c40f` | `pending`（需新增） | 检查中、连接测试中、等待确认 |
| 绿 `#2ecc71` | `running` | 运行中、在线、已就绪 |
| 红 `#e74c3c` | `error` | 异常、失败、连接断开 |

- 条件检查项（如采集页的“整机控制 / 相机 / 雷达 / 定位”）同样用 `StatusDot`。现状的蓝色 `#2f80ed`（`ready`）和琥珀色（`missing`）只作为文字色保留，不再用作状态语义。
- 不再使用 `QLabel('● 未检测')` 配 `setStyleSheet('color: ...')` 的方式。

### 3.8 间距与布局模式

- 页面外边距：`(28, 24, 28, 28)`。`sensors_page.py` 的 `(28, 22, 28, 24)` 与 `collection_page.py` 的 `(28, 22, 28, 20)` 属于偏差。
- 根布局间距：`14`。`control_page.py` 用 `18`，属于偏差。
- 布局模式（三选一，按页面复杂度）：
  - 单列纵向：配置较少的页面（仿真配置、任务配置）。
  - 双列网格：左为配置、右为状态，`columns.setColumnStretch(0, 3)`、`(1, 2)`，参考 `collection_page.py`。
  - 分栏：`QSplitter`，仅用于控制页这类需要用户拖拽的场景。
- 卡片内单行操作区：`[状态灯][状态文字][stretch][按钮组]`。
- 日志面板始终位于页面底部，`addWidget(panel, 1)` 撑满剩余高度。

### 3.9 日志面板

```python
panel, self.xxx_log, _ = self._build_log_panel(
    '运行日志', 'xxxLogCard', 'xxxLog', '运行输出将在这里显示。',
)
```

- 标题统一为“运行日志”。现存的“仿真运行日志”“运行诊断”“诊断日志”“传感器日志”需要统一，见第 6 节。
- 占位文字说明“这里会显示什么”，不写操作指引。

---

## 4. 命名约定

| 对象 | 规则 | 示例 |
|---|---|---|
| 页面根 | `<scope>Page`（驼峰） | `sensorsPage`、`dataCollectionPage` |
| 卡片容器 | `<scope><Name>Card`（驼峰） | `sensorCameraCard`、`dataSourceGroup...` |
| 卡片属性 | 动态属性 `card=true` | 统一替代 `workflowCard` |
| 标题 / 说明 | 固定对象名 `pageTitle`、`pageSubtitle`、`cardTitle`、`cardCopy`、`statusText` | 不另造 `sensorTitle` 之类 |
| 按钮对象名 | 驼峰 + `Button` 后缀（仅需要时设置） | `sceneTaskApplyButton` |
| Python 属性 | 按钮 `btn_<snake>`，状态灯 `dot_<snake>`，下拉 `combo_` 或 `<scope>_combo` | `btn_camera_ros`、`dot_vr` |
| 下拉/输入框对象名 | 驼峰，无固定后缀，但需与字段名一致 | `sensorCameraProfile`、`dataRepoId` |

- 不为对象名以外的样式（如颜色、字号）建立对象名。样式只通过 QSS 对象名或动态属性选择器应用。
- 现存偏差（不要求马上改）：`dataCollectionControls`（缺 `Card` 后缀）、`controlWorkflow`、`sensorStatusRefresh`（缺 `Button` 后缀）。

---

## 5. QSS 归属

当前有两处样式表：

1. **全局**：`main_window.py` 的 `_apply_theme()`（白天/夜间两段，约第 2150–2770 行）。包含页面标题、卡片标题、按钮变体、下拉框、状态文字、表格和导航。
2. **页面级**：`workflow_ui.py` 的 `workflow_styles(night)`，在 `_apply_theme()` 末尾拼接（约第 2762 行）。包含各页的 `QLineEdit`、`QComboBox`、`QGroupBox`、灰色说明文字、进度条和状态色。

规范：

- 新的页面组件样式**只写在 `workflow_styles()` 中**，并同时提供白天与夜间两套颜色。`main_window.py` 的全局 QSS 只保留导航、顶栏等外壳样式。
- 页面 Python 代码中**不写颜色**。允许的例外仅有 `StatusDot` 的状态色（如果保留 `setStyleSheet`，只能用动态属性 `state`，颜色仍在 QSS 中）。
- 卡片背景不再逐个列 `QFrame#objectName`，统一用 `QFrame[card="true"]` 选择器（见第 7 节）。

---

## 6. 现状差异清单

| 元素 | 现状 | 标准写法 | 涉及文件 |
|---|---|---|---|
| 页面标题 | 各页 `setFont(22pt)` 与 QSS 27px 并存 | 去掉 `setFont`，只用 QSS | 5 页全部 |
| 副标题 | `control_page.py` 未设 `setWordWrap` | 统一 `setWordWrap(True)` | `control_page.py` |
| 卡片容器 | 控制/传感/采集用 `QFrame`；仿真配置/任务配置用 `QGroupBox` | 统一 `QFrame + card=true` | `simulation_config_page.py`、`scene_tasks_page.py` |
| 卡片属性 | 两种：`workflowCard` 与 QSS 中的 objectName 白名单 | `card=true` 单一属性 | `workflow_ui.py`、`main_window.py` 约第 2302 行 |
| 按钮 | `collection_page.py` 4 处、`simulation_config_page.py` 1 处直接 `QPushButton` | 全部 `_button(text, variant)` | `collection_page.py`、`simulation_config_page.py` |
| 按钮命名 | 多数 `xxxButton`，`controlLayoutToggle`、`arenaDebugToolsToggle` 等类型后缀不一 | 按第 4 节统一 | 多页 |
| 下拉/输入框 | 同一控件有全局 QSS 和页面 QSS 两份（padding 10 vs 9） | 只保留全局 QSS | `workflow_ui.py::workflow_styles` |
| 状态灯 | 3 种实现：`StatusDot`、`● + setStyleSheet`、`● + property state` | 统一 `StatusDot` | `sensors_page.py` 8 处、`collection_page.py` 3 处 |
| 状态灯颜色 | `simulation_config_page.py` 手动写 `#e74c3c` 等覆盖 `StatusDot` 颜色；“就绪”在采集页为蓝色，在 `StatusDot` 中为绿色 | `StatusDot` 统一颜色，语义见 3.7 | `simulation_config_page.py`、`collection_page.py` |
| 内联颜色 | `#708096`、`#9aa4b2`、`#2f80ed`、`#dfe5ec` 等硬编码 | 全部移入 QSS | `sensors_page.py`（8 处）、`collection_page.py`（3 处） |
| 页面外边距 | `(28,24,28,28)` 与 `(28,22,28,24)`、`(28,22,28,20)` 并存 | `(28,24,28,28)` | `sensors_page.py`、`collection_page.py` |
| 根布局间距 | 18 / 14 / 12 并存 | 14 | `control_page.py`、`sensors_page.py`、`collection_page.py` |
| 日志标题 | “运行诊断”“仿真运行日志”“诊断日志”“传感器日志”“运行日志” | 统一“运行日志” | 多页 |
| 表单布局 | `QFormLayout`（仿真配置）与 `QGridLayout`（其他页）并存 | 统一 `QGridLayout` | `simulation_config_page.py` |
| 卡片内边距 | 18/16、18/14、12/10、18/17 并存 | 常规 18/16，紧凑 12/10 | 多页 |

---

## 7. 可复用元素与最小公共代码建议

仅建议，不要求马上落地。原则：只抽已经在两个以上页面重复出现的写法，不引入抽象基类。

### 7.1 直接复用（已存在）

- `MainWindow._button(text, variant)`（`main_window.py` 约第 8842 行）：所有页面按钮的唯一入口。
- `MainWindow._build_log_panel(...)`（约第 8792 行）：所有页面日志面板的唯一入口。
- `StatusDot` + `bind_status_label()`（第 589 行）：状态灯的唯一实现。

### 7.2 建议新增（最小集）

建议新增 `openflex_gui/ui_kit.py`，只包含 4 个函数（实际可直接复用 `workflow_ui.py` 现有的 `label()` 与 `card()`，两者语义已接近）：

```python
def page_title(text: str) -> QLabel: ...        # objectName=pageTitle, 无 setFont
def page_subtitle(text: str) -> QLabel: ...     # objectName=pageSubtitle, wordWrap
def card(name: str) -> tuple[QFrame, QVBoxLayout]: ...  # card=true, 18/16 margins, spacing 10
def card_title(text: str) -> QLabel: ...        # cardTitle
def card_copy(text: str) -> QLabel: ...         # cardCopy, wordWrap
```

`ui_kit.py` 而不是放进 `main_window.py`，因为 `main_window.py` 已超过 1000 行的硬性上限（当前 11001 行），不应继续增加职责。

### 7.3 QSS 改动（小范围）

- 卡片背景改为 `QFrame[card="true"]` 一条规则，替代 `_apply_theme()` 中按 objectName 逐个列出的白名单（约第 2302–2312 行）。
- `StatusDot` 颜色改为动态属性：`QLabel[state="running"]` 等规则写在 QSS 中，`set_state()` 只设置属性，不再拼接 hex。新增 `pending` 状态（黄色）。

---

## 8. 待决策项与代码坏味道

以下问题需要用户确认后再动手。本次分析未修改任何代码。

1. **页面标题字号**：QSS 27px 还是 22pt（约 29px）？建议以 QSS 为准，并截图确认当前实际渲染后定稿。
2. **卡片形态**：统一为 `QFrame + card=true`（推荐，与控制页、传感页、采集页一致），还是保留 `QGroupBox`？后者需要改写仿真配置页与任务配置页。
3. **死代码**：`workflow_ui.py` 中的 `build_sensors_page()` 与 `build_collection_page()` 没有任何调用方（实际页面由 `main_window.py` 的 `_build_sensors_page()` 和 `pages/*.py` 构建）。它们与 `pages/` 下的实现重复，属于**冗余**与**晦涩**。建议删除，保留 `label()` 与 `card()` 作为 `ui_kit.py` 的种子。
4. **`main_window.py` 超过 1000 行**：当前 11001 行，超出动态语言 1000 行的硬性指标，且承担了大量样式与页面构建。建议把 `_apply_theme()` 中的组件样式迁出，并逐步把页面构建迁到 `pages/`。
5. **全局 QSS 白名单**：卡片背景依赖 objectName 列表，新增卡片若不改全局 QSS 就没有底色，属于**脆弱性**。见 7.3。
6. **两处 QSS 重复**：`QComboBox`、`QLineEdit`、`pageTitle` 同时出现在 `main_window.py` 与 `workflow_ui.py`，属于**冗余**，可能出现 padding 等数值不一致。
7. **`sensors_page.py` 构建顺序**：`device_row` 创建后又 `removeWidget(camera_card)`，`video_card` 先 `setParent(camera_card)` 再隐藏，`processing_row` 嵌套进雷达卡片。这些写法依赖 Qt 的父子关系与调用顺序，属于**晦涩性**与**脆弱性**。本次只读，建议在该页整理时一并重构。
8. **状态颜色语义**：“就绪”在采集页为蓝色、在状态灯中为绿色，需要确认以哪种为准（推荐绿色用于运行与就绪，蓝色只做强调）。

---

## 9. 自检

- [x] 标题（pageTitle）
- [x] 副标题（pageSubtitle，含文案风格）
- [x] 卡片标题与卡片容器（cardTitle、card=true）
- [x] 按钮（primary / secondary / danger / text，命名与顺序）
- [x] 下拉框与输入框
- [x] 标签与表单布局
- [x] 状态灯（语义、实现、颜色来源）
- [x] 间距与布局模式（页面边距、卡片内边距、三种布局）
- [x] 命名约定
- [x] QSS 归属（全局与页面级，白天与夜间）
- [x] 可复用元素清单（已有 3 个、建议新增 4 个函数、QSS 小改动 2 处）
