# LeKiwi 제어센터

2026-12-05 로컬 검증본입니다. 11월 27일 인계본을 기준으로 전문 화면 `/`과 현장용 화면 `/mobile/`이 같은 Robosij 네이티브 엔진과 제어권을 사용합니다. 기존 조종·지도 작성과 관리·Nav2·픽앤플레이스 탭을 유지했습니다. 운영 이벤트 기록은 기본으로 꺼져 있습니다. 실시간 카메라·LiDAR·오도메트리는 기존 로봇 제어에 사용합니다. **VERIFIED_RUNTIME** 범위는 모의 장비와 로컬 브라우저입니다. 이번 버전의 실기 배포와 Pi 성능은 **UNVERIFIED**입니다.

ZIP을 푼 뒤 [모바일 제어센터 데모](../xlerobot-field-control-center-demo.html)를 열면 가상 조종, 지도 작성·저장, 목표 선택과 랙 접근을 시도할 수 있습니다. 현장 픽 화면에는 실제 작업만 표시하며 교육용 가상 정렬은 이 오프라인 데모에서 열 수 있습니다.

## 휴대폰에서 쓰는 순서

1. 조종 화면 상단에서 최신 로봇 상태가 도착했고 어느 기기가 제어권을 보유하는지 확인합니다. 다른 기기가 조종 중이면 해당 상태가 표시됩니다.
2. 지도 관리에서 지도를 작성·저장합니다. 자율주행에서 저장 지도를 불러와 초기 위치·방향을 확정하고 목표를 누르면 예상 경로를 볼 수 있습니다. **운행 시작**을 눌렀을 때 목표를 전송합니다.
3. 주행 상태와 경고는 탭을 옮겨도 확인할 수 있습니다. 정지 버튼은 기존 제어 경로로 연결됩니다. 픽앤플레이스에서는 상자를 팔레트에 놓고 파지를 확인한 뒤, 준비된 같은 지도에서 180° 회전·랙 앞 도착까지 이어갑니다.
4. 시스템 관리에서 상태 수신 시각, 센서 수신 상태와 최근 장애를 확인합니다. 모바일에서 파일을 내보낸 뒤 PC에서 같은 기록의 타임라인·목표 ID·요청/결과를 조회할 수 있습니다.

## 선택형 운영 기록

`XLEROBOT_OPERATIONS_DIR`을 설정하지 않으면 운영 기록 파일과 작성자가 생성되지 않습니다. 별도 시험에서 기록을 켜기로 결정한 경우에만 엔진 환경에서 전용 로컬 디렉터리를 지정합니다. 단일 작성자가 최대 128개의 대기 이벤트를 처리하고 최근 파일 두 개를 순환 보존합니다(각 256 KiB). 요청·결과, 제어권, 프로세스·센서 상태 전이, 안전 경고, 기존 상태에서 읽은 온도 등을 기록합니다. 큐 포화와 저장 실패는 유실 건수에 반영됩니다. 파일 순환과 갑작스러운 전원 차단의 한계는 [검증 기록](docs/verification.md)에 있습니다.

PC에서는 [운영 기록 조회](../xlerobot-operations-offline.html)를 더블클릭하고 받은 JSON을 선택합니다. [실측 예시 JSON](pc-operations/examples/nav-goal-rejected.json)으로 먼저 확인할 수 있습니다. 목표 요청, Nav2 목표 결과, 주행 프로세스의 종료 상태를 각각 읽고 해당 항목을 눌러 근거 이벤트로 이동하세요. 근거가 있는 동작 ID만 연결합니다. 보존 기간과 유실 건수는 기록 형식에 따라 확인할 수 있습니다. CORE 기반 위험 평가는 미연동입니다.

과거 현장 시험의 `field-50cm-*.jsonl`은 아래처럼 같은 조회 형식으로 변환합니다. 출력에는 상태 전이, 알려진 시험 단계, 원본 행 번호와 확인된 목표 ID가 담깁니다. 지도 이름, 장비 주소, 원본 LiDAR·영상·오도메트리, 자유 형식 오류 문구는 제외합니다. 원본 파일은 보존됩니다.

```bash
python3 pc-operations/import_field_capture.py field-50cm-nav-goal-20261111-143620.jsonl incident.json
```

시각은 한국 노트북에서 기록한 파일명의 시작 시각과 경과 시간으로 복원한 근삿값입니다. 다른 지역에서 생성했거나 이름을 바꾼 파일은 `--started-at 2026-11-11T14:36:20+09:00`처럼 실제 시작 시각과 시간대를 지정하세요. 가져온 기록에 이벤트가 없으면 완료·실패를 단정할 수 없습니다. 소스에서 PC 화면을 직접 실행하려면 `python3 -m http.server 8765 --bind 127.0.0.1 --directory pc-operations`로 열 수 있습니다.

## 다른 노트북에서 기존 르키위를 사용하는 경우

브라우저에서 현재 로봇 주소의 8080번 포트에 접속해 `/mobile/`을 여세요. 로봇에서 ROS가 실행되는 구성에서는 브라우저를 사용하는 노트북에 ROS 설치가 필요하지 않습니다.

상자를 집어 팔레트에 놓고 드는 작업은 GPU가 있는 노트북에서 추론 서비스가 실행돼야 합니다. `gpu/physical-labs/README.md`에 연동 환경변수와 작업 상태 계약이 있습니다. 우분투에서 실물 집기에 성공한 앱 소스와 Python 환경에서 연동 코드를 적용하고, ACT 체크포인트·검출기·모션은 별도 인계 ZIP을 사용합니다. `gpu/gpu_bridge.py`를 그 추론 환경의 Python으로 실행하고 루프백 포트를 인증된 터널로 로봇에 연결합니다. 로봇 실행 환경에 `LEKIWI_PICK_BRIDGE_URL`과 `LEKIWI_PICK_BRIDGE_TOKEN`을 맞춥니다. 녹화 당시 원본 팔 보정과 현재 장비를 대조한 뒤 모션을 재생합니다.

## 이 정리본을 ROS 호스트에 적용하는 경우

1. Ubuntu의 ROS Jazzy와 로봇용 Python 의존성(`python3-numpy`, `python3-pil`, `python3-psutil`, `python3-yaml`)을 준비합니다. 기존 르키위에서 동일한 활성 ROS 오버레이를 쓰면 그 `install/setup.bash`를 재사용하세요.
2. 새 ROS 작업공간이 필요하면 `ros_ws/src`를 사용합니다. YDLidar SDK를 대상 아키텍처에 설치하고 ROS 환경을 불러온 뒤, `ros_ws`에서 `rosdep install --from-paths src --ignore-src -r -y`, `colcon build --symlink-install` 순서로 실행합니다. 팔 실행 경로는 해당 로봇의 LeRobot Python과 팔 프로필에 맞춥니다.
3. `runtime/control-center.env.example`을 복사해 대상 로봇의 경로를 채웁니다. 같은 lekiwi01이면 기존 `xlerobot-shared/config/mobile.json`, 활성 휠 프로필 디렉터리 전체(프로필·manifest·calibration), Nav2 프로필, 실제 팔 보정 경로와 지도 저장 경로를 사용합니다. 다른 장비라면 그 장비에서 검증된 설정과 보정을 적용하세요. 로봇과 지도 백업은 별도 전체 인계 ZIP의 `robot/lekiwi-restore.tar.gz`에 있습니다.
4. 기존 로봇 엔진을 종료한 뒤 아래처럼 보기 전용으로 시작해 페이지와 장치 상태를 확인합니다. LAN의 다른 기기에서 쓰려면 그 로봇 환경 파일의 `XLEROBOT_HOST`를 설정합니다.

   ```bash
   set -a
   source ~/.config/lekiwi/control-center.env
   set +a
   bash runtime/start.sh --read-only
   ```

5. 정상 기동을 확인한 후 운영 시작 시 `--read-only`를 빼면 됩니다. 사용자 systemd가 필요하면 `runtime/lekiwi-control-center.service`의 경로를 설치 위치에 맞춰 사용합니다. 기존 엔진과 이 엔진을 하나의 로봇에서 동시에 실행하면 안 됩니다.

## 소스 위치

| 경로 | 내용 |
| --- | --- |
| `lekiwi_web_operator/` | 제어센터 UI, 웹 라우트, 지도 라이브러리, 휠·SLAM·Nav2 연결 |
| `prepared-native/` | 검증된 로봇 제어 엔진과 네이티브 웹 화면, 팔 작업 프록시 |
| `ros_ws/src/` | 실제 운영 오버레이의 ROS 소스 및 Cartographer·Nav2 설정 |
| `gpu/` | 추론 브리지와 호환 앱에 적용하는 집기·팔레트 코드 |
| `runtime/` | ROS 환경을 읽는 시작 스크립트와 설정 예시 |
| `pc-operations/` | 기존 대시보드의 이벤트 뷰를 사용한 로컬 파일 분석 |
| `docs/` | [구조·변경 경계](docs/architecture.md), [100개 설계 조건](docs/design-arena.md), [검증 결과와 Pi 시험 절차](docs/verification.md) |
| `tests/` | 시작·웹 자산 무결성 검사와 가상 브라우저 시험 |

## 로봇 없이 확인하는 방법

```bash
sha256sum -c SHA256SUMS
python3 tests/verify_assets.py . --release .
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m unittest discover -s gpu
python3 -m unittest discover -s gpu/physical-labs
python3 -m unittest discover -s ros_ws/src/lekiwi_navigation2/test
node --test tests/test_pc_export.mjs
```

브라우저 시험은 Playwright와 Chrome이 설치된 환경에서 실행합니다. `PICK_BUNDLE_WEB_ROUTES`는 검증한 경로표를 참조합니다. 가상 응답으로 동작하며 로봇에 연결하지 않습니다.

```bash
python3 tests/verify_assets.py . --release . --web-routes-json > /tmp/lekiwi-web-routes.json
export PICK_BUNDLE_WEB_ROUTES=/tmp/lekiwi-web-routes.json
export LEKIWI_TEST_PYTHON="$(command -v python3)"
export PICK_BUNDLE_DEMO="$(pwd)/../xlerobot-field-control-center-demo.html"
node tests/browser_field_test.cjs
node tests/browser_handoff_test.cjs
node tests/browser_pc_operations.cjs
```

PC 단일 파일은 `python3 pc-operations/build_offline.py ../xlerobot-operations-offline.html`로 다시 만들 수 있습니다. 원래 PC 화면과 HTML·CSS·조회 코드를 공유합니다.
