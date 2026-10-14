# A100 lerobot 0.4.3 环境落实 + 训练烟测 交付

状态：**实验中**（任务书：≤90 分钟烟测，不训全量）
执行：Day @ 2026-10-14 08:40–09:00 前后
关联：P8 拍板统一 lerobot 0.4.3；晨报-20261014 A100 节（注：晨报信息已过时，见 §1.1/§6）
落位说明：任务书指定的 MRS_ROBOT/.hermes/ 与备选 MRS_ROBOT_sim/.hermes/ 均为 agent 指令保护目录（本会话无审批通道），故落 `docs/`；需要归位 .hermes 时直接 `mv` 本文件即可。

---

## 0. 一句话结论

**A100 上 `/nvme3/conda/envs/lerobot-0.4.3` 已存在且完整可用（版本 0.4.3 实测 import 通过），无需再从 A6000 rsync 装环境；v3.0 训练语料实测可被 0.4.3 加载；GPU3 烟测 20 步完成，loss 44.7→8.4 正常下降，峰值显存 5.9 GB，checkpoint 正常落盘。** 烟测趟出 3 个坑（mon daemon 脏 PYTHONPATH / 输出目录 resume 保护 / policy.repo_id 校验），正式训练前照抄本文 §3.1 命令模板即可。

---

## 1. A100 现状核实（import 实测，非晨报转录）

### 1.1 conda env 清单（/nvme3/conda/envs/，envs_dirs 指向此处）

| env | Python | lerobot 实测版本 | 备注 |
|---|---|---|---|
| **lerobot-0.4.3** | 3.12.13 | **0.4.3** ✓ | pip 正式安装（非 editable），本次目标 env |
| lerobot-vla-training | 3.12.13 | 0.5.2 | editable 指向 `~/train/lerobot_ws/lerobot/src/lerobot` —— **晨报所说"现有 0.5.2"即此 env** |
| behavior | 3.10.20 | 0.3.4 | 旧环境 |
| lerobot-vla | — | — | 损坏：无 bin/python |

实测命令与输出：
```
$ /nvme3/conda/envs/lerobot-0.4.3/bin/python -c "import lerobot; print(lerobot.__version__)"
0.4.3
```

关键依赖（pip list 摘录）：
```
lerobot                  0.4.3
torch                    2.10.0+cu128
torchvision              0.25.0
transformers             4.53.2
accelerate               1.13.0
datasets                 4.8.5
diffusers                0.35.2
opencv-python-headless   4.13.0.92
torchcodec               0.10.0
numpy                    1.26.4
```

- torch CUDA 验证：`torch.cuda.is_available()=True`，`torch.version.cuda=12.8`，4×A100-SXM4-80GB 全部识别。
- conda 本体不在 PATH（/nvme3/conda 下只有 envs/ 与 pkgs/）。调用一律用绝对路径 `/nvme3/conda/envs/lerobot-0.4.3/bin/{python,lerobot-train,pip}`，不依赖 activate。
- GPU3 空闲复核（烟测前）：`23 MiB / 81920 MiB, 0%`。GPU0/1/2 分别被占用 74G/72G/42G（他人任务，勿动）。

### 1.2 出网状态

```
pypi.org            -> http_code 000（不通）
pypi.tuna.tsinghua  -> http_code 000（不通）
```
A100 确认无外网。本次未触发依赖安装需求（env 已就绪），补装方案见 §6。

### 1.3 训练数据

`~/data/openflex_gt_train_4ep/`（= /home/1024201092WYH/data/...）
- `codebase_version: "v3.0"`，robot_type `openarmx_follower_ros2`
- 4 episodes / 2364 frames / fps 10 / 1 task
- features：`action` float32[22]，`observation.state` float32[**25**]（ground_truth 25 维语料 ✓）
- 4 相机：`observation.images.{base(3,240,424), head(3,480,640), left_wrist(3,270,480), right_wrist(3,270,480)}`（float32，训练时转归一化张量实测正常）
- meta 全套：info.json / episodes / tasks.parquet / stats.json / mrs_episode_manifest.json

**0.4.3 读 v3.0 实测通过**（任务书担心的版本坑不存在）：
```
$ /nvme3/conda/envs/lerobot-0.4.3/bin/python  (LeRobotDataset 加载 ~/data/openflex_gt_train_4ep)
LOADED OK  num_frames: 2364  fps: 10  episodes: 4
features keys: action / observation.state / observation.images.{base,head,left_wrist,right_wrist} / ...
```
（0.4.x 导入路径为 `lerobot.datasets.lerobot_dataset`，无 `lerobot.common` 中间层。）

---

## 2. 0.4.3 落地结论

**任务书原路线（A6000 rsync 源码 + A100 重建 env）未执行，也不需要执行**：A100 的 lerobot-0.4.3 env 已是 pip 正式安装、依赖齐全、CUDA 正常，比 A6000 的 editable 安装（`~/.conda/envs/lerobot`，Python 3.10.21，torch 2.7.1+cu126，lerobot 指向 `~/lerobot-0.4.3/src`）更干净。mon 记录显示 20261013 已有 `p8-smoke-20261013 completed`，env 应为前一轮工作所建。

A6000 侧对照信息（供版本对齐参考）：
- 源码 `~/lerobot-0.4.3/`（pyproject `version = "0.4.3"` ✓，标准 src 布局）
- 运行 env `~/.conda/envs/lerobot`，pip freeze 137 行 → 存档：`MRS_ROBOT/docs/a6000-lerobot043-freeze.txt`（另有一份先前已落 `MRS_ROBOT/.hermes/a6000-lerobot043-freeze.txt`）。关键差异：A6000 torch==2.7.1+cu126 / torchvision==0.22.1 / torchcodec==0.5 / datasets==4.1.1；A100 更新，行为以 A100 实测为准
- 网络拓扑：A100↔A6000 主机名互不解析（各自 ssh 别名仅本地 ~/.ssh/config 有效），如需两机互传走本地（y 的工作站）scp/rsync 中转。

---

## 3. 烟测（20 步，不训全量）

### 3.1 复现命令模板（正式训练可直接改参数沿用）

```bash
# 在 A100 上（ssh A100-WYH）。三个坑的修复已内联：env -u PYTHONPATH / 新输出目录 / repo_id+push_to_hub
export CUDA_VISIBLE_DEVICES=3
bash ~/runmon-train.sh <任务名> \
  env -u PYTHONPATH \
  /nvme3/conda/envs/lerobot-0.4.3/bin/lerobot-train \
  --policy.type=act \
  --policy.repo_id=openflex-gt-smoke \
  --policy.push_to_hub=false \
  --dataset.repo_id=openflex_gt_train_4ep \
  --dataset.root=/home/1024201092WYH/data/openflex_gt_train_4ep \
  --output_dir=/home/1024201092WYH/outputs/<新目录> \
  --batch_size=8 --steps=20 --save_freq=100 --log_freq=5 --num_workers=4
```

### 3.2 loss 曲线尾部（r4，batch 8 / ACT 52M 参数 / lr 1e-05）

```
INFO ot_train.py:336 num_learnable_params=51633046 (52M)
INFO ot_train.py:331 dataset.num_frames=2364 (2K)   num_episodes=4
INFO ot_train.py:335 Effective batch size: 8 x 1 = 8
INFO ot_train.py:423 step:5  smpl:40  ep:0  epch:0.02 loss:44.742 grdn:969.950 lr:1.0e-05 updt_s:0.407 data_s:0.176
INFO ot_train.py:423 step:10 smpl:80  ep:0  epch:0.03 loss:11.370 grdn:337.281 lr:1.0e-05 updt_s:0.088 data_s:0.004
INFO ot_train.py:423 step:15 smpl:120 ep:0  epch:0.05 loss:10.133 grdn:306.320 lr:1.0e-05 updt_s:0.087 data_s:0.004
INFO ot_train.py:423 step:20 smpl:160 ep:0  epch:0.07 loss:8.365  grdn:228.807 lr:1.0e-05 updt_s:0.085 data_s:0.003
INFO ot_train.py:443 Checkpoint policy after step 20
INFO ot_train.py:514 End of training
```
判定：**loss 正常下降（44.7→8.4）✓ 数据加载 OK ✓ 日志 write 正常 ✓ wandb 关闭（enable: False）✓**

### 3.3 GPU 占用 / 步时（r5 重跑 + 1s 间隔 nvidia-smi 采样 GPU3）

| 指标 | 值 |
|---|---|
| 显存峰值 | **5910 MiB**（/81920 MiB，7.2%） |
| 显存均值 | 1649 MiB（16 样本，含构建期） |
| 稳态步时 updt_s | **0.085–0.088 s/step**（首步预热 0.407 s） |
| 数据加载 data_s | 0.003–0.176 s（首个 batch 后稳定在 0.004） |
| r4/r5 端到端 | mon 记录 15 s / 14 s（completed） |
| checkpoint 大小 | 592 MB（单 ckpt 含 optimizer state） |
| 可复现性 | r5 重跑（seed=1000 固定）loss 轨迹与 r4 逐点一致：44.743→11.371→10.133→8.365，仅 grdn 第 4 位小数漂移 ✓ |

### 3.4 checkpoint 产物结构（r4）

```
outputs/smoke043_20steps_r4/checkpoints/
├── 000020/
│   ├── pretrained_model/   model.safetensors, config.json, train_config.json,
│   │                       policy_preprocessor{.json,_step_3_normalizer_processor.safetensors},
│   │                       policy_postprocessor{.json,_step_0_unnormalizer_processor.safetensors}
│   └── training_state/     optimizer_state.safetensors, rng_state.safetensors,
│                           optimizer_param_groups.json, training_step.json
└── last -> 000020
```

### 3.5 CLI 入口说明

- 0.4.3 训练入口是 console script `lerobot-train`（`--help` exit 0 ✓）。
- `python -m lerobot.train` 在 0.4.3 **不存在**（`No module named lerobot.train`），脚本/文档若引用模块入口需改用 CLI。

---

## 4. 烟测趟出的 3 个坑（正式训练必读）

1. **mon daemon 脏 PYTHONPATH（最隐蔽）**
   现象：`import torch` 崩溃，traceback 显示 torch 落在 `~/.local/lib/python3.10/site-packages`（py3.10 旧 torch，1.1 GB）被塞进 py3.12 解释器。
   根因：mon daemon/relay（py3.10，runmon 装在 .local）派生训练进程时携带 `PYTHONPATH=/home/1024201092WYH/.local/lib/python3.10/site-packages`；runmon-ctl.sh restart 后依旧（注入点未根治：runmon 源码与 ctl 脚本均无显式 PYTHONPATH 赋值，疑为 relay env.json 恢复或其启动 shell 遗留）。直连 ssh 手跑无此问题。
   处置：训练命令前加 `env -u PYTHONPATH`（已验证有效）。根治建议（未实施，改用户公共脚本需 P8 过目）：runmon-train.sh 内 `unset PYTHONPATH`，或清理 `~/.local/lib/python3.10/site-packages` 里的旧 torch。
2. **输出目录 resume 保护**：`FileExistsError: Output directory ... already exists and resume is False`。重跑必须换 `--output_dir` 或删旧目录。
3. **policy.repo_id 校验**：0.4.3 `cfg.validate()` 强制要求 `policy.repo_id`（推 hub 用途）。离线环境加 `--policy.repo_id=<本地名> --policy.push_to_hub=false`。

失败轮次存档（mon ls）：r1 failed（PYTHONPATH 崩）→ r2 failed（输出目录冲突）→ r3 failed（repo_id 校验）→ r4/r5 completed。日志在 `~/outputs/smoke043_20steps/run{2,3,4}.log` 与 `nohup.log`。

---

## 5. A6000 /tmp 数据归档（顺带任务，已完成 ✓）

`/tmp/mrs-gt-nolidar-{r2,r3,r4}` → `~/mrs_robot/datasets/archive-20261014/`（A6000 本地 rsync -a，两机不通无需中转）

| 产物 | 文件数 | 字节数（src=dst 逐字节一致 ✓） | 容量 |
|---|---|---|---|
| mrs-gt-nolidar-r2 | 4,764 | 142,564,014 | 146M |
| mrs-gt-nolidar-r3 | 4,839 | 156,697,536 | 160M |
| mrs-gt-nolidar-r4 | 4,715 | 142,578,400 | 146M |

- 清单：`~/mrs_robot/datasets/archive-20261014/MANIFEST.txt`（81 行，含逐目录树；生成时间 2026-10-14 08:44:43）
- 内容抽查：每产物含 episodes/*.hdf5、lerobot25/ 转换产物、ep{1,2}_{start,save}.json、capture/sensors_pre_ep.json、arena.log、convert.log、run_all.sh、orchestrator.out
- `/tmp` 原件**未删除**（保守留底，确认无误后可自行清）。
- A6000 磁盘：1.4T 总量 / 1.1T 可用。

---

## 6. 卡点与替代方案

| 卡点 | 状态 | 替代方案 |
|---|---|---|
| A100 无外网（pypi/tuna 全 000） | 未触发需求 | 需补依赖时：A6000 `pip download -d wheels/ ...`（py3.12 相关包须在 3.12 环境下载）→ 本地中转 scp → A100 `pip install --no-index --find-links=wheels/`。conda 侧可先查 /nvme3/conda/pkgs 本地缓存 |
| runmon daemon 脏 PYTHONPATH 未根治 | 已用 `env -u PYTHONPATH` 绕过（验证有效） | 见 §4.1 根治建议 |
| 晨报-20261014 信息过时（"A100 现有 0.5.2 版本不对"） | 已实测纠偏 | 无需动作；0.4.3 env 已就绪。建议晨报 A100 节更新为本文 §1.1 结论 |
| A100↔A6000 直连不通 | 未阻塞 | 本地工作站中转（scp/rsync 双跳） |

## 7. 约束遵守声明

- 未启动正式训练：仅 20 步烟测 ×2（r4 计时、r5 显存采样），steps=20。
- 未提交 git。
- 晨报文件本地未找到（宽搜无果），未硬磕；以任务书+实测为准。
- 失败轮次 r1/r2/r3 均记录原因后推进，未硬磕。

## 8. 附：本机存档文件

- `MRS_ROBOT/docs/a100-env043-delivery.md`（本文）
- `MRS_ROBOT/docs/a6000-lerobot043-freeze.txt`（A6000 0.4.3 env pip freeze 全量 137 行；副本在 `MRS_ROBOT/.hermes/a6000-lerobot043-freeze.txt`）
- A100 侧：`~/outputs/smoke043_20steps/{nohup,run2,run3,run4}.log`、`~/outputs/smoke043_20steps_r{4,5}/`、`/tmp/gpu3_smoke_r5.log`（显存采样原始值）
- A6000 侧：`~/mrs_robot/datasets/archive-20261014/MANIFEST.txt`
