# lekiwi_lidar

USB 직렬 포트에 연결된 YDLIDAR Tmini Plus에서 스캔을 읽어 `lekiwi/sensor/scan`에 `sensor_msgs/LaserScan`으로 발행합니다. YDLIDAR SDK가 필요합니다.

[LiDAR 설정](config/lekiwi_lidar.yaml)에서 장치 포트, 프레임 ID, 거리 범위와 스캔 방향을 확인합니다. 센서의 실제 장착 방향과 TF가 일치해야 지도에서 좌우가 올바르게 표시됩니다.

```bash
ros2 launch lekiwi_lidar lekiwi_lidar.launch.py --show-args
ros2 topic hz /lekiwi/sensor/scan
```
