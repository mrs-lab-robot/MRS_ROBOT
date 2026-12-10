from setuptools import setup

package_name = "openflex_action_bridge"
setup(
    name=package_name,
    version="0.2.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml", "README.md"]),
        ("share/" + package_name + "/config", ["config/head_actions.example.yaml"]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="OpenFlex",
    maintainer_email="dev@openflex.com",
    description="Local predefined actions and taught-motion replay for MRS_ROBOT",
    license="CC-BY-NC-SA-4.0",
    entry_points={
        "console_scripts": [
            "head_actions = openflex_action_bridge.bridge:main",
            "action_bridge = openflex_action_bridge.bridge:main",
            "motion_recorder = openflex_action_bridge.motion_recorder:main",
            "motion_play = openflex_action_bridge.motion_play:main",
        ]
    },
)
