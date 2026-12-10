# 预定义动作 bridge

供 MRS 控制台和独立 Pipecat 语音应用使用的 ROS 2 Humble 包。统一执行头部、手臂、夹爪、底盘短移和示教动作回放；语音仓只通过 Unix socket 请求，不导入 ROS，也不直接发布关节或速度命令。

## 已支持动作

| 类别 | action |
| --- | --- |
| 头部 | `head_nod`、`head_shake`、`head_home` |
| 手臂 | `arm_up`、`arm_down`、`arm_home`，可加 `_left` / `_right` 后缀 |
| 夹爪 | `gripper_open`、`gripper_close`，可加 `_left` / `_right` 后缀 |
| 底盘 | `move_forward`、`move_backward`、`move_left`、`move_right`、`turn_left`、`turn_right`、`move_stop`、`move_forward_far`、`move_backward_far` |
| 示教回放 | `POST /motions`，`motion` 为动作库键名 |

所有动作共用同一个活动任务：同一时间只执行一个动作，统一支持取消和结果反馈。头部仍保留原来的 `gesture` 请求格式兼容。

## 接口

Unix socket 上的 HTTP JSON，不开放 TCP：

- `GET /status`：`ready`、`detail`、`active_request`、`capabilities`、`vr_locked`、`motions`
- `POST /actions`：`{"request_id": "...", "action": "arm_up_left"}`，或旧格式 `{"request_id": "...", "gesture": "nod"}`
- `POST /motions`：`{"request_id": "...", "motion": "抬起左臂", "speed": 1.0}`
- `POST /cancel`：`{"request_id": "..."}`，`null` 表示当前动作

请求阻塞到终态：`completed`、`cancelled`、`failed`、`rejected`、`unknown`。进程内保留最近 32 个请求标识用于幂等；调用方结果未知时不得重新提交动作。

## 就绪与安全

- 每次请求重新检查 `/joint_states` 新鲜度、相关控制器 `active` 状态和头部命令发布者。
- 底盘和手臂动作在 `/cmd_vel` 观察到其他发布者（VR 遥操作）时拒绝；底盘动作限速 `vx<=0.12 m/s`、`vy<=0.10 m/s`、`wz<=0.5 rad/s`，单次不超过 1.5 秒，到点发送零速度。
- 手臂和夹爪按关节限位分步下发，8 个值顺序为 `[joint1..joint7, finger_joint1]`；缺少关节状态、失去控制器或超时返回 `failed`，并请求保持当前测量位置。
- 示教回放读取 `motions_dir`（默认沿用现有 `/home/1024201092WYH/respeaker_fw/motions`）的 `index.json` 和动作 JSON，按 50 Hz 线性插值，裁剪首尾静止段；超出关节限位的动作直接拒绝。
- 取消是“请求保持”，不是整机急停；失去状态或控制权时不能保证本体已停稳。异常时应使用控制台急停。

## 启动

在主仓 ROS 工作空间：

```bash
colcon build --packages-select openflex_action_bridge
source install/setup.bash
mkdir -p "$XDG_RUNTIME_DIR/mrs-head-actions"
chmod 700 "$XDG_RUNTIME_DIR/mrs-head-actions"
ros2 run openflex_action_bridge action_bridge --ros-args \
  -p socket_path:="$XDG_RUNTIME_DIR/mrs-head-actions/bridge.sock"
```

旧的 `ros2 run openflex_action_bridge head_actions ...` 入口仍保留。示例参数在 `config/head_actions.example.yaml`；旧的 `controller` / `command_topic` 参数名仍可覆盖头部配置。socket 父目录必须属于当前用户且权限为 `0700`；socket 已存在时需先确认旧进程退出。

## 控制台示教与回放

控制台不再调用 `~/respeaker_fw/motion_recorder_daemon.py`、`motion_player.py` 或 `motion_lib.py`：

- 录制：`ros2 run openflex_action_bridge motion_recorder`，stdin 协议仍为 `start` / `stop` / `quit`，输出 `READY`、`SAVED ...`、`EMPTY`。
- 回放：`ros2 run openflex_action_bridge motion_play --socket <socket> --name <key> --speed 1.0`；SIGTERM 会请求 bridge 取消。

动作库数据仍由控制台保存到原目录，格式不变。

## 限制

- 当前手臂/夹爪执行路径对应 `left/right_forward_position_controller`；切换到灵巧手模式后对应控制器可能不同，bridge 会拒绝而不是猜测。
- 头部滑块面板空闲时不占控制权；VR/VLA 或其他头部发布者存在时拒绝头部动作；语音动作期间不要同时拖动面板。
- 不自动启动整机控制、不改变控制器配置、不提供整机急停。实机幅度、方向、跟随误差和停稳效果需现场验收。
