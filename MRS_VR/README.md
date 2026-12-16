# MRS_VR 网页 VR

此目录同时保存 WebXR 开发源码、Python 后端和已部署的静态网页。

- `server/`：HTTPS/WSS、输入转换、ROS 关节反馈与桌面采集接口。
- `video/`：OAR3 H.264 重组与浏览器视频转发。
- `webxr/src/`：TypeScript/TSX 页面、VR 场景、视频客户端和交互逻辑。
- `webxr/ui/`：UIKitML 界面源码和静态界面 JSON。
- `webxr/public/`：字体、模型、音频等网页资源。
- `webxr/scripts/`：资源优化、界面编译及资源生成脚本。
- `webxr/package.json`、`package-lock.json`：前端依赖、锁文件和构建命令。
- `webxr/out/`：保留的已部署网页快照。后续构建产物默认忽略。
- `.runtime/start-webxr.sh`：启动后端，供 GUI 或用户服务调用。
- `pyproject.toml`：Python 包配置和测试依赖。
- `requirements.txt`：已部署后端的直接 Python 依赖版本。

## 前端构建

需要 Node.js >= 20.19.0 和 npm。从本目录进入前端工程：

```bash
cd webxr
npm ci
npm run build
```

构建先执行 `scripts/optimize-assets.mjs`，优化模型，
将 `ui/` 中的 UIKitML 编译到 `public/ui/` 并复制静态界面 JSON，
随后由 Next.js 静态导出到 `out/`。开发模式使用 `npm run dev`。
`public/ui/` 是生成目录；手工维护的界面 JSON 应放在 `ui/`。

## 本体部署

启动器加载相邻 `openflex_ws/install/setup.bash` 和 ROS 2 环境，
使用本目录的 `.venv/` 启动后端，后端提供 `webxr/out/` 中的网页。
TLS 证书和私钥需单独准备为 `.runtime/robot-cert.pem` 与
`.runtime/robot-key.pem`，不纳入 Git。
ROS_DOMAIN_ID 应与本体、桌面 GUI 一致，由部署环境设置。

## 标定参数比较

正常 WebXR 可加载本机导出的标定 YAML；在仓库根目录使用
`bash scripts/select-vr-calibration.sh A` 选择方案。
首次启用需重启头部图传并刷新头显页面；同一双目标定下切换 A～E 只需刷新页面。
采集、导出和比较步骤见 [VR 标定文件交付](../docs/vr_calibration_outputs.md)。

虚拟环境、node_modules、构建缓存、机器配置、证书、私钥、数据集、
运行日志和临时备份副本不属于代码备份。本次整合保留原有运行逻辑；
源码与当前部署网页的重新构建一致性需另外验证。
