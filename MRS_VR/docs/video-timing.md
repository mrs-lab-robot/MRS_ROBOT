# VR T0–T5 时间诊断

诊断版本在 test2 工作目录中维护，不修改相机、码率、曝光或控制协议。源码清理沿用原球面沉浸和固定透视平面显示。

## 记录定义

| 字段 | 含义与时钟 |
|---|---|
| t0 | H.264包携带的ROS源图发布时间，机器人Unix毫秒；不是曝光时刻 |
| t1 | 二进制WebSocket消息回调开始处理时，头显performance.now毫秒；不等于网卡到包时刻 |
| t2 | 提交该帧给VideoDecoder之前的头显单调时刻 |
| t3 | 解码输出回调开始处理该VideoFrame时的头显单调时刻 |
| t4 | Canvas2D.drawImage返回后的头显单调时刻；不包含GPU异步完成时间 |
| t5 | 可见XR视频mesh的onBeforeRender第一次使用该Canvas帧时的头显单调时刻；不是屏幕发光 |

每帧按视频源时间戳关联，不按回调顺序猜测。t5只记录一次，左右眼重复绘制不重复计数。未走到的阶段保留null：例如等待关键帧、解码重置、Canvas帧被新帧覆盖，不能填零或伪造时间。

T1–T5之间直接相减。T0与头显的单调时钟不同，使用独立诊断服务的/clock进行五次往返校时，选网络往返耗时最小的一次。

    offset = ((serverReceive - clientSend) + (serverSend - clientReceive)) / 2
    error ≈ ((clientReceive - clientSend) - (serverSend - serverReceive)) / 2
    receiveAge = t1 + offset - t0
    renderAge  = t5 + offset - t0

每30秒刷新校时，超过60秒未校时则帧龄为null，其他同钟耗时仍可用。error是近似网络误差，不能代替硬件同步；负帧龄也保留，便于识别校时问题。

解码耗时t3-t2包含解码排队、解码执行和回调调度，不能标为纯硬件解码耗时。XR FPS来自可见XR会话的更新回调间隔；退出、遮挡或模式切换会重置间隔基线，不代表面板实际刷新频率。

## 数据与入口

每秒汇总各路视频的接收帧龄、提交前等待、解码、Canvas、待渲染时间、提交时帧龄、队列深度及XR帧间隔的中位/P95/最大值，并附原始T0–T5记录。完成渲染的帧立即归档，其他帧最多等待2秒再以缺失阶段归档；原始缓存最多360条，单路待解码关联最多180条。上传失败直接丢弃该批遥测，不阻塞视频或追补旧遥测。

诊断单独使用HTTPS端口4444，复用部署提供的证书，避免重启4443上的本体控制服务。源码中不写入机器地址或证书路径。浏览器由当前网页URL推导同主机4444。若证书尚未信任，先打开诊断服务页面按设备信任设置处理。

- 当前VR站点下的 `/video-diagnostics.html`：按秒查看并下载近期记录。
- 4444的 `/samples`：最新客户端汇总，包含serverReceivedMs供检查过期。
- 4444的 `/history`：最近120个上报批次，含原始T0–T5。
- `.runtime/video-diagnostics.jsonl`：持续JSONL，每份10MB，保留一个轮转文件；属于机器运行数据，不提交Git。

服务启动示例（路径由本机部署填写）：

    python -m server.video_diagnostics --cert "$CERT_PATH" --key "$KEY_PATH"

最多保留四个客户端的最新统计。诊断端口只提供时钟和统计，不包含相机、曝光或本体控制接口。没有上传图像。

## 本次冗余清理

移除始终隐藏的旧头部WorkspaceVideoSurface实例及其专用透视着色器，停止为它创建/更新头部纹理；腕部Surface保留。旧headWindowPerspectiveTangent函数随最后调用点一起删除，head-display.json中仅由它使用的perspective和view参数删除。侧栏尺寸、状态栏曲率及镜头模型仍有消费者，继续保留。之前已删除的displayAngularScale、perspectiveScale和重复source不恢复。

这项清理不改变沉浸1倍球面、平面110°取景、缩放/距离控制或左右眼映射。已有两套头部渲染器各自持有纹理的行为没有顺手重构，以免诊断同时混入更多性能改动。
