# LeKiwi 제어센터

브라우저에서 LeKiwi를 조종하고, SLAM 지도를 저장해 Nav2로 주행할 수 있습니다. 픽앤플레이스에서는 상자를 팔레트에 놓고 파지를 확인한 뒤 랙 앞으로 이동합니다.

## 오프라인 데모

저장소 루트에서 Python 3.10 이상으로 실행합니다. 출력 경로에는 새 디렉터리를 지정하세요.

```bash
python field-control-center/materialize.py build/field
```

`build/field/`에서 원하는 HTML 파일을 브라우저로 엽니다.

| 파일 | 사용법 |
| --- | --- |
| `xlerobot-field-control-center-demo.html` | 가상 로봇으로 지도 작성, 목표 설정, 랙 접근을 연습합니다. |
| `xlerobot-operations-offline.html` | 제어센터에서 내보낸 운영 기록 JSON을 열어 요청과 결과를 조회합니다. |

실제 로봇에서는 같은 명령으로 생성한 `xlerobot-field-control-center/`를 사용합니다. [로봇 설정 및 실행](field-control-center/src/README.md)

로보시지 웹 엔진과 ROS 패키지의 원본 저장소 및 버전은 [UPSTREAM.lock.json](UPSTREAM.lock.json)에 기록돼 있습니다. [서드파티 자료와 라이선스](lekiwi_ws/src/THIRD_PARTY_NOTICES.md)
