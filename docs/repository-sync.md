# 主仓仅同步 main

真机本地主仓仅保留 `main`，跟踪 GitHub 的 `origin/main`；
本地主仓与远端主仓均不再保留 `test`、`test2`、`future_vr` 等开发分支。

本次 main 合并了原真机集成版 `3bce0bf` 的可发布真机软件，
以及远端 future_vr 后续至 `743bb3c` 的双目配准与本体显示改动。
原本机完整历史含备份和超大文件，不再作为推送历史；
原分支历史、工作区补丁和被更新文件保存在本机 `.runtime/` 恢复目录。

本次提交不上传仿真改动、模型、媒体资产、APK、网页构建产物、地图或备份。
远端原有仿真与资产文件继续保留；相关真机本地额外文件保留但不参与同步。
独立语音仓 `MRS_ROBOT_voice/` 继续使用自己的 main 和独立环境，
不随主仓拉取或推送，配套源码版本为 `5a2f1f7`。

本仓配置 `pull.ff=only`、`push.default=simple`：

```bash
git switch main
git pull --ff-only
git push
```

出现分叉时先核对提交，不强制覆盖。运行日志、地图、备份、WebXR 导出、
额外 VR 资产和 Python 安装元数据通过 `.gitignore` 排除；
已在历史中受跟踪的远端原有文件不会因此被删除。

Git 提交一致代表受跟踪源码一致。正在运行的 Python 进程、编译安装副本
和网页静态导出需要分别部署验收，不会因分支同步自动更新。
