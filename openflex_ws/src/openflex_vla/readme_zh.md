# OpenFlex VLA

本文档是 OpenFlex VLA 的正式中文入口说明，按一条完整链路组织：

1. 数据录制
2. 训练
3. 部署推理
4. 数据管理与链路检查

## 目录说明

| 包/目录 | 作用 |
| --- | --- |
| `openarmx_lerobot` | 整机录制、相机、VR 遥操作 launch |
| `lerobot_robot_openflex_follower_ros2` | LeRobot follower 到 OpenFlex ROS 2 话题桥接 |
| `lerobot_teleoperator_openflex_leader_ros2` | LeRobot leader 到 VR 示教数据桥接 |
| `lerobot_scripts` | 录制、回放、推理、转换、诊断脚本 |
| `config/schemas` | observation/action/schema 开关配置 |
| `config/cameras` | 相机 topic、序列号、尺寸、FPS、QoS 配置 |

## 环境准备

### 本地环境

每开一个新终端，先整段执行：

```bash
cd /path/to/MRS_ROBOT/openflex_ws
source /opt/ros/humble/setup.bash
source install/setup.bash

export OPENFLEX_WS=/path/to/MRS_ROBOT/openflex_ws
export OPENFLEX_VLA_DIR=$OPENFLEX_WS/src/openflex_vla
export OPENFLEX_SCHEMA=$OPENFLEX_VLA_DIR/config/schemas/chassis_lio_act_vel_base.yaml
export OPENFLEX_CAMERA_CONFIG=$OPENFLEX_VLA_DIR/config/cameras/cameras_config_30fps.yaml

# 常用日志目录
mkdir -p $OPENFLEX_WS/logs
```

采集启动脚本 `lerobot_scripts/lerobot-record-openflex.sh` 设置 `PYTHONNOUSERSITE=1`，
避免用户目录 `~/.local/lib/python*/site-packages` 中的包覆盖 LeRobot 环境依赖。
如果直接调用 Python 录制入口，也应设置此变量。若启动时出现
`RuntimeError: operator torchvision::nms does not exist`，先检查 `torch` 和
`torchvision` 是否来自同一个 LeRobot 环境，不要直接重装或升级依赖。


## Camera 和 Schema 说明

### Schema

当前常用 schema：

| 文件 | 适用场景 |
| --- | --- |
| `config/schemas/chassis_lio_act_vel_base.yaml` | 默认推荐。4 路 RGB，包含 base 相机。当前 Pi0.5 四路 RGB checkpoint 使用它。 |
| `config/schemas/chassis_lio_act_vel.yaml` | 3 路 RGB，底盘 observation 使用 LIO 位姿和速度，底盘 action 走 `/cmd_vel`。 |
| `config/schemas/obs_all_act_all.yaml` | 全量 observation/action，包含 depth。 |

当前推荐原则：

- 录制、训练、推理尽量使用同一份 schema。

### Camera Config

首先需要配置相机启动文件(仅需第一次配置)：
1、扫描机器人屏幕下方二维码获取相机SN码
2、打开`openflex_vla/config/cameras/cameras_config_30fps.yaml`文件，分别将`cameras:`下各相机的`serial_no:`字段信息改为扫码获取的SN码。

当前常用相机配置：

| 文件 | 适用场景 |
| --- | --- |
| `config/cameras/cameras_config.yaml` | 默认 15fps 配置，命名稳定。 |
| `config/cameras/cameras_config_30fps.yaml` | 30fps 录制/训练配置。 |

补充说明：

- `schema` 控制采哪些 observation/action、哪些相机启用、是否录 depth。
- `camera_config` 控制相机序列号、topic、尺寸、FPS、QoS。
- depth schema 必须同时满足：`enable_camera_depth:=true`、schema 里 `depth: true`、录制/推理端传入同一份 `camera_config`。
- Pi0.5 当前推荐 raw RGB，不依赖 `/cam_*/color/image/compressed` 转发。

---

## 1. 数据录制

### 1.1 启动机器人

启动机器人前确保can通道开启，可以使用OpenFlex控制台启动can通道。

普通录制，带base相机：

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  enable_base_camera:=true \
  camera_config:=$OPENFLEX_CAMERA_CONFIG
```

带地图定位：

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  camera_config:=$OPENFLEX_CAMERA_CONFIG \
  pcd_path:="${OPENFLEX_MAPS:?Set OPENFLEX_MAPS}/3d/map.pcd" \
  map_yaml:="${OPENFLEX_MAPS:?Set OPENFLEX_MAPS}/2d/map.yaml" \
  initial_pose:="[0.0,0.0,0.0,0.0,0.0,0.0]"
```

需要 depth：

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  enable_camera_depth:=true \
  camera_config:=$OPENFLEX_CAMERA_CONFIG
```
#### 启动机器人后先将立柱回零
 rviz2 -> add new panel -> 添加lift panel ->在面板上点击回零按钮
 
### 1.2 打开 VR 遥操

```bash
ros2 launch openarmx_lerobot wholebody_vr_teleop.launch.py
```

录制底盘时建议降速：

```bash
ros2 launch openarmx_lerobot wholebody_vr_teleop.launch.py \
  vr_max_linear_speed:=0.2 \
  vr_boost_linear_speed:=0.35 \
  vr_max_angular_speed:=0.5 \
  vr_linear_expo:=2.0 \
  vr_angular_expo:=2.5
```

### 1.3 录制

录制前建议检查以下话题是否数据：

```bash
ros2 topic hz /joint_states --window 5
ros2 topic hz /fastlio2/lio_odom --window 5
ros2 topic hz /cam_left/color/image --window 5
ros2 topic hz /cam_right/color/image --window 5
ros2 topic hz /cam_head/color/image --window 5
```

需要 depth 时再检查：

```bash
ros2 topic list | grep depth
ros2 topic hz /cam_left/depth/image --window 5
ros2 topic hz /cam_right/depth/image --window 5
ros2 topic hz /cam_head/depth/image --window 5
```

如果启用了地图定位：

```bash
ros2 run tf2_ros tf2_echo map odom
```

默认录制命令：

```bash
OPENFLEX_KEY_DEBOUNCE_S=2.0 \
OPENFLEX_KEY_MIN_SEGMENT_S=3.0 \
./src/openflex_vla/lerobot_scripts/lerobot-record-openflex.sh \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --robot.type=openarmx_follower_ros2 \
  --robot.skip_send_action=false \
  --teleop.type=openarmx_leader_ros2 \
  --teleop.ros2.command_timeout_s=0.0 \
  --display_data=true \
  --dataset.repo_id=YOUR_NAME/pick_cube \
  --dataset.push_to_hub=false \
  --dataset.num_episodes=31 \
  --dataset.fps=30 \
  --dataset.episode_time_s=70 \
  --dataset.reset_time_s=50 \
  --dataset.single_task="grasp_black_cube_to_blue_box" \
  --resume=false
  
```

数据默认保存在：

```text
$HOME/.cache/huggingface/lerobot/YOUR_NAME/openflex_walk_and_grasp_001/
```

录制注意事项：

1. 录制时保持 `--robot.skip_send_action=true`，真实运动由 VR 控制。
2. 继续补录时保持 `repo_id`、`fps`、`schema_config` 不变，只改 `--resume=true`。
3. 可根据具体场景修改数据组数`--dataset.num_episodes`

每个成功保存的 LeRobot Episode 旁会写入 `openflex_episode_provenance/episode_XXXXXX.jsonl`，其中记录相同 LeRobot episode index、Episode UUID、任务/输入来源、采集配置哈希、观测采集时刻、数据集动作、送入 robot adapter 的命令，以及 adapter 返回的处理后目标。这里的时间是采集进程的单调时钟，不等同于 Isaac Sim 仿真时钟；adapter 返回也只表示软件处理结果，不证明 ROS/驱动或物理机器人已执行。

正常完成但帧数不一致的 sidecar 会以 `.quarantined.jsonl` 保存；人工丢弃的 Episode 记为 `.discarded.jsonl`；进程异常退出留下 `.partial.jsonl`。Sidecar 当前只做结构完整性核对，不会自动标为训练合格或 Mimic 合格，后者还需要物体/末端状态及任务判据。

键盘控制：

```text
Right arrow  当前 episode/reset 提前结束并保存
Left arrow   放弃并重录当前 episode
Esc          停止录制
```

---

## 2. 训练

### 训练服务器环境

### 2.1 数据上传

服务器侧数据目录建议：

```text
/home/用户名/data/lerobot/openflex_walk_and_grasp_001/
```

上传示例：

```bash
rsync -av \
  -e "ssh -i $HOME/下载/密钥 -p 端口号" \
  "$HOME/.cache/huggingface/lerobot/YOUR_NAME/openflex_walk_and_grasp_001/" \
  用户名@ip地址:/home/用户名/data/lerobot/openflex_walk_and_grasp_001/
```

进入服务器：

```bash
ssh -i "$HOME/下载/密钥" -p 端口号 用户名@ip地址
watch -n1 nvidia-smi
```

进入服务器后，整段执行：

```bash
export DATASET_NAME=pick_cube
export DATASET_ROOT=/home/用户名/data/lerobot/$DATASET_NAME
export OUTPUT_ROOT=/home/用户名/data/outputs

export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_OFFLINE=1
export HF_HUB_DISABLE_TELEMETRY=1
```

常用环境：

```bash
source ~/miniforge3/bin/activate lerobot-act
source ~/miniforge3/bin/activate lerobot-pi0
source ~/miniforge3/bin/activate lerobot-xvla
source ~/miniforge3/bin/activate lerobot-pi0.5
conda deactivate
```

### 2.2 训练

#### ACT

```bash
torchrun --nproc_per_node=1 \
  $(which lerobot-train) \
  --dataset.repo_id=$DATASET_NAME \
  --dataset.root=$DATASET_ROOT \
  --dataset.video_backend=pyav \
  --policy.type=act \
  --policy.push_to_hub=false \
  --output_dir=$OUTPUT_ROOT/${DATASET_NAME}_act \
  --batch_size=128 \
  --steps=20000 \
  --wandb.enable=false \
  --log_freq=20 \
  --save_freq=5000 \
  2>&1 | tee act_${DATASET_NAME}.txt
```

#### Pi0

```bash
torchrun --nproc_per_node=1 \
  $(which lerobot-train) \
  --dataset.repo_id=$DATASET_NAME \
  --dataset.root=$DATASET_ROOT \
  --dataset.video_backend=pyav \
  --policy.type=pi0 \
  --policy.pretrained_path=/home/用户名/models/pi0_base \
  --policy.push_to_hub=false \
  --policy.dtype=bfloat16 \
  --policy.gradient_checkpointing=false \
  --policy.max_state_dim=26 \
  --policy.max_action_dim=22 \
  --batch_size=8 \
  --steps=50000 \
  --output_dir=$OUTPUT_ROOT/${DATASET_NAME}_pi0 \
  --wandb.enable=false \
  --log_freq=20 \
  --save_freq=5000 \
  2>&1 | tee pi0_${DATASET_NAME}.txt
```

#### XVLA

```bash
torchrun --nproc_per_node=1 \
  $(which lerobot-train) \
  --dataset.repo_id=$DATASET_NAME \
  --dataset.root=$DATASET_ROOT \
  --dataset.video_backend=pyav \
  --job_name=xvla_openarmx \
  --policy.path=/home/用户名/models/xvla-base \
  --policy.tokenizer_name=/home/用户名/models/facebook-bart-large \
  --policy.dtype=bfloat16 \
  --policy.action_mode=auto \
  --policy.device=cuda \
  --policy.max_state_dim=26 \
  --policy.max_action_dim=22 \
  --policy.freeze_vision_encoder=false \
  --policy.freeze_language_encoder=false \
  --policy.train_policy_transformer=true \
  --policy.train_soft_prompts=true \
  --policy.push_to_hub=false \
  --policy.empty_cameras=0 \
  --rename_map='{"observation.images.head":"observation.images.image","observation.images.left_wrist":"observation.images.image2","observation.images.right_wrist":"observation.images.image3"}' \
  --batch_size=32 \
  --steps=50000 \
  --output_dir=$OUTPUT_ROOT/${DATASET_NAME}_xvla \
  --wandb.enable=false \
  --log_freq=20 \
  --save_freq=5000 \
  2>&1 | tee xvla_${DATASET_NAME}.txt
```

#### Pi0.5

```bash
torchrun --nproc_per_node=1 \
  $(which lerobot-train) \
  --dataset.repo_id=$DATASET_NAME \
  --dataset.root=$DATASET_ROOT \
  --dataset.video_backend=pyav \
  --policy.type=pi05 \
  --policy.pretrained_path=/home/用户名/models/pi05_base \
  --policy.push_to_hub=false \
  --policy.dtype=bfloat16 \
  --policy.gradient_checkpointing=false \
  --policy.normalization_mapping='{"STATE":"MEAN_STD","ACTION":"MEAN_STD"}' \
  --batch_size=6 \
  --steps=50000 \
  --output_dir=$OUTPUT_ROOT/${DATASET_NAME}_pi05 \
  --wandb.enable=false \
  --log_freq=20 \
  --save_freq=5000 \
  --policy.device=cuda \
  --policy.optimizer_lr=5e-06 \
  --policy.scheduler_decay_lr=5e-07 \
  --policy.scheduler_warmup_steps=2000 \
  2>&1 | tee pi05_${DATASET_NAME}.txt
```

---

## 3. 部署推理

### 3.1 模型下载

下载训练日志：

```bash
scp -i "密钥路径" -P 端口号 \
  用户名@ip地址:/home/用户名/pi05_${DATASET_NAME}.txt \
  $HOME/pi05/
```

下载模型时复制对应 checkpoint 的 `pretrained_model` 目录，例如：

```text
/home/用户名/data/outputs/openflex_walk_and_grasp_001_pi05/checkpoints/010000/pretrained_model
```

本地推理至少需要：

```text
config.json
model.safetensors
```

### 3.2 启动机器人

推理前统一要求：

1. `wholebody_vla_record.launch.py` 正在运行。
2. `wholebody_vr_teleop.launch.py` 已关闭。
3. 机器人在安全初始姿态。
4. 推理使用的 `schema_config` 与训练时一致。

默认启动四路 RGB 相机：

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  enable_base_camera:=true \
  camera_config:=$OPENFLEX_CAMERA_CONFIG
```

### 3.3 部署推理

#### ACT

```bash
mkdir -p logs

./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex.py \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --model_path=$HOME/outputs/act/openflex_walk_and_grasp_001/checkpoints/050000/pretrained_model \
  --dataset_repo_id=YOUR_NAME/eval_openflex_act_001 \
  --task "Walk to the table and pick up the cup" \
  --fps 15 \
  --episode_time_s 120 \
  --num_episodes 1 \
  -- --policy.device=cuda \
  -- \
  --dataset.streaming_encoding=true \
  --dataset.encoder_threads=2 \
  2>&1 | tee logs/lerobot_infer_act_$(date +%Y%m%d_%H%M%S).log
```

#### Pi0

```bash
mkdir -p logs

OPENFLEX_RECORD_TIMING=1 \
OPENFLEX_RECORD_TIMING_INTERVAL_S=1 \
OPENFLEX_RECORD_TIMING_TRACE_LOOPS=20 \
PI0_TOKENIZER_PATH=$HOME/models/paligemma-3b-pt-224 \
LEROBOT_PYTHON=$HOME/anaconda3/envs/lerobot_pi0/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-pi0.py \
  --model_path=$HOME/outputs/pi0/openflex_walk_and_grasp_5_15/005000/pretrained_model \
  --dataset_repo_id=YOUR_NAME/eval_openflex_pi0_vel_5_15_0529 \
  --task "Walk to the table and pick up the cup" \
  --fps 15 \
  --num_episodes 1 \
  --episode_time_s 120 \
  -- --policy.device=cuda \
  -- \
  --dataset.streaming_encoding=true \
  --dataset.encoder_threads=2 \
  2>&1 | tee logs/lerobot_infer_pi0_$(date +%Y%m%d_%H%M%S).log
```

#### XVLA

```bash
mkdir -p logs

OPENFLEX_RECORD_TIMING=1 \
OPENFLEX_RECORD_TIMING_INTERVAL_S=1 \
OPENFLEX_RECORD_TIMING_TRACE_LOOPS=20 \
LEROBOT_PYTHON=$HOME/anaconda3/envs/lerobot_xvla/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-xvla.py \
  --model_path=$HOME/outputs/xvla/005000/pretrained_model \
  --dataset_repo_id=YOUR_NAME/eval_openflex_xvla99 \
  --task "Walk to the table and pick up the gpu" \
  --fps 15 \
  --num_episodes 1 \
  --episode_time_s 120 \
  -- --policy.device=cuda \
  -- \
  --dataset.streaming_encoding=true \
  --dataset.encoder_threads=2 \
  2>&1 | tee logs/lerobot_infer_xvla_$(date +%Y%m%d_%H%M%S).log
```

#### Pi0.5 同步本地推理

Pi0.5 四路 RGB checkpoint 使用：

- schema: `config/schemas/chassis_lio_act_vel_base.yaml`
- 启动时需要 `enable_base_camera:=true`

```bash
OPENFLEX_RECORD_TIMING=1 \
OPENFLEX_RECORD_TIMING_INTERVAL_S=1 \
OPENFLEX_RECORD_TIMING_TRACE_LOOPS=20 \
PI05_TOKENIZER_PATH=${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/paligemma-3b-pt-224 \
LEROBOT_PYTHON=$HOME/anaconda3/envs/lerobot_pi05/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-pi05.py \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --model_path=$HOME/下载/pick_cube_pi05/checkpoints/002500/pretrained_model\
  --dataset_repo_id=local/eval_pick_up_ball \
  --task "grasp_black_cube_to_blue_box" \
  --fps 30 \
  --episode_time_s 120 \
  --num_episodes 1 \
  -- --policy.device=cuda \
  --dataset.streaming_encoding=true \
  --dataset.encoder_threads=2
```

#### Pi0.5 远程异步 + RTC 推理

终端 1，启动 policy server：

```bash
cd /path/to/MRS_ROBOT/openflex_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
mkdir -p logs

export PI05_TOKENIZER_PATH=$HOME/models/paligemma-3b-pt-224

$HOME/anaconda3/envs/lerobot_pi05/bin/python \
src/openflex_vla/lerobot_scripts/lerobot_async_policy_server_openflex.py \
  --policy_type=pi05 \
  --host=127.0.0.1 \
  --port=8080 \
  --fps=15 \
  --rtc.enabled=true \
  --rtc.execution_horizon=10 \
  --rtc.max_guidance_weight=1.0 \
  --rtc.prefix_attention_schedule=exp \
  2>&1 | tee logs/pi05_async_server_$(date +%Y%m%d_%H%M%S).log
```

终端 2，启动 recorder/client：

```bash
cd /path/to/MRS_ROBOT/openflex_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
mkdir -p logs

export OPENFLEX_VLA_DIR=/path/to/MRS_ROBOT/openflex_ws/src/openflex_vla
export OPENFLEX_SCHEMA=$OPENFLEX_VLA_DIR/config/schemas/chassis_lio_act_vel_base.yaml
export OPENFLEX_CAMERA_CONFIG=$OPENFLEX_VLA_DIR/config/cameras/cameras_config_pi05_infer_raw.yaml

PI05_TOKENIZER_PATH=$HOME/models/paligemma-3b-pt-224 \
LEROBOT_PYTHON=$HOME/anaconda3/envs/lerobot_pi05/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-pi05.py \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --model_path=${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/010000/pretrained_model \
  --dataset_repo_id=local/eval_debug_async_rtc_pi05 \
  --task "Pick up the yellow cuboid from the table and place it into the blue box." \
  --fps 30 \
  --episode_time_s 30 \
  --num_episodes 1 \
  --async_server_address=127.0.0.1:8080 \
  --async_policy_device=cuda \
  --async_actions_per_chunk=50 \
  --async_chunk_size_threshold=0.5 \
  --async_aggregate_fn=weighted_average \
  -- \
  --dataset.streaming_encoding=true \
  --dataset.encoder_threads=2 \
  2>&1 | tee logs/pi05_async_client_$(date +%Y%m%d_%H%M%S).log
```

Pi0.5 调试日志：

```bash
OPENFLEX_RECORD_TIMING=1 \
OPENFLEX_RECORD_TIMING_INTERVAL_S=1 \
OPENFLEX_RECORD_TIMING_TRACE_LOOPS=20 \
OPENFLEX_CAMERA_TIMING=1 \
OPENFLEX_PREDICT_TIMING=1 \
OPENFLEX_PREDICT_TIMING_TRACE_LOOPS=20
```

推理过程中如果 `--dataset_repo_id` 已存在，脚本会自动追加时间戳，不需要手动删旧目录。

---

## 4. 数据管理与链路检查

### 4.1 数据管理

回放数据集：
确保`wholebody_vr_teleop.launch.py` 已关闭

```bash
mkdir -p logs

./src/openflex_vla/lerobot_scripts/lerobot-replay-openflex.sh \
  --schema_config="$OPENFLEX_SCHEMA" \
  --camera_config="$OPENFLEX_CAMERA_CONFIG" \
  --robot.type=openarmx_follower_ros2 \
  --dataset.repo_id=YOUR_NAME/pick_cube \
  --dataset.episode=3 \
  2>&1 | tee logs/lerobot_replay_$(date +%Y%m%d_%H%M%S).log
```

只检查链路、不让机器人动作：

```bash
OPENFLEX_REPLAY_DRY_RUN=1 \
./src/openflex_vla/lerobot_scripts/lerobot-replay-openflex.sh \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --robot.type=openarmx_follower_ros2 \
  --robot.skip_send_action=true \
  --dataset.repo_id=YOUR_NAME/openflex_walk_and_grasp_001 \
  --dataset.episode=0
```

转换数据集，先 dry-run：

```bash
./src/openflex_vla/lerobot_scripts/convert_dataset_action_to_future_odom.py \
  --dataset $HOME/.cache/huggingface/lerobot/YOUR_NAME/OLD_DATASET \
  --schema-config chassis_lio_act_vel \
  --dry-run
```

确认后输出到新目录：

```bash
./src/openflex_vla/lerobot_scripts/convert_dataset_action_to_future_odom.py \
  --dataset $HOME/.cache/huggingface/lerobot/YOUR_NAME/OLD_DATASET \
  --output-dataset $HOME/.cache/huggingface/lerobot/YOUR_NAME/OLD_DATASET_chassis_lio_act_vel \
  --schema-config chassis_lio_act_vel \
  --overwrite-output
```

图形界面转换：

```bash
./src/openflex_vla/lerobot_scripts/openflex_dataset_converter_gui.py
```

补充数据集管理文档：

```text
src/openflex_vla/lerobot_scripts/DATASET_MANAGEMENT_GUIDE.md
```

### 4.2 链路检查

常用诊断命令：

```bash
ros2 node list | sort
ros2 topic list -t | sort
ros2 topic hz /joint_states --window 5
ros2 topic hz /fastlio2/lio_odom --window 5
ros2 topic hz /cam_left/color/image --window 5
ros2 topic hz /cam_right/color/image --window 5
ros2 topic hz /cam_head/color/image --window 5
ros2 topic hz /cam_base/color/image --window 5
ps -eo pid,etime,cmd | rg "wholebody_vr_teleop|lerobot_record|lerobot-infer"
nvidia-smi
```

常见问题：

- 机器人抖动：通常是 VR 遥操作没关。
- 训练和推理维度不匹配：优先检查 schema、相机配置和 checkpoint 的 state/action 维度。
- Pi0.5 四路 RGB checkpoint：需要 `chassis_lio_act_vel_base.yaml`、`enable_base_camera:=true`、`cameras_config_pi05_infer_raw.yaml`。
- XVLA action head 报错：训练时应使用 `--policy.action_mode=auto --policy.max_action_dim=22`。
- depth 报错：RGB-only schema 不要开 depth；depth schema 必须 `enable_camera_depth:=true`。
- 本地 eval 数据集已存在：推理脚本会自动追加时间戳。
- `nvidias-smi` 是错拼，正确命令是 `nvidia-smi`。
