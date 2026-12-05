# ROS 인터페이스

토픽과 서비스는 상대 이름을 사용합니다. 다른 네임스페이스에서 실행했을 때는 `ros2 topic list -t`와 `ros2 service list -t`로 실제 이름을 확인하세요.

## 토픽

| 이름 | ROS 타입 | 용도 |
| --- | --- | --- |
| `cmd_vel` | `geometry_msgs/msg/Twist` | 수동 조작 또는 Nav2가 베이스에 보내는 속도 |
| `odom`, `map` | `nav_msgs/msg/Odometry`, `nav_msgs/msg/OccupancyGrid` | 바퀴 오도메트리와 점유 지도 |
| `lekiwi/motor/states` | `lekiwi_msgs/msg/MotorStateArray` | 모터별 응답과 위치·속도 |
| `lekiwi/motor/wheel_command`, `lekiwi/motor/arm_command` | `lekiwi_msgs/msg/WheelCommand`, `lekiwi_msgs/msg/ArmCommand` | 베이스 및 팔 제어기에서 드라이버로 보내는 명령 |
| `lekiwi/motor/ready`, `lekiwi/motor/arm_ready` | `std_msgs/msg/Bool` | 바퀴 및 팔 명령 수신 준비 상태 |
| `lekiwi/motor/arm_registers` | `lekiwi_msgs/msg/ArmRegisters` | 팔 모터의 보정 레지스터 |
| `lekiwi/motor/wheel_joint_states`, `joint_states` | `sensor_msgs/msg/JointState` | 바퀴 관절 및 로봇 관절 상태 |
| `lekiwi/arm/goal` | `sensor_msgs/msg/JointState` | 보정된 팔 6축 목표 |
| `lekiwi/arm/status`, `lekiwi/zmq_host/status` | `std_msgs/msg/String` | 팔과 원격 조작 세션의 상태(JSON) |
| `lekiwi/lerobot/state` | `lekiwi_msgs/msg/LerobotState` | 팔 6축 및 베이스 3축의 관측값 |
| `lekiwi/safety/estop_latched` | `std_msgs/msg/Bool` | 제어센터의 비상 정지 상태 |
| `lekiwi/sensor/scan`, `lekiwi/sensor/scan_filtered` | `sensor_msgs/msg/LaserScan` | 원본 LiDAR와 자기 반사를 제거한 스캔 |
| `lekiwi/sensor/offset_imu`, `lekiwi/sensor/lpf_imu`, `lekiwi/sensor/calibrated_imu` | `sensor_msgs/msg/Imu` | 바이어스 보정 및 필터링한 IMU |
| `lekiwi/sensor/front_camera/image_raw/compressed`, `lekiwi/sensor/wrist_camera/image_raw/compressed` | `sensor_msgs/msg/CompressedImage` | 전방·손목 카메라 JPEG |

## 서비스

| 이름 | ROS 타입 | 용도 |
| --- | --- | --- |
| `lekiwi/motor/power` | `std_srvs/srv/SetBool` | 베이스 제어기를 거쳐 바퀴 토크 전환 |
| `lekiwi/motor/reset_odometry` | `std_srvs/srv/Trigger` | 바퀴 오도메트리 초기화 |
| `lekiwi/motor/wheel_torque` | `std_srvs/srv/SetBool` | 베이스 제어기에서 호출하는 드라이버 서비스 |
| `lekiwi/arm/rest` | `std_srvs/srv/Trigger` | 보정된 팔을 장비에 지정한 대기 자세로 이동 |
| `lekiwi/motor/arm_torque` | `std_srvs/srv/SetBool` | 팔 토크 전환 |

## TF와 제어권

지도 작성 시 Cartographer, 저장 지도로 주행할 때 AMCL이 `map → odom`을 발행합니다. 베이스 제어기가 `odom → base_footprint`, `robot_state_publisher`가 몸체와 센서 프레임을 발행합니다. 각 변환의 발행자는 하나씩만 실행하세요.

바퀴의 `cmd_vel` 발행자도 한 번에 하나만 사용합니다. 이동 명령이 끊기면 베이스 제어기가 속도를 0으로 내립니다. 모터 상태가 끊기거나 바퀴가 응답하지 않으면 전원 해제를 요청하고 오류 상태를 유지합니다. 팔 명령 중단 시에는 마지막 목표를 유지하므로 팔과 물체를 지지한 후 토크를 해제하세요. [모터 드라이버](../lekiwi_motor/lekiwi_motor_driver/README.md)
