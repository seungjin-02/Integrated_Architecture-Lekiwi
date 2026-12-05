# lekiwi_msgs

모터·팔로워 노드 사이에서 사용하는 ROS 메시지를 정의합니다. 단위와 배열 필드는 [메시지 정의](msg)를 기준으로 합니다.

| 메시지 | 용도 |
| --- | --- |
| `MotorState`, `MotorStateArray` | 모터별 응답과 상태 스냅샷 |
| `WheelCommand`, `ArmCommand` | 바퀴 속도와 팔 목표 위치 |
| `ArmRegisters` | 팔 모터의 보정 및 제어 레지스터 |
| `LerobotState` | 팔 6축과 베이스 속도의 LeRobot 관측 |

`ros2 interface show lekiwi_msgs/msg/MotorState`로 설치된 정의를 확인할 수 있습니다.
