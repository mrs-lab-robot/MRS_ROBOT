from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import yaml


def _load_wrapper():
    path = Path(__file__).with_name("lerobot-infer-openflex.py")
    spec = importlib.util.spec_from_file_location("openflex_infer_auto_config", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / "src/openflex_vla/config/schemas").mkdir(parents=True)
    (root / "src/openflex_vla/config/cameras").mkdir(parents=True)
    (root / "src/openflex_vla/config/tactile").mkdir(parents=True)
    (root / "src/openflex_vla/config/schemas/chassis_lio_act_vel_base.yaml").write_text(
        yaml.safe_dump({"observations": {"cameras": {
            "head": {"enabled": True}, "base": {"enabled": True},
        }}}, sort_keys=False), encoding="utf-8"
    )
    (root / "src/openflex_vla/config/cameras/cameras_config.yaml").write_text(
        yaml.safe_dump({"defaults": {"fps": 15}, "cameras": {
            "head": {"launch_fps": 15}, "base": {"launch_fps": 15},
        }}, sort_keys=False), encoding="utf-8"
    )
    (root / "src/openflex_vla/config/tactile/tactile_4pad.yaml").write_text(
        yaml.safe_dump({"sensors": {
            "l_l_inner": {"enabled": True}, "r_r_inner": {"enabled": True},
        }}, sort_keys=False), encoding="utf-8"
    )
    return root


def test_outputs_root_resolves_latest_checkpoint_and_generates_contract_configs(tmp_path: Path):
    module = _load_wrapper()
    workspace = _workspace(tmp_path)
    outputs = workspace / "outputs/job/checkpoints/000100/pretrained_model"
    outputs.mkdir(parents=True)
    (outputs / "config.json").write_text(json.dumps({"input_features": {
        "observation.state": {"shape": [19]},
        "observation.images.head": {"shape": [3, 480, 640]},
        "observation.tactile.l_l_inner": {"shape": [16, 32]},
        "observation.tactile.r_r_inner": {"shape": [16, 32]},
    }}), encoding="utf-8")
    resolved = module._resolve_model_path(str(workspace / "outputs"))
    schema_path, camera_path, tactile_path = module._write_auto_configs(resolved, workspace, 30)
    schema = yaml.safe_load(Path(schema_path).read_text(encoding="utf-8"))
    cameras = yaml.safe_load(Path(camera_path).read_text(encoding="utf-8"))
    tactile = yaml.safe_load(Path(tactile_path).read_text(encoding="utf-8"))
    assert schema["observations"]["cameras"]["head"]["enabled"] is True
    assert schema["observations"]["cameras"]["base"]["enabled"] is False
    assert cameras["defaults"]["fps"] == 30
    assert cameras["cameras"]["head"]["launch_fps"] == 30
    assert tactile["sensors"]["l_l_inner"]["enabled"] is True
    assert tactile["sensors"]["r_r_inner"]["enabled"] is True
