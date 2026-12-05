# lekiwi_motor_driver

Feetech STS3215 시리얼 버스에서 바퀴 3개와 SO101 팔 6개의 상태를 읽습니다. 이 드라이버만 해당 버스를 열어야 합니다.

[드라이버 설정](config/lekiwi_motor_driver.yaml)에서 포트, 모터 ID, 쓰기 허용 범위를 지정합니다. `lekiwi/motor/states`에 각 모터의 상태가 발행됩니다. 바퀴는 베이스 컨트롤러의 `wheel_command`, 팔은 팔로워의 `arm_command`를 사용합니다.

바퀴 토크의 시작·종료는 베이스 컨트롤러의 `lekiwi/motor/power`를 통해 요청합니다. 팔은 별도 토크 상태와 관절 범위를 확인합니다. 모터별 응답이 없거나 고장이 표시되면 개별 상태와 장비 설정을 확인하세요.
