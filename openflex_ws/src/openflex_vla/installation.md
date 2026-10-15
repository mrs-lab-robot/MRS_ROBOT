# OpenFlex VLA LeRobot Environment Installation

This document installs the LeRobot environments required for OpenFlex data collection and ACT, PI0, PI0.5, and XVLA inference.

Before starting, confirm that the following files exist:

```text
/opt/ros/humble/setup.bash
/path/to/MRS_ROBOT/openflex_ws/install/setup.bash
$HOME/lerobot-0.4.3.zip
${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/transformers-fix-lerobot_openpi.zip
```

## 1. Install Anaconda

Skip this section if Anaconda is already installed at `$HOME/anaconda3`.

```bash
cd "$HOME"
wget https://repo.anaconda.com/archive/Anaconda3-2023.03-1-Linux-x86_64.sh
bash Anaconda3-2023.03-1-Linux-x86_64.sh
source ~/.bashrc
```

Choose the following options during installation:

- License pages: press Enter to continue through the pages.
- Accept the license: enter `yes`.
- Installation path: use the default path, `$HOME/anaconda3`.
- Initialize conda: enter `yes`.

After installation, load conda and disable automatic activation of the base environment:

```bash
conda deactivate
conda config --set auto_activate_base false
```

## 2. Install System Dependencies

```bash
sudo apt update
sudo apt install -y \
  build-essential \
  ffmpeg \
  git \
  git-lfs \
  libavcodec-dev \
  libavformat-dev \
  libavutil-dev \
  libgl1 \
  libglib2.0-0 \
  libjpeg-dev \
  libpng-dev \
  libsm6 \
  libsndfile1 \
  libsvtav1-dev \
  libxext6 \
  unzip \
  wget

git lfs install

sudo apt update -y
sudo apt install nvidia-driver-580
```

## 3. Extract LeRobot 0.4.3

```bash
cd "$HOME"
unzip -n lerobot-0.4.3.zip

export LEROBOT_SRC="$HOME/lerobot-0.4.3"
export OPENFLEX_WS="/path/to/MRS_ROBOT/openflex_ws"
export OPENFLEX_VLA_DIR="$OPENFLEX_WS/src/openflex_vla"
export TRANSFORMERS_OPENPI_ZIP="${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/transformers-fix-lerobot_openpi.zip"

echo "600971449d0e03d849dd973889c542a985e014f7012cf035c3b1049da6614c99  $TRANSFORMERS_OPENPI_ZIP" \
  | sha256sum -c -
```

## 4. Create the Python 3.10 Base Environment

This environment is used for data collection and ACT inference.

```bash
source "$HOME/anaconda3/etc/profile.d/conda.sh"
conda create -n lerobot python=3.10 -y \
  --override-channels \
  -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main
conda activate lerobot

export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
python -m pip install --upgrade pip

# Install the PyTorch CUDA wheels from the official CUDA 12.6 index.
python -m pip install \
  torch==2.7.1 \
  torchvision==0.22.1 \
  --index-url https://download.pytorch.org/whl/cu126

export LEROBOT_SRC="$HOME/lerobot-0.4.3"
python -m pip install -e "$LEROBOT_SRC"

python -m pip install \
  pandas==2.3.3 \
  pyarrow==21.0.0

python -m pip install --force-reinstall --no-deps \
  numpy==1.26.4 \
  packaging==25.0 \
  setuptools==80.9.0
```

Install the OpenFlex LeRobot plugins:

```bash
export OPENFLEX_WS="/path/to/MRS_ROBOT/openflex_ws"
export OPENFLEX_VLA_DIR="$OPENFLEX_WS/src/openflex_vla"

source /opt/ros/humble/setup.bash
source "$OPENFLEX_WS/install/setup.bash"

python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2" \
  --no-deps

python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2" \
  --no-deps
```

Verify the base environment:

```bash
export PYTHONPATH="$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2:$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2:$OPENFLEX_VLA_DIR/openarmx_lerobot:${PYTHONPATH:-}"

python -c "import lerobot; print('lerobot', lerobot.__version__)"
python -c "import torch; print('torch', torch.__version__); print('CUDA available', torch.cuda.is_available())"
python -c "import rclpy, cv2, numpy, yaml, rerun, av; print('base imports: OK')"
python -c "import lerobot_robot_openflex_follower_ros2.config; import lerobot_teleoperator_openflex_leader_ros2.config; print('OpenFlex plugins: OK')"
```

Expected output includes:

```text
lerobot 0.4.3
CUDA available True
base imports: OK
OpenFlex plugins: OK
```

## 5. Create the PI0 Environment

```bash
source "$HOME/anaconda3/etc/profile.d/conda.sh"
conda create -n lerobot_pi0 python=3.10 -y \
  --override-channels \
  -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main
conda activate lerobot_pi0

export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
python -m pip install --upgrade pip

python -m pip install \
  torch==2.7.1 \
  torchvision==0.22.1 \
  --index-url https://download.pytorch.org/whl/cu126

export LEROBOT_SRC="$HOME/lerobot-0.4.3"
export OPENFLEX_WS="/path/to/MRS_ROBOT/openflex_ws"
export OPENFLEX_VLA_DIR="$OPENFLEX_WS/src/openflex_vla"
export TRANSFORMERS_OPENPI_ZIP="${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/transformers-fix-lerobot_openpi.zip"

python -m pip install -e "$LEROBOT_SRC"
python -m pip install \
  pandas==2.3.3 \
  pyarrow==21.0.0 \
  "scipy>=1.10.1,<1.15"

python -m pip install --force-reinstall \
  "$TRANSFORMERS_OPENPI_ZIP"

python -m pip install --force-reinstall --no-deps \
  tokenizers==0.21.4 \
  sentencepiece

python -m pip install --force-reinstall --no-deps \
  numpy==1.26.4 \
  packaging==25.0 \
  setuptools==80.9.0

source /opt/ros/humble/setup.bash
source "$OPENFLEX_WS/install/setup.bash"
python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2" \
  --no-deps
python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2" \
  --no-deps
```

Verify the environment:

```bash
python -m pip install --force-reinstall pyyaml
python -m pip install --force-reinstall typing-extensions
source /opt/ros/humble/setup.bash
source "/path/to/MRS_ROBOT/openflex_ws/install/setup.bash"

export OPENFLEX_VLA_DIR="/path/to/MRS_ROBOT/openflex_ws/src/openflex_vla"
export PYTHONPATH="$OPENFLEX_VLA_DIR/lerobot_scripts:$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2:$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2:$OPENFLEX_VLA_DIR/openarmx_lerobot:${PYTHONPATH:-}"

PYTHONNOUSERSITE=1 python - <<'PY'
import inspect

import sentencepiece
import tokenizers
import transformers
from transformers.models.gemma import modeling_gemma

assert transformers.__version__ == "4.53.3"
assert tokenizers.__version__.startswith("0.21.")
assert "cond_dim" in str(inspect.signature(modeling_gemma.GemmaRMSNorm.__init__))
assert "cond" in str(inspect.signature(modeling_gemma.GemmaRMSNorm.forward))
assert hasattr(modeling_gemma, "_gated_residual")

import lerobot_record_openflex_pi0_compat

print("PI0 OpenPI patched imports: OK")
PY
```

## 6. Create the PI0.5 Environment

```bash
source "$HOME/anaconda3/etc/profile.d/conda.sh"
conda create -n lerobot_pi05 python=3.10 -y \
  --override-channels \
  -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main
conda activate lerobot_pi05

export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
python -m pip install --upgrade pip

python -m pip install \
  torch==2.7.1 \
  torchvision==0.22.1 \
  --index-url https://download.pytorch.org/whl/cu126

export LEROBOT_SRC="$HOME/lerobot-0.4.3"
export OPENFLEX_WS="/path/to/MRS_ROBOT/openflex_ws"
export OPENFLEX_VLA_DIR="$OPENFLEX_WS/src/openflex_vla"
export TRANSFORMERS_OPENPI_ZIP="${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/transformers-fix-lerobot_openpi.zip"

# PI0.5 requires the async extra; install the pi extra's scipy dependency separately.
# Do not install [pi,async] directly, because pip would still clone Transformers from GitHub.
python -m pip install -e "${LEROBOT_SRC}[async]"
python -m pip install \
  pandas==2.3.3 \
  pyarrow==21.0.0 \
  "scipy>=1.10.1,<1.15"

# The local archive is pinned to the verified fix/lerobot_openpi commit:
# dcddb970176382c0fcf4521b0c0e6fc15894dfe0
python -m pip install --force-reinstall \
  "$TRANSFORMERS_OPENPI_ZIP"

python -m pip install --force-reinstall --no-deps \
  tokenizers==0.21.4 \
  sentencepiece

python -m pip install --force-reinstall --no-deps \
  numpy==1.26.4 \
  packaging==25.0 \
  setuptools==80.9.0

source /opt/ros/humble/setup.bash
source "$OPENFLEX_WS/install/setup.bash"
python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2" \
  --no-deps
python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2" \
  --no-deps
```

Verify the environment:

```bash
source /opt/ros/humble/setup.bash
source "/path/to/MRS_ROBOT/openflex_ws/install/setup.bash"

export OPENFLEX_VLA_DIR="/path/to/MRS_ROBOT/openflex_ws/src/openflex_vla"
export PYTHONPATH="$OPENFLEX_VLA_DIR/lerobot_scripts:$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2:$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2:$OPENFLEX_VLA_DIR/openarmx_lerobot:${PYTHONPATH:-}"

PYTHONNOUSERSITE=1 python - <<'PY'
import inspect

import sentencepiece
import tokenizers
import transformers
from transformers.models.gemma import modeling_gemma
from transformers.models.gemma.configuration_gemma import GemmaConfig

assert transformers.__version__ == "4.53.3"
assert tokenizers.__version__.startswith("0.21.")
assert "cond_dim" in str(inspect.signature(modeling_gemma.GemmaRMSNorm.__init__))
assert "cond" in str(inspect.signature(modeling_gemma.GemmaRMSNorm.forward))
assert hasattr(modeling_gemma, "_gated_residual")

cfg = GemmaConfig(use_adarms=True, adarms_cond_dim=1024)
assert cfg.use_adarms is True
assert cfg.adarms_cond_dim == 1024

import lerobot_record_openflex_pi05_compat

print("PI0.5 OpenPI patched imports: OK")
PY
PYTHONNOUSERSITE=1 python -c "import grpc; from lerobot.transport import services_pb2, services_pb2_grpc; print('PI0.5 async imports: OK')"
```

If the PaliGemma tokenizer has already been downloaded locally, you can run this additional check:

```bash
export PI05_TOKENIZER_PATH="${OPENFLEX_MODELS:?Set OPENFLEX_MODELS}/paligemma-3b-pt-224"

PYTHONNOUSERSITE=1 python - <<'PY'
import os

from transformers import AutoTokenizer

tokenizer_path = os.environ["PI05_TOKENIZER_PATH"]
tok = AutoTokenizer.from_pretrained(tokenizer_path)
encoded = tok(
    ["grasp_black_cube_to_blue_box"],
    padding="max_length",
    truncation=True,
    max_length=200,
    return_tensors="pt",
)
print(type(tok).__name__, tuple(encoded["input_ids"].shape))
PY
```

## 7. Create the XVLA Environment

```bash
source "$HOME/anaconda3/etc/profile.d/conda.sh"
conda create -n lerobot_xvla python=3.10 -y \
  --override-channels \
  -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main
conda activate lerobot_xvla

export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
python -m pip install --upgrade pip

python -m pip install \
  torch==2.7.1 \
  torchvision==0.22.1 \
  --index-url https://download.pytorch.org/whl/cu126

export LEROBOT_SRC="$HOME/lerobot-0.4.3"
export OPENFLEX_WS="/path/to/MRS_ROBOT/openflex_ws"
export OPENFLEX_VLA_DIR="$OPENFLEX_WS/src/openflex_vla"
python -m pip install -e "${LEROBOT_SRC}[xvla]" \
  transformers==4.57.1

python -m pip install \
  pandas==2.3.3 \
  pyarrow==21.0.0

python -m pip install --force-reinstall --no-deps \
  numpy==1.26.4 \
  packaging==25.0 \
  setuptools==80.9.0

source /opt/ros/humble/setup.bash
source "$OPENFLEX_WS/install/setup.bash"
python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2" \
  --no-deps
python -m pip install -e \
  "$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2" \
  --no-deps
```

Verify the environment:

```bash
source /opt/ros/humble/setup.bash
source "/path/to/MRS_ROBOT/openflex_ws/install/setup.bash"

export OPENFLEX_VLA_DIR="/path/to/MRS_ROBOT/openflex_ws/src/openflex_vla"
export PYTHONPATH="$OPENFLEX_VLA_DIR/lerobot_scripts:$OPENFLEX_VLA_DIR/lerobot_robot_openflex_follower_ros2:$OPENFLEX_VLA_DIR/lerobot_teleoperator_openflex_leader_ros2:$OPENFLEX_VLA_DIR/openarmx_lerobot:${PYTHONPATH:-}"

PYTHONNOUSERSITE=1 python -c "import transformers; assert transformers.__version__ == '4.57.1'; import lerobot_record_openflex_xvla_compat; print('XVLA imports: OK')"
```


After setup is complete, run the corresponding data collection or inference commands in `readme.md`.
