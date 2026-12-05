# LeKiwi 제어센터 사용법

아래 명령은 조립된 `xlerobot-field-control-center/` 디렉터리에서 실행합니다.

## 로봇에서 시작하기

1. Ubuntu에 ROS 2 Jazzy와 Python 패키지 `numpy`, `Pillow`, `psutil`, `PyYAML`을 준비합니다. 기존 로봇의 ROS 작업공간을 사용하거나 YDLIDAR SDK를 설치한 뒤 동봉한 `ros_ws/`에서 `rosdep install --from-paths src --ignore-src -r -y`와 `colcon build --symlink-install`을 실행합니다.
2. [환경 설정 예시](runtime/control-center.env.example)를 `~/.config/lekiwi/control-center.env`에 복사합니다. ROS 작업공간의 `install/setup.bash`, 로봇·휠·팔 프로필, 보정 파일과 지도 디렉터리를 해당 장비의 경로로 설정합니다. 같은 로봇을 제어하는 엔진은 하나만 실행합니다.
3. 설정을 읽고 보기 전용으로 시작합니다.

```bash
set -a
source ~/.config/lekiwi/control-center.env
set +a
bash runtime/start.sh --read-only
```

기본 접속 주소는 `http://127.0.0.1:8080/`입니다. 같은 네트워크의 휴대폰에서 접속하려면 `XLEROBOT_HOST`를 로봇의 LAN 주소로 설정한 뒤 `http://<로봇 주소>:8080/mobile/`를 엽니다. 센서 상태와 프로필을 확인한 후 보기 전용 프로세스를 종료하고 `bash runtime/start.sh`로 운행을 시작합니다.

## 운행

- **지도 관리**에서 지도를 작성·저장합니다. **자율주행**에서 저장 지도를 불러오고 로봇의 현재 위치와 방향을 맞춥니다. 목표와 예상 경로를 확인한 뒤 **운행 시작**을 누릅니다.
- **픽앤플레이스**에서는 상자를 팔레트에 놓은 것을 확인하고 팔레트를 들어 올립니다. 파지를 확인한 뒤 180° 회전해 랙 앞으로 이동합니다. 팔 작업에는 [GPU 추론 서비스](gpu/physical-labs/README.md)가 필요합니다.
- **시스템 관리**에서 운영 기록을 JSON으로 내보낼 수 있습니다. 파일 기록은 기본으로 꺼져 있습니다. 기록이 필요하면 `XLEROBOT_OPERATIONS_DIR`에 쓰기 가능한 디렉터리를 지정하고 제어센터를 재시작합니다. 내보낸 JSON은 PC의 `xlerobot-operations-offline.html`에서 엽니다.

## 로봇 없이 검증하기

Python 3.11 이상과 위 Python 의존성을 사용합니다. 마지막 명령에는 Node.js가 필요합니다.

```bash
python3 tests/verify_assets.py . --release .
python3 -m unittest discover -s tests
python3 -m unittest discover -s gpu
python3 -m unittest discover -s gpu/physical-labs
python3 -m unittest discover -s ros_ws/src/lekiwi_navigation2/test
node --test tests/test_pc_export.mjs
```
