# 실행 경로와 단계별 변경 경계

## 기준본

11월 27일 휴대용 제어센터 ZIP의 326개 SHA-256 항목을 검사한 독립 사본이다. 상위 작업 폴더는 Git 루트가 아니다. 비교한 `work/xlerobot`의 main과 `work/xlerobot-native-shared`의 fix/normal-drive-speed@7690758에는 기존 수정이 있다. 후자의 모바일 스크립트도 인계본과 다르다. 이 릴리스의 운영 기준은 `runtime/start.sh`와 실제로 읽는 파일이다. 상류 엔진의 잠금 커밋은 48f298c7, ROS 소스는 7ea3da19이다. 준비된 엔진에는 인계 전부터 별도로 검증된 수정이 있다.

## 12월 5일 GitHub 대조와 현장판 변경 범위

**VERIFIED_CODE.** 사용자 통합 저장소 `Integrated_Architecture-Lekiwi`와 이전 이름 `New-Lekiwi`의 원격 main은 모두 `ed5228a0d07bc2fb28e4d818362c5efedb70afc3`이었다. 로컬 통합 체크아웃에서도 같은 커밋의 모바일·운영 뷰·네이티브 확장 모듈을 비교했다. 과거 `xlerobot` 원격은 이번 Git 조회에서 Repository not found를 반환했다. 이번 코드 기준은 통합 저장소의 사용자 확장과 실제 인계본이다. [통합 저장소 커밋](https://github.com/seungjin-02/Integrated_Architecture-Lekiwi/commit/ed5228a0d07bc2fb28e4d818362c5efedb70afc3)

- 사용자가 관리하는 모바일 페이지의 DOM·상태·정지 함수, Python의 프로필 어댑터, PC의 기존 이벤트 계약·화면 생성 함수를 따라 수정했다. PC 조회의 단일 HTML은 같은 화면 소스에서 생성한다. 원본 전문 화면과 모바일 화면은 같은 네이티브 엔진을 사용한다.
- 공식 웹 엔진은 인계 기준보다 13커밋 앞선 `096a827`이었다. 지도 삭제·자동 위치 탐색/회전 등은 엔진과 지도·ROS API까지 달라지는 변경이다. 이번 현장 UI는 이미 커미셔닝된 엔진을 계속 사용하고 자동 회전을 추가하지 않았다. 네이티브 수정은 구독자에게 전송할 캐시의 동시성과 프로세스 콘솔 출력 버퍼로 한정했다. [공식 웹 엔진 비교](https://github.com/roboseasy/lekiwi_web_operator/compare/48f298c71dd54277e8086a58300703ffee1dbb8e...096a827abe0f87ff1d883214990c9bcab7353b21)
- 공식 ROS 작업공간은 6커밋 앞선 `1a3c214`이었다. 번들에서 Nav2 행동 트리 주기를 10→30ms, 액션 서버 수락 대기를 20→200ms로 맞췄다. 설치된 ROS 오버레이의 두 값이 정확히 10/20이면 실행용 사본에 같은 변환을 적용하고, 다른 조합은 보존한다. 명시적으로 10/20으로 튜닝한 경우도 기존 기본 조합으로 해석한다. 팀 장비의 충돌 반경·비용 지도·랙 접근 거리는 별도 검증된 설정이라 이번 비교에서 변경하지 않았다. [공식 ROS 변경 내역](https://github.com/roboseasy/lekiwi_ws/compare/7ea3da19dee975c34907677f40e823c256fbefdb...1a3c214c5318803ad47f231cfc2b91414f0a21c6)

## 제어와 센서

**VERIFIED_CODE** · 아래 각 행은 패키지의 실행 경로와 함수 기준이다.

| 입력 | 실제 호출 관계 | 유지할 계약 |
|---|---|---|
| 서비스 기동 | systemd → runtime/start.sh → xlerobot_web_operator.run_native.main → verify_prepared → wheel/navigation adapter → 네이티브 RobotService → native._serve | ROS 오버레이, 검증된 프로필, 읽기 전용 모드와 종료 시 shutdown |
| 전문 화면 /, 모바일 /mobile/ | 같은 OperatorHttpServer와 Hub. SharedRequestHandler가 화면 자산·지도 API를 덧붙임 | 제어권·ROS 엔진·모터 서비스 각 하나 |
| 브라우저 | WebSocket welcome/status, REST 요청의 X-Client-Id → OperatorRequestHandler.do_POST → SharedRequestHandler._run_post → 원래 robot 메서드 | Host·Origin·유효 세션 검사, 비상정지 규칙, lease와 중립 속도 명령 |
| 지도 작성과 주행 | 모바일 지도 선택 → bringup/mapping → 지도 저장. 저장 지도 → localization·navigation → 초기 위치 → 비용 지도 경로 미리보기 → 명시적 목표 → ROS 액션 결과 | 기존 프로세스 소유권, goal_id, 취소와 실패, 기존 랙 접근 거리 |
| ROS | ros_node의 scan/odom/map/plan 등 최신값 → RobotService → Hub의 채널 합집합 → 세션별 송신 | 실시간 제어·장애물 입력 보존. 지도 구독의 volatile·transient-local 두 경로에는 QoS 호환 목적이 있음 |
| 영상 | V4L2 MJPEG → ROS 압축 영상 → 카메라 콜백 최신 JPEG → Hub 이진 프레임 → 브라우저 | 회전 없는 경로에서 JPEG 재인코딩 불필요. 실제 카메라 노드의 촬영 활성 여부는 별도 |
| 픽앤플레이스 | 모바일 → 네이티브 pick_motion_proxy → 구성된 GPU 서비스 → 팔레트 파지 확인 → 회전·랙 접근 | 기본 모바일 제어는 PC 독립. 학습 모델 집기에는 기존 GPU 의존성이 있음 |
| 장애 진단 | 프로세스 stdout/stderr의 제한된 메모리 진단, 네이티브 이벤트, 상태의 센서 age·온도. 정리본에는 별도 상시 디스크 기록 없음 | 예전 운영 시스템은 비교·재사용 대상. 기록기를 기동하는 기존 경로로 되돌리지 않음 |

## 수정 전 발견 사항 (VERIFIED_CODE / 가상 계측 VERIFIED_RUNTIME)

모바일은 첫 상태 전에도 연결 성공을 표시했고 소유자와 관찰자를 구별하기 어려웠다. 상태를 알 수 없는 전압도 정상으로 읽힐 수 있었다. 숨긴 탭의 화면용 처리와 전송을 줄일 여지가 있었다. Hub 송신 루프는 구독 종류와 관계없이 약 33ms마다 깨어난다. 2초의 가상 시계에서 유휴 상태는 60회 깨어났고 빈 지도·스캔·경로를 각각 59회 조회했다. 이는 호스트의 재현 결과이며 Pi 온도나 실제 ROS 주기에 대한 측정값은 없다.

SystemInfo의 갱신 스레드와 NetworkService의 수명, 바인드 실패 시 정리도 점검 대상으로 잡았다. 단순한 참조 수로는 ROS launch, 라이브러리 외부 경로, 전문 화면의 동적 API를 삭제할 수 없다. 이전 체크아웃의 CI는 Python/Node/브라우저 검사를 실행한다. 휴대용 릴리스 자체의 증거는 tests/verify_assets.py, tests/test_startup.py, GPU 단위 시험, 브라우저 handoff 시험이다.

## 순서와 통과 조건

설계 선택은 **INFERRED**, 아래 항목은 완료의 조건이다. 충족 여부와 관측 범위는 [실행 기록](verification.md)에 따로 남긴다.

1. 모바일 조종 화면에서 첫 상태·경합·단절을 구별하고 탭, 정지, 명시 목표 요청을 검증한다.
2. ROS 제어 입력을 보존하면서 웹 전송의 반복 호출을 같은 조건에서 비교한다. 연결 종료와 다시 시작을 확인한다.
3. 기본 꺼짐, 유한 큐·파일, 우선순위, 손실 집계와 기록 실패 후 제어 경로 정상 반환을 시험한다.
4. 동일 기록의 모바일 요약과 PC 선택 조회를 시험한다. PC 분석에서 제어 명령을 만들 수 없어야 한다.
5. 실행·배포 경로를 대조해 이전 원본과 아직 사용되는 기능을 보존하고 재현 가능한 배포본을 만든다.
6. 하위 모듈·브라우저·장애 주입을 재시험한다. 장비에서만 가능한 전력·열·주행·정차 정확도는 실측 전까지 미검증으로 둔다.

설계별 조건과 트레이드오프는 [100개 조건의 대결표](design-arena.md)에 있다.

## 변경 전후와 변경 파일

**VERIFIED_CODE.** 전후 모두 제어 경로는 브라우저 → 단일 HTTP/WS 게이트웨이 → 기존 로봇 서비스 → ROS이다. 새 기록 경로는 검증을 마친 요청의 경로·처리 결과, 네이티브 이벤트와 이미 만들어진 상태 → 선택형 유한 큐 → 단일 작성자 → 순환 파일 두 개이다. 조회는 기존 모바일 HTTP 화면 또는 내보낸 파일을 읽는 PC 브라우저에서 끝난다. 제어 요청은 PC를 경유하지 않는다.

| 기능 | 변경된 실제 코드 | 채택 이유와 남는 비용 |
|---|---|---|
| 모바일 조종·지도 | lekiwi_web_operator/web/mobile의 index.html, css/mobile.css, js/mobile.js, js/native/widgets/map_view.js | 첫 상태 전 대기·권한 경합·취소·실패 가시화, 경로 편집 접기, 숨은 뷰의 카메라 수요 정리. 노출되는 핵심 상태가 늘어나 좁은 너비와 재연결을 브라우저에서 시험 |
| 송신과 종료 | prepared-native/lekiwi_web_operator의 hub.py, system_info.py, __main__.py | 두 화면이 같은 송신 워커를 사용하므로 네이티브의 준비된 사본에서 수정. 단일 채널 최신값의 인코딩만 공유. 읽는 사람별 상태와 소유자 ID는 공유하지 않음. 외부 래퍼로 중복 송신 엔진을 두는 대안 제외 |
| 승인된 실행본 | lekiwi_web_operator/xlerobot_web_operator/native_source.py, prepared-native/xlerobot-hook-plan.json | 수정된 네이티브 변형을 검증된 지문으로 명시. 기존 버전도 별도 지문으로 검증 |
| 선택형 이벤트 | lekiwi_web_operator/xlerobot_web_operator의 field_operations.py, run_native.py, shared_http.py 및 runtime/control-center.env.example | POST 검증은 원래 경로를 사용. ROS에 기록기용 구독을 추가하지 않고 상태 변화와 허용된 필드만 기록. 파일 쓰기와 내보내기는 생산자 잠금 밖에서 처리 |
| 모바일·PC 진단 | web/mobile/js/field_operations.js, web_assets.py, pc-operations/ | 모바일은 짧은 실제 경고와 유실 건수, PC는 기존 raw-events·raw-contract를 재사용해 파일 조회·추적. CORE 위험 점수·자동 원인 단정은 제공하지 않음 |
| 제거·보존 | Hub._on_robot_event, 모바일 화면 수요 관리, 런타임·ROS·GPU 소스 대조 | 구독자 없는 웹 로그 직렬화와 중복 구독 요청·숨은 화면 렌더를 제거. 전문 화면의 로그 backlog, 네이티브 안전 이벤트, 두 지도 QoS와 활성 임무 입력은 유지. 정리본에서 이미 제거된 센서 저장기와 외부 분석 서버는 다시 포함하지 않음 |

**복구 경로.** 이전 ZIP과 프로필·지도·보정 파일을 보존한다. 배포를 선택할 경우 같은 호스트에서 게이트웨이 하나만 실행한다. 되돌릴 때는 새 서비스를 종료하고 기존 서비스가 가리키던 릴리스와 기존 환경으로 복구한다. 새 이벤트 디렉터리는 전용이므로 되돌릴 때 지도·보정 DB를 변환할 필요가 없다. 이 절차의 실기 실행은 UNVERIFIED이다.
