from setuptools import find_packages, setup

package_name = "chess_robot"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Chan-Hyeok-Kim",
    maintainer_email="cksgur1000@gmail.com",
    description="ROS 2 Humble chess robot scene, planner, and M0609 MoveIt 2 nodes",
    license="MIT",
    entry_points={
        "console_scripts": [
            "chess_scene_node = chess_robot.chess_scene_node:main",
        ],
    },
)
