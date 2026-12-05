# lekiwi_zmq_host

LeRobot의 `LeKiwiClient`를 ROS 2에 연결합니다. 명령은 ZMQ PULL, 관측은 PUSH 소켓으로 주고받습니다. 팔 목표는 `lekiwi/arm/goal`, 바퀴 목표는 `cmd_vel`로 전달합니다.

[호스트 설정](config/lekiwi_zmq_host.yaml)에서 명령·관측 포트와 처리 주기를 지정합니다. 기본 포트는 각각 5555와 5556입니다. 클라이언트를 연결하기 전에 같은 로봇을 조종하는 기기의 제어권을 해제하세요. 세션 상태는 `lekiwi/zmq_host/status`에서 확인합니다.
