# lekiwi_description

LeKiwi 몸체와 SO101 팔, 전방·손목 카메라의 Xacro와 메시를 제공합니다.

![LeKiwi 모델](../docs/images/lekiwi_model.png)

```bash
ros2 launch lekiwi_description display.launch.py
```

위 명령은 RViz에 모델을 표시합니다. 로봇 시작 파일은 `urdf/lekiwi.urdf.xacro`의 `use_hardware_sensors` 옵션으로 LiDAR와 IMU 프레임을 추가합니다.

[주행·센서 좌표계](docs/FRAME_MIGRATION.md) · [모델 구성](docs/IMPORT.md) · [모델 출처](docs/SOURCE.md)
