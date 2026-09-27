import os
from pathlib import Path

import pytest


def test_mrs_robot_desktop_launcher_is_executable():
    home = Path.home()
    user_dirs = home / ".config" / "user-dirs.dirs"
    desktop_dir = home / "Desktop"
    if user_dirs.is_file():
        for line in user_dirs.read_text(encoding="utf-8").splitlines():
            if line.startswith("XDG_DESKTOP_DIR="):
                value = line.partition("=")[2].strip().strip('"')
                desktop_dir = Path(os.path.expandvars(value))
                break
    launcher = desktop_dir / "MRS_Robot控制台.desktop"

    if not launcher.is_file():
        pytest.skip("desktop launcher has not been installed in this environment")
    assert os.access(launcher, os.X_OK)
