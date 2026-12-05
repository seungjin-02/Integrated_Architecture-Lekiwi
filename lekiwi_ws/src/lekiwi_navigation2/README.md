# lekiwi_navigation2

저장한 점유 격자 지도에서 AMCL이 로봇 위치를 추정하고, Nav2가 경로를 계획합니다. MPPI 제어기에서 나온 속도 명령은 Collision Monitor를 거쳐 베이스의 `cmd_vel`로 전달됩니다.

bringup과 스캔·TF가 준비된 상태에서 지도 YAML을 지정합니다. Cartographer는 먼저 종료해 `map → odom`의 발행자가 하나만 남도록 합니다.

```bash
ros2 launch lekiwi_navigation2 navigation.launch.py map:=/path/to/map.yaml
```

지도에서 로봇의 실제 위치와 방향을 지정한 뒤 목표를 보냅니다. 목표 거부나 중단 시에는 스캔·오도메트리의 최신성, 초기 위치, 경로의 비용 지도, 모터 준비 상태를 확인하세요. [Nav2 파라미터](config/nav2_params.yaml) · [설정 출처](../THIRD_PARTY_NOTICES.md)
