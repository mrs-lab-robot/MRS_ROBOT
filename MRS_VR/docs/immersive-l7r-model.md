# 沉浸模式 L7R 夹爪模型（显示专用）

基准 1b34e78；平面模式、控制 URDF、控制器、IK、TCP、关节限位不变。

## 输入和零位

使用用户提供的 L7R.STEP（SHA256 89128f832ad20570e76910a66084ca765733fc4e3b51ec8e569ac1d5c4565cb5）。
59 个 CAD 实体中，仅提取每侧滑块、连接板、安装座、手指：局部 +Y 一侧 22/24/34/35；局部 -Y 一侧 23/25/30/28（0-based）。不包含外侧附属传感器、独立垫片、螺钉及固定主体。
以现有 hand.dae 的 155 x 9 x 5.5 mm 导轨、原滑块中心以及 URDF 手指关节零位为参照，CAD X 转局部 Y、CAD -Y 转局部 X、CAD Z 转局部 Z，网格以 mm 表示，已变换到 finger link 局部坐标。此安装关系是基于 CAD 导轨几何的推定，需真机静态核对。
原 joint1/joint2 仍分别沿局部 -Y/+Y 平移，mimic 关系、origin (0,+/-0.006,0.015) m、limit 0..0.044 m、TCP (0,0,0.08) m 不变。新指尖几何位置并非 TCP；新形状不能保证原实际指尖间隙不变，不通过改变行程或 TCP 补偿。以提取几何计算，零位夹持面名义最小间隔约 1.40 mm，满行程约 89.40 mm（非物理测量或碰撞验收）。

## 生成和部署

从仓库根目录，使用已安装 cadquery、numpy、trimesh 的 Python 环境执行（或者直接使用提供的两份 STL 和 manifest.json）：

    python MRS_VR/webxr/scripts/extract-l7r-fingers.py /实际路径/L7R.STEP MRS_VR/.runtime/l7r-fingers

在具备原导出脚本依赖（xacro、numpy、trimesh、Node meshoptimizer）、原仓库全部模型资源的环境执行：

    cd MRS_VR/webxr
    npm ci
    python scripts/export-robot-models.py --immersive-l7r ../.runtime/l7r-fingers
    npm run build

导出专用 `MRS_VR/.runtime/openflex-robot-immersive.urdf`，把集成模型的 150 mm 基座间距仅在显示 URDF 副本中改为 62 mm（保留原中点和姿态）。输出 `public/models/openflex-robot-immersive.glb` 与 `public/models/openflex-gripper-immersive.glb`，原 `openflex-robot.glb` 和 `openflex-gripper.glb` 不覆盖。新 URDF 含本机绝对 file URI，仅供显示检查；禁止作为控制/规划模型。运行原部署流程（后端需提供新 out）。控制台应出现 immersive-l7r-v1 / L7R-v1；若独立资源缺失，将警告并使用 legacy 模型，不能视作完成 L7R 验收。

GitHub 只提交生成源码和部署说明；输入 STEP、生成 STL/GLB、out 是本地资源，需部署者生成或复制，不能只 git pull。未执行完整前端构建及真机测试。新几何只用于沉浸显示，不改变平面模型与真实运动。启用前检查手指随动、原 TCP、62 mm 基座间距、与固定主体穿插和视觉一致性。
