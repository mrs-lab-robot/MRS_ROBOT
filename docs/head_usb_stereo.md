# 头部 USB 双目相机

网页端新增的双目鱼眼球面显示与使用方法见
[网页鱼眼沉浸显示 MVP](网页鱼眼沉浸显示MVP.md)。

## 在当前电脑单独调试相机与 VR 网页

已通过 SSH 只读核对本体正在运行的链路：本地三个相机/图传 C++ 源文件、
网页入口、曝光接口与视频协议文件均与本体对应文件一致，整个 `MRS_VR/webxr/out/`
的 56 个文件汇总哈希也一致。调试直接使用本项目源码及现有网页，无需复制整套本体运行环境。

先只构建头部视觉包，不需要构建完整工作空间或启动 GUI：

```bash
cd openflex_ws
source /opt/ros/humble/setup.bash
if [[ -f ../MRS_VR/.runtime/ros-deps/setup.bash ]]; then
  source ../MRS_VR/.runtime/ros-deps/setup.bash
fi
PATH=/usr/bin:/bin:$PATH colcon build \
  --base-paths src/openflex_head/openarmx_head_visio_h264 \
  --packages-select openarmx_head_vision_h264 --symlink-install \
  --cmake-args -DBUILD_TESTING=OFF \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3
cd ..
```

包依赖 ROS Humble、`cv_bridge`、OpenCV、FFmpeg 开发库与 `v4l2-ctl`。
缺少 `cv_bridge` 时可安装系统包 `ros-humble-cv-bridge` 后重新构建。
网页 Python 依赖见 `MRS_VR/README.md`，ROS 节点和曝光 API 使用系统 Python。

把 USB 双目相机接到当前电脑，在项目根目录运行：

```bash
./MRS_VR/start-head-camera-debug.sh
# 多相机时可显式选择：
# ./MRS_VR/start-head-camera-debug.sh /dev/v4l/by-id/<相机设备>
```

启动器自动选择支持 3840×1080 MJPEG 的设备，启动 `cam_head`、
`head_stereo_exposure`、`vr_video_head` 与原有 HTTPS/WSS 服务。
参数模板为 `MRS_VR/config/head-camera-debug.example.yaml`，采集目标 60 fps，
VR 图传目标 30 fps、目标码率 24 Mbps、关键帧间隔 15 帧（约 0.5 秒）。保留 4 编码线程、
25 微秒分片间隔，以及曝光范围 3～166、亮度目标 80、仅调曝光不调增益。
图传在 MJPEG 解码前限帧；不延长曝光上限，避免降图传帧率时增加运动拖影。
以上为请求/目标值，实际帧率以设备协商和运行日志为准。

本地头部图传当前设置 `video_pixel_format: yuv420p`，输出 H.264 Baseline；
32 Mbps 对比出现卡顿后已恢复 24 Mbps，30 fps 与 15 帧关键帧间隔不变。
像素格式转换和编码器使用同一格式，
网页按 SPS 读取实际 H.264 profile。未配置该参数的其他视频流也默认使用 4:2:0。

相机原始 MJPEG 已取样确认为 4:2:2。此前设置 `yuv422p` 后，本机色条码流验证为
High 4:2:2 / 3840×1080 / 30 fps，但复杂照片的隔离 UDP 验证出现丢片。
用户随后在 PICO 4 Ultra 诊断页反馈：High 4:2:2 / 4:4:4 默认配置报告支持、
请求优先硬件报告不支持；当前 4:2:2 视频黑屏，收到和提交各 121 帧、输出 0 帧、
最大请求队列 1、输出耗时无数据。原“解码积压”提示实际由未输出帧数触发，
不能据此判断为普通请求排队或 CPU 吞吐不足；诊断页现已区分这两种情况。
因此恢复 4:2:0 配置；当前 PICO 的 4:2:2 解码路径没有产生画面，不能仅凭 API
支持结果认定兼容。实际内部解码路径尚未确认，4:4:4 尚未做实际播放测试。
已用隔离色条码流验证回退配置输出 Constrained Baseline / yuv420p / 30 fps；
回退后的真实头显显示待重启复测。

黑屏排查可在 PICO 原标签页打开 `/video-codec-check.html`：先检查候选 codec 配置，
再点击“接收当前头部视频”，直接检查发送端实际 SPS codec、解码支持与错误、
完整帧接收数、解码输出数及队列。该页独立于腕部视频，避免通道错误互相覆盖。
“优先硬件”只是 API 提示；配置支持、短时解码测试都不能证明持续低延迟硬解。
诊断页不发送本体控制指令、不改编码配置、不进入 XR；解码计时不包含相机与网络延迟。
已通过 JavaScript 语法检查、静态导出同步检查，以及电脑浏览器的格式查询和
独立合成 H.264 流接收验证；该验证不是 PICO 能力结论，仍需在头显运行诊断页。

电脑浏览器打开 `https://localhost:4443/`；头显与电脑联网后，打开
`https://<当前电脑局域网地址>:4443/` 并信任本机证书。在网页选择头部视角并开启视频，
默认使用 `/video/main` → 本机 UDP 5600，保持原有左右眼映射；网页“头部亮度”仍可调节。
按 Ctrl+C 停止这次启动的全部进程。

这个入口设置 `ROS_LOCALHOST_ONLY=1`、默认 Domain 92，关闭关节反馈，控制 UDP
发往本机调试端口 15100，采集桥使用独立的离线 socket。只运行相机视频链路。
需要同机 ROS 工具检查时，也应设置相同的 Domain 和 localhost 配置。
原本的整机 GUI 与 `start-webxr.sh` 启动方式保持原样。

可复制参数模板到 `.runtime/` 保存机器配置，通过 `MRS_HEAD_CAMERA_PARAMS` 指定；
修改采集帧率时，同步调整曝光控制的 `camera_fps`、曝光上限与图传 `target_fps`。
HTTPS 端口可通过 `MRS_VR_DEBUG_PORT` 修改，网页解释器可通过 `MRS_VR_PYTHON` 指定。
若依赖安装在单独的 ROS underlay，可用 `MRS_CAMERA_DEBUG_ROS_SETUP` 指定其环境脚本。

本机已完成该包构建；缺失的 `cv_bridge` 使用经官方包索引 SHA-256 校验的二进制包，
解包到忽略目录 `.runtime/ros-deps/`，由启动器加载，未修改系统安装。
已验证脚本语法、YAML 参数、无设备时退出提示，以及使用临时双目 JPEG 的
ROS 压缩话题 → H.264/OAR3 → WSS → 解码通路：HTTPS 返回 200，视频配置为
3840×1080 / `side_by_side`，两半图像顺序保持，采集接口为 offline。
验证进程已停止；结果在 `MRS_VR/.runtime/head-camera-debug-verification.json`。
目前未接入真实相机，未验证 USB 采集、实际 60 fps、曝光调节和头显沉浸式显示。

## 本体 GUI 使用

头部双目使用 3840×1080 MJPEG 采集，左右各 1920×1080。
相机支持的帧率以 V4L2 实际枚举和协商结果为准；本次接入使用 60 Hz。

将 `openflex_ws/src/openflex_vla/config/cameras/head_usb_stereo.example.yaml`
中的 `cameras.head` 合并到机器自己的完整相机配置中。真实设备路径仅保存在机器
profile 中；`video_device: auto` 会查找支持所需尺寸的设备。

在真机 GUI 的“传感启动”页启用头部相机并选择“显示”，然后点击“启动相机”。
只查看头部时，可关闭其他相机的启用和图传选项。勾选头部“图传”并点击
“启动图传”，再打开现有 VR 网页，在头部视角中查看视频。

采集节点只发布 `/cam_head/color/image/compressed`，GUI 使用原生 Qt JPEG 解码，
将头部双目图的两半交换后按左眼、右眼顺序预览。GUI 预览沿用约 10 Hz 的刷新上限，
不改变采集帧率或原始相机话题。
头部 VR 图传复用压缩话题，使用 5600 端口、H.264、`side_by_side` 布局、
目标 30 fps、24 Mbps、YUV420P、15 帧关键帧间隔、4 个编码线程和 25 微秒的分片发送间隔；关闭额外补边，保留可见尺寸
3840×1080。其他相机的原有默认参数保持不变。

网页视频客户端将布局传给场景：当前头部相机的原始眼序为右眼在前、左眼在后，
默认左眼使用拼接图右半幅，右眼使用左半幅，可用“交换左右眼”调整。
桌面非 XR 视图使用逻辑左眼图像。头部双目平面与沉浸模式共用鱼眼采样和显示参数，
平面采用针孔透视投影，在原有 16:9 画框中显示正前方的矩形视场，显示框宽度为 2.1，保持原位置。
平面水平视场上限为 90°，并按两眼有效图像边界共同裁剪以避免黑角，边缘视野相应减少；
未标定时仍可能有残余畸变。沉浸仍使用原球面显示。GUI 仍按左眼、右眼顺序拼接原图预览。
腕部和单目流继续使用原有直接贴图。

启动和停止仍由 GUI 管理。停止相机前先停止依赖它的图传，再释放采集设备。
仅运行视频通道不启动运动控制。本功能不提供双目标定、深度图或自动校正安装姿态。

构建前端：在 `MRS_VR/webxr/` 使用 Node.js >= 20.19.0 执行 `npm ci`、
`npm run build`，将生成的 `out/` 部署到本体相应目录。GUI 是 Python 源码；
相机 launch 与图传节点修改后，需更新对应 ROS 2 工作空间的安装内容。

头部 USB 双目启动时同时运行 `head_stereo_exposure`，复用原有 V4L2 曝光控制。
默认 `auto` 模式先让相机自动曝光 1.5 秒，再由程序持续测光和调节曝光时间。
压缩图像在测光前限频，并缩小为灰度图解码；两眼分别测光，按较亮的一眼调整，
任一眼大面积接近纯白时优先降低曝光。设备只暴露一组标准曝光控制，因此不提供
独立的左右眼曝光调节。

网页 VR 的本体面板保留“头部亮度”加减按钮，并提供“曝光设置”页：

- 自动 / 固定切换：默认自动；切换到固定时沿用当前曝光时间，自动测光不再改写时间。
- 目标亮度：40～160，默认 80；自动模式下生效。
- 固定时间：以 0.1 ms 为步长，固定模式下生效。
- 自动下限 / 上限：约束自动调节范围，下限必须小于上限。
- 检查间隔：0.1～2.0 s，默认 0.5 s。
- 调整步长：0.1～2.0 ms，默认 0.6 ms。

滑块拖动时显示预览数值，松开后下发；设置页显示实际曝光读回值。
固定模式下自动参数不可操作；返回自动后保留原有目标与范围并继续闭环调节。
固定曝光只固定曝光时间，不保证固件内部增益和环境变化时画面亮度不变。
设置在退出网页后继续生效；重启相机时恢复机器 profile 的初始配置。
网页 `/api/head-exposure` 将一次设置原子地写入 ROS 参数，拒绝无效模式、越界时间和倒置上下限。

机器 profile 的 `cameras.head.exposure_control` 可配置 `mode`（默认 `auto`）、
`fixed_exposure_ms`（默认 8.0），以及原有初始目标、曝光范围、防闪烁频率和测光间隔。
60 Hz 时当前硬件可用范围为 0.3～16.6 ms；程序同时按实际设备控制范围约束参数。
防闪烁默认 50 Hz。本相机实测会覆盖标准增益写入，因此 `control_gain` 默认 false，
软件只调曝光时间。确认设备支持后可设为 true，按 `min_gain` / `max_gain` 约束。
`enabled: false` 在重新启动相机后停用软件曝光管理。

## 双目鱼眼标定

使用10×9方格、每格10 mm金属板的采集、求解、独立验证及离线映射流程，见
[头部双目鱼眼标定](head_fisheye_calibration.md)。入口为 `./scripts/head-calibration.sh`。
