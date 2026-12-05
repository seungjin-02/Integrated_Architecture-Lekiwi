# ROS 패키지

| 작업 | 패키지 |
| --- | --- |
| 로봇과 RViz 시작 | [bringup](lekiwi_bringup/README.md), [로봇 모델](lekiwi_description/README.md) |
| 모터 제어와 위치 추정 | [시리얼 드라이버](lekiwi_motor/lekiwi_motor_driver/README.md), [베이스 컨트롤러](lekiwi_motor/lekiwi_base_controller/README.md) |
| 센서 | [카메라](lekiwi_sensor/lekiwi_camera/README.md), [IMU](lekiwi_sensor/lekiwi_imu/README.md), [LiDAR](lekiwi_sensor/lekiwi_lidar/README.md), [스캔 필터](lekiwi_sensor/lekiwi_scan_filter/README.md) |
| 지도 작성·주행 | [Cartographer](lekiwi_cartographer/README.md), [Nav2](lekiwi_navigation2/README.md), [수동 조종](lekiwi_teleop/README.md) |
| 팔과 외부 클라이언트 | [팔로워 팔](lekiwi_lerobot/README.md), [ZMQ 호스트](lekiwi_zmq_host/README.md) |
| 메시지와 인터페이스 | [메시지 정의](lekiwi_msgs/README.md), [토픽·서비스·TF](docs/interfaces.md) |

장비 연결 후에는 [시운전 순서](docs/field_validation.md)에 따라 센서 방향과 바퀴 정지를 확인하세요.
