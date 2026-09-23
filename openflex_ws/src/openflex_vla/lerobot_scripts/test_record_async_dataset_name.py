#!/usr/bin/env python3
"""Tests for async dataset name checks in the OpenFlex recorder wrapper."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace


def _load_module():
    path = Path(__file__).with_name("lerobot_record_openflex.py")
    spec = importlib.util.spec_from_file_location("openflex_record_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_remote_async_name_check_treats_remote_policy_as_eval_policy() -> None:
    module = _load_module()
    cfg = SimpleNamespace(
        policy=None,
        openflex_async_policy_server="127.0.0.1:8080",
        openflex_async_policy_type="xvla",
    )

    policy_cfg = module._policy_config_for_dataset_name_check(cfg)

    assert policy_cfg is not None
    assert policy_cfg.type == "xvla"


def test_name_check_returns_none_without_local_or_remote_policy() -> None:
    module = _load_module()
    cfg = SimpleNamespace(
        policy=None,
        openflex_async_policy_server=None,
        openflex_async_policy_type=None,
    )

    assert module._policy_config_for_dataset_name_check(cfg) is None


if __name__ == "__main__":
    test_remote_async_name_check_treats_remote_policy_as_eval_policy()
    test_name_check_returns_none_without_local_or_remote_policy()
