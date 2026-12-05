# lekiwi_cartographer

Cartographer 2D가 필터된 스캔, 오도메트리 및 선택한 설정의 IMU를 사용해 지도와 `map → odom`을 발행합니다. IMU 사용 여부에 맞춰 [Lua 설정](config)을 선택합니다.

```bash
ros2 launch lekiwi_cartographer cartographer.launch.py --show-args
ros2 launch lekiwi_cartographer cartographer.launch.py
```

로봇을 정지시킨 뒤 Cartographer가 실행 중인 호스트에서 `ros2 run lekiwi_cartographer save_map.sh`를 실행합니다. `LEKIWI_MAP_DIR`에 Nav2용 YAML·PGM과 Cartographer 상태 파일이 저장됩니다. 저장이 끝난 뒤 지도 작성을 종료하고 Nav2를 시작하세요. [설정 출처](../THIRD_PARTY_NOTICES.md)
