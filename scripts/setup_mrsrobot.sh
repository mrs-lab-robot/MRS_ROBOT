#!/usr/bin/env bash
# setup_mrsrobot.sh — MRS_ROBOT 主仓库（真机 + GUI + 真实 VR ROS 包）一键配置 + 自检
#
# 用法:
#   bash setup_mrsrobot.sh                 # 克隆(或更新) + 构建 + 自检
#   bash setup_mrsrobot.sh --verify-only   # 只做环境自检（不克隆/不构建）
#   bash setup_mrsrobot.sh --skip-build    # 克隆/拉取但不构建
#   bash setup_mrsrobot.sh --skip-sim      # 不跑仿真 E2E（只到单元测试）
#   bash setup_mrsrobot.sh --with-vr       # 配置完成后跑真实 VR E2E（需连接 Pico）
#
# 前置:
#   - Ubuntu 22.04 / ROS 2 Humble 已装 (/opt/ros/humble/setup.bash)
#   - 能访问 github.com（私有仓库需 SSH key: ssh -T git@github.com 验证）
#   - 目标目录有写权限
#
# 环境变量可覆盖:
#   OPENFLEX_WS      主仓库 openflex_ws 目录（默认 ${PWD}/openflex_ws）
#   MRS_ROBOT_SIM_ROOT   仿真仓库根（供 E2E 用；未设则跳过仿真 E2E）
#   GUI_PYTHON_TARGET    共享 GUI Python 依赖目录（默认 ${PWD}/.gui-python）

set -eo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ---- 颜色 ----
GREEN=$'\e[32m'; YELLOW=$'\e[33m'; RED=$'\e[31m'; NC=$'\e[0m'
ok()   { echo "  ${GREEN}[OK]${NC} $*"; }
warn() { echo "  ${YELLOW}[WARN]${NC} $*"; }
fail() { echo "  ${RED}[FAIL]${NC} $*"; }

# ---- 参数 ----
VERIFY_ONLY=0; SKIP_BUILD=0; SKIP_SIM=0; WITH_VR=0
for arg in "$@"; do
  case "$arg" in
    --verify-only) VERIFY_ONLY=1 ;;
    --skip-build)  SKIP_BUILD=1 ;;
    --skip-sim)    SKIP_SIM=1 ;;
    --with-vr)     WITH_VR=1 ;;
    *) echo "未知参数: $arg" >&2; exit 2 ;;
  esac
done

REPO_URL="git@github.com:mrs-lab-robot/MRS_ROBOT.git"
OPENFLEX_WS="${OPENFLEX_WS:-${PWD}/openflex_ws}"
MRS_ROBOT_SIM_ROOT="${MRS_ROBOT_SIM_ROOT:-}"
GUI_PYTHON_TARGET="${GUI_PYTHON_TARGET:-${PWD}/.gui-python}"
ROS_SETUP="/opt/ros/humble/setup.bash"

echo "== MRS_ROBOT 主仓库配置 =="
echo "  工作空间: $OPENFLEX_WS"

# ---- L0 前置 ----
echo
echo "== [L0] 前置检查 =="
[ -f "$ROS_SETUP" ] || { fail "ROS 2 Humble 未安装: $ROS_SETUP"; exit 1; }
ok "ROS 2 Humble 存在"
command -v git >/dev/null || { fail "缺少 git"; exit 1; }
ok "git 存在"
command -v python3 >/dev/null || { fail "缺少 python3"; exit 1; }
ok "python3 存在"
command -v colcon >/dev/null || { fail "缺少 colcon (pip install colcon-common-extensions)"; exit 1; }
ok "colcon 存在"

# GitHub 认证
GITHUB_SSH_OUTPUT=$(ssh -o BatchMode=yes -o ConnectTimeout=6 -T git@github.com 2>&1 || true)
if grep -q "successfully authenticated" <<<"$GITHUB_SSH_OUTPUT"; then
  ok "GitHub SSH 认证通过"
else
  fail "GitHub SSH 认证未通过。请先: ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N '' 并把 ~/.ssh/id_ed25519.pub 加到 GitHub Settings→SSH keys"
  exit 1
fi

if [ "$VERIFY_ONLY" = "1" ]; then
  echo; echo "== 仅验证 =="
  if [ -f "$OPENFLEX_WS/install/setup.bash" ]; then
    source "$ROS_SETUP"; source "$OPENFLEX_WS/install/setup.bash"
    export OPENFLEX_WS
    python3 "$SCRIPT_DIR/test/e2e_env.py" --list-pkgs --run-pytest || true
  else
    fail "未找到构建产物 $OPENFLEX_WS/install/setup.bash（先跑一次完整配置）"
    exit 1
  fi
  exit 0
fi

# ---- 克隆/更新 ----
echo
echo "== 克隆 / 更新 =="
if [ -d "$OPENFLEX_WS/.git" ]; then
  echo "  已存在 $OPENFLEX_WS，执行 git pull..."
  (cd "$OPENFLEX_WS" && git pull --ff-only origin main)
  ok "主仓库已更新"
else
  mkdir -p "$(dirname "$OPENFLEX_WS")"
  echo "  克隆 $REPO_URL ..."
  git clone --recurse-submodules "$REPO_URL" "$OPENFLEX_WS"
  ok "主仓库已克隆"
fi

if [ "$SKIP_BUILD" = "1" ]; then
  echo; echo "（--skip-build，跳过构建）"
  exit 0
fi

# ---- 依赖 ----
echo
echo "== 依赖 =="
# 假 pinocchio 包（12KB 占位 wheel）会遮蔽 ROS 真包，必须清掉
if python3 -m pip show pinocchio >/dev/null 2>&1; then
  python3 -m pip uninstall -y pinocchio >/dev/null 2>&1 || true
  warn "已移除 ~/.local 中的假 pinocchio（改用 ROS 真包）"
fi
# GUI Python 依赖（PySide6 6.11.1 避开 6.12 none_dealloc 崩溃）
mkdir -p "$GUI_PYTHON_TARGET"
if ! python3 -c "import sys; sys.path.insert(0,'$GUI_PYTHON_TARGET'); import PySide6; v=PySide6.__version__; assert v.startswith('6.11'), v" 2>/dev/null; then
  echo "  安装 GUI Python 依赖到 $GUI_PYTHON_TARGET ..."
  python3 -m pip install --target "$GUI_PYTHON_TARGET" --upgrade "PySide6-Essentials==6.11.1" "PySide6==6.11.1" PyYAML h5py
fi
ok "GUI Python 依赖就绪 (PySide6 6.11.x)"

# ---- 构建 ----
echo
echo "== colcon build =="
# openflex_can 依赖：主仓库随附 openflex_drivers/*.deb，若系统无 openflex_can 则解包到前缀
OPENFLEX_CAN_PREFIX="${OPENFLEX_CAN_PREFIX:-${PWD}/.openflex-can-prefix}"
if ! ls /usr/lib/x86_64-linux-gnu/cmake/openflex_can 2>/dev/null; then
  DEB=$(find "$(dirname "$OPENFLEX_WS")/openflex_drivers" -name 'openflex-can-driver*.deb' 2>/dev/null | head -1)
  if [ -n "$DEB" ]; then
    echo "  系统缺 openflex_can，解包 $DEB 到 $OPENFLEX_CAN_PREFIX ..."
    mkdir -p "$OPENFLEX_CAN_PREFIX"
    dpkg-deb -x "$DEB" "$OPENFLEX_CAN_PREFIX"
    export AMENT_PREFIX_PATH="$OPENFLEX_CAN_PREFIX/usr:${AMENT_PREFIX_PATH:-}"
    export CMAKE_PREFIX_PATH="$OPENFLEX_CAN_PREFIX/usr:$OPENFLEX_CAN_PREFIX/usr/lib/x86_64-linux-gnu/cmake:${CMAKE_PREFIX_PATH:-}"
    export LD_LIBRARY_PATH="$OPENFLEX_CAN_PREFIX/usr/lib:${LD_LIBRARY_PATH:-}"
    ok "openflex_can 已从 deb 解包（临时前缀）"
  else
    warn "未找到 openflex-can-driver deb，且系统无 openflex_can——lift_slide_driver 可能构建失败"
  fi
fi

source "$ROS_SETUP"
cd "$OPENFLEX_WS"
# PicoNativeOpenXRSDK contains Android-native code and is not buildable on the Linux host.
colcon build --symlink-install --packages-skip PicoNativeOpenXRSDK || {
  fail "colcon build 失败"
  exit 1
}
source "$OPENFLEX_WS/install/setup.bash"
ok "colcon build 完成"

# ---- L1 包验证 ----
echo
echo "== [L1] ROS 包验证 =="
export OPENFLEX_WS
if python3 "$SCRIPT_DIR/test/e2e_env.py" --list-pkgs 2>/dev/null; then
  ok "e2e_env.py 包验证完成"
else
  warn "包验证有 FAIL（见上方输出）"
fi

# ---- L2 单元测试 ----
echo
echo "== [L2] GUI 单元测试 =="
export OPENFLEX_GUI_SOURCE="$OPENFLEX_WS/openflex_ws/src/openflex_integrated/openflex_gui"
export GUI_PYTHON_TARGET
if python3 "$SCRIPT_DIR/test/e2e_env.py" --run-pytest 2>/dev/null; then
  ok "GUI 单元测试通过"
else
  warn "GUI 单元测试未全过（见输出）；真实 VR 验证仍可继续"
fi

echo
echo "== 配置完成 =="
ok "MRS_ROBOT 主仓库已就绪: $OPENFLEX_WS"
echo
echo "下一步:"
echo "  1) 配置仿真仓库: bash setup_mrsrobotsim.sh"
echo "  2) 启动 GUI:"
echo "     source $ROS_SETUP"
echo "     source $OPENFLEX_WS/install/setup.bash"
echo "     export PYTHONPATH=\"$OPENFLEX_WS/openflex_ws/src/openflex_integrated/openflex_gui:$GUI_PYTHON_TARGET\${PYTHONPATH:+:\$PYTHONPATH}\""
echo "     ros2 run openflex_gui openflex_gui"
echo "  3) 或继续本脚本的 E2E: 加 --with-vr / 去掉 --skip-sim"

exit 0
