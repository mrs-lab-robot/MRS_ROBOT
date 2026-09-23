import os
from pathlib import Path


def test_mrs_robot_desktop_launcher_is_executable():
    workspace = Path("/home/1024201092WYH")
    launcher = workspace / "Desktop" / "MRS_Robot控制台.desktop"

    assert launcher.is_file()
    assert os.access(launcher, os.X_OK)
