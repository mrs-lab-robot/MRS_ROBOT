# OpenFlex VLA

This document is the official English entry point for OpenFlex VLA. It covers the complete workflow in this order:

1. Data recording
2. Training
3. Policy deployment and inference
4. Dataset management and pipeline checks

## Directory Overview

| Package/Directory | Purpose |
| --- | --- |
| `openarmx_lerobot` | Launch files for whole-body recording, cameras, and VR teleoperation |
| `lerobot_robot_openflex_follower_ros2` | LeRobot follower bridge for OpenFlex ROS 2 topics |
| `lerobot_teleoperator_openflex_leader_ros2` | LeRobot leader bridge for VR demonstration data |
| `lerobot_scripts` | Recording, replay, inference, conversion, and diagnostic scripts |
| `config/schemas` | Observation, action, and schema switches |
| `config/cameras` | Camera topics, serial numbers, dimensions, FPS, and QoS settings |

## Environment Setup

### Local Environment

Run the entire block whenever you open a new terminal:

```bash
cd $HOME/openflex_all/openflex_ws
source /opt/ros/humble/setup.bash
source install/setup.bash

export OPENFLEX_WS=$HOME/openflex_all/openflex_ws
export OPENFLEX_VLA_DIR=$OPENFLEX_WS/src/openflex_vla
export OPENFLEX_SCHEMA=$OPENFLEX_VLA_DIR/config/schemas/chassis_lio_act_vel_base.yaml
export OPENFLEX_CAMERA_CONFIG=$OPENFLEX_VLA_DIR/config/cameras/cameras_config_30fps.yaml

# Common log directory
mkdir -p $OPENFLEX_WS/logs
```

## Camera and Schema Guide

### Schema

Common schemas:

| File | Use Case |
| --- | --- |
| `config/schemas/chassis_lio_act_vel_base.yaml` | Recommended default. Four RGB cameras, including the base camera. Used by the current four-camera Pi0.5 checkpoint. |
| `config/schemas/chassis_lio_act_vel.yaml` | Three RGB cameras. The chassis observation uses LIO pose and velocity, and the chassis action uses `/cmd_vel`. |
| `config/schemas/obs_all_act_all.yaml` | Full observation/action capture, including depth. |

Current recommendation:

- Use the same schema for recording, training, and inference whenever possible.

### Camera Config

Configure the camera launch file before first use:

1. Scan the QR codes below the robot display to obtain the camera serial numbers.
2. Open `openflex_vla/config/cameras/cameras_config_30fps.yaml` and replace each `serial_no` under `cameras` with the corresponding scanned serial number.

Common camera configurations:

| File | Use Case |
| --- | --- |
| `config/cameras/cameras_config.yaml` | Default 15 FPS configuration with stable naming. |
| `config/cameras/cameras_config_30fps.yaml` | 30 FPS recording and training configuration. |

Additional notes:

- `schema` controls which observations/actions are collected, which cameras are enabled, and whether depth is recorded.
- `camera_config` controls camera serial numbers, topics, dimensions, FPS, and QoS.
- A depth schema requires all three conditions: `enable_camera_depth:=true`, `depth: true` in the schema, and the same `camera_config` passed to recording or inference.
- Raw RGB is currently recommended for Pi0.5; it does not depend on `/cam_*/color/image/compressed` forwarding.

---

## 1. Data Recording

### 1.1 Start the Robot

Before starting the robot, make sure the CAN channels are enabled. You can enable them from the OpenFlex console.

Standard recording with the base camera:

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  enable_base_camera:=true \
  camera_config:=$OPENFLEX_CAMERA_CONFIG
```

With map localization:

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  camera_config:=$OPENFLEX_CAMERA_CONFIG \
  pcd_path:="$HOME/openflex_all/openflex_maps/3d/map.pcd" \
  map_yaml:="$HOME/openflex_all/openflex_maps/2d/map.yaml" \
  initial_pose:="[0.0,0.0,0.0,0.0,0.0,0.0]"
```

With depth enabled:

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  enable_camera_depth:=true \
  camera_config:=$OPENFLEX_CAMERA_CONFIG
```

#### Home the Lift After Starting the Robot

In RViz2, select `Add New Panel`, add the lift panel, and click the homing button in that panel.

### 1.2 Start VR Teleoperation

```bash
ros2 launch openarmx_lerobot wholebody_vr_teleop.launch.py
```

Lower chassis speeds are recommended while recording:

```bash
ros2 launch openarmx_lerobot wholebody_vr_teleop.launch.py \
  vr_max_linear_speed:=0.2 \
  vr_boost_linear_speed:=0.35 \
  vr_max_angular_speed:=0.5 \
  vr_linear_expo:=2.0 \
  vr_angular_expo:=2.5
```

### 1.3 Record

Before recording, check that these topics are publishing data:

```bash
ros2 topic hz /joint_states --window 5
ros2 topic hz /fastlio2/lio_odom --window 5
ros2 topic hz /cam_left/color/image --window 5
ros2 topic hz /cam_right/color/image --window 5
ros2 topic hz /cam_head/color/image --window 5
```

Check depth topics only when depth is required:

```bash
ros2 topic list | grep depth
ros2 topic hz /cam_left/depth/image --window 5
ros2 topic hz /cam_right/depth/image --window 5
ros2 topic hz /cam_head/depth/image --window 5
```

If map localization is enabled:

```bash
ros2 run tf2_ros tf2_echo map odom
```

Default recording command:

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

By default, data is stored in:

```text
$HOME/.cache/huggingface/lerobot/YOUR_NAME/openflex_walk_and_grasp_001/
```

Recording notes:

1. Keep `--robot.skip_send_action=true` while recording; real robot motion is controlled through VR.
2. To append more episodes, keep `repo_id`, `fps`, and `schema_config` unchanged and set only `--resume=true`.
3. Adjust the number of dataset episodes with `--dataset.num_episodes` for the task at hand.

Keyboard controls:

```text
Right arrow  Finish and save the current episode/reset segment early
Left arrow   Discard and rerecord the current episode
Esc          Stop recording
```

---

## 2. Training

### Training Server Environment

### 2.1 Upload Data

Recommended server-side dataset directory:

```text
/home/USERNAME/data/lerobot/openflex_walk_and_grasp_001/
```

Upload example:

```bash
rsync -av \
  -e "ssh -i $HOME/Downloads/SSH_KEY -p PORT" \
  "$HOME/.cache/huggingface/lerobot/YOUR_NAME/openflex_walk_and_grasp_001/" \
  USERNAME@IP_ADDRESS:/home/USERNAME/data/lerobot/openflex_walk_and_grasp_001/
```

Connect to the server:

```bash
ssh -i "$HOME/Downloads/SSH_KEY" -p PORT USERNAME@IP_ADDRESS
watch -n1 nvidia-smi
```

After connecting, run the entire block:

```bash
export DATASET_NAME=pick_cube
export DATASET_ROOT=/home/USERNAME/data/lerobot/$DATASET_NAME
export OUTPUT_ROOT=/home/USERNAME/data/outputs

export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_OFFLINE=1
export HF_HUB_DISABLE_TELEMETRY=1
```

Common environments:

```bash
source ~/miniforge3/bin/activate lerobot-act
source ~/miniforge3/bin/activate lerobot-pi0
source ~/miniforge3/bin/activate lerobot-xvla
source ~/miniforge3/bin/activate lerobot-pi0.5
conda deactivate
```

### 2.2 Train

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
  --policy.pretrained_path=/home/USERNAME/models/pi0_base \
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
  --policy.path=/home/USERNAME/models/xvla-base \
  --policy.tokenizer_name=/home/USERNAME/models/facebook-bart-large \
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
  --policy.pretrained_path=/home/USERNAME/models/pi05_base \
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

## 3. Deployment and Inference

### 3.1 Download the Model

Download the training log:

```bash
scp -i "KEY_PATH" -P PORT \
  USERNAME@IP_ADDRESS:/home/USERNAME/pi05_${DATASET_NAME}.txt \
  $HOME/pi05/
```

When downloading a model, copy the `pretrained_model` directory from the required checkpoint, for example:

```text
/home/USERNAME/data/outputs/openflex_walk_and_grasp_001_pi05/checkpoints/010000/pretrained_model
```

Local inference requires at least:

```text
config.json
model.safetensors
```

### 3.2 Start the Robot

Requirements before inference:

1. `wholebody_vla_record.launch.py` is running.
2. `wholebody_vr_teleop.launch.py` is stopped.
3. The robot is in a safe initial pose.
4. The `schema_config` used for inference matches the one used for training.

Start all four RGB cameras by default:

```bash
ros2 launch openarmx_lerobot wholebody_vla_record.launch.py \
  enable_base_camera:=true \
  camera_config:=$OPENFLEX_CAMERA_CONFIG
```

### 3.3 Deploy and Run Inference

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
PI0_TOKENIZER_PATH=/home/openarmx/models/paligemma-3b-pt-224 \
LEROBOT_PYTHON=/home/openarmx/anaconda3/envs/lerobot_pi0/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-pi0.py \
  --model_path=/home/openarmx/outputs/pi0/openflex_walk_and_grasp_5_15/005000/pretrained_model \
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
LEROBOT_PYTHON=/home/openarmx/anaconda3/envs/lerobot_xvla/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-xvla.py \
  --model_path=/home/openarmx/outputs/xvla/005000/pretrained_model \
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

#### Pi0.5 Synchronous Local Inference

The four-RGB-camera Pi0.5 checkpoint uses:

- Schema: `config/schemas/chassis_lio_act_vel_base.yaml`
- Required at startup: `enable_base_camera:=true`

```bash
OPENFLEX_RECORD_TIMING=1 \
OPENFLEX_RECORD_TIMING_INTERVAL_S=1 \
OPENFLEX_RECORD_TIMING_TRACE_LOOPS=20 \
PI05_TOKENIZER_PATH=/home/openflex/openflex_all/openflex_models/paligemma-3b-pt-224 \
LEROBOT_PYTHON=/home/openflex/anaconda3/envs/lerobot_pi05/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-pi05.py \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --model_path=/home/openflex/下载/pick_cube_pi05/checkpoints/002500/pretrained_model\
  --dataset_repo_id=local/eval_pick_up_ball \
  --task "grasp_black_cube_to_blue_box" \
  --fps 30 \
  --episode_time_s 120 \
  --num_episodes 1 \
  -- --policy.device=cuda \
  --dataset.streaming_encoding=true \
  --dataset.encoder_threads=2
```

#### Pi0.5 Remote Async + RTC Inference

Terminal 1, start the policy server:

```bash
cd $HOME/openflex_all/openflex_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
mkdir -p logs

export PI05_TOKENIZER_PATH=/home/openarmx/models/paligemma-3b-pt-224

/home/openarmx/anaconda3/envs/lerobot_pi05/bin/python \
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

Terminal 2, start the recorder/client:

```bash
cd $HOME/openflex_all/openflex_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
mkdir -p logs

export OPENFLEX_VLA_DIR=$HOME/openflex_all/openflex_ws/src/openflex_vla
export OPENFLEX_SCHEMA=$OPENFLEX_VLA_DIR/config/schemas/chassis_lio_act_vel_base.yaml
export OPENFLEX_CAMERA_CONFIG=$OPENFLEX_VLA_DIR/config/cameras/cameras_config_pi05_infer_raw.yaml

PI05_TOKENIZER_PATH=/home/openarmx/models/paligemma-3b-pt-224 \
LEROBOT_PYTHON=/home/openarmx/anaconda3/envs/lerobot_pi05/bin/python \
PYTHONNOUSERSITE=1 \
./src/openflex_vla/lerobot_scripts/lerobot-infer-openflex-pi05.py \
  --schema_config=$OPENFLEX_SCHEMA \
  --camera_config=$OPENFLEX_CAMERA_CONFIG \
  --model_path=/home/openarmx/openflex_all/openflex_models/010000/pretrained_model \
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

Pi0.5 debug logging:

```bash
OPENFLEX_RECORD_TIMING=1 \
OPENFLEX_RECORD_TIMING_INTERVAL_S=1 \
OPENFLEX_RECORD_TIMING_TRACE_LOOPS=20 \
OPENFLEX_CAMERA_TIMING=1 \
OPENFLEX_PREDICT_TIMING=1 \
OPENFLEX_PREDICT_TIMING_TRACE_LOOPS=20
```

If `--dataset_repo_id` already exists during inference, the script automatically appends a timestamp; you do not need to delete the old directory manually.

---

## 4. Dataset Management and Pipeline Checks

### 4.1 Dataset Management

Replay a dataset. Make sure `wholebody_vr_teleop.launch.py` is stopped first.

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

Check only the pipeline without moving the robot:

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

Dry-run a dataset conversion first:

```bash
./src/openflex_vla/lerobot_scripts/convert_dataset_action_to_future_odom.py \
  --dataset $HOME/.cache/huggingface/lerobot/YOUR_NAME/OLD_DATASET \
  --schema-config chassis_lio_act_vel \
  --dry-run
```

After confirmation, write to a new directory:

```bash
./src/openflex_vla/lerobot_scripts/convert_dataset_action_to_future_odom.py \
  --dataset $HOME/.cache/huggingface/lerobot/YOUR_NAME/OLD_DATASET \
  --output-dataset $HOME/.cache/huggingface/lerobot/YOUR_NAME/OLD_DATASET_chassis_lio_act_vel \
  --schema-config chassis_lio_act_vel \
  --overwrite-output
```

Graphical conversion tool:

```bash
./src/openflex_vla/lerobot_scripts/openflex_dataset_converter_gui.py
```

Additional dataset management documentation:

```text
src/openflex_vla/lerobot_scripts/DATASET_MANAGEMENT_GUIDE.md
```

### 4.2 Pipeline Checks

Common diagnostic commands:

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

Common issues:

- Robot jitter: VR teleoperation is usually still running.
- Training/inference dimension mismatch: check the schema, camera configuration, and checkpoint state/action dimensions first.
- Four-RGB-camera Pi0.5 checkpoint: requires `chassis_lio_act_vel_base.yaml`, `enable_base_camera:=true`, and `cameras_config_pi05_infer_raw.yaml`.
- XVLA action head error: train with `--policy.action_mode=auto --policy.max_action_dim=22`.
- Depth error: do not enable depth with an RGB-only schema; a depth schema requires `enable_camera_depth:=true`.
- Local evaluation dataset already exists: the inference script automatically appends a timestamp.
- `nvidias-smi` is a typo; the correct command is `nvidia-smi`.
