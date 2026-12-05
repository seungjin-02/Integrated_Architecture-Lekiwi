# 카메라 영상 확인

카메라 노드가 실행된 상태에서 토픽 목록을 확인합니다. 전방과 손목 노드는 각각 JPEG 압축 영상을 발행합니다.

```bash
ros2 topic list -t | grep CompressedImage
ros2 run rqt_image_view rqt_image_view
```

rqt에서 확인할 카메라의 압축 영상 토픽을 선택합니다. 다른 컴퓨터에서 볼 때는 두 호스트의 ROS 도메인과 네트워크 검색 범위를 맞추세요. 토픽은 보이는데 영상이 열리지 않으면 뷰어에 `compressed_image_transport`가 설치돼 있는지 확인합니다.

카메라가 서로 바뀌어 보이면 장비 프로필의 V4L2 경로와 프레임 ID를 대조하세요. [카메라 설정](../lekiwi_sensor/lekiwi_camera/README.md)
