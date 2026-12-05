# lekiwi_lerobot

팔로워 노드가 `lekiwi/arm/goal`의 여섯 축을 LeRobot 보정 단위에서 모터 목표값으로 변환합니다. 팔과 바퀴 상태가 유효하면 `lekiwi/lerobot/state`에 관측값을 발행합니다.

- 몸 관절은 도, 그리퍼는 정규화 값 0–100을 사용합니다. 장비 식별자와 [팔 설정 파일](config/follower_arm.yaml)의 보정 디렉터리를 실제 팔과 맞추세요.
- `lekiwi/arm/status`에서 준비 상태와 거부 원인을 확인합니다. `lekiwi/arm/rest`는 접은 자세로 복귀하며, 토크 해제는 모터 드라이버가 담당합니다.
- 기동 옵션은 `ros2 launch lekiwi_lerobot follower_arm.launch.py --show-args`에서 확인합니다. [LeRobot 단위 변환 출처](../THIRD_PARTY_NOTICES.md)
