#!/usr/bin/env python3
# Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International
#
# Copyright (c) 2026 Chengdu Changshu Robot Co., Ltd.
# https://www.openarmx.com
#
# This work is licensed under the Creative Commons Attribution-NonCommercial-ShareAlike
# 4.0 International License (CC BY-NC-SA 4.0).
#
# To view a copy of this license, visit:
# http://creativecommons.org/licenses/by-nc-sa/4.0/
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

"""OpenFlex-local replay entrypoint.

This wrapper imports the local OpenFlex LeRobot plugin before calling the
upstream `lerobot_replay` CLI so `openarmx_follower_ros2` is registered during
argument parsing.
"""

import lerobot.scripts.lerobot_replay as upstream


def main() -> None:
    import lerobot_robot_openflex_follower_ros2.config  # noqa: F401

    upstream.main()


if __name__ == "__main__":
    main()
