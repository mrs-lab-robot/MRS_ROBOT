#!/usr/bin/env python3
"""Render a per-workspace MRS Robot desktop launcher from the source template."""

import argparse
import os
import shlex
from pathlib import Path


_ICON_RELATIVE_PATH = Path(
    "src/openflex_integrated/openflex_gui/openflex_gui/mrs_robot_logo.png"
)


def _desktop_exec_argument(value: str) -> str:
    """Quote one Exec argument according to the Desktop Entry specification."""
    if "\n" in value or "\r" in value or "\0" in value:
        raise ValueError("desktop Exec arguments cannot contain line breaks or NUL")
    escaped = (
        value.replace("%", "%%")
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return f'"{escaped}"'


def _desktop_string(value: str) -> str:
    if "\n" in value or "\r" in value or "\0" in value:
        raise ValueError("desktop string values cannot contain line breaks or NUL")
    return value.replace("\\", "\\\\")


def render_desktop_entry(workspace_dir: Path, ros_setup: Path) -> str:
    """Render the checked-in desktop template for one installed workspace."""
    workspace = Path(os.path.abspath(os.path.expanduser(str(workspace_dir))))
    ros_setup_path = Path(os.path.abspath(os.path.expanduser(str(ros_setup))))
    icon_path = workspace / _ICON_RELATIVE_PATH
    install_setup = workspace / "install/setup.bash"

    shell_command = (
        "export ROS_DOMAIN_ID=2 && "
        f"source {shlex.quote(str(ros_setup_path))} && "
        f"source {shlex.quote(str(install_setup))} && "
        "exec ros2 run openflex_gui openflex_gui"
    )
    exec_command = f"/bin/bash -lc {_desktop_exec_argument(shell_command)}"

    template_path = Path(__file__).with_name("MRS_Robot控制台.desktop.in")
    template = template_path.read_text(encoding="utf-8")
    replacements = {
        "@EXEC_COMMAND@": exec_command,
        "@ICON_PATH@": _desktop_string(str(icon_path)),
        "@WORKSPACE_PATH@": _desktop_string(str(workspace)),
    }
    for placeholder, value in replacements.items():
        template = template.replace(placeholder, value)
    return template


def install_desktop_launcher(
    workspace_dir: Path, ros_setup: Path, output_path: Path
) -> Path:
    """Create an executable desktop entry for a built workspace."""
    workspace = Path(os.path.abspath(os.path.expanduser(str(workspace_dir))))
    ros_setup_path = Path(os.path.abspath(os.path.expanduser(str(ros_setup))))
    output = Path(os.path.abspath(os.path.expanduser(str(output_path))))
    icon_path = workspace / _ICON_RELATIVE_PATH
    install_setup = workspace / "install/setup.bash"

    for required_path in (icon_path, install_setup, ros_setup_path):
        if not required_path.is_file():
            raise FileNotFoundError(f"required launcher dependency is missing: {required_path}")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_desktop_entry(workspace, ros_setup_path), encoding="utf-8")
    output.chmod(0o755)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--ros-setup", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    try:
        output = install_desktop_launcher(args.workspace, args.ros_setup, args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"error: {error}\n")

    print(f"Created desktop launcher: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
