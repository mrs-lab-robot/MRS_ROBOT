from glob import glob

from setuptools import find_packages, setup


package_name = "openflex_tactile_driver"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(),
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml", "LICENSE.PyFlexiTac"]),
        (f"share/{package_name}/config", glob("config/*.yaml")),
        (f"share/{package_name}/launch", glob("launch/*.launch.py")),
    ],
    install_requires=["setuptools", "numpy", "pyserial", "PyYAML"],
    zip_safe=True,
    entry_points={
        "console_scripts": [
            "tactile_node = openflex_tactile_driver.tactile_node:main",
        ],
    },
)
