# LeKiwi 웹 게이트웨이

Python 게이트웨이는 브라우저에 조종 화면, REST API와 WebSocket을 제공합니다. 로봇에서 실행하며 ROS 2의 bringup, Cartographer, Nav2 프로세스를 관리합니다. 전문 화면과 현장용 모바일 화면을 함께 사용하려면 [제어센터 사용법](../field-control-center/src/README.md)을 따르세요.

## 기본 엔진 실행

ROS 2 Jazzy와 빌드한 LeKiwi 작업공간 환경을 읽은 뒤 이 디렉터리에서 실행합니다. 카메라·지도·시스템 상태를 읽는 데 필요한 Python 패키지는 Pillow, NumPy, psutil, PyYAML입니다.

```bash
python3 -m lekiwi_web_operator --host 127.0.0.1 --port 8080 --read-only
```

브라우저에서 `http://127.0.0.1:8080/`을 엽니다. 실제 조종에는 해당 로봇의 프로필과 보정값이 필요하며 한 기기만 제어권을 획득할 수 있습니다. 비상 정지는 목표를 취소하고 구동을 중단하므로 운행 전 접근 가능한 위치에서 확인하세요.
