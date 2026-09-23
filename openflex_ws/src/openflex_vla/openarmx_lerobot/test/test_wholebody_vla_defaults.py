import importlib.util
from pathlib import Path


def _load_launch_module():
    path = (
        Path(__file__).parents[1]
        / "launch"
        / "wholebody_vla_record.launch.py"
    )
    spec = importlib.util.spec_from_file_location("wholebody_vla_record_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_wholebody_vla_launch_enables_compressed_rgb_by_default():
    module = _load_launch_module()
    launch_description = module.generate_launch_description()

    compressed_argument = next(
        action
        for action in launch_description.entities
        if getattr(action, "name", None) == "enable_camera_compressed"
    )

    assert compressed_argument.default_value[0].text == "true"
