# lekiwi_scan_filter

`lekiwi/sensor/scan`에서 차체 반사와 유효 범위 밖의 거리값을 제거하고 같은 스캔 형식으로 `lekiwi/sensor/scan_filtered`에 발행합니다.

[필터 설정](config/lekiwi_scan_filter.yaml)에서 거리, 각도와 제거 영역을 지정합니다. 입출력 토픽은 서로 달라야 합니다. 제거 영역을 변경한 후에는 실제 근접 장애물이 여전히 관측되는지 원본 스캔과 비교하세요.
