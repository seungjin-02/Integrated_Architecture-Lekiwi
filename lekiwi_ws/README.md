# LeKiwi ROS 2 워크스페이스

로봇 호스트에서 센서, 모터, 지도 작성, Nav2를 실행합니다. 대상 환경은 Ubuntu 24.04와 ROS 2 Jazzy입니다.

## 빌드

ROS 개발 도구와 YDLIDAR SDK를 먼저 설치합니다. 작업공간 루트에서 실행합니다.

```bash
source /opt/ros/jazzy/setup.bash
rosdep install --from-paths src --ignore-src -r -y
colcon build --symlink-install
source install/setup.bash
```

사용할 장치 경로, 모터 ID, 센서 방향과 보정은 장비 프로필에서 지정합니다. 하드웨어 없이 모델만 보려면 `colcon build --packages-select lekiwi_description`으로 빌드한 뒤 `install/setup.bash`를 읽고 `ros2 launch lekiwi_description display.launch.py`를 실행합니다.

[패키지 목록](src/README.md) · [토픽과 TF](src/docs/interfaces.md) · [서드파티 고지](src/THIRD_PARTY_NOTICES.md)
