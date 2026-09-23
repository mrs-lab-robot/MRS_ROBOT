#!/usr/bin/env bash
# OpenFlex VLA - LeRobot数据集统一管理工具
# 集成了查看、修改、删除等所有数据集操作功能

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OPENFLEX_VLA_SRC="$(cd "${SCRIPT_DIR}/.." && pwd)"
WORKSPACE_ROOT="$(cd "${OPENFLEX_VLA_SRC}/../.." && pwd)"

LEROBOT_PYTHON="${LEROBOT_PYTHON:-}"
LEROBOT_EDIT_DATASET_BIN="${LEROBOT_EDIT_DATASET_BIN:-}"

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 显示使用说明
show_usage() {
    cat << 'EOF'
╔══════════════════════════════════════════════════════════════════════════════╗
║                   LeRobot 数据集管理工具 (OpenFlex VLA)                      ║
╚══════════════════════════════════════════════════════════════════════════════╝

用法: lerobot-edit-dataset.sh <命令> [选项]

📋 命令列表:

  show-tasks          显示数据集中的任务名称
  list-episodes       列出数据集中所有episode的详细信息
  modify-task         复制数据集并修改任务名称
  delete-episodes     复制数据集并删除指定的episode
  split               按比例或episode列表分割数据集（生成多个子数据集）
  merge               合并多个数据集为一个新数据集
  remove-feature      移除数据集中的指定特征（生成副本或就地修改）
  info                显示数据集统计信息（原始功能）

  其他LeRobot原生操作:
    convert-image-to-video
    (使用 --operation.type=<类型> 调用)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📖 详细用法:

1️⃣  显示任务名称:
   lerobot-edit-dataset.sh show-tasks \
     --root <数据集根目录> \
     --repo_id <数据集名称>

   示例:
   lerobot-edit-dataset.sh show-tasks \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id pick_yellow_cuboid_to_blue_30fps2

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

2️⃣  列出所有Episode:
   lerobot-edit-dataset.sh list-episodes \
     --root <数据集根目录> \
     --repo_id <数据集名称>

   示例:
   lerobot-edit-dataset.sh list-episodes \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id pick_yellow_cuboid_to_blue_30fps2

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

3️⃣  修改任务名称（创建副本）:
   lerobot-edit-dataset.sh modify-task \
     --root <数据集根目录> \
     --repo_id <源数据集> \
     --new_repo_id <新数据集名称> \
     --new_task "<新任务描述>"

   示例:
   lerobot-edit-dataset.sh modify-task \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id pick_yellow_cuboid_to_blue \
     --new_repo_id pick_yellow_to_blue_floor \
     --new_task "Pick up the yellow cuboid from the table and place it into the blue box on the floor."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

4️⃣  删除Episode（创建副本）:
   lerobot-edit-dataset.sh delete-episodes \
     --root <数据集根目录> \
     --repo_id <源数据集> \
     --new_repo_id <新数据集名称> \
     --episode_indices "<JSON数组>"

   示例（删除单个）:
   lerobot-edit-dataset.sh delete-episodes \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id my_dataset \
     --new_repo_id my_dataset_cleaned \
     --episode_indices "[0]"

   示例（删除多个）:
   lerobot-edit-dataset.sh delete-episodes \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id my_dataset \
     --new_repo_id my_dataset_cleaned \
     --episode_indices "[0,5,10,15,20]"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

5️⃣  显示数据集统计信息:
   lerobot-edit-dataset.sh info \
     --root <数据集根目录> \
     --repo_id <数据集名称>

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

6️⃣  分割数据集（生成多个子数据集）:
   lerobot-edit-dataset.sh split \
     --root <数据集根目录> \
     --repo_id <源数据集> \
     --splits '<JSON配置>'

   按比例分割（小数之和需 <= 1.0）:
   lerobot-edit-dataset.sh split \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id my_dataset \
     --splits '{"train": 0.8, "val": 0.2}'

   按指定episode分割:
   lerobot-edit-dataset.sh split \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id my_dataset \
     --splits '{"train": [0,1,2,3], "val": [4,5]}'

   输出: 在 --root 下生成 <源数据集>_<split名> (如 my_dataset_train、my_dataset_val)
   原数据集保持不变。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

7️⃣  合并多个数据集:
   lerobot-edit-dataset.sh merge \
     --root <数据集根目录> \
     --new_repo_id <合并后数据集名称> \
     --repo_ids '<JSON数组>'

   示例:
   lerobot-edit-dataset.sh merge \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --new_repo_id merged_dataset \
     --repo_ids '["dataset_a", "dataset_b"]'

   说明: 所有输入数据集需位于同一 --root 下，且特征结构兼容。
   输出写入 --root/<new_repo_id>，所有源数据集保持不变。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

8️⃣  移除特征:
   lerobot-edit-dataset.sh remove-feature \
     --root <数据集根目录> \
     --repo_id <源数据集> \
     --new_repo_id <新数据集名称> \
     --feature_names '<JSON数组>'

   示例:
   lerobot-edit-dataset.sh remove-feature \
     --root ~/.cache/huggingface/lerobot/YOUR_NAME \
     --repo_id my_dataset \
     --new_repo_id my_dataset_no_base \
     --feature_names '["observation.images.base"]'

   说明: 提供 --new_repo_id 时生成副本（推荐）；省略则就地修改，
   原数据集会被重命名为 <源数据集>_old 备份。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

💡 提示:
  - 所有修改操作（modify-task, delete-episodes）都会创建新数据集，原数据集保持不变
  - LeRobot 原生命令临时生成的 <数据集>_old 备份会在成功后自动清理
  - 如需保留 _old 备份，可设置 OPENFLEX_KEEP_OLD_DATASET_BACKUP=1
  - 使用 list-episodes 查看episode详情后，再决定删除哪些
  - 任务名称要清晰描述关键区别，帮助模型区分不同任务

EOF
    exit 0
}

# 显示错误信息
error() {
    echo -e "${RED}错误: $1${NC}" >&2
    exit 1
}

# 显示成功信息
success() {
    echo -e "${GREEN}✓ $1${NC}"
}

# 显示信息
info() {
    echo -e "${BLUE}ℹ $1${NC}"
}

# 显示警告
warning() {
    echo -e "${YELLOW}⚠ $1${NC}"
}

resolve_lerobot_runtime() {
    local python_set="${LEROBOT_PYTHON:-}"
    local bin_set="${LEROBOT_EDIT_DATASET_BIN:-}"

    if [[ -n "$python_set" && -x "$python_set" && -z "$bin_set" ]]; then
        local candidate_bin
        candidate_bin="$(cd "$(dirname "$python_set")" && pwd)/lerobot-edit-dataset"
        [[ -x "$candidate_bin" ]] && LEROBOT_EDIT_DATASET_BIN="$candidate_bin"
    fi

    if [[ -n "$bin_set" && -x "$bin_set" && -z "$python_set" ]]; then
        local candidate_python
        candidate_python="$(cd "$(dirname "$bin_set")" && pwd)/python"
        [[ -x "$candidate_python" ]] && LEROBOT_PYTHON="$candidate_python"
    fi

    if [[ -n "${LEROBOT_PYTHON:-}" && -x "${LEROBOT_PYTHON}" && -n "${LEROBOT_EDIT_DATASET_BIN:-}" && -x "${LEROBOT_EDIT_DATASET_BIN}" ]]; then
        return 0
    fi

    local candidates=()
    if [[ -n "${CONDA_PREFIX:-}" ]]; then
        candidates+=("${CONDA_PREFIX}/bin")
    fi
    candidates+=(
        "${HOME}/anaconda3/envs/lerobot/bin"
        "${HOME}/anaconda3/envs/lerobot_pi0/bin"
        "${HOME}/miniconda3/envs/lerobot/bin"
        "${HOME}/miniconda3/envs/lerobot_pi0/bin"
    )

    local path_bin=""
    if path_bin="$(command -v lerobot-edit-dataset 2>/dev/null)"; then
        candidates+=("$(cd "$(dirname "$path_bin")" && pwd)")
    fi

    local candidate_dir=""
    for candidate_dir in "${candidates[@]}"; do
        [[ -z "$candidate_dir" ]] && continue
        if [[ -x "${candidate_dir}/python" && -x "${candidate_dir}/lerobot-edit-dataset" ]]; then
            if [[ -z "${LEROBOT_PYTHON:-}" ]]; then
                LEROBOT_PYTHON="${candidate_dir}/python"
            fi
            if [[ -z "${LEROBOT_EDIT_DATASET_BIN:-}" ]]; then
                LEROBOT_EDIT_DATASET_BIN="${candidate_dir}/lerobot-edit-dataset"
            fi
            return 0
        fi
    done
}

# 检查必需的工具
check_requirements() {
    resolve_lerobot_runtime

    if [[ ! -x "${LEROBOT_PYTHON}" ]]; then
        error "LeRobot Python不存在: ${LEROBOT_PYTHON}"
    fi

    if [[ ! -x "${LEROBOT_EDIT_DATASET_BIN}" ]]; then
        error "LeRobot edit-dataset命令不存在: ${LEROBOT_EDIT_DATASET_BIN}"
    fi
}

# 验证数据集路径
validate_dataset_path() {
    local dataset_path="$1"

    if [[ ! -d "$dataset_path" ]]; then
        error "数据集不存在: $dataset_path"
    fi

    if [[ ! -f "$dataset_path/meta/info.json" ]]; then
        error "数据集格式不正确（缺少 meta/info.json）: $dataset_path"
    fi

    echo "$dataset_path"
}

# 验证数据集路径
validate_dataset() {
    local root="$1"
    local repo_id="$2"
    local dataset_path="${root}/${repo_id}"

    validate_dataset_path "$dataset_path"
}

# LeRobot 的部分编辑操作会先把目标数据集重命名为 <dataset>_old 再写回结果。
# 这个包装脚本本身已经在修改前复制源数据集，所以成功后自动移除该临时备份。
cleanup_generated_old_dataset() {
    local dataset_path="$1"
    local operation_type="${2:-}"

    [[ -z "$dataset_path" ]] && return 0
    [[ "${OPENFLEX_KEEP_OLD_DATASET_BACKUP:-0}" == "1" ]] && return 0

    case "$operation_type" in
        ""|info|show_tasks|list_episodes)
            return 0
            ;;
    esac

    local old_path="${dataset_path}_old"
    if [[ -d "$old_path" && -f "$old_path/meta/info.json" ]]; then
        info "清理 LeRobot 自动生成的旧备份: $old_path"
        rm -rf -- "$old_path"
    fi
}

print_dataset_info() {
    local dataset_path="$1"
    local repo_label="${2:-$(basename "$dataset_path")}"

    echo "数据集: $repo_label"
    echo "路径: $dataset_path"
    echo ""

    "$LEROBOT_PYTHON" - "$dataset_path" << 'PYTHON_SCRIPT'
import json
import sys
from pathlib import Path

import pandas as pd

dataset_path = Path(sys.argv[1])
info = json.loads((dataset_path / "meta" / "info.json").read_text())
tasks_file = dataset_path / "meta" / "tasks.parquet"

task_names = []
if tasks_file.exists():
    df = pd.read_parquet(tasks_file)
    task_names = [str(task_name) for task_name in df.index.tolist()]

features = info.get("features", {})
splits = info.get("splits", {})

print("基础信息:")
print(f"  robot_type: {info.get('robot_type', 'unknown')}")
print(f"  codebase_version: {info.get('codebase_version', 'unknown')}")
print(f"  total_episodes: {info.get('total_episodes', 0)}")
print(f"  total_frames: {info.get('total_frames', 0)}")
print(f"  total_tasks: {info.get('total_tasks', len(task_names))}")
print(f"  fps: {info.get('fps', 0)}")
print(f"  chunks_size: {info.get('chunks_size', 0)}")
print(f"  data_files_size_in_mb: {info.get('data_files_size_in_mb', 0)}")
print(f"  video_files_size_in_mb: {info.get('video_files_size_in_mb', 0)}")

if splits:
    print("")
    print("数据划分:")
    for split_name, split_range in splits.items():
        print(f"  - {split_name}: {split_range}")

if task_names:
    print("")
    print(f"任务列表 ({len(task_names)}):")
    for idx, task_name in enumerate(task_names, 1):
        print(f"  {idx}. {task_name}")

if features:
    print("")
    print(f"特征列表 ({len(features)}):")
    for feature_name, spec in features.items():
        dtype = "unknown"
        shape = None
        dims = None
        extra = []

        if isinstance(spec, dict):
            dtype = spec.get("dtype", "unknown")
            shape = spec.get("shape")
            names = spec.get("names")
            if isinstance(names, list):
                dims = len(names)
            elif isinstance(shape, list) and len(shape) == 1 and isinstance(shape[0], int):
                dims = shape[0]

            if dtype == "video":
                info_block = spec.get("info", {})
                width = info_block.get("video.width")
                height = info_block.get("video.height")
                fps = info_block.get("video.fps")
                if width is not None and height is not None:
                    extra.append(f"size={width}x{height}")
                if fps is not None:
                    extra.append(f"fps={fps}")

        details = []
        if shape is not None:
            details.append(f"shape={shape}")
        if dims is not None:
            details.append(f"dims={dims}")
        details.extend(extra)

        suffix = f" ({', '.join(details)})" if details else ""
        print(f"  - {feature_name}: {dtype}{suffix}")
PYTHON_SCRIPT
}

# 命令: info
cmd_info() {
    local root=""
    local repo_id=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --root=*) root="${1#--root=}"; shift ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            --repo_id=*) repo_id="${1#--repo_id=}"; shift ;;
            --operation.type|--operation.type=info) shift ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"

    local dataset_path=""
    if [[ "$repo_id" = /* ]]; then
        dataset_path="$(validate_dataset_path "$repo_id")"
    else
        [[ -z "$root" ]] && error "缺少 --root 参数"
        dataset_path="$(validate_dataset "$root" "$repo_id")"
    fi

    print_dataset_info "$dataset_path" "$(basename "$repo_id")"
}

# 命令: show-tasks
cmd_show_tasks() {
    local root=""
    local repo_id=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"

    local dataset_path=$(validate_dataset "$root" "$repo_id")
    local tasks_file="${dataset_path}/meta/tasks.parquet"

    [[ ! -f "$tasks_file" ]] && error "任务文件不存在: $tasks_file"

    echo "数据集: $repo_id"
    echo "路径: $dataset_path"
    echo ""
    echo "任务列表:"

    "$LEROBOT_PYTHON" -c "
import pandas as pd
pd.set_option('display.max_colwidth', None)
df = pd.read_parquet('${tasks_file}')
print(f'共 {len(df)} 个任务:\n')
for idx, (task_name, row) in enumerate(df.iterrows(), 1):
    print(f'{idx}. \"{task_name}\"')
"
}

# 命令: list-episodes
cmd_list_episodes() {
    local root=""
    local repo_id=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"

    local dataset_path=$(validate_dataset "$root" "$repo_id")

    echo "数据集: $repo_id"
    echo "路径: $dataset_path"
    echo ""

    "$LEROBOT_PYTHON" - "$dataset_path" << 'PYTHON_SCRIPT'
import json
import sys
from pathlib import Path
import pandas as pd

dataset_path = Path(sys.argv[1])
info_file = dataset_path / "meta" / "info.json"
episodes_dir = dataset_path / "meta" / "episodes"

with open(info_file) as f:
    info = json.load(f)

fps = info.get("fps", 0)
total_episodes = info.get("total_episodes", 0)
total_frames = info.get("total_frames", 0)

episode_parquets = sorted(episodes_dir.rglob("*.parquet"))
frames = [pd.read_parquet(p) for p in episode_parquets]
episodes_df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

if not episodes_df.empty and "episode_index" in episodes_df.columns:
    episodes_df = episodes_df.sort_values("episode_index").reset_index(drop=True)

print(f"总Episode数: {total_episodes}")
print(f"总帧数: {total_frames}")
print(f"FPS: {fps}")
print("")
print("=" * 90)
print("Episode列表:")
print("=" * 90)

def fmt_tasks(tasks):
    if isinstance(tasks, (list, tuple)) or hasattr(tasks, "tolist"):
        try:
            tasks = list(tasks)
        except TypeError:
            tasks = [tasks]
        return "; ".join(str(t) for t in tasks)
    return str(tasks)

for _, row in episodes_df.iterrows():
    ep_index = int(row.get("episode_index", -1))
    length = int(row.get("length", 0))
    duration_s = length / fps if fps else 0
    task = fmt_tasks(row.get("tasks", ""))
    task_display = task if len(task) <= 55 else task[:52] + "..."
    print(f"Episode {ep_index:3d}: {length:5d} frames ({duration_s:5.1f}s) | Task: {task_display}")

print("=" * 90)
PYTHON_SCRIPT
}

# 命令: modify-task
cmd_modify_task() {
    local root=""
    local repo_id=""
    local new_repo_id=""
    local new_task=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            --new_repo_id) new_repo_id="$2"; shift 2 ;;
            --new_task) new_task="$2"; shift 2 ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"
    [[ -z "$new_repo_id" ]] && error "缺少 --new_repo_id 参数"
    [[ -z "$new_task" ]] && error "缺少 --new_task 参数"

    local source_path
    source_path="$(validate_dataset "$root" "$repo_id")"
    local target_path="${root}/${new_repo_id}"

    if [[ -d "$target_path" ]]; then
        error "目标数据集已存在: $target_path\n请使用不同的 --new_repo_id 或删除现有数据集"
    fi

    echo "=========================================="
    echo "复制数据集并修改任务名称"
    echo "=========================================="
    echo "源数据集: $source_path"
    echo "目标数据集: $target_path"
    echo "新任务名称: $new_task"
    echo "=========================================="
    echo ""

    info "[1/3] 复制数据集..."
    cp -r "$source_path" "$target_path"
    success "数据集复制完成"
    echo ""

    info "[2/3] 修改任务名称..."
    call_lerobot_edit_dataset \
        --root "$root" \
        --repo_id "$new_repo_id" \
        --operation.type=modify_tasks \
        --operation.new_task="$new_task"
    success "任务名称修改完成"
    echo ""

    info "[3/3] 验证结果..."
    echo ""
    cmd_show_tasks --root "$root" --repo_id "$new_repo_id"
    echo ""
    success "完成！新数据集已创建: $new_repo_id"
    info "原数据集保持不变: $repo_id"
}

# 命令: delete-episodes
cmd_delete_episodes() {
    local root=""
    local repo_id=""
    local new_repo_id=""
    local episode_indices=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            --new_repo_id) new_repo_id="$2"; shift 2 ;;
            --episode_indices) episode_indices="$2"; shift 2 ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"
    [[ -z "$new_repo_id" ]] && error "缺少 --new_repo_id 参数"
    [[ -z "$episode_indices" ]] && error "缺少 --episode_indices 参数"

    local source_path
    source_path="$(validate_dataset "$root" "$repo_id")"
    local target_path="${root}/${new_repo_id}"

    if [[ -d "$target_path" ]]; then
        error "目标数据集已存在: $target_path\n请使用不同的 --new_repo_id 或删除现有数据集"
    fi

    echo "=========================================="
    echo "复制数据集并删除指定episode"
    echo "=========================================="
    echo "源数据集: $source_path"
    echo "目标数据集: $target_path"
    echo "要删除的episode: $episode_indices"
    echo "=========================================="
    echo ""

    info "[1/4] 源数据集信息:"
    call_lerobot_edit_dataset --root "$root" --repo_id "$repo_id" --operation.type=info
    echo ""

    info "[2/4] 复制数据集..."
    cp -r "$source_path" "$target_path"
    success "数据集复制完成"
    echo ""

    info "[3/4] 删除指定episode..."
    call_lerobot_edit_dataset \
        --root "$root" \
        --repo_id "$new_repo_id" \
        --operation.type=delete_episodes \
        --operation.episode_indices="$episode_indices"
    success "Episode删除完成"
    echo ""

    info "[4/4] 验证结果（新数据集信息）:"
    call_lerobot_edit_dataset --root "$root" --repo_id "$new_repo_id" --operation.type=info
    echo ""
    success "完成！新数据集已创建: $new_repo_id"
    info "原数据集保持不变: $repo_id"
}

# 校验JSON格式（使用python）
validate_json() {
    local json_str="$1"
    local field_name="$2"
    "$LEROBOT_PYTHON" -c "import json,sys; json.loads(sys.argv[1])" "$json_str" 2>/dev/null \
        || error "${field_name} 不是合法的JSON: ${json_str}"
}

# 命令: split
cmd_split() {
    local root=""
    local repo_id=""
    local splits=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            --splits|--operation.splits) splits="$2"; shift 2 ;;
            --splits=*) splits="${1#--splits=}"; shift ;;
            --operation.splits=*) splits="${1#--operation.splits=}"; shift ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"
    [[ -z "$splits" ]] && error "缺少 --splits 参数（如 '{\"train\": 0.8, \"val\": 0.2}'）"

    local source_path
    source_path="$(validate_dataset "$root" "$repo_id")"
    validate_json "$splits" "--splits"

    # 解析split名称并校验输出是否已存在
    local split_names
    split_names=$("$LEROBOT_PYTHON" -c "import json,sys; print(' '.join(json.loads(sys.argv[1]).keys()))" "$splits")
    for name in $split_names; do
        local out="${root}/${repo_id}_${name}"
        [[ -e "$out" ]] && error "输出数据集已存在: $out\n请先删除或更换split名称"
    done

    echo "=========================================="
    echo "分割数据集"
    echo "=========================================="
    echo "源数据集: $source_path"
    echo "分割配置: $splits"
    echo "输出位置: ${root}/${repo_id}_<split名>"
    echo "=========================================="
    echo ""

    info "[1/2] 执行分割..."
    call_lerobot_edit_dataset \
        --root "$root" \
        --repo_id "$repo_id" \
        --operation.type=split \
        --operation.splits="$splits"
    echo ""

    info "[2/2] 验证结果..."
    for name in $split_names; do
        echo ""
        echo "--- 子数据集: ${repo_id}_${name} ---"
        call_lerobot_edit_dataset --root "$root" --repo_id "${repo_id}_${name}" --operation.type=info
    done
    echo ""
    success "完成！分割数据集已创建"
    info "原数据集保持不变: $repo_id"
}

# 命令: merge
cmd_merge() {
    local root=""
    local new_repo_id=""
    local repo_ids=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --new_repo_id|--repo_id) new_repo_id="$2"; shift 2 ;;
            --repo_ids|--operation.repo_ids) repo_ids="$2"; shift 2 ;;
            --repo_ids=*) repo_ids="${1#--repo_ids=}"; shift ;;
            --operation.repo_ids=*) repo_ids="${1#--operation.repo_ids=}"; shift ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$new_repo_id" ]] && error "缺少 --new_repo_id 参数（合并后的数据集名称）"
    [[ -z "$repo_ids" ]] && error "缺少 --repo_ids 参数（如 '[\"ds_a\", \"ds_b\"]'）"

    validate_json "$repo_ids" "--repo_ids"

    # 校验每个输入数据集都存在
    local input_list
    input_list=$("$LEROBOT_PYTHON" -c "import json,sys; print('\n'.join(json.loads(sys.argv[1])))" "$repo_ids")
    local count=0
    while IFS= read -r rid; do
        [[ -z "$rid" ]] && continue
        validate_dataset "$root" "$rid" > /dev/null
        count=$((count + 1))
    done <<< "$input_list"
    [[ "$count" -lt 2 ]] && warning "只提供了 ${count} 个输入数据集，合并通常需要至少2个"

    local target_path="${root}/${new_repo_id}"
    if [[ -e "$target_path" ]]; then
        error "目标数据集已存在: $target_path\n请使用不同的 --new_repo_id 或删除现有数据集"
    fi

    echo "=========================================="
    echo "合并数据集"
    echo "=========================================="
    echo "输入数据集 (${count}个):"
    while IFS= read -r rid; do
        [[ -z "$rid" ]] && continue
        echo "  - ${root}/${rid}"
    done <<< "$input_list"
    echo "输出数据集: $target_path"
    echo "=========================================="
    echo ""

    info "[1/2] 执行合并..."
    # 注意: lerobot CLI 的 handle_merge 把同一个 --root 传给所有输入数据集，
    # 而 LeRobotDataset(repo_id, root=X) 将 X 直接用作数据集目录（非父目录），
    # 导致所有输入均尝试加载同一个路径并失败，随后触发 huggingface.co 网络请求。
    # 绕过 CLI，直接调用 Python API，为每个输入数据集传入正确的独立目录。
    export PYTHONPATH="${OPENFLEX_VLA_SRC}/lerobot_robot_openflex_follower_ros2:${OPENFLEX_VLA_SRC}/lerobot_teleoperator_openflex_leader_ros2:${OPENFLEX_VLA_SRC}/openarmx_lerobot:${PYTHONPATH:-}"
    "$LEROBOT_PYTHON" - "$root" "$new_repo_id" "$repo_ids" << 'PYTHON_SCRIPT'
import json, logging, sys
from pathlib import Path
logging.basicConfig(level=logging.INFO, format="INFO %(asctime)s %(filename)s:%(lineno)d %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
from lerobot.datasets.lerobot_dataset import LeRobotDataset
from lerobot.datasets.dataset_tools import merge_datasets

root = Path(sys.argv[1])
new_repo_id = sys.argv[2]
repo_ids = json.loads(sys.argv[3])

# 每个数据集用自己的目录作为 root，避免 handle_merge 的 shared-root 问题
datasets = [LeRobotDataset(rid, root=root / rid) for rid in repo_ids]
output_dir = root / new_repo_id
merged = merge_datasets(datasets, output_repo_id=new_repo_id, output_dir=output_dir)
logging.info(f"合并完成: episodes={merged.meta.total_episodes}, frames={merged.meta.total_frames}")
PYTHON_SCRIPT
    echo ""

    info "[2/2] 验证结果（合并后数据集信息）:"
    call_lerobot_edit_dataset --root "$root" --repo_id "$new_repo_id" --operation.type=info
    echo ""
    success "完成！合并数据集已创建: $new_repo_id"
    info "所有源数据集保持不变"
}

# 命令: remove-feature
cmd_remove_feature() {
    local root=""
    local repo_id=""
    local new_repo_id=""
    local feature_names=""

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --root) root="$2"; shift 2 ;;
            --repo_id) repo_id="$2"; shift 2 ;;
            --new_repo_id) new_repo_id="$2"; shift 2 ;;
            --feature_names|--operation.feature_names) feature_names="$2"; shift 2 ;;
            --feature_names=*) feature_names="${1#--feature_names=}"; shift ;;
            --operation.feature_names=*) feature_names="${1#--operation.feature_names=}"; shift ;;
            *) error "未知参数: $1" ;;
        esac
    done

    [[ -z "$root" ]] && error "缺少 --root 参数"
    [[ -z "$repo_id" ]] && error "缺少 --repo_id 参数"
    [[ -z "$feature_names" ]] && error "缺少 --feature_names 参数（如 '[\"observation.images.base\"]'）"

    local source_path
    source_path="$(validate_dataset "$root" "$repo_id")"
    validate_json "$feature_names" "--feature_names"

    # 校验要移除的特征确实存在
    "$LEROBOT_PYTHON" - "$source_path" "$feature_names" << 'PYTHON_SCRIPT' || error "特征校验失败，请检查 --feature_names"
import json, sys
from pathlib import Path

dataset_path = Path(sys.argv[1])
to_remove = json.loads(sys.argv[2])
info = json.load(open(dataset_path / "meta" / "info.json"))
available = set(info.get("features", {}).keys())
missing = [f for f in to_remove if f not in available]
if missing:
    print(f"以下特征在数据集中不存在: {missing}", file=sys.stderr)
    print(f"可用特征: {sorted(available)}", file=sys.stderr)
    sys.exit(1)
PYTHON_SCRIPT

    local target_desc
    if [[ -n "$new_repo_id" ]]; then
        local target_path="${root}/${new_repo_id}"
        [[ -e "$target_path" ]] && error "目标数据集已存在: $target_path\n请使用不同的 --new_repo_id"
        target_desc="$target_path（副本）"
    else
        target_desc="就地修改，原数据集备份为 ${source_path}_old"
        warning "未指定 --new_repo_id：将就地修改并把原数据集重命名为 ${repo_id}_old"
    fi

    echo "=========================================="
    echo "移除特征"
    echo "=========================================="
    echo "源数据集: $source_path"
    echo "要移除的特征: $feature_names"
    echo "输出: $target_desc"
    echo "=========================================="
    echo ""

    info "[1/2] 执行移除..."
    local call_args=(--root "$root" --repo_id "$repo_id" --operation.type=remove_feature --operation.feature_names="$feature_names")
    # 传绝对路径作为 --new_repo_id：call_lerobot_edit_dataset 的归一化会把已存在的
    # --repo_id 转为绝对路径并去掉 --root，若 --new_repo_id 仍是相对名会被写到默认
    # 缓存目录，因此这里显式给出绝对路径，确保输出落在 --root 下。
    [[ -n "$new_repo_id" ]] && call_args+=(--new_repo_id "${root}/${new_repo_id}")
    call_lerobot_edit_dataset "${call_args[@]}"
    echo ""

    info "[2/2] 验证结果:"
    local verify_repo="${new_repo_id:-$repo_id}"
    call_lerobot_edit_dataset --root "$root" --repo_id "$verify_repo" --operation.type=info
    echo ""
    success "完成！特征移除已生效: $verify_repo"
}

# 调用原始的lerobot-edit-dataset命令
call_lerobot_edit_dataset() {
    local args=("$@")
    local parsed_root=""
    local parsed_repo_id=""
    local operation_type=""
    local cleanup_dataset_path=""
    local root_index=-1
    local repo_index=-1

    # 解析并规范化路径（保留原有逻辑）
    for ((i = 0; i < ${#args[@]}; i++)); do
        case "${args[i]}" in
            --operation.type)
                if (( i + 1 < ${#args[@]} )); then
                    operation_type="${args[i + 1]}"
                fi
                ;;
            --operation.type=*)
                operation_type="${args[i]#--operation.type=}"
                ;;
            --root)
                if (( i + 1 < ${#args[@]} )); then
                    parsed_root="${args[i + 1]}"
                    root_index="${i}"
                fi
                ;;
            --root=*)
                parsed_root="${args[i]#--root=}"
                root_index="${i}"
                ;;
            --repo_id)
                if (( i + 1 < ${#args[@]} )); then
                    parsed_repo_id="${args[i + 1]}"
                    repo_index="${i}"
                fi
                ;;
            --repo_id=*)
                parsed_repo_id="${args[i]#--repo_id=}"
                repo_index="${i}"
                ;;
        esac
    done

    if [[ -n "${parsed_root}" && -n "${parsed_repo_id}" ]]; then
        local normalized_repo_id=""

        if [[ "${parsed_repo_id}" = /* ]]; then
            if [[ -f "${parsed_repo_id}/meta/info.json" ]]; then
                normalized_repo_id="${parsed_repo_id}"
                cleanup_dataset_path="${parsed_repo_id}"
            elif [[ -f "${parsed_root}/${parsed_repo_id#/}/meta/info.json" ]]; then
                normalized_repo_id="${parsed_root}/${parsed_repo_id#/}"
                cleanup_dataset_path="${normalized_repo_id}"
            fi
        elif [[ -f "${parsed_root}/${parsed_repo_id}/meta/info.json" ]]; then
            normalized_repo_id="${parsed_root}/${parsed_repo_id}"
            cleanup_dataset_path="${normalized_repo_id}"
        fi

        if [[ -n "${normalized_repo_id}" ]]; then
            if [[ "${args[repo_index]}" == "--repo_id" ]]; then
                args[repo_index + 1]="${normalized_repo_id}"
            else
                args[repo_index]="--repo_id=${normalized_repo_id}"
            fi

            if [[ "${args[root_index]}" == "--root" ]]; then
                unset 'args[root_index]'
                unset 'args[root_index + 1]'
            else
                unset 'args[root_index]'
            fi
            args=("${args[@]}")
        fi
    fi

    if [[ "$operation_type" == "info" ]]; then
        cmd_info "${args[@]}"
        return 0
    fi

    # 设置环境变量
    if [[ -f "${WORKSPACE_ROOT}/install/setup.bash" ]]; then
        set +u
        source /opt/ros/humble/setup.bash 2>/dev/null || true
        source "${WORKSPACE_ROOT}/install/setup.bash" 2>/dev/null || true
        set -u
    fi

    export PYTHONPATH="${OPENFLEX_VLA_SRC}/lerobot_robot_openflex_follower_ros2:${OPENFLEX_VLA_SRC}/lerobot_teleoperator_openflex_leader_ros2:${OPENFLEX_VLA_SRC}/openarmx_lerobot:${PYTHONPATH:-}"
    export HF_DATASETS_CACHE="${HF_DATASETS_CACHE:-/tmp/huggingface/datasets}"
    export TMPDIR="${TMPDIR:-/tmp}"

    mkdir -p "${HF_DATASETS_CACHE}" "${TMPDIR}" 2>/dev/null || true

    "${LEROBOT_EDIT_DATASET_BIN}" "${args[@]}"
    cleanup_generated_old_dataset "$cleanup_dataset_path" "$operation_type"
}

# 主函数
main() {
    check_requirements

    if [[ $# -eq 0 ]]; then
        show_usage
    fi

    local command="$1"
    shift

    case "$command" in
        show-tasks)
            cmd_show_tasks "$@"
            ;;
        list-episodes)
            cmd_list_episodes "$@"
            ;;
        modify-task)
            cmd_modify_task "$@"
            ;;
        delete-episodes)
            cmd_delete_episodes "$@"
            ;;
        split)
            cmd_split "$@"
            ;;
        merge)
            cmd_merge "$@"
            ;;
        remove-feature)
            cmd_remove_feature "$@"
            ;;
        info)
            call_lerobot_edit_dataset --operation.type=info "$@"
            ;;
        -h|--help|help)
            show_usage
            ;;
        *)
            # 其他命令直接传递给原始的lerobot-edit-dataset
            call_lerobot_edit_dataset --operation.type="$command" "$@"
            ;;
    esac
}

main "$@"
