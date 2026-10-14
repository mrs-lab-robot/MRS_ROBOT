#!/bin/bash
source /opt/ros/humble/setup.bash
source /media/y/workdisk/project/MRS_ROBOT/openflex_ws/install/setup.bash 2>/dev/null
SRC=/media/y/workdisk/project/MRS_ROBOT/openflex_ws/src/openflex_integrated/openflex_gui
export PYTHONPATH="$SRC:$PYTHONPATH"
cd "$SRC"
exec python3 -c "import sys; sys.argv=['openflex_gui']; from openflex_gui.main_window import main; main()"
