# Physical Labs 팔레트 인계 후보

이 소스는 첨부 ZIP의 `physical_labs_snapshot`에 있던 파일 네 개를 바탕으로 만든 변경 후보입니다. 작업 PC에 설치된 Physical Labs 0.0.15에는 해당 스냅샷이 가져오는 `services.net.ros_lekiwi_client`가 빠져 있어, 이 파일을 그대로 덮어써 실행할 수 없습니다. 모델을 실행했던 GPU 환경의 호환 앱에 변경 내용을 합쳐야 합니다. 설치나 실물 실행은 하지 않았습니다.

- `services/inference_worker.py`는 상자 완료나 정지 요청이 추론 도중 들어오면 계산 중이던 명령을 전송하지 않고 루프를 끝냅니다.
- `ui/inference/inference_run_view.py`는 팔레트 모드의 **상자 놓기 확인 · 팔레트 들기**를 기존 정지에서 분리합니다. 상자가 놓인 것을 운영자가 확인하면 복귀와 재생을 진행합니다. 정지를 누르면 팔레트 단계를 중단합니다.
- `services/net/gated_pallet_demo.py`는 원본 모션의 SHA256, `lekiwi07` 식별자, 정지 바퀴 명령 확인을 유지합니다. 재생 끝에 실제 관절 관측을 검사합니다. 경로를 옮겼으면 `LEKIWI_PALLET_MOTION_PATH`로 원본 JSON의 절대 경로를 지정할 수 있습니다.
- `services/net/lekiwi_inference_worker.py`는 상자 놓기 확인, 원래 자세 복귀 관측, 팔레트 재생 완료, 최종 여섯 축 관측, 로컬 클라이언트 종료를 순서대로 확인합니다. 오류나 취소가 있으면 인계 후보를 내보내지 않습니다.

정상 종료에서만 다음 Qt 신호가 생성됩니다.

```text
pallet_handoff_candidate = {
  phase: 'pallet_lift_observed',
  robot_id: 'lekiwi07',
  pose_verified: true,
  local_client_disconnected: true,
}
```

이 신호는 마지막 목표와 로컬 클라이언트가 반환한 관절 관측이 일치했고 `disconnect()`가 정상 반환했다는 뜻입니다. 실제 파지는 운영자가 확인합니다. 로봇 측 명령 발행 종료, 현재 제어권, 팔 토크와 바퀴 상태는 제어센터가 같은 로봇에서 다시 확인해야 합니다. 이 신호 자체가 네트워크로 전송되거나 주행을 시작하지 않습니다.

## 제어센터에서 사용하는 GPU 실행기

`headless_pick.py`는 Physical Labs 창을 열지 않고 같은 추론·재생 워커를 실행합니다. GPU PC에서 사용 중인 호환 소스, PyQt6 QtCore, LeRobot 0.6.0, 모델 플러그인, CUDA PyTorch 및 Ultralytics가 필요합니다. 호환 소스의 워커에 위 변경을 병합한 뒤, 추론 환경의 Python으로 `headless_pick.py`를 위치 인자 없이 시작합니다. 모델 경로는 압축 파일의 `prepare_runtime.py`가 생성한 경로를 사용합니다.

| 환경 변수 | 값 |
| --- | --- |
| `LEKIWI_PICK_APP_ROOT` | 호환 런타임 소스 폴더 (`services`의 부모) |
| `LEKIWI_PICK_MODEL_PATH` | 옮겨 쓸 경로에 맞게 준비한 모델의 `pretrained_model` 폴더 |
| `LEKIWI_PALLET_MOTION_PATH` | 원본 `pick_pallette2_2.json` 경로 |
| `LEKIWI_PICK_ROBOT_HOST` | GPU PC에서 연결하는 로봇 주소 |
| `LEKIWI_PICK_ROBOT_ID` | `lekiwi07` |
| `LEKIWI_PICK_SSH_USER` | 단위 및 보정 확인에 사용하는 기존 SSH 계정 |
| `LEKIWI_PICK_SSH_PORT` | 기본 22 |
| `LEKIWI_PICK_SSH_HOST_KEY_ALIAS` | 기존 호스트 키 별칭 사용 시 지정 |
| `LEKIWI_PICK_CMD_PORT`, `LEKIWI_PICK_OBS_PORT` | 기존 ROS LeKiwi ZMQ 설정과 일치하는 포트. 기본 5555, 5556 |
| `LEKIWI_PICK_GATEWAY_PORT` | 기존 ROS LeKiwi 상태 게이트웨이 포트. 기본 8080 |

표준 입력으로 한 줄씩 `{"action":"confirm"}` 또는 `{"action":"stop"}`을 보냅니다. `confirm`은 상자 적재를 작업자가 확인했을 때만 보냅니다. 로딩 중 확인을 미리 보내도 이후 실행으로 이월되지 않습니다. `stop`, 입력 스트림 닫힘, SIGINT 또는 SIGTERM은 작업 중단을 요청합니다. 표준 출력은 `picking`, `lifting`, `ready`, `failed`, `stopped` 중 한 `phase` 값을 포함하는 JSON 줄로만 구성되며 진단 출력은 표준 오류로 보냅니다. `ready`는 워커 스레드 종료 후에만 나오며, 위 신호의 `robot_id`, `pose_verified`, `local_client_disconnected`를 함께 전달합니다. 해석 시 프로세스가 종료 코드 0으로 끝났는지도 확인합니다. 실제 파지와 제어권 인계는 제어센터에서 별도로 확인합니다.

회귀 검사는 `python -m unittest discover -s gpu/physical-labs -p 'test_*.py'`로 실행할 수 있습니다. 가짜 관측과 시간이 사용되며 GPU 및 로봇이 필요하지 않습니다.
