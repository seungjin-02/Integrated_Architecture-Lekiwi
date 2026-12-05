# 주행·센서 좌표계

`base_footprint`는 세 바퀴의 명목 접지면입니다. +X는 전방, +Y는 왼쪽, +Z는 위쪽이며, `base_link`는 이 평면에서 0.075 m 위에 있습니다. 베이스 컨트롤러는 `config/base_frame.yaml`의 오프셋으로 바퀴 기구학 원점과 주행 좌표계를 연결합니다.

`robot_state_publisher`가 몸체·바퀴·팔과 센서의 TF를 제공합니다. `odom → base_footprint`는 베이스 컨트롤러가, `map → odom`은 지도 작성 중 Cartographer 또는 저장 지도 주행 중 AMCL이 발행합니다.

라이다와 IMU는 팔 베이스의 고정 프레임, 카메라는 각 장착 링크의 광학 프레임을 사용합니다. 장착 방향이나 센서 원점이 달라지면 Xacro와 드라이버의 축 설정을 함께 확인하세요.
