# GPU 추론 서비스

제어센터의 픽앤플레이스 작업을 GPU PC에서 실행합니다. Physical Labs 호환 런타임, LeRobot, PyQt6, CUDA용 PyTorch와 Ultralytics가 필요합니다. 런타임에는 `services/net/ros_lekiwi_client.py`와 이 디렉터리의 팔레트 작업 코드가 있어야 합니다. 모델 가중치·검출기·모션 파일과 로봇 보정은 별도로 준비합니다.

## 설정

| GPU PC 환경 변수 | 값 |
| --- | --- |
| `LEKIWI_PICK_APP_ROOT` | 호환 런타임의 `services/` 상위 디렉터리 |
| `LEKIWI_PICK_MODEL_PATH` | 전방·손목 카메라를 입력으로 쓰는 `act_spatial_bbox` 모델 디렉터리. `config.json`의 `bbox_model`에 검출기 경로를 지정합니다. |
| `LEKIWI_PALLET_MOTION_PATH` | 해당 장비에서 검증한 팔레트 모션 JSON의 절대 경로 |
| `LEKIWI_PALLET_MOTION_SHA256` | 검증한 모션 파일의 SHA-256 값 |
| `LEKIWI_PICK_ROBOT_ID` | 팔 보정 ID. 로봇 설정과 같은 값을 지정합니다. |
| `LEKIWI_PICK_ROBOT_HOST`, `LEKIWI_PICK_SSH_USER` | 로봇의 접속 주소와 SSH 계정 |
| `LEKIWI_PICK_BRIDGE_TOKEN` | 로봇 제어센터와 공유하는 32자 이상의 인증 값 |

로봇은 팔 프로필의 `robot_id`를 우선 사용하고, 팔 프로필에 값이 없으면 로봇 프로필을 사용합니다. 로봇에서도 `LEKIWI_PICK_ROBOT_ID`를 설정할 경우 프로필의 값과 일치해야 합니다.

## 실행

추론 환경의 Python으로 조립된 제어센터 루트에서 실행합니다.

```bash
python gpu/gpu_bridge.py
```

브리지는 GPU PC의 `127.0.0.1:8765`에서 대기합니다. SSH 터널로 로봇에서 이 포트에 접근할 수 있게 하고, 로봇의 `LEKIWI_PICK_BRIDGE_URL`을 터널 주소로 설정합니다. 포트를 바꾸면 GPU PC의 `LEKIWI_PICK_BRIDGE_PORT`와 터널 설정을 함께 변경하세요.

제어센터에서 상자가 팔레트에 놓인 것을 확인하면 팔레트 들기를 시작합니다. 모션의 장비 식별자·해시와 시작 자세가 일치해야 재생되며, 여섯 관절의 도착과 팔 제어 연결 종료를 확인한 뒤 운반 단계로 넘어갑니다. 실제 파지는 작업자가 확인합니다.
