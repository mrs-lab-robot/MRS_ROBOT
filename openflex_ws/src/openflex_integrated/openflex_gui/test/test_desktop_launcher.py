import os
import subprocess
from pathlib import Path

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[5]
OPENFLEX_WORKSPACE = REPOSITORY_ROOT / "openflex_ws"
INSTALLER = OPENFLEX_WORKSPACE / "src" / "OpenFleX" / "install_openflex_drivers_and_build.sh"


def test_desktop_install_generates_portable_mrs_launcher(tmp_path):
    desktop_dir = tmp_path / "user desktop"
    workspace = tmp_path / "robot workspace"
    workspace.symlink_to(OPENFLEX_WORKSPACE, target_is_directory=True)
    env = os.environ.copy()
    env["OPENFLEX_WORKSPACE"] = str(workspace)
    env["XDG_DESKTOP_DIR"] = str(desktop_dir)

    result = subprocess.run(
        ["bash", str(INSTALLER), "--desktop"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    launcher = desktop_dir / "MRS_Robot控制台.desktop"
    assert launcher.is_file()
    assert os.access(launcher, os.X_OK)

    contents = launcher.read_text(encoding="utf-8")
    assert "Name=MRS Robot 控制台" in contents
    assert f"source '{workspace / 'install/setup.bash'}'" in contents
    assert "Icon=" + str(
        workspace
        / "src/openflex_integrated/openflex_gui/openflex_gui/mrs_robot_logo.png"
    ) in contents
    assert f"Path={workspace}" in contents
    assert not any(
        placeholder in contents
        for placeholder in ("@EXEC_COMMAND@", "@ICON_PATH@", "@WORKSPACE_PATH@")
    )
    assert str(OPENFLEX_WORKSPACE) not in contents
    assert not (desktop_dir / "OpenFlex控制台.desktop").exists()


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
