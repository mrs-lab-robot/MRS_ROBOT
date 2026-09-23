#!/usr/bin/env python3
"""Compatibility entrypoint for the PI05-flavored OpenFlex async policy server."""

from __future__ import annotations

from lerobot_async_policy_server_openflex import _parse_args, serve


def _parse_pi05_args(argv: list[str] | None = None):
    cfg = _parse_args(argv)
    cfg.policy_type = "pi05"
    return cfg


if __name__ == "__main__":
    serve(_parse_pi05_args())
