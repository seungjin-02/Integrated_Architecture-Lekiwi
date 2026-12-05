"""Existing wheel launch plus TF and filtering for the separately owned /scan."""


def _extension_root():
    import os
    from pathlib import Path
    explicit = os.environ.get("XLEROBOT_SOURCE_ROOT")
    candidates = ([Path(explicit)] if explicit else []) + [Path.cwd()]
    candidates += [p / "lekiwi_web_operator" for p in Path(__file__).resolve().parents]
    for candidate in candidates:
        if (candidate / "xlerobot_web_operator/__init__.py").is_file():
            return candidate.resolve()
    raise RuntimeError("Set XLEROBOT_SOURCE_ROOT to the extension backend directory")


def generate_launch_description():
    import sys
    from pathlib import Path

    from launch import LaunchDescription
    from launch.actions import (
        DeclareLaunchArgument,
        EmitEvent,
        IncludeLaunchDescription,
        OpaqueFunction,
        RegisterEventHandler,
    )
    from launch.event_handlers import OnProcessExit
    from launch.events import Shutdown
    from launch.launch_description_sources import PythonLaunchDescriptionSource
    from launch.substitutions import LaunchConfiguration
    from launch_ros.actions import Node

    root = _extension_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from xlerobot_web_operator.navigation_adapter import load_navigation_profile

    def setup(context):
        data = load_navigation_profile(
            LaunchConfiguration("navigation_profile").perform(context)
        )
        transform = data["lidar_transform"]
        wheels = IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(root / "xlerobot_web_operator/launch/wheel_only.launch.py")),
            launch_arguments={
                "robot_profile": LaunchConfiguration("robot_profile"),
                "calibration_mode": LaunchConfiguration("calibration_mode"),
            }.items(),
        )
        tf = Node(
            package="tf2_ros",
            executable="static_transform_publisher",
            name="xlerobot_lidar_transform",
            arguments=[
                "--x",
                str(transform["x"]),
                "--y",
                str(transform["y"]),
                "--z",
                str(transform["z"]),
                "--yaw",
                str(transform["yaw"]),
                "--frame-id",
                "base_footprint",
                "--child-frame-id",
                "lidar_link",
            ],
        )
        scan = Node(
            package="lekiwi_scan_filter",
            executable="lekiwi_scan_filter_node",
            name="lekiwi_scan_filter_node",
            parameters=[
                {
                    "input_topic": "/scan",
                    "output_topic": "lekiwi/sensor/scan_filtered",
                    "base_frame": "base_footprint",
                    "self_radius": min(0.19, data["robot_radius"]),
                    "min_intensity": 0.0,
                    "mask_wheels": False,
                }
            ],
        )
        guards = [
            RegisterEventHandler(
                OnProcessExit(
                    target_action=node,
                    on_exit=[
                        EmitEvent(
                            event=Shutdown(
                                reason="navigation sensor composition exited"
                            )
                        )
                    ],
                )
            )
            for node in (tf, scan)
        ]
        # Physical Labs bridge: these nodes share the existing driver's ROS topics.
        # They never open the serial bus or enable torque at startup.
        from ament_index_python.packages import get_package_share_directory
        import os
        shared = Path.home() / 'xlerobot-shared'
        arm = Node(
            package='lekiwi_lerobot', executable='lekiwi_follower_arm_node',
            name='lekiwi_follower_arm_node', output='screen',
            prefix=os.environ.get('LEKIWI_LEROBOT_PYTHON', str(Path.home() / 'lerobot060_venv/bin/python3')),
            parameters=[
                str(Path(get_package_share_directory('lekiwi_lerobot')) / 'config/follower_arm.yaml'),
                LaunchConfiguration('robot_profile'),
                {'calibration_dir': os.environ.get('LEKIWI_CALIBRATION_DIR', str(shared / 'calibration/active'))},
                os.environ.get('LEKIWI_ARM_PROFILE', str(shared / 'config/arm_profile.yaml')),
            ],
        )
        zmq = Node(
            package='lekiwi_zmq_host', executable='lekiwi_zmq_host_node',
            name='lekiwi_zmq_host_node', output='screen',
            parameters=[str(Path(get_package_share_directory('lekiwi_zmq_host')) / 'config/lekiwi_zmq_host.yaml')],
        )
        return [*guards, wheels, tf, scan, arm, zmq]

    return LaunchDescription(
        [
            DeclareLaunchArgument("robot_profile"),
            DeclareLaunchArgument("navigation_profile"),
            DeclareLaunchArgument("calibration_mode", default_value="false"),
            OpaqueFunction(function=setup),
        ]
    )
