# 头部双目鱼眼标定

本流程使用本体已有 ROS Humble、系统 Python、OpenCV 和 NumPy。无需 MATLAB、Conda 或 pip 安装。
从主仓库根目录运行 `./scripts/head-calibration.sh`。入口固定 `PYTHONNOUSERSITE=1`，避免用户目录
NumPy 与系统 OpenCV 的 ABI 冲突。命令中的会话名可自行更换，但同一批次应保持一致。

## 标定板与环境

- 金属棋盘是 **10 列 × 9 行方格**，每格 **10 mm**；程序使用 **9×8 内角点，共72点**。
- 模板：`openflex_ws/src/openflex_head/openarmx_head_visio_h264/config/checkerboard_10x9_10mm.example.yaml`。
- 核对格长和板面平整度，避免反光，保留外围白边。图案仅100×90 mm，需先确认近距离和外围都能看清。
- 本体相机保持固定；移动标定板，改变位置、距离、倾角，每次停稳后拍摄。
- 采集与后续使用保持相同分辨率和对焦状态。调整光照与曝光，使黑白边界清楚。
- 原始输入是 `/cam_head/color/image/compressed`，SBS 3840×1080，每眼1920×1080。
  相机驱动原样发布设备 JPEG；不要从经纬纹理、H.264 或网页截图标定。
- 本机 ROS 配置放在忽略目录 `.runtime/head-calibration/environment.sh`，可设置
  `ROS_DOMAIN_ID`、`ROS_LOCALHOST_ONLY`。与相机发布节点一致即可；通用代码不硬编码本机域。
- 保存的消息时间戳是当前驱动的主机发布时间，不能当成硬件曝光时间；同帧SBS也不能证明硬件曝光同步。

## 1. 环境检查与试拍

```bash
./scripts/head-calibration.sh check
./scripts/head-calibration.sh probe --session metal-10mm-01
```

试拍保存到 `.runtime/head-calibration/metal-10mm-01/probe/`：

- `sbs.jpg`：相机原始JPEG；
- `source-first.png`、`source-second.png`：原始左右半幅，此时不声称它们对应哪只物理眼；
- `corners.jpg`：检测结果与起止角点编号；
- `probe.json`：尺寸、时间戳、亮度、角点数与环境信息。

短暂遮住物理左镜头并重新试拍，观察哪半幅被遮挡，以确认眼序；然后移开遮挡。
若物理左镜头在原始图的右半幅，使用 `--source-order right-left`；反之使用 `left-right`。
现有显示配置使用了左右交换，但仍须现场确认。以下例子假设确认后为 `right-left`。

## 2. 采集训练数据

```bash
./scripts/head-calibration.sh capture --session metal-10mm-01 \
  --source-order right-left --split train --count 80
```

默认手动采集：每摆好一个静止姿态，在运行命令的终端按 Enter；输入 `q` 再按 Enter结束。
只有两眼都识别到72个角点才保存。若跳过，检查 `train/latest-corners.jpg`。
编号首尾角点在左右图必须对应同一个物理角点，不能左右相差180°。
可以重复运行命令追加，不覆盖已保存图像；`--count`指本次新增数量。

需要自动采集时添加 `--auto --interval 1`。自动模式要求连续检查时角点稳定，并跳过与最近已存姿态
近似相同的图像；它不能代替人工检查拖影、曝光和数据多样性。摆好后停留数秒，确认终端出现 `SAVED` 再移动。
采集通过ROS订阅复用现有相机，不再次打开USB设备，不发送本体控制指令。

覆盖中心、左右、上下和四角，以及不同距离、左右和上下倾斜约20～40°。
既要有较大的棋盘，也要有较小的棋盘。不要用大量相同姿态填满数量。
板子靠近失焦、退远又检测不到时，应换更大的板，而不是降低图像质量要求。

## 3. 单独采集验证数据

```bash
./scripts/head-calibration.sh capture --session metal-10mm-01 \
  --source-order right-left --split validation --count 20
```

重新摆出不同姿态，验证图不参与求解。`validation/`与`train/`分开保存。
两组均保存原始拼接JPEG、左右PNG、时间戳和`pairs.jsonl`；会话中的板参数与眼序不能中途改变。

## 4. 求解与验证

```bash
./scripts/head-calibration.sh solve --session metal-10mm-01
./scripts/head-calibration.sh validate --session metal-10mm-01
```

求解先分别拟合鱼眼内参，再固定内参求双目外参。默认至少需要20对可用训练图，建议完成约80对。
使用OpenCV鱼眼模型，不调用普通针孔标定；坐标单位为米，外参约定为 `X_right = R @ X_left + T`。
输出 `calibration.json`：K/D、R/T、R1/R2/P1/P2/Q、模型、分辨率、眼序、板参数、版本、逐图误差、
训练编号、角点覆盖范围、已观测最大角度、模型单调角域及基线。透视验证相机使用配置中的明确水平视场
`perspective_horizontal_fov_deg`（默认约110.07°），避免自动估计输出焦距退化造成虚假的低误差。
若需明确排除有问题的训练图，可加 `solve --exclude 0003 0017`；排除记录写入结果。
不按误差自动删除图像。求解错误、误差异常时，先检查角点编号、清晰度、板尺寸及边缘覆盖再补拍。

验证只读取`validation/`，输出：

- `validation-report.json`：中央透视有效图内的纵向误差、实际评估点数、各图有效点数、原鱼眼图上的
  重投影误差，以及由左眼姿态和R/T预测右眼角点的误差；
- `validation-results/*-rectified.jpg`：带水平参考线的左右透视校正图。

默认数值门槛是至少10对验证图、纵向误差中位数≤0.5像素、95%分位数≤1像素、右眼预测RMS的95%分位数≤1像素，
且每对至少20个角点在两眼透视输出中均可见。有效视野外的点不混入中央透视纵向统计，逐图计数会明确记录。
数值检查不通过时 `validate` 返回退出码2，图和报告仍保留。这些是工程起步门槛，并非完整验收标准。
还需人工核对物理眼序、实际镜头间距、边缘残差、覆盖范围、不同数据子集的参数稳定性以及头显效果。
经纬图不能直接套用透视图的“同点同一行”验收规则。

## 5. 导出离线映射

```bash
./scripts/head-calibration.sh export-maps --session metal-10mm-01
```

输出 `maps/perspective.yml.gz` 与 `maps/equirectangular.yml.gz`，可由OpenCV FileStorage读取，包含
`map_x`、`map_y`及输入输出尺寸。默认输出与输入同分辨率SBS，输出逻辑眼序统一为左眼在前。
经纬图目标范围为每眼160°×120°，采用校正后的方向反投影到原始鱼眼；有效范围外填黑，另存有效像素掩码。
鱼眼径向模型失去单调性之后的角度也会填黑，避免把折返的投影当成有效图像。模型单调性并不证明外圈精度；
观察角域之外仍属于外推，需补足外围数据并验收。
映射已包含眼序处理，后续接入时不能再次交换；姿态、分辨率、输出视场或裁剪改变后必须重新生成。

**导出不等于部署。当前VR节点尚未增加对这些文件的加载接口。**本次准备采集、求解、验证与离线映射，
没有切换正在运行的图传。取得并验收真实参数后，再将模型/映射接入C++图传节点，定向构建，验证帧率、延迟、
黑边及头显显示，并保留原配置回退路径。未验证的数据不能标记为正式标定。

## 数据和交付边界

原图、机器环境、标定参数与映射都在主仓库 `.runtime/` 忽略目录中，不提交Git。
采集断开后已经保存的图像保留，可使用同一会话和相同参数继续追加。
MATLAB不是运行依赖；如需MATLAB复核，可复制同一套原始左右PNG到有Computer Vision Toolbox的电脑。
MATLAB鱼眼模型与OpenCV不同，不能直接复制鱼眼畸变系数。
