# lekiwi_imu

I²C의 BMI160에서 가속도와 각속도를 읽어 `sensor_msgs/Imu`를 발행합니다. 시작 시 로봇을 정지시켜 자이로 바이어스가 움직임을 포함하지 않도록 합니다.

[IMU 설정](config/lekiwi_imu.yaml)에서 I²C 장치, 센서 주소, 축 매핑과 필터 파라미터를 지정합니다. `lekiwi/sensor/offset_imu`, `lpf_imu`, `calibrated_imu`는 같은 센서의 서로 다른 처리 단계입니다.

필터 참고 문헌은 Casiez, Roussel, Vogel의 *1€ Filter: A Simple Speed-based Low-pass Filter for Noisy Input in Interactive Systems* (CHI 2012)입니다.
