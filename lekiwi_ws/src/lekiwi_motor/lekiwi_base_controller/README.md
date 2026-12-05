# lekiwi_base_controller

`cmd_vel`의 몸체 속도를 세 바퀴의 명령으로 변환하고, 모터 피드백으로 `odom`과 `odom → base_footprint`를 발행합니다. 시리얼 통신은 [모터 드라이버](../lekiwi_motor_driver/README.md)가 담당합니다.

- 실제 바퀴의 순서·극성·반경과 속도 제한은 [컨트롤러 설정](config/lekiwi_base_controller.yaml)과 장비 프로필에서 지정합니다.
- `lekiwi/motor/power`로 전원을 제어하고 `lekiwi/motor/ready`에서 새 피드백을 받았는지 확인합니다. 속도 명령이 끊기면 컨트롤러가 정지 명령을 보냅니다.
- `lekiwi/motor/reset_odometry`는 오도메트리 원점을 재설정합니다. 지도에서의 현재 위치는 별도로 초기화해야 합니다.
