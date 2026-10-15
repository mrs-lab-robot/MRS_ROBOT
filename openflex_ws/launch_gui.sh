#!/bin/bash
WORKSPACE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
GUI_SRC="$WORKSPACE_DIR/src/openflex_integrated/openflex_gui"

if [[ -n "${ROS_SETUP:-}" ]]; then
    ROS_SETUP_PATH="$ROS_SETUP"
else
    ROS_SETUP_PATH="/opt/ros/${ROS_DISTRO:-humble}/setup.bash"
fi

if [[ ! -f "$ROS_SETUP_PATH" ]]; then
    printf '错误：找不到 ROS setup 脚本：%s\n请设置 ROS_SETUP=/path/to/setup.bash，或设置 ROS_DISTRO=<发行版>（默认 humble）。\n' "$ROS_SETUP_PATH" >&2
    exit 1
fi

source "$ROS_SETUP_PATH" || exit $?
if [[ -f "$WORKSPACE_DIR/install/setup.bash" ]]; then
    source "$WORKSPACE_DIR/install/setup.bash" 2>/dev/null
fi

export PYTHONPATH="$GUI_SRC${PYTHONPATH:+:$PYTHONPATH}"
cd "$GUI_SRC"
exec python3 -c "import sys; sys.argv=['openflex_gui']; from openflex_gui.main_window import main; main()"
