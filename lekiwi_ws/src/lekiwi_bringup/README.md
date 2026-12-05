# lekiwi_bringup

로봇 호스트에서 모델, 센서, 모터 드라이버와 베이스 컨트롤러를 시작합니다. `robot_profile` 인자로 [장비 설정](config/robot_profile.yaml)에 대응하는 파일을 지정할 수 있습니다. 패키지 기본 설정 위에 장비별 설정을 적용합니다.

```bash
ros2 launch lekiwi_bringup bringup.launch.py --show-args
ros2 launch lekiwi_bringup bringup.launch.py robot_profile:=/path/to/robot_profile.yaml
```

바퀴 토크는 꺼진 상태에서 시작합니다. bringup과 별도로 Cartographer 또는 Nav2를 실행할 수 있습니다. PC에서 모델·지도·스캔을 보려면 같은 ROS 도메인에서 `ros2 launch lekiwi_bringup rviz.launch.py`를 사용하세요.
