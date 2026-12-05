# LeKiwi 수동 조작 및 주행 점검

### `lekiwi_guarded_base_teleop`

이 절차의 실물 키보드 주행에는 `lekiwi_guarded_base_teleop`만 쓴다. 주행 공간을 비우고 비상 정지 수단을 준비한 뒤 실행한다. 다른 제어기의 `cmd_vel` 발행을 먼저 종료한다.

```bash
ros2 run lekiwi_teleop lekiwi_guarded_base_teleop --yes-i-confirm-motion --max-session-duration 3600
```

| 키 | 동작 |
| --- | --- |
| `w` / `s` | 전진 / 후진 |
| `a` / `d` | 좌 / 우 이동 |
| `q` / `e` | 반시계 / 시계 방향 회전 |
| `1` / `2` / `3` | 속도 단계 선택 |
| Space | 정지 |
| Esc 또는 창 닫기 | 정지 명령을 보내고 바퀴 토크 해제를 요청한 뒤 종료 |

방향 키는 누르는 동안만 유효하다. 방향 전환 중 zero 명령을 먼저 보낸다. 창의 포커스를 잃거나 Space를 누르면 정지하며 키를 뗐다가 다시 눌러야 움직인다.

### `lekiwi_keyboard_teleop`

여러 방향 키를 조합하는 Tk 조작 창이다. 키를 모두 놓으면 정지한다.

### `lekiwi_terminal_teleop`

터미널에서 문자 입력과 키 반복으로 속도를 제어한다. 정지 키와 입력 타임아웃을 사용한다.

### `lekiwi_safe_cmd_vel`

속도와 지속 시간을 제한해 단일 이동 명령을 시험한다. 모터 활성화나 0이 아닌 속도에는 명시적 이동 옵션이 필요하다.

### `lekiwi_nav2_motor_guard`

Nav2의 속도 명령 발행자, 조작 화면, 스캔, 오도메트리와 모터 상태를 감시한다. 감독 조건이 깨지면 바퀴 전원 해제를 요청한다.

### `lekiwi_distance_trial`

짧은 한 방향 주행의 오도메트리를 기록한다. 바닥에서 실제 이동량을 별도로 측정해 같은 방향 성분과 비교한다.

### `lekiwi_odom_calibration`

주행 기록과 실측 이동량으로 오도메트리 보정 계수를 계산한다. 입력 형식과 옵션은 `--help`로 확인한다.

### `lekiwi_base_teleop`

키 입력을 속도 명령으로 변환하는 mock 전용 데모다. 자체 토크 제어나 모터 준비 확인이 없다.
