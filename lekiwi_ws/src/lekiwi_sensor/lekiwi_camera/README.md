# lekiwi_camera

전방과 손목 V4L2 카메라별로 노드를 실행해 MJPEG 영상을 `sensor_msgs/CompressedImage`로 발행합니다.

[카메라 설정](config/lekiwi_camera.yaml)에서 각 카메라의 장치 경로, 해상도, 프레임률과 방향을 지정합니다. 재연결 후에도 두 장치가 구분되는 경로를 사용하세요.

```bash
ros2 launch lekiwi_camera lekiwi_camera.launch.py --show-args
ros2 topic list -t | grep CompressedImage
```

[카메라 영상 확인](../../docs/camera.md)
